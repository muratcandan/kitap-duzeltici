"""Verifies model-listing parsers without touching the network."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.llm_adapter import LLMAdapter
from core.models import AppConfig


class _Resp:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.text = str(payload)

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _Client:
    payload = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None):
        return _Resp(self.payload)


GEMINI = {
    "models": [
        {"name": "models/gemini-3.1-flash-lite", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.1-pro", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
    ]
}
OPENAI = {"data": [{"id": "gpt-4o"}, {"id": "gpt-4o-mini"}, {"id": "whisper-1"}]}
OLLAMA = {"models": [{"name": "llama3.2:3b"}, {"name": "qwen2.5:7b"}]}


async def check(provider: str, payload, expected: str, base_url: str = "") -> None:
    _Client.payload = payload
    config = AppConfig(provider=provider, api_key="test", base_url=base_url)  # type: ignore[arg-type]
    adapter = LLMAdapter(config)
    with patch("httpx.AsyncClient", _Client):
        models = await adapter.list_models()
    best = adapter.pick_best_model(models)
    print(f"{provider:9s} modeller={models} -> seçilen={best}")
    assert best == expected, (provider, best, expected)


async def main() -> None:
    await check("gemini", GEMINI, "gemini-3.1-flash-lite")
    await check("openai", OPENAI, "gpt-4o-mini")
    await check("ollama", OLLAMA, "qwen2.5:7b", base_url="http://localhost:11434")
    await check("deepseek", {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]}, "deepseek-chat")
    print("\nMODEL LİSTELEME TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    asyncio.run(main())
