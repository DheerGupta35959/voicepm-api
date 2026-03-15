from __future__ import annotations

import io
import sys
from urllib.parse import urlparse

from openai import AsyncOpenAI
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import Settings


class VoiceService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(**settings.to_openai_kwargs())

    async def transcribe_audio(self, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        if not audio_bytes:
            return ""

        if self._settings.stt_provider == "sarvam":
            return await self._transcribe_with_sarvam(audio_bytes, filename=filename, content_type=content_type)

        base_url = str(self._settings.openai_base_url)
        host = urlparse(base_url).netloc.lower()
        if host.endswith("openrouter.ai") and self._settings.sarvam_api_key:
            return await self._transcribe_with_sarvam(audio_bytes, filename=filename, content_type=content_type)

        try:
            return await self._transcribe_with_openai(audio_bytes, filename=filename, content_type=content_type)
        except Exception:
            if self._settings.sarvam_api_key:
                return await self._transcribe_with_sarvam(audio_bytes, filename=filename, content_type=content_type)
            raise

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=0.5, max=4))
    async def _transcribe_with_openai(self, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        file_arg = (self._normalize_filename(filename, content_type), audio_bytes, content_type or "application/octet-stream")
        result = await self._client.audio.transcriptions.create(
            model=self._settings.openai_whisper_model,
            file=file_arg,
        )
        return (result.text or "").strip()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=0.5, max=4))
    async def _transcribe_with_sarvam(self, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        if not self._settings.sarvam_api_key:
            raise RuntimeError("SARVAM_API_KEY is not configured.")

        try:
            from sarvamai import AsyncSarvamAI
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                f"Sarvam STT requires the 'sarvamai' package. Install it in the same environment running the API. "
                f"(python={sys.executable})"
            ) from exc

        file_obj = io.BytesIO(audio_bytes)
        file_obj.name = self._normalize_filename(filename, content_type)

        client = AsyncSarvamAI(api_subscription_key=self._settings.sarvam_api_key)
        kwargs: dict[str, object] = {
            "file": file_obj,
            "model": self._settings.sarvam_stt_model,
            "mode": self._settings.sarvam_stt_mode,
        }
        if self._settings.sarvam_stt_language_code:
            kwargs["language_code"] = self._settings.sarvam_stt_language_code

        response = await client.speech_to_text.transcribe(**kwargs)
        transcript = getattr(response, "transcript", None)
        if transcript is None and isinstance(response, dict):
            transcript = response.get("transcript")
        text = str(transcript or "").strip()
        if not text:
            raise RuntimeError("Sarvam transcription returned empty transcript.")
        return text

    def _normalize_filename(self, filename: str, content_type: str | None) -> str:
        name = (filename or "audio").strip() or "audio"
        if "." in name:
            return name
        ct = (content_type or "").lower()
        if "webm" in ct:
            return f"{name}.webm"
        if "wav" in ct:
            return f"{name}.wav"
        if "mpeg" in ct or "mp3" in ct:
            return f"{name}.mp3"
        if "mp4" in ct or "m4a" in ct:
            return f"{name}.m4a"
        return f"{name}.bin"
