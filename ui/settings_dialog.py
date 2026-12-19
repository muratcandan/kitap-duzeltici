from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from core.keys import diagnose_key
from core.llm_adapter import LLMAdapter
from core.models import AppConfig

PROVIDER_DEFAULTS = {
    "gemini": ("", ""),                      # boş = hesaptaki en uygun model otomatik seçilir
    "deepseek": ("", "https://api.deepseek.com/v1"),
    "claude": ("", ""),
    "openai": ("", ""),
    "ollama": ("", "http://localhost:11434"),
    "custom": ("", "http://localhost:1234/v1"),
}

PROVIDER_HINTS = {
    "custom": (
        "OpenAI uyumlu herhangi bir sunucu. Örnekler:\n"
        "• LM Studio: http://localhost:1234/v1\n"
        "• llama.cpp: http://localhost:8080/v1\n"
        "• OpenRouter: https://openrouter.ai/api/v1\n"
        "• vLLM / yerel ağ geçidi: http://sunucu:8000/v1"
    ),
}


class ModelListThread(QThread):
    done = Signal(list, str)  # (modeller, en iyi seçim)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config

    def run(self) -> None:
        import asyncio

        adapter = LLMAdapter(self.config)
        try:
            models = asyncio.run(adapter.list_models())
            best = adapter.pick_best_model(models)
            self.done.emit(models, best)
        except Exception as exc:  # noqa: BLE001
            self.done.emit([], f"SORUN::{exc}")


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ayarlar")
        self.setMinimumWidth(480)
        self.config = config
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout()

        llm_form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItems(["gemini", "deepseek", "claude", "openai", "ollama", "custom"])
        self.provider.setCurrentText(self.config.provider)
        self.provider.currentTextChanged.connect(self._provider_changed)

        self.model = QComboBox()
        self.model.setEditable(True)
        if self.config.model:
            self.model.addItem(self.config.model)
            self.model.setCurrentText(self.config.model)
        self.model.lineEdit().setPlaceholderText("Boş bırakın → otomatik seçilir")

        self.btn_models = QPushButton("Modelleri Getir")
        self.btn_models.setToolTip("API anahtarıyla hesabınızdaki modelleri listeler")
        self.btn_models.clicked.connect(self.fetch_models)

        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.btn_models)

        self.model_hint = QLabel("Anahtarı girin, ardından 'Modelleri Getir' deyin.")
        self.model_hint.setObjectName("hint")
        self.model_hint.setWordWrap(True)

        self.api_key = QLineEdit(self.config.api_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Bulut modeller için gerekli")

        self.base_url = QLineEdit(self.config.base_url)
        self.base_url.setPlaceholderText("Ollama: http://localhost:11434")

        self.remember = QCheckBox("API anahtarını bu bilgisayarda sakla")
        self.remember.setChecked(bool(self.config.api_key))

        llm_form.addRow("Sağlayıcı:", self.provider)
        llm_form.addRow("Model:", model_row)
        llm_form.addRow("", self.model_hint)
        self.fast_model = QLineEdit(self.config.fast_model)
        self.fast_model.setPlaceholderText("Ollama: küçük model (örn. qwen3.5:4b), isteğe bağlı")
        llm_form.addRow("Hızlı yerel model:", self.fast_model)
        llm_form.addRow("API Anahtarı:", self.api_key)
        llm_form.addRow("Sunucu adresi:", self.base_url)
        llm_form.addRow("", self.remember)
        layout.addLayout(llm_form)

        scan_form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItems(["economic", "deep"])
        self.mode.setCurrentText(self.config.scan_mode)
        self.batch_size = QSpinBox()
        self.batch_size.setRange(5, 60)
        self.batch_size.setValue(self.config.batch_size)
        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 12)
        self.concurrency.setValue(self.config.max_concurrency)
        self.cloud_token_limit = QSpinBox()
        self.cloud_token_limit.setRange(0, 2_000_000)
        self.cloud_token_limit.setSingleStep(1000)
        self.cloud_token_limit.setValue(self.config.cloud_token_limit)
        self.cloud_token_limit.setSpecialValueText("Sınırsız")
        self.cloud_send_context = QCheckBox("Bulut modeline cümle bağlamını gönder")
        self.cloud_send_context.setChecked(self.config.cloud_send_context)
        self.cloud_send_context.setToolTip(
            "Kapatılırsa cümle metni buluta gönderilmez; yalnızca kelime ve adaylar paylaşılır."
        )

        self.fix_hyphen = QCheckBox("Satır sonu tirelemelerini onar")
        self.fix_hyphen.setChecked(self.config.fix_hyphenation)
        self.strip_pages = QCheckBox("Sayfa numaralarını temizle")
        self.strip_pages.setChecked(self.config.strip_page_numbers)

        scan_form.addRow("Tarama modu:", self.mode)
        scan_form.addRow("Paket boyutu:", self.batch_size)
        scan_form.addRow("Paralel istek:", self.concurrency)
        scan_form.addRow("Bulut token sınırı:", self.cloud_token_limit)
        scan_form.addRow("", self.cloud_send_context)
        scan_form.addRow("", self.fix_hyphen)
        scan_form.addRow("", self.strip_pages)
        layout.addLayout(scan_form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)

    def _validate_and_accept(self) -> None:
        provider = self.provider.currentText()
        raw = self.api_key.text()
        cleaned, warnings = diagnose_key(provider, raw)
        self.api_key.setText(cleaned)

        if provider == "ollama":
            self.accept()
            return

        if provider == "custom" and not self.base_url.text().strip():
            QMessageBox.warning(
                self,
                "Sunucu adresi gerekli",
                "Özel/uyumlu sunucu için Sunucu adresi alanını doldurun "
                "(ör. http://localhost:1234/v1).",
            )
            return

        if provider == "custom":
            self.accept()
            return

        if not cleaned:
            QMessageBox.warning(self, "Anahtar bekleniyor", "API anahtarı boş görünüyor.")
            return

        if warnings:
            text = "Anahtarınızla ilgili şüpheler:\n\n" + "\n".join(f"• {w}" for w in warnings)
            text += "\n\nYine de kaydetmek istiyor musunuz?"
            answer = QMessageBox.warning(
                self,
                "Anahtar kontrolü",
                text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return

        self.accept()

    def _provider_changed(self, provider: str) -> None:
        default_model, default_url = PROVIDER_DEFAULTS.get(provider, ("", ""))
        # Model alanını boşalt: hesaptan otomatik seçilsin
        self.model.clear()
        if default_model:
            self.model.setCurrentText(default_model)
        self.base_url.setText(default_url)
        self.model_hint.setText(
            PROVIDER_HINTS.get(
                provider,
                "Model alanı boş kalırsa, anahtarınızla hesabınızdaki en uygun model "
                "otomatik seçilir. Listelemek için 'Modelleri Getir'.",
            )
        )

    def fetch_models(self) -> None:
        if self.provider.currentText() != "ollama" and not self.api_key.text().strip():
            QMessageBox.warning(
                self, "Anahtar bekleniyor", "Önce API anahtarını girin."
            )
            return

        probe = AppConfig(
            provider=self.provider.currentText(),  # type: ignore[arg-type]
            api_key=self.api_key.text().strip(),
            model="",
            base_url=self.base_url.text().strip(),
        )
        self.btn_models.setEnabled(False)
        self.btn_models.setText("Getiriliyor…")
        self._thread = ModelListThread(probe)
        self._thread.done.connect(self._models_ready)
        self._thread.start()

    def _models_ready(self, models: list, best: str) -> None:
        self.btn_models.setEnabled(True)
        self.btn_models.setText("Modelleri Getir")

        if best.startswith("SORUN::"):
            QMessageBox.warning(
                self,
                "Model listesi alınamadı",
                "Hesabınıza ulaşılamadı. Anahtar ve internet bağlantısını kontrol edin.\n\n"
                + best[8:],
            )
            self.model_hint.setText(
                "Liste alınamadı ama sorun değil: model alanını boş bırakırsanız "
                "çalışma anında otomatik seçilir. İsterseniz adı elle de yazabilirsiniz "
                "(ör. gemini-3.1-flash-lite / deepseek-chat)."
            )
            return

        if not models:
            self.model_hint.setText("Bu hesapta kullanılabilir model bulunamadı.")
            return

        current = self.model.currentText().strip()
        self.model.clear()
        self.model.addItems(models)
        if current and current in models:
            self.model.setCurrentText(current)
        elif best:
            self.model.setCurrentText(best)
        self.model_hint.setText(
            f"{len(models)} model bulundu. Önerilen: {best or models[0]}"
        )

    def apply_to_config(self) -> AppConfig:
        self.config.provider = self.provider.currentText()  # type: ignore[assignment]
        self.config.model = self.model.currentText().strip()
        self.config.fast_model = self.fast_model.text().strip()
        self.config.api_key, _ = diagnose_key(self.config.provider, self.api_key.text())
        self.config.base_url = self.base_url.text().strip()
        self.config.batch_size = self.batch_size.value()
        self.config.max_concurrency = self.concurrency.value()
        self.config.cloud_token_limit = self.cloud_token_limit.value()
        self.config.cloud_send_context = self.cloud_send_context.isChecked()
        self.config.scan_mode = self.mode.currentText()  # type: ignore[assignment]
        self.config.fix_hyphenation = self.fix_hyphen.isChecked()
        self.config.strip_page_numbers = self.strip_pages.isChecked()
        if not self.remember.isChecked():
            self.config.api_key = ""
        return self.config
