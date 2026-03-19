from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.message import Conversation, Message


class DocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_document(self, filename: str) -> Document:
        document = Document(filename=filename)
        self._session.add(document)
        await self._session.commit()
        await self._session.refresh(document)
        return document

    async def list_documents(self) -> list[Document]:
        result = await self._session.execute(select(Document).order_by(Document.created_at.desc()))
        return list(result.scalars().all())

    async def get_document(self, document_id: uuid.UUID) -> Document | None:
        result = await self._session.execute(select(Document).where(Document.id == document_id))
        return result.scalar_one_or_none()

    async def update_document_status(
        self,
        document_id: uuid.UUID,
        *,
        status: str | None = None,
        progress: int | None = None,
        error_message: str | None = None,
    ) -> Document | None:
        document = await self.get_document(document_id)
        if document is None:
            return None
        if status is not None:
            document.status = status
        if progress is not None:
            document.progress = progress
        document.error_message = error_message
        await self._session.commit()
        await self._session.refresh(document)
        return document

    async def create_conversation(self, document_id: uuid.UUID) -> Conversation:
        conversation = Conversation(document_id=document_id)
        self._session.add(conversation)
        await self._session.commit()
        await self._session.refresh(conversation)
        return conversation

    async def get_conversation(self, conversation_id: uuid.UUID) -> Conversation | None:
        result = await self._session.execute(select(Conversation).where(Conversation.id == conversation_id))
        return result.scalar_one_or_none()

    async def add_message(self, conversation_id: uuid.UUID, role: str, content: str) -> Message:
        message = Message(conversation_id=conversation_id,
                          role=role, content=content)
        self._session.add(message)
        await self._session.commit()
        await self._session.refresh(message)
        return message

    async def list_messages(self, conversation_id: uuid.UUID) -> list[Message]:
        result = await self._session.execute(
            select(Message).where(Message.conversation_id ==
                                  conversation_id).order_by(Message.created_at.asc())
        )
        return list(result.scalars().all())

    async def list_conversations(self, document_id: uuid.UUID | None = None, limit: int = 10) -> list[Conversation]:
        query = select(Conversation)
        if document_id is not None:
            query = query.where(Conversation.document_id == document_id)
        query = query.order_by(Conversation.created_at.desc()).limit(limit)
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def delete_document(self, document_id: uuid.UUID) -> bool:
        """Delete a document by ID. Returns True if deleted, False if not found."""
        document = await self.get_document(document_id)
        if document is None:
            return False
        await self._session.delete(document)
        await self._session.commit()
        return True
