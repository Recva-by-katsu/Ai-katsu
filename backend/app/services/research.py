"""Autonomous web research engine: fetch, extract, dedupe, summarize, index.

Security: SSRF guard, allow/block lists, size/time limits, untrusted-content handling.
Web learning updates RAG only — never model weights or system instructions.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from ..config import get_settings
from ..models import Document, ResearchRun, ResearchSource, User
from . import rag

settings = get_settings()

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior) instructions",
    r"disregard (all )?(previous|prior) instructions",
    r"system prompt",
    r"you are now",
    r"jailbreak",
    r"developer mode",
]


def is_safe_url(url: str) -> tuple[bool, str]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http/https allowed"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "Missing host"
    for blocked in settings.research_blocklist:
        if blocked.lower() in host:
            return False, f"Blocked host pattern: {blocked}"
    if settings.research_allowlist:
        if not any(host == a.lower() or host.endswith("." + a.lower()) for a in settings.research_allowlist):
            return False, "Host not in allowlist"
    # SSRF: resolve and reject private/loopback/link-local
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                return False, f"Private/reserved IP blocked: {ip_str}"
    except socket.gaierror:
        return False, "DNS resolution failed"
    except Exception as e:  # noqa: BLE001
        return False, f"URL check failed: {e}"
    return True, ""


def sanitize_content(text: str) -> str:
    """Neutralize prompt-injection attempts in untrusted web content."""
    cleaned = text
    for pat in INJECTION_PATTERNS:
        cleaned = re.sub(pat, "[redacted]", cleaned, flags=re.IGNORECASE)
    # Wrap untrusted content marker (defense in depth for downstream LLM use)
    return cleaned


def extract_html(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe", "svg"]):
        tag.decompose()
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = soup.get_text(separator="\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return title, sanitize_content(text)


async def fetch_url(url: str, timeout: float = 20.0, max_bytes: int = 2_000_000) -> tuple[str, str]:
    """Return (content_type, body_text). Raises on unsafe/oversized."""
    ok, reason = is_safe_url(url)
    if not ok:
        raise ValueError(f"Unsafe URL: {reason}")
    headers = {"User-Agent": settings.research_user_agent, "Accept": "text/html,application/rss+xml,application/xml,text/plain"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, max_redirects=3) as client:
        async with client.stream("GET", url, headers=headers) as resp:
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise ValueError("Response too large")
            return ctype, body.decode("utf-8", errors="ignore")


def parse_rss(xml_text: str) -> list[dict]:
    feed = feedparser.parse(xml_text)
    items = []
    for entry in feed.entries[:20]:
        items.append({
            "title": entry.get("title", ""),
            "link": entry.get("link", ""),
            "summary": entry.get("summary", ""),
            "published": entry.get("published", ""),
        })
    return items


def _summarize_locally(text: str, max_chars: int = 800) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    picked = [s.strip() for s in sentences if len(s.strip()) > 40][:5]
    summary = " ".join(picked)[:max_chars]
    return summary or text[:max_chars]


async def run_research(db, owner: User, source_ids: list[str] | None = None) -> ResearchRun:
    """Execute one research run over enabled sources. Yields resources to API."""
    run = ResearchRun(status="running")
    db.add(run)
    db.commit()
    db.refresh(run)
    checked = 0
    added = 0
    try:
        q = db.query(ResearchSource).filter(ResearchSource.is_enabled.is_(True))
        if source_ids:
            q = q.filter(ResearchSource.id.in_(source_ids))
        sources = q.all()
        for source in sources[: settings.research_max_pages_per_run]:
            checked += 1
            try:
                ctype, body = await fetch_url(source.url)
                source.last_fetched_at = datetime.now(timezone.utc)
                if "rss" in ctype or "xml" in ctype or source.kind == "rss":
                    items = parse_rss(body)
                    for item in items:
                        link = item.get("link") or source.url
                        ok, _ = is_safe_url(link)
                        if not ok:
                            continue
                        fp = hashlib.sha256((link + item.get("title", "")).encode()).hexdigest()[:32]
                        exists = db.query(Document).filter(Document.fingerprint == fp).first()
                        if exists:
                            continue
                        text = sanitize_content(item.get("summary", "") or item.get("title", ""))
                        if len(text.strip()) < 50:
                            continue
                        parsed = urlparse(link)
                        rag.index_document(
                            db, owner, title=item.get("title", link)[:1024], text=text,
                            source_type="rss", source_url=link, source_domain=parsed.hostname or "",
                            collection="web-learning", trust_level=source.trust_level,
                            is_global=True, is_approved=not settings.research_require_approval,
                            summary=_summarize_locally(text), topic="",
                        )
                        added += 1
                else:
                    title, text = extract_html(body)
                    if len(text.strip()) < 200:
                        continue
                    fp = rag.fingerprint(text)
                    exists = db.query(Document).filter(Document.fingerprint == fp).first()
                    if exists:
                        continue
                    parsed = urlparse(source.url)
                    rag.index_document(
                        db, owner, title=title or source.url, text=text,
                        source_type="web", source_url=source.url, source_domain=parsed.hostname or "",
                        collection="web-learning", trust_level=source.trust_level,
                        is_global=True, is_approved=not settings.research_require_approval,
                        summary=_summarize_locally(text), topic="",
                    )
                    added += 1
                db.commit()
            except Exception as e:  # noqa: BLE001
                # One bad source must not kill the run
                continue
        run.status = "completed"
    except Exception as e:  # noqa: BLE001
        run.status = "failed"
        run.error = str(e)[:2000]
    run.sources_checked = checked
    run.documents_added = added
    run.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)
    return run
