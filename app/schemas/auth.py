from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TenantCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class TenantResponse(BaseModel):
    id: uuid.UUID
    name: str
    createdAt: datetime = Field(alias="created_at")
    updatedAt: datetime = Field(alias="updated_at")

    model_config = {"populate_by_name": True}


class RegisterWithTenantRequest(BaseModel):
    tenant_name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=200)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class RefreshRequest(BaseModel):
    refreshToken: str = Field(min_length=1)


class ChangePasswordRequest(BaseModel):
    currentPassword: str = Field(min_length=1)
    newPassword: str = Field(min_length=8, max_length=200)


class ChangePasswordResponse(BaseModel):
    message: str


class UserSettingsUpdateRequest(BaseModel):
    language: str | None = Field(default=None, min_length=2, max_length=10)
    notifications_email: bool | None = None
    notifications_voice: bool | None = None


class UserSettingsResponse(BaseModel):
    email: str
    language: str
    notifications_email: bool
    notifications_voice: bool


class AppConfigUpdateRequest(BaseModel):
    stt_provider: str | None = None
    tts_provider: str | None = None
    chunk_size: int | None = Field(default=None, ge=100, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    rag_top_k: int | None = Field(default=None, ge=1, le=20)


class AppConfigResponse(BaseModel):
    stt_provider: str
    tts_provider: str
    chunk_size: int
    chunk_overlap: int
    rag_top_k: int


class TokenPairResponse(BaseModel):
    accessToken: str
    refreshToken: str
    tokenType: Literal["bearer"] = "bearer"


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    isActive: bool = Field(alias="is_active")
    onboardingCompleted: bool = Field(alias="onboarding_completed")
    createdAt: datetime = Field(alias="created_at")
    updatedAt: datetime = Field(alias="updated_at")

    model_config = {"populate_by_name": True}


class AuthResponse(BaseModel):
    user: UserResponse
    tokens: TokenPairResponse
    tenantId: uuid.UUID


class OnboardingCompleteResponse(BaseModel):
    message: str
    onboardingCompleted: bool
