from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.asyncio
async def test_upload_endpoint_enqueues_job(client, monkeypatch):
    from app.api import upload as upload_module
    from app.core.config import get_settings

    calls: list[tuple[str, str]] = []

    def fake_delay(document_id: str, file_path: str):
        calls.append((document_id, file_path))

    monkeypatch.setattr(upload_module.process_document, "delay", fake_delay)

    payload = b"Hello VoicePM"
    resp = await client.post(
        "/api/upload",
        files={"file": ("spec.md", payload, "text/markdown")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["progress"] == 0
    assert "documentId" in body

    assert len(calls) == 1
    doc_id, file_path = calls[0]
    assert doc_id == body["documentId"]

    settings = get_settings()
    stored = Path(file_path)
    assert stored.exists()
    assert str(stored).startswith(str(settings.upload_dir))
