from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.repositories.document_repo import DocumentRepository
from app.repositories.embedding_repo import EmbeddingRepository
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmService
from app.services.rag_service import RagService
from app.services.voice_service import VoiceService


router = APIRouter(prefix="/api/voice", tags=["voice"])


class TranscriptionResponse(BaseModel):
    text: str


class VoiceQueryResponse(BaseModel):
    transcription: str
    answer: str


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
    text = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)
    return TranscriptionResponse(text=text)


@router.post("/query", response_model=VoiceQueryResponse)
async def voice_query(
    audio: UploadFile = File(...),
    documentId: uuid.UUID = Form(...),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
    voice_service: VoiceService = Depends(get_voice_service),
) -> VoiceQueryResponse:
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(documentId)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    audio_bytes = await _read_limited(audio, settings.max_upload_size_bytes())
    filename = audio.filename or "audio"
    transcription = await voice_service.transcribe_audio(audio_bytes, filename=filename, content_type=audio.content_type)

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )
    result = await rag_service.answer_question(document_id=documentId, question=transcription)
    return VoiceQueryResponse(transcription=transcription, answer=result.answer)
