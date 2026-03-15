from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import DocumentChunk


class EmbeddingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def has_chunks(self, document_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            select(DocumentChunk.id).where(DocumentChunk.document_id == document_id).limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def replace_document_chunks(
        self,
        document_id: uuid.UUID,
        chunks: list[tuple[int, str, list[float]]],
    ) -> None:
        tenant_id = self._session.info.get("tenant_id")
        if tenant_id is None:
            raise RuntimeError("Missing tenant context for document chunk replacement.")
        await self._session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id, DocumentChunk.tenant_id == tenant_id)
        )
        for chunk_index, content, embedding in chunks:
            self._session.add(
                DocumentChunk(
                    document_id=document_id,
                    chunk_index=chunk_index,
                    content=content,
                    embedding=embedding,
                )
            )
        await self._session.commit()

    async def vector_search(
        self,
        document_id: uuid.UUID,
        query_embedding: list[float],
        top_k: int,
    ) -> list[DocumentChunk]:
        result = await self._session.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.embedding.l2_distance(query_embedding))
            .limit(top_k)
        )
        return list(result.scalars().all())
