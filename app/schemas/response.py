from __future__ import annotations

import uuid
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class TaskItem(BaseModel):
    title: str
    description: str


class UserStoryItem(BaseModel):
    title: str
    story: str


class RiskItem(BaseModel):
    risk: str
    impact: str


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


class QueryResponse(BaseModel):
    conversationId: uuid.UUID
    answer: str
    structuredOutput: StructuredOutput | None = None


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
