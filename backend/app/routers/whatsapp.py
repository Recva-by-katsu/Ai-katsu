"""WhatsApp Cloud API integration (official API, webhook verification)."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import User, WhatsAppLink
from ..services.router import route_chat
from ..services.runtime import runtime_value

settings = get_settings()
router = APIRouter(tags=["whatsapp"])

_conversations: dict[str, list[dict]] = {}


async def send_message(to: str, text: str, db: Session | None = None) -> None:
    token = runtime_value("whatsapp_access_token", db)
    phone_id = runtime_value("whatsapp_phone_number_id", db)
    if not token or not phone_id:
        return
    url = f"https://graph.facebook.com/v21.0/{phone_id}/messages"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text[:4000]}}
    async with httpx.AsyncClient(timeout=15) as client:
        await client.post(url, json=payload, headers=headers)


@router.get("/whatsapp/webhook")
def verify_webhook(request: Request):
    params = request.query_params
    mode = params.get("hub.mode", "")
    token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")
    expected = runtime_value("whatsapp_verify_token")
    if mode == "subscribe" and expected and token == expected:
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(challenge)
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request, db: Session = Depends(get_db)):
    try:
        payload = await request.json()
    except Exception:
        return {"ok": True}
    entries = payload.get("entry", [])
    for entry in entries:
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                wa_id = msg.get("from", "")
                text = (msg.get("text", {}) or {}).get("body", "").strip()
                if not wa_id or not text:
                    continue
                link = db.query(WhatsAppLink).filter(WhatsAppLink.whatsapp_id == wa_id).first()
                if text.lower() in ("opt in", "opt-in", "yes"):
                    if link:
                        link.opted_in = True
                        db.commit()
                    else:
                        # Create pending link; admin must map to a user via dashboard
                        db.add(WhatsAppLink(whatsapp_id=wa_id, user_id=None, opted_in=True))
                        db.commit()
                    await send_message(wa_id, "Thanks! You've opted in. An admin can now link your account.", db=db)
                    continue
                if text.lower() in ("opt out", "stop"):
                    if link:
                        link.opted_in = False
                        db.commit()
                    await send_message(wa_id, "You've opted out. Reply OPT IN to re-enable.", db=db)
                    continue
                if not link or not link.user_id or not link.opted_in:
                    await send_message(wa_id, "Reply OPT IN to start, then ask an admin to link your account.", db=db)
                    continue
                user = db.query(User).filter(User.id == link.user_id).first()
                if not user:
                    await send_message(wa_id, "Account not linked. Please contact an admin.", db=db)
                    continue
                history = _conversations.get(wa_id, [])
                history.append({"role": "user", "content": text})
                history = history[-10:]
                _conversations[wa_id] = history
                try:
                    from .skills import default_skill_prompt

                    prompt = default_skill_prompt(db, user)
                    payload_messages = history
                    if prompt:
                        payload_messages = [{"role": "system", "content": prompt}] + history
                    result = await route_chat(db, payload_messages, model="auto", user_id=user.id)
                    reply = result["content"]
                    history.append({"role": "assistant", "content": reply})
                    _conversations[wa_id] = history[-10:]
                except Exception as e:  # noqa: BLE001
                    reply = f"Sorry, I couldn't generate a response: {e}"
                await send_message(wa_id, reply, db=db)
    return {"ok": True}
