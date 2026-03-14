from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    documentId: uuid.UUID
    message: str = Field(min_length=1, max_length=8000)
    conversationId: uuid.UUID | None = None
