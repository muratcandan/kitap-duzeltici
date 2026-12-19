"""Tests config persistence, keyring integration, and 0600 fallback."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models import AppConfig
import ui.config_store as cs


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="cfg_test_") as tmp:
        prev = os.environ.get("EPUB_FIXER_DATA_DIR")
        os.environ["EPUB_FIXER_DATA_DIR"] = tmp
        try:
            # 1) Fallback to config.json when OS keyring is unavailable
            cfg = AppConfig(provider="gemini", api_key="AIza-test-secret", model="gemini-2.5-flash")
            cs.save_config(cfg)
            raw = cs.config_path().read_text(encoding="utf-8")
            assert "AIza-test-secret" in raw
            if sys.platform != "win32":
                mode = stat.S_IMODE(cs.config_path().stat().st_mode)
                assert mode == 0o600, oct(mode)
            loaded = cs.load_config()
            assert loaded.api_key == "AIza-test-secret"

            # 2) When keyring succeeds, config.json must not hold plaintext secret
            vault = {}

            def fake_write(provider: str, secret: str) -> bool:
                vault[provider] = secret
                return True

            def fake_read(provider: str) -> str:
                return vault.get(provider, "")

            with patch.object(cs, "_write_keyring_secret", side_effect=fake_write), patch.object(
                cs, "_read_keyring_secret", side_effect=fake_read
            ):
                cs.save_config(cfg)
                stored = json.loads(cs.config_path().read_text(encoding="utf-8"))
                assert stored["api_key"] == "", stored
                reloaded = cs.load_config()
                assert reloaded.api_key == "AIza-test-secret"
        finally:
            if prev is None:
                os.environ.pop("EPUB_FIXER_DATA_DIR", None)
            else:
                os.environ["EPUB_FIXER_DATA_DIR"] = prev

    print("YAPILANDIRMA VE ANAHTAR SAKLAMA TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
