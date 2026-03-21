from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class DocumentNoteBase(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000)
    page_reference: int | None = Field(None, ge=1)


class DocumentNoteCreate(DocumentNoteBase):
    pass


class DocumentNoteUpdate(BaseModel):
    content: str | None = Field(None, min_length=1, max_length=5000)
    page_reference: int | None = Field(None, ge=1)


class DocumentNoteResponse(DocumentNoteBase):
    id: uuid.UUID
    document_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DocumentNoteListResponse(BaseModel):
    notes: list[DocumentNoteResponse]
    total: int
