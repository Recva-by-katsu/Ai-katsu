"""Pydantic schemas for API requests/responses."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    role: Literal["super_admin", "admin", "user"] = "user"
    display_name: str = ""


class UserUpdate(BaseModel):
    role: Optional[Literal["super_admin", "admin", "user"]] = None
    is_active: Optional[bool] = None
    display_name: Optional[str] = None


class UserOut(BaseModel):
    id: str
    email: str
    role: str
    is_active: bool
    display_name: str

    model_config = {"from_attributes": True}


class ApiKeyCreate(BaseModel):
    name: str = "default"
    daily_limit: int = 1000
    monthly_limit: int = 10000
    expires_in_days: Optional[int] = None
    allowed_providers: list[str] = []


class ApiKeyOut(BaseModel):
    id: str
    name: str
    key_prefix: str
    is_active: bool
    daily_limit: int
    monthly_limit: int
    daily_used: int
    monthly_used: int
    expires_at: Optional[str] = None

    model_config = {"from_attributes": True}


class ApiKeyCreated(ApiKeyOut):
    raw_key: str


class ChatMessage(BaseModel):
    role: str
    # Either plain text or OpenAI-style parts, e.g.
    # [{"type": "text", "text": "apa ini?"},
    #  {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}]
    content: str | list[dict]


class ChatCompletionRequest(BaseModel):
    model: str = "auto"
    # Name or id of a skill (Dashboard -> Skills). Its system prompt is prepended.
    skill: Optional[str] = None
    messages: list[ChatMessage]
    temperature: float = 0.7
    max_tokens: Optional[int] = None
    stream: bool = False
    use_rag: bool = False
    collection: Optional[str] = None
    top_k: int = 5


class EmbeddingRequest(BaseModel):
    input: str | list[str]
    model: str = "embedding"


class ProviderCreate(BaseModel):
    name: str
    kind: str = "openai_compatible"
    base_url: str
    api_key: str = ""
    models: list[str] = []
    priority: int = 100
    is_enabled: bool = True
    timeout_seconds: float = 60.0
    max_retries: int = 2
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0


class ProviderUpdate(BaseModel):
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    models: Optional[list[str]] = None
    priority: Optional[int] = None
    is_enabled: Optional[bool] = None
    timeout_seconds: Optional[float] = None
    max_retries: Optional[int] = None
    cost_per_1k_input: Optional[float] = None
    cost_per_1k_output: Optional[float] = None


class MemoryCreate(BaseModel):
    kind: str = "fact"
    content: str
    expires_in_days: Optional[int] = None


class MemoryOut(BaseModel):
    id: str
    kind: str
    content: str
    expires_at: Optional[str] = None
    created_at: str

    model_config = {"from_attributes": True}


class ResearchSourceCreate(BaseModel):
    url: str
    kind: str = "website"
    trust_level: str = "web"


class DatasetCreate(BaseModel):
    name: str
    version: str = "v1"


class TrainingJobCreate(BaseModel):
    dataset_id: Optional[str] = None
    name: str
    method: str = "lora"
    base_model: str = ""
    config: dict[str, Any] = {}


class SettingUpdate(BaseModel):
    key: str
    value: str


class SkillIn(BaseModel):
    name: str
    description: str = ""
    system_prompt: str
    temperature: Optional[float] = None
    is_enabled: bool = True
    # True = shared with every tenant (admin only).
    is_global: bool = False


class SkillUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    temperature: Optional[float] = None
    is_enabled: Optional[bool] = None
