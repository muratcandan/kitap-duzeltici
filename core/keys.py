"""API key hygiene and diagnosis.

Users paste keys from chats, PDFs, password managers and screenshots. That
brings invisible characters, quotes, "Bearer " prefixes, masked strings
("sk-ant-...abc") and admin keys that cannot be used for chat. This module
cleans what can be cleaned and explains the rest in plain Turkish.
"""
from __future__ import annotations

from typing import List, Tuple

INVISIBLE_CHARS = "\u200b\u200c\u200d\u2060\ufeff\xa0\u2028\u2029"

EXPECTED_PREFIX = {
    "claude": "sk-ant-",
    "gemini": "AIza",
    "deepseek": "sk-",
    "openai": "sk-",
}

KEY_URL = {
    "claude": "console.anthropic.com → API Keys",
    "gemini": "aistudio.google.com/apikey",
    "deepseek": "platform.deepseek.com → API Keys",
    "openai": "platform.openai.com/api-keys",
}


def normalize_api_key(raw: str) -> str:
    """Removes everything that silently breaks an HTTP header."""
    text = "".join(ch for ch in (raw or "") if ch not in INVISIBLE_CHARS)
    text = text.strip()
    lowered = text.lower()
    if lowered.startswith("bearer "):
        text = text[7:].strip()
    if lowered.startswith("x-api-key:"):
        text = text.split(":", 1)[1].strip()
    text = text.strip().strip('"').strip("'").strip()
    return text


def diagnose_key(provider: str, raw: str) -> Tuple[str, List[str]]:
    """Returns (normalized_key, warnings). Empty warning list means 'looks fine'."""
    normalized = normalize_api_key(raw)
    warnings: List[str] = []

    if not normalized:
        return normalized, ["API anahtarı boş."]

    if normalized != (raw or "").strip():
        warnings.append(
            "Anahtardaki fazladan boşluk/quote/görünmez karakter temizlendi."
        )

    prefix = EXPECTED_PREFIX.get(provider, "")
    if prefix and not normalized.startswith(prefix):
        warnings.append(
            f"Anahtar '{prefix}' ile başlamıyor. {KEY_URL.get(provider, '')} "
            "adresinden yeni bir anahtar oluşturun; anahtarın adını (ID) değil, "
            "bir kez gösterilen gizli değeri kopyalayın."
        )

    if ("..." in normalized) or ("…" in normalized) or ("***" in normalized):
        warnings.append(
            "Anahtar maskelenmiş görünüyor (… veya ***). Tam anahtarı kopyalayın."
        )

    if any(ch.isspace() for ch in normalized):
        warnings.append("Anahtarın içinde boşluk var; kopyalarken bölünmüş olabilir.")

    if provider == "claude" and normalized.startswith("sk-ant-admin"):
        warnings.append(
            "Bu bir Admin API anahtarı; mesaj göndermek için normal "
            "(sk-ant-api...) anahtarı gerekir."
        )

    if provider == "claude" and len(normalized) < 40:
        warnings.append(
            f"Claude anahtarları genellikle 100+ karakterdir, bu anahtar "
            f"{len(normalized)} karakter. Eksik kopyalanmış olabilir."
        )

    if provider == "gemini" and len(normalized) < 30:
        warnings.append(
            f"Gemini anahtarları genellikle 39 karakterdir, bu anahtar "
            f"{len(normalized)} karakter."
        )

    return normalized, warnings


def describe_key(raw: str) -> str:
    """Safe summary that never reveals the secret."""
    key = normalize_api_key(raw)
    if not key:
        return "anahtar yok"
    head = key[:8]
    tail = key[-4:] if len(key) > 12 else ""
    return f"{head}…{tail} ({len(key)} karakter)"
