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
