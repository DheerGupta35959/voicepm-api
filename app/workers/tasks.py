from __future__ import annotations

import json
import logging
import os
import time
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
_LOCK_TTL_SECONDS = 300
_WORKER_PING_TTL_SECONDS = 5.0
_last_worker_ping_at: float = 0.0
_last_worker_ping_ok: bool = False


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
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 3600},
)


def celery_worker_available() -> bool:
    global _last_worker_ping_at, _last_worker_ping_ok
    if os.environ.get("PYTEST_CURRENT_TEST") is not None:
        return True
    if settings.environment != "development":
        return True

    now = time.monotonic()
    if now - _last_worker_ping_at < _WORKER_PING_TTL_SECONDS:
        return _last_worker_ping_ok

    ok = False
    try:
        inspect = celery_app.control.inspect(timeout=0.5)
        res = inspect.ping() or {}
        ok = bool(res)
    except Exception:
        ok = False

    _last_worker_ping_at = now
    _last_worker_ping_ok = ok
    return ok


def _open_session() -> Session:
    engine = get_sync_engine()
    return sessionmaker(engine, expire_on_commit=False)()


@celery_app.task(name="voicepm.process_document")
def process_document(document_id: str, file_path: str) -> None:
    doc_id = uuid.UUID(document_id)
    path = Path(file_path)
    lock_key = f"voicepm:document:{document_id}:lock"
    lock_value = str(uuid.uuid4())
    try:
        acquired = _get_redis().set(lock_key, lock_value, nx=True, ex=_LOCK_TTL_SECONDS)
    except Exception:
        acquired = True
    if not acquired:
        try:
            celery_app.send_task("voicepm.process_document", args=[document_id, file_path], countdown=30)
        except Exception:
            pass
        return

    session = _open_session()
    try:
        if not path.exists():
            document = session.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
            if document is None:
                logger.warning("Document missing document_id=%s", document_id)
                return
            document.status = "failed"
            document.error_message = f"Uploaded file missing on server: {path}"
            session.commit()
            _publish_document_update(document)
            return

        document = session.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
        if document is None:
            logger.warning("Document missing document_id=%s", document_id)
            return
        if document.status == "completed":
            return

        document.status = "processing"
        document.progress = 0
        document.error_message = None
        session.commit()
        _publish_document_update(document)
        try:
            _get_redis().expire(lock_key, _LOCK_TTL_SECONDS)
        except Exception:
            pass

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
        try:
            _get_redis().expire(lock_key, _LOCK_TTL_SECONDS)
        except Exception:
            pass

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
        try:
            _get_redis().expire(lock_key, _LOCK_TTL_SECONDS)
        except Exception:
            pass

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
            try:
                _get_redis().expire(lock_key, _LOCK_TTL_SECONDS)
            except Exception:
                pass

        document.progress = max(document.progress, 90)
        session.commit()
        _publish_document_update(document)
        try:
            _get_redis().expire(lock_key, _LOCK_TTL_SECONDS)
        except Exception:
            pass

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
        try:
            current = _get_redis().get(lock_key)
            if current == lock_value:
                _get_redis().delete(lock_key)
        except Exception:
            pass
        session.close()
