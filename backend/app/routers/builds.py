"""AI builder API — a user asks for a project, gets a ZIP back.

    POST   /v1/builds                  {"prompt": "buatkan website company profile", "kind": "auto"}
    GET    /v1/builds                  list (own builds; admins see everyone's)
    GET    /v1/builds/{id}             status + per-command log
    GET    /v1/builds/{id}/download    the finished ZIP
    POST   /v1/builds/{id}/approve     admin: clear a command that needs review
    POST   /v1/builds/{id}/cancel      stop the build
    DELETE /v1/builds/{id}             remove the build, its ZIP and workspace

Users may create builds (that is the point — "minta bot bikin website"), but
every command still passes the sandbox policy: safe installs run automatically,
unknown hosts wait for an admin, escapes are blocked.
"""
from __future__ import annotations

import re
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import audit, get_current_user, require_admin
from ..models import Build, User
from ..services import builds
from ..services import sandbox as sb

router = APIRouter(tags=["builds"])
settings = get_settings()


class BuildIn(BaseModel):
    prompt: str = Field(min_length=5, max_length=4000)
    kind: str = Field(default="auto", pattern="^(auto|website|video|script)$")


class ApprovalIn(BaseModel):
    confirm: bool = True


def _load(db: Session, build_id: str, user: User) -> Build:
    build = db.get(Build, build_id)
    if not build:
        raise HTTPException(404, "build tidak ditemukan")
    if build.user_id != user.id and user.role not in ("admin", "super_admin"):
        raise HTTPException(403, "build ini milik user lain")
    return build


@router.get("/builds/status")
def builds_status(user: User = Depends(get_current_user)):
    return {
        "enabled": bool(settings.build_enabled and sb.enabled()),
        "planner": "llm+templates" if settings.build_use_llm else "templates",
        "kinds": list(builds.KINDS),
        "max_steps": settings.build_max_steps,
        "step_timeout": settings.build_step_timeout,
        "daily_limit": settings.build_daily_limit,
        "max_zip_mb": settings.build_max_zip_mb,
        "auto_approve": settings.sandbox_auto_approve,
    }


@router.post("/builds", status_code=201)
async def create_build(
    payload: BuildIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    allowed, reason = builds.can_create(db, user)
    if not allowed:
        raise HTTPException(429 if "Kuota" in reason else 503, reason)

    build = builds.create(db, user, payload.prompt, payload.kind)
    audit(db, user.id, "build.create", f"{build.id} {payload.prompt[:80]}",
          request.client.host if request.client else "")
    return builds.serialize(build)


@router.get("/builds")
def list_builds(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(Build)
    if user.role not in ("admin", "super_admin"):
        query = query.filter(Build.user_id == user.id)
    rows = query.order_by(Build.created_at.desc()).limit(50).all()
    return [builds.serialize(b, include_steps=False) for b in rows]


@router.get("/builds/{build_id}")
def get_build(build_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return builds.serialize(_load(db, build_id, user))


@router.get("/builds/{build_id}/download")
def download_build(
    build_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    build = _load(db, build_id, user)
    if build.status != "ready":
        raise HTTPException(409, f"build belum selesai (status: {build.status})")
    path = builds.zip_path(build.id)
    if not path.exists():
        raise HTTPException(404, "file ZIP sudah tidak ada — jalankan build ulang")
    audit(db, user.id, "build.download", build.id,
          request.client.host if request.client else "")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", build.title or "katsu-build").strip("-") or "katsu-build"
    return FileResponse(path, media_type="application/zip", filename=f"{name[:60]}.zip")


@router.post("/builds/{build_id}/approve")
def approve_build(
    build_id: str,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    build = db.get(Build, build_id)
    if not build:
        raise HTTPException(404, "build tidak ditemukan")
    if build.status != "waiting_approval":
        raise HTTPException(409, f"build tidak sedang menunggu persetujuan (status: {build.status})")
    if not builds.approve(db, build):
        raise HTTPException(409, "tidak ada langkah yang bisa disetujui")
    audit(db, admin.id, "build.approve", build.id,
          request.client.host if request.client else "")
    builds.start(build.id)
    return builds.serialize(build)


@router.post("/builds/{build_id}/cancel")
async def cancel_build(
    build_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    build = _load(db, build_id, user)
    if build.status in ("ready", "failed", "cancelled"):
        raise HTTPException(409, f"build sudah {build.status}")
    builds.cancel(db, build)
    audit(db, user.id, "build.cancel", build.id,
          request.client.host if request.client else "")
    try:
        await sb.delete_job(build.id)
    except Exception:  # noqa: BLE001 - workspace cleanup is best effort
        pass
    return builds.serialize(build, include_steps=False)


@router.delete("/builds/{build_id}", status_code=204)
async def delete_build(
    build_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    build = _load(db, build_id, user)
    audit(db, user.id, "build.delete", build.id,
          request.client.host if request.client else "")
    try:
        await sb.delete_job(build.id)
    except Exception:  # noqa: BLE001
        pass
    path = builds.zip_path(build.id)
    if path.exists():
        path.unlink()
    db.delete(build)
    db.commit()
    return None
