"""Where the app keeps its own files (config, dictionary, backups).

Kept in `core/` so the CLI and the desktop app agree, and so tests can point
everything at a temporary directory with EPUB_FIXER_DATA_DIR.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir() -> Path:
    override = os.environ.get("EPUB_FIXER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return base / "KitapDuzeltici"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "KitapDuzeltici"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kitap-duzeltici"


def user_dictionary_path() -> Path:
    return app_data_dir() / "user_dictionary.json"


def output_history_path() -> Path:
    return app_data_dir() / "output_history.json"


def backups_dir() -> Path:
    return app_data_dir() / "backups"
