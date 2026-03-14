from __future__ import annotations

from openai import AsyncOpenAI
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import Settings


class VoiceService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(**settings.to_openai_kwargs())

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=0.5, max=4))
    async def transcribe_audio(self, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        file_arg = (filename, audio_bytes, content_type or "application/octet-stream")
        result = await self._client.audio.transcriptions.create(
            model=self._settings.openai_whisper_model,
            file=file_arg,
        )
        return (result.text or "").strip()
