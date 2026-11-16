#!/usr/bin/env python3
"""Register the KATSU AI Telegram webhook (official Bot API).

Usage:
    export TELEGRAM_BOT_TOKEN="123456:ABC..."
    export API_DOMAIN="ai-api.example.com"
    export TELEGRAM_WEBHOOK_SECRET="$(openssl rand -hex 24)"   # optional but recommended
    python3 integrations/telegram/set_webhook.py

The same operation is available from the dashboard (Telegram page) and via
POST /v1/admin/telegram/set-webhook.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
DOMAIN = os.environ.get("API_DOMAIN", "").strip()
SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
URL = os.environ.get("TELEGRAM_WEBHOOK_URL", "").strip() or (
    f"https://{DOMAIN}/v1/telegram/webhook" if DOMAIN else ""
)


def call(method: str, payload: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    data = json.dumps(payload or {}).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode() or "{}")
    except Exception as exc:  # network failure
        return {"ok": False, "description": str(exc)}


def main() -> int:
    if not TOKEN:
        print("TELEGRAM_BOT_TOKEN is required", file=sys.stderr)
        return 2
    if not URL.startswith("https://"):
        print("Webhook URL must be public HTTPS (set API_DOMAIN or TELEGRAM_WEBHOOK_URL)", file=sys.stderr)
        return 2

    body: dict = {"url": URL, "allowed_updates": ["message"], "drop_pending_updates": False}
    if SECRET:
        body["secret_token"] = SECRET

    result = call("setWebhook", body)
    if result.get("ok"):
        print(f"Webhook registered: {URL}")
        if SECRET:
            print("Secret header enforced (X-Telegram-Bot-Api-Secret-Token).")
        info = call("getWebhookInfo")
        print(json.dumps(info.get("result", {}), indent=2))
        return 0

    print(f"Telegram rejected the webhook: {result.get('description', 'unknown error')}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
