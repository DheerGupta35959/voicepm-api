from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.celery_config import get_dlq_items, remove_from_dlq
from app.core.rbac import require_permission
from app.core.redis import get_redis_client
from app.workers.tasks import celery_app, process_document

router = APIRouter(prefix="/api/admin", tags=["admin"])


class DLQItemResponse(BaseModel):
    task_name: str
    task_id: str
    args: list[Any]
    kwargs: dict[str, Any]
    error: str
    failed_at: str
    retry_count: int


class DLQListResponse(BaseModel):
    items: list[DLQItemResponse]
    total: int


class RetryResponse(BaseModel):
    success: bool
    message: str
    new_task_id: str | None = None


@router.get("/dlq", response_model=DLQListResponse)
async def list_dlq_items(
    task_name: str | None = None,
    limit: int = 100,
    _perm=Depends(require_permission("documents", "read")),
) -> DLQListResponse:
    """
    List items in the Dead Letter Queue.

    Args:
        task_name: Optional filter by task name
        limit: Maximum number of items to return

    Returns:
        List of failed task entries
    """
    redis_client = get_redis_client()
    items = get_dlq_items(redis_client, task_name=task_name, limit=limit)

    return DLQListResponse(
        items=[DLQItemResponse(**item) for item in items],
        total=len(items),
    )


@router.post("/dlq/{task_id}/retry", response_model=RetryResponse)
async def retry_dlq_item(
    task_id: str,
    _perm=Depends(require_permission("documents", "write")),
) -> RetryResponse:
    """
    Retry a failed task from the DLQ.

    Args:
        task_id: The ID of the failed task to retry

    Returns:
        Result of the retry attempt
    """
    redis_client = get_redis_client()

    # Find the task in DLQ
    items = get_dlq_items(redis_client, limit=1000)
    target_item = None

    for item in items:
        if item.get("task_id") == task_id:
            target_item = item
            break

    if target_item is None:
        raise HTTPException(status_code=404, detail="Task not found in DLQ")

    task_name = target_item.get("task_name")
    args = target_item.get("args", [])
    kwargs = target_item.get("kwargs", {})

    try:
        # Re-queue the task
        if task_name == "voicepm.process_document":
            # For document processing, we need to verify the document exists first
            document_id = args[0] if args else None
            file_path = args[1] if len(args) > 1 else None

            if not document_id or not file_path:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid task arguments"
                )

            # Reset document status to pending
            from sqlalchemy import select
            from app.core.database import get_sync_engine
            from app.models.document import Document
            from sqlalchemy.orm import Session

            engine = get_sync_engine()
            with Session(engine) as session:
                doc_uuid = uuid.UUID(document_id)
                document = session.execute(
                    select(Document).where(Document.id == doc_uuid)
                ).scalar_one_or_none()

                if document is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Document not found"
                    )

                # Reset status to trigger reprocessing
                document.status = "processing"
                document.progress = 0
                document.error_message = None
                session.commit()

            # Send new task
            result = process_document.delay(document_id, file_path)

            # Remove from DLQ
            remove_from_dlq(redis_client, task_id, task_name)

            return RetryResponse(
                success=True,
                message="Document processing task re-queued successfully",
                new_task_id=result.id,
            )
        else:
            # Generic task retry for other task types
            result = celery_app.send_task(task_name, args=args, kwargs=kwargs)

            # Remove from DLQ
            remove_from_dlq(redis_client, task_id, task_name)

            return RetryResponse(
                success=True,
                message=f"Task {task_name} re-queued successfully",
                new_task_id=result.id,
            )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retry task: {str(e)}"
        )


@router.delete("/dlq/{task_id}", response_model=RetryResponse)
async def delete_dlq_item(
    task_id: str,
    _perm=Depends(require_permission("documents", "delete")),
) -> RetryResponse:
    """
    Remove a task from the DLQ without retrying.

    Args:
        task_id: The ID of the failed task to remove

    Returns:
        Result of the removal
    """
    redis_client = get_redis_client()

    # Find the task to get its name
    items = get_dlq_items(redis_client, limit=1000)
    target_item = None

    for item in items:
        if item.get("task_id") == task_id:
            target_item = item
            break

    if target_item is None:
        raise HTTPException(status_code=404, detail="Task not found in DLQ")

    task_name = target_item.get("task_name")
    removed = remove_from_dlq(redis_client, task_id, task_name)

    if removed:
        return RetryResponse(
            success=True,
            message="Task removed from DLQ",
            new_task_id=None,
        )
    else:
        raise HTTPException(
            status_code=500,
            detail="Failed to remove task from DLQ"
        )
