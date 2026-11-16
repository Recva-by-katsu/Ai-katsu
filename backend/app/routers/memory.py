"""Persistent per-user memory API."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import audit, get_current_user
from ..models import Memory, User
from ..schemas import MemoryCreate, MemoryOut
from ..services.embeddings import cosine, embed_texts

settings = get_settings()
router = APIRouter(tags=["memory"])


def _serialize(m: Memory) -> MemoryOut:
    return MemoryOut(
        id=m.id, kind=m.kind, content=m.content,
        expires_at=m.expires_at.isoformat() if m.expires_at else None,
        created_at=m.created_at.isoformat() if m.created_at else "",
    )


@router.post("/memory", response_model=MemoryOut, status_code=201)
def create_memory(payload: MemoryCreate, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    # Enforce per-user cap (oldest non-preference entries expire first)
    count = db.query(Memory).filter(Memory.user_id == user.id).count()
    if count >= settings.memory_max_entries_per_user:
        oldest = (db.query(Memory).filter(Memory.user_id == user.id)
                  .order_by(Memory.created_at.asc()).first())
        if oldest:
            db.delete(oldest)
            db.commit()
    expires = None
    if payload.expires_in_days:
        expires = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
    else:
        expires = datetime.now(timezone.utc) + timedelta(days=settings.memory_retention_days)
    mem = Memory(user_id=user.id, kind=payload.kind, content=payload.content,
                 embedding=embed_texts([payload.content])[0], expires_at=expires)
    db.add(mem)
    db.commit()
    db.refresh(mem)
    audit(db, user.id, "memory.create", payload.kind, request.client.host if request.client else "")
    return _serialize(mem)


@router.get("/memory", response_model=list[MemoryOut])
def list_memory(q: str = "", kind: str = "", db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    query = db.query(Memory).filter(Memory.user_id == user.id)
    if kind:
        query = query.filter(Memory.kind == kind)
    rows = query.order_by(Memory.created_at.desc()).limit(200).all()
    # Purge expired lazily (SQLite returns naive datetimes — normalize)
    now = datetime.now(timezone.utc)
    def _aware(dt):
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    rows = [r for r in rows if not r.expires_at or _aware(r.expires_at) > now]
    if q:
        q_emb = embed_texts([q])[0]
        scored = sorted(rows, key=lambda r: cosine(q_emb, list(r.embedding or [])), reverse=True)
        rows = [r for r in scored if cosine(q_emb, list(r.embedding or [])) > 0.05][:20]
    return [_serialize(r) for r in rows]


@router.delete("/memory/{memory_id}", status_code=204)
def delete_memory(memory_id: str, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    mem = db.query(Memory).filter(Memory.id == memory_id, Memory.user_id == user.id).first()
    if not mem:
        raise HTTPException(status_code=404, detail="Memory not found")
    db.delete(mem)
    db.commit()
    audit(db, user.id, "memory.delete", memory_id, request.client.host if request.client else "")
    return None


@router.get("/memory/export")
def export_memory(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(Memory).filter(Memory.user_id == user.id).order_by(Memory.created_at.asc()).all()
    return JSONResponse(content={
        "user": user.email,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "memories": [_serialize(r).model_dump() for r in rows],
    })
