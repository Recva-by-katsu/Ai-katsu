"""Admin: providers, models, research, settings, logs and backup."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import audit, require_admin
from ..models import (AuditLog, Chunk, Dataset, Document, Memory, Provider, ResearchRun, ResearchSource,
                     Setting, TelegramLink, TrainingJob, UsageRecord, User, WhatsAppLink)
from ..schemas import ProviderCreate, ProviderUpdate, ResearchSourceCreate
from ..security import encrypt_secret
from ..services.providers import OllamaAdapter, OpenAICompatibleAdapter
from ..services import research as research_svc

settings = get_settings()
router = APIRouter(tags=["admin"])


# ---------- Providers ----------
@router.get("/admin/providers")
def list_providers(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(Provider).order_by(Provider.priority.asc()).all()
    return [
        {"id": p.id, "name": p.name, "kind": p.kind, "base_url": p.base_url,
         "has_key": bool(p.api_key_encrypted), "models": p.models, "priority": p.priority,
         "is_enabled": p.is_enabled, "timeout_seconds": p.timeout_seconds, "max_retries": p.max_retries,
         "cost_per_1k_input": p.cost_per_1k_input, "cost_per_1k_output": p.cost_per_1k_output}
        for p in rows
    ]


@router.post("/admin/providers", status_code=201)
def create_provider(payload: ProviderCreate, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    if db.query(Provider).filter(Provider.name == payload.name).first():
        raise HTTPException(status_code=409, detail="Provider name exists")
    p = Provider(name=payload.name, kind=payload.kind, base_url=payload.base_url,
                 api_key_encrypted=encrypt_secret(payload.api_key), models=payload.models,
                 priority=payload.priority, is_enabled=payload.is_enabled,
                 timeout_seconds=payload.timeout_seconds, max_retries=payload.max_retries,
                 cost_per_1k_input=payload.cost_per_1k_input, cost_per_1k_output=payload.cost_per_1k_output)
    db.add(p)
    db.commit()
    db.refresh(p)
    audit(db, admin.id, "provider.create", p.name, request.client.host if request.client else "")
    return {"id": p.id, "name": p.name}


@router.patch("/admin/providers/{provider_id}")
def update_provider(provider_id: str, payload: ProviderUpdate, request: Request,
                    db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    p = db.query(Provider).filter(Provider.id == provider_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Provider not found")
    data = payload.model_dump(exclude_unset=True)
    if "api_key" in data and data["api_key"]:
        p.api_key_encrypted = encrypt_secret(data.pop("api_key"))
    else:
        data.pop("api_key", None)
    for k, v in data.items():
        setattr(p, k, v)
    db.commit()
    audit(db, admin.id, "provider.update", p.name, request.client.host if request.client else "")
    return {"id": p.id, "name": p.name}


@router.delete("/admin/providers/{provider_id}", status_code=204)
def delete_provider(provider_id: str, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    p = db.query(Provider).filter(Provider.id == provider_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Provider not found")
    db.delete(p)
    db.commit()
    audit(db, admin.id, "provider.delete", provider_id, request.client.host if request.client else "")
    return None


@router.post("/admin/providers/{provider_id}/test")
async def test_provider(provider_id: str, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)):
    p = db.query(Provider).filter(Provider.id == provider_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Provider not found")
    adapter = OpenAICompatibleAdapter(p)
    ok = await adapter.health()
    models = await adapter.list_models() if ok else []
    return {"ok": ok, "models": models[:20]}


# ---------- Models (Ollama) ----------
@router.get("/admin/models")
async def admin_models(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    ollama = OllamaAdapter()
    installed = await ollama.list_models()
    healthy = await ollama.health()
    recommended = ["qwen2.5:1.5b", "qwen2.5:3b", "llama3.2:1b", "llama3.2:3b"]
    return {"healthy": healthy, "installed": installed, "recommended": recommended,
            "default_model": settings.ollama_default_model}


@router.post("/admin/models/pull")
async def pull_model(payload: dict, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    model = (payload.get("model") or "").strip()
    if not model:
        raise HTTPException(status_code=400, detail="model required")
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            resp = await client.post(f"{settings.ollama_base_url.rstrip('/')}/api/pull", json={"model": model, "stream": False})
            resp.raise_for_status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Pull failed: {e}")
    return {"model": model, "status": "pulled"}


@router.delete("/admin/models/{model_name:path}")
async def delete_model(model_name: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.request("DELETE", f"{settings.ollama_base_url.rstrip('/')}/api/delete", json={"model": model_name})
            resp.raise_for_status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Delete failed: {e}")
    return {"model": model_name, "status": "deleted"}


# ---------- Research ----------
@router.get("/admin/research/sources")
def list_sources(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(ResearchSource).order_by(ResearchSource.created_at.desc()).all()
    return [{"id": s.id, "url": s.url, "kind": s.kind, "trust_level": s.trust_level,
             "is_enabled": s.is_enabled, "last_fetched_at": s.last_fetched_at.isoformat() if s.last_fetched_at else None}
            for s in rows]


@router.post("/admin/research/sources", status_code=201)
def add_source(payload: ResearchSourceCreate, request: Request, db: Session = Depends(get_db),
               admin: User = Depends(require_admin)):
    ok, reason = research_svc.is_safe_url(payload.url)
    if not ok:
        raise HTTPException(status_code=400, detail=f"Unsafe URL: {reason}")
    if db.query(ResearchSource).filter(ResearchSource.url == payload.url).first():
        raise HTTPException(status_code=409, detail="Source already exists")
    s = ResearchSource(url=payload.url, kind=payload.kind, trust_level=payload.trust_level)
    db.add(s)
    db.commit()
    db.refresh(s)
    audit(db, admin.id, "research.source.add", payload.url, request.client.host if request.client else "")
    return {"id": s.id, "url": s.url}


@router.delete("/admin/research/sources/{source_id}", status_code=204)
def delete_source(source_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    s = db.query(ResearchSource).filter(ResearchSource.id == source_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Source not found")
    db.delete(s)
    db.commit()
    return None


@router.post("/admin/research/run")
async def run_research_now(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    run = await research_svc.run_research(db, admin)
    return {"id": run.id, "status": run.status, "sources_checked": run.sources_checked,
            "documents_added": run.documents_added, "error": run.error}


@router.get("/admin/research/runs")
def list_runs(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(ResearchRun).order_by(ResearchRun.started_at.desc()).limit(50).all()
    return [{"id": r.id, "status": r.status, "sources_checked": r.sources_checked,
             "documents_added": r.documents_added, "error": r.error,
             "started_at": r.started_at.isoformat() if r.started_at else "",
             "finished_at": r.finished_at.isoformat() if r.finished_at else None}
            for r in rows]


# ---------- Logs / Backup ----------
@router.get("/admin/logs")
def get_logs(limit: int = 100, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(limit, 500)).all()
    return [{"id": r.id, "user_id": r.user_id, "action": r.action, "detail": r.detail,
             "ip_address": r.ip_address, "created_at": r.created_at.isoformat() if r.created_at else ""}
            for r in rows]


@router.post("/admin/backup")
def trigger_backup(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Best-effort host backup trigger.

    Full backups (database + uploads + config) must be created on the VPS host
    with ``sudo bash backup.sh`` because they need docker and host paths.
    This endpoint runs the script when the container has it mounted, and
    otherwise reports the exact command to run.
    """
    import shutil
    import subprocess

    script = None
    for candidate in (Path("backup.sh"), Path("scripts/backup.sh"), Path("/app/backup.sh")):
        if candidate.exists():
            script = candidate
            break
    if script is None:
        return {"ok": False, "mode": "host-required",
                "output": "Full backups run on the VPS host: sudo bash backup.sh\n"
                          "Use the JSON export button for an in-browser logical dump."}
    if shutil.which("docker") is None and "db" in os.environ.get("DATABASE_URL", ""):
        return {"ok": False, "mode": "host-required",
                "output": "Docker CLI is not available inside the backend container. "
                          "Run on the host: sudo bash backup.sh"}
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=120)
    return {"ok": result.returncode == 0, "output": (result.stdout + result.stderr)[-2000:]}


@router.get("/admin/backup/export")
def export_data(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Portable JSON export of every logical table (restore-friendly, no binaries).

    Secrets are exported exactly as stored (encrypted provider keys, key hashes),
    so treat the file as sensitive.
    """
    models = [User, AuditLog, Provider, UsageRecord, Memory, Document, Chunk, ResearchSource,
              ResearchRun, Dataset, TrainingJob, Setting, TelegramLink, WhatsAppLink]
    payload = {
        "format": "katsu-json-v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "app": settings.app_name,
        "tables": {},
    }
    from ..models import ApiKey, VideoAsset, VideoProject, VideoTemplate
    models.insert(1, ApiKey)
    models.extend([VideoTemplate, VideoAsset, VideoProject])
    for model in models:
        rows = db.query(model).all()
        payload["tables"][model.__tablename__] = [
            {col.name: getattr(row, col.name) for col in model.__table__.columns} for row in rows
        ]
    body = json.dumps(payload, default=str, ensure_ascii=False)
    filename = f"katsu-export-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    return Response(content=body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
