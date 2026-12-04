"""Provider adapters: Ollama (local) + OpenAI-compatible (external)."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
from typing import AsyncGenerator

import httpx

from ..config import get_settings
from ..models import Provider
from ..security import decrypt_secret

settings = get_settings()


class ProviderError(Exception):
    pass


def _count_tokens(text: str) -> int:
    # Lightweight estimate: ~4 chars per token (avoids tiktoken dep)
    return max(1, len(text) // 4)


def message_text(message: dict) -> str:
    """Plain text of a message, whether content is a string or OpenAI parts."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            (p.get("text") or "") for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def has_images(messages: list[dict]) -> bool:
    for m in messages:
        content = m.get("content")
        if isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") in ("image_url", "image") for p in content
        ):
            return True
    return False


def _image_to_base64(url: str, max_mb: int) -> str:
    """data: URL -> raw base64. Remote URLs are refused (SSRF surface)."""
    if not url:
        raise ProviderError("Empty image URL")
    if url.startswith("data:"):
        header, _, payload = url.partition(",")
        if "base64" not in header:
            raise ProviderError("Only base64 data URLs are supported for images")
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProviderError(f"Invalid base64 image: {exc}") from exc
        if len(raw) > max_mb * 1024 * 1024:
            raise ProviderError(f"Image larger than {max_mb} MB")
        return payload
    raise ProviderError(
        "Image URLs must be base64 data URLs (data:image/png;base64,...). "
        "Fetching arbitrary URLs is disabled for SSRF safety."
    )


def to_ollama_messages(messages: list[dict], max_image_mb: int = 10) -> list[dict]:
    """Convert OpenAI-style messages (text or parts) to Ollama's format.

    Ollama expects ``{"role", "content", "images": [base64, ...]}`` per message.
    """
    out: list[dict] = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            texts: list[str] = []
            images: list[str] = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    texts.append(part.get("text") or "")
                elif ptype in ("image_url", "image"):
                    ref = part.get("image_url")
                    url = ref.get("url") if isinstance(ref, dict) else ref
                    if not url and isinstance(part.get("image"), str):
                        url = part["image"]
                    images.append(_image_to_base64(url or "", max_image_mb))
            msg: dict = {"role": m.get("role", "user"), "content": "\n".join(texts)}
            if images:
                msg["images"] = images
            out.append(msg)
        else:
            out.append({"role": m.get("role", "user"), "content": content or ""})
    return out


class OllamaAdapter:
    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_default_model

    async def chat(self, messages: list[dict], model: str | None = None, temperature: float = 0.7,
                   max_tokens: int | None = None) -> dict:
        model = model or self.model
        payload = {
            "model": model,
            "messages": to_ollama_messages(messages, settings.vision_max_image_mb),
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": settings.ollama_context_length, "num_thread": settings.ollama_num_threads},
        }
        async with httpx.AsyncClient(timeout=settings.ollama_timeout) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
        content = data.get("message", {}).get("content", "")
        prompt_eval = data.get("prompt_eval_count", 0)
        eval_count = data.get("eval_count", 0)
        return {
            "content": content,
            "prompt_tokens": prompt_eval or sum(max(1, _count_tokens(message_text(m))) for m in messages),
            "completion_tokens": eval_count or _count_tokens(content),
            "model": model,
            "provider": "ollama",
        }

    async def chat_stream(self, messages: list[dict], model: str | None = None,
                          temperature: float = 0.7) -> AsyncGenerator[str, None]:
        model = model or self.model
        payload = {
            "model": model,
            "messages": to_ollama_messages(messages, settings.vision_max_image_mb),
            "stream": True,
            "options": {"temperature": temperature, "num_ctx": settings.ollama_context_length, "num_thread": settings.ollama_num_threads},
        }
        async with httpx.AsyncClient(timeout=settings.ollama_timeout) as client:
            async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    token = data.get("message", {}).get("content", "")
                    if token:
                        yield token

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        except Exception:
            return []

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False


class OpenAICompatibleAdapter:
    def __init__(self, provider: Provider):
        self.provider = provider
        self.base_url = provider.base_url.rstrip("/")
        self.api_key = decrypt_secret(provider.api_key_encrypted or "")

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def chat(self, messages: list[dict], model: str | None = None, temperature: float = 0.7,
                   max_tokens: int | None = None) -> dict:
        model = model or (self.provider.models[0] if self.provider.models else "gpt-4o-mini")
        payload: dict = {"model": model, "messages": messages, "temperature": temperature}
        if max_tokens:
            payload["max_tokens"] = max_tokens
        last_err: Exception | None = None
        for attempt in range(max(1, self.provider.max_retries + 1)):
            try:
                async with httpx.AsyncClient(timeout=self.provider.timeout_seconds) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions", json=payload, headers=self._headers()
                    )
                    resp.raise_for_status()
                    data = resp.json()
                choice = data["choices"][0]["message"]
                usage = data.get("usage", {})
                return {
                    "content": choice.get("content", ""),
                    "prompt_tokens": usage.get("prompt_tokens", sum(_count_tokens(m.get("content", "")) for m in messages)),
                    "completion_tokens": usage.get("completion_tokens", _count_tokens(choice.get("content", ""))),
                    "model": model,
                    "provider": self.provider.name,
                }
            except Exception as e:  # noqa: BLE001
                last_err = e
                if attempt < self.provider.max_retries:
                    await asyncio.sleep(0.5 * (attempt + 1))
        raise ProviderError(f"Provider {self.provider.name} failed: {last_err}")

    async def chat_stream(self, messages: list[dict], model: str | None = None,
                          temperature: float = 0.7) -> AsyncGenerator[str, None]:
        model = model or (self.provider.models[0] if self.provider.models else "gpt-4o-mini")
        payload = {"model": model, "messages": messages, "temperature": temperature, "stream": True}
        async with httpx.AsyncClient(timeout=self.provider.timeout_seconds) as client:
            async with client.stream(
                "POST", f"{self.base_url}/chat/completions", json=payload, headers=self._headers()
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    delta = data.get("choices", [{}])[0].get("delta", {}).get("content", "")
                    if delta:
                        yield delta

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers())
                resp.raise_for_status()
                data = resp.json()
            return [m.get("id", "") for m in data.get("data", []) if m.get("id")]
        except Exception:
            return self.provider.models or []

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers())
                return resp.status_code == 200
        except Exception:
            return False
