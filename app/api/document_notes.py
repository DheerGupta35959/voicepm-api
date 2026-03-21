from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.document_note_repo import DocumentNoteRepository
from app.repositories.document_repo import DocumentRepository
from app.schemas.document_note import (
    DocumentNoteCreate,
    DocumentNoteListResponse,
    DocumentNoteResponse,
    DocumentNoteUpdate,
)


router = APIRouter(prefix="/api", tags=["document-notes"])


@router.get("/documents/{document_id}/notes", response_model=DocumentNoteListResponse)
async def list_notes(
    document_id: uuid.UUID,
    _perm=Depends(require_permission("documents", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> DocumentNoteListResponse:
    """List all notes for a document."""
    # Verify document exists
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    repo = DocumentNoteRepository(session)
    notes = await repo.list_notes(document_id)
    return DocumentNoteListResponse(
        notes=[DocumentNoteResponse.model_validate(n) for n in notes],
        total=len(notes),
    )


@router.post("/documents/{document_id}/notes", response_model=DocumentNoteResponse, status_code=201)
async def create_note(
    document_id: uuid.UUID,
    note_data: DocumentNoteCreate,
    _perm=Depends(require_permission("documents", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> DocumentNoteResponse:
    """Create a new note for a document."""
    # Verify document exists
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    repo = DocumentNoteRepository(session)
    note = await repo.create_note(
        document_id=document_id,
        content=note_data.content,
        page_reference=note_data.page_reference,
    )
    return DocumentNoteResponse.model_validate(note)


@router.put("/notes/{note_id}", response_model=DocumentNoteResponse)
async def update_note(
    note_id: uuid.UUID,
    note_data: DocumentNoteUpdate,
    _perm=Depends(require_permission("documents", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> DocumentNoteResponse:
    """Update an existing note."""
    repo = DocumentNoteRepository(session)
    note = await repo.update_note(
        note_id=note_id,
        content=note_data.content,
        page_reference=note_data.page_reference,
    )
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return DocumentNoteResponse.model_validate(note)


@router.delete("/notes/{note_id}", status_code=204, response_model=None)
async def delete_note(
    note_id: uuid.UUID,
    _perm=Depends(require_permission("documents", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    """Delete a note."""
    repo = DocumentNoteRepository(session)
    deleted = await repo.delete_note(note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Note not found")
