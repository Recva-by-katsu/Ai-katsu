"""Health + system status endpoints."""
from __future__ import annotations

import shutil
import time

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..services.providers import OllamaAdapter
from ..version import __version__

settings = get_settings()
router = APIRouter(tags=["health"])

_start = time.time()


@router.get("/health")
async def health(db: Session = Depends(get_db)):
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    ollama_ok = await OllamaAdapter().health()
    disk = shutil.disk_usage("/")
    return {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "uptime_seconds": int(time.time() - _start),
        "database": "ok" if db_ok else "error",
        "ollama": "ok" if ollama_ok else "unavailable",
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
    }
