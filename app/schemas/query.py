from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    documentId: uuid.UUID  # Primary document for backward compatibility
    documentIds: list[uuid.UUID] | None = Field(
        default=None,
        description="Optional list of additional document IDs for multi-document queries.",
    )
    message: str = Field(min_length=1, max_length=8000)
    conversationId: uuid.UUID | None = None
