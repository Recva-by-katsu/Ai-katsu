# Telegram integration

KATSU AI exposes a Telegram Bot API webhook at:

```
POST https://<API_DOMAIN>/v1/telegram/webhook
```

The webhook is implemented in `backend/app/routers/telegram.py`. It does **not**
run its own model: every reply is produced by the centralized KATSU router
(local Ollama or external provider, with RAG + memory), so behaviour is
identical to the HTTP API.

## 1. Create the bot

1. Open [@BotFather](https://t.me/BotFather) in Telegram → `/newbot`.
2. Copy the bot token (`123456789:AA...`).
3. In the dashboard: **Settings → Integrations** or `POST /v1/admin/settings`
   to store `telegram_bot_token`, or put it in `.env` as `TELEGRAM_BOT_TOKEN`.

## 2. Set the webhook

```bash
export TELEGRAM_BOT_TOKEN="123456:ABC..."
export TELEGRAM_WEBHOOK_SECRET="$(openssl rand -hex 24)"
export API_DOMAIN="ai-api.example.com"

python3 integrations/telegram/set_webhook.py
```

The script calls `setWebhook` with `secret_token`; the router rejects any
request whose `X-Telegram-Bot-Api-Secret-Token` header does not match.

## 3. Link a Telegram user to a KATSU user

1. The user sends `/start` to the bot.
2. The user sends `/link <katsu-user-id>` (an admin finds the id under
   **Users** in the dashboard, or via `GET /v1/admin/users`).
3. The link appears on the dashboard **Telegram** page, where an admin can
   review or unlink it (`GET/DELETE /v1/admin/telegram/links`).

Once linked, that chat uses the linked user's quotas, memory and RAG access.

## 4. Verify delivery

From the dashboard **Telegram** page, enter a chat id and press *Send test
message* (`POST /v1/admin/telegram/test`). This calls the real Bot API, so a
successful send proves token + network + webhook configuration.

## Commands

| Command | Effect |
| --- | --- |
| `/start` | Welcome + chat id (for linking) |
| `/link` | Shows linking instructions / current link state |
| `/build <permintaan>` | AI membangun project di sandbox VPS lalu mengirim **ZIP**-nya sebagai dokumen |
| `/builds` | Daftar 5 build terakhir beserta statusnya |
| `/reset` | Clears the conversation state for this chat (memory is kept) |
| plain text | Routed AI reply (RAG + memory applied) |

## Notes & limitations

* Long polling is not used; Telegram requires a public HTTPS webhook.
* Telegram allows ~30 messages/second per bot; KATSU replies one message per
  incoming message, so no burst handling is required.
* `/build` uses the same vetting as the dashboard builder: paket dari PyPI/npm/
  GitHub langsung dipasang, host tak dikenal menunggu persetujuan admin, perintah
  berbahaya ditolak. Dokumen Telegram dibatasi ~50 MB; hasil lebih besar
  diarahkan ke dashboard → **AI builder**.
* Live delivery was **not** verified in the build environment (no bot token
  available). The webhook endpoint and command handling are covered by tests —
  see `docs/TESTING.md`.
