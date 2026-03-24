from __future__ import annotations
from app.core.celery_config import configure_celery

import json
import logging
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from celery import Celery
from openai import OpenAI
import redis
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_sync_engine
from app.models.document import Document, DocumentChunk, JiraTask, Risk, UserStory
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
        _get_redis().publish(
            f"voicepm:tenant:{document.tenant_id}:documents", json.dumps(payload))
    except Exception:
        pass


celery_app = Celery(
    "voicepm",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

# Apply production-ready Celery configuration
configure_celery(celery_app)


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


def _safe_json_loads(content: str) -> dict[str, Any]:
    try:
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            return parsed
        return {"value": parsed}
    except Exception:
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                parsed = json.loads(content[start: end + 1])
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return {}


def _coerce_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        v = value.strip()
        return [v] if v else []
    return [str(value).strip()] if str(value).strip() else []


def _coerce_priority(value: Any, default: str = "Medium") -> str:
    if value is None:
        return default
    raw = str(value).strip()
    if not raw:
        return default
    norm = raw.lower()
    if norm in {"high", "h"}:
        return "High"
    if norm in {"medium", "med", "m"}:
        return "Medium"
    if norm in {"low", "l"}:
        return "Low"
    if raw in {"HIGH", "MEDIUM", "LOW"}:
        return raw.capitalize()
    return default


def _build_structured_outputs_prompt(document_text: str, document_filename: str) -> str:
    return (
        "You are an AI product assistant specialized in requirements analysis.\n\n"
        "Given the following product document, generate comprehensive structured outputs.\n\n"
        "Return a single JSON object with this exact shape:\n"
        "{\n"
        '  "user_stories": [\n'
        "    {\n"
        '      "role": "string (e.g., admin, end user, customer)",\n'
        '      "feature": "string (specific functionality)",\n'
        '      "benefit": "string (value delivered)",\n'
        '      "acceptance_criteria": ["string (testable condition 1)", "string (testable condition 2)", "string (testable condition 3)"],\n'
        '      "priority": "High|Medium|Low"\n'
        "    }\n"
        "  ],\n"
        '  "jira_tasks": [\n'
        "    {\n"
        '      "title": "string (action-oriented, e.g., Implement X)",\n'
        '      "description": "string (detailed technical description)",\n'
        '      "acceptance_criteria": ["string (testable condition 1)", "string (testable condition 2)", "string (testable condition 3)"],\n'
        '      "estimated_effort": "string (e.g., 3 story points, 2 days, Medium)"\n'
        "    }\n"
        "  ],\n"
        '  "risks": [\n'
        "    {\n"
        '      "description": "string",\n'
        '      "severity": "High|Medium|Low",\n'
        '      "category": "string (e.g., Technical, Business, Operational)",\n'
        '      "mitigation": "string (specific mitigation strategy)"\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"IMPORTANT CONSTRAINTS:\n"
        f"- CRITICAL: Every user story MUST have 2-5 acceptance_criteria items. Do NOT return empty arrays.\n"
        f"- CRITICAL: Every jira task MUST have 2-5 acceptance_criteria items. Do NOT return empty arrays.\n"
        f"- CRITICAL: Every jira task MUST include an estimated_effort value (e.g., \"3 points\", \"2 days\").\n"
        f"- Up to {settings.structured_outputs_max_items} items per list.\n"
        f"- No markdown formatting.\n"
        f"- acceptance_criteria must be concrete, testable conditions (not vague descriptions).\n\n"
        f"Example acceptance criteria format:\n"
        f'  "acceptance_criteria": ["User can login with email and password", "Session persists for 30 days", "Logout clears session"]\n\n'
        f"Document filename: {document_filename}\n\n"
        f"Document:\n{document_text}\n"
    )


@celery_app.task(
    name="voicepm.process_document",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,  # Max 10 minutes between retries
    retry_jitter=True,  # Add random jitter to prevent thundering herd
)
def process_document(self, document_id: str, file_path: str) -> None:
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
            celery_app.send_task("voicepm.process_document", args=[
                                 document_id, file_path], countdown=30)
        except Exception:
            pass
        return

    session = _open_session()
    try:
        if not path.exists():
            document = session.execute(select(Document).where(
                Document.id == doc_id)).scalar_one_or_none()
            if document is None:
                logger.warning("Document missing document_id=%s", document_id)
                return
            document.status = "failed"
            document.error_message = f"Uploaded file missing on server: {path}"
            session.commit()
            _publish_document_update(document)
            return

        document = session.execute(select(Document).where(
            Document.id == doc_id)).scalar_one_or_none()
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

        # Validate document quality (soft validation - warnings only)
        validation_result = processor.validate_document(text, path)
        for warning in validation_result.warnings:
            logger.warning(
                "Document quality warning document_id=%s: %s", document_id, warning)

        # If validation fails completely, mark as failed
        if not validation_result.is_valid:
            document.status = "failed"
            document.progress = 5
            document.error_message = f"Document validation failed: {validation_result.warnings[0] if validation_result.warnings else 'Quality below threshold'}"
            session.commit()
            _publish_document_update(document)
            logger.warning("Document validation failed document_id=%s score=%.2f",
                           document_id, validation_result.quality_score)
            return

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
            logger.warning(
                "No text extracted document_id=%s file=%s", document_id, file_path)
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
            batch = chunks[i: i + batch_size]
            response = client.embeddings.create(
                model=settings.openai_embedding_model, input=batch)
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
            delete(DocumentChunk).where(DocumentChunk.document_id ==
                                        doc_id, DocumentChunk.tenant_id == document.tenant_id)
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

        if settings.generate_structured_outputs_on_process:
            existing_story = session.execute(
                select(UserStory.id).where(UserStory.document_id == doc_id,
                                           UserStory.tenant_id == document.tenant_id).limit(1)
            ).scalar_one_or_none()
            existing_task = session.execute(
                select(JiraTask.id).where(JiraTask.document_id == doc_id,
                                          JiraTask.tenant_id == document.tenant_id).limit(1)
            ).scalar_one_or_none()
            existing_risk = session.execute(
                select(Risk.id).where(Risk.document_id == doc_id,
                                      Risk.tenant_id == document.tenant_id).limit(1)
            ).scalar_one_or_none()

            if existing_story is None and existing_task is None and existing_risk is None:
                try:
                    snippet = (text or "")[
                        : settings.structured_outputs_max_input_chars]
                    prompt = _build_structured_outputs_prompt(
                        snippet, document.filename)
                    completion = client.chat.completions.create(
                        model=settings.openai_chat_model,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system",
                                "content": "You are an AI product assistant."},
                            {"role": "user", "content": prompt},
                        ],
                    )
                    content = completion.choices[0].message.content or "{}"
                    payload = _safe_json_loads(content)

                    user_stories = payload.get("user_stories") if isinstance(
                        payload, dict) else None
                    jira_tasks = payload.get("jira_tasks") if isinstance(
                        payload, dict) else None
                    risks = payload.get("risks") if isinstance(
                        payload, dict) else None

                    created = {"user_stories": 0, "jira_tasks": 0, "risks": 0}

                    if isinstance(user_stories, list):
                        for raw in user_stories[: settings.structured_outputs_max_items]:
                            if not isinstance(raw, dict):
                                continue
                            role = str(raw.get("role") or "").strip()
                            feature = str(raw.get("feature") or "").strip()
                            benefit = str(raw.get("benefit") or "").strip()
                            if not role or not feature or not benefit:
                                continue
                            session.add(
                                UserStory(
                                    tenant_id=document.tenant_id,
                                    document_id=doc_id,
                                    role=role,
                                    feature=feature,
                                    benefit=benefit,
                                    acceptance_criteria=_coerce_str_list(
                                        raw.get("acceptance_criteria")),
                                    priority=_coerce_priority(
                                        raw.get("priority")),
                                )
                            )
                            created["user_stories"] += 1

                    if isinstance(jira_tasks, list):
                        for raw in jira_tasks[: settings.structured_outputs_max_items]:
                            if not isinstance(raw, dict):
                                continue
                            title = str(raw.get("title") or "").strip()
                            description = str(
                                raw.get("description") or "").strip()
                            if not title or not description:
                                continue
                            estimated_effort = raw.get("estimated_effort")
                            estimated_effort_str = str(estimated_effort).strip(
                            ) if estimated_effort is not None else None
                            session.add(
                                JiraTask(
                                    tenant_id=document.tenant_id,
                                    document_id=doc_id,
                                    title=title,
                                    description=description,
                                    acceptance_criteria=_coerce_str_list(
                                        raw.get("acceptance_criteria")),
                                    estimated_effort=estimated_effort_str or None,
                                )
                            )
                            created["jira_tasks"] += 1

                    if isinstance(risks, list):
                        for raw in risks[: settings.structured_outputs_max_items]:
                            if not isinstance(raw, dict):
                                continue
                            description = str(
                                raw.get("description") or "").strip()
                            mitigation = str(
                                raw.get("mitigation") or "").strip()
                            category = str(raw.get("category")
                                           or "").strip() or "General"
                            if not description or not mitigation:
                                continue
                            session.add(
                                Risk(
                                    tenant_id=document.tenant_id,
                                    document_id=doc_id,
                                    description=description,
                                    severity=_coerce_priority(
                                        raw.get("severity")),
                                    category=category,
                                    mitigation=mitigation,
                                )
                            )
                            created["risks"] += 1

                    if sum(created.values()) > 0:
                        session.commit()
                        logger.info(
                            "Generated structured outputs document_id=%s user_stories=%s jira_tasks=%s risks=%s",
                            document_id,
                            created["user_stories"],
                            created["jira_tasks"],
                            created["risks"],
                        )
                except Exception:
                    session.rollback()
                    logger.exception(
                        "Structured output generation failed document_id=%s", document_id)

        document.status = "completed"
        document.progress = 100
        document.error_message = None
        session.commit()
        _publish_document_update(document)
        logger.info("Processed document_id=%s chunks=%s",
                    document_id, len(chunks))
    except Exception as e:
        try:
            document = session.execute(select(Document).where(
                Document.id == doc_id)).scalar_one_or_none()
            if document is not None and document.status != "completed":
                document.status = "failed"
                document.error_message = str(e)
                session.commit()
                _publish_document_update(document)
        except Exception:
            pass

        # Send to DLQ if max retries exceeded
        if self.request.retries >= self.max_retries:
            from app.core.celery_config import send_to_dlq
            send_to_dlq(
                redis_client=_get_redis(),
                task_name=self.name,
                task_id=self.request.id,
                args=(document_id, file_path),
                kwargs={},
                error=str(e),
                retry_count=self.request.retries,
            )

        # Re-raise to trigger retry
        raise self.retry(exc=e)
    finally:
        try:
            current = _get_redis().get(lock_key)
            if current == lock_value:
                _get_redis().delete(lock_key)
        except Exception:
            pass
        session.close()
