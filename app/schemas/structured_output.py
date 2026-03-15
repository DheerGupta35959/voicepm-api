from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class UserStoryBase(BaseModel):
    role: str = Field(..., min_length=1, max_length=500)
    feature: str = Field(..., min_length=1, max_length=1000)
    benefit: str = Field(..., min_length=1, max_length=2000)
    acceptance_criteria: list[str] = Field(default_factory=list)
    priority: Literal["High", "Medium", "Low"] = "Medium"


class UserStoryCreate(UserStoryBase):
    pass


class UserStoryUpdate(BaseModel):
    role: str | None = Field(None, min_length=1, max_length=500)
    feature: str | None = Field(None, min_length=1, max_length=1000)
    benefit: str | None = Field(None, min_length=1, max_length=2000)
    acceptance_criteria: list[str] | None = None
    priority: Literal["High", "Medium", "Low"] | None = None


class UserStoryResponse(UserStoryBase):
    id: uuid.UUID
    document_id: uuid.UUID
    is_edited: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class JiraTaskBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=1000)
    description: str = Field(..., min_length=1, max_length=5000)
    acceptance_criteria: list[str] = Field(default_factory=list)
    estimated_effort: str | None = Field(None, max_length=200)


class JiraTaskCreate(JiraTaskBase):
    pass


class JiraTaskUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=1000)
    description: str | None = Field(None, min_length=1, max_length=5000)
    acceptance_criteria: list[str] | None = None
    estimated_effort: str | None = Field(None, max_length=200)


class JiraTaskResponse(JiraTaskBase):
    id: uuid.UUID
    document_id: uuid.UUID
    is_edited: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class RiskBase(BaseModel):
    description: str = Field(..., min_length=1, max_length=2000)
    severity: Literal["High", "Medium", "Low"] = "Medium"
    category: str = Field(..., min_length=1, max_length=500)
    mitigation: str = Field(..., min_length=1, max_length=3000)


class RiskCreate(RiskBase):
    pass


class RiskUpdate(BaseModel):
    description: str | None = Field(None, min_length=1, max_length=2000)
    severity: Literal["High", "Medium", "Low"] | None = None
    category: str | None = Field(None, min_length=1, max_length=500)
    mitigation: str | None = Field(None, min_length=1, max_length=3000)


class RiskResponse(RiskBase):
    id: uuid.UUID
    document_id: uuid.UUID
    is_edited: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class StructuredOutputsResponse(BaseModel):
    user_stories: list[UserStoryResponse]
    jira_tasks: list[JiraTaskResponse]
    risks: list[RiskResponse]


class RegenerateRequest(BaseModel):
    documentId: str


class RegenerateResponse(BaseModel):
    message: str
    count: int
    type: str
