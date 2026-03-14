from __future__ import annotations

import re
import uuid
from typing import Any

from pipecat.frames.frames import Frame, InterimTranscriptionFrame, TTSSpeakFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.sarvam import SarvamTTSService
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.transports.base_transport import BaseTransport

from config import VoiceAgentSettings
from rag_client import RagClient


_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{12}"
)


def _resolve_default_document_id(settings: VoiceAgentSettings) -> str | None:
    if settings.voicepm_document_id:
        return settings.voicepm_document_id

    match = _UUID_RE.search(settings.livekit_room_name)
    if not match:
        return None

    try:
        return str(uuid.UUID(match.group(0)))
    except ValueError:
        return None


class RagProcessor(FrameProcessor):
    def __init__(
        self,
        *,
        rag_client: RagClient,
        default_document_id: str | None,
        max_answer_chars: int,
        name: str | None = None,
    ) -> None:
        super().__init__(name=name)
        self._rag_client = rag_client
        self._default_document_id = default_document_id
        self._max_answer_chars = max_answer_chars
        self._conversation_ids: dict[str, str] = {}

    def _participant_id_from_frame(self, frame: Frame) -> str:
        participant_id = getattr(frame, "participant_id", None)
        if isinstance(participant_id, str) and participant_id:
            return participant_id
        return "default"

    def _document_id_from_frame(self, frame: Frame) -> str | None:
        metadata: dict[str, Any] | None = getattr(frame, "metadata", None)
        if isinstance(metadata, dict):
            for key in ("documentId", "document_id"):
                value = metadata.get(key)
                if isinstance(value, str) and value:
                    return value
        return self._default_document_id

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, InterimTranscriptionFrame):
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, TranscriptionFrame):
            text = (frame.text or "").strip()
            if not text:
                await self.push_frame(frame, direction)
                return

            participant_id = self._participant_id_from_frame(frame)
            document_id = self._document_id_from_frame(frame)
            if not document_id:
                await self.push_frame(frame, direction)
                await self.push_frame(
                    TTSSpeakFrame(
                        "No document is configured for this room. Set VOICEPM_DOCUMENT_ID or use a room name that includes the document UUID."
                    ),
                    FrameDirection.DOWNSTREAM,
                )
                return

            conversation_id = self._conversation_ids.get(participant_id)
            try:
                rag = await self._rag_client.query(
                    document_id=document_id,
                    message=text,
                    conversation_id=conversation_id,
                )
                self._conversation_ids[participant_id] = rag.conversationId
                answer = (rag.answer or "").strip()
                if len(answer) > self._max_answer_chars:
                    answer = answer[: self._max_answer_chars].rstrip() + "…"
            except Exception:
                await self.push_frame(frame, direction)
                await self.push_frame(
                    TTSSpeakFrame("Sorry, I couldn't reach the knowledge service right now."),
                    FrameDirection.DOWNSTREAM,
                )
                return

            await self.push_frame(frame, direction)
            await self.push_frame(TTSSpeakFrame(answer or "I don't have an answer for that yet."), FrameDirection.DOWNSTREAM)
            return

        await self.push_frame(frame, direction)


def build_pipeline(
    *,
    transport: BaseTransport,
    settings: VoiceAgentSettings,
) -> Pipeline:
    if settings.stt_provider != "sarvam":
        raise ValueError("Only stt_provider=sarvam is supported by this voice-agent service.")
    if settings.tts_provider != "sarvam":
        raise ValueError("Only tts_provider=sarvam is supported by this voice-agent service.")
    if not settings.sarvam_api_key:
        raise ValueError("SARVAM_API_KEY must be set for the voice-agent service.")

    stt = SarvamSTTService(
        api_key=settings.sarvam_api_key,
        mode=settings.sarvam_stt_mode,
        settings=SarvamSTTService.Settings(
            model=settings.sarvam_stt_model,
            language=settings.sarvam_stt_language_code,
        ),
    )

    tts_kwargs: dict[str, Any] = {"model": settings.sarvam_tts_model}
    if settings.sarvam_tts_voice:
        tts_kwargs["voice"] = settings.sarvam_tts_voice
    tts = SarvamTTSService(
        api_key=settings.sarvam_api_key,
        settings=SarvamTTSService.Settings(**tts_kwargs),
    )

    rag_client = RagClient(
        backend_url=settings.backend_url,
        connect_timeout_seconds=settings.rag_connect_timeout_seconds,
        timeout_seconds=settings.rag_timeout_seconds,
    )
    rag = RagProcessor(
        rag_client=rag_client,
        default_document_id=_resolve_default_document_id(settings),
        max_answer_chars=settings.max_answer_chars,
    )

    return Pipeline(
        [
            transport.input(),
            stt,
            rag,
            tts,
            transport.output(),
        ]
    )
