from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from celery import Celery
from celery.signals import task_failure, task_retry, task_success

logger = logging.getLogger("voicepm.celery")


def configure_celery(app: Celery) -> None:
    """Configure Celery with production-ready settings."""
    app.conf.update(
        # Task execution settings
        task_time_limit=3600,  # 1 hour hard limit
        task_soft_time_limit=3300,  # 55 min soft limit

        # Retry configuration
        task_default_retry_delay=60,  # 1 minute initial delay
        task_max_retries=3,

        # Result backend settings
        result_expires=86400,  # 24 hours
        result_extended=True,

        # Worker settings
        worker_prefetch_multiplier=1,
        worker_max_tasks_per_child=1000,  # Restart worker after 1000 tasks

        # Broker settings
        broker_transport_options={
            'visibility_timeout': 43200,  # 12 hours
            'queue_order_strategy': 'priority',
        },

        # Task serialization
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_track_started=True,
        broker_connection_retry_on_startup=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
    )


@task_failure.connect
def handle_task_failure(
    sender: Any,
    task_id: str,
    exception: Exception,
    args: tuple,
    kwargs: dict,
    traceback: Any,
    einfo: Any,
    **kw: Any,
) -> None:
    """Handle task failure events."""
    logger.error(
        f"Task {sender.name}[{task_id}] failed: {exception}",
        extra={
            "task_id": task_id,
            "task_name": sender.name,
            "exception": str(exception),
            "args": str(args),
            "kwargs": str(kwargs),
        }
    )
    # TODO: Send alert notification (e.g., to Slack, PagerDuty)


@task_success.connect
def handle_task_success(sender: Any, result: Any, **kw: Any) -> None:
    """Handle task success events."""
    logger.info(f"Task {sender.name} completed successfully")


@task_retry.connect
def handle_task_retry(
    sender: Any,
    request: Any,
    reason: Exception,
    einfo: Any,
    **kw: Any,
) -> None:
    """Handle task retry events."""
    logger.warning(
        f"Task {sender.name}[{request.id}] retrying (attempt {request.retries}): {reason}"
    )


def send_to_dlq(
    redis_client: Any,
    task_name: str,
    task_id: str,
    args: tuple,
    kwargs: dict,
    error: str,
    retry_count: int,
) -> None:
    """
    Send failed task to Dead Letter Queue.

    Args:
        redis_client: Redis client instance
        task_name: Name of the failed task
        task_id: ID of the failed task
        args: Task positional arguments
        kwargs: Task keyword arguments
        error: Error message
        retry_count: Number of retry attempts
    """
    dlq_entry = {
        "task_name": task_name,
        "task_id": task_id,
        "args": list(args) if args else [],
        "kwargs": dict(kwargs) if kwargs else {},
        "error": error,
        "failed_at": datetime.utcnow().isoformat(),
        "retry_count": retry_count,
    }

    # Use separate DLQ keys per task type
    dlq_key = f"voicepm:dlq:{task_name.replace('.', ':')}"
    redis_client.lpush(dlq_key, json.dumps(dlq_entry))

    # Also add to general DLQ for monitoring
    redis_client.lpush("voicepm:dlq:all", json.dumps(dlq_entry))

    logger.error(
        f"Task {task_name}[{task_id}] moved to DLQ after {retry_count} retries",
        extra={"dlq_key": dlq_key, "dlq_entry": dlq_entry}
    )


def get_dlq_items(redis_client: Any, task_name: str | None = None, limit: int = 100) -> list[dict]:
    """
    Get items from Dead Letter Queue.

    Args:
        redis_client: Redis client instance
        task_name: Optional task name to filter by
        limit: Maximum number of items to return

    Returns:
        List of DLQ entries
    """
    if task_name:
        dlq_key = f"voicepm:dlq:{task_name.replace('.', ':')}"
    else:
        dlq_key = "voicepm:dlq:all"

    items = redis_client.lrange(dlq_key, 0, limit - 1)
    return [json.loads(item) for item in items if item]


def remove_from_dlq(
    redis_client: Any,
    task_id: str,
    task_name: str | None = None,
) -> bool:
    """
    Remove a specific task from DLQ.

    Args:
        redis_client: Redis client instance
        task_id: Task ID to remove
        task_name: Optional task name to narrow search

    Returns:
        True if item was found and removed, False otherwise
    """
    keys_to_check = []
    if task_name:
        keys_to_check.append(f"voicepm:dlq:{task_name.replace('.', ':')}")
    keys_to_check.append("voicepm:dlq:all")

    for dlq_key in keys_to_check:
        items = redis_client.lrange(dlq_key, 0, -1)
        for item in items:
            try:
                entry = json.loads(item)
                if entry.get("task_id") == task_id:
                    redis_client.lrem(dlq_key, 0, item)
                    return True
            except json.JSONDecodeError:
                continue

    return False
