from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import decode_token
from app.core.tenancy import get_tenant_session, require_tenant_id
from app.models.identity import User


_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> User:
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Missing bearer token.")

    try:
        payload = decode_token(credentials.credentials, settings)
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

    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User inactive or not found.")
    return user
