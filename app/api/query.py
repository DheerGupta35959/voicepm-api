from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.input_validation import validate_prompt
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.models.document import QueryMetric
from app.repositories.document_repo import DocumentRepository
from app.repositories.embedding_repo import EmbeddingRepository
from app.schemas.query import QueryRequest
from app.schemas.response import (
    ConversationHistoryResponse,
    ConversationMessage,
    ConversationsListResponse,
    ConversationSummary,
    FeedbackRequest,
    MetricsResponse,
    QueryMetricItem,
    QueryResponse,
    MetricsSummary,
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
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
    settings: Settings = Depends(get_settings),
    embedding_service: EmbeddingService = Depends(get_embedding_service),
    llm_service: LlmService = Depends(get_llm_service),
) -> QueryResponse:
    # Validate the prompt for security
    try:
        validated_message = validate_prompt(request.message)
        # Update request with sanitized message
        request.message = validated_message
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    doc_repo = DocumentRepository(session)

    # Determine document IDs to query
    document_ids = [request.documentId]
    if request.documentIds:
        # Include additional documents from multi-document query
        document_ids = [request.documentId] + \
            [d for d in request.documentIds if d != request.documentId]

    # Validate all documents exist and are completed
    documents = {}
    for doc_id in document_ids:
        document = await doc_repo.get_document(doc_id)
        if document is None:
            raise HTTPException(
                status_code=404, detail=f"Document {doc_id} not found.")
        if document.status != "completed":
            message = f"Document '{document.filename}' is not ready for chat yet."
            error_detail = {
                "message": message,
                "status": document.status,
                "progress": document.progress,
                "errorMessage": document.error_message,
                "documentId": str(doc_id),
            }

            if document.status in {"pending", "processing"}:
                progress_pct = int(document.progress or 0)
                if progress_pct == 0:
                    message = f"Document '{document.filename}' is being uploaded. Please wait..."
                elif progress_pct < 100:
                    message = f"Document '{document.filename}' is still processing ({progress_pct}%)."
                else:
                    message = f"Document '{document.filename}' processing is almost complete."
                error_detail["message"] = message
                error_detail["suggestion"] = "Please wait for processing to complete."

            if document.status == "failed":
                message = f"Document '{document.filename}' processing failed."
                error_detail["message"] = message
                error_detail["suggestion"] = "Try re-uploading the document."

            raise HTTPException(status_code=409, detail=error_detail)

        documents[doc_id] = document

    # Primary document for conversation
    primary_document = documents[request.documentId]

    if request.conversationId is None:
        conversation = await doc_repo.create_conversation(document_id=request.documentId)
    else:
        conversation = await doc_repo.get_conversation(request.conversationId)
        if conversation is None:
            raise HTTPException(
                status_code=404, detail="Conversation not found.")
        if conversation.document_id != request.documentId:
            raise HTTPException(
                status_code=400, detail="Conversation does not belong to document.")

    # Fetch conversation history for context preservation (before adding new message)
    conversation_history = await doc_repo.list_messages(conversation.id)

    await doc_repo.add_message(conversation.id, role="user", content=request.message)

    embedding_repo = EmbeddingRepository(session)
    rag_service = RagService(
        settings=settings,
        embedding_service=embedding_service,
        embedding_repo=embedding_repo,
        llm_service=llm_service,
    )

    # Check if this is a multi-document query
    is_multi_doc = request.documentIds is not None and len(document_ids) > 1

    # Measure response time
    start_time = time.time()

    if is_multi_doc:
        # Multi-document query
        document_filenames = {
            doc_id: doc.filename for doc_id, doc in documents.items()}
        result = await rag_service.answer_question_multi(
            document_ids=document_ids,
            document_filenames=document_filenames,
            question=request.message,
        )
    else:
        # Single document query (with conversation history for context)
        result = await rag_service.answer_question(
            document_id=request.documentId,
            question=request.message,
            document_filename=primary_document.filename,
            conversation_history=conversation_history,
        )

    response_time_ms = int((time.time() - start_time) * 1000)

    await doc_repo.add_message(conversation.id, role="assistant", content=result.answer)

    # Record query metric
    try:
        tenant_id = session.info.get("tenant_id")
        if tenant_id:
            metric = QueryMetric(
                tenant_id=tenant_id,
                conversation_id=conversation.id,
                document_id=request.documentId,
                response_time_ms=response_time_ms,
                user_feedback=None,
                query_text=request.message,
                answer_length=len(result.answer),
                created_at=datetime.now(timezone.utc),
            )
            session.add(metric)
            await session.commit()
    except Exception:
        # Don't fail the request if metrics recording fails
        pass

    return QueryResponse(
        conversationId=conversation.id,
        answer=result.answer,
        structuredOutput=result.structuredOutput,
        citations=result.citations,
    )


@router.get("/conversations/{conversationId}", response_model=ConversationHistoryResponse)
async def get_conversation_history(
    conversationId: uuid.UUID,
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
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
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
) -> ConversationsListResponse:
    doc_repo = DocumentRepository(session)
    conversations = await doc_repo.list_conversations(document_id=documentId, limit=limit)

    # Get all document IDs to fetch documents in batch
    document_ids = {c.document_id for c in conversations}
    documents = await doc_repo.list_documents()
    doc_map = {doc.id: doc.filename for doc in documents if doc.id in document_ids}

    return ConversationsListResponse(
        conversations=[
            ConversationSummary(
                id=c.id,
                documentId=c.document_id,
                documentName=doc_map.get(
                    c.document_id, f"Document {str(c.document_id)[:8]}"),
                createdAt=c.created_at.isoformat()
            )
            for c in conversations
        ]
    )


@router.get("/conversations/{conversationId}/export")
async def export_conversation(
    conversationId: uuid.UUID,
    format: str = "json",
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
):
    """
    Export a conversation in the specified format.
    Supported formats: json, txt, markdown
    """
    if format not in {"json", "txt", "markdown"}:
        raise HTTPException(
            status_code=400,
            detail="Invalid format. Supported formats: json, txt, markdown"
        )

    doc_repo = DocumentRepository(session)
    conversation = await doc_repo.get_conversation(conversationId)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    messages = await doc_repo.list_messages(conversationId)

    # Get document name
    document = await doc_repo.get_document(conversation.document_id)
    document_name = document.filename if document else f"Document {str(conversation.document_id)[:8]}"

    filename = f"conversation-{str(conversationId)[:8]}.{format}"

    if format == "json":
        import json
        export_data = {
            "conversation_id": str(conversationId),
            "document_name": document_name,
            "created_at": conversation.created_at.isoformat(),
            "messages": [
                {
                    "role": msg.role,
                    "content": msg.content,
                    "timestamp": msg.created_at.isoformat()
                }
                for msg in messages
            ]
        }
        content = json.dumps(export_data, indent=2, ensure_ascii=False)
        media_type = "application/json"

    elif format == "txt":
        lines = [
            f"Conversation Export",
            f"==================",
            f"Document: {document_name}",
            f"Exported: {datetime.now(timezone.utc).isoformat()}",
            f"",
            "=" * 50,
            ""
        ]
        for msg in messages:
            role_label = "User" if msg.role == "user" else "Assistant"
            lines.append(
                f"[{msg.created_at.strftime('%Y-%m-%d %H:%M:%S')}] {role_label}:")
            lines.append(msg.content)
            lines.append("")
        content = "\n".join(lines)
        media_type = "text/plain; charset=utf-8"

    else:  # markdown
        lines = [
            f"# Conversation Export\n",
            f"**Document:** {document_name}\n",
            f"**Exported:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC\n",
            f"---\n"
        ]
        for msg in messages:
            role_label = "User" if msg.role == "user" else "Assistant"
            role_icon = "👤" if msg.role == "user" else "🤖"
            lines.append(f"### {role_icon} {role_label} \n")
            lines.append(
                f"*[{msg.created_at.strftime('%Y-%m-%d %H:%M:%S')} UTC]*\n")
            lines.append(f"\n{msg.content}\n")
        content = "\n".join(lines)
        media_type = "text/markdown; charset=utf-8"

    from fastapi.responses import StreamingResponse
    from io import BytesIO

    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
            "Cache-Control": "no-cache",
        }
    )


@router.post("/query/{conversation_id}/feedback")
async def submit_feedback(
    conversation_id: uuid.UUID,
    request: FeedbackRequest,
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
):
    """Submit feedback for a query response."""
    from sqlalchemy import select
    from app.models.document import QueryMetric

    # Find the most recent metric for this conversation
    result = await session.execute(
        select(QueryMetric)
        .where(QueryMetric.conversation_id == conversation_id)
        .order_by(QueryMetric.created_at.desc())
        .limit(1)
    )
    metric = result.scalar_one_or_none()

    if metric is None:
        raise HTTPException(
            status_code=404, detail="No query found for this conversation.")

    metric.user_feedback = request.feedback
    await session.commit()

    return {"success": True, "message": f"Feedback '{request.feedback}' recorded."}


@router.get("/metrics/queries", response_model=MetricsResponse)
async def get_query_metrics(
    documentId: uuid.UUID | None = None,
    fromDate: str | None = None,
    toDate: str | None = None,
    limit: int = 50,
    session: AsyncSession = Depends(get_tenant_session),
    _perm=Depends(require_permission("query", "execute")),
) -> MetricsResponse:
    """Get query metrics for analytics."""
    from sqlalchemy import select
    from app.models.document import QueryMetric

    tenant_id = session.info.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=401, detail="Tenant context missing.")

    # Build query
    query = select(QueryMetric).where(QueryMetric.tenant_id == tenant_id)

    if documentId:
        query = query.where(QueryMetric.document_id == documentId)

    if fromDate:
        query = query.where(QueryMetric.created_at >= fromDate)

    if toDate:
        query = query.where(QueryMetric.created_at <= toDate)

    query = query.order_by(QueryMetric.created_at.desc()).limit(limit)

    result = await session.execute(query)
    metrics = result.scalars().all()

    # Calculate summary
    total_queries = len(metrics)
    helpful_count = sum(1 for m in metrics if m.user_feedback == "helpful")
    not_helpful_count = sum(
        1 for m in metrics if m.user_feedback == "not_helpful")
    avg_response_time = (
        sum(m.response_time_ms for m in metrics) / total_queries
        if total_queries > 0 else 0
    )
    helpful_percentage = (
        (helpful_count / (helpful_count + not_helpful_count)) * 100
        if (helpful_count + not_helpful_count) > 0 else None
    )

    return MetricsResponse(
        metrics=[
            QueryMetricItem(
                id=m.id,
                conversation_id=m.conversation_id,
                document_id=m.document_id,
                response_time_ms=m.response_time_ms,
                user_feedback=m.user_feedback,
                query_text=m.query_text,
                answer_length=m.answer_length,
                created_at=m.created_at.isoformat(),
            )
            for m in metrics
        ],
        summary=MetricsSummary(
            avg_response_time_ms=round(avg_response_time, 2),
            total_queries=total_queries,
            helpful_count=helpful_count,
            not_helpful_count=not_helpful_count,
            helpful_percentage=round(
                helpful_percentage, 2) if helpful_percentage else None,
        ),
    )
