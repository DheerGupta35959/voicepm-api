from __future__ import annotations

from urllib.parse import urlparse

import httpx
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

        urls = [
            "https://api.sarvam.ai/v1/speech-to-text",
            "https://api.sarvam.ai/v1/speech-to-text/transcribe",
        ]
        files = {
            "file": (
                self._normalize_filename(filename, content_type),
                audio_bytes,
                content_type or "application/octet-stream",
            )
        }
        data = {"model": self._settings.sarvam_stt_model, "mode": self._settings.sarvam_stt_mode}
        if self._settings.sarvam_stt_language_code:
            data["language_code"] = self._settings.sarvam_stt_language_code
        headers = {"api-subscription-key": self._settings.sarvam_api_key}

        timeout = httpx.Timeout(self._settings.request_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            last_exc: Exception | None = None
            for url in urls:
                try:
                    resp = await client.post(url, headers=headers, data=data, files=files)
                    resp.raise_for_status()
                    payload = resp.json()
                    return str(payload.get("transcript") or "").strip()
                except httpx.HTTPStatusError as exc:
                    last_exc = exc
                    if exc.response.status_code != 404:
                        raise
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("Sarvam transcription failed.")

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
