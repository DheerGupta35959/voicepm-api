from __future__ import annotations

import importlib
import os
import tempfile
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _require_postgres_env() -> dict[str, str]:
    database_url = os.environ.get("DATABASE_URL")
    database_url_sync = os.environ.get("DATABASE_URL_SYNC")
    if not database_url or not database_url_sync:
        pytest.skip("Set DATABASE_URL and DATABASE_URL_SYNC to run integration tests.")
    return {"DATABASE_URL": database_url, "DATABASE_URL_SYNC": database_url_sync}


@pytest.fixture(scope="session")
def env() -> dict[str, str]:
    env = _require_postgres_env()
    os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
    os.environ.setdefault("OPENAI_API_KEY", "test")
    os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
    os.environ.setdefault("ENVIRONMENT", "test")
    os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="voicepm_uploads_"))
    return env


@pytest.fixture(scope="session")
async def app(env: dict[str, str]):
    from app.core.config import get_settings

    get_settings.cache_clear()
    import app.main

    importlib.reload(app.main)
    app_ = app.main.create_app()
    return app_


@pytest.fixture(scope="session")
async def sessionmaker(app) -> Any:
    import pathlib

    from alembic import command
    from alembic.config import Config

    from app.core.database import get_async_sessionmaker

    ini_path = pathlib.Path(__file__).resolve().parents[1] / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL_SYNC"])
    command.upgrade(cfg, "head")
    return get_async_sessionmaker()


@pytest.fixture(autouse=True)
async def _clean_db(sessionmaker) -> AsyncIterator[None]:
    async with sessionmaker() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE "
                "user_roles, role_permissions, roles, users, permissions, "
                "messages, conversations, document_chunks, documents, tenants "
                "RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
    yield


@pytest.fixture
async def db_session(sessionmaker) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        yield session


@pytest.fixture
async def client(app, db_session) -> AsyncIterator[AsyncClient]:
    from app.core.database import get_db_session
    from app.core.rbac import ensure_default_roles_for_tenant
    from app.core.security import create_access_token
    from app.models.identity import Tenant, Role, User, UserRole
    from app.core.config import get_settings
    from sqlalchemy import select

    async def override_get_db_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db_session

    settings = get_settings()
    tenant = Tenant(name="test-tenant")
    db_session.add(tenant)
    await db_session.commit()
    await db_session.refresh(tenant)

    await ensure_default_roles_for_tenant(db_session, tenant.id)

    db_session.info["tenant_id"] = tenant.id

    role = (await db_session.execute(select(Role).where(Role.name == "member"))).scalar_one()
    user = User(email="member@test.local", password_hash="x", is_active=True)
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    db_session.add(UserRole(user_id=user.id, role_id=role.id))
    await db_session.commit()

    token = create_access_token(user_id=user.id, tenant_id=tenant.id, settings=settings)
    headers = {"X-Tenant-ID": str(tenant.id), "Authorization": f"Bearer {token}"}

    async with AsyncClient(app=app, base_url="http://test", headers=headers) as ac:
        yield ac
    app.dependency_overrides.clear()
