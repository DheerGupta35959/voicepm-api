from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AnyUrl, Field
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
        description="SQLAlchemy URL for Celery worker. Recommended: postgresql+psycopg://user:pass@host:5432/db",
    )
    redis_url: str = Field(..., description="Redis URL, used for Celery broker/backend.")

    openai_api_key: str = Field(..., description="OpenAI API key.")
    openai_base_url: AnyUrl = Field("https://api.openai.com/v1", description="OpenAI-compatible base URL.")
    openai_chat_model: str = Field("gpt-4o-mini", description="Chat completion model.")
    openai_embedding_model: str = Field("text-embedding-3-small", description="Embedding model (1536 dims).")
    openai_whisper_model: str = Field("whisper-1", description="Whisper transcription model.")

    livekit_url: str | None = Field(None, description="LiveKit URL (ws://... or wss://...).")
    livekit_api_key: str | None = Field(None, description="LiveKit API key for token generation.")
    livekit_api_secret: str | None = Field(None, description="LiveKit API secret for token generation.")

    upload_dir: Path = Field(Path("./data/uploads"), description="Directory for uploaded documents.")
    max_upload_size_mb: int = Field(20, ge=1, le=200)
    allowed_extensions: set[str] = Field(default_factory=lambda: {"pdf", "txt", "md"})

    chunk_size_tokens: int = Field(800, ge=100, le=4000)
    chunk_overlap_tokens: int = Field(100, ge=0, le=1000)
    rag_top_k: int = Field(5, ge=1, le=20)

    request_timeout_seconds: float = Field(30.0, ge=1.0, le=300.0)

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
