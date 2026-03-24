from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket, WebSocketException
from jose import JWTError
from starlette.websockets import WebSocketState

from app.core.config import get_settings
from app.core.security import decode_token
from app.core.tenancy import set_current_tenant_id


@dataclass
class TokenPayload:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    token_type: str


class WebSocketAuthError(Exception):
    """Exception raised for WebSocket authentication errors."""

    def __init__(self, code: int, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"WebSocket auth error {code}: {reason}")


async def validate_websocket_token(websocket: WebSocket) -> TokenPayload:
    """
    Extract and validate JWT token from WebSocket query parameters.

    Args:
        websocket: The WebSocket connection

    Returns:
        TokenPayload containing user_id, tenant_id, and token_type

    Raises:
        WebSocketAuthError: If token is missing, invalid, or expired
    """
    token = websocket.query_params.get("token")

    if not token:
        raise WebSocketAuthError(4401, "Missing authentication token")

    settings = get_settings()

    try:
        payload = decode_token(token, settings)
    except ValueError as e:
        raise WebSocketAuthError(4401, f"Invalid token: {str(e)}") from e
    except JWTError as e:
        raise WebSocketAuthError(
            4401, f"JWT validation failed: {str(e)}") from e

    # Validate token type
    token_type = payload.get("type") or payload.get("typ")
    if token_type != "access":
        raise WebSocketAuthError(
            4401, "Invalid token type. Access token required.")

    # Extract user_id and tenant_id
    try:
        user_id = uuid.UUID(str(payload.get("sub")))
        tenant_id = uuid.UUID(str(payload.get("tid")))
    except (ValueError, TypeError) as e:
        raise WebSocketAuthError(
            4401, "Invalid token payload: missing user or tenant ID") from e

    # Set tenant context for the connection
    set_current_tenant_id(tenant_id)

    return TokenPayload(user_id=user_id, tenant_id=tenant_id, token_type=token_type)


async def require_websocket_permission(
    websocket: WebSocket,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    obj: str,
    act: str,
) -> None:
    """
    Check if user has required permission for WebSocket operations.

    Args:
        websocket: The WebSocket connection
        user_id: The user's UUID
        tenant_id: The tenant's UUID
        obj: The object/resource (e.g., "voice", "documents")
        act: The action (e.g., "execute", "read")

    Raises:
        WebSocketAuthError: If user lacks permission
    """
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.database import get_async_sessionmaker
    from app.models.identity import Permission, Role, RolePermission, User, UserRole

    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        # Verify user exists and is active
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()

        if user is None:
            raise WebSocketAuthError(4401, "User not found")

        if not user.is_active:
            raise WebSocketAuthError(4401, "User account is inactive")

        # Check permission
        perm_name = f"{obj}:{act}"
        stmt = (
            select(Permission.id)
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .join(RolePermission, RolePermission.role_id == Role.id)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(
                UserRole.user_id == user_id,
                Role.tenant_id == tenant_id,
                Permission.name == perm_name,
            )
            .limit(1)
        )
        result = await session.execute(stmt)
        has_permission = result.scalar_one_or_none() is not None

        if not has_permission:
            raise WebSocketAuthError(4403, f"Permission denied: {perm_name}")


async def verify_document_access(
    websocket: WebSocket,
    document_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> bool:
    """
    Verify user has access to a specific document.

    Args:
        websocket: The WebSocket connection
        document_id: The document UUID to verify
        user_id: The user's UUID
        tenant_id: The tenant's UUID

    Returns:
        True if user has access, False otherwise
    """
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.database import get_async_sessionmaker
    from app.models.document import Document

    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        result = await session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.tenant_id == tenant_id,
            )
        )
        document = result.scalar_one_or_none()

        if document is None:
            return False

        return True


async def close_websocket_auth_error(websocket: WebSocket, error: WebSocketAuthError) -> None:
    """
    Close WebSocket connection with proper authentication error code.

    Args:
        websocket: The WebSocket connection
        error: The WebSocketAuthError containing code and reason
    """
    try:
        if websocket.client_state == WebSocketState.CONNECTED:
            await websocket.close(code=error.code, reason=error.reason)
    except Exception:
        pass
