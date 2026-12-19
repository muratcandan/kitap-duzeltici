"""Small, API-key-free store for per-book processing profiles."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from core.paths import app_data_dir


# Built-in presets deliberately contain no API key.  They only select the
# provider/model and processing knobs; credentials remain in config.json.
BUILTIN_PROFILES: Dict[str, Dict[str, Any]] = {
    "Hızlı ücretsiz": {
        "provider": "ollama",
        "model": "qwen3.5:4b",
        "fast_model": "",
        "base_url": "http://localhost:11434",
        "scan_mode": "economic",
        "batch_size": 60,
        "max_concurrency": 2,
        "rebuild_chapters": True,
        "second_pass": 0,
        "fix_metadata": True,
        "format_headings": True,
        "heading_llm": False,
        "fix_layout": True,
        "fix_links": True,
        "convert_epub3": False,
    },
    "Dengeli": {
        "provider": "ollama",
        "model": "qwen3.5:4b",
        "fast_model": "",
        "base_url": "http://localhost:11434",
        "scan_mode": "deep",
        "batch_size": 40,
        "max_concurrency": 2,
        "rebuild_chapters": True,
        "second_pass": 0,
        "fix_metadata": True,
        "format_headings": True,
        "heading_llm": False,
        "fix_layout": True,
        "fix_links": True,
        "convert_epub3": False,
    },
    "En isabetli": {
        "provider": "ollama",
        "model": "qwen3.5:9b",
        "fast_model": "qwen3.5:4b",
        "base_url": "http://localhost:11434",
        "scan_mode": "deep",
        "batch_size": 25,
        "max_concurrency": 1,
        "rebuild_chapters": True,
        "second_pass": 1,
        "fix_metadata": True,
        "format_headings": True,
        "heading_llm": True,
        "fix_layout": True,
        "fix_links": True,
        "convert_epub3": False,
    },
}


def _path() -> Path:
    return app_data_dir() / "profiles.json"


def load_profiles() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def all_profiles() -> Dict[str, Dict[str, Any]]:
    """Return built-in presets followed by user-created profiles."""
    profiles = dict(BUILTIN_PROFILES)
    profiles.update(load_profiles())
    return profiles


def save_profile(name: str, values: Dict[str, Any]) -> None:
    profiles = load_profiles()
    profiles[name] = values
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profiles, ensure_ascii=False, indent=2), encoding="utf-8")


def delete_profile(name: str) -> None:
    profiles = load_profiles()
    profiles.pop(name, None)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profiles, ensure_ascii=False, indent=2), encoding="utf-8")
