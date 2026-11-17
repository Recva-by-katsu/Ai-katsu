"""RAG: extraction, chunking, indexing, vector search with citations."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Chunk, Document, User
from .embeddings import cosine, embed_texts

settings = get_settings()


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def extract_text(filename: str, data: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    if lower.endswith(".docx"):
        import docx

        doc = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs)
    if lower.endswith((".txt", ".md", ".markdown", ".html", ".htm")):
        text = data.decode("utf-8", errors="ignore")
        if lower.endswith((".html", ".htm")):
            from bs4 import BeautifulSoup

            text = BeautifulSoup(text, "html.parser").get_text(separator="\n")
        return text
    raise ValueError(f"Unsupported file type: {filename}")


SUPPORTED_TEXT_EXTS = (".pdf", ".txt", ".docx", ".md", ".markdown", ".html", ".htm")


def extract_archive_files(filename: str, data: bytes, max_members: int = 50,
                          max_total_bytes: int = 100 * 1024 * 1024) -> list[tuple[str, bytes]]:
    """Read a .zip archive and return (name, bytes) for supported documents.

    Guards against zip bombs: caps member count and total uncompressed size and
    ignores directories, macOS metadata and nested archives.
    """
    if not filename.lower().endswith(".zip"):
        raise ValueError(f"Not an archive: {filename}")
    out: list[tuple[str, bytes]] = []
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            base = name.rsplit("/", 1)[-1]
            if base.startswith(".") or "__MACOSX" in name:
                continue
            if not base.lower().endswith(SUPPORTED_TEXT_EXTS):
                continue
            if len(out) >= max_members:
                raise ValueError(f"Archive has more than {max_members} supported files")
            total += info.file_size
            if total > max_total_bytes:
                raise ValueError("Archive expands beyond 100 MB — extract it manually")
            out.append((base, zf.read(info)))
    return out


def chunk_text(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    size = size or settings.rag_chunk_size
    overlap = overlap or settings.rag_chunk_overlap
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        # Prefer breaking at sentence/paragraph boundary
        if end < len(text):
            boundary = text.rfind("\n\n", start, end)
            if boundary == -1:
                boundary = text.rfind(". ", start, end)
            if boundary > start + size // 2:
                end = boundary + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def index_document(
    db: Session,
    owner: User,
    title: str,
    text: str,
    source_type: str = "upload",
    source_url: str = "",
    source_domain: str = "",
    collection: str = "default",
    trust_level: str = "user",
    is_global: bool = False,
    is_approved: bool = True,
    summary: str = "",
    topic: str = "",
    published_at: datetime | None = None,
) -> Document:
    doc = Document(
        owner_id=owner.id,
        title=title[:1024],
        source_type=source_type,
        source_url=source_url[:2048],
        source_domain=source_domain[:255],
        collection=collection,
        fingerprint=fingerprint(text),
        trust_level=trust_level,
        is_global=is_global,
        is_approved=is_approved,
        summary=summary,
        topic=topic,
        published_at=published_at,
        retrieved_at=datetime.now(timezone.utc),
    )
    db.add(doc)
    db.flush()
    chunks = chunk_text(text)
    embeddings = embed_texts(chunks)
    for i, (c, emb) in enumerate(zip(chunks, embeddings)):
        db.add(Chunk(document_id=doc.id, chunk_index=i, content=c, embedding=emb))
    db.commit()
    db.refresh(doc)
    return doc


def search(
    db: Session,
    query: str,
    user: User,
    top_k: int | None = None,
    collection: str | None = None,
) -> list[dict]:
    top_k = top_k or settings.rag_top_k
    q_emb = embed_texts([query])[0]
    q = db.query(Chunk).join(Document, Chunk.document_id == Document.id)
    # Tenant isolation: own docs + global approved docs (+ admin sees all)
    if user.role not in ("admin", "super_admin"):
        q = q.filter(
            (Document.owner_id == user.id) | ((Document.is_global.is_(True)) & (Document.is_approved.is_(True)))
        )
    else:
        q = q.filter(Document.is_approved.is_(True))
    if collection:
        q = q.filter(Document.collection == collection)
    rows = q.all()
    scored: list[tuple[float, Chunk, Document]] = []
    for chunk in rows:
        if not chunk.embedding:
            continue
        score = cosine(q_emb, list(chunk.embedding))
        scored.append((score, chunk, chunk.document))
    scored.sort(key=lambda x: x[0], reverse=True)
    results = []
    for score, chunk, doc in scored[:top_k]:
        if score <= 0.05:
            continue
        results.append({
            "score": round(score, 4),
            "content": chunk.content,
            "document_id": doc.id,
            "title": doc.title,
            "source_url": doc.source_url,
            "source_domain": doc.source_domain,
            "trust_level": doc.trust_level,
            "collection": doc.collection,
        })
    return results


def build_context(results: list[dict], max_chars: int = 6000) -> str:
    if not results:
        return ""
    parts = []
    for i, r in enumerate(results, 1):
        parts.append(f"[{i}] ({r['title']} — {r['source_url'] or r['source_domain']})\n{r['content']}")
    ctx = "\n\n".join(parts)
    return ctx[:max_chars]
