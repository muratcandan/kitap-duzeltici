"""Helpers for the Ollama setup wizard (local, free LLM).

Everything here degrades gracefully: if Ollama is not installed we report it
instead of crashing, and the wizard turns into a step-by-step install guide.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional

import httpx

OLLAMA_DEFAULT_URL = "http://localhost:11434"
RECOMMENDED_MODELS = [
    ("qwen2.5:7b", "Türkçe için iyi, orta boy (4.7 GB)"),
    ("llama3.2:3b", "Hızlı ve hafif (2.0 GB)"),
    ("qwen2.5:14b", "Daha isabetli, büyük (9 GB)"),
]


def find_ollama_binary() -> Optional[str]:
    path = shutil.which("ollama")
    if path:
        return path
    # Common install locations when PATH is not updated yet.
    candidates = []
    if sys.platform == "darwin":
        candidates += ["/usr/local/bin/ollama", "/opt/homebrew/bin/ollama"]
    elif sys.platform == "win32":
        candidates += [r"C:\Program Files\Ollama\ollama.exe"]
    for c in candidates:
        if Path(c).exists():
            return c
    return None


def server_reachable(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 3.0) -> bool:
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{base_url}/api/tags")
            return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def list_local_models(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 5.0) -> List[str]:
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{base_url}/api/tags")
            resp.raise_for_status()
            data = resp.json()
    except Exception:  # noqa: BLE001
        return []
    models = []
    for m in data.get("models", []) or []:
        name = m.get("name")
        if name:
            models.append(name)
    return sorted(models)


def start_server(binary: str) -> bool:
    """Starts `ollama serve` detached. Returns True if it becomes reachable."""
    try:
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            [binary, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
    except Exception:  # noqa: BLE001
        return False
    import time

    for _ in range(20):
        time.sleep(0.5)
        if server_reachable():
            return True
    return False


def pull_model(
    binary: str,
    model: str,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> bool:
    """Runs `ollama pull <model>`, streaming progress lines to progress_cb."""
    try:
        proc = subprocess.Popen(
            [binary, "pull", model],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception:  # noqa: BLE001
        if progress_cb:
            progress_cb("Başlatılamadı.")
        return False
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line and progress_cb:
            progress_cb(line)
    proc.wait()
    return proc.returncode == 0
