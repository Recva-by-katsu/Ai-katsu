"""Runtime-resolved settings.

Values saved from the admin dashboard live in the ``settings`` table and take
precedence over the environment/.env defaults. This keeps the dashboard
authoritative for integration credentials without a container restart, while
still allowing operators to configure everything through .env (installer).
"""
from __future__ import annotations

from ..config import get_settings

MASK = "********"
SECRET_HINTS = ("token", "secret", "password", "api_key", "credential")


def is_secret_key(key: str) -> bool:
    k = key.lower()
    return any(hint in k for hint in SECRET_HINTS)


def mask_value(key: str, value: str) -> str:
    """Return a display-safe value for secret settings."""
    if not value:
        return ""
    if is_secret_key(key):
        return MASK
    return value


def runtime_value(key: str, db=None) -> str:
    """DB override -> environment default -> empty string.

    Pass the request's SQLAlchemy session when available to avoid opening an
    extra connection on every lookup.
    """
    from ..database import SessionLocal
    from ..models import Setting

    own_session = db is None
    if own_session:
        db = SessionLocal()
    try:
        row = db.query(Setting).filter(Setting.key == key).first()
        if row and row.value:
            return row.value
    except Exception:  # pragma: no cover - never break a request on settings lookup
        pass
    finally:
        if own_session:
            db.close()
    return str(getattr(get_settings(), key, "") or "")


def runtime_bool(key: str, default: bool = False) -> bool:
    raw = runtime_value(key)
    if not raw:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")
