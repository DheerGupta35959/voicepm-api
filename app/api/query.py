from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.document_repo import DocumentRepository
from app.repositories.embedding_repo import EmbeddingRepository
from app.schemas.query import QueryRequest
from app.schemas.response import (
    ConversationHistoryResponse,
    ConversationMessage,
    ConversationsListResponse,
    ConversationSummary,
    QueryResponse,
)
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmService
from app.services.rag_service import RagService


router = APIRouter(prefix="/api", tags=["query"])


def get_embedding_service(settings: Settings = Depends(get_settings)) -> EmbeddingService:
    return EmbeddingService(settings)


def get_llm_service(settings: Settings = Depends(get_settings)) -> LlmService:
    return LlmService(settings)


@router.post("/query", response_model=QueryResponse)
async def query_document(
    request: QueryRequest,
    _perm=Depends(require_permission("query", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
) -> QueryResponse:
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(request.documentId)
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

    if request.conversationId is None:
        conversation = await doc_repo.create_conversation(document_id=request.documentId)
    else:
        conversation = await doc_repo.get_conversation(request.conversationId)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        if conversation.document_id != request.documentId:
            raise HTTPException(status_code=400, detail="Conversation does not belong to document.")

    await doc_repo.add_message(conversation.id, role="user", content=request.message)

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )
    result = await rag_service.answer_question(
        document_id=request.documentId,
        question=request.message,
        document_filename=document.filename,
    )

    await doc_repo.add_message(conversation.id, role="assistant", content=result.answer)

    return QueryResponse(
        conversationId=conversation.id,
        answer=result.answer,
        structuredOutput=result.structuredOutput,
    )


@router.get("/conversations/{conversationId}", response_model=ConversationHistoryResponse)
async def get_conversation_history(
    conversationId: uuid.UUID,
    _perm=Depends(require_permission("query", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ConversationHistoryResponse:
    doc_repo = DocumentRepository(session)
    conversation = await doc_repo.get_conversation(conversationId)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = await doc_repo.list_messages(conversationId)
    return ConversationHistoryResponse(
        messages=[
            ConversationMessage(role=("user" if m.role == "user" else "assistant"), content=m.content) for m in messages
        ]
    )


@router.get("/conversations", response_model=ConversationsListResponse)
async def list_conversations(
    documentId: uuid.UUID | None = None,
    limit: int = 10,
    _perm=Depends(require_permission("query", "execute")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ConversationsListResponse:
    doc_repo = DocumentRepository(session)
    conversations = await doc_repo.list_conversations(document_id=documentId, limit=limit)
    return ConversationsListResponse(
        conversations=[
            ConversationSummary(id=c.id, documentId=c.document_id, createdAt=c.created_at.isoformat())
            for c in conversations
        ]
    )

