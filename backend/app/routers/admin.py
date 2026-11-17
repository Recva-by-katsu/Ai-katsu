"""Admin: providers, models, research, finetune, settings, logs, backup."""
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
from ..schemas import DatasetCreate, ProviderCreate, ProviderUpdate, ResearchSourceCreate, SettingUpdate, TrainingJobCreate
from ..security import encrypt_secret
from ..services.providers import OllamaAdapter, OpenAICompatibleAdapter
from ..services import research as research_svc
from ..services.runtime import MASK, is_secret_key, mask_value, runtime_value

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
    import httpx
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            resp = await client.post(f"{settings.ollama_base_url.rstrip('/')}/api/pull", json={"model": model})
            resp.raise_for_status()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Pull failed: {e}")
    return {"model": model, "status": "pulled"}


@router.delete("/admin/models/{model_name:path}")
async def delete_model(model_name: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    import httpx
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.delete(f"{settings.ollama_base_url.rstrip('/')}/api/delete", json={"model": model_name})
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


# ---------- Fine-tuning ----------
@router.get("/admin/finetune/datasets")
def list_datasets(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(Dataset).order_by(Dataset.created_at.desc()).all()
    return [{"id": d.id, "name": d.name, "version": d.version, "row_count": d.row_count,
             "status": d.status, "created_at": d.created_at.isoformat() if d.created_at else ""}
            for d in rows]


@router.post("/admin/finetune/datasets", status_code=201)
def create_dataset(payload: DatasetCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    d = Dataset(name=payload.name, version=payload.version, owner_id=admin.id)
    db.add(d)
    db.commit()
    db.refresh(d)
    return {"id": d.id, "name": d.name, "version": d.version}


@router.post("/admin/finetune/datasets/{dataset_id}/import")
async def import_dataset(dataset_id: str, request: Request, db: Session = Depends(get_db),
                         admin: User = Depends(require_admin)):
    """Import JSONL rows: {"messages": [...]} or {"prompt":..,"completion":..}."""
    body = await request.body()
    text = body.decode("utf-8", errors="ignore")
    rows = [ln.strip() for ln in text.splitlines() if ln.strip()]
    valid = 0
    for ln in rows:
        try:
            obj = json.loads(ln)
            if "messages" in obj or ("prompt" in obj and "completion" in obj) or ("instruction" in obj):
                valid += 1
        except json.JSONDecodeError:
            continue
    d = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Dataset not found")
    # Persist raw JSONL under data dir (portable, backed up)
    data_dir = Path(os.environ.get("KATSU_DATA_DIR", "./data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / f"dataset_{d.id}_{d.version}.jsonl"
    path.write_text(text, encoding="utf-8")
    d.storage_path = str(path)
    d.row_count = valid
    d.status = "validated" if valid > 0 else "draft"
    db.commit()
    return {"id": d.id, "valid_rows": valid, "total_rows": len(rows), "status": d.status}


@router.get("/admin/finetune/datasets/{dataset_id}/export")
def export_dataset(dataset_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    d = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not d or not d.storage_path or not Path(d.storage_path).exists():
        raise HTTPException(status_code=404, detail="Dataset file not found")
    return {"name": d.name, "version": d.version, "rows": Path(d.storage_path).read_text(encoding="utf-8").splitlines()}


@router.get("/admin/finetune/jobs")
def list_jobs(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(TrainingJob).order_by(TrainingJob.created_at.desc()).all()
    return [{"id": j.id, "name": j.name, "method": j.method, "base_model": j.base_model,
             "status": j.status, "artifact_path": j.artifact_path, "error": j.error,
             "created_at": j.created_at.isoformat() if j.created_at else ""}
            for j in rows]


@router.post("/admin/finetune/jobs", status_code=201)
def create_job(payload: TrainingJobCreate, request: Request, db: Session = Depends(get_db),
               admin: User = Depends(require_admin)):
    job = TrainingJob(dataset_id=payload.dataset_id, name=payload.name, method=payload.method,
                      base_model=payload.base_model, config=payload.config, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)
    audit(db, admin.id, "finetune.job.create", job.name, request.client.host if request.client else "")
    # NOTE: actual training runs on external GPU infra; job record + config export is the handoff.
    return {"id": job.id, "name": job.name, "status": job.status,
            "note": "Training executes on external GPU infrastructure. Export dataset + job config to launch."}


# ---------- Settings / Logs / Backup ----------
@router.get("/admin/settings")
def get_settings_api(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Return all DB-backed settings. Secret values are masked."""
    rows = db.query(Setting).all()
    return {r.key: mask_value(r.key, r.value) for r in rows}


@router.put("/admin/settings")
def update_settings(payload: SettingUpdate, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    # Never let a masked placeholder overwrite a stored secret.
    if is_secret_key(payload.key) and payload.value == MASK:
        return {"key": payload.key, "value": MASK, "unchanged": True}
    row = db.query(Setting).filter(Setting.key == payload.key).first()
    if row:
        row.value = payload.value
    else:
        db.add(Setting(key=payload.key, value=payload.value))
    db.commit()
    audit(db, admin.id, "settings.update", payload.key, request.client.host if request.client else "")
    return {"key": payload.key, "value": mask_value(payload.key, payload.value)}


# ---------- Messaging integration management ----------
@router.get("/admin/telegram/links")
def list_telegram_links(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(TelegramLink).order_by(TelegramLink.created_at.desc()).all()
    return [{"id": r.id, "telegram_user_id": r.telegram_user_id, "user_id": r.user_id,
             "created_at": r.created_at.isoformat() if r.created_at else ""} for r in rows]


@router.delete("/admin/telegram/links/{link_id}", status_code=204)
def delete_telegram_link(link_id: str, request: Request, db: Session = Depends(get_db),
                         admin: User = Depends(require_admin)):
    row = db.query(TelegramLink).filter(TelegramLink.id == link_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Link not found")
    db.delete(row)
    db.commit()
    audit(db, admin.id, "telegram.unlink", link_id, request.client.host if request.client else "")
    return None


@router.post("/admin/telegram/test")
async def telegram_test(payload: dict, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)):
    token = runtime_value("telegram_bot_token")
    chat_id = str(payload.get("chat_id", "")).strip()
    text = payload.get("text") or "KATSU AI test message"
    if not token:
        raise HTTPException(status_code=400, detail="Telegram bot token not configured")
    if not chat_id:
        raise HTTPException(status_code=400, detail="chat_id is required")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                     json={"chat_id": chat_id, "text": text[:4000]})
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "error": f"Request failed: {exc}"}
    return {"ok": bool(data.get("ok")), "response": data.get("description", "")}


@router.post("/admin/telegram/set-webhook")
async def telegram_set_webhook(payload: dict, db: Session = Depends(get_db),
                               admin: User = Depends(require_admin)):
    token = runtime_value("telegram_bot_token")
    url = str(payload.get("url", "")).strip()
    if not token:
        raise HTTPException(status_code=400, detail="Telegram bot token not configured")
    if not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="Webhook URL must be public HTTPS")
    body: dict = {"url": url, "allowed_updates": ["message"]}
    secret = runtime_value("telegram_webhook_secret")
    if secret:
        body["secret_token"] = secret
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(f"https://api.telegram.org/bot{token}/setWebhook", json=body)
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "error": f"Request failed: {exc}"}
    return {"ok": bool(data.get("ok")), "response": data.get("description", "")}


@router.get("/admin/telegram/status")
async def telegram_status(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Diagnose "the bot is not online".

    A Telegram bot has no presence indicator: it only receives messages through
    a registered webhook (this app does not poll). A valid token with no webhook
    therefore looks like an offline bot. This endpoint reports both facts plus
    the URL the webhook should point at.
    """
    token = runtime_value("telegram_bot_token", db)
    api_domain = runtime_value("api_domain", db)
    result = {
        "token_configured": bool(token),
        "api_domain": api_domain,
        "expected_webhook_url": f"https://{api_domain}/v1/telegram/webhook" if api_domain else "",
        "webhook_secret_configured": bool(runtime_value("telegram_webhook_secret", db)),
        "ok": False,
        "bot": None,
        "webhook": None,
        "error": "",
    }
    if not token:
        result["error"] = ("No bot token configured. Paste it below (Dashboard → Telegram) "
                           "or set TELEGRAM_BOT_TOKEN in .env and restart the backend.")
        return result
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            me = (await client.get(f"https://api.telegram.org/bot{token}/getMe")).json()
            hook = (await client.get(f"https://api.telegram.org/bot{token}/getWebhookInfo")).json()
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"Telegram API unreachable: {exc}"
        return result

    result["bot"] = me.get("result") if me.get("ok") else None
    result["webhook"] = hook.get("result") if hook.get("ok") else None
    result["ok"] = bool(me.get("ok") and hook.get("ok"))
    if not me.get("ok"):
        result["error"] = me.get("description") or "getMe failed — the token may be wrong or revoked."
    elif not (hook.get("result") or {}).get("url"):
        result["error"] = ("Token is valid but no webhook is registered, so the bot never receives "
                           "messages. Use 'Register webhook' below (HTTPS must already work).")
    return result


@router.get("/admin/whatsapp/links")
def list_whatsapp_links(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = db.query(WhatsAppLink).order_by(WhatsAppLink.created_at.desc()).all()
    return [{"id": r.id, "whatsapp_id": r.whatsapp_id, "user_id": r.user_id or "", "opted_in": r.opted_in,
             "created_at": r.created_at.isoformat() if r.created_at else ""} for r in rows]


@router.delete("/admin/whatsapp/links/{link_id}", status_code=204)
def delete_whatsapp_link(link_id: str, request: Request, db: Session = Depends(get_db),
                         admin: User = Depends(require_admin)):
    row = db.query(WhatsAppLink).filter(WhatsAppLink.id == link_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Link not found")
    db.delete(row)
    db.commit()
    audit(db, admin.id, "whatsapp.unlink", link_id, request.client.host if request.client else "")
    return None


@router.post("/admin/whatsapp/test")
async def whatsapp_test(payload: dict, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)):
    token = runtime_value("whatsapp_access_token")
    phone_id = runtime_value("whatsapp_phone_number_id")
    to = str(payload.get("to", "")).strip()
    if not token or not phone_id:
        raise HTTPException(status_code=400, detail="WhatsApp Cloud API credentials not configured")
    if not to:
        raise HTTPException(status_code=400, detail="Recipient number is required")
    body = {"messaging_product": "whatsapp", "to": to, "type": "text",
            "text": {"body": str(payload.get("text") or "KATSU AI test message")[:4000]}}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(f"https://graph.facebook.com/v21.0/{phone_id}/messages",
                                     json=body, headers={"Authorization": f"Bearer {token}"})
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "error": f"Request failed: {exc}"}
    return {"ok": "messages" in data, "response": data}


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
    from ..models import ApiKey
    models.insert(1, ApiKey)
    for model in models:
        rows = db.query(model).all()
        payload["tables"][model.__tablename__] = [
            {col.name: getattr(row, col.name) for col in model.__table__.columns} for row in rows
        ]
    body = json.dumps(payload, default=str, ensure_ascii=False)
    filename = f"katsu-export-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    return Response(content=body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
