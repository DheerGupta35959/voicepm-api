from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_permission, seed_global_permissions
from app.core.auth import get_current_user
from app.core.security import hash_password
from app.core.tenancy import get_tenant_session, require_tenant_id
from app.models.identity import Permission, Role, RolePermission, User, UserRole
from app.schemas.rbac import (
    PermissionResponse,
    RoleCreateRequest,
    RolePermissionsUpdateRequest,
    RoleResponse,
    UserCreateRequest,
    UserListItem,
    UserResponse,
    UserRolesUpdateRequest,
    UserUpdateRequest,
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


@router.get("/users/me", response_model=UserResponse)
async def get_current_user_with_roles(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_tenant_session),
) -> UserResponse:
    # Load user with roles
    result = await session.execute(
        select(User).options(
            selectinload(User.user_roles).selectinload(UserRole.role)
        ).where(User.id == user.id)
    )
    full_user = result.scalar_one_or_none()
    if full_user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    
    # Return user with role names
    return UserResponse(
        id=full_user.id,
        email=full_user.email,
        is_active=full_user.is_active,
        created_at=full_user.created_at,
        updated_at=full_user.updated_at,
        role_names=[role.name for role in full_user.roles]
    )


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


@router.post("/users", response_model=UserListItem)
async def create_user(
    request: UserCreateRequest,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> UserListItem:
    email = request.email.strip().lower()
    
    # Check if user already exists in this tenant
    existing_user = await session.execute(
        select(User).where(User.email == email).where(User.tenant_id == tenant_id)
    )
    if existing_user.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered in this tenant.")
    
    # Create new user
    user = User(
        email=email,
        password_hash=hash_password(request.password),
        is_active=request.isActive,
        tenant_id=tenant_id
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Email already registered in this tenant.")
    await session.refresh(user)
    
    # Assign roles if provided
    if request.roleIds:
        roles = (await session.execute(select(Role).where(Role.id.in_(request.roleIds)))).scalars().all()
        found_ids = {r.id for r in roles}
        missing = [str(rid) for rid in request.roleIds if rid not in found_ids]
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown roles: {', '.join(missing)}")
        session.add_all([UserRole(user_id=user.id, role_id=rid) for rid in request.roleIds])
        await session.commit()
    
    return UserListItem.model_validate(user, from_attributes=True)


@router.put("/users/{user_id}", response_model=UserListItem)
async def update_user(
    user_id: uuid.UUID,
    request: UserUpdateRequest,
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> UserListItem:
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    
    # Update email if provided
    if request.email is not None:
        email = request.email.strip().lower()
        # Check if email is already taken by another user in same tenant
        existing = await session.execute(
            select(User).where(User.email == email).where(User.id != user_id).where(User.tenant_id == user.tenant_id)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Email already registered in this tenant.")
        user.email = email
    
    # Update isActive status if provided
    if request.isActive is not None:
        user.is_active = request.isActive
    
    # Update roles if provided
    if request.roleIds is not None:
        await session.execute(delete(UserRole).where(UserRole.user_id == user.id))
        if request.roleIds:
            roles = (await session.execute(select(Role).where(Role.id.in_(request.roleIds)))).scalars().all()
            found_ids = {r.id for r in roles}
            missing = [str(rid) for rid in request.roleIds if rid not in found_ids]
            if missing:
                raise HTTPException(status_code=400, detail=f"Unknown roles: {', '.join(missing)}")
            session.add_all([UserRole(user_id=user.id, role_id=rid) for rid in request.roleIds])
    
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Email already registered in this tenant.")
    
    await session.refresh(user)
    return UserListItem.model_validate(user, from_attributes=True)


@router.get("/users/{user_id}", response_model=UserListItem)
async def get_user(
    user_id: uuid.UUID,
    _perm=Depends(require_permission("rbac", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> UserListItem:
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return UserListItem.model_validate(user, from_attributes=True)


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: uuid.UUID,
    _perm=Depends(require_permission("rbac", "write")),
    session: AsyncSession = Depends(get_tenant_session),
):
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    
    await session.delete(user)
    await session.commit()
    return {"message": "User deleted successfully."}
