from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session, optional_tenant_id, require_tenant_id
from app.models.identity import Tenant
from app.schemas.auth import TenantCreateRequest, TenantResponse
from app.core.rbac import ensure_default_roles_for_tenant


router = APIRouter(prefix="/tenants", tags=["tenants"])


@router.post("", response_model=TenantResponse)
async def create_tenant(
    request: TenantCreateRequest,
    _tenant: uuid.UUID | None = Depends(optional_tenant_id),
    session: AsyncSession = Depends(get_db_session),
) -> TenantResponse:
    tenant = Tenant(name=request.name.strip())
    session.add(tenant)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Tenant name already exists.")
    await session.refresh(tenant)
    await ensure_default_roles_for_tenant(session, tenant.id)
    return TenantResponse.model_validate(tenant, from_attributes=True)


@router.get("", response_model=list[TenantResponse])
async def list_tenants(
    tenant_id: uuid.UUID = Depends(require_tenant_id),
    _perm=Depends(require_permission("tenants", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[TenantResponse]:
    result = await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if tenant is None:
        return []
    return [TenantResponse.model_validate(tenant, from_attributes=True)]


@router.get("/{tenant_id}", response_model=TenantResponse)
async def get_tenant(
    tenant_id: uuid.UUID,
    header_tenant_id: uuid.UUID = Depends(require_tenant_id),
    _perm=Depends(require_permission("tenants", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> TenantResponse:
    if tenant_id != header_tenant_id:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    result = await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return TenantResponse.model_validate(tenant, from_attributes=True)
