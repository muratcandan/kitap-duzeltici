"""Persists user settings between runs.

Credentials (API keys) are stored in the OS keyring when available (``keyring``
package or macOS Keychain via ``security``), leaving ``config.json`` free of
plaintext secrets. When no OS keyring is available—or when ``EPUB_FIXER_DATA_DIR``
isolates a test run—it falls back to ``config.json`` with ``0600`` permissions.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from core.models import AppConfig
from core.paths import app_data_dir as config_dir

_KEYRING_SERVICE = "KitapDuzeltici"


def config_path() -> Path:
    return config_dir() / "config.json"


def _use_os_keyring() -> bool:
    # Keep test runs isolated from the user's real OS keyring.
    return not os.environ.get("EPUB_FIXER_DATA_DIR", "").strip()


def _keyring_account(provider: str) -> str:
    return f"api_key:{provider or 'default'}"


def _read_keyring_secret(provider: str) -> Optional[str]:
    if not _use_os_keyring():
        return None
    account = _keyring_account(provider)
    try:
        import keyring  # type: ignore[import-not-found]

        val = keyring.get_password(_KEYRING_SERVICE, account)
        return val if val is not None else None
    except Exception:  # noqa: BLE001
        pass

    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                [
                    "/usr/bin/security",
                    "find-generic-password",
                    "-s",
                    _KEYRING_SERVICE,
                    "-a",
                    account,
                    "-w",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                return proc.stdout.rstrip("\r\n")
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _write_keyring_secret(provider: str, secret: str) -> bool:
    if not _use_os_keyring():
        return False
    account = _keyring_account(provider)
    try:
        import keyring  # type: ignore[import-not-found]

        if secret:
            keyring.set_password(_KEYRING_SERVICE, account, secret)
        else:
            try:
                keyring.delete_password(_KEYRING_SERVICE, account)
            except Exception:  # noqa: BLE001
                pass
        return True
    except Exception:  # noqa: BLE001
        pass

    if sys.platform == "darwin":
        try:
            if secret:
                proc = subprocess.run(
                    [
                        "/usr/bin/security",
                        "add-generic-password",
                        "-U",
                        "-s",
                        _KEYRING_SERVICE,
                        "-a",
                        account,
                        "-w",
                        secret,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                return proc.returncode == 0
            subprocess.run(
                [
                    "/usr/bin/security",
                    "delete-generic-password",
                    "-s",
                    _KEYRING_SERVICE,
                    "-a",
                    account,
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def load_config() -> AppConfig:
    path = config_path()
    if not path.exists():
        return AppConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return AppConfig()
    known = {f for f in AppConfig.__dataclass_fields__}
    cfg = AppConfig(**{k: v for k, v in data.items() if k in known})
    if not cfg.api_key:
        secret = _read_keyring_secret(cfg.provider)
        if secret:
            cfg.api_key = secret
    return cfg


def save_config(config: AppConfig) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(config)
    if _write_keyring_secret(config.provider, config.api_key):
        payload["api_key"] = ""
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
