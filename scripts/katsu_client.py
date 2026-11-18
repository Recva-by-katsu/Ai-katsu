#!/usr/bin/env python3
"""Tiny Katsu AI client (stdlib only) — a template an AI can adapt safely.

The point of this file: secrets live in the environment, not in the chat. An AI
assistant can read `GET /llms.txt` / `/openapi.json` and generate code that looks
like this, while the key stays on the machine that runs it.

Usage
-----
    export KATSU_API_BASE=https://ai.example.com/v1
    export KATSU_API_KEY=sk-katsu-...
    python3 scripts/katsu_client.py chat "ringkas berita hari ini"
    python3 scripts/katsu_client.py build "buatkan website company profile" --wait --out site.zip
    python3 scripts/katsu_client.py models
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator

DEFAULT_BASE = "http://localhost:8000/v1"

# Endpoints that answer without a token, so the client stays usable before a key
# exists (an agent can read the capability list first, then ask for a key).
PUBLIC_PATHS = {"/meta", "/llms.txt", "/openapi.json"}


class KatsuError(RuntimeError):
    """Raised for any non-2xx answer, with the server's own detail text."""

    def __init__(self, status: int, detail: Any):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class KatsuClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None, timeout: int = 120):
        self.base_url = (base_url or os.environ.get("KATSU_API_BASE") or DEFAULT_BASE).rstrip("/")
        self.api_key = api_key or os.environ.get("KATSU_API_KEY", "")
        self.timeout = timeout
        # No key is fine for public endpoints (/meta, /llms.txt); we only insist
        # on one when a protected call is actually made.

    # -- transport ---------------------------------------------------------
    def _headers(self, extra: dict | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.update(extra or {})
        return headers

    def request(self, method: str, path: str, payload: dict | None = None,
                *, raw: bool = False, timeout: int | None = None) -> Any:
        if not self.api_key and path not in PUBLIC_PATHS:
            raise KatsuError(0, "KATSU_API_KEY is not set (Dashboard → API keys)")
        body = json.dumps(payload).encode() if payload is not None else None
        headers = self._headers({"Content-Type": "application/json"} if body else None)
        req = urllib.request.Request(self.base_url + path, method=method, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                data = resp.read()
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(text).get("detail", text)
            except json.JSONDecodeError:
                detail = text
            raise KatsuError(exc.code, detail) from exc
        if raw:
            return data
        return json.loads(data or b"{}")

    # -- endpoints ---------------------------------------------------------
    def meta(self) -> dict:
        """Capabilities + endpoint index. Works without a key."""
        return self.request("GET", "/meta")

    def models(self) -> list[dict]:
        return self.request("GET", "/models").get("data", [])

    def chat(self, prompt: str, model: str = "auto", skill: str | None = None,
             history: list[dict] | None = None) -> str:
        messages = list(history or []) + [{"role": "user", "content": prompt}]
        payload: dict[str, Any] = {"model": model, "messages": messages}
        if skill:
            payload["skill"] = skill
        data = self.request("POST", "/chat/completions", payload)
        return (data.get("choices") or [{}])[0].get("message", {}).get("content", "")

    def chat_stream(self, prompt: str, model: str = "auto") -> Iterator[str]:
        """Yield content tokens (server-sent events)."""
        payload = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": True}
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            method="POST",
            data=body,
            headers=self._headers({"Content-Type": "application/json", "Accept": "text/event-stream"}),
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            for line in resp:
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    return
                try:
                    data = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                delta = (data.get("choices") or [{}])[0].get("delta", {}).get("content")
                if delta:
                    yield delta

    def create_build(self, prompt: str, kind: str = "auto") -> dict:
        return self.request("POST", "/builds", {"prompt": prompt, "kind": kind})

    def get_build(self, build_id: str) -> dict:
        return self.request("GET", f"/builds/{build_id}")

    def wait_build(self, build_id: str, interval: float = 3.0, timeout: int = 900,
                   on_update=None) -> dict:
        """Poll until ready/failed/cancelled (or a human must approve)."""
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            build = self.get_build(build_id)
            status = build.get("status", "")
            if status != last and on_update:
                on_update(build)
            last = status
            if status in {"ready", "failed", "cancelled", "waiting_approval"}:
                return build
            time.sleep(interval)
        raise KatsuError(0, f"build {build_id} still {last or 'unknown'} after {timeout}s")

    def download_build(self, build_id: str, out: str | Path) -> Path:
        data = self.request("GET", f"/builds/{build_id}/download", raw=True)
        path = Path(out)
        path.write_bytes(data)
        return path

    def delete_build(self, build_id: str) -> None:
        self.request("DELETE", f"/builds/{build_id}")

    def remember(self, content: str, kind: str = "fact") -> dict:
        return self.request("POST", "/memory", {"kind": kind, "content": content})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Katsu AI client")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("meta")
    sub.add_parser("models")

    p_chat = sub.add_parser("chat")
    p_chat.add_argument("prompt", nargs="+")
    p_chat.add_argument("--model", default="auto")
    p_chat.add_argument("--stream", action="store_true")

    p_build = sub.add_parser("build")
    p_build.add_argument("prompt", nargs="+")
    p_build.add_argument("--kind", default="auto", choices=["auto", "website", "video", "script"])
    p_build.add_argument("--wait", action="store_true")
    p_build.add_argument("--out", default="")

    args = parser.parse_args(argv)
    client = KatsuClient()
    try:
        if args.cmd == "meta":
            print(json.dumps(client.meta(), indent=2)[:2000])
        elif args.cmd == "models":
            for model in client.models():
                print(model.get("id"))
        elif args.cmd == "chat":
            prompt = " ".join(args.prompt)
            if args.stream:
                for token in client.chat_stream(prompt, model=args.model):
                    print(token, end="", flush=True)
                print()
            else:
                print(client.chat(prompt, model=args.model))
        elif args.cmd == "build":
            prompt = " ".join(args.prompt)
            build = client.create_build(prompt, kind=args.kind)
            print(f"build {build['id']} ({build['status']})")
            if args.wait:
                build = client.wait_build(build["id"], on_update=lambda b: print(" ", b["status"], flush=True))
                if build["status"] != "ready":
                    print("tidak selesai:", build.get("error", build["status"]))
                    return 1
                out = args.out or f"{build['id'][:8]}.zip"
                print("tersimpan:", client.download_build(build["id"], out))
        return 0
    except KatsuError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
