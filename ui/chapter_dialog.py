from __future__ import annotations

from typing import List

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import ChapterCandidate

WORDS_PER_MINUTE = 200


class ChapterPreviewDialog(QDialog):
    """Lets the user confirm which detected headings are real Kindle chapters.

    Kindle computes "time left in chapter" per spine document, so an extra
    heading here means the progress bar resets too often. The word counts and
    estimated reading times make that trade-off visible. Real chapters are
    checked by default; section headings are detected (and made bold) but are
    left unchecked so they stay inside their chapter.
    """

    def __init__(self, candidates: List[ChapterCandidate], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bölümleri onayla")
        self.setMinimumSize(680, 520)
        self.candidates = candidates
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Bölüm yapısı · yerel düzeltmeler uygulanmış")
        title.setObjectName("title")
        layout.addWidget(title)

        total_words = sum(c.word_count for c in self.candidates)
        total_minutes = total_words / WORDS_PER_MINUTE if total_words else 0
        avg = (total_minutes / len(self.candidates)) if self.candidates else 0

        self.info = QLabel()
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        self.info.setText(
            f"{len(self.candidates)} başlık bulundu. Toplam {total_words:,} kelime, "
            f"tahmini {total_minutes:.0f} dk okuma. Ortalama bölüm {avg:.1f} dk. "
            "Kindle bölüm süresini bu listeye göre hesaplar; yanlış "
            "bulduklarınızın işaretini kaldırın (ör. sayfa üstbilgileri). "
            "Başlıklardaki güvenli sözlük/OCR ve kelime sınırı düzeltmeleri "
            "burada gösterilir."
        )
        layout.addWidget(self.info)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        chapters_btn = QPushButton("Yalnızca bölümler")
        chapters_btn.clicked.connect(self._select_chapters)
        all_btn = QPushButton("Tümünü seç")
        all_btn.clicked.connect(lambda: self._set_all(Qt.Checked))
        none_btn = QPushButton("Hiçbiri")
        none_btn.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        tools.addWidget(chapters_btn)
        tools.addWidget(all_btn)
        tools.addWidget(none_btn)
        tools.addStretch(1)
        layout.addLayout(tools)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        self.list.setUniformItemSizes(False)
        self.list.setSpacing(6)
        for c in self.candidates:
            minutes = (c.word_count / WORDS_PER_MINUTE) if c.word_count else 0
            kind = "Bölüm" if c.is_chapter else "Başlık"
            label = c.title or "Başlıksız"
            # The visible content is rendered by the custom widget below.
            # Keeping text on the QListWidgetItem as well makes Qt paint a
            # second title over the custom label on some platform styles.
            item = QListWidgetItem("")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if c.selected else Qt.Unchecked)
            item.setData(Qt.UserRole, c.id)
            item.setToolTip(label)

            # A small bar showing relative length.
            bar = QProgressBar()
            bar.setRange(0, max(1, total_words))
            bar.setValue(c.word_count)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            bar.setToolTip(f"{c.word_count:,} kelime")

            name = QLabel(label)
            name.setWordWrap(True)
            meta = QLabel(
                f"{kind} · {c.word_count:,} kelime · ~{minutes:.0f} dk"
            )
            meta.setObjectName("hint")

            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(2, 2, 2, 2)
            holder_layout.setSpacing(2)
            holder_layout.addWidget(name)
            holder_layout.addWidget(meta)
            holder_layout.addWidget(bar)
            holder.setMinimumHeight(62)
            self.list.addItem(item)
            self.list.setItemWidget(item, holder)
            item.setSizeHint(QSize(0, 62))
        self.list.itemChanged.connect(lambda _item: self._update_info())
        layout.addWidget(self.list, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Onayla")
        self.buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Bölümleme yapma")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.setLayout(layout)
        self._update_info()

    def _checked_count(self) -> int:
        return sum(
            1
            for row in range(self.list.count())
            if self.list.item(row).checkState() == Qt.Checked
        )

    def _set_all(self, state: Qt.CheckState) -> None:
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            self.list.item(row).setCheckState(state)
        self.list.blockSignals(False)
        self._update_info()

    def _select_chapters(self) -> None:
        by_id = {c.id: c for c in self.candidates}
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            item = self.list.item(row)
            cand = by_id.get(item.data(Qt.UserRole))
            if cand is not None:
                item.setCheckState(Qt.Checked if cand.is_chapter else Qt.Unchecked)
        self.list.blockSignals(False)
        self._update_info()

    def _update_info(self) -> None:
        total = self.list.count()
        chosen = self._checked_count()
        chosen_words = sum(
            c.word_count
            for c in self.candidates
            if c.id in self._checked_ids()
        )
        chosen_minutes = chosen_words / WORDS_PER_MINUTE if chosen_words else 0
        self.info.setText(
            f"{total} başlık bulundu, {chosen} tanesi ayrı bölüm olacak "
            f"({chosen_words:,} kelime, ~{chosen_minutes:.0f} dk). "
            "Başlıklar her durumda kalınlaştırılır; işaretledikleriniz ayrıca "
            "ayrı dosyaya bölünür."
        )
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(chosen > 0)

    def _checked_ids(self) -> set:
        checked = set()
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.checkState() == Qt.Checked:
                checked.add(item.data(Qt.UserRole))
        return checked

    def selected_candidates(self) -> List[ChapterCandidate]:
        checked_ids = self._checked_ids()
        chosen = []
        for c in self.candidates:
            c.selected = c.id in checked_ids
            if c.selected:
                chosen.append(c)
        return chosen
