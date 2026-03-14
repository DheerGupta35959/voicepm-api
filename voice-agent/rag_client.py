from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel, Field


class RagQueryRequest(BaseModel):
    documentId: str
    message: str = Field(min_length=1, max_length=8000)
    conversationId: str | None = None


class RagQueryResponse(BaseModel):
    conversationId: str
    answer: str
    structuredOutput: dict[str, Any] | None = None


class RagClient:
    def __init__(
        self,
        *,
        backend_url: str,
        connect_timeout_seconds: float,
        timeout_seconds: float,
    ) -> None:
        self._backend_url = backend_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds, connect=connect_timeout_seconds)

    async def query(
        self,
        *,
        document_id: str,
        message: str,
        conversation_id: str | None,
    ) -> RagQueryResponse:
        payload = RagQueryRequest(documentId=document_id, message=message, conversationId=conversation_id).model_dump()
        async with httpx.AsyncClient(base_url=self._backend_url, timeout=self._timeout) as client:
            resp = await client.post("/api/query", json=payload)
            resp.raise_for_status()
            return RagQueryResponse.model_validate(resp.json())
