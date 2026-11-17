#!/usr/bin/env python3
"""Katsu AI ↔ Telegram bot (long polling, no external dependencies).

This is the pattern an AI agent should generate for you: **the bot holds the API
key, not the chat**. You run this file on the VPS (or any host), it talks to the
Katsu API with `KATSU_API_KEY`, and the AI never sees the secret.

Setup
-----
1. Create an API key: Dashboard → *API keys* → **Create** (copy `sk-katsu-…`).
2. Create a Telegram bot with @BotFather and copy the token.
3. Install Python 3.10+ and run:

    export TELEGRAM_BOT_TOKEN='123:ABC'
    export KATSU_API_BASE='https://ai.example.com/v1'
    export KATSU_API_KEY='sk-katsu-…'
    python3 integrations/telegram/bot_ai.py

Optional:

    export KATSU_ALLOWED_CHAT_IDS='11111111,22222222'   # lock the bot down
    python3 integrations/telegram/bot_ai.py --check    # test config without Telegram

Commands
--------
    /start, /help      what the bot can do
    <plain text>       normal chat (Katsu AI, with RAG + memory)
    /chat <text>       same, explicit
    /build <request>   AI builds a project on the VPS and sends the ZIP back
    /builds            last builds with their status
    /status            API health + version

Notes
-----
* `GET /v1/builds/{id}` may return `waiting_approval`: a risky command (unknown
  host, remote script) needs an admin in Dashboard → AI builder. The bot says so
  instead of spinning forever.
* Telegram caps documents at ~50 MB; bigger builds get a link to the dashboard.
* Long polling avoids needing a public HTTPS webhook. The server-side webhook
  mode (integrations/telegram/set_webhook.py) is an alternative.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API_BASE = os.environ.get("KATSU_API_BASE", "http://localhost:8000/v1").rstrip("/")
API_KEY = os.environ.get("KATSU_API_KEY", "").strip()
ALLOWED = {c.strip() for c in os.environ.get("KATSU_ALLOWED_CHAT_IDS", "").split(",") if c.strip()}

POLL_TIMEOUT = 50
BUILD_POLL_SECONDS = 4
BUILD_MAX_WAIT = 15 * 60
MESSAGE_LIMIT = 4000


# ---------------------------------------------------------------------------
# Minimal HTTP helpers (stdlib only, so the file runs anywhere)
# ---------------------------------------------------------------------------
class ApiError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


def _request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 120,
) -> bytes:
    req = urllib.request.Request(url, method=method, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:  # noqa: PERF203 - surfaced on purpose
        raise ApiError(exc.code, exc.read().decode("utf-8", "replace")) from exc
    except urllib.error.URLError as exc:
        raise ApiError(0, f"network error: {exc.reason}") from exc


def api(method: str, path: str, payload: dict | None = None, timeout: int = 120) -> Any:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"}
    if body:
        headers["Content-Type"] = "application/json"
    raw = _request(method, f"{API_BASE}{path}", headers=headers, data=body, timeout=timeout)
    return json.loads(raw) if raw else {}


def telegram(method: str, payload: dict | None = None, *, data: bytes | None = None,
             content_type: str | None = None, timeout: int = 120) -> Any:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    headers = {"Content-Type": content_type} if content_type else {}
    body = data if data is not None else (json.dumps(payload or {}).encode() if payload is not None else None)
    if payload is not None and data is None:
        headers["Content-Type"] = "application/json"
    raw = _request("POST", url, headers=headers, data=body, timeout=timeout)
    return json.loads(raw or b"{}")


def multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    """Build a multipart/form-data body (used for sendDocument)."""
    boundary = f"----katsu{uuid.uuid4().hex}"
    out = bytearray()
    for name, value in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    for name, (filename, content, ctype) in files.items():
        out += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'
        ).encode()
        out += content + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------------------
# Telegram actions
# ---------------------------------------------------------------------------
def send_message(chat_id: str | int, text: str) -> None:
    for chunk in [text[i:i + MESSAGE_LIMIT] for i in range(0, max(1, len(text)), MESSAGE_LIMIT)]:
        telegram("sendMessage", {"chat_id": chat_id, "text": chunk or "…", "disable_web_page_preview": True})


def send_document(chat_id: str | int, path: Path, caption: str) -> bool:
    body, ctype = multipart(
        {"chat_id": str(chat_id), "caption": caption[:1000]},
        {"document": (path.name, path.read_bytes(), "application/zip")},
    )
    try:
        telegram("sendDocument", data=body, content_type=ctype, timeout=300)
        return True
    except ApiError as exc:
        send_message(chat_id, f"Gagal mengirim file ({exc.status}). Unduh dari dashboard → AI builder.")
        return False


# ---------------------------------------------------------------------------
# Katsu flows
# ---------------------------------------------------------------------------
def chat_reply(text: str) -> str:
    data = api("POST", "/chat/completions", {
        "model": "auto",
        "messages": [{"role": "user", "content": text}],
    })
    return (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip() or "(kosong)"


def build_and_deliver(chat_id: str | int, prompt: str) -> None:
    try:
        build = api("POST", "/builds", {"prompt": prompt, "kind": "auto"})
    except ApiError as exc:
        if exc.status == 429:
            send_message(chat_id, "Kuota build harian habis. Coba lagi besok atau minta admin menaikkan BUILD_DAILY_LIMIT.")
        elif exc.status == 503:
            send_message(chat_id, "Builder/sandbox sedang nonaktif di server. Minta admin mengecek SANDBOX_TOKEN dan container sandbox.")
        else:
            send_message(chat_id, f"Gagal memulai build: {exc}")
        return

    build_id = build["id"]
    send_message(
        chat_id,
        f"🛠 Membangun: {prompt[:200]}\nID {build_id[:8]} — saya kirim ZIP-nya kalau sudah selesai.",
    )

    deadline = time.time() + BUILD_MAX_WAIT
    last = ""
    while time.time() < deadline:
        time.sleep(BUILD_POLL_SECONDS)
        try:
            build = api("GET", f"/builds/{build_id}")
        except ApiError as exc:
            send_message(chat_id, f"Gagal memantau build {build_id[:8]}: {exc}")
            return

        status = build.get("status", "")
        if status != last and status in {"planning", "running"}:
            steps = build.get("steps") or []
            done = sum(1 for s in steps if s.get("status") == "ok")
            if steps:
                send_message(chat_id, f"⚙️ {status} — {done}/{len(steps)} langkah")
        last = status

        if status == "ready":
            name = (build.get("title") or "katsu-build").replace("/", "-")[:60]
            with tempfile.NamedTemporaryFile(suffix=".zip", prefix="katsu-", delete=False) as fh:
                fh.write(api_raw(f"/builds/{build_id}/download"))
                path = Path(fh.name)
            path = path.rename(path.with_name(f"{name}.zip"))
            send_document(
                chat_id,
                path,
                f"✅ {name}\n{build.get('file_count', 0)} file · {build.get('zip_bytes', 0) // 1024} KB",
            )
            path.unlink(missing_ok=True)
            return

        if status == "waiting_approval":
            send_message(
                chat_id,
                "⏸ Build berhenti menunggu persetujuan admin:\n"
                f"{build.get('error', '')}\n\nAdmin: Dashboard → AI builder → Setujui & lanjutkan.",
            )
            return

        if status in {"failed", "cancelled"}:
            send_message(chat_id, f"❌ Build {status}: {build.get('error', '')[:800]}")
            return

    send_message(chat_id, f"⏱ Build {build_id[:8]} belum selesai setelah 15 menit. Cek dashboard → AI builder.")


def api_raw(path: str) -> bytes:
    return _request(
        "GET",
        f"{API_BASE}{path}",
        headers={"Authorization": f"Bearer {API_KEY}"},
        timeout=300,
    )


def list_builds(chat_id: str | int) -> None:
    rows = api("GET", "/builds")
    if not rows:
        send_message(chat_id, "Belum ada build. Coba: /build buatkan website company profile 3 halaman")
        return
    lines = [f"• {b['status']} — {(b.get('title') or b.get('prompt') or '')[:50]} ({b['id'][:8]})" for b in rows[:5]]
    send_message(chat_id, "Build terakhir:\n" + "\n".join(lines))


def status_reply(chat_id: str | int) -> None:
    try:
        meta = api("GET", "/meta")
        models = api("GET", "/models")
        ids = ", ".join(m.get("id", "") for m in (models.get("data") or [])[:6])
        send_message(chat_id, f"Katsu AI {meta.get('version')} — online.\nModel: {ids}")
    except ApiError as exc:
        send_message(chat_id, f"API bermasalah: {exc}")


HELP = (
    "Katsu AI bot\n\n"
    "/build <permintaan> — buat website/script/video, hasilnya dikirim sebagai ZIP\n"
    "/builds — daftar build terakhir\n"
    "/status — cek API\n"
    "/chat <teks> — ngobrol (atau kirim teks biasa)\n\n"
    "Contoh: /build buatkan website company profile 3 halaman, dark mode"
)


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------
def handle(chat_id: str | int, text: str) -> None:
    text = (text or "").strip()
    if not text:
        return
    low = text.lower()
    if low in {"/start", "/help", "help"}:
        send_message(chat_id, HELP)
    elif low.startswith("/build"):
        prompt = text[len("/build"):].strip()
        if len(prompt) < 5:
            send_message(chat_id, "Pakai: /build buatkan website company profile 3 halaman")
        else:
            build_and_deliver(chat_id, prompt)
    elif low.startswith("/builds"):
        list_builds(chat_id)
    elif low.startswith("/status"):
        status_reply(chat_id)
    elif low.startswith("/chat"):
        send_message(chat_id, chat_reply(text[len("/chat"):].strip() or "halo"))
    elif text.startswith("/"):
        send_message(chat_id, f"Perintah tidak dikenal.\n\n{HELP}")
    else:
        send_message(chat_id, chat_reply(text))


def check_config() -> int:
    problems = []
    if not API_KEY:
        problems.append("KATSU_API_KEY belum diisi (Dashboard → API keys).")
    if not TELEGRAM_TOKEN:
        problems.append("TELEGRAM_BOT_TOKEN belum diisi (@BotFather).")
    if not API_BASE.startswith("http"):
        problems.append("KATSU_API_BASE harus URL, mis. https://ai.example.com/v1")
    if problems:
        print("Konfigurasi belum lengkap:")
        for item in problems:
            print(f" - {item}")
        return 1
    try:
        meta = api("GET", "/meta")
        print(f"API ok — Katsu AI {meta.get('version')} di {meta.get('base_url', API_BASE)}")
        try:
            models = api("GET", "/models")
            print("Model:", ", ".join(m.get("id", "") for m in models.get("data", [])[:8]))
        except ApiError as exc:
            print(f"Model list gagal ({exc.status}) — kunci mungkin tidak punya izin.")
        me = telegram("getMe")
        print(f"Telegram ok — @{me.get('result', {}).get('username', '?')}")
        return 0
    except ApiError as exc:
        print(f"Gagal: {exc}")
        return 1


def main() -> int:
    if "--check" in sys.argv:
        return check_config()
    if not TELEGRAM_TOKEN or not API_KEY:
        print("Set TELEGRAM_BOT_TOKEN dan KATSU_API_KEY (atau jalankan dengan --check).")
        return 2

    print(f"Bot berjalan. API: {API_BASE}")
    offset = 0
    while True:
        try:
            data = telegram("getUpdates", {"offset": offset, "timeout": POLL_TIMEOUT},
                            timeout=POLL_TIMEOUT + 15)
        except ApiError as exc:
            print(f"getUpdates gagal: {exc}. Coba lagi 5 detik…")
            time.sleep(5)
            continue

        for update in data.get("result", []):
            offset = update["update_id"] + 1
            message = update.get("message") or update.get("edited_message") or {}
            chat_id = str((message.get("chat") or {}).get("id", ""))
            text = message.get("text") or ""
            if not chat_id or not text:
                continue
            if ALLOWED and chat_id not in ALLOWED:
                send_message(chat_id, "Chat ini tidak diizinkan (KATSU_ALLOWED_CHAT_IDS).")
                continue
            try:
                handle(chat_id, text)
            except ApiError as exc:
                send_message(chat_id, f"Kesalahan API: {exc}")
            except Exception as exc:  # noqa: BLE001 - keep the loop alive
                print(f"handler error: {exc}")
                send_message(chat_id, f"Kesalahan internal bot: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
