"""Entry point for the desktop app."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import MainWindow  # noqa: E402
from ui.config_store import load_config  # noqa: E402
from ui.theme import apply_theme, set_font_scale, set_theme_mode  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Kitap Düzeltici")
    config = load_config()
    set_theme_mode(config.theme)
    set_font_scale(config.font_scale)
    apply_theme(app)
    window = MainWindow(app)
    window.show()
    window.raise_()
    window.activateWindow()

    # macOS: terminalden başlatıldığında pencere diğer uygulamaların arkasında
    # kalabiliyor. Uygulamayı öne al.
    if sys.platform == "darwin":
        try:
            from AppKit import NSApplication, NSApplicationActivationPolicyRegular

            NSApplication.sharedApplication().setActivationPolicy_(
                NSApplicationActivationPolicyRegular
            )
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
