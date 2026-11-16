"""RAG knowledge upload / search / management."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import audit, get_current_user
from ..models import Chunk, Document, User
from ..services import rag

settings = get_settings()
router = APIRouter(tags=["knowledge"])

ALLOWED_EXTS = (".pdf", ".txt", ".docx", ".md", ".markdown", ".html", ".htm")


@router.post("/knowledge/upload")
async def upload_knowledge(
    file: UploadFile = File(...),
    collection: str = Form("default"),
    is_global: bool = Form(False),
    request: Request = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(ALLOWED_EXTS):
        raise HTTPException(status_code=400, detail=f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXTS)}")
    data = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File too large (max {settings.max_upload_mb}MB)")
    if len(data) == 0:
        raise HTTPException(status_code=400, detail="Empty file")
    try:
        text = rag.extract_text(file.filename, data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"Extraction failed: {e}")
    if len(text.strip()) < 20:
        raise HTTPException(status_code=422, detail="Could not extract meaningful text")
    # Global knowledge requires admin
    if is_global and user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only admins can publish global knowledge")
    doc = rag.index_document(
        db, user, title=file.filename, text=text, source_type="upload",
        collection=collection, trust_level="user", is_global=is_global, is_approved=True,
    )
    audit(db, user.id, "knowledge.upload", file.filename, request.client.host if request.client else "")
    return {"id": doc.id, "title": doc.title, "chunks": len(doc.chunks), "collection": doc.collection,
            "fingerprint": doc.fingerprint}


@router.get("/knowledge")
def list_knowledge(collection: str = "", q: str = "", db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    query = db.query(Document)
    if user.role not in ("admin", "super_admin"):
        query = query.filter((Document.owner_id == user.id) | ((Document.is_global.is_(True)) & (Document.is_approved.is_(True))))
    if collection:
        query = query.filter(Document.collection == collection)
    if q:
        query = query.filter(Document.title.ilike(f"%{q}%"))
    docs = query.order_by(Document.created_at.desc()).limit(200).all()
    return [
        {"id": d.id, "title": d.title, "source_type": d.source_type, "source_url": d.source_url,
         "source_domain": d.source_domain, "collection": d.collection, "trust_level": d.trust_level,
         "is_global": d.is_global, "is_approved": d.is_approved, "summary": d.summary, "topic": d.topic,
         "fingerprint": d.fingerprint, "chunks": len(d.chunks),
         "created_at": d.created_at.isoformat() if d.created_at else ""}
        for d in docs
    ]


@router.get("/knowledge/search")
def search_knowledge(q: str, top_k: int = 5, collection: str = "", db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    if not q.strip():
        raise HTTPException(status_code=400, detail="Query required")
    return rag.search(db, q, user, top_k=min(top_k, 20), collection=collection or None)


@router.post("/knowledge/{doc_id}/approve")
def approve_knowledge(doc_id: str, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    if user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Admin required")
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    doc.is_approved = True
    db.commit()
    audit(db, user.id, "knowledge.approve", doc_id, request.client.host if request.client else "")
    return {"id": doc.id, "is_approved": True}


@router.delete("/knowledge/{doc_id}", status_code=204)
def delete_knowledge(doc_id: str, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc or (doc.owner_id != user.id and user.role not in ("admin", "super_admin")):
        raise HTTPException(status_code=404, detail="Document not found")
    db.query(Chunk).filter(Chunk.document_id == doc_id).delete()
    db.delete(doc)
    db.commit()
    audit(db, user.id, "knowledge.delete", doc_id, request.client.host if request.client else "")
    return None
