from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTextEdit,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from core.ollama_setup import (
    RECOMMENDED_MODELS,
    find_ollama_binary,
    list_local_models,
    pull_model,
    server_reachable,
    start_server,
)
from core.models import AppConfig


class _PullThread(QThread):
    progress = Signal(str)
    done = Signal(bool)

    def __init__(self, binary: str, model: str) -> None:
        super().__init__()
        self.binary = binary
        self.model = model

    def run(self) -> None:
        ok = pull_model(self.binary, self.model, lambda line: self.progress.emit(line))
        self.done.emit(ok)


class OllamaWizard(QWizard):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Yerel model (Ollama) kurulum sihirbazı")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setMinimumSize(560, 420)

        self.binary: str | None = find_ollama_binary()
        self.base_url = "http://localhost:11434"
        self.chosen_model: str = ""

        self.addPage(self._page_install())
        self.addPage(self._page_server())
        self.addPage(self._page_model())
        self.addPage(self._page_done())

    # ---------- page 1: install ----------
    def _page_install(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("1. Ollama kurulu mu?")
        layout = QVBoxLayout(page)

        self.install_status = QLabel()
        self.install_status.setWordWrap(True)
        layout.addWidget(self.install_status)

        self._refresh_install_status()

        btn = QPushButton("Yeniden kontrol et")
        btn.clicked.connect(self._refresh_install_status)
        layout.addWidget(btn)

        link = QLabel(
            'Kurulu değilse: <a href="https://ollama.com/download">ollama.com/download</a> '
            "adresinden işletim sisteminize uygun kurulumu yapın, sonra "
            "'Yeniden kontrol et' deyin."
        )
        link.setOpenExternalLinks(True)
        link.setWordWrap(True)
        layout.addWidget(link)

        page.setLayout(layout)
        return page

    def _refresh_install_status(self) -> None:
        self.binary = find_ollama_binary()
        if self.binary:
            self.install_status.setText(f"✅ Ollama bulundu: {self.binary}")
        else:
            self.install_status.setText("❌ Ollama bulunamadı. Lütfen kurun.")

    # ---------- page 2: server ----------
    def _page_server(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("2. Sunucu çalışıyor mu?")
        layout = QVBoxLayout(page)

        self.server_status = QLabel()
        self.server_status.setWordWrap(True)
        layout.addWidget(self.server_status)

        btn_check = QPushButton("Durumu kontrol et")
        btn_check.clicked.connect(self._refresh_server_status)
        layout.addWidget(btn_check)

        btn_start = QPushButton("Sunucuyu başlat")
        btn_start.clicked.connect(self._start_server)
        layout.addWidget(btn_start)

        layout.addWidget(QLabel("Sunucu elle başlatmak için terminalde: ollama serve"))
        page.setLayout(layout)
        self._refresh_server_status()
        return page

    def _refresh_server_status(self) -> None:
        if server_reachable(self.base_url):
            self.server_status.setText("✅ Sunucu erişilebilir (localhost:11434).")
        else:
            self.server_status.setText("❌ Sunucu erişilemiyor.")

    def _start_server(self) -> None:
        if not self.binary:
            self.server_status.setText("❌ Önce Ollama'yı kurun.")
            return
        self.server_status.setText("Sunucu başlatılıyor…")
        ok = start_server(self.binary)
        if ok:
            self.server_status.setText("✅ Sunucu başlatıldı.")
        else:
            self.server_status.setText("❌ Sunucu başlatılamadı. Terminalde 'ollama serve' deneyin.")

    # ---------- page 3: model ----------
    def _page_model(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("3. Bir model seçin")
        layout = QVBoxLayout(page)

        layout.addWidget(QLabel("Yerel modeller:"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        layout.addWidget(self.model_combo)

        self._refresh_models()

        btn_refresh = QPushButton("Listeyi yenile")
        btn_refresh.clicked.connect(self._refresh_models)
        layout.addWidget(btn_refresh)

        layout.addWidget(QLabel("Önerilen modeller (indirilmemişse):"))
        self.recommended_combo = QComboBox()
        for name, desc in RECOMMENDED_MODELS:
            self.recommended_combo.addItem(f"{name}  —  {desc}", name)
        layout.addWidget(self.recommended_combo)

        self.pull_btn = QPushButton("Seçili önerilen modeli indir")
        self.pull_btn.clicked.connect(self._pull_recommended)
        layout.addWidget(self.pull_btn)

        self.pull_progress = QProgressBar()
        self.pull_progress.setRange(0, 0)
        self.pull_progress.setVisible(False)
        layout.addWidget(self.pull_progress)

        self.pull_log = QTextEdit()
        self.pull_log.setReadOnly(True)
        self.pull_log.setFixedHeight(90)
        layout.addWidget(self.pull_log)

        page.setLayout(layout)
        return page

    def _refresh_models(self) -> None:
        models = list_local_models(self.base_url)
        self.model_combo.clear()
        for m in models:
            self.model_combo.addItem(m)
        if not models:
            self.model_combo.addItem("qwen2.5:7b")
        self.model_combo.setCurrentIndex(0)

    def _pull_recommended(self) -> None:
        if not self.binary:
            self.pull_log.append("Ollama bulunamadı.")
            return
        model = self.recommended_combo.currentData()
        if not model:
            return
        self.pull_btn.setEnabled(False)
        self.pull_progress.setVisible(True)
        self.pull_log.append(f"İndiriliyor: {model}…")
        self._pull_thread = _PullThread(self.binary, model)
        self._pull_thread.progress.connect(lambda line: self.pull_log.append(line))
        self._pull_thread.done.connect(self._pull_done)
        self._pull_thread.start()

    def _pull_done(self, ok: bool) -> None:
        self.pull_btn.setEnabled(True)
        self.pull_progress.setVisible(False)
        if ok:
            self.pull_log.append("✅ İndirme tamamlandı.")
            self._refresh_models()
            idx = self.model_combo.findText(self.recommended_combo.currentData())
            if idx >= 0:
                self.model_combo.setCurrentIndex(idx)
        else:
            self.pull_log.append("❌ İndirme başarısız. Disk alanı / ağ kontrol edin.")

    # ---------- page 4: done ----------
    def _page_done(self) -> None:
        page = QWizardPage()
        page.setTitle("4. Tamamlandı")
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Yerel model kullanıma hazır. 'Son' deyince ayarlar kaydedilir."))
        page.setLayout(layout)
        return page

    def chosen_model_name(self) -> str:
        return self.model_combo.currentText().strip() or "qwen2.5:7b"

    def apply_to_config(self, config) -> None:
        config.provider = "ollama"
        config.base_url = self.base_url
        config.model = self.chosen_model_name()
        config.api_key = ""
        config.batch_size = 5


def run_wizard(parent=None) -> bool:
    """Runs the wizard modally. Returns True if the user finished it."""
    wizard = OllamaWizard(parent)
    if wizard.exec() == QWizard.Accepted:
        return True
    return False
