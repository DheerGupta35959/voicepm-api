from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocketState

from app.core.config import Settings, get_settings
from app.core.database import get_async_sessionmaker
from app.core.redis import get_redis_client
from app.core.rbac import require_permission
from app.core.security import decode_token
from app.core.tenancy import get_tenant_session
from app.models.identity import User
from app.repositories.document_repo import DocumentRepository
from app.schemas.upload import DocumentListItem, UploadResponse
from app.workers.tasks import celery_worker_available, process_document


router = APIRouter(prefix="/api", tags=["documents"])


def _safe_extension(filename: str | None) -> str:
    if not filename:
        return ""
    return Path(filename).suffix.lower().lstrip(".")


async def _save_upload_file(file: UploadFile, destination: Path, max_bytes: int) -> None:
    size = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail="File too large (max 20MB).")
                out.write(chunk)
    finally:
        await file.close()


@router.post("/upload", response_model=UploadResponse)
async def upload_document(
    file: UploadFile = File(...),
    background_tasks: BackgroundTasks = None,
    _perm=Depends(require_permission("documents", "write")),
    session: AsyncSession = Depends(get_tenant_session),
    settings: Settings = Depends(get_settings),
) -> UploadResponse:
    ext = _safe_extension(file.filename)
    if ext not in settings.allowed_extensions:
        raise HTTPException(status_code=400, detail="Unsupported file type. Allowed: PDF, TXT, MD.")

    repo = DocumentRepository(session)
    document = await repo.create_document(filename=file.filename or "uploaded")

    stored_name = f"{document.id}_{Path(file.filename or 'file').name}"
    file_path = settings.upload_dir / stored_name
    try:
        await _save_upload_file(file, file_path, settings.max_upload_size_bytes())
        document = await repo.update_document_status(document.id, status="processing", progress=0, error_message=None) or document
        if celery_worker_available():
            process_document.delay(str(document.id), str(file_path))
        else:
            if settings.environment == "development":
                background_tasks.add_task(process_document, str(document.id), str(file_path))
            else:
                await repo.update_document_status(
                    document.id,
                    status="failed",
                    progress=document.progress,
                    error_message="Background worker offline.",
                )
                raise HTTPException(status_code=503, detail="Background worker offline.")
    except HTTPException:
        await repo.update_document_status(document.id, status="failed", progress=document.progress, error_message="Upload failed.")
        raise
    except Exception:
        await repo.update_document_status(
            document.id,
            status="failed",
            progress=document.progress,
            error_message="Background queue unavailable.",
        )
        raise HTTPException(status_code=503, detail="Background queue unavailable.")

    return UploadResponse(documentId=document.id, status=document.status, progress=document.progress)


@router.get("/documents", response_model=list[DocumentListItem])
async def list_documents(
    _perm=Depends(require_permission("documents", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[DocumentListItem]:
    repo = DocumentRepository(session)
    docs = await repo.list_documents()
    return [DocumentListItem.model_validate(d, from_attributes=True) for d in docs]


@router.websocket("/ws/documents")
async def documents_ws(websocket: WebSocket) -> None:
    tenant_id_raw = websocket.query_params.get("tenantId")
    token = websocket.query_params.get("token")
    if not tenant_id_raw or not token:
        await websocket.close(code=4400)
        return

    try:
        tenant_id = uuid.UUID(tenant_id_raw)
    except ValueError:
        await websocket.close(code=4400)
        return

    settings = get_settings()
    try:
        payload = decode_token(token, settings)
    except ValueError:
        await websocket.close(code=4401)
        return

    token_type = payload.get("type") or payload.get("typ")
    if token_type != "access":
        await websocket.close(code=4401)
        return

    try:
        token_tenant_id = uuid.UUID(str(payload.get("tid")))
        user_id = uuid.UUID(str(payload.get("sub")))
    except Exception:
        await websocket.close(code=4401)
        return

    if token_tenant_id != tenant_id:
        await websocket.close(code=4401)
        return

    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        session.info["tenant_id"] = tenant_id
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return

        await websocket.accept()

        repo = DocumentRepository(session)
        docs = await repo.list_documents()
        snapshot = [
            DocumentListItem.model_validate(d, from_attributes=True).model_dump(by_alias=True, mode="json") for d in docs
        ]
        await websocket.send_json({"type": "snapshot", "documents": snapshot})

    redis_client = get_redis_client()
    pubsub = redis_client.pubsub()
    channel = f"voicepm:tenant:{tenant_id}:documents"
    await pubsub.subscribe(channel)
    try:
        while True:
            if websocket.client_state != WebSocketState.CONNECTED:
                return
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None:
                await asyncio.sleep(0.05)
                continue
            if message.get("type") != "message":
                continue
            raw = message.get("data")
            if not raw:
                continue
            try:
                doc = json.loads(raw)
            except Exception:
                continue
            try:
                await websocket.send_json({"type": "update", "document": doc})
            except WebSocketDisconnect:
                return
    finally:
        try:
            await pubsub.unsubscribe(channel)
        except Exception:
            pass
        try:
            await pubsub.close()
        except Exception:
            pass
