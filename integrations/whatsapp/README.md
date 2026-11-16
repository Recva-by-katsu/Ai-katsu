# WhatsApp integration (official Cloud API)

KATSU AI implements the **official WhatsApp Cloud API** only — no unofficial
automation, no QR-code session hijacking, no messaging of non-opted-in users.

Endpoints (`backend/app/routers/whatsapp.py`):

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/v1/whatsapp/webhook` | Meta verification challenge (`hub.mode`, `hub.verify_token`, `hub.challenge`) |
| POST | `/v1/whatsapp/webhook` | Incoming messages & delivery events |
| POST | `/v1/admin/whatsapp/test` | Admin test send (real Cloud API call) |
| GET/DELETE | `/v1/admin/whatsapp/links[/{id}]` | Manage linked numbers |

## 1. Meta configuration

1. Create a Meta app → add the **WhatsApp** product.
2. Note the **Phone number ID**, a **permanent access token** and the App Secret.
3. In *WhatsApp → Configuration*, set:
   * Callback URL: `https://<API_DOMAIN>/v1/whatsapp/webhook`
   * Verify token: the same value you store as `whatsapp_verify_token`.

## 2. Store credentials

Either in `.env` (installer) or — recommended — dashboard **WhatsApp** page,
which persists them in the settings table and masks them on read:

```bash
curl -X PUT https://$API_DOMAIN/v1/admin/settings \
  -H "Authorization: Bearer $KATSU_JWT" -H "Content-Type: application/json" \
  -d '{"key":"whatsapp_access_token","value":"EAAG..."}'
```

Values saved here take precedence over `.env`; no restart is required.

## 3. Conversation flow

1. User messages the business number.
2. KATSU replies asking them to reply **OPT IN** (messaging-policy compliance).
3. On `OPT IN`, a pending link row is created (`user_id = NULL`).
4. An admin links the number to a KATSU user (dashboard **WhatsApp** page).
5. Messages are routed through the central AI router with that user's memory,
   RAG scope and quotas.

`OPT OUT` immediately disables further automated replies for that number.

## 4. Verify

Use the dashboard test button or:

```bash
curl -X POST https://$API_DOMAIN/v1/admin/whatsapp/test \
  -H "Authorization: Bearer $KATSU_JWT" -H "Content-Type: application/json" \
  -d '{"to":"628123456789","text":"KATSU test"}'
```

## Limitations

* Live delivery could not be verified in the build environment (no Meta
  business account). Webhook verification, opt-in handling and link management
  are covered by automated tests — see `docs/TESTING.md`.
* WhatsApp requires an approved message template for business-initiated
  conversations older than 24 h; KATSU only replies inside the customer service
  window.
