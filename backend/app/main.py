"""KATSU AI Autopilot — FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from .agent_docs import PUBLIC_PATHS, build_llms_txt, build_meta
from .config import get_settings
from .database import SessionLocal, init_db
from .models import ResearchSource, User
from .routers import (
    admin,
    auth,
    builds,
    chat,
    health,
    knowledge,
    memory,
    sandbox,
    skills,
    video,
)
from .security import hash_password
from .services import builds as builds_service
from .services.editor import EditorError
from .version import __version__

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
    # A build cannot survive a restart: the container workspace outlives the
    # process, but the asyncio task that drives it does not. Mark them failed so
    # the UI never shows a build stuck at "running".
    db = SessionLocal()
    try:
        stale = builds_service.recover_stale(db)
        if stale:
            logger.info("Marked %s interrupted build(s) as failed", stale)
    finally:
        db.close()
    yield


API_DESCRIPTION = """
Self-hosted, OpenAI-compatible AI platform. Everything under `/v1` is
authenticated with `Authorization: Bearer <token>`:

* **API key** — `sk-katsu-…`, created in the dashboard (API keys → Create).
  Use this for scripts, bots and integrations.
* **JWT** — from `POST /v1/auth/login`, used by the web UI.

**Try it out:** click **Authorize** (top right), paste your key, then use
*Try it out* on any endpoint below.

Machine-readable guides: [`/llms.txt`](/llms.txt) for AI agents,
[`/openapi.json`](/openapi.json) for code generation, [`/v1/meta`](/v1/meta)
for capabilities as JSON.
"""

app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description=API_DESCRIPTION,
    lifespan=lifespan,
    openapi_tags=[
        {"name": "chat", "description": "OpenAI-compatible chat + vision."},
        {"name": "builds", "description": "AI builder: prompt → project → ZIP."},
        {"name": "sandbox", "description": "Admin console for the isolated runner."},
        {"name": "skills", "description": "Reusable system prompts."},
        {"name": "knowledge", "description": "RAG documents and search."},
        {"name": "memory", "description": "Per-user persistent facts."},
        {"name": "auth", "description": "Login, users, API keys."},
        {"name": "admin", "description": "Providers, models, settings, backup."},
    ],
)


def _public_base(request: Request) -> str:
    """Public scheme://host, honouring the reverse proxy that fronts us."""
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{proto}://{host}".rstrip("/")


def custom_openapi():
    """Inject the bearer scheme so /docs can actually authorise requests.

    FastAPI only renders the **Authorize** button when a security scheme is
    declared in the schema. Auth here is parsed from the raw header, so without
    this the docs were read-only — no place to paste a key.
    """
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
    )
    schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
    schemes["HTTPBearer"] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT or sk-katsu API key",
        "description": (
            "Paste an API key (`sk-katsu-…`, Dashboard → API keys) or a JWT from "
            "`POST /v1/auth/login`. Sent as `Authorization: Bearer <token>`."
        ),
    }
    for path, operations in schema.get("paths", {}).items():
        if path in PUBLIC_PATHS:
            continue
        for method, operation in operations.items():
            if method.lower() in {"get", "post", "put", "patch", "delete"}:
                operation.setdefault("security", [{"HTTPBearer": []}])
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    # Bearer-token clients do not need credits; "*" + credentials is invalid CORS
    # and made browsers silently drop responses in some cases.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.exception_handler(EditorError)
async def editor_error(request: Request, exc: EditorError):
    return JSONResponse(status_code=exc.status, content={"detail": str(exc)})


# Public health (no /v1 prefix for infra probes)
app.include_router(health.router)

# Versioned API
prefix = settings.api_prefix
@app.get("/v1/docs/openapi.json", tags=["documentation"], summary="Download the OpenAPI schema")
def download_openapi():
    return JSONResponse(app.openapi(), headers={"Content-Disposition": 'attachment; filename="katsu-openapi.json"'})


@app.get("/v1/docs/api.md", tags=["documentation"], summary="Download the API guide")
def download_api_guide(request: Request):
    return PlainTextResponse(build_llms_txt(app, _public_base(request)), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="katsu-api-guide.md"'})


app.include_router(auth.router, prefix=prefix)
app.include_router(chat.router, prefix=prefix)
app.include_router(memory.router, prefix=prefix)
app.include_router(knowledge.router, prefix=prefix)
app.include_router(skills.router, prefix=prefix)
app.include_router(admin.router, prefix=prefix)
app.include_router(sandbox.router, prefix=prefix)
app.include_router(builds.router, prefix=prefix)
app.include_router(video.router, prefix=prefix)


LANDING_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
    background: #0b0d12; color: #e6e8ee;
    font: 15px/1.6 ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  main {{ max-width: 640px; padding: 32px; }}
  h1 {{ font-size: 1.5rem; margin: 0 0 4px; }}
  p {{ color: #9aa3b2; margin: 0 0 24px; }}
  ul {{ list-style: none; padding: 0; margin: 0; }}
  li {{ border: 1px solid #1e2330; border-radius: 10px; padding: 12px 14px; margin-bottom: 10px;
    display: flex; justify-content: space-between; gap: 16px; background: #11141c; }}
  a {{ color: #6ea8fe; text-decoration: none; }}
  code {{ color: #8ee2a6; }}
</style>
</head>
<body>
<main>
  <h1>{name}</h1>
  <p>Self-hosted, OpenAI-compatible API. Version <code>{version}</code>.</p>
  <ul>
    <li><span>Interactive API documentation</span><a href="/docs">/docs</a></li>
    <li><span>Health &amp; version</span><a href="/health">/health</a></li>
    <li><span>Download OpenAPI schema</span><a href="/v1/docs/openapi.json">JSON</a></li>
    <li><span>Download API guide</span><a href="/v1/docs/api.md">Markdown</a></li>
    <li><span>Guide for AI agents</span><a href="/llms.txt">/llms.txt</a></li>
    <li><span>Capabilities (JSON)</span><a href="/v1/meta">/v1/meta</a></li>
    <li><span>Chat completions</span><code>POST /v1/chat/completions</code></li>
    <li><span>Models</span><code>GET /v1/models</code></li>
  </ul>
  <p style="margin-top:24px">Authenticate with <code>Authorization: Bearer sk-katsu-…</code>.
  The admin dashboard is served on its own domain.</p>
</main>
</body>
</html>
"""


@app.get("/", include_in_schema=False)
def root():
    """Human-friendly landing page.

    Returns HTML with an explicit content type: serving JSON or a bare text body
    here made some browsers download the response as a file instead of showing
    it, which looked like the API was broken.
    """
    return HTMLResponse(
        LANDING_PAGE.format(name=settings.app_name, version=__version__),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/llms.txt", include_in_schema=False, response_class=PlainTextResponse)
def llms_txt(request: Request):
    """Guide for AI agents: auth, endpoints, shapes, errors, limits."""
    return PlainTextResponse(
        build_llms_txt(app, _public_base(request)),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/v1/meta", tags=["auth"], summary="Capabilities and endpoint index (no auth)")
def meta(request: Request):
    data = build_meta(app, __version__)
    data["base_url"] = _public_base(request)
    return data


@app.get("/v1", include_in_schema=False)
@app.get("/v1/", include_in_schema=False)
def api_root():
    """The bare API prefix is not an endpoint — send browsers to the docs."""
    return RedirectResponse(url="/docs", status_code=307)


@app.get("/healthz")
def healthz():
    """Liveness probe for Docker/Caddy — no auth, no database dependency."""
    return {"ok": True, "status": "ok"}
