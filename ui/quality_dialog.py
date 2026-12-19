from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from core.quality import inspect_epub


class QualityDialog(QDialog):
    def __init__(self, epub_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("EPUB kalite raporu")
        self.resize(560, 360)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<b>{epub_path.name}</b>"))
        result = inspect_epub(epub_path)
        status = "Kalite kontrolü başarılı" if result["valid"] else "Uyarılar bulundu"
        label = QLabel(f"{status}\nDosya sayısı: {result['files']} · Görsel: {result['images']}")
        label.setWordWrap(True)
        layout.addWidget(label)
        if result["errors"]:
            details = QLabel("\n".join(f"• {e}" for e in result["errors"][:20]))
            details.setWordWrap(True)
            layout.addWidget(details, 1)
        else:
            layout.addWidget(QLabel("mimetype, container, manifest, spine ve XML yapısı kontrol edildi."), 1)
        close = QPushButton("Kapat")
        close.clicked.connect(self.accept)
        layout.addWidget(close)
