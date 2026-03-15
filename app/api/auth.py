from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.rbac import ensure_default_roles_for_tenant
from app.core.security import create_access_token, create_refresh_token, hash_password, verify_password
from app.core.tenancy import get_tenant_session, require_tenant_id
from app.models.identity import Role, Tenant, User, UserRole
from app.schemas.auth import AuthResponse, LoginRequest, RefreshRequest, RegisterRequest, TokenPairResponse, UserResponse
from app.core.security import decode_token


router = APIRouter(prefix="/auth", tags=["auth"])


def _normalize_email(email: str) -> str:
    return email.strip().lower()


@router.post("/register", response_model=AuthResponse)
async def register(
    request: RegisterRequest,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    await ensure_default_roles_for_tenant(session, tenant_id)

    email = _normalize_email(request.email)
    result = await session.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Email already registered in this tenant.")

    user_count = await session.scalar(select(func.count(User.id)))
    role_name = "admin" if (user_count or 0) == 0 else "member"
    role_row = await session.execute(select(Role).where(Role.name == role_name))
    role = role_row.scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=500, detail="Default roles not initialized.")

    user = User(email=email, password_hash=hash_password(request.password), is_active=True)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Email already registered in this tenant.")
    await session.refresh(user)

    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()

    tokens = TokenPairResponse(
        accessToken=create_access_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens)


@router.post("/login", response_model=AuthResponse)
async def login(
    request: LoginRequest,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    email = _normalize_email(request.email)
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    if not verify_password(request.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    tokens = TokenPairResponse(
        accessToken=create_access_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens)


@router.get("/tenant-resolve")
async def resolve_tenant_by_email(
    email: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Resolve tenant ID and name by user email."""
    email = _normalize_email(email)
    result = await session.execute(
        select(User, Tenant)
        .join(Tenant, User.tenant_id == Tenant.id)
        .where(User.email == email)
        .where(User.is_active == True)
    )
    user_tenant = result.first()
    
    if user_tenant is None:
        raise HTTPException(status_code=404, detail="No active account found with this email.")
    
    user, tenant = user_tenant
    return {
        "tenantId": str(tenant.id),
        "tenantName": tenant.name,
        "email": user.email
    }


@router.post("/refresh", response_model=TokenPairResponse)
async def refresh(
    request: RefreshRequest,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> TokenPairResponse:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    try:
        payload = decode_token(request.refreshToken, settings)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid token.")

    token_type = payload.get("type") or payload.get("typ")
    if token_type != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type.")

    try:
        token_tenant_id = uuid.UUID(str(payload.get("tid")))
        user_id = uuid.UUID(str(payload.get("sub")))
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token.")

    if token_tenant_id != tenant_id:
        raise HTTPException(status_code=401, detail="Tenant mismatch.")

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User inactive or not found.")

    return TokenPairResponse(
        accessToken=create_access_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(user_id=user.id, tenant_id=tenant_id, settings=settings),
    )
