from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AnyUrl, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "VoicePM"
    environment: Literal["development", "test", "production"] = "development"

    database_url: str = Field(
        ...,
        description="SQLAlchemy URL. Recommended: postgresql+asyncpg://user:pass@host:5432/db",
    )
    database_url_sync: str = Field(
        ...,
        description="SQLAlchemy URL for Celery worker. Recommended: postgresql+psycopg2://user:pass@host:5432/db",
    )
    redis_url: str = Field(...,
                           description="Redis URL, used for Celery broker/backend.")

    # Database Connection Pool Settings
    db_pool_size: int = Field(
        10, ge=1, le=100, description="Connection pool size")
    db_max_overflow: int = Field(
        20, ge=0, le=100, description="Max overflow connections")
    db_pool_timeout: int = Field(
        30, ge=1, le=300, description="Pool timeout in seconds")
    db_pool_recycle: int = Field(
        3600, ge=0, description="Connection recycle time in seconds (0 to disable)")
    db_pool_pre_ping: bool = Field(
        True, description="Verify connections before use")

    cors_allow_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"])
    cors_allow_all: bool = Field(
        False, description="Allow all origins (development only).")
    cors_allow_methods: list[str] = Field(
        default_factory=lambda: ["GET", "POST",
                                 "PUT", "DELETE", "PATCH", "OPTIONS"],
        description="Allowed HTTP methods for CORS")
    cors_allow_headers: list[str] = Field(
        default_factory=lambda: ["Authorization",
                                 "Content-Type", "X-Request-ID"],
        description="Allowed HTTP headers for CORS")
    cors_max_age: int = Field(
        600, ge=0, description="CORS preflight cache duration in seconds")

    jwt_secret_key: str = Field("dev-secret", description="JWT signing key.")
    jwt_algorithm: str = Field("HS256", description="JWT signing algorithm.")
    jwt_issuer: str = Field("voicepm", description="JWT issuer (iss).")
    jwt_access_token_minutes: int = Field(15, ge=1, le=1440)
    jwt_refresh_token_days: int = Field(30, ge=1, le=365)

    openai_api_key: str = Field(..., description="OpenAI API key.")
    openai_base_url: AnyUrl = Field(
        "https://api.openai.com/v1", description="OpenAI-compatible base URL.")
    openai_chat_model: str = Field(
        "gpt-4o-mini", description="Chat completion model.")
    openai_embedding_model: str = Field(
        "text-embedding-3-small", description="Embedding model (1536 dims).")
    openai_whisper_model: str = Field(
        "whisper-1", description="Whisper transcription model.")
    openai_tts_model: str = Field(
        "gpt-4o-mini-tts", description="TTS model for speech synthesis.")
    openai_tts_voice: str = Field(
        "alloy", description="Default TTS voice (alloy, echo, fable, onyx, nova, shimmer).")

    stt_provider: Literal["openai", "sarvam"] = Field(
        "openai", description="Speech-to-text provider.")
    sarvam_api_key: str | None = Field(
        None, description="Sarvam API key for speech-to-text.")
    sarvam_stt_model: str = Field(
        "saaras:v3", description="Sarvam STT model identifier.")
    sarvam_stt_mode: Literal["transcribe", "translate", "verbatim", "translit", "codemix"] = Field(
        "transcribe",
        description="Sarvam STT output mode (saaras:v3).",
    )
    sarvam_stt_language_code: str | None = Field(
        "unknown",
        description="Sarvam STT language code in BCP-47 format (or 'unknown' for auto-detect).",
    )

    livekit_url: str | None = Field(
        None, description="LiveKit URL (ws://... or wss://...).")
    livekit_api_key: str | None = Field(
        None, description="LiveKit API key for token generation.")
    livekit_api_secret: str | None = Field(
        None, description="LiveKit API secret for token generation.")

    upload_dir: Path = Field(Path("./data/uploads"),
                             description="Directory for uploaded documents.")
    max_upload_size_mb: int = Field(20, ge=1, le=200)
    allowed_extensions: set[str] = Field(
        default_factory=lambda: {"pdf", "txt", "md", "docx"})

    chunk_size_tokens: int = Field(800, ge=100, le=4000)
    chunk_overlap_tokens: int = Field(100, ge=0, le=1000)
    rag_top_k: int = Field(5, ge=1, le=20)

    generate_structured_outputs_on_process: bool = Field(
        True,
        description="Generate user stories, Jira tasks, and risks automatically after document processing.",
    )
    structured_outputs_max_input_chars: int = Field(40000, ge=2000, le=200000)
    structured_outputs_max_items: int = Field(15, ge=1, le=100)

    document_min_text_length: int = Field(100, ge=10, le=10000)
    document_min_quality_score: float = Field(0.3, ge=0.0, le=1.0)

    request_timeout_seconds: float = Field(30.0, ge=1.0, le=300.0)

    # Logging Configuration
    log_level: Literal["DEBUG", "INFO", "WARN", "ERROR"] = Field(
        "INFO", description="Application log level.")
    log_middleware_enabled: bool = Field(
        True, description="Enable comprehensive HTTP request/response logging middleware.")
    log_middleware_log_body: bool = Field(
        False, description="Log request/response body content (may contain sensitive data).")
    log_middleware_log_headers: bool = Field(
        True, description="Log request/response headers.")
    log_middleware_max_body_size: int = Field(
        10240, description="Maximum body size to log in bytes (default 10KB).")
    log_middleware_exclude_paths: list[str] = Field(
        default_factory=lambda: ["/health", "/healthz", "/ready", "/metrics"],
        description="Paths to exclude from request logging.")

    # Graylog Configuration
    graylog_enabled: bool = Field(
        False, description="Enable Graylog/GELF logging.")
    graylog_host: str = Field(
        "localhost", description="Graylog server hostname or IP.")
    graylog_port: int = Field(
        12201, description="Graylog GELF UDP port.")
    graylog_facility: str = Field(
        "voicepm", description="Graylog facility name for log filtering.")
    graylog_timeout_seconds: float = Field(
        5.0, description="Graylog connection timeout in seconds.")

    # Encryption Configuration
    encryption_key: str | None = Field(
        None,
        description="Fernet encryption key for credential storage. Generate with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"",
    )

    # Jira OAuth Configuration
    jira_client_id: str | None = Field(
        None, description="Atlassian Jira OAuth app client ID.")
    jira_client_secret: str | None = Field(
        None, description="Atlassian Jira OAuth app client secret.")
    jira_redirect_uri: str = Field(
        "http://localhost:8000/api/integrations/jira/callback",
        description="Jira OAuth callback URL.")

    # Notion OAuth Configuration
    notion_client_id: str | None = Field(
        None, description="Notion OAuth app client ID.")
    notion_client_secret: str | None = Field(
        None, description="Notion OAuth app client secret.")
    notion_redirect_uri: str = Field(
        "http://localhost:8000/api/integrations/notion/callback",
        description="Notion OAuth callback URL.")

    # Slack OAuth Configuration
    slack_client_id: str | None = Field(
        None, description="Slack OAuth app client ID.")
    slack_client_secret: str | None = Field(
        None, description="Slack OAuth app client secret.")
    slack_redirect_uri: str = Field(
        "http://localhost:8000/api/integrations/slack/callback",
        description="Slack OAuth callback URL.")

    @model_validator(mode="after")
    def _validate_secrets(self) -> "Settings":
        if self.environment == "production":
            if self.jwt_secret_key == "dev-secret":
                raise ValueError("JWT_SECRET_KEY must be set in production.")
            if self.cors_allow_all:
                raise ValueError(
                    "CORS_ALLOW_ALL cannot be true in production.")
            if "*" in self.cors_allow_origins:
                raise ValueError(
                    "CORS_ALLOW_ORIGINS cannot contain '*' in production.")
        return self

    def ensure_dirs(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def to_openai_kwargs(self) -> dict[str, Any]:
        return {"api_key": self.openai_api_key, "base_url": str(self.openai_base_url)}


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
