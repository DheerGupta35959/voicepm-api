from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import importlib
import uuid

from sqlalchemy import Engine, create_engine, text
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, with_loader_criteria
from sqlalchemy import ForeignKey

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


class TenantScopedMixin:
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(execute_state) -> None:
    tenant_id = execute_state.session.info.get("tenant_id")
    if tenant_id is None:
        return
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScopedMixin,
            lambda cls: cls.tenant_id == tenant_id,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _populate_tenant_id(session: Session, *_args) -> None:
    tenant_id = session.info.get("tenant_id")
    if tenant_id is None:
        return
    for obj in session.new:
        if not hasattr(obj, "tenant_id"):
            continue
        current = getattr(obj, "tenant_id")
        if current is None:
            setattr(obj, "tenant_id", tenant_id)
            continue
        if current != tenant_id:
            raise ValueError("Tenant mismatch for new ORM object.")


_async_engine: AsyncEngine | None = None
_async_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_sync_engine: Engine | None = None


def get_async_engine() -> AsyncEngine:
    global _async_engine
    if _async_engine is not None:
        return _async_engine

    settings = get_settings()
    _async_engine = create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle if settings.db_pool_recycle > 0 else None,
        pool_pre_ping=settings.db_pool_pre_ping,
        future=True,
    )
    return _async_engine


def get_async_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _async_sessionmaker
    if _async_sessionmaker is not None:
        return _async_sessionmaker
    _async_sessionmaker = async_sessionmaker(
        get_async_engine(), expire_on_commit=False)
    return _async_sessionmaker


async def get_db_session() -> AsyncIterator[AsyncSession]:
    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        from app.core.tenancy import get_current_tenant_id

        tenant_id = get_current_tenant_id()
        if tenant_id is not None:
            session.info["tenant_id"] = tenant_id
        yield session


def get_sync_engine() -> Engine:
    global _sync_engine
    if _sync_engine is not None:
        return _sync_engine

    settings = get_settings()
    _sync_engine = create_engine(
        settings.database_url_sync,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle if settings.db_pool_recycle > 0 else None,
        pool_pre_ping=settings.db_pool_pre_ping,
        future=True,
        connect_args={"client_encoding": "UTF8"},
    )
    return _sync_engine


def get_sync_connection() -> Iterator[Engine]:
    yield get_sync_engine()


async def init_db() -> None:
    engine = get_async_engine()
    async with engine.begin() as conn:
        importlib.import_module("app.models.document")
        importlib.import_module("app.models.identity")
        importlib.import_module("app.models.message")
        # Team collaboration models
        importlib.import_module("app.models.project")
        importlib.import_module("app.models.sharing")
        importlib.import_module("app.models.annotation")

        try:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception as e:
            settings = get_settings()
            message = (
                'PostgreSQL extension "vector" (pgvector) is not available on this database. '
                "Use docker-compose (pgvector/pgvector image) or install pgvector in your Postgres server."
            )
            if settings.environment == "production":
                raise RuntimeError(message) from e
            raise RuntimeError(message) from e
