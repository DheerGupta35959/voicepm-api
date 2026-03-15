from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path

from celery import Celery
from openai import OpenAI
import redis
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_sync_engine
from app.models.document import Document, DocumentChunk
from app.services.document_processor import DocumentProcessor


logger = logging.getLogger("voicepm.worker")

settings = get_settings()

_redis_client: redis.Redis | None = None


def _get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    _redis_client = redis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


def _publish_document_update(document: Document) -> None:
    try:
        updated_at = document.updated_at
        if isinstance(updated_at, datetime):
            updated_at_str = updated_at.isoformat()
        else:
            updated_at_str = None
        payload = {
            "id": str(document.id),
            "status": document.status,
            "progress": int(document.progress or 0),
            "error_message": document.error_message,
            "updated_at": updated_at_str,
        }
        _get_redis().publish(f"voicepm:tenant:{document.tenant_id}:documents", json.dumps(payload))
    except Exception:
        pass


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

    session = _open_session()
    try:
        document = session.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
        if document is None:
            logger.warning("Document missing document_id=%s", document_id)
            return

        document.status = "processing"
        document.progress = 0
        document.error_message = None
        session.commit()
        _publish_document_update(document)

        processor = DocumentProcessor(settings)
        try:
            text = processor.extract_text(path)
        except Exception as e:
            document.status = "failed"
            document.progress = document.progress or 0
            document.error_message = str(e)
            session.commit()
            _publish_document_update(document)
            raise

        document.progress = 5
        session.commit()
        _publish_document_update(document)

        chunks = processor.chunk_text(text)
        if not chunks:
            document.status = "failed"
            document.progress = 5
            document.error_message = "No text extracted from document."
            session.commit()
            _publish_document_update(document)
            logger.warning("No text extracted document_id=%s file=%s", document_id, file_path)
            return

        document.progress = 10
        session.commit()
        _publish_document_update(document)

        client = OpenAI(**settings.to_openai_kwargs())

        embeddings: list[list[float]] = []
        batch_size = 64
        total = len(chunks)
        for i in range(0, total, batch_size):
            batch = chunks[i : i + batch_size]
            response = client.embeddings.create(model=settings.openai_embedding_model, input=batch)
            embeddings.extend([item.embedding for item in response.data])
            done = min(i + batch_size, total)
            document.progress = 10 + int((done / total) * 80)
            session.commit()
            _publish_document_update(document)

        document.progress = max(document.progress, 90)
        session.commit()
        _publish_document_update(document)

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
        document.status = "completed"
        document.progress = 100
        document.error_message = None
        session.commit()
        _publish_document_update(document)
        logger.info("Processed document_id=%s chunks=%s", document_id, len(chunks))
    except Exception as e:
        try:
            document = session.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
            if document is not None and document.status != "completed":
                document.status = "failed"
                document.error_message = str(e)
                session.commit()
                _publish_document_update(document)
        except Exception:
            pass
        raise
    finally:
        session.close()
