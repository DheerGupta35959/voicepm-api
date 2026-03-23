from __future__ import annotations

import io
import logging
import sys
from urllib.parse import urlparse

from openai import AsyncOpenAI
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import Settings

logger = logging.getLogger(__name__)


class EmptyAudioError(Exception):
    """Raised when no audio data is provided for transcription."""
    pass


class VoiceService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(**settings.to_openai_kwargs())

    # ==================== TEXT-TO-SPEECH ====================

    async def synthesize_speech(self, text: str, voice: str = "alloy") -> bytes:
        """
        Convert text to speech using OpenAI TTS API.
        Returns audio bytes in MP3 format.
        """
        try:
            response = await self._client.audio.speech.create(
                model=self._settings.openai_tts_model,
                voice=voice,
                input=text,
                response_format="mp3",
            )
            return response.content
        except Exception as e:
            logger.error(f"TTS synthesis failed: {e}")
            raise RuntimeError(f"Text-to-speech synthesis failed: {e}")

    async def synthesize_speech_stream(self, text: str, voice: str = "alloy"):
        """
        Stream text-to-speech audio as chunks for real-time playback.
        Returns an async generator of audio chunks.
        """
        try:
            async with self._client.audio.speech.with_streaming_response.create(
                model=self._settings.openai_tts_model,
                voice=voice,
                input=text,
                response_format="mp3",
            ) as response:
                async for chunk in response.iter_bytes(chunk_size=4096):
                    if chunk:
                        yield chunk
        except Exception as e:
            logger.error(f"TTS streaming failed: {e}")
            raise RuntimeError(f"Text-to-speech streaming failed: {e}")

    async def transcribe_audio(self, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        if not audio_bytes:
            logger.warning(
                "Empty audio file received for transcription. "
                "filename=%s, content_type=%s, bytes_received=0",
                filename, content_type
            )
            raise EmptyAudioError(
                "No audio data provided. Please ensure your microphone is recording and try again."
            )

        audio_size = len(audio_bytes)
        logger.debug(
            "Processing audio for transcription. "
            "filename=%s, content_type=%s, bytes_received=%d",
            filename, content_type, audio_size
        )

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
        # Log audio details for debugging
        audio_size = len(audio_bytes)
        logger.info(
            f"[STT] OpenAI transcription attempt: filename={filename}, "
            f"content_type={content_type}, size={audio_size} bytes"
        )

        # Convert webm/opus to wav for better compatibility
        processed_audio_bytes = audio_bytes
        if content_type and ("webm" in content_type or "ogg" in content_type or "opus" in content_type):
            try:
                processed_audio_bytes = self._convert_to_wav(audio_bytes)
                logger.info(
                    f"[STT] Converted webm/opus to wav, new size={len(processed_audio_bytes)} bytes")
            except Exception as e:
                logger.warning(
                    f"[STT] Audio conversion failed: {e}, using original format")

        # Normalize filename for the processed audio
        normalized_filename = self._normalize_filename(
            filename, "audio/wav" if processed_audio_bytes != audio_bytes else content_type)

        file_arg = (normalized_filename, processed_audio_bytes, "audio/wav" if processed_audio_bytes !=
                    audio_bytes else (content_type or "application/octet-stream"))

        try:
            result = await self._client.audio.transcriptions.create(
                model=self._settings.openai_whisper_model,
                file=file_arg,
            )
            return (result.text or "").strip()
        except Exception as e:
            logger.error(
                f"[STT] OpenAI transcription failed: {type(e).__name__}: {e}. "
                f"Audio size: {audio_size} bytes, content_type: {content_type}"
            )
            raise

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

        # Convert webm/ogg audio to wav format for Sarvam AI compatibility
        processed_audio_bytes = audio_bytes
        if content_type and ("webm" in content_type or "ogg" in content_type):
            try:
                processed_audio_bytes = self._convert_to_wav(audio_bytes)
            except Exception as e:
                logger.warning(
                    "Failed to convert audio to WAV, trying with original format: %s", e)
                processed_audio_bytes = audio_bytes

        file_obj = io.BytesIO(processed_audio_bytes)
        file_obj.name = self._normalize_filename(
            filename, content_type).rsplit('.', 1)[0] + '.wav'

        client = AsyncSarvamAI(
            api_subscription_key=self._settings.sarvam_api_key)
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
            raise RuntimeError(
                "Sarvam transcription returned empty transcript.")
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

    def _convert_to_wav(self, audio_bytes: bytes) -> bytes:
        """
        Convert audio bytes to WAV format using pydub.
        This handles WebM/Opus and other formats properly.
        """
        try:
            from pydub import AudioSegment

            # Load audio from bytes
            audio = AudioSegment.from_file(io.BytesIO(audio_bytes))

            # Convert to WAV format with standard parameters for speech recognition
            wav_buffer = io.BytesIO()
            audio.export(
                wav_buffer,
                format='wav',
                parameters=[
                    '-acodec', 'pcm_s16le',
                    '-ar', '16000',
                    '-ac', '1'
                ]
            )
            return wav_buffer.getvalue()
        except Exception as e:
            # If conversion fails, return original bytes with a warning
            logger.warning(
                "Audio conversion to WAV failed, using original format: %s", e)
            return audio_bytes
