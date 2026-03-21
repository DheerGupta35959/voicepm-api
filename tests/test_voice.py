from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_voice_transcribe_endpoint(client, monkeypatch):
    from app.services.voice_service import VoiceService

    async def fake_transcribe(self: VoiceService, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        assert audio_bytes
        return "transcribed"

    monkeypatch.setattr(VoiceService, "transcribe_audio", fake_transcribe)

    resp = await client.post(
        "/api/voice/transcribe",
        files={"audio": ("a.wav", b"RIFF....", "audio/wav")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["text"] == "transcribed"


@pytest.mark.asyncio
async def test_voice_query_endpoint(client, db_session, monkeypatch):
    from app.models.document import Document, DocumentChunk
    from app.services.embedding_service import EmbeddingService
    from app.services.llm_service import LlmRagResult, LlmService
    from app.services.voice_service import VoiceService

    async def fake_transcribe(self: VoiceService, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        return "What is in the doc?"

    async def fake_embed_query(self: EmbeddingService, text: str) -> list[float]:
        return [0.0] * 1536

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(answer="voice-answer", structuredOutput=None)

    monkeypatch.setattr(VoiceService, "transcribe_audio", fake_transcribe)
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
            content="Doc content",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    resp = await client.post(
        "/api/voice/query",
        data={"documentId": str(doc.id)},
        files={"audio": ("a.wav", b"RIFF....", "audio/wav")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transcription"] == "What is in the doc?"
    assert body["answer"] == "voice-answer"


@pytest.mark.asyncio
async def test_empty_audio_returns_400(client, monkeypatch):
    """Test that empty audio files return a proper 400 error with user-friendly message."""
    from app.services.voice_service import VoiceService, EmptyAudioError

    async def fake_transcribe_empty(self: VoiceService, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        if not audio_bytes:
            raise EmptyAudioError(
                "No audio data provided. Please ensure your microphone is recording and try again."
            )
        return "transcribed"

    monkeypatch.setattr(VoiceService, "transcribe_audio", fake_transcribe_empty)

    resp = await client.post(
        "/api/voice/transcribe",
        files={"audio": ("empty.wav", b"", "audio/wav")},
    )
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["detail"]["error"] == "empty_audio"
    assert "microphone" in body["detail"]["message"].lower()
    # Ensure no internal details are exposed to user
    assert "api" not in body["detail"]["message"].lower()
    assert "key" not in body["detail"]["message"].lower()


@pytest.mark.asyncio
async def test_empty_audio_logs_warning(client, monkeypatch, caplog):
    """Test that empty audio incidents are properly logged."""
    import logging
    from app.services.voice_service import VoiceService, EmptyAudioError

    async def fake_transcribe_empty(self: VoiceService, audio_bytes: bytes, filename: str, content_type: str | None) -> str:
        if not audio_bytes:
            raise EmptyAudioError(
                "No audio data provided. Please ensure your microphone is recording and try again."
            )
        return "transcribed"

    monkeypatch.setattr(VoiceService, "transcribe_audio", fake_transcribe_empty)

    resp = await client.post(
        "/api/voice/transcribe",
        files={"audio": ("empty.wav", b"", "audio/wav")},
    )
    assert resp.status_code == 400
    # Check that a warning was logged
    assert any("Empty audio received" in record.message for record in caplog.records if record.levelno == logging.WARNING)
