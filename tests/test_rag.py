from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_rag_retrieval_orders_by_vector_distance(db_session):
    from app.models.document import Document, DocumentChunk
    from app.repositories.embedding_repo import EmbeddingRepository

    doc = Document(filename="prd.md")
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add_all(
        [
            DocumentChunk(document_id=doc.id, chunk_index=0, content="near", embedding=[0.0] * 1536),
            DocumentChunk(document_id=doc.id, chunk_index=1, content="far", embedding=[10.0] * 1536),
        ]
    )
    await db_session.commit()

    repo = EmbeddingRepository(db_session)
    results = await repo.vector_search(document_id=doc.id, query_embedding=[0.0] * 1536, top_k=2)
    assert [r.content for r in results] == ["near", "far"]
