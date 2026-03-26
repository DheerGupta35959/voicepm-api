from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Response, Request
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
    AppConfigUpdateRequest, AppConfigResponse, RegisterWithTenantRequest,
    OnboardingCompleteResponse
)
from app.core.security import decode_token

# Cookie names for httpOnly cookie-based auth
ACCESS_TOKEN_COOKIE = "voicepm_access_token"
REFRESH_TOKEN_COOKIE = "voicepm_refresh_token"


def _set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    settings: Settings
) -> None:
    """Set httpOnly cookies for authentication tokens."""
    secure = settings.environment == "production"
    # Access token cookie - short lived
    response.set_cookie(
        key=ACCESS_TOKEN_COOKIE,
        value=access_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=settings.jwt_access_token_minutes * 60,
        path="/",
    )
    # Refresh token cookie - longer lived
    response.set_cookie(
        key=REFRESH_TOKEN_COOKIE,
        value=refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=settings.jwt_refresh_token_days * 24 * 60 * 60,
        path="/auth/refresh",  # Only sent to refresh endpoint
    )


def _clear_auth_cookies(response: Response) -> None:
    """Clear authentication cookies."""
    response.delete_cookie(key=ACCESS_TOKEN_COOKIE, path="/")
    response.delete_cookie(key=REFRESH_TOKEN_COOKIE, path="/auth/refresh")


def _get_token_from_cookie(request: Request, cookie_name: str) -> str | None:
    """Extract token from httpOnly cookie."""
    return request.cookies.get(cookie_name)


router = APIRouter(prefix="/auth", tags=["auth"])


def _normalize_email(email: str) -> str:
    return email.strip().lower()


async def _require_tenant_for_auth(
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db_session),
) -> uuid.UUID:
    """
    Require tenant ID for public auth endpoints (login/register).

    This helper supports two modes:
    1. If X-Tenant-ID header is provided, use it directly
    2. Otherwise, return 401 prompting frontend to resolve tenant first

    The recommended flow is:
    - Frontend calls /auth/tenant-resolve with email to get tenant info
    - Frontend stores tenant ID and uses it in X-Tenant-ID header for login/register

    This maintains backward compatibility while making tenant resolution explicit.
    """
    if x_tenant_id:
        try:
            return uuid.UUID(x_tenant_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid X-Tenant-ID header.")

    # No header provided - this is now a client error since we expect
    # frontend to resolve tenant first via /auth/tenant-resolve
    raise HTTPException(
        status_code=400,
        detail="Tenant ID required. Use /auth/tenant-resolve to get tenant ID for this email, "
        "then include X-Tenant-ID header in your request."
    )


@router.post("/register", response_model=AuthResponse)
async def register(
    request: RegisterRequest,
    response: Response,
    tenant_id: uuid.UUID = Depends(_require_tenant_for_auth),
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

    access_token = create_access_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)
    refresh_token = create_refresh_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)

    # Set httpOnly cookies for security
    _set_auth_cookies(response, access_token, refresh_token, settings)

    tokens = TokenPairResponse(
        accessToken=access_token,
        refreshToken=refresh_token,
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens, tenantId=tenant_id)


@router.post("/register-with-tenant", response_model=AuthResponse)
async def register_with_tenant(
    request: RegisterWithTenantRequest,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    """Register a new tenant with an admin user in a single call."""
    from app.core.rbac import ensure_default_roles_for_tenant

    email = _normalize_email(request.email)
    tenant_name = request.tenant_name.strip()

    if not tenant_name:
        raise HTTPException(
            status_code=400, detail="Tenant name cannot be empty.")

    if len(request.password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters.")

    # Use explicit transaction for atomic operations
    async with session.begin():
        # Step 1: Create tenant
        tenant = Tenant(name=tenant_name)
        session.add(tenant)
        await session.flush()  # Get tenant.id without committing

        # Step 2: Create default roles for tenant
        await ensure_default_roles_for_tenant(session, tenant.id, commit=False)

        # Step 3: Get admin role
        role_row = await session.execute(select(Role).where(
            Role.name == "admin",
            Role.tenant_id == tenant.id
        ))
        role = role_row.scalar_one_or_none()
        if role is None:
            raise HTTPException(
                status_code=500, detail="Failed to create admin role. Please try again.")

        # Step 4: Create admin user
        user = User(
            email=email,
            password_hash=hash_password(request.password),
            is_active=True,
            tenant_id=tenant.id
        )
        session.add(user)
        await session.flush()  # Validate user creation

        # Step 5: Assign admin role to user
        session.add(UserRole(user_id=user.id, role_id=role.id))

    # Transaction committed successfully at this point
    access_token = create_access_token(
        user_id=user.id, tenant_id=tenant.id, settings=settings)
    refresh_token = create_refresh_token(
        user_id=user.id, tenant_id=tenant.id, settings=settings)

    # Set httpOnly cookies for security
    _set_auth_cookies(response, access_token, refresh_token, settings)

    tokens = TokenPairResponse(
        accessToken=access_token,
        refreshToken=refresh_token,
    )
    return AuthResponse(user=UserResponse.model_validate(user, from_attributes=True), tokens=tokens, tenantId=tenant.id)


@router.post("/login", response_model=AuthResponse)
async def login(
    request: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    """
    Login with email and password.

    The backend authenticates the user and returns a JWT with the tenantId embedded.
    Subsequent requests extract tenantId from the JWT via middleware.
    """
    email = _normalize_email(request.email)

    # Find user by email
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    # Check user exists and is active
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    # Verify password
    if not verify_password(request.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    # Get tenant_id from user's account
    tenant_id = user.tenant_id

    access_token = create_access_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)
    refresh_token = create_refresh_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)

    # Set httpOnly cookies for security
    _set_auth_cookies(response, access_token, refresh_token, settings)

    tokens = TokenPairResponse(
        accessToken=access_token,
        refreshToken=refresh_token,
    )

    # Get tenant name for response
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()

    return AuthResponse(
        user=UserResponse.model_validate(user, from_attributes=True),
        tokens=tokens,
        tenantId=tenant_id
    )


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
    request: Request,
    response: Response,
    body: RefreshRequest | None = None,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> TokenPairResponse:
    """
    Refresh access token using refresh token.

    Supports both httpOnly cookie and request body for backward compatibility.
    Tenant is extracted from the refresh token itself, not from headers.
    """
    # Try to get refresh token from cookie first, then fall back to body
    refresh_token = _get_token_from_cookie(request, REFRESH_TOKEN_COOKIE)
    if not refresh_token and body:
        refresh_token = body.refreshToken

    if not refresh_token:
        raise HTTPException(status_code=401, detail="Missing refresh token.")

    try:
        payload = decode_token(refresh_token, settings)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid token.")

    token_type = payload.get("type") or payload.get("typ")
    if token_type != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type.")

    try:
        tenant_id = uuid.UUID(str(payload.get("tid")))
        user_id = uuid.UUID(str(payload.get("sub")))
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token.")

    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=401, detail="User inactive or not found.")

    new_access_token = create_access_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)
    new_refresh_token = create_refresh_token(
        user_id=user.id, tenant_id=tenant_id, settings=settings)

    # Update httpOnly cookies
    _set_auth_cookies(response, new_access_token, new_refresh_token, settings)

    return TokenPairResponse(
        accessToken=new_access_token,
        refreshToken=new_refresh_token,
    )


@router.post("/logout")
async def logout(response: Response) -> dict:
    """Logout user by clearing authentication cookies."""
    _clear_auth_cookies(response)
    return {"message": "Logged out successfully."}


def _get_current_user_id(token: str, settings: Settings, tenant_id: uuid.UUID) -> uuid.UUID:
    """
    Helper to extract user ID from token and validate tenant.

    Note: tenant_id is validated against token's tid claim for security.
    This check may be redundant when called after middleware has set context,
    but provides defense in depth.
    """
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


@router.post("/me/onboarding/complete", response_model=OnboardingCompleteResponse)
async def complete_onboarding(
    authorization: str | None = None,
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> OnboardingCompleteResponse:
    """Mark user onboarding as completed."""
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

    # Mark onboarding as completed
    user.onboarding_completed = True
    await session.commit()
    await session.refresh(user)

    return OnboardingCompleteResponse(
        message="Onboarding completed successfully.",
        onboardingCompleted=user.onboarding_completed
    )
