"""Telegram Bot integration (official Bot API, webhook)."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import TelegramLink, User
from ..services import builds as builds_service
from ..services.router import route_chat
from ..services.runtime import runtime_value

settings = get_settings()
router = APIRouter(tags=["telegram"])

# In-memory conversation state per telegram user (last N turns)
_conversations: dict[str, list[dict]] = {}


async def send_message(chat_id: str, text: str, db: Session | None = None) -> None:
    token = runtime_value("telegram_bot_token", db)
    if not token:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient(timeout=15) as client:
        await client.post(url, json={"chat_id": chat_id, "text": text[:4000]})


async def send_document(chat_id: str, path, caption: str = "", db: Session | None = None) -> bool:
    """Send a file (the finished build ZIP) to a Telegram chat."""
    token = runtime_value("telegram_bot_token", db)
    if not token:
        return False
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    try:
        with open(path, "rb") as fh:
            files = {"document": (getattr(path, "name", "katsu-build.zip"), fh, "application/zip")}
            data = {"chat_id": chat_id, "caption": caption[:1000]}
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(url, data=data, files=files)
        return 200 <= resp.status_code < 300
    except Exception:  # noqa: BLE001 - delivery must never crash the webhook
        return False


async def _run_build_and_deliver(build_id: str, chat_id: str) -> None:
    """Run a Telegram-requested build, then send the ZIP back to the chat."""
    from ..database import SessionLocal

    db = SessionLocal()
    try:
        await builds_service.run_now(build_id)
        build = db.get(builds_service.Build, build_id)
        if not build:
            await send_message(chat_id, "Build hilang sebelum selesai.", db=db)
            return
        if build.status == "ready":
            caption = (
                f"✅ {build.title or 'Build'} selesai\n"
                f"{build.file_count} file · {build.zip_bytes / 1024:.0f} KB"
            )
            if build.zip_bytes > 45 * 1024 * 1024:
                await send_message(
                    chat_id,
                    f"{caption}\n\nFile terlalu besar untuk Telegram. Unduh dari dashboard: "
                    f"Builds → {build.title or build.id[:8]}",
                    db=db,
                )
            elif not await send_document(chat_id, builds_service.zip_path(build.id), caption, db=db):
                await send_message(chat_id, f"{caption}\n\nGagal mengirim file — unduh dari dashboard.", db=db)
        elif build.status == "waiting_approval":
            await send_message(
                chat_id,
                f"⏸ Build berhenti, menunggu persetujuan admin:\n{build.error}",
                db=db,
            )
        else:
            await send_message(chat_id, f"❌ Build gagal: {(build.error or build.status)[:800]}", db=db)
    finally:
        db.close()


@router.get("/telegram/webhook")
def verify_webhook(request: Request):
    # Telegram doesn't use GET verification like WhatsApp; return OK for health
    return {"ok": True}


@router.post("/telegram/webhook")
async def telegram_webhook(request: Request, db: Session = Depends(get_db)):
    # Optional webhook secret check
    secret = request.headers.get("x-telegram-bot-api-secret-token", "")
    expected = runtime_value("telegram_webhook_secret", db)
    if expected and secret != expected:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")
    try:
        payload = await request.json()
    except Exception:
        return {"ok": True}
    message = payload.get("message") or {}
    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
    text = (message.get("text") or "").strip()
    from_user = message.get("from", {})
    tg_id = str(from_user.get("id", chat_id))
    if not chat_id or not text:
        return {"ok": True}

    # Link handling: /link <user_id> or /start
    link = db.query(TelegramLink).filter(TelegramLink.telegram_user_id == tg_id).first()
    if text.startswith("/link"):
        parts = text.split()
        if len(parts) == 2:
            user = db.query(User).filter(User.id == parts[1]).first()
            if user:
                if link:
                    link.user_id = user.id
                else:
                    db.add(TelegramLink(telegram_user_id=tg_id, user_id=user.id))
                    db.commit()
                await send_message(chat_id, f"Linked to {user.email}. Send a message to chat.", db=db)
                return {"ok": True}
        await send_message(chat_id, "Usage: /link <user_id> (ask an admin for your user ID)", db=db)
        return {"ok": True}

    if text == "/builds":
        if not link:
            await send_message(chat_id, "Link akun dulu: /link <user_id>", db=db)
            return {"ok": True}
        rows = (
            db.query(builds_service.Build)
            .filter(builds_service.Build.user_id == link.user_id)
            .order_by(builds_service.Build.created_at.desc())
            .limit(5)
            .all()
        )
        if not rows:
            await send_message(chat_id, "Belum ada build. Coba: /build buatkan website portfolio", db=db)
            return {"ok": True}
        lines = [f"• {b.status} — {(b.title or b.prompt)[:40]} ({b.id[:8]})" for b in rows]
        await send_message(chat_id, "Build terakhir:\n" + "\n".join(lines), db=db)
        return {"ok": True}

    if text == "/build" or text.startswith("/build "):
        prompt = text[len("/build"):].strip()
        if not link:
            await send_message(chat_id, "Link akun dulu: /link <user_id>", db=db)
            return {"ok": True}
        user = db.query(User).filter(User.id == link.user_id).first()
        if not user:
            await send_message(chat_id, "Akun tertaut tidak ditemukan. Link ulang.", db=db)
            return {"ok": True}
        if len(prompt) < 5:
            await send_message(
                chat_id,
                "Pakai: /build buatkan website company profile 3 halaman\n"
                "atau: /build bikin video slideshow 10 detik",
                db=db,
            )
            return {"ok": True}
        allowed, reason, _code = builds_service.can_create(db, user)
        if not allowed:
            await send_message(chat_id, reason, db=db)
            return {"ok": True}
        build = builds_service.create(db, user, prompt, kind="auto")
        await send_message(
            chat_id,
            f"🛠 Membangun: {build.prompt[:120]}\n"
            f"ID {build.id[:8]} · saya kirim ZIP-nya di sini kalau sudah selesai.",
            db=db,
        )
        import asyncio

        asyncio.create_task(_run_build_and_deliver(build.id, chat_id))
        return {"ok": True}

    if text == "/reset":
        _conversations.pop(tg_id, None)
        await send_message(chat_id, "Conversation reset.", db=db)
        return {"ok": True}

    if text == "/start":
        await send_message(chat_id, "Hi! I'm KATSU AI. Send /link <user_id> to connect your account, then just chat with me.", db=db)
        return {"ok": True}

    if not link:
        await send_message(chat_id, "Please link your account first: /link <user_id>", db=db)
        return {"ok": True}

    user = db.query(User).filter(User.id == link.user_id).first()
    if not user:
        await send_message(chat_id, "Linked account not found. Please re-link.", db=db)
        return {"ok": True}

    history = _conversations.get(tg_id, [])
    history.append({"role": "user", "content": text})
    history = history[-10:]
    _conversations[tg_id] = history
    try:
        from .skills import default_skill_prompt

        prompt = default_skill_prompt(db, user)
        payload_messages = history
        if prompt:
            payload_messages = [{"role": "system", "content": prompt}] + history
        result = await route_chat(db, payload_messages, model="auto", user_id=user.id)
        reply = result["content"]
        history.append({"role": "assistant", "content": reply})
        _conversations[tg_id] = history[-10:]
    except Exception as e:  # noqa: BLE001
        reply = f"Sorry, I couldn't generate a response: {e}"
    await send_message(chat_id, reply, db=db)
    return {"ok": True}
