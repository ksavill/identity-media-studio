"""Typed application settings (ADR-7). Env prefix: STUDIO_."""

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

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
    storage_backend: Literal["local", "s3"] = "local"
    s3_bucket: str | None = None
    s3_prefix: str = "identity-media-studio"
    s3_region: str | None = None
    s3_endpoint_url: str | None = None
    s3_access_key_id: SecretStr | None = Field(
        None,
        validation_alias=AliasChoices("STUDIO_S3_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID"),
    )
    s3_secret_access_key: SecretStr | None = Field(
        None,
        validation_alias=AliasChoices("STUDIO_S3_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY"),
    )
    s3_server_side_encryption: Literal["none", "AES256", "aws:kms"] = "AES256"
    s3_kms_key_id: str | None = None

    # Required even in development: silently sharing a checked-in signing key makes
    # direct `uvicorn` and `docker run` launches unsafe, not just Compose launches.
    secret_key: SecretStr = Field(min_length=16)
    auth_disabled: bool = False
    auth_cookie_name: str = "studio_session"
    auth_token_expire_hours: int = 12
    realtime_token_expire_minutes: int = 5
    audit_retention_days: int = Field(default=2555, ge=30)
    search_feedback_retention_days: int = Field(default=180, ge=30, le=2555)
    # Environment name retained for compatibility; accepts a username or email.
    initial_admin_email: str = "admin"
    initial_admin_password: SecretStr = Field(min_length=12)
    initial_admin_force_password_change: bool = True
    api_rate_limit_requests: int = Field(default=1200, ge=10, le=1_000_000)
    api_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    auth_failure_limit: int = Field(default=100, ge=5, le=100_000)
    auth_failure_window_seconds: int = Field(default=900, ge=60, le=86400)
    login_account_limit: int = Field(default=10, ge=3, le=10_000)
    login_network_limit: int = Field(default=50, ge=5, le=100_000)
    login_window_seconds: int = Field(default=900, ge=60, le=86400)
    processing_max_active_submissions: int = Field(default=50, ge=1, le=100_000)
    processing_max_daily_submissions: int = Field(default=1000, ge=1, le=1_000_000)

    # Network access controls (defense in depth alongside an edge firewall). CIDR
    # entries; bare host addresses are accepted. Empty allow/deny leaves the API
    # open at the application layer. Trusted-proxy CIDRs enable X-Forwarded-For and
    # X-Forwarded-Proto normalization for reverse-proxy/TLS-terminating deployments.
    network_allow_cidrs: list[str] = []
    network_deny_cidrs: list[str] = []
    network_trusted_proxy_cidrs: list[str] = []
    private_deployment: bool = False
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "[::1]", "test"]
    request_max_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    multipart_request_max_bytes: int = Field(
        default=256 * 1024 * 1024,
        ge=1024 * 1024,
        le=2 * 1024 * 1024 * 1024,
    )
    upload_chunk_request_max_bytes: int = Field(
        default=9 * 1024 * 1024,
        ge=1024 * 1024,
        le=64 * 1024 * 1024,
    )
    upload_session_expire_hours: int = Field(default=24, ge=1, le=168)
    metrics_token: SecretStr | None = None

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

    # In-app help articles (docs/user markdown). When unset, <repo>/docs/user is used
    # if it exists; deployments without shipped docs simply serve an empty list.
    user_docs_dir: Path | None = None

    upload_max_bytes: int = 20 * 1024 * 1024 * 1024
    storage_quota_bytes: int | None = Field(default=None, gt=0)
    storage_integrity_interval_hours: float = Field(default=24.0, ge=0.1)
    storage_integrity_batch_size: int = Field(default=500, ge=1, le=100_000)
    storage_quarantine_retention_days: int = Field(default=30, ge=1)
    # Time-based reclamation for regenerable derivative tiers (0 = disabled). Originals and
    # Non-regenerable retained assets are never lifecycle-reclaimed.
    lifecycle_proxy_retention_days: int = Field(default=0, ge=0, le=3650)
    lifecycle_cache_retention_days: int = Field(default=0, ge=0, le=3650)
    operations_storage_warning_ratio: float = Field(default=0.85, ge=0.5, le=0.99)
    operations_filesystem_free_warning_ratio: float = Field(
        default=0.10,
        ge=0.01,
        le=0.5,
    )
    operations_backup_max_age_hours: float = Field(default=48.0, ge=1)
    malware_scan_mode: Literal["disabled", "clamd"] = "disabled"
    clamd_host: str = "127.0.0.1"
    clamd_port: int = Field(default=3310, ge=1, le=65535)
    malware_scan_timeout_seconds: float = Field(default=120.0, ge=1)
    decoder_timeout_seconds: float = Field(default=600.0, ge=1)
    decoder_max_probe_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    decoder_max_log_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)
    decoder_sandbox_mode: Literal["disabled", "auto", "required"] = "auto"
    decoder_sandbox_path: str = "bwrap"
    cors_origins: list[str] = ["http://localhost:5173"]

    # Optional OpenTelemetry tracing (requires the `observability` extra). The core
    # runtime no-ops when disabled or the packages are absent. Metrics stay on the
    # Prometheus endpoint; an OTel Collector can scrape it.
    otel_enabled: bool = False
    otel_service_name: str = "identity-media-studio"
    otel_exporter: Literal["otlp_http", "console"] = "otlp_http"
    otel_exporter_endpoint: str | None = None

    gpu_lane_concurrency: int = 1
    cpu_lane_concurrency: int = 4

    # Realtime VC WebSocket server (runs on the worker; 0 disables). RVC execution uses
    # Studio's pinned bundled/managed environment; voice models are content-addressed
    # assets under data/store.
    realtime_port: int = 8101
    realtime_bind_host: str = "127.0.0.1"
    realtime_worker_url: str = "ws://127.0.0.1:8101"
    realtime_max_connections: int = Field(default=32, ge=1, le=10_000)
    realtime_hello_timeout_seconds: float = Field(default=5.0, ge=1, le=30)
    worker_poll_seconds: float = 1.0
    worker_graceful_shutdown_seconds: float = Field(default=300.0, ge=1, le=3600)
    job_heartbeat_seconds: float = 10.0
    job_stale_seconds: float = 120.0
    webhook_poll_seconds: float = Field(default=1.0, ge=0.1, le=60)
    webhook_timeout_seconds: float = Field(default=15.0, ge=1, le=120)
    email_delivery_mode: Literal["disabled", "smtp"] = "disabled"
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_from_email: str | None = None
    smtp_from_name: str = "Identity Media Studio"
    notification_public_base_url: str = "http://localhost:8100"
    notification_poll_seconds: float = Field(default=2.0, ge=0.25, le=60)

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    title_font_path: Path | None = None
    c2pa_mode: Literal["disabled", "c2patool"] = "disabled"
    c2patool_path: str = "c2patool"
    c2pa_signing_certificate: Path | None = None
    c2pa_signing_key: Path | None = None
    c2pa_signer_path: str | None = None
    c2pa_signing_algorithm: Literal[
        "es256", "es384", "es512", "ps256", "ps384", "ps512", "ed25519"
    ] = "es256"
    c2pa_tsa_url: str | None = None
    c2pa_trust_anchors: Path | None = None

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, v: str) -> str:
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError("database_url must use the postgresql+asyncpg:// driver")
        return v

    @model_validator(mode="after")
    def _prod_hardening(self) -> "Settings":
        if self.storage_backend == "s3" and not self.s3_bucket:
            raise ValueError("STUDIO_S3_BUCKET is required for S3 storage")
        if self.s3_server_side_encryption == "aws:kms" and not self.s3_kms_key_id:
            raise ValueError("STUDIO_S3_KMS_KEY_ID is required for aws:kms encryption")
        if self.environment == "prod":
            if self.secret_key.get_secret_value() == _DEV_SECRET:
                raise ValueError("prod requires a real STUDIO_SECRET_KEY")
            if self.auth_disabled:
                raise ValueError("prod requires STUDIO_AUTH_DISABLED=false")
            if self.initial_admin_password.get_secret_value() == _DEV_ADMIN_PASSWORD:
                raise ValueError("prod requires a non-default STUDIO_INITIAL_ADMIN_PASSWORD")
        if self.c2pa_mode == "c2patool":
            direct_signing = self.c2pa_signing_certificate and self.c2pa_signing_key
            if not self.c2pa_signer_path and not direct_signing:
                raise ValueError(
                    "C2PA signing requires STUDIO_C2PA_SIGNER_PATH or both "
                    "STUDIO_C2PA_SIGNING_CERTIFICATE and STUDIO_C2PA_SIGNING_KEY"
                )
        if self.email_delivery_mode == "smtp":
            if not self.smtp_host or not self.smtp_from_email:
                raise ValueError(
                    "SMTP email delivery requires STUDIO_SMTP_HOST and "
                    "STUDIO_SMTP_FROM_EMAIL"
                )
            if self.smtp_ssl and self.smtp_starttls:
                raise ValueError("SMTP SSL and STARTTLS cannot both be enabled")
            if self.smtp_username and not self.smtp_password:
                raise ValueError("SMTP username requires STUDIO_SMTP_PASSWORD")
            if self.environment == "prod" and not (self.smtp_ssl or self.smtp_starttls):
                raise ValueError("production SMTP delivery requires TLS")
            if (
                "\r" in (self.smtp_from_email or "")
                or "\n" in (self.smtp_from_email or "")
                or "@" not in (self.smtp_from_email or "")
                or "\r" in self.smtp_from_name
                or "\n" in self.smtp_from_name
            ):
                raise ValueError("SMTP sender identity is invalid")
        for field_name, values in (
            ("STUDIO_NETWORK_ALLOW_CIDRS", self.network_allow_cidrs),
            ("STUDIO_NETWORK_DENY_CIDRS", self.network_deny_cidrs),
            ("STUDIO_NETWORK_TRUSTED_PROXY_CIDRS", self.network_trusted_proxy_cidrs),
        ):
            for value in values:
                try:
                    ipaddress.ip_network(value.strip(), strict=False)
                except ValueError as exc:
                    raise ValueError(f"{field_name} entry '{value}' is not a valid CIDR") from exc
        if self.private_deployment and not self.network_allow_cidrs:
            raise ValueError(
                "STUDIO_PRIVATE_DEPLOYMENT requires STUDIO_NETWORK_ALLOW_CIDRS to be set"
            )
        if not self.allowed_hosts or any(
            not value.strip() or "/" in value or "?" in value or "#" in value
            for value in self.allowed_hosts
        ):
            raise ValueError(
                "STUDIO_ALLOWED_HOSTS must contain hostnames or IP literals without URL syntax"
            )
        if self.environment == "prod" and "*" in self.allowed_hosts:
            raise ValueError("production does not permit a wildcard STUDIO_ALLOWED_HOSTS entry")
        if (
            self.environment == "prod"
            and self.metrics_token is not None
            and len(self.metrics_token.get_secret_value()) < 32
        ):
            raise ValueError("production STUDIO_METRICS_TOKEN must contain at least 32 characters")
        public_url = urlsplit(self.notification_public_base_url)
        if (
            public_url.scheme not in {"http", "https"}
            or not public_url.hostname
            or public_url.username
            or public_url.password
            or public_url.path not in {"", "/"}
            or public_url.query
            or public_url.fragment
        ):
            raise ValueError("STUDIO_NOTIFICATION_PUBLIC_BASE_URL must be an HTTP(S) origin")
        return self

    @property
    def asyncpg_dsn(self) -> str:
        """Plain asyncpg DSN (for LISTEN/NOTIFY connections)."""
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from the environment
