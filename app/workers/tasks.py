from __future__ import annotations

import logging
import uuid
from pathlib import Path

from celery import Celery
from openai import OpenAI
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_sync_engine
from app.models.document import Document, DocumentChunk
from app.services.document_processor import DocumentProcessor


logger = logging.getLogger("voicepm.worker")

settings = get_settings()

celery_app = Celery(
    "voicepm",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    broker_connection_retry_on_startup=True,
)


def _open_session() -> Session:
    engine = get_sync_engine()
    return sessionmaker(engine, expire_on_commit=False)()


@celery_app.task(name="voicepm.process_document")
def process_document(document_id: str, file_path: str) -> None:
    doc_id = uuid.UUID(document_id)
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(str(path))

    processor = DocumentProcessor(settings)
    text = processor.extract_text(path)
    chunks = processor.chunk_text(text)
    if not chunks:
        logger.warning("No text extracted document_id=%s file=%s", document_id, file_path)
        return

    client = OpenAI(**settings.to_openai_kwargs())

    embeddings: list[list[float]] = []
    batch_size = 64
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]
        response = client.embeddings.create(model=settings.openai_embedding_model, input=batch)
        embeddings.extend([item.embedding for item in response.data])

    session = _open_session()
    try:
        document = session.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
        if document is None:
            logger.warning("Document missing document_id=%s", document_id)
            return

        session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == doc_id, DocumentChunk.tenant_id == document.tenant_id)
        )
        for idx, (content, embedding) in enumerate(zip(chunks, embeddings, strict=True)):
            session.add(
                DocumentChunk(
                    tenant_id=document.tenant_id,
                    document_id=doc_id,
                    chunk_index=idx,
                    content=content,
                    embedding=embedding,
                )
            )
        session.commit()
        logger.info("Processed document_id=%s chunks=%s", document_id, len(chunks))
    finally:
        session.close()
