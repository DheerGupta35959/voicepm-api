from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document_note import DocumentNote


class DocumentNoteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_note(
        self,
        document_id: uuid.UUID,
        content: str,
        page_reference: int | None = None,
    ) -> DocumentNote:
        note = DocumentNote(
            document_id=document_id,
            content=content,
            page_reference=page_reference,
        )
        self._session.add(note)
        await self._session.commit()
        await self._session.refresh(note)
        return note

    async def list_notes(self, document_id: uuid.UUID) -> list[DocumentNote]:
        result = await self._session.execute(
            select(DocumentNote)
            .where(DocumentNote.document_id == document_id)
            .order_by(DocumentNote.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_note(self, note_id: uuid.UUID) -> DocumentNote | None:
        result = await self._session.execute(
            select(DocumentNote).where(DocumentNote.id == note_id)
        )
        return result.scalar_one_or_none()

    async def update_note(
        self,
        note_id: uuid.UUID,
        content: str | None = None,
        page_reference: int | None = None,
    ) -> DocumentNote | None:
        note = await self.get_note(note_id)
        if note is None:
            return None
        if content is not None:
            note.content = content
        if page_reference is not None:
            note.page_reference = page_reference
        await self._session.commit()
        await self._session.refresh(note)
        return note

    async def delete_note(self, note_id: uuid.UUID) -> bool:
        """Delete a note by ID. Returns True if deleted, False if not found."""
        note = await self.get_note(note_id)
        if note is None:
            return False
        await self._session.delete(note)
        await self._session.commit()
        return True
