from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class UploadResponse(BaseModel):
    documentId: uuid.UUID
    status: Literal["processing"] = "processing"


class DocumentListItem(BaseModel):
    id: uuid.UUID
    filename: str
    createdAt: datetime = Field(alias="created_at")

    model_config = {"populate_by_name": True}
