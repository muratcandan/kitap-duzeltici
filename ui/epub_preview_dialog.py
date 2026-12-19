"""Uygulama içi EPUB okuma önizlemesi.

Kitabı geçici bir dizine açar, gerçek XHTML/CSS/görselleri QtWebEngine ile
gösterir.  Kitaplık dışı bir tarayıcıya çıkmadan, düzeltme öncesi ve sonrası
metni okuyabilirsiniz.

Güvenlik: EPUB içeriği güvenilmez kabul edilir.  JavaScript, eklentiler ve
uzak içerik erişimi kapatılır; yalnızca yerel dosyalar gösterilir.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from lxml import etree
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.epub_io import EpubBook, load_epub_dir, parse_xhtml, unpack_epub
from core.spell_detector import iter_text_blocks
from ui.theme import is_dark_mode

try:  # QtWebEngine is optional in some minimal installs.
    from PySide6.QtWebEngineCore import QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    _HAS_WEBENGINE = True
except Exception:  # noqa: BLE001
    QWebEngineSettings = None  # type: ignore[assignment]
    QWebEngineView = None  # type: ignore[assignment]
    _HAS_WEBENGINE = False


def _local(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _epub_type(element: etree._Element) -> str:
    for key, value in element.attrib.items():
        if key.rsplit("}", 1)[-1].lower() == "type":
            return value.lower()
    return ""


def _heading_text(path: Path) -> str:
    try:
        tree = parse_xhtml(path)
    except Exception:  # noqa: BLE001
        return ""
    for element in tree.getroot().iter():
        if _local(element.tag) in {"h1", "h2", "h3"}:
            text = " ".join("".join(element.itertext()).split())
            if text:
                return text
    return ""


def _text_html(book: EpubBook, href: str) -> str:
    """Compact fallback renderer used when QtWebEngine is unavailable."""
    path = book.resolve_href(href)
    if not path.exists():
        return "<p>Dosya bulunamadı.</p>"
    try:
        tree = parse_xhtml(path)
    except Exception:  # noqa: BLE001
        return "<p>Bu bölüm okunamadı.</p>"
    parts: List[str] = []
    for _idx, element, text in iter_text_blocks(tree.getroot()):
        clean = " ".join(text.split())
        if not clean:
            continue
        tag = _local(element.tag)
        escaped = (
            clean.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        if tag in {"h1", "h2", "h3", "h4"}:
            parts.append(f"<h3>{escaped}</h3>")
        else:
            parts.append(f"<p>{escaped}</p>")
    if not parts:
        return "<p>Bu belgede metin bulunamadı.</p>"
    return "".join(parts)


class EpubPreviewDialog(QDialog):
    """A lightweight in-app EPUB reader for source/output comparison."""

    def __init__(
        self,
        variants: Sequence[Tuple[str, Path]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("EPUB önizleme")
        self.resize(1120, 760)
        self._variants = list(variants)
        self._tmp_root = Path(tempfile.mkdtemp(prefix="epub_preview_"))
        self._loaded: dict[str, tuple[EpubBook, Path]] = {}
        self._chapters: List[Tuple[str, str, str]] = []  # label, rel path, anchor
        self._current_index = -1
        self._build()

    # ---------- lazy load ----------
    def _load_variant(self, index: int) -> Optional[EpubBook]:
        if index < 0 or index >= len(self._variants):
            return None
        _label, path = self._variants[index]
        key = str(path)
        if key in self._loaded:
            book, _work = self._loaded[key]
        else:
            work = self._tmp_root / f"v{index}"
            try:
                book = unpack_epub(path, work)
            except Exception as exc:  # noqa: BLE001
                self.info.setText(f"EPUB açılamadı: {exc}")
                return None
            self._loaded[key] = (book, work)
        self._chapters = self._collect_chapters(book)
        self._fill_chapter_list()
        return book

    def _collect_chapters(self, book: EpubBook) -> List[Tuple[str, str, str]]:
        nav = self._nav_items(book)
        if nav:
            return nav
        chapters: List[Tuple[str, str, str]] = []
        for href in book.spine_hrefs():
            path = book.resolve_href(href)
            if not path.exists():
                continue
            try:
                rel = path.relative_to(book.work_dir).as_posix()
            except ValueError:
                rel = href
            title = _heading_text(path) or Path(href).stem
            chapters.append((title, rel, ""))
        return chapters

    def _nav_items(self, book: EpubBook) -> List[Tuple[str, str, str]]:
        if not book.nav_id or book.nav_id not in book.manifest:
            return []
        nav_href = book.manifest[book.nav_id].href
        nav_path = book.resolve_href(nav_href)
        if not nav_path.exists():
            return []
        try:
            tree = parse_xhtml(nav_path)
        except Exception:  # noqa: BLE001
            return []
        items: List[Tuple[str, str, str]] = []
        for element in tree.getroot().iter():
            if _local(element.tag) != "nav":
                continue
            if "toc" not in _epub_type(element).split():
                continue
            for anchor in element.iter():
                if _local(anchor.tag) != "a":
                    continue
                href = anchor.get("href", "")
                if not href or "://" in href or href.startswith(("mailto:", "tel:")):
                    continue
                label = " ".join("".join(anchor.itertext()).split())
                if not label:
                    continue
                target, _, fragment = href.partition("#")
                target_path = (
                    (nav_path.parent / target).resolve()
                    if target
                    else nav_path.resolve()
                )
                try:
                    rel = target_path.relative_to(book.work_dir).as_posix()
                except ValueError:
                    continue
                if not (book.work_dir / rel).exists():
                    continue
                items.append((label, rel, fragment))
            if items:
                break
        return items

    # ---------- UI ----------
    def _build(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.variant_combo = QComboBox()
        for label, _path in self._variants:
            self.variant_combo.addItem(label)
        self.variant_combo.currentIndexChanged.connect(self._variant_changed)
        self.info = QLabel()
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        self.reading_mode = QCheckBox("Okuma görünümü")
        self.reading_mode.setChecked(True)
        self.reading_mode.setToolTip(
            "Kitabın kendi CSS'ini korur; yalnızca satır genişliğini ve görsel "
            "boyutlarını okunaklı hâle getirir."
        )
        self.reading_mode.stateChanged.connect(lambda _state: self._reload())
        top.addWidget(QLabel("Sürüm:"))
        top.addWidget(self.variant_combo)
        top.addWidget(self.info, 1)
        top.addWidget(self.reading_mode)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        left_label = QLabel("İçindekiler")
        left_label.setObjectName("hint")
        left_layout.addWidget(left_label)
        self.chapter_list = QListWidget()
        self.chapter_list.setMinimumWidth(230)
        self.chapter_list.currentRowChanged.connect(self._chapter_changed)
        left_layout.addWidget(self.chapter_list, 1)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        nav_row = QHBoxLayout()
        self.prev_btn = QPushButton("‹ Önceki")
        self.prev_btn.setToolTip("Önceki bölümü aç")
        self.prev_btn.clicked.connect(lambda: self._step(-1))
        self.next_btn = QPushButton("Sonraki ›")
        self.next_btn.setToolTip("Sonraki bölümü aç")
        self.next_btn.clicked.connect(lambda: self._step(1))
        self.chapter_label = QLabel()
        self.chapter_label.setStyleSheet("font-weight: 600;")
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.next_btn)
        nav_row.addWidget(self.chapter_label, 1)
        right_layout.addLayout(nav_row)

        if _HAS_WEBENGINE:
            self.view = QWebEngineView()
            settings = self.view.settings()
            settings.setAttribute(QWebEngineSettings.JavascriptEnabled, False)
            settings.setAttribute(QWebEngineSettings.PluginsEnabled, False)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
            self.view.loadFinished.connect(self._on_load_finished)
        else:
            self.view = QTextBrowser()  # type: ignore[assignment]
            self.view.setOpenExternalLinks(False)
        right_layout.addWidget(self.view, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260, 820])
        layout.addWidget(splitter, 1)

        self.setLayout(layout)
        self._variant_changed(0)

    def _variant_changed(self, index: int) -> None:
        if not self._variants:
            return
        book = self._load_variant(index)
        if book is None:
            return
        if self._chapters:
            self.chapter_list.setCurrentRow(0)
            self._chapter_changed(0)
        else:
            self.info.setText("Bu EPUB'ta okunacak bölüm bulunamadı.")

    def _fill_chapter_list(self) -> None:
        self.chapter_list.blockSignals(True)
        self.chapter_list.clear()
        for label, _rel, _anchor in self._chapters:
            item = QListWidgetItem(label)
            item.setToolTip(label)
            self.chapter_list.addItem(item)
        self.chapter_list.blockSignals(False)
        self.info.setText(
            f"{len(self._chapters)} bölüm · yerel dosyalar, JavaScript kapalı"
        )

    def _chapter_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._chapters):
            return
        self._current_index = row
        self.prev_btn.setEnabled(row > 0)
        self.next_btn.setEnabled(row < len(self._chapters) - 1)
        label, rel, anchor = self._chapters[row]
        self.chapter_label.setText(label)
        book = self._current_book()
        if book is None:
            return
        path = book.work_dir / rel
        url = QUrl.fromLocalFile(str(path))
        if anchor:
            url.setFragment(anchor)
        self._load_url(url)

    def _current_book(self) -> Optional[EpubBook]:
        index = self.variant_combo.currentIndex()
        if index < 0 or index >= len(self._variants):
            return None
        entry = self._loaded.get(str(self._variants[index][1]))
        return entry[0] if entry else None

    def _load_url(self, url: QUrl) -> None:
        if _HAS_WEBENGINE:
            self.view.setUrl(url)
            return
        book = self._current_book()
        row = self.chapter_list.currentRow()
        if book is not None and 0 <= row < len(self._chapters):
            _label, rel, _anchor = self._chapters[row]
            self.view.setHtml(_text_html(book, rel))

    def _on_load_finished(self, ok: bool) -> None:
        if ok and self.reading_mode.isChecked():
            self._install_reading_style()

    def _install_reading_style(self) -> None:
        if not _HAS_WEBENGINE:
            return
        dark = is_dark_mode()
        bg = "#16191f" if dark else "#fbfaf7"
        fg = "#e7ebf1" if dark else "#1d232b"
        source = (
            "(function(){"
            "var existing=document.querySelector('style[data-kitap-fixer]');"
            "if(existing){existing.remove();}"
            "var s=document.createElement('style');"
            "s.setAttribute('data-kitap-fixer','1');"
            "s.textContent='html{background:%s !important;}"
            "body{max-width:780px !important;margin:0 auto !important;"
            "padding:28px 34px 48px !important;line-height:1.65 !important;"
            "background:%s !important;color:%s !important;"
            "font-family:Georgia,\"Iowan Old Style\",serif !important;}"
            "img{max-width:100%% !important;height:auto !important;}"
            "pre{white-space:pre-wrap !important;}';"
            "document.documentElement.appendChild(s);"
            "})();"
        ) % (bg, bg, fg)
        self.view.page().runJavaScript(source)

    def _reload(self) -> None:
        if 0 <= self._current_index < len(self._chapters):
            self._chapter_changed(self._current_index)

    def _step(self, delta: int) -> None:
        new_row = self.chapter_list.currentRow() + delta
        if 0 <= new_row < self.chapter_list.count():
            self.chapter_list.setCurrentRow(new_row)

    # ---------- cleanup ----------
    def closeEvent(self, event) -> None:  # noqa: N802
        shutil.rmtree(self._tmp_root, ignore_errors=True)
        super().closeEvent(event)
