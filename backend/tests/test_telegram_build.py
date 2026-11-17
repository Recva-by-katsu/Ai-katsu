"""Telegram `/build` command: the bot builds a project and sends the ZIP back."""
from __future__ import annotations

import pytest

from app.database import SessionLocal
from app.models import Build, TelegramLink, User
from app.routers import telegram as tg
from app.security import hash_password


def _linked_user() -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == "tg-builder@example.com").first()
        if not user:
            user = User(email="tg-builder@example.com", password_hash=hash_password("tg-password-123"),
                        role="user", display_name="TG Builder")
            db.add(user)
            db.commit()
            db.refresh(user)
        link = db.query(TelegramLink).filter(TelegramLink.telegram_user_id == "777").first()
        if not link:
            db.add(TelegramLink(telegram_user_id="777", user_id=user.id))
            db.commit()
        db.expunge(user)
        return user
    finally:
        db.close()


@pytest.fixture()
def no_delivery(monkeypatch):
    """Never talk to Telegram, never execute the queued build."""
    sent: list[str] = []

    async def fake_send(chat_id, text, db=None):
        sent.append(text)

    async def fake_deliver(build_id, chat_id):
        return None

    monkeypatch.setattr(tg, "send_message", fake_send)
    monkeypatch.setattr(tg, "_run_build_and_deliver", fake_deliver)
    return sent


def _post(client, text: str):
    return client.post("/v1/telegram/webhook", json={
        "message": {"chat": {"id": 777}, "from": {"id": 777}, "text": text},
    })


def test_build_without_link_asks_to_link(client, no_delivery):
    r = _post(client, "/build buatkan website portfolio")
    assert r.status_code == 200
    assert any("/link" in m for m in no_delivery)


def test_build_without_prompt_shows_usage(client, no_delivery):
    _linked_user()
    _post(client, "/build")
    assert any("/build buatkan website" in m for m in no_delivery)


def test_build_creates_a_job_and_acknowledges(client, no_delivery):
    user = _linked_user()
    r = _post(client, "/build buatkan website company profile")
    assert r.status_code == 200

    db = SessionLocal()
    try:
        build = (
            db.query(Build)
            .filter(Build.user_id == user.id)
            .order_by(Build.created_at.desc())
            .first()
        )
        assert build is not None
        assert "website company profile" in build.prompt
        assert build.status in ("queued", "planning", "running")
        build_id = build.id
    finally:
        db.close()

    assert any("Membangun" in m for m in no_delivery)
    assert any(build_id[:8] in m for m in no_delivery)


def test_builds_command_lists_recent(client, no_delivery):
    _linked_user()
    _post(client, "/builds")
    assert any("Build terakhir" in m or "Belum ada build" in m for m in no_delivery)


def test_document_sender_is_a_noop_without_token(monkeypatch, tmp_path):
    import asyncio

    monkeypatch.setattr(tg, "runtime_value", lambda key, db=None: "")
    file = tmp_path / "x.zip"
    file.write_bytes(b"PK")
    assert asyncio.run(tg.send_document("777", file, "caption")) is False
