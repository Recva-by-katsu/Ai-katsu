"""Auth + user management + API keys."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import audit, get_current_user, require_admin
from ..models import ApiKey, User
from ..schemas import ApiKeyCreate, ApiKeyCreated, ApiKeyOut, LoginRequest, Token, UserCreate, UserOut, UserUpdate
from ..security import create_access_token, generate_api_key, hash_password, verify_password

router = APIRouter(tags=["auth"])


@router.post("/auth/login", response_model=Token)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")
    audit(db, user.id, "login", "", request.client.host if request.client else "")
    return Token(access_token=create_access_token(user.id, user.role))


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/admin/users", response_model=UserOut, status_code=201)
def create_user(payload: UserCreate, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    if payload.role == "super_admin" and admin.role != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin required to grant this role")
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(email=payload.email.lower(), password_hash=hash_password(payload.password),
                role=payload.role, display_name=payload.display_name)
    db.add(user)
    db.commit()
    db.refresh(user)
    audit(db, admin.id, "user.create", user.email, request.client.host if request.client else "")
    return user


@router.get("/admin/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return db.query(User).order_by(User.created_at.desc()).all()


@router.patch("/admin/users/{user_id}", response_model=UserOut)
def update_user(user_id: str, payload: UserUpdate, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if admin.role != "super_admin" and (user.role == "super_admin" or payload.role == "super_admin"):
        raise HTTPException(status_code=403, detail="Super admin required to modify this account")
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.display_name is not None:
        user.display_name = payload.display_name
    db.commit()
    db.refresh(user)
    audit(db, admin.id, "user.update", f"{user.email} role={user.role} active={user.is_active}",
          request.client.host if request.client else "")
    return user


@router.delete("/admin/users/{user_id}", status_code=204)
def delete_user(user_id: str, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "super_admin" and admin.role != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin required to delete this account")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    audit(db, admin.id, "user.delete", user.email, request.client.host if request.client else "")
    db.delete(user)
    db.commit()
    return None


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=201)
def create_api_key(payload: ApiKeyCreate, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    raw, key_hash, prefix = generate_api_key()
    expires = None
    if payload.expires_in_days:
        expires = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
    api_key = ApiKey(user_id=user.id, name=payload.name, key_hash=key_hash, key_prefix=prefix,
                     daily_limit=payload.daily_limit, monthly_limit=payload.monthly_limit,
                     expires_at=expires, allowed_providers=payload.allowed_providers)
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    audit(db, user.id, "apikey.create", api_key.name, request.client.host if request.client else "")
    return ApiKeyCreated(
        id=api_key.id, name=api_key.name, key_prefix=api_key.key_prefix, is_active=api_key.is_active,
        daily_limit=api_key.daily_limit, monthly_limit=api_key.monthly_limit,
        daily_used=api_key.daily_used, monthly_used=api_key.monthly_used,
        expires_at=api_key.expires_at.isoformat() if api_key.expires_at else None, raw_key=raw,
    )


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_api_keys(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(ApiKey).filter(ApiKey.user_id == user.id)
    if user.role in ("admin", "super_admin"):
        q = db.query(ApiKey)
    return q.order_by(ApiKey.created_at.desc()).all()


@router.post("/api-keys/{key_id}/revoke", status_code=204)
def revoke_api_key(key_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    api_key = db.query(ApiKey).filter(ApiKey.id == key_id).first()
    if not api_key or (api_key.user_id != user.id and user.role not in ("admin", "super_admin")):
        raise HTTPException(status_code=404, detail="API key not found")
    api_key.is_active = False
    db.commit()
    audit(db, user.id, "apikey.revoke", key_id, request.client.host if request.client else "")
    return None


@router.post("/api-keys/{key_id}/rotate", response_model=ApiKeyCreated)
def rotate_api_key(key_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    api_key = db.query(ApiKey).filter(ApiKey.id == key_id).first()
    if not api_key or (api_key.user_id != user.id and user.role not in ("admin", "super_admin")):
        raise HTTPException(status_code=404, detail="API key not found")
    raw, key_hash, prefix = generate_api_key()
    api_key.key_hash = key_hash
    api_key.key_prefix = prefix
    api_key.is_active = True
    db.commit()
    db.refresh(api_key)
    audit(db, user.id, "apikey.rotate", key_id, request.client.host if request.client else "")
    return ApiKeyCreated(
        id=api_key.id, name=api_key.name, key_prefix=api_key.key_prefix, is_active=api_key.is_active,
        daily_limit=api_key.daily_limit, monthly_limit=api_key.monthly_limit,
        daily_used=api_key.daily_used, monthly_used=api_key.monthly_used,
        expires_at=api_key.expires_at.isoformat() if api_key.expires_at else None, raw_key=raw,
    )
