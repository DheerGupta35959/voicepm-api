from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class UploadResponse(BaseModel):
    documentId: uuid.UUID
    status: Literal["pending", "processing", "completed", "failed"]
    progress: int


class DocumentListItem(BaseModel):
    id: uuid.UUID
    filename: str
    status: Literal["pending", "processing", "completed", "failed"]
    progress: int
    errorMessage: str | None = Field(default=None, alias="error_message")
    createdAt: datetime = Field(alias="created_at")
    updatedAt: datetime = Field(alias="updated_at")

    model_config = {"populate_by_name": True}


class DocumentDeleteResponse(BaseModel):
    message: str
    documentId: uuid.UUID
