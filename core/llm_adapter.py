from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx

from core.keys import KEY_URL, diagnose_key, describe_key
from core.models import AppConfig

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)

PROVIDER_HELP = {
    "deepseek": "platform.deepseek.com → Billing bölümünden bakiye yükleyin.",
    "gemini": "aistudio.google.com/apikey adresinden ücretsiz anahtar alabilirsiniz.",
    "claude": "console.anthropic.com → Plans & Billing bölümünü kontrol edin.",
    "openai": "platform.openai.com → Billing bölümünü kontrol edin.",
    "ollama": "Yerel model ücretsizdir; Ollama'nın çalıştığından emin olun.",
    "custom": "OpenAI uyumlu herhangi bir sunucu: LM Studio, llama.cpp, vLLM, OpenRouter, yerel ağ geçidi.",
}


def friendly_http_error(status: int, body: str, provider: str) -> str:
    """Turns provider error payloads into an instruction the user can act on."""
    help_text = PROVIDER_HELP.get(provider, "")
    lowered = body.lower()

    if status in (401, 403) or "invalid_api_key" in lowered or "authentication" in lowered:
        return (
            f"API anahtarı reddedildi (HTTP {status}).\n"
            f"Anahtarı kontrol edin. {help_text}\n\nSağlayıcı yanıtı: {body}"
        )
    if status == 402 or "insufficient" in lowered or "balance" in lowered or "quota" in lowered:
        return (
            "Hesap bakiyesi yetersiz (HTTP 402).\n"
            f"{help_text}\n"
            "Alternatifler: yerel model (Ollama, ücretsiz) veya Gemini'nin ücretsiz kotası.\n\n"
            f"Sağlayıcı yanıtı: {body}"
        )
    if status == 404 or "not found" in lowered or "not_found" in lowered:
        return (
            f"Model bulunamadı (HTTP 404). Model adını kontrol edin.\n"
            f"Sağlayıcı yanıtı: {body}"
        )
    if status == 429 or "rate" in lowered:
        return (
            f"İstek sınırı aşıldı (HTTP 429).\n"
            "Paralel istek sayısını düşürün (Ayarlar → Paralel istek) ve tekrar deneyin.\n\n"
            f"Sağlayıcı yanıtı: {body}"
        )
    if status == 400:
        return f"Sağlayıcı isteği geçersiz buldu (HTTP 400).\nSağlayıcı yanıtı: {body}"
    return f"API Hatası (HTTP {status}).\nSağlayıcı yanıtı: {body}"


@dataclass
class LLMResponse:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    load_ms: int = 0
    prompt_eval_ms: int = 0
    eval_ms: int = 0


def extract_json_payload(raw_text: str) -> Any:
    text = raw_text.strip()
    m = JSON_FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()

    # Find first '[' or '{' if model added preamble
    first_bracket = min(
        [idx for idx in (text.find("["), text.find("{")) if idx != -1],
        default=-1,
    )
    if first_bracket > 0:
        text = text[first_bracket:]

    last_square = text.rfind("]")
    last_curly = text.rfind("}")
    last_end = max(last_square, last_curly)
    if last_end != -1:
        text = text[: last_end + 1]

    return json.loads(text)


class LLMAdapter:
    def __init__(self, config: AppConfig, timeout: float = 0.0) -> None:
        self.config = config
        if timeout and timeout > 0:
            self.timeout = timeout
        elif config.provider == "ollama":
            self.timeout = 300.0
        else:
            self.timeout = 90.0
        self._models_cache: Optional[List[str]] = None
        # Reuse one HTTP connection pool across batches for all providers to
        # avoid repeated TLS handshakes and socket setup overhead.
        self._http_client: Optional[httpx.AsyncClient] = None
        # Clean invisible characters/quotes that break the auth header
        cleaned, self.key_warnings = diagnose_key(config.provider, config.api_key)
        self.config.api_key = cleaned

    def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                timeout=self.timeout,
                limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
            )
        return self._http_client

    async def aclose(self) -> None:
        """Release the shared HTTP client pool after a job finishes."""
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    async def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        max_retries: int = 3,
    ) -> LLMResponse:
        if not self.config.model:
            self.config.model = await self.resolve_model()
        last_err: Optional[Exception] = None
        for attempt in range(max_retries):
            try:
                if self.config.provider == "claude":
                    return await self._call_claude(system_prompt, user_prompt)
                elif self.config.provider == "openai":
                    return await self._call_openai_compat(
                        base_url=self.config.base_url or "https://api.openai.com/v1",
                        api_key=self.config.api_key,
                        model=self.config.model or "gpt-4o-mini",
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )
                elif self.config.provider == "ollama":
                    return await self._call_ollama(
                        base_url=self.config.base_url or "http://localhost:11434",
                        model=self.config.model or "qwen2.5:7b",
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )
                elif self.config.provider == "deepseek":
                    return await self._call_openai_compat(
                        base_url=self.config.base_url or "https://api.deepseek.com/v1",
                        api_key=self.config.api_key,
                        model=self.config.model or "deepseek-chat",
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )
                elif self.config.provider == "custom":
                    if not self.config.base_url:
                        raise RuntimeError(
                            "Özel sunucu için Sunucu adresi gerekli "
                            "(ör. http://localhost:1234/v1)."
                        )
                    return await self._call_openai_compat(
                        base_url=self.config.base_url,
                        api_key=self.config.api_key or "not-needed",
                        model=self.config.model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )
                elif self.config.provider == "gemini":
                    return await self._call_gemini(system_prompt, user_prompt)
                else:
                    raise ValueError(f"Desteklenmeyen sağlayıcı: {self.config.provider}")
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                body = exc.response.text[:300]
                if status in (401, 403, 402):
                    # Do not retry: credentials or money will not appear on their own
                    raise RuntimeError(self._auth_error(status, body)) from exc
                last_err = exc
                if status in (429, 500, 502, 503, 529) and attempt < max_retries - 1:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                raise RuntimeError(
                    friendly_http_error(status, body, self.config.provider)
                ) from exc
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                last_err = exc
                if attempt < max_retries - 1:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                raise RuntimeError(f"Bağlantı/Zaman aşımı hatası: {exc}") from exc

        raise RuntimeError(f"LLM isteği başarısız oldu: {last_err}")

    async def _call_claude(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        api_key = self.config.api_key.strip()
        if not api_key:
            raise RuntimeError("Claude API anahtarı boş.")
        base = (self.config.base_url or "https://api.anthropic.com").rstrip("/")
        url = f"{base}/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": self.config.model or "claude-3-5-haiku-latest",
            "max_tokens": 2048,
            "temperature": 0.0,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        client = self._get_client()
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

        content_blocks = data.get("content", [])
        text = "".join(b.get("text", "") for b in content_blocks if b.get("type") == "text")
        usage = data.get("usage", {})
        return LLMResponse(
            text=text,
            tokens_in=int(usage.get("input_tokens", 0)),
            tokens_out=int(usage.get("output_tokens", 0)),
        )

    async def _call_ollama(
        self,
        base_url: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> LLMResponse:
        """Ollama'nın yerel /api/chat uç noktasını kullanır.

        ``think: false`` yalnızca yerel uç noktada gerçekten uygulanır; OpenAI
        uyumlu /v1 katmanı bu alanı yok saydığı için düşünme modelleri
        (qwen3 vb.) her istekte onlarca saniye düşünüp zaman aşımına düşüyordu.
        """
        base = base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        url = f"{base}/api/chat"
        # The response is a compact list of {id, fix} records. Size the
        # ceiling from the batch count so a large batch cannot be cut off in
        # the middle of a JSON string. This is a maximum, not a reservation:
        # Ollama still stops as soon as the JSON is complete.
        item_count = max(1, user_prompt.count('"id"'))
        # OCR cevabı yalnızca kısa {id, fix} kayıtlarından oluşur. Küçük bir
        # başlangıç tavanı, çok sayıdaki pakette gereksiz üretim bütçesini
        # azaltır; kesilme olursa aşağıdaki retry 4096'ya çıkarır.
        num_predict = max(384, min(2048, 160 + item_count * 24))
        # Dynamically size num_ctx to avoid allocating oversized KV cache
        # buffers for small prompts on local hardware.
        est_prompt_tokens = int((len(system_prompt) + len(user_prompt)) / 2.8) + num_predict + 256
        max_ctx = max(2048, int(self.config.ollama_num_ctx or 4096))
        if est_prompt_tokens <= 2048:
            dynamic_ctx = 2048
        elif est_prompt_tokens <= 3072:
            dynamic_ctx = min(max_ctx, 3072)
        else:
            dynamic_ctx = max_ctx
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            # Ollama thinking-capable models default to thinking=true.  This
            # OCR task only needs a short JSON decision, so explicitly disable
            # the reasoning trace on every request.
            "think": False,
            "format": "json",
            # Keep the model warm between batches; loading a 4–8 GB model for
            # every request is much slower and does not improve quality.
            "keep_alive": "30m",
            "options": {
                "temperature": 0,
                "num_predict": num_predict,
                "num_ctx": dynamic_ctx,
            },
        }
        client = self._get_client()
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            # Bazı modeller "think" alanını reddeder: alanı atıp tekrar dene.
            if "think" in resp.text.lower():
                payload.pop("think", None)
                resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        # Some models report truncation explicitly. Retry that batch once with
        # the hard ceiling before the JSON parser sees an unterminated string.
        if data.get("done_reason") == "length" and num_predict < 4096:
            payload["options"]["num_predict"] = 4096
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        message = data.get("message") or {}
        text = message.get("content") or ""
        return LLMResponse(
            text=text,
            tokens_in=int(data.get("prompt_eval_count") or 0),
            tokens_out=int(data.get("eval_count") or 0),
            load_ms=int(data.get("load_duration") or 0) // 1_000_000,
            prompt_eval_ms=int(data.get("prompt_eval_duration") or 0) // 1_000_000,
            eval_ms=int(data.get("eval_duration") or 0) // 1_000_000,
        )

    async def _call_openai_compat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        extra: Optional[Dict[str, object]] = None,
    ) -> LLMResponse:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key and api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        payload = {
            "model": model,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if extra:
            payload.update(extra)
        client = self._get_client()
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

        choices = data.get("choices", [])
        text = choices[0]["message"]["content"] if choices else ""
        usage = data.get("usage", {})
        return LLMResponse(
            text=text,
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
        )

    async def _call_gemini(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        api_key = self.config.api_key.strip()
        if not api_key:
            raise RuntimeError("Gemini API anahtarı boş.")
        model = self.config.model or "gemini-2.0-flash"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
            f":generateContent?key={api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        client = self._get_client()
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

        candidates = data.get("candidates", [])
        text = ""
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata", {})
        return LLMResponse(
            text=text,
            tokens_in=int(usage.get("promptTokenCount", 0)),
            tokens_out=int(usage.get("candidatesTokenCount", 0)),
        )

    def _auth_error(self, status: int, body: str) -> str:
        message = friendly_http_error(status, body, self.config.provider)
        lines = [message, "", f"Gönderilen anahtar: {describe_key(self.config.api_key)}"]
        if self.key_warnings:
            lines.append("Anahtar uyarıları:")
            lines.extend(f"  - {w}" for w in self.key_warnings)
        else:
            lines.append(
                "Anahtar formatı doğru görünüyor, yani sorun anahtarın kendisinde: "
                "iptal edilmiş, süresi dolmuş veya farklı bir projeye ait olabilir. "
                f"Yeni bir anahtar oluşturun: {KEY_URL.get(self.config.provider, '')}"
            )
        return "\n".join(lines)

    async def test_connection(self) -> Tuple[bool, str]:
        try:
            res = await self.complete(
                system_prompt="Yanıt olarak sadece OK yaz.",
                user_prompt="Test",
                max_retries=1,
            )
            used = self.config.model or "otomatik"
            # The key just worked, so format warnings would only confuse.
            return True, f"Bağlantı başarılı ({used}). Yanıt: {res.text.strip()[:40]}"
        except Exception as exc:
            return False, str(exc)
        finally:
            await self.aclose()

    # ------------------------------------------------------------------
    # Model discovery: the user should only have to paste an API key.
    # ------------------------------------------------------------------
    async def list_models(self) -> List[str]:
        if self._models_cache is not None:
            return self._models_cache

        provider = self.config.provider
        try:
            if provider == "gemini":
                models = await self._list_gemini()
            elif provider == "claude":
                models = await self._list_claude()
            elif provider == "ollama":
                models = await self._list_ollama()
            elif provider == "custom":
                if not self.config.base_url:
                    raise RuntimeError(
                        "Özel sunucu için Sunucu adresi gerekli "
                        "(ör. http://localhost:1234/v1)."
                    )
                models = await self._list_openai_compat(self.config.base_url)
            else:  # openai, deepseek -> OpenAI-compatible /models
                base = self.config.base_url or (
                    "https://api.deepseek.com/v1"
                    if provider == "deepseek"
                    else "https://api.openai.com/v1"
                )
                models = await self._list_openai_compat(base)
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                friendly_http_error(
                    exc.response.status_code, exc.response.text[:300], provider
                )
            ) from exc
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise RuntimeError(
                f"Model listesi alınamadı ({provider}): {exc}\n"
                + PROVIDER_HELP.get(provider, "")
            ) from exc

        self._models_cache = models
        return models

    async def _list_gemini(self) -> List[str]:
        if not self.config.api_key:
            raise RuntimeError("Gemini API anahtarı boş.")
        base = (self.config.base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        url = f"{base}/v1beta/models?key={self.config.api_key}&pageSize=200"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()

        out: List[str] = []
        for entry in data.get("models", []):
            methods = entry.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(entry.get("name", "")).removeprefix("models/")
            if name:
                out.append(name)
        return out

    async def _list_claude(self) -> List[str]:
        if not self.config.api_key:
            raise RuntimeError("Claude API anahtarı boş.")
        base = (self.config.base_url or "https://api.anthropic.com").rstrip("/")
        headers = {
            "x-api-key": self.config.api_key,
            "anthropic-version": "2023-06-01",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{base}/v1/models?limit=100", headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return [str(m.get("id", "")) for m in data.get("data", []) if m.get("id")]

    async def _list_openai_compat(self, base_url: str) -> List[str]:
        headers = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        url = f"{base_url.rstrip('/')}/models"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        items = data.get("data") if isinstance(data, dict) else data
        return [str(m.get("id", "")) for m in (items or []) if m.get("id")]

    async def _list_ollama(self) -> List[str]:
        base = (self.config.base_url or "http://localhost:11434").rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            data = resp.json()
        return [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]

    def pick_best_model(self, models: List[str]) -> str:
        """Chooses a model suited to bulk text correction.

        Priorities: cheap+fast (flash-lite / mini / haiku / chat) over large
        reasoning models, and non-experimental names over preview builds.
        """
        if not models:
            return ""

        provider = self.config.provider
        skip = (
            "embed", "tts", "whisper", "transcribe", "moderation", "image",
            "imagen", "veo", "vision", "dall-e", "realtime", "audio", "aqa",
            "learnlm", "live", "computer-use", "guard", "rerank",
        )

        def score(name: str) -> tuple:
            low = name.lower()
            if any(token in low for token in skip):
                return (-100, low)
            s = 0
            if provider == "gemini":
                if "flash-lite" in low:
                    s += 60
                if "flash" in low:
                    s += 40
                if "pro" in low:
                    s += 10
                if "latest" in low:
                    s += 8
                if any(x in low for x in ("exp", "preview", "0-8b", "exp-")) :
                    s -= 30
            elif provider == "claude":
                if "haiku" in low:
                    s += 60
                if "sonnet" in low:
                    s += 30
                if "opus" in low:
                    s -= 10
            elif provider == "deepseek":
                if "chat" in low:
                    s += 60
                if "reasoner" in low:
                    s -= 40
            elif provider == "openai":
                if "mini" in low:
                    s += 60
                if low.startswith("gpt-4o") or low.startswith("gpt-4.1"):
                    s += 30
                if "nano" in low:
                    s += 50
            elif provider == "ollama":
                if "qwen" in low:
                    s += 40
                if "7b" in low or "8b" in low:
                    s += 20
                if "70b" in low or "32b" in low:
                    s -= 10
            elif provider == "custom":
                # Unknown catalogue: prefer small, fast, instruct-style names
                for token, points in (
                    ("flash", 40), ("mini", 40), ("lite", 30), ("haiku", 30),
                    ("instruct", 25), ("chat", 20), ("qwen", 20), ("gemma", 15),
                    ("free", 15),
                ):
                    if token in low:
                        s += points
                for token in ("70b", "72b", "405b", "opus", "reason", "thinking", "r1"):
                    if token in low:
                        s -= 25
            # Prefer shorter, non-dated names as a tie-breaker
            return (s, -len(low), low)

        ranked = sorted(models, key=score, reverse=True)
        return ranked[0]

    async def resolve_model(self) -> str:
        """Fills in config.model from the provider's account when it is empty."""
        if self.config.model:
            return self.config.model
        models = await self.list_models()
        chosen = self.pick_best_model(models)
        if chosen:
            self.config.model = chosen
        return chosen
