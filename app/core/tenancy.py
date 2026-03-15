from __future__ import annotations

import uuid
from contextvars import ContextVar

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session


_current_tenant_id: ContextVar[uuid.UUID | None] = ContextVar("current_tenant_id", default=None)


def set_current_tenant_id(tenant_id: uuid.UUID | None) -> None:
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id() -> uuid.UUID | None:
    return _current_tenant_id.get()


async def require_tenant_id(x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID")) -> uuid.UUID:
    if not x_tenant_id:
        raise HTTPException(status_code=400, detail="X-Tenant-ID header is required.")
    try:
        tenant_id = uuid.UUID(x_tenant_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-Tenant-ID header.")
    set_current_tenant_id(tenant_id)
    return tenant_id


async def optional_tenant_id(x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID")) -> uuid.UUID | None:
    if not x_tenant_id:
        set_current_tenant_id(None)
        return None
    try:
        tenant_id = uuid.UUID(x_tenant_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-Tenant-ID header.")
    set_current_tenant_id(tenant_id)
    return tenant_id


async def get_tenant_session(
    _tenant_id: uuid.UUID = Depends(require_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> AsyncSession:
    session.info["tenant_id"] = _tenant_id
    return session
