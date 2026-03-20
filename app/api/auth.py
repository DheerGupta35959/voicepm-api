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
from app.schemas.auth import (
    AuthResponse, LoginRequest, RefreshRequest, RegisterRequest,
    TokenPairResponse, UserResponse, ChangePasswordRequest,
    ChangePasswordResponse, UserSettingsUpdateRequest, UserSettingsResponse,
    AppConfigUpdateRequest, AppConfigResponse, RegisterWithTenantRequest
)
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
        raise HTTPException(
            status_code=409, detail="Email already registered in this tenant.")

    user_count = await session.scalar(select(func.count(User.id)))
    role_name = "admin" if (user_count or 0) == 0 else "member"
    role_row = await session.execute(select(Role).where(
        Role.name == role_name,
        Role.tenant_id == tenant_id
    ))
    role = role_row.scalar_one_or_none()
    if role is None:
        raise HTTPException(
            status_code=500, detail="Default roles not initialized.")

    user = User(email=email, password_hash=hash_password(
        request.password), is_active=True)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="Email already registered in this tenant.")
    await session.refresh(user)

    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()

    tokens = TokenPairResponse(
        accessToken=create_access_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens, tenantId=tenant_id)


@router.post("/register-with-tenant", response_model=AuthResponse)
async def register_with_tenant(
    request: RegisterWithTenantRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    """Register a new tenant with an admin user in a single call."""
    from app.core.rbac import ensure_default_roles_for_tenant

    try:
        # Create tenant
        tenant = Tenant(name=request.tenant_name.strip())
        session.add(tenant)
        await session.flush()  # Validate without committing

        await ensure_default_roles_for_tenant(session, tenant.id)

        # Check if email already exists
        email = _normalize_email(request.email)
        result = await session.execute(select(User).where(User.email == email))
        if result.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=409, detail="Email already registered.")

        # Get admin role
        role_row = await session.execute(select(Role).where(
            Role.name == "admin",
            Role.tenant_id == tenant.id
        ))
        role = role_row.scalar_one_or_none()
        if role is None:
            raise HTTPException(
                status_code=500, detail="Default roles not initialized.")

        # Create admin user
        user = User(email=email, password_hash=hash_password(
            request.password), is_active=True)
        session.add(user)
        await session.flush()  # Validate user creation

        # Assign role
        session.add(UserRole(user_id=user.id, role_id=role.id))
        await session.flush()

        # Commit everything together - single transaction
        await session.commit()
        await session.refresh(tenant)
        await session.refresh(user)

    except HTTPException:
        await session.rollback()
        raise
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="Tenant name already exists or email already registered.")
    except Exception:
        await session.rollback()
        raise HTTPException(
            status_code=500, detail="An unexpected error occurred during registration.")

    tokens = TokenPairResponse(
        accessToken=create_access_token(
            user_id=user.id, tenant_id=tenant.id, settings=settings),
        refreshToken=create_refresh_token(
            user_id=user.id, tenant_id=tenant.id, settings=settings),
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens, tenantId=tenant.id)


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
        accessToken=create_access_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens, tenantId=tenant_id)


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
        .where(User.is_active)
    )
    user_tenant = result.first()

    if user_tenant is None:
        raise HTTPException(
            status_code=404, detail="No active account found with this email.")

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
        raise HTTPException(
            status_code=401, detail="User inactive or not found.")

    return TokenPairResponse(
        accessToken=create_access_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
        refreshToken=create_refresh_token(
            user_id=user.id, tenant_id=tenant_id, settings=settings),
    )


def _get_current_user_id(token: str, settings: Settings, tenant_id: uuid.UUID) -> uuid.UUID:
    """Helper to extract user ID from token and validate tenant."""
    try:
        payload = decode_token(token, settings)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid token.")

    token_type = payload.get("type") or payload.get("typ")
    if token_type != "access":
        raise HTTPException(status_code=401, detail="Invalid token type.")

    try:
        token_tenant_id = uuid.UUID(str(payload.get("tid")))
        user_id = uuid.UUID(str(payload.get("sub")))
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token.")

    if token_tenant_id != tenant_id:
        raise HTTPException(status_code=401, detail="Tenant mismatch.")

    return user_id


@router.post("/change-password", response_model=ChangePasswordResponse)
async def change_password(
    request: ChangePasswordRequest,
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> ChangePasswordResponse:
    """Change user password. Requires current password verification."""
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")

    # Extract token from Authorization header
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header.")

    token = authorization[7:]  # Remove "Bearer " prefix
    user_id = _get_current_user_id(token, settings, tenant_id)

    # Get current user
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User not found or inactive.")

    # Verify current password
    if not verify_password(request.currentPassword, user.password_hash):
        raise HTTPException(
            status_code=400, detail="Current password is incorrect.")

    # Update password
    user.password_hash = hash_password(request.newPassword)
    await session.commit()

    return ChangePasswordResponse(message="Password changed successfully.")


@router.get("/me/settings", response_model=UserSettingsResponse)
async def get_user_settings(
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> UserSettingsResponse:
    """Get current user's settings."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header.")

    token = authorization[7:]
    user_id = _get_current_user_id(token, settings, tenant_id)

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User not found or inactive.")

    # Return default settings for now - can be extended to store in DB
    return UserSettingsResponse(
        email=user.email,
        language="en",
        notifications_email=True,
        notifications_voice=False,
    )


@router.put("/me/settings", response_model=UserSettingsResponse)
async def update_user_settings(
    request: UserSettingsUpdateRequest,
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> UserSettingsResponse:
    """Update current user's settings."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header.")

    token = authorization[7:]
    user_id = _get_current_user_id(token, settings, tenant_id)

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User not found or inactive.")

    # For now, settings are returned as defaults - can be extended to store in DB
    # In production, you might want to store these in a separate user_settings table
    language = request.language if request.language is not None else "en"
    notifications_email = request.notifications_email if request.notifications_email is not None else True
    notifications_voice = request.notifications_voice if request.notifications_voice is not None else False

    return UserSettingsResponse(
        email=user.email,
        language=language,
        notifications_email=notifications_email,
        notifications_voice=notifications_voice,
    )


@router.get("/me/app-config", response_model=AppConfigResponse)
async def get_app_config(
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> AppConfigResponse:
    """Get application configuration for the current tenant."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header.")

    token = authorization[7:]
    user_id = _get_current_user_id(token, settings, tenant_id)

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User not found or inactive.")

    # Return default app config - can be extended to store per-tenant settings
    return AppConfigResponse(
        stt_provider="openai",
        tts_provider="openai",
        chunk_size=800,
        chunk_overlap=100,
        rag_top_k=5,
    )


@router.put("/me/app-config", response_model=AppConfigResponse)
async def update_app_config(
    request: AppConfigUpdateRequest,
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> AppConfigResponse:
    """Update application configuration for the current tenant."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header.")

    token = authorization[7:]
    user_id = _get_current_user_id(token, settings, tenant_id)

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User not found or inactive.")

    # Validate STT provider
    valid_stt_providers = ["openai", "sarvam"]
    stt_provider = request.stt_provider if request.stt_provider is not None else "openai"
    if stt_provider not in valid_stt_providers:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid STT provider. Valid options: {', '.join(valid_stt_providers)}"
        )

    # Validate TTS provider
    valid_tts_providers = ["openai", "elevenlabs"]
    tts_provider = request.tts_provider if request.tts_provider is not None else "openai"
    if tts_provider not in valid_tts_providers:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid TTS provider. Valid options: {', '.join(valid_tts_providers)}"
        )

    return AppConfigResponse(
        stt_provider=stt_provider,
        tts_provider=tts_provider,
        chunk_size=request.chunk_size if request.chunk_size is not None else 800,
        chunk_overlap=request.chunk_overlap if request.chunk_overlap is not None else 100,
        rag_top_k=request.rag_top_k if request.rag_top_k is not None else 5,
    )
