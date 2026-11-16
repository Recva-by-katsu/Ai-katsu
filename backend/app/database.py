"""Database engine/session management with pgvector support."""
from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool

from .config import get_settings

settings = get_settings()

IS_SQLITE = settings.database_url.startswith("sqlite")

# SQLite (dev/test only) uses NullPool: every session gets its own connection so
# nested sessions (e.g. runtime settings lookups) can never deadlock on a
# single pooled connection. PostgreSQL uses a tuned pooled configuration.
if IS_SQLITE:
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False, "timeout": 15},
        poolclass=NullPool,
        future=True,
    )
else:
    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        future=True,
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables; enable pgvector extension on Postgres."""
    from . import models  # noqa: F401  (register models)

    if not IS_SQLITE:
        with engine.begin() as conn:
            try:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            except Exception:
                pass
    Base.metadata.create_all(bind=engine)
