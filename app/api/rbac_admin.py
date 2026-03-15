from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_permission, seed_global_permissions
from app.core.tenancy import get_tenant_session, require_tenant_id
from app.models.identity import Permission, Role, RolePermission, User, UserRole
from app.schemas.rbac import (
    PermissionResponse,
    RoleCreateRequest,
    RolePermissionsUpdateRequest,
    RoleResponse,
    UserListItem,
    UserRolesUpdateRequest,
)


router = APIRouter(prefix="/rbac", tags=["rbac"])


@router.get("/permissions", response_model=list[PermissionResponse])
async def list_permissions(
    _perm=Depends(require_permission("rbac", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[PermissionResponse]:
    await seed_global_permissions(session)
    result = await session.execute(select(Permission).order_by(Permission.name.asc()))
    return [PermissionResponse.model_validate(p, from_attributes=True) for p in result.scalars().all()]


@router.get("/roles", response_model=list[RoleResponse])
async def list_roles(
    _perm=Depends(require_permission("rbac", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[RoleResponse]:
    result = await session.execute(select(Role).order_by(Role.name.asc()))
    return [RoleResponse.model_validate(r, from_attributes=True) for r in result.scalars().all()]


@router.post("/roles", response_model=RoleResponse)
async def create_role(
    request: RoleCreateRequest,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> RoleResponse:
    role = Role(tenant_id=tenant_id, name=request.name.strip())
    session.add(role)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Role name already exists in this tenant.")
    await session.refresh(role)
    return RoleResponse.model_validate(role, from_attributes=True)


@router.put("/roles/{role_id}/permissions", response_model=RoleResponse)
async def set_role_permissions(
    role_id: uuid.UUID,
    request: RolePermissionsUpdateRequest,
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> RoleResponse:
    role = (await session.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found.")

    await seed_global_permissions(session)
    perm_rows = await session.execute(select(Permission).where(Permission.name.in_(request.permissions)))
    perms = list(perm_rows.scalars().all())
    perms_by_name = {p.name: p for p in perms}
    missing = [name for name in request.permissions if name not in perms_by_name]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown permissions: {', '.join(missing)}")

    await session.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    session.add_all([RolePermission(role_id=role.id, permission_id=p.id) for p in perms])
    await session.commit()
    return RoleResponse.model_validate(role, from_attributes=True)


@router.get("/users", response_model=list[UserListItem])
async def list_users(
    _perm=Depends(require_permission("rbac", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[UserListItem]:
    result = await session.execute(select(User).order_by(User.created_at.desc()))
    return [UserListItem.model_validate(u, from_attributes=True) for u in result.scalars().all()]


@router.put("/users/{user_id}/roles", response_model=UserListItem)
async def set_user_roles(
    user_id: uuid.UUID,
    request: UserRolesUpdateRequest,
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> UserListItem:
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")

    if request.roleIds:
        roles = (await session.execute(select(Role).where(Role.id.in_(request.roleIds)))).scalars().all()
        found_ids = {r.id for r in roles}
        missing = [str(rid) for rid in request.roleIds if rid not in found_ids]
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown roles: {', '.join(missing)}")

    await session.execute(delete(UserRole).where(UserRole.user_id == user.id))
    session.add_all([UserRole(user_id=user.id, role_id=rid) for rid in request.roleIds])
    await session.commit()
    return UserListItem.model_validate(user, from_attributes=True)
