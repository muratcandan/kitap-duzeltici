from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from core.backup import list_history


class HistoryDialog(QDialog):
    """Recent outputs with a safe shortcut to the existing undo operation."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("İşlem geçmişi")
        self.resize(700, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Son oluşturulan EPUB dosyaları"))
        self.items = QListWidget()
        for record in list_history():
            title = record.get("title") or Path(record.get("source", "")).stem
            output = Path(record.get("output", "")).name
            time = record.get("time", "").replace("T", " ")
            item = QListWidgetItem(f"{time}  ·  {title}  →  {output}")
            item.setToolTip(record.get("output", ""))
            self.items.addItem(item)
        if not self.items.count():
            self.items.addItem("Henüz kaydedilmiş işlem yok.")
        layout.addWidget(self.items, 1)
        hint = QLabel("Geri alma, yalnızca en son işlemi ve varsa yedeğini kullanır.")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        undo = QPushButton("Son işlemi geri al")
        undo.setObjectName("secondary")
        undo.clicked.connect(self._undo)
        layout.addWidget(undo)
        close = QPushButton("Kapat")
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    def _undo(self) -> None:
        parent = self.parent()
        if parent is not None and hasattr(parent, "undo_last"):
            parent.undo_last()
            self.accept()
