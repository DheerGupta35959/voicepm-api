from __future__ import annotations

from collections.abc import AsyncIterator

import redis.asyncio as redis

from app.core.config import get_settings


_redis_client: redis.Redis | None = None


def get_redis_client() -> redis.Redis:
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    settings = get_settings()
    _redis_client = redis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


async def get_redis() -> AsyncIterator[redis.Redis]:
    client = get_redis_client()
    try:
        yield client
    finally:
        pass
