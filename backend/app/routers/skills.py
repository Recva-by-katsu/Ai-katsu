"""Reusable skills (named system prompts) for chat requests.

A skill lets an operator define a behaviour preset once and use it from the API,
the dashboard playground or Telegram/WhatsApp:

    {"model": "auto", "skill": "customer-support", "messages": [...]}

Tenancy: a user only sees their own skills plus global ones (``user_id`` is
NULL, admin-created). Admins can manage every tenant's skills.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import audit, get_current_user
from ..models import Skill, User
from ..schemas import SkillIn, SkillUpdate

router = APIRouter(tags=["skills"])

MAX_PROMPT_CHARS = 8000


def _visible(db: Session, user: User):
    q = db.query(Skill)
    if user.role in ("admin", "super_admin"):
        return q
    return q.filter(or_(Skill.user_id == user.id, Skill.user_id.is_(None)))


def _serialize(s: Skill) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description or "",
        "system_prompt": s.system_prompt or "",
        "temperature": s.temperature,
        "is_enabled": bool(s.is_enabled),
        "is_global": s.user_id is None,
        "created_at": s.created_at.isoformat() if s.created_at else "",
        "updated_at": s.updated_at.isoformat() if s.updated_at else "",
    }


def resolve_skill(db: Session, user: User, ref: str) -> Skill | None:
    """Find a skill by id or by name for this user (own or global). Empty -> None."""
    ref = (ref or "").strip()
    if not ref:
        return None
    q = _visible(db, user).filter(Skill.is_enabled.is_(True))
    found = q.filter(Skill.id == ref).first() or q.filter(Skill.name == ref).first()
    if found:
        return found
    # Fall back to any visible skill (disabled ones are reported by the caller).
    return _visible(db, user).filter(Skill.id == ref).first() or \
        _visible(db, user).filter(Skill.name == ref).first()


@router.get("/skills")
def list_skills(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = _visible(db, user).order_by(Skill.is_enabled.desc(), Skill.name.asc()).all()
    return [_serialize(s) for s in rows]


@router.post("/skills", status_code=201)
def create_skill(payload: SkillIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Skill name is required.")
    if len(name) > 120:
        raise HTTPException(status_code=400, detail="Skill name is too long (max 120 characters).")
    if not payload.system_prompt.strip():
        raise HTTPException(status_code=400, detail="system_prompt is required.")
    if len(payload.system_prompt) > MAX_PROMPT_CHARS:
        raise HTTPException(status_code=400, detail=f"system_prompt is too long (max {MAX_PROMPT_CHARS}).")
    if payload.is_global and user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only admins can create global skills.")

    owner_id = None if payload.is_global else user.id
    clash = _visible(db, user).filter(Skill.name == name).first()
    if clash:
        raise HTTPException(status_code=409, detail=f"A skill named '{name}' already exists.")

    skill = Skill(user_id=owner_id, name=name, description=payload.description.strip()[:400],
                  system_prompt=payload.system_prompt, temperature=payload.temperature,
                  is_enabled=payload.is_enabled)
    db.add(skill)
    db.commit()
    db.refresh(skill)
    audit(db, user.id, "skill.create", name, request.client.host if request.client else "")
    return _serialize(skill)


@router.patch("/skills/{skill_id}")
def update_skill(skill_id: str, payload: SkillUpdate, request: Request,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    skill = db.query(Skill).filter(Skill.id == skill_id).first()
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    is_admin = user.role in ("admin", "super_admin")
    if not is_admin and skill.user_id != user.id:
        raise HTTPException(status_code=404, detail="Skill not found")

    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Skill name is required.")
        clash = db.query(Skill).filter(Skill.name == name, Skill.id != skill.id).first()
        if clash:
            raise HTTPException(status_code=409, detail=f"A skill named '{name}' already exists.")
        skill.name = name
    if payload.description is not None:
        skill.description = payload.description.strip()[:400]
    if payload.system_prompt is not None:
        if not payload.system_prompt.strip():
            raise HTTPException(status_code=400, detail="system_prompt cannot be empty.")
        if len(payload.system_prompt) > MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"system_prompt is too long (max {MAX_PROMPT_CHARS}).")
        skill.system_prompt = payload.system_prompt
    if payload.temperature is not None:
        skill.temperature = payload.temperature
    if payload.is_enabled is not None:
        skill.is_enabled = payload.is_enabled
    db.commit()
    db.refresh(skill)
    audit(db, user.id, "skill.update", f"{skill.name}", request.client.host if request.client else "")
    return _serialize(skill)


@router.delete("/skills/{skill_id}", status_code=204)
def delete_skill(skill_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    skill = db.query(Skill).filter(Skill.id == skill_id).first()
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    is_admin = user.role in ("admin", "super_admin")
    if not is_admin and skill.user_id != user.id:
        raise HTTPException(status_code=404, detail="Skill not found")
    name = skill.name
    db.delete(skill)
    db.commit()
    audit(db, user.id, "skill.delete", name, request.client.host if request.client else "")
    return None


def default_skill_prompt(db: Session, user: User) -> str:
    """System prompt of the enabled skill named ``default`` (empty when absent).

    Telegram/WhatsApp have no per-message parameters, so they share one skill.
    """
    row = (
        db.query(Skill)
        .filter(Skill.name == "default", Skill.is_enabled.is_(True))
        .filter(or_(Skill.user_id == user.id, Skill.user_id.is_(None)))
        .first()
    )
    return (row.system_prompt or "") if row else ""
