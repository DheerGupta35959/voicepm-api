from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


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
        pool_pre_ping=True,
        future=True,
    )
    return _async_engine


def get_async_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _async_sessionmaker
    if _async_sessionmaker is not None:
        return _async_sessionmaker
    _async_sessionmaker = async_sessionmaker(get_async_engine(), expire_on_commit=False)
    return _async_sessionmaker


async def get_db_session() -> AsyncIterator[AsyncSession]:
    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        yield session


def get_sync_engine() -> Engine:
    global _sync_engine
    if _sync_engine is not None:
        return _sync_engine

    settings = get_settings()
    _sync_engine = create_engine(
        settings.database_url_sync,
        pool_pre_ping=True,
        future=True,
    )
    return _sync_engine


def get_sync_connection() -> Iterator[Engine]:
    yield get_sync_engine()


async def init_db() -> None:
    engine = get_async_engine()
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_chunks_document_id ON document_chunks (document_id)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages (conversation_id)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_document_id ON conversations (document_id)"))
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_ivfflat "
                "ON document_chunks USING ivfflat (embedding vector_l2_ops) WITH (lists = 100)"
            )
        )
