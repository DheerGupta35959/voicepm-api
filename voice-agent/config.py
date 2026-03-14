from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class VoiceAgentSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    backend_url: str = Field("http://backend:8000", description="VoicePM backend base URL.")
    voicepm_document_id: str | None = Field(
        None,
        description="Default documentId UUID for /api/query. Can be overridden via participant metadata.",
    )

    livekit_url: str = Field(..., description="LiveKit URL (ws://... or wss://...).")
    livekit_api_key: str = Field(..., description="LiveKit API key.")
    livekit_api_secret: str = Field(..., description="LiveKit API secret.")
    livekit_room_name: str = Field("voicepm", description="LiveKit room to join.")
    livekit_identity: str = Field("voicepm-agent", description="Agent participant identity.")
    livekit_bot_name: str = Field("VoicePM Agent", description="Agent display name.")

    stt_provider: Literal["sarvam"] = Field("sarvam", description="STT provider.")
    sarvam_api_key: str | None = Field(None, description="Sarvam API key.")
    sarvam_stt_model: str = Field("saaras:v3", description="Sarvam STT model identifier.")
    sarvam_stt_mode: Literal["transcribe", "translate", "verbatim", "translit", "codemix"] = Field(
        "transcribe",
        description="Sarvam STT output mode (saaras:v3).",
    )
    sarvam_stt_language_code: str | None = Field(
        "unknown",
        description="BCP-47 language code (or 'unknown' for auto-detect).",
    )

    tts_provider: Literal["sarvam"] = Field("sarvam", description="TTS provider.")
    sarvam_tts_model: str = Field("bulbul:v3", description="Sarvam TTS model identifier.")
    sarvam_tts_voice: str | None = Field(None, description="Sarvam TTS voice identifier.")

    rag_connect_timeout_seconds: float = Field(3.0, ge=0.5, le=20.0)
    rag_timeout_seconds: float = Field(10.0, ge=1.0, le=60.0)
    max_answer_chars: int = Field(2000, ge=1, le=8000)


@lru_cache
def get_settings() -> VoiceAgentSettings:
    return VoiceAgentSettings()
