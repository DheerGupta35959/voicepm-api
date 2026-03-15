from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.document_repo import DocumentRepository
from app.repositories.embedding_repo import EmbeddingRepository
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmService
from app.services.rag_service import RagService
from app.services.voice_service import VoiceService


router = APIRouter(prefix="/api/voice", tags=["voice"])
logger = logging.getLogger("voicepm.voice")


class TranscriptionResponse(BaseModel):
    text: str


class VoiceQueryResponse(BaseModel):
    transcription: str
    answer: str


class LiveKitTokenResponse(BaseModel):
    token: str


def get_embedding_service(settings: Settings = Depends(get_settings)) -> EmbeddingService:
    return EmbeddingService(settings)


def get_llm_service(settings: Settings = Depends(get_settings)) -> LlmService:
    return LlmService(settings)


def get_voice_service(settings: Settings = Depends(get_settings)) -> VoiceService:
    return VoiceService(settings)


async def _read_limited(file: UploadFile, max_bytes: int) -> bytes:
    data = await file.read()
    await file.close()
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="File too large (max 20MB).")
    return data


@router.post("/transcribe", response_model=TranscriptionResponse)
async def transcribe(
    audio: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
    voice_service: VoiceService = Depends(get_voice_service),
) -> TranscriptionResponse:
    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    try:
        text = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    except Exception:
        logger.exception("Voice transcription failed filename=%s content_type=%s", filename, audio.content_type)
        raise HTTPException(status_code=502, detail="Transcription failed. Check STT provider configuration.")
    return TranscriptionResponse(text=text)


@router.post("/query", response_model=VoiceQueryResponse)
async def voice_query(
    audio: UploadFile = File(...),
    documentId: uuid.UUID = Form(...),
    _perm=Depends(require_permission("voice", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
    voice_service: VoiceService = Depends(get_voice_service),
) -> VoiceQueryResponse:
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(documentId)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if document.status != "completed":
        message = "Document is not ready for chat yet."
        if document.status in {"pending", "processing"}:
            message = "Document is still processing. Please wait until it reaches 100%."
        if document.status == "failed":
            message = "Document processing failed. Please re-upload the document."
        raise HTTPException(
            status_code=409,
            detail={
                "message": message,
                "status": document.status,
                "progress": document.progress,
                "errorMessage": document.error_message,
            },
        )

    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    try:
        transcription = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    except Exception:
        logger.exception("Voice query transcription failed filename=%s content_type=%s", filename, audio.content_type)
        raise HTTPException(status_code=502, detail="Transcription failed. Check STT provider configuration.")

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )
    result = await rag_service.answer_question(
        document_id=documentId,
        question=transcription,
        document_filename=document.filename,
    )
    return VoiceQueryResponse(transcription=transcription, answer=result.answer)


@router.get("/token", response_model=LiveKitTokenResponse)
async def get_livekit_token(
    room: str | None = None,
    documentId: uuid.UUID | None = None,
    identity: str | None = None,
    name: str | None = None,
    settings: Settings = Depends(get_settings),
) -> LiveKitTokenResponse:
    if not settings.livekit_api_key or not settings.livekit_api_secret or not settings.livekit_url:
        raise HTTPException(status_code=501, detail="LiveKit is not configured on this deployment.")
    identity = identity or str(uuid.uuid4())
    try:
        from livekit import api as livekit_api
    except Exception:
        raise HTTPException(status_code=500, detail="LiveKit token dependency is not installed.")
    resolved_room = room or (f"prd-{documentId}" if documentId else "voicepm")
    token = (
        livekit_api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(identity)
        .with_name(name or identity)
        .with_grants(
            livekit_api.VideoGrants(
                room_join=True,
                room=resolved_room,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .to_jwt()
    )
    return LiveKitTokenResponse(token=token)
