"""KATSU AI Autopilot — FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from .config import get_settings
from .database import SessionLocal, init_db
from .models import ResearchSource, User
from .routers import admin, auth, chat, health, knowledge, memory, telegram, whatsapp
from .security import hash_password

settings = get_settings()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("katsu")

# Curated starting points for autonomous research. Operators can edit, disable
# or delete every entry from Dashboard -> Web Learning.
DEFAULT_RESEARCH_SOURCES = [
    ("https://www.postgresql.org/news.rss", "rss", "official"),
    ("https://blog.python.org/feeds/posts/default?alt=rss", "rss", "official"),
    ("https://fastapi.tiangolo.com/feed_rss_created.xml", "rss", "official"),
    ("https://github.blog/security/feed/", "rss", "trusted"),
    ("https://feeds.feedburner.com/TheHackersNews", "rss", "web"),
]


def seed_research_sources() -> None:
    """Create the curated source list once; never touches operator changes."""
    db = SessionLocal()
    try:
        if db.query(ResearchSource).count() > 0:
            return
        for url, kind, trust in DEFAULT_RESEARCH_SOURCES:
            db.add(ResearchSource(url=url, kind=kind, trust_level=trust, is_enabled=True))
        db.commit()
        logger.info("Seeded %d default research sources", len(DEFAULT_RESEARCH_SOURCES))
    except Exception:  # pragma: no cover - seeding must never block startup
        db.rollback()
        logger.warning("Could not seed default research sources", exc_info=True)
    finally:
        db.close()

def client_ip(request: Request) -> str:
    """Rate-limit key: real client IP behind Caddy/nginx.

    The backend is never published directly (only Caddy exposes 80/443), so the
    first X-Forwarded-For entry is written by our own proxy and is trustworthy.
    Without this, every client would share Caddy's container IP and hit a single
    global rate-limit bucket.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        candidate = forwarded.split(",")[0].strip()
        if candidate:
            return candidate
    return get_remote_address(request)


limiter = Limiter(key_func=client_ip, default_limits=[f"{settings.rate_limit_per_minute}/minute"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Seed initial admin from env (created by installer)
    import os

    admin_email = os.environ.get("KATSU_ADMIN_EMAIL", "")
    admin_password = os.environ.get("KATSU_ADMIN_PASSWORD", "")
    if admin_email and admin_password:
        db = SessionLocal()
        try:
            existing = db.query(User).filter(User.email == admin_email.lower()).first()
            if not existing:
                db.add(User(email=admin_email.lower(), password_hash=hash_password(admin_password),
                            role="super_admin", display_name="Admin"))
                db.commit()
                logger.info("Seeded initial admin: %s", admin_email)
        finally:
            db.close()
    seed_research_sources()
    yield


app = FastAPI(title=settings.app_name, version="1.0.2", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


# Public health (no /v1 prefix for infra probes)
app.include_router(health.router)

# Versioned API
prefix = settings.api_prefix
app.include_router(auth.router, prefix=prefix)
app.include_router(chat.router, prefix=prefix)
app.include_router(memory.router, prefix=prefix)
app.include_router(knowledge.router, prefix=prefix)
app.include_router(admin.router, prefix=prefix)
app.include_router(telegram.router, prefix=prefix)
app.include_router(whatsapp.router, prefix=prefix)


@app.get("/")
def root():
    return {"service": settings.app_name, "version": "1.0.0", "docs": "/docs", "health": "/health"}


@app.get("/healthz")
def healthz():
    """Liveness probe for Docker/Caddy — no auth, no database dependency."""
    return {"ok": True, "status": "ok"}
