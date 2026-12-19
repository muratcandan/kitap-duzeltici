from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.backup import backup_existing_output
from core.epub_io import EpubBook, pack_epub, parse_xhtml, unpack_epub
from core.online_metadata import apply_online_metadata, download_image, fetch_description, search_books


class _SearchThread(QThread):
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, query: str) -> None:
        super().__init__()
        self.query = query

    def run(self) -> None:
        try:
            self.done.emit(search_books(self.query))
        except Exception as exc:  # noqa: BLE001 - surface network failures in the dialog
            self.failed.emit(str(exc))


class OnlineMetadataDialog(QDialog):
    """Searches Google Books and applies chosen metadata to an EPUB in place."""

    def __init__(self, epub_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("İnternetten metadata ara")
        self.resize(720, 520)
        self.epub_path = epub_path
        self.work_dir = Path(tempfile.mkdtemp(prefix="om_"))
        self.book: EpubBook = unpack_epub(epub_path, self.work_dir)
        self.results: list = []
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("İnternetten metadata ara")
        title.setObjectName("title")
        layout.addWidget(title)

        note = QLabel(
            "Google Books üzerinde arama yapar (anahtar gerekmez). "
            "Arama başına ~20 KB, kapak indirmesi ~100 KB. "
            "Hiçbir şey otomatik uygulanmaz; seçiminiz gerekir."
        )
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Başlık + yazar")
        # Pre-fill from existing metadata or filename
        from core.epub_io import OPF_NS, DC_NS
        from lxml import etree

        opf = etree.parse(str(self.book.opf_abs_path))
        meta = opf.getroot().find(f"{{{OPF_NS}}}metadata")
        t = meta.find(f"{{{DC_NS}}}title")
        a = meta.find(f"{{{DC_NS}}}creator")
        prefill = " ".join(
            x for x in [(t.text if t is not None else ""), (a.text if a is not None else "")]
            if x
        ).strip() or self.epub_path.stem
        self.query_edit.setText(prefill)
        self.query_edit.returnPressed.connect(self._search)
        search_btn = QPushButton("Ara")
        search_btn.clicked.connect(self._search)
        row.addWidget(self.query_edit, 1)
        row.addWidget(search_btn)
        layout.addLayout(row)

        self.results_list = QListWidget()
        self.results_list.currentRowChanged.connect(self._show_result)
        layout.addWidget(self.results_list, 1)

        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(120)
        layout.addWidget(self.detail)

        self.cover_label = QLabel()
        self.cover_label.setFixedHeight(80)
        self.cover_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.cover_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Uygula")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        buttons.accepted.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)

    def _search(self) -> None:
        query = self.query_edit.text().strip()
        if not query:
            return
        self.results_list.clear()
        self.detail.clear()
        self.cover_label.clear()
        self.results = []
        self._thread = _SearchThread(query)
        self._thread.done.connect(self._results_ready)
        self._thread.failed.connect(self._search_failed)
        self._thread.start()

    def _results_ready(self, results: list) -> None:
        if self.sender() is not self._thread:
            return
        self.results = results
        self.results_list.clear()
        if not results:
            self.detail.setPlainText("Sonuç bulunamadı veya ağ hatası.")
            return
        for r in results:
            authors = ", ".join(r.get("authors") or [])
            item = QListWidgetItem(f"{r.get('title','')}  —  {authors}")
            self.results_list.addItem(item)

    def _search_failed(self, message: str) -> None:
        if self.sender() is not self._thread:
            return
        self.results = []
        self.results_list.clear()
        self.detail.setPlainText(
            "Arama yapılamadı. İnternet bağlantısını kontrol edin."
        )
        self.cover_label.clear()
        QMessageBox.warning(self, "Arama yapılamadı", message)

    def _show_result(self, row: int) -> None:
        if row < 0 or row >= len(self.results):
            return
        r = self.results[row]
        authors = ", ".join(r.get("authors") or [])
        desc = r.get("description") or ""
        if not desc and r.get("key"):
            desc = fetch_description(r.get("key"))
            r["description"] = desc
        if not desc:
            desc = "(açıklama yok)"
        self.detail.setPlainText(
            f"Başlık: {r.get('title','')}\n"
            f"Yazar: {authors}\n"
            f"Dil: {r.get('language','')}\n"
            f"Sayfa: {r.get('page_count') or '?'}\n\n{desc}"
        )
        thumb = r.get("thumbnail")
        if isinstance(thumb, str) and thumb:
            data = download_image(thumb)
            if data:
                pix = QPixmap()
                pix.loadFromData(data)
                self.cover_label.setPixmap(pix.scaledToHeight(76, Qt.SmoothTransformation))
            else:
                self.cover_label.clear()
        else:
            self.cover_label.clear()

    def _apply(self) -> None:
        row = self.results_list.currentRow()
        if row < 0 or row >= len(self.results):
            QMessageBox.information(self, "Seçim yok", "Önce bir sonuç seçin.")
            return
        chosen = self.results[row]
        try:
            backup_existing_output(self.epub_path)
        except Exception:  # noqa: BLE001
            pass
        changes = apply_online_metadata(self.book, chosen, download_cover=True)
        tmp_out = self.epub_path.with_name(self.epub_path.stem + "._om_tmp.epub")
        try:
            pack_epub(self.work_dir, tmp_out)
            # Validate by reopening.
            from core.epub_io import validate_packaged_epub

            errs = validate_packaged_epub(tmp_out)
            if errs:
                tmp_out.unlink(missing_ok=True)
                QMessageBox.warning(self, "Paket hatası", "\n".join(errs))
                return
            tmp_out.replace(self.epub_path)
        except Exception as exc:  # noqa: BLE001
            tmp_out.unlink(missing_ok=True)
            QMessageBox.warning(self, "Uygulanamadı", str(exc))
            return
        QMessageBox.information(
            self,
            "Uygulandı",
            "Metadata güncellendi:\n" + "\n".join(f"• {c}" for c in changes),
        )
        self.accept()

    def reject(self) -> None:
        shutil.rmtree(self.work_dir, ignore_errors=True)
        super().reject()

    def accept(self) -> None:
        shutil.rmtree(self.work_dir, ignore_errors=True)
        super().accept()
