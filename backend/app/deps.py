"""FastAPI dependencies: auth, quotas, audit."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .database import get_db
from .models import ApiKey, AuditLog, User
from .security import decode_access_token, hash_api_key


def _extract_bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = _extract_bearer(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    # Try JWT first (dashboard), then API key (programmatic)
    payload = decode_access_token(token)
    if payload and payload.get("sub"):
        user = db.query(User).filter(User.id == payload["sub"]).first()
        if user and user.is_active:
            return user
    # API key path
    key_hash = hash_api_key(token)
    api_key = db.query(ApiKey).filter(ApiKey.key_hash == key_hash, ApiKey.is_active.is_(True)).first()
    if not api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if api_key.expires_at:
        exp = api_key.expires_at if api_key.expires_at.tzinfo else api_key.expires_at.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key expired")
    user = db.query(User).filter(User.id == api_key.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User inactive")
    api_key.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return user


def get_current_api_key(request: Request, db: Session = Depends(get_db)) -> ApiKey:
    token = _extract_bearer(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    api_key = db.query(ApiKey).filter(ApiKey.key_hash == hash_api_key(token), ApiKey.is_active.is_(True)).first()
    if not api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")
    if api_key.expires_at:
        exp = api_key.expires_at if api_key.expires_at.tzinfo else api_key.expires_at.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key expired")
    return api_key


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin required")
    return user


def require_super_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin required")
    return user


def check_quota(api_key: ApiKey, db: Session) -> None:
    now = datetime.now(timezone.utc)
    # Reset windows (normalize naive SQLite datetimes)
    def _aware(dt):
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    if _aware(api_key.last_reset_daily).date() != now.date():
        api_key.daily_used = 0
        api_key.last_reset_daily = now
    if _aware(api_key.last_reset_monthly).month != now.month or _aware(api_key.last_reset_monthly).year != now.year:
        api_key.monthly_used = 0
        api_key.last_reset_monthly = now
    if api_key.daily_used >= api_key.daily_limit:
        raise HTTPException(status_code=429, detail="Daily quota exceeded")
    if api_key.monthly_used >= api_key.monthly_limit:
        raise HTTPException(status_code=429, detail="Monthly quota exceeded")
    db.commit()


def audit(db: Session, user_id: str | None, action: str, detail: str = "", ip: str = "") -> None:
    db.add(AuditLog(user_id=user_id, action=action, detail=detail[:4000], ip_address=ip))
    db.commit()
