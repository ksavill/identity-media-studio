"""Typed application settings (ADR-7). Env prefix: STUDIO_."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-insecure-change-for-prod"
_DEV_ADMIN_PASSWORD = "change-me-now"
_SOURCE_REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STUDIO_",
        env_file=(_SOURCE_REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["dev", "prod"] = "dev"
    database_url: str = "postgresql+asyncpg://studio:studio@localhost:5433/studio"
    data_dir: Path = _SOURCE_REPO_ROOT / "data"

    secret_key: SecretStr = SecretStr(_DEV_SECRET)
    auth_disabled: bool = False
    auth_cookie_name: str = "studio_session"
    auth_token_expire_hours: int = 12
    realtime_token_expire_minutes: int = 5
    initial_admin_email: str = "admin@studio.local"
    initial_admin_password: SecretStr = SecretStr(_DEV_ADMIN_PASSWORD)
    initial_admin_force_password_change: bool = True

    # Optional provider credentials; the Settings UI (DB-stored) takes precedence.
    # Standard env names are picked up too, so existing tokens just work.
    hf_token: SecretStr | None = Field(
        None, validation_alias=AliasChoices("STUDIO_HF_TOKEN", "HF_TOKEN", "HF_AUTH_TOKEN")
    )
    openai_api_key: SecretStr | None = Field(
        None, validation_alias=AliasChoices("STUDIO_OPENAI_API_KEY", "OPENAI_API_KEY")
    )

    # Serve the built SPA from the API process when set (single-container mode).
    frontend_dist: Path | None = None

    upload_max_bytes: int = 20 * 1024 * 1024 * 1024
    cors_origins: list[str] = ["http://localhost:5173"]

    gpu_lane_concurrency: int = 1
    cpu_lane_concurrency: int = 4

    # Realtime VC WebSocket server (runs on the worker; 0 disables). RVC execution uses
    # Studio's pinned bundled/managed environment; voice models are content-addressed
    # assets under data/store.
    realtime_port: int = 8101
    realtime_worker_url: str = "ws://127.0.0.1:8101"
    worker_poll_seconds: float = 1.0
    job_heartbeat_seconds: float = 10.0
    job_stale_seconds: float = 120.0

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, v: str) -> str:
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError("database_url must use the postgresql+asyncpg:// driver")
        return v

    @model_validator(mode="after")
    def _prod_hardening(self) -> "Settings":
        if self.environment == "prod":
            if self.secret_key.get_secret_value() == _DEV_SECRET:
                raise ValueError("prod requires a real STUDIO_SECRET_KEY")
            if self.auth_disabled:
                raise ValueError("prod requires STUDIO_AUTH_DISABLED=false")
            if self.initial_admin_password.get_secret_value() == _DEV_ADMIN_PASSWORD:
                raise ValueError("prod requires a non-default STUDIO_INITIAL_ADMIN_PASSWORD")
        return self

    @property
    def asyncpg_dsn(self) -> str:
        """Plain asyncpg DSN (for LISTEN/NOTIFY connections)."""
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
