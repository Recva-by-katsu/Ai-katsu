"""SQLAlchemy ORM models for KATSU AI Autopilot."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from .database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=_uuid)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default="user", nullable=False)  # super_admin | admin | user
    is_active = Column(Boolean, default=True, nullable=False)
    display_name = Column(String(255), default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    api_keys = relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")
    memories = relationship("Memory", back_populates="user", cascade="all, delete-orphan")
    documents = relationship("Document", back_populates="owner", cascade="all, delete-orphan")
    usage_records = relationship("UsageRecord", back_populates="user", cascade="all, delete-orphan")
    audit_logs = relationship("AuditLog", back_populates="user", cascade="all, delete-orphan")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), default="default")
    key_hash = Column(String(255), unique=True, nullable=False, index=True)
    key_prefix = Column(String(16), nullable=False, index=True)
    is_active = Column(Boolean, default=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    daily_limit = Column(Integer, default=1000, nullable=False)
    monthly_limit = Column(Integer, default=10000, nullable=False)
    daily_used = Column(Integer, default=0, nullable=False)
    monthly_used = Column(Integer, default=0, nullable=False)
    last_reset_daily = Column(DateTime(timezone=True), default=_now, nullable=False)
    last_reset_monthly = Column(DateTime(timezone=True), default=_now, nullable=False)
    allowed_providers = Column(JSON, default=list)  # empty = all
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    last_used_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="api_keys")


class Provider(Base):
    __tablename__ = "providers"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), unique=True, nullable=False)
    kind = Column(String(20), default="openai_compatible", nullable=False)  # openai_compatible | ollama | custom
    base_url = Column(String(1024), nullable=False)
    api_key_encrypted = Column(Text, default="")
    models = Column(JSON, default=list)
    priority = Column(Integer, default=100, nullable=False)
    is_enabled = Column(Boolean, default=True, nullable=False)
    timeout_seconds = Column(Float, default=60.0, nullable=False)
    max_retries = Column(Integer, default=2, nullable=False)
    cost_per_1k_input = Column(Float, default=0.0, nullable=False)
    cost_per_1k_output = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    api_key_id = Column(String(36), ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True, index=True)
    model = Column(String(255), default="", index=True)
    provider = Column(String(255), default="", index=True)
    prompt_tokens = Column(Integer, default=0, nullable=False)
    completion_tokens = Column(Integer, default=0, nullable=False)
    total_tokens = Column(Integer, default=0, nullable=False)
    estimated_cost = Column(Float, default=0.0, nullable=False)
    endpoint = Column(String(255), default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    user = relationship("User", back_populates="usage_records")


class Memory(Base):
    __tablename__ = "memories"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(50), default="fact", nullable=False, index=True)  # fact | preference | summary | project
    content = Column(Text, nullable=False)
    embedding = Column(JSON, nullable=True)  # list[float] for SQLite; pgvector handled via raw SQL in prod
    expires_at = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    user = relationship("User", back_populates="memories")


class Document(Base):
    __tablename__ = "documents"

    id = Column(String(36), primary_key=True, default=_uuid)
    owner_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(1024), nullable=False)
    source_type = Column(String(20), default="upload", nullable=False)  # upload | web | rss
    source_url = Column(String(2048), default="")
    source_domain = Column(String(255), default="", index=True)
    collection = Column(String(255), default="default", index=True)
    mime_type = Column(String(255), default="")
    fingerprint = Column(String(128), default="", index=True)
    trust_level = Column(String(20), default="user", nullable=False)  # official | trusted | user | web
    is_global = Column(Boolean, default=False, nullable=False)
    is_approved = Column(Boolean, default=True, nullable=False)
    summary = Column(Text, default="")
    topic = Column(String(255), default="")
    published_at = Column(DateTime(timezone=True), nullable=True)
    retrieved_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    owner = relationship("User", back_populates="documents")
    chunks = relationship("Chunk", back_populates="document", cascade="all, delete-orphan")


class Chunk(Base):
    __tablename__ = "chunks"

    id = Column(String(36), primary_key=True, default=_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index = Column(Integer, default=0, nullable=False)
    content = Column(Text, nullable=False)
    embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    document = relationship("Document", back_populates="chunks")


class ResearchSource(Base):
    __tablename__ = "research_sources"

    id = Column(String(36), primary_key=True, default=_uuid)
    url = Column(String(2048), unique=True, nullable=False)
    kind = Column(String(20), default="website", nullable=False)  # website | rss | docs
    trust_level = Column(String(20), default="web", nullable=False)
    is_enabled = Column(Boolean, default=True, nullable=False)
    last_fetched_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class ResearchRun(Base):
    __tablename__ = "research_runs"

    id = Column(String(36), primary_key=True, default=_uuid)
    status = Column(String(20), default="pending", nullable=False, index=True)
    sources_checked = Column(Integer, default=0, nullable=False)
    documents_added = Column(Integer, default=0, nullable=False)
    error = Column(Text, default="")
    started_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    version = Column(String(50), default="v1", nullable=False)
    owner_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    row_count = Column(Integer, default=0, nullable=False)
    status = Column(String(20), default="draft", nullable=False)  # draft | validated | exported
    storage_path = Column(String(1024), default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class TrainingJob(Base):
    __tablename__ = "training_jobs"

    id = Column(String(36), primary_key=True, default=_uuid)
    dataset_id = Column(String(36), ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(255), nullable=False)
    method = Column(String(20), default="lora", nullable=False)  # lora | qlora
    base_model = Column(String(255), default="")
    config = Column(JSON, default=dict)
    status = Column(String(20), default="queued", nullable=False)  # queued | running | completed | failed
    artifact_path = Column(String(1024), default="")
    error = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(255), nullable=False, index=True)
    detail = Column(Text, default="")
    ip_address = Column(String(64), default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    user = relationship("User", back_populates="audit_logs")


class Setting(Base):
    __tablename__ = "settings"

    key = Column(String(255), primary_key=True)
    value = Column(Text, default="")
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class TelegramLink(Base):
    __tablename__ = "telegram_links"

    id = Column(String(36), primary_key=True, default=_uuid)
    telegram_user_id = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class WhatsAppLink(Base):
    __tablename__ = "whatsapp_links"

    id = Column(String(36), primary_key=True, default=_uuid)
    whatsapp_id = Column(String(64), unique=True, nullable=False, index=True)
    # NULL until an admin links this WhatsApp number to a KATSU user.
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    opted_in = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)



class Skill(Base):
    """Reusable behaviour preset ("skill") applied to chat requests.

    A skill is a named system prompt (optionally with a temperature override)
    that clients attach to a request: ``{"model": "auto", "skill": "support"}``.
    ``user_id`` NULL means a global skill shared with every tenant.
    """
    __tablename__ = "skills"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    description = Column(String(400), default="")
    system_prompt = Column(Text, nullable=False, default="")
    temperature = Column(Float, nullable=True)
    is_enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class SandboxJob(Base):
    """A workspace in the sandbox container (code, assets, video renders)."""
    __tablename__ = "sandbox_jobs"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="")
    goal = Column(Text, default="")
    status = Column(String(20), default="pending", nullable=False)  # pending | approved | deleted
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class SandboxCommand(Base):
    """One executed command with its reviewed risk level and output."""
    __tablename__ = "sandbox_commands"

    id = Column(String(36), primary_key=True, default=_uuid)
    job_id = Column(String(36), ForeignKey("sandbox_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    cmd = Column(Text, nullable=False)
    risk = Column(String(10), default="low", nullable=False)
    exit_code = Column(Integer, default=0)
    stdout = Column(Text, default="")
    stderr = Column(Text, default="")
    duration_ms = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class Build(Base):
    """One AI build request: plan, executed steps, and the delivered ZIP."""
    __tablename__ = "builds"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    prompt = Column(Text, nullable=False)
    kind = Column(String(20), default="auto", nullable=False)  # auto | website | video | script
    title = Column(String(200), default="")
    status = Column(String(20), default="queued", nullable=False, index=True)
    # queued | planning | running | waiting_approval | ready | failed | cancelled
    plan = Column(JSON, default=dict)          # {"planner": "llm"|"template", "commands": [...]}
    steps = Column(JSON, default=list)         # [{cmd, risk, status, exit_code, stdout, ...}]
    approved_steps = Column(JSON, default=list)  # indexes an admin cleared
    error = Column(Text, default="")
    zip_name = Column(String(200), default="")
    zip_bytes = Column(Integer, default=0)
    file_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class VideoTemplate(Base):
    __tablename__ = "video_templates"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    config = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class VideoAsset(Base):
    __tablename__ = "video_assets"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    editor_origin = Column(String(1024), nullable=False)
    path = Column(String(512), nullable=False)
    kind = Column(String(10), nullable=False)
    size = Column(Integer, nullable=False)
    media_metadata = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class VideoProject(Base):
    __tablename__ = "video_projects"
    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    editor_origin = Column(String(1024), nullable=False)
    plan = Column(JSON, nullable=False)
    template_snapshot = Column(JSON, nullable=False)
    native_project = Column(JSON, nullable=False)
    warnings = Column(JSON, nullable=False, default=list)
    status = Column(String(20), nullable=False, default="DRAFT", index=True)
    progress = Column(Float, nullable=False, default=0)
    result_path = Column(String(512), nullable=False, default="")
    error = Column(String(500), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)
