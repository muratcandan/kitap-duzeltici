from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.diff import build_diff_html
from core.epub_io import unpack_epub
from ui.theme import is_dark_mode


class DiffDialog(QDialog):
    def __init__(self, original: Path, corrected: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Fark görünümü (orijinal → düzeltilmiş)")
        self.resize(1180, 640)

        self._tmp = Path(tempfile.mkdtemp(prefix="diff_"))
        self._orig_dir = self._tmp / "orig"
        self._corr_dir = self._tmp / "corr"
        orig_book = unpack_epub(original, self._orig_dir)
        corr_book = unpack_epub(corrected, self._corr_dir)

        left_html, right_html, changed = build_diff_html(
            orig_book, corr_book, dark=is_dark_mode()
        )

        layout = QVBoxLayout()
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        info = QLabel(
            f"Değişen paragraf: {changed}. "
            "Sarı = değiştirilen kelime, kırmızı üstü çizili = silinen, yeşil = eklenen."
        )
        info.setObjectName("hint")
        info.setWordWrap(True)
        layout.addWidget(info)

        cols = QHBoxLayout()
        left_box = QVBoxLayout()
        left_box.addWidget(QLabel("Orijinal"))
        self.left = QTextBrowser()
        self.left.setHtml(left_html)
        left_box.addWidget(self.left, 1)
        cols.addLayout(left_box, 1)

        right_box = QVBoxLayout()
        right_box.addWidget(QLabel("Düzeltilmiş"))
        self.right = QTextBrowser()
        self.right.setHtml(right_html)
        right_box.addWidget(self.right, 1)
        cols.addLayout(right_box, 1)

        layout.addLayout(cols, 1)
        self.setLayout(layout)

        # Synchronized scrolling.
        self.left.verticalScrollBar().valueChanged.connect(self.right.verticalScrollBar().setValue)
        self.right.verticalScrollBar().valueChanged.connect(self.left.verticalScrollBar().setValue)

    def closeEvent(self, event) -> None:  # noqa: N802
        shutil.rmtree(self._tmp, ignore_errors=True)
        super().closeEvent(event)
