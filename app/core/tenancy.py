from __future__ import annotations

import uuid
from contextvars import ContextVar

from fastapi import Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session


_current_tenant_id: ContextVar[uuid.UUID | None] = ContextVar(
    "current_tenant_id", default=None)


def set_current_tenant_id(tenant_id: uuid.UUID | None) -> None:
    """Set the current tenant ID in the request context (called by middleware)."""
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id() -> uuid.UUID | None:
    """Get the current tenant ID from the request context."""
    return _current_tenant_id.get()


async def require_tenant_id() -> uuid.UUID:
    """
    Require tenant ID from request context (set by middleware).

    This dependency reads the tenant ID from the JWT token context
    that was set by TenantMiddleware, eliminating the need for
    the frontend to send X-Tenant-ID header.

    Raises HTTPException 401 if no tenant ID is found in context.
    """
    tenant_id = _current_tenant_id.get()
    if not tenant_id:
        raise HTTPException(
            status_code=401,
            detail="Tenant context missing. Ensure you are authenticated with a valid JWT token."
        )
    return tenant_id


async def optional_tenant_id() -> uuid.UUID | None:
    """
    Optional tenant ID from request context (set by middleware).
    Returns None if no tenant ID is in context.
    """
    return _current_tenant_id.get()


async def get_tenant_session(
    _tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> AsyncSession:
    """Get database session with tenant context set."""
    session.info["tenant_id"] = _tenant_id
    return session
