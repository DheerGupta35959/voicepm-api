from __future__ import annotations

import uuid

import pytest


@pytest.mark.asyncio
async def test_query_endpoint_returns_answer_and_persists_messages(client, db_session, monkeypatch):
    from app.models.document import Document, DocumentChunk
    from app.services.embedding_service import EmbeddingService
    from app.services.llm_service import LlmRagResult, LlmService

    async def fake_embed_query(self: EmbeddingService, text: str) -> list[float]:
        return [0.0] * 1536

    captured_prompt: dict[str, str] = {}

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        captured_prompt["prompt"] = prompt
        return LlmRagResult(answer="answer-from-llm", structuredOutput=None)

    monkeypatch.setattr(EmbeddingService, "embed_query", fake_embed_query)
    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Chunk A: login flow",
            embedding=[0.0] * 1536,
        )
    )
    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=1,
            content="Chunk B: pricing page",
            embedding=[1.0] * 1536,
        )
    )
    await db_session.commit()

    resp = await client.post(
        "/api/query",
        json={"documentId": str(doc.id), "message": "What is the login flow?", "conversationId": None},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert uuid.UUID(body["conversationId"])
    assert body["answer"] == "answer-from-llm"
    assert body["structuredOutput"] is None
    assert "Chunk A: login flow" in captured_prompt["prompt"]


@pytest.mark.asyncio
async def test_query_endpoint_blocks_chat_when_document_not_completed(client, db_session, monkeypatch):
    from app.models.document import Document
    from app.services.embedding_service import EmbeddingService
    from app.services.llm_service import LlmService

    async def fail_embed_query(self: EmbeddingService, text: str) -> list[float]:
        raise AssertionError("embed_query should not be called when the document has no chunks")

    async def fail_generate(self: LlmService, prompt: str):
        raise AssertionError("generate should not be called when the document has no chunks")

    monkeypatch.setattr(EmbeddingService, "embed_query", fail_embed_query)
    monkeypatch.setattr(LlmService, "generate", fail_generate)

    doc = Document(filename="prd.txt")
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    resp = await client.post(
        "/api/query",
        json={"documentId": str(doc.id), "message": "What is this doc about?", "conversationId": None},
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["detail"]["status"] in {"pending", "processing"}
    assert "processing" in body["detail"]["message"].lower()


@pytest.mark.asyncio
async def test_conversation_history_endpoint_returns_messages(client, db_session, monkeypatch):
    from app.models.document import Document, DocumentChunk
    from app.services.embedding_service import EmbeddingService
    from app.services.llm_service import LlmRagResult, LlmService

    async def fake_embed_query(self: EmbeddingService, text: str) -> list[float]:
        return [0.0] * 1536

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(answer="hi", structuredOutput=None)

    monkeypatch.setattr(EmbeddingService, "embed_query", fake_embed_query)
    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Context",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    resp = await client.post(
        "/api/query",
        json={"documentId": str(doc.id), "message": "Hello", "conversationId": None},
    )
    assert resp.status_code == 200, resp.text
    conversation_id = resp.json()["conversationId"]

    history = await client.get(f"/api/conversations/{conversation_id}")
    assert history.status_code == 200, history.text
    messages = history.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
