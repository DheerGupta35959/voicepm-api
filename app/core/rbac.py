from __future__ import annotations

import uuid
from typing import Any

try:
    import casbin
    from casbin.model import Model

    try:
        from casbin.persist import adapter as _persist_module
        from casbin.persist.adapter import Adapter as _AdapterBase

        _load_policy_line = _persist_module.load_policy_line
    except Exception:
        from casbin.persist import adapters as _adapters_module
        from casbin.persist import persist as _persist_module

        _AdapterBase = _adapters_module.Adapter
        _load_policy_line = _persist_module.load_policy_line
except (ModuleNotFoundError, ImportError, AttributeError):
    casbin = None  # type: ignore[assignment]
    Model = Any  # type: ignore[misc,assignment]

    class _AdapterBase:  # noqa: D106
        pass

    class _StubPersistModule:
        @staticmethod
        def load_policy_line(*_args, **_kwargs) -> None:  # noqa: D102
            raise RuntimeError("casbin is not installed")

    _load_policy_line = _StubPersistModule.load_policy_line
from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.tenancy import get_tenant_session
from app.models.identity import Permission, Role, RolePermission, User, UserRole


BASE_PERMISSIONS: list[str] = [
    "tenants:read",
    "rbac:read",
    "rbac:write",
    "documents:read",
    "documents:write",
    "documents:delete",
    "query:execute",
    "voice:execute",
    # Team collaboration permissions
    "sharing:read",
    "sharing:write",
    "projects:read",
    "projects:write",
    "projects:delete",
    "annotations:read",
    "annotations:write",
]

_CASBIN_IMPORT_ERROR = "RBAC dependency 'casbin' is not installed in this runtime. Install it and restart."


_MODEL_TEXT = """
[request_definition]
r = sub, dom, obj, act

[policy_definition]
p = sub, dom, obj, act

[role_definition]
g = _, _, _

[policy_effect]
e = some(where (p.eft == allow))

[matchers]
m = g(r.sub, p.sub, r.dom) && r.dom == p.dom && r.obj == p.obj && r.act == p.act
""".strip()


class _PolicyAdapter(_AdapterBase):
    def __init__(self, policy_lines: list[str]) -> None:
        self._policy_lines = policy_lines

    def load_policy(self, model) -> None:
        for line in self._policy_lines:
            _load_policy_line(line, model)

    def save_policy(self, _model) -> bool:
        raise NotImplementedError

    def add_policy(self, _sec, _ptype, _rule) -> None:
        raise NotImplementedError

    def remove_policy(self, _sec, _ptype, _rule) -> None:
        raise NotImplementedError

    def remove_filtered_policy(self, _sec, _ptype, _field_index, *_field_values) -> None:
        raise NotImplementedError


def _build_model() -> Model:
    if casbin is None:
        raise RuntimeError(_CASBIN_IMPORT_ERROR)
    model = Model()
    model.load_model_from_text(_MODEL_TEXT)
    return model


def _parse_permission(name: str) -> tuple[str, str] | None:
    parts = name.split(":", 1)
    if len(parts) != 2:
        return None
    obj, act = parts[0].strip(), parts[1].strip()
    if not obj or not act:
        return None
    return obj, act


async def seed_global_permissions(session: AsyncSession, commit: bool = True) -> None:
    result = await session.execute(select(Permission.name))
    existing = set(result.scalars().all())
    missing = [name for name in BASE_PERMISSIONS if name not in existing]
    if not missing:
        return
    session.add_all([Permission(name=name) for name in missing])
    await session.flush()
    if commit:
        await session.commit()


async def ensure_default_roles_for_tenant(session: AsyncSession, tenant_id: uuid.UUID, commit: bool = True) -> None:
    await seed_global_permissions(session, commit=False)

    result = await session.execute(select(Role).where(Role.tenant_id == tenant_id))
    existing = {r.name: r for r in result.scalars().all()}

    admin_role = existing.get("admin")
    member_role = existing.get("member")

    if admin_role is None:
        admin_role = Role(tenant_id=tenant_id, name="admin")
        session.add(admin_role)
    if member_role is None:
        member_role = Role(tenant_id=tenant_id, name="member")
        session.add(member_role)

    await session.flush()
    if commit:
        await session.commit()
    await session.refresh(admin_role)
    await session.refresh(member_role)

    perm_rows = await session.execute(select(Permission))
    perms_by_name = {p.name: p for p in perm_rows.scalars().all()}

    admin_perm_ids = [
        perms_by_name[name].id for name in BASE_PERMISSIONS if name in perms_by_name]
    member_perm_ids = [
        perms_by_name[name].id
        for name in (
            "documents:read", "documents:write", "documents:delete",
            "query:execute", "voice:execute",
            "sharing:read", "sharing:write",
            "projects:read", "projects:write",
            "annotations:read", "annotations:write",
        )
        if name in perms_by_name
    ]

    async def _attach(role: Role, permission_ids: list[uuid.UUID]) -> None:
        existing_rp = await session.execute(select(RolePermission.permission_id).where(RolePermission.role_id == role.id))
        existing_ids = set(existing_rp.scalars().all())
        to_add = [pid for pid in permission_ids if pid not in existing_ids]
        if not to_add:
            return
        session.add_all(
            [RolePermission(role_id=role.id, permission_id=pid) for pid in to_add])
        if commit:
            await session.commit()

    await _attach(admin_role, admin_perm_ids)
    await _attach(member_role, member_perm_ids)


async def build_enforcer_for_user(session: AsyncSession, user: User) -> casbin.Enforcer:
    if casbin is None:
        raise RuntimeError(_CASBIN_IMPORT_ERROR)
    role_rows = await session.execute(
        select(Role).join(UserRole, UserRole.role_id ==
                          Role.id).where(UserRole.user_id == user.id)
    )
    roles = list(role_rows.scalars().all())
    if not roles:
        policy_lines: list[str] = []
        adapter = _PolicyAdapter(policy_lines)
        return casbin.Enforcer(_build_model(), adapter, enable_log=False)

    rp_rows = await session.execute(
        select(Role.id, Permission.name)
        .select_from(RolePermission)
        .join(Role, RolePermission.role_id == Role.id)
        .join(Permission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id.in_([r.id for r in roles]))
    )
    perms_by_role: dict[uuid.UUID, list[str]] = {}
    for role_id, perm_name in rp_rows.all():
        perms_by_role.setdefault(role_id, []).append(perm_name)

    tenant_dom = str(user.tenant_id)
    policy_lines = []
    for role in roles:
        policy_lines.append(f"g, user:{user.id}, role:{role.id}, {tenant_dom}")
        for perm_name in perms_by_role.get(role.id, []):
            parsed = _parse_permission(perm_name)
            if parsed is None:
                continue
            obj, act = parsed
            policy_lines.append(
                f"p, role:{role.id}, {tenant_dom}, {obj}, {act}")

    adapter = _PolicyAdapter(policy_lines)
    enforcer = casbin.Enforcer(_build_model(), adapter, enable_log=False)
    enforcer.load_policy()
    return enforcer


async def _has_permission_db(session: AsyncSession, user: User, obj: str, act: str) -> bool:
    perm_name = f"{obj}:{act}"
    stmt = (
        select(Permission.id)
        .select_from(UserRole)
        .join(Role, Role.id == UserRole.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(
            UserRole.user_id == user.id,
            Role.tenant_id == user.tenant_id,
            Permission.name == perm_name,
        )
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none() is not None


def require_permission(obj: str, act: str):
    async def _dep(
        user: User = Depends(get_current_user),
        session: AsyncSession = Depends(get_tenant_session),
    ) -> None:
        if casbin is None:
            allowed = await _has_permission_db(session, user, obj=obj, act=act)
        else:
            enforcer = await build_enforcer_for_user(session, user)
            allowed = enforcer.enforce(
                f"user:{user.id}", str(user.tenant_id), obj, act)
        if not allowed:
            raise HTTPException(status_code=403, detail="Not authorized.")

    return _dep
