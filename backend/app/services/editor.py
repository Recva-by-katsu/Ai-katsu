"""Abekyo HTTP adapter, verified against upstream d4428949cacb5d119c39c264ce811f1bcf61cb10.

Only operator-configured origins are contacted. No automatic retry of render POSTs:
upstream has no idempotency key or queryable render-job API.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from ..config import get_settings


class EditorError(RuntimeError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class EditorConnector(Protocol):
    async def validate(self, project: dict) -> dict: ...
    def render(self, project: dict) -> AsyncIterator[dict]: ...


def media_path(value: str, kind: str) -> str:
    # Do not allow traversal, redirects, protocol-relative paths, queries or fragments.
    if not isinstance(value, str) or not re.fullmatch(rf"/uploads/{kind}/[A-Za-z0-9_-]+\.[A-Za-z0-9]+", value):
        raise EditorError("Editor returned an unsafe media path")
    return value


class AbekyoConnector:
    def __init__(self):
        self.settings = get_settings()
        url = urlsplit(self.settings.abekyo_base_url)
        if not self.settings.abekyo_enabled:
            raise EditorError("Abekyo integration is disabled", 503)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise EditorError("ABEKYO_BASE_URL must be a configured http(s) origin", 503)
        if url.path not in ("", "/"):
            raise EditorError("ABEKYO_BASE_URL must not contain a path", 503)
        self.base = self.settings.abekyo_base_url.rstrip("/")

    def client(self) -> httpx.AsyncClient:
        headers = {}
        # Upstream has no built-in auth. This optional bearer key is for an
        # operator-managed gateway; never imply that upstream validates it.
        if self.settings.abekyo_api_key:
            headers["Authorization"] = f"Bearer {self.settings.abekyo_api_key}"
        return httpx.AsyncClient(base_url=self.base, headers=headers,
                                 timeout=self.settings.abekyo_timeout,
                                 follow_redirects=False, trust_env=False)

    @staticmethod
    def check(response: httpx.Response) -> None:
        if response.status_code >= 300:
            code = response.status_code
            raise EditorError(f"Editor rejected request (HTTP {code})",
                              code if code in (413, 415, 422, 429, 503) else 502)

    async def _json(self, method: str, path: str, **kwargs) -> dict:
        try:
            async with self.client() as client:
                async with client.stream(method, path, **kwargs) as response:
                    self.check(response)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            raise EditorError("Editor response exceeded limit")
                    data = json.loads(body)
                    if not isinstance(data, dict):
                        raise ValueError("expected object")
                    return data
        except httpx.TimeoutException:
            raise EditorError("Editor request timed out; it was not retried", 504) from None
        except (httpx.HTTPError, ValueError):
            raise EditorError("Invalid or unavailable editor response") from None

    async def validate(self, project: dict) -> dict:
        data = await self._json("POST", "/api/project/validate", json=project)
        if data.get("ok") is not True or not isinstance(data.get("summary"), dict):
            raise EditorError("Editor validation did not confirm a valid project", 422)
        return data

    async def upload(self, handle, suffix: str) -> dict:
        data = await self._json("POST", "/api/upload",
                                files={"file": ("media" + suffix, handle, "application/octet-stream")})
        kind = data.get("type")
        if kind not in ("image", "video", "audio"):
            raise EditorError("Editor returned an unsupported media kind")
        media_path(data.get("url", ""), kind)
        return data

    async def render(self, project: dict) -> AsyncIterator[dict]:
        try:
            async with asyncio.timeout(self.settings.abekyo_render_timeout):
                async with self.client() as client:
                    async with client.stream("POST", "/api/render", json=project) as response:
                        self.check(response)
                        if not response.headers.get("content-type", "").startswith("application/x-ndjson"):
                            raise EditorError("Editor did not return NDJSON progress")
                        # aiter_lines can buffer an unbounded malformed line; enforce
                        # bounds on bytes before decoding instead.
                        pending = b""
                        total = 0
                        async for chunk in response.aiter_bytes():
                            pending += chunk
                            total += len(chunk)
                            if total > 8_000_000:
                                raise EditorError("Editor progress stream exceeded limit")
                            while b"\n" in pending:
                                line, pending = pending.split(b"\n", 1)
                                if len(line) > 16384:
                                    raise EditorError("Editor progress event exceeded limit")
                                if not line.strip():
                                    continue
                                event = self._event(line)
                                yield event
                                if event["type"] in ("done", "error"):
                                    return
                            if len(pending) > 16384:
                                raise EditorError("Editor progress event exceeded limit")
                        raise EditorError("Editor stream ended without a terminal event")
        except (httpx.TimeoutException, TimeoutError):
            raise EditorError("Render timed out; remote outcome is unknown", 504) from None
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise EditorError("Invalid or interrupted editor stream; remote outcome is unknown") from None

    @staticmethod
    def _event(line: bytes) -> dict:
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError("expected object")
        if data.get("type") == "done":
            return {"type": "done", "videoUrl": media_path(data.get("videoUrl", ""), "output")}
        if data.get("type") == "error":
            # Do not relay arbitrary upstream error text (could contain secrets).
            return {"type": "error", "error": "Editor reported a rendering failure"}
        if data.get("type") == "progress":
            value = data.get("progress")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
                raise ValueError("invalid progress")
            return {"type": "progress", "progress": value}
        raise ValueError("unknown event")
