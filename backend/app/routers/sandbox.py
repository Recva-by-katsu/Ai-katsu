"""Sandbox endpoints — let the AI build things and hand back a ZIP.

Flow (admin only):

    POST /v1/sandbox/jobs            -> create workspace (status=pending)
    POST /v1/sandbox/jobs/{id}/approve
    POST /v1/sandbox/jobs/{id}/exec  -> vet, run, log
    GET  /v1/sandbox/jobs/{id}/files
    GET  /v1/sandbox/jobs/{id}/archive   -> ZIP download
    DELETE /v1/sandbox/jobs/{id}

Every command is vetted twice: here (risk level + approval gate + daily quota)
and again inside the runner container. Nothing runs on the host: the runner has
its own filesystem namespace, a token and no mount of the application data.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import audit, require_admin
from ..models import SandboxCommand, SandboxJob, User
from ..services import sandbox as sb

router = APIRouter(tags=["sandbox"])
settings = get_settings()

JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class JobIn(BaseModel):
    title: str = Field(default="", max_length=200)
    goal: str = Field(default="", max_length=4000)


class ExecIn(BaseModel):
    cmd: str = Field(min_length=1, max_length=sb.MAX_CMD_CHARS)
    timeout: int | None = Field(default=None, ge=1, le=600)


def _job_or_404(db: Session, job_id: str) -> SandboxJob:
    if not JOB_ID_RE.match(job_id or ""):
        raise HTTPException(400, "job_id tidak valid")
    job = db.get(SandboxJob, job_id)
    if not job:
        raise HTTPException(404, "job tidak ditemukan")
    return job


def _serialize_job(job: SandboxJob, commands: list[SandboxCommand] | None = None) -> dict:
    data = {
        "id": job.id,
        "title": job.title or "",
        "goal": job.goal or "",
        "status": job.status,
        "approved_at": job.approved_at.isoformat() if job.approved_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }
    if commands is not None:
        data["commands"] = [
            {
                "id": c.id,
                "cmd": c.cmd,
                "risk": c.risk,
                "exit_code": c.exit_code,
                "stdout": c.stdout or "",
                "stderr": c.stderr or "",
                "duration_ms": c.duration_ms,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in commands
        ]
    return data


def _today_count(db: Session, user_id: str) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return (
        db.query(func.count(SandboxCommand.id))
        .filter(SandboxCommand.user_id == user_id, SandboxCommand.created_at >= since)
        .scalar()
        or 0
    )


@router.get("/sandbox/status")
async def sandbox_status(admin: User = Depends(require_admin)):
    info = await sb.health()
    return {
        **info,
        "require_approval": settings.sandbox_require_approval,
        "default_timeout": settings.sandbox_default_timeout,
        "max_timeout": settings.sandbox_max_timeout,
        "max_commands_per_day": settings.sandbox_max_commands_per_day,
        "allow_hosts": settings.sandbox_allow_hosts,
    }


@router.get("/sandbox/jobs")
def list_jobs(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    jobs = (
        db.query(SandboxJob)
        .filter(SandboxJob.status != "deleted")
        .order_by(SandboxJob.created_at.desc())
        .limit(50)
        .all()
    )
    ids = [j.id for j in jobs]
    counts = {}
    if ids:
        rows = (
            db.query(SandboxCommand.job_id, func.count(SandboxCommand.id))
            .filter(SandboxCommand.job_id.in_(ids))
            .group_by(SandboxCommand.job_id)
            .all()
        )
        counts = {job_id: n for job_id, n in rows}
    return [
        {**_serialize_job(j), "command_count": counts.get(j.id, 0)} for j in jobs
    ]


@router.post("/sandbox/jobs", status_code=201)
def create_job(
    payload: JobIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if not sb.enabled():
        raise HTTPException(503, "sandbox belum aktif — isi SANDBOX_TOKEN di .env lalu restart backend")
    status = "approved" if not settings.sandbox_require_approval else "pending"
    job = SandboxJob(
        user_id=admin.id,
        title=payload.title.strip() or "Untitled build",
        goal=payload.goal.strip(),
        status=status,
        approved_at=datetime.now(timezone.utc) if status == "approved" else None,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    audit(db, admin.id, "sandbox.job.create", f"{job.id} {job.title}",
          request.client.host if request.client else "")
    return _serialize_job(job, [])


@router.get("/sandbox/jobs/{job_id}")
def get_job(
    job_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    job = _job_or_404(db, job_id)
    commands = (
        db.query(SandboxCommand)
        .filter(SandboxCommand.job_id == job.id)
        .order_by(SandboxCommand.created_at.asc())
        .all()
    )
    return _serialize_job(job, commands)


@router.post("/sandbox/jobs/{job_id}/approve")
def approve_job(
    job_id: str,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    job = _job_or_404(db, job_id)
    if job.status == "deleted":
        raise HTTPException(400, "job sudah dihapus")
    job.status = "approved"
    job.approved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    audit(db, admin.id, "sandbox.job.approve", job.id,
          request.client.host if request.client else "")
    return _serialize_job(job)


@router.post("/sandbox/jobs/{job_id}/exec")
async def exec_in_job(
    job_id: str,
    payload: ExecIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    job = _job_or_404(db, job_id)
    if job.status == "deleted":
        raise HTTPException(400, "job sudah dihapus")

    verdict = sb.assess_command(payload.cmd)
    if verdict.blocked:
        audit(db, admin.id, "sandbox.exec.blocked", f"{job.id} {'; '.join(verdict.reasons)[:200]}",
              request.client.host if request.client else "")
        raise HTTPException(400, {"message": "perintah diblokir", "reasons": verdict.reasons})

    if verdict.level == "high" and job.status != "approved":
        raise HTTPException(
            409,
            {
                "message": "job belum disetujui; perintah berisiko tinggi butuh approval",
                "level": verdict.level,
                "reasons": verdict.reasons,
            },
        )
    if job.status == "pending" and settings.sandbox_require_approval:
        raise HTTPException(409, "job belum disetujui admin")

    if _today_count(db, admin.id) >= settings.sandbox_max_commands_per_day:
        raise HTTPException(429, "kuota perintah harian habis, coba lagi besok")

    timeout = min(
        payload.timeout or settings.sandbox_default_timeout,
        settings.sandbox_max_timeout,
    )

    try:
        result = await sb.exec_command(job.id, payload.cmd, timeout)
    except sb.SandboxError as exc:
        audit(db, admin.id, "sandbox.exec.error", f"{job.id} {str(exc)[:180]}",
              request.client.host if request.client else "")
        raise HTTPException(502, str(exc)) from exc

    stdout, cut_out = sb.clip(result.get("stdout", ""))
    stderr, cut_err = sb.clip(result.get("stderr", ""))
    row = SandboxCommand(
        job_id=job.id,
        user_id=admin.id,
        cmd=payload.cmd,
        risk=verdict.level,
        exit_code=int(result.get("exit_code", 0) or 0),
        stdout=stdout,
        stderr=stderr,
        duration_ms=int(result.get("duration_ms", 0) or 0),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    audit(db, admin.id, "sandbox.exec", f"{job.id} [{verdict.level}] {payload.cmd[:120]}",
          request.client.host if request.client else "")

    return {
        "id": row.id,
        "exit_code": row.exit_code,
        "stdout": row.stdout,
        "stderr": row.stderr,
        "duration_ms": row.duration_ms,
        "risk": row.risk,
        "reasons": verdict.reasons,
        "truncated": cut_out or cut_err,
        "timeout_seconds": timeout,
    }


@router.get("/sandbox/jobs/{job_id}/files")
async def job_files(job_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    job = _job_or_404(db, job_id)
    try:
        return await sb.list_files(job.id)
    except sb.SandboxError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/sandbox/jobs/{job_id}/archive")
async def job_archive(
    job_id: str,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    job = _job_or_404(db, job_id)
    try:
        blob = await sb.archive(job.id)
    except sb.SandboxError as exc:
        raise HTTPException(404 if "kosong" in str(exc) else 502, str(exc)) from exc
    audit(db, admin.id, "sandbox.archive", job.id,
          request.client.host if request.client else "")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", job.title or job.id).strip("-") or job.id
    return StreamingResponse(
        iter([blob]),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name[:60]}.zip"',
            "Content-Length": str(len(blob)),
        },
    )


@router.delete("/sandbox/jobs/{job_id}", status_code=204)
async def delete_job(
    job_id: str,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    job = _job_or_404(db, job_id)
    try:
        await sb.delete_job(job.id)
    except Exception:  # noqa: BLE001 - workspace cleanup is best effort
        pass
    db.query(SandboxCommand).filter(SandboxCommand.job_id == job.id).delete()
    db.delete(job)
    db.commit()
    audit(db, admin.id, "sandbox.job.delete", job.id,
          request.client.host if request.client else "")
    return Response(status_code=204)
