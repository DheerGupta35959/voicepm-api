from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class PermissionResponse(BaseModel):
    id: uuid.UUID
    name: str


class RoleResponse(BaseModel):
    id: uuid.UUID
    name: str


class RoleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class RolePermissionsUpdateRequest(BaseModel):
    permissions: list[str] = Field(default_factory=list)


class UserListItem(BaseModel):
    id: uuid.UUID
    email: str
    isActive: bool = Field(alias="is_active")
    createdAt: datetime = Field(alias="created_at")
    updatedAt: datetime = Field(alias="updated_at")

    model_config = {"populate_by_name": True}


class UserRolesUpdateRequest(BaseModel):
    roleIds: list[uuid.UUID] = Field(default_factory=list)


class UserCreateRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=8, max_length=255)
    isActive: bool = Field(default=True, alias="is_active")
    roleIds: list[uuid.UUID] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class UserUpdateRequest(BaseModel):
    email: str | None = Field(default=None, min_length=1, max_length=320)
    isActive: bool | None = Field(default=None, alias="is_active")
    roleIds: list[uuid.UUID] | None = Field(default=None)

    model_config = {"populate_by_name": True}


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    role_names: list[str] = Field(default_factory=list)
