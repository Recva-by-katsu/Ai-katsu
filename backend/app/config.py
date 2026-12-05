"""KATSU AI Autopilot — application configuration."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "KATSU AI Autopilot"
    app_env: Literal["dev", "prod", "test"] = "dev"
    debug: bool = False
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_prefix: str = "/v1"

    database_url: str = "sqlite:///./katsu.db"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str = Field(default="change-me-in-production-32-chars-min", min_length=16)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24

    enable_local: bool = True
    enable_external: bool = False
    ollama_base_url: str = "http://ollama:11434"
    ollama_default_model: str = "qwen2.5:3b"
    ollama_timeout: float = 120.0
    ollama_max_concurrent: int = 1
    ollama_num_threads: int = Field(default=3, ge=1, le=64)
    ollama_context_length: int = 4096
    # Vision model used automatically when a request contains images and the
    # client asked for "auto". Pull it with: docker compose exec ollama ollama pull qwen2.5vl:3b
    ollama_vision_model: str = "qwen2.5vl:3b"
    vision_max_image_mb: int = 10

    # Sandbox (container-based code execution for coding/video/zip tasks)
    sandbox_url: str = "http://sandbox:8100"
    sandbox_token: str = ""
    sandbox_enabled: bool = True
    sandbox_require_approval: bool = True
    sandbox_default_timeout: int = 120
    sandbox_max_timeout: int = 600
    sandbox_max_commands_per_day: int = 60
    sandbox_allow_hosts: list[str] = Field(
        default=[
            "github.com", "codeload.github.com", "raw.githubusercontent.com",
            "pypi.org", "files.pythonhosted.org", "registry.npmjs.org",
        ]
    )

    # Abekyo is an external service; no editor code is installed here.
    abekyo_enabled: bool = False
    abekyo_base_url: str = "http://abekyo:3000"
    abekyo_api_key: str = ""
    abekyo_timeout: float = Field(default=60, gt=0, le=600)
    abekyo_render_timeout: float = Field(default=1800, gt=0, le=7200)

    # AI builder: a user asks for a project, the agent plans + runs it in the
    # sandbox and returns a ZIP.
    build_enabled: bool = True
    build_use_llm: bool = True
    build_max_steps: int = 12
    build_step_timeout: int = 300
    build_daily_limit: int = 5
    build_max_zip_mb: int = 50
    # Safe commands (and installs from allow-listed hosts) run without approval;
    # unknown hosts / pipe-to-shell wait for an admin. This is the operator's
    # "kalau aman langsung install aja" rule.
    sandbox_auto_approve: bool = True
    katsu_data_dir: str = "./data"

    external_default_base_url: str = "https://api.openai.com/v1"
    external_timeout: float = 60.0
    external_max_retries: int = 2

    router_default: str = "hybrid"  # local | external | hybrid
    router_fallback: bool = True
    router_complex_keywords: list[str] = Field(
        default=["reason", "analyze", "code", "debug", "refactor", "math", "proof", "plan"]
    )

    embedding_dim: int = 384
    embedding_model: str = "hash-embedding-v1"
    rag_chunk_size: int = 1000
    rag_chunk_overlap: int = 200
    rag_top_k: int = 5

    memory_retention_days: int = 90
    memory_max_entries_per_user: int = 1000

    research_enabled: bool = False
    research_interval_hours: int = 6
    research_max_workers: int = 1
    research_max_pages_per_run: int = 20
    research_allowlist: list[str] = Field(default_factory=list)
    research_blocklist: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "169.254."])
    research_require_approval: bool = True
    research_user_agent: str = "KATSU-AI-Research/1.0 (+https://katsu-ai.local)"

    rate_limit_per_minute: int = 120
    max_upload_mb: int = 25

    backup_dir: str = "./backups"
    backup_retention_days: int = 7

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db(cls, v: str) -> str:
        if v.startswith("postgres://"):
            return v.replace("postgres://", "postgresql+psycopg://", 1)
        if v.startswith("postgresql://"):
            return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
