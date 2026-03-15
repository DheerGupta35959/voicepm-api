from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.document_repo import DocumentRepository
from app.schemas.upload import DocumentListItem, UploadResponse
from app.workers.tasks import process_document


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
    await _save_upload_file(file, file_path, settings.max_upload_size_bytes())

    try:
        process_document.delay(str(document.id), str(file_path))
    except Exception:
        raise HTTPException(status_code=503, detail="Background queue unavailable.")
    return UploadResponse(documentId=document.id, status="processing")


@router.get("/documents", response_model=list[DocumentListItem])
async def list_documents(
    _perm=Depends(require_permission("documents", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[DocumentListItem]:
    repo = DocumentRepository(session)
    docs = await repo.list_documents()
    return [DocumentListItem.model_validate(d, from_attributes=True) for d in docs]
