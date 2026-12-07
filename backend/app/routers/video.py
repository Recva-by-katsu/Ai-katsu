"""Authenticated video integration APIs, shared by dashboard and external bots."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import SpooledTemporaryFile

import anyio
import httpx

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import SessionLocal, get_db
from ..deps import audit, get_current_user
from ..models import User, VideoAsset, VideoProject, VideoTemplate
from ..services.editor import AbekyoConnector, EditorError, media_path
from ..services.video import LIMITATIONS, SUPPORTED_RATIOS, compile_plan
from ..video_schemas import AssetMetadata, EditingPlanIn, VideoTemplateIn, contract_data

router = APIRouter(prefix="/video", tags=["video"])


def owned(db, model, identifier, user):
    # Deliberately no admin cross-tenant bypass for media/project operations.
    row = db.query(model).filter(model.id == identifier, model.user_id == user.id).first()
    if not row:
        raise HTTPException(404, "Video resource not found")
    return row


def check_origin(origin: str):
    if origin != get_settings().abekyo_base_url.rstrip("/"):
        raise HTTPException(409, "Resource belongs to a different editor origin; transfer media before reuse")


def template_data(row):
    return {"id": row.id, "config": row.config,
            "reference_summary": (VideoTemplateIn.model_validate(row.config).reference_frame.model_dump(mode="json")
                                  if row.config.get("reference_frame") else None),
            "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}


def asset_data(row):
    return {"id": row.id, "kind": row.kind, "size": row.size,
            "metadata": row.media_metadata, "metadata_provenance": "caller_declared_not_probed",
            "created_at": row.created_at.isoformat()}


def recover_expired(db, user):
    # No eager startup reset: another API instance may still own the stream.
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=get_settings().abekyo_render_timeout + 60)
    db.query(VideoProject).filter(VideoProject.user_id == user.id, VideoProject.status == "RUNNING",
                                  VideoProject.updated_at < cutoff).update(
        {"status": "UNKNOWN", "error": "Render lease expired; remote outcome is unknown. Do not auto-retry."},
        synchronize_session=False)
    db.commit()


def project_data(row):
    return {"id": row.id, "title": row.title, "plan": row.plan, "template_snapshot": row.template_snapshot,
            "status": row.status, "progress": row.progress, "warnings": row.warnings, "error": row.error,
            "download_available": row.status == "COMPLETED", "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat()}


@router.get("/capabilities")
def capabilities(user: User = Depends(get_current_user)):
    settings = get_settings()
    return {"editor": "abekyo", "enabled": settings.abekyo_enabled, "fps": 30,
            "aspect_ratios": SUPPORTED_RATIOS, "resolutions": ["720p", "1080p"],
            "analysis_available": False, "distributed_workers_available": False,
            "metadata_provenance": "caller_declared_not_probed", "limitations": LIMITATIONS,
            "render_lifecycle": "request_scoped_stream_not_durable_queue"}


def validate_reference(payload, user, db):
    if payload.reference_asset_id:
        asset = owned(db, VideoAsset, payload.reference_asset_id, user)
        check_origin(asset.editor_origin)
        if asset.kind != "video":
            raise HTTPException(422, "Reference asset must be a video")
        frame = AssetMetadata.model_validate(asset.media_metadata).frame
        if payload.reference_frame and contract_data(payload.reference_frame) != contract_data(frame):
            raise HTTPException(422, "Reference frame conflicts with reference asset metadata")
        payload = payload.model_copy(update={"reference_frame": frame})
    return payload


@router.post("/templates", status_code=201)
def create_template(payload: VideoTemplateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    payload = validate_reference(payload, user, db)
    row = VideoTemplate(user_id=user.id, config=contract_data(payload))
    db.add(row)
    db.commit()
    audit(db, user.id, "video.template.create", row.id)
    return template_data(row)


@router.get("/templates")
def list_templates(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [template_data(r) for r in db.query(VideoTemplate).filter_by(user_id=user.id)
            .order_by(VideoTemplate.created_at.desc()).offset(offset).limit(limit)]


@router.get("/templates/{identifier}")
def get_template(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return template_data(owned(db, VideoTemplate, identifier, user))


@router.put("/templates/{identifier}")
def update_template(identifier: str, payload: VideoTemplateIn,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = owned(db, VideoTemplate, identifier, user)
    payload = validate_reference(payload, user, db)
    row.config = contract_data(payload)
    db.commit()
    audit(db, user.id, "video.template.update", row.id)
    return template_data(row)


@router.post("/templates/{identifier}/duplicate", status_code=201)
def duplicate_template(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    payload = VideoTemplateIn.model_validate(owned(db, VideoTemplate, identifier, user).config)
    payload.name = payload.name[:113] + " (copy)"
    return create_template(payload, user, db)


@router.delete("/templates/{identifier}", status_code=204)
def delete_template(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.delete(owned(db, VideoTemplate, identifier, user))
    db.commit()
    audit(db, user.id, "video.template.delete", identifier)


@router.post("/assets", status_code=201)
async def upload_asset(file: UploadFile = File(...), metadata: str = Form(...),
                       user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        meta = AssetMetadata.model_validate_json(metadata)
    except ValidationError:
        raise HTTPException(422, "metadata must match AssetMetadata: frame(width,height,fps), duration_seconds") from None
    connector = AbekyoConnector()
    # FastAPI spools incoming multipart data. Copy in bounded chunks; do not read
    # a full video into Python memory. Reverse proxy must also cap request bodies.
    size = 0
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".mp4", ".mov", ".webm", ".m4v", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"):
        raise HTTPException(415, "Unsupported media extension")
    try:
        with SpooledTemporaryFile(max_size=1024 * 1024) as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > min(get_settings().max_upload_mb, 100) * 1024 * 1024:
                    raise HTTPException(413, "Upload exceeds configured limit")
                handle.write(chunk)
            if size == 0:
                raise HTTPException(422, "Empty media file")
            handle.seek(0)
            result = await connector.upload(handle, suffix)
    finally:
        await file.close()
    row = VideoAsset(user_id=user.id, editor_origin=connector.base, path=result["url"],
                     kind=result["type"], size=size, media_metadata=contract_data(meta))
    db.add(row)
    db.commit()
    audit(db, user.id, "video.asset.upload", row.id)
    return asset_data(row)


@router.get("/assets")
def list_assets(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [asset_data(r) for r in db.query(VideoAsset).filter_by(user_id=user.id)
            .order_by(VideoAsset.created_at.desc()).offset(offset).limit(limit)]


@router.post("/projects", status_code=201)
def create_project(payload: EditingPlanIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    template = owned(db, VideoTemplate, payload.template_id, user)
    ids = {c.asset_id for c in payload.clips}
    if payload.bgm_asset_id:
        ids.add(payload.bgm_asset_id)
    assets = {identifier: owned(db, VideoAsset, identifier, user) for identifier in ids}
    for asset in assets.values():
        check_origin(asset.editor_origin)
    native, warnings = compile_plan(payload, VideoTemplateIn.model_validate(template.config), assets)
    row = VideoProject(user_id=user.id, title=payload.title,
                       editor_origin=get_settings().abekyo_base_url.rstrip("/"),
                       plan=contract_data(payload), template_snapshot=template.config,
                       native_project=native, warnings=warnings)
    db.add(row)
    db.commit()
    audit(db, user.id, "video.project.create", row.id)
    return project_data(row)


@router.get("/projects")
def list_projects(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    recover_expired(db, user)
    return [project_data(r) for r in db.query(VideoProject).filter_by(user_id=user.id)
            .order_by(VideoProject.created_at.desc()).offset(offset).limit(limit)]


@router.get("/projects/{identifier}")
def get_project(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    recover_expired(db, user)
    return project_data(owned(db, VideoProject, identifier, user))


@router.get("/projects/{identifier}/native")
def native_project(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = owned(db, VideoProject, identifier, user)
    return JSONResponse(row.native_project, headers={"Content-Disposition": 'attachment; filename="abekyo-project.json"'})


@router.post("/projects/{identifier}/validate")
async def validate_project(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = owned(db, VideoProject, identifier, user)
    check_origin(row.editor_origin)
    return await AbekyoConnector().validate(row.native_project)


def save_render(identifier: str, **values):
    with SessionLocal() as db:
        db.query(VideoProject).filter_by(id=identifier).update(values, synchronize_session=False)
        db.commit()


@router.post("/projects/{identifier}/render")
async def render_project(identifier: str, approved: bool = Query(False),
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not approved:
        raise HTTPException(409, "Review plan and warnings, then set approved=true to render")
    row = owned(db, VideoProject, identifier, user)
    check_origin(row.editor_origin)
    connector = AbekyoConnector()
    if row.status != "DRAFT":
        raise HTTPException(409, "Render already attempted; no unsafe automatic retry. Create a new reviewed project if needed.")
    await connector.validate(row.native_project)
    # Compare-and-swap makes simultaneous POSTs safe on SQLite and PostgreSQL.
    claimed = db.query(VideoProject).filter_by(id=identifier, status="DRAFT").update(
        {"status": "RUNNING", "error": ""}, synchronize_session=False)
    db.commit()
    if not claimed:
        raise HTTPException(409, "Another request already claimed this render")
    audit(db, user.id, "video.render.start", identifier)
    native = row.native_project

    async def events():
        terminal = False
        iterator = connector.render(native)
        try:
            async for event in iterator:
                kind = event["type"]
                if kind == "progress":
                    save_render(identifier, progress=event["progress"])
                elif kind == "done":
                    save_render(identifier, status="COMPLETED", progress=100, result_path=event["videoUrl"])
                    terminal = True
                elif kind == "error":
                    save_render(identifier, status="FAILED", error=event["error"])
                    terminal = True
                yield json.dumps(event) + "\n"
        except EditorError as exc:
            save_render(identifier, status="UNKNOWN", error=str(exc))
            terminal = True
            yield json.dumps({"type": "error", "error": str(exc)}) + "\n"
        finally:
            # Closing the upstream connection requests Remotion cancellation;
            # upstream has no acknowledgement endpoint, so do not claim CANCELLED.
            if not terminal:
                save_render(identifier, status="UNKNOWN", error="Stream interrupted; remote render outcome is unknown. Do not auto-retry.")
            # Starlette cancels the streaming task on disconnect. Shield only
            # resource cleanup, not the render itself, so sockets still close.
            with anyio.move_on_after(5, shield=True):
                await iterator.aclose()

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/projects/{identifier}/download")
async def download_result(identifier: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = owned(db, VideoProject, identifier, user)
    check_origin(row.editor_origin)
    if row.status != "COMPLETED":
        raise HTTPException(409, "Render has no completed result")
    path = media_path(row.result_path, "output")
    connector = AbekyoConnector()
    client = connector.client()
    response = None
    try:
        response = await client.send(client.build_request("GET", path), stream=True)
        connector.check(response)
    except (EditorError, httpx.HTTPError):
        if response is not None:
            await response.aclose()
        await client.aclose()
        raise HTTPException(502, "Render output unavailable; upstream retention may have expired") from None

    async def content():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            with anyio.move_on_after(5, shield=True):
                await response.aclose()
                await client.aclose()

    return StreamingResponse(content(), media_type="video/mp4",
                             headers={"Content-Disposition": 'attachment; filename="katsu-render.mp4"',
                                      "Cache-Control": "no-store"})
