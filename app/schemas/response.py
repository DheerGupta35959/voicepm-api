from __future__ import annotations

import uuid
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class TaskItem(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str] | None = None
    estimated_effort: str | None = None


class UserStoryItem(BaseModel):
    title: str
    story: str
    role: str | None = None
    acceptance_criteria: list[str] | None = None
    priority: str | None = None


class RiskItem(BaseModel):
    risk: str
    impact: str
    severity: str | None = None
    category: str | None = None


class TasksOutput(BaseModel):
    type: Literal["tasks"] = "tasks"
    items: list[TaskItem]


class UserStoriesOutput(BaseModel):
    type: Literal["user_stories"] = "user_stories"
    items: list[UserStoryItem]


class RisksOutput(BaseModel):
    type: Literal["risks"] = "risks"
    items: list[RiskItem]


StructuredOutput = Annotated[Union[TasksOutput,
                                   UserStoriesOutput, RisksOutput], Field(discriminator="type")]


class Citation(BaseModel):
    content: str
    chunk_index: int
    document_name: str
    score: float


class QueryResponse(BaseModel):
    conversationId: uuid.UUID
    answer: str
    structuredOutput: StructuredOutput | None = None
    citations: list[Citation] | None = None


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ConversationHistoryResponse(BaseModel):
    messages: list[ConversationMessage]


class ConversationSummary(BaseModel):
    id: uuid.UUID
    documentId: uuid.UUID
    documentName: str
    createdAt: str


class ConversationsListResponse(BaseModel):
    conversations: list[ConversationSummary]


class FeedbackRequest(BaseModel):
    feedback: Literal["helpful", "not_helpful"]


class QueryMetricItem(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    document_id: uuid.UUID
    response_time_ms: int
    user_feedback: str | None
    query_text: str
    answer_length: int
    created_at: str


class MetricsSummary(BaseModel):
    avg_response_time_ms: float
    total_queries: int
    helpful_count: int
    not_helpful_count: int
    helpful_percentage: float | None


class MetricsResponse(BaseModel):
    metrics: list[QueryMetricItem]
    summary: MetricsSummary


class LlmRagResult(BaseModel):
    answer: str
    structuredOutput: StructuredOutput | None = None
    citations: list[Citation] | None = None


class ConversationExportRequest(BaseModel):
    format: Literal["json", "txt", "markdown"]
