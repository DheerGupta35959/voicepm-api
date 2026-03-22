from __future__ import annotations

import uuid

from sqlalchemy import select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.message import Conversation, Message
from app.models.sharing import DocumentShare
from app.models.identity import UserTeam


class DocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_document(self, filename: str, owner_id: uuid.UUID | None = None) -> Document:
        document = Document(filename=filename, owner_id=owner_id)
        self._session.add(document)
        await self._session.commit()
        await self._session.refresh(document)
        return document

    async def list_documents(
        self,
        include_shared: bool = False,
        user_id: uuid.UUID | None = None,
    ) -> list[Document]:
        """
        List documents, optionally including shared documents.
        If include_shared=True and user_id is provided, includes documents
        shared directly with the user or with teams they belong to.
        """
        if not include_shared or user_id is None:
            result = await self._session.execute(
                select(Document).order_by(Document.created_at.desc())
            )
            return list(result.scalars().all())

        # Get user's team IDs
        teams_result = await self._session.execute(
            select(UserTeam.team_id).where(UserTeam.user_id == user_id)
        )
        team_ids = [row[0] for row in teams_result.fetchall()]

        # Get documents owned by user OR shared with user or their teams
        result = await self._session.execute(
            select(Document)
            .outerjoin(
                DocumentShare,
                and_(
                    DocumentShare.document_id == Document.id,
                    or_(
                        DocumentShare.shared_with_user_id == user_id,
                        DocumentShare.team_id.in_(
                            team_ids) if team_ids else False,
                    ),
                ),
            )
            .where(
                or_(
                    Document.owner_id == user_id,
                    DocumentShare.id.isnot(None),
                )
            )
            .distinct()
            .order_by(Document.updated_at.desc())
        )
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

    async def update_document_visibility(
        self,
        document_id: uuid.UUID,
        visibility: str,
    ) -> Document | None:
        document = await self.get_document(document_id)
        if document is None:
            return None
        document.visibility = visibility
        await self._session.commit()
        await self._session.refresh(document)
        return document

    async def create_conversation(self, document_id: uuid.UUID, project_id: uuid.UUID | None = None) -> Conversation:
        conversation = Conversation(
            document_id=document_id, project_id=project_id)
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

    async def list_conversations(self, document_id: uuid.UUID | None = None, project_id: uuid.UUID | None = None, limit: int = 10) -> list[Conversation]:
        query = select(Conversation)
        if document_id is not None:
            query = query.where(Conversation.document_id == document_id)
        if project_id is not None:
            query = query.where(Conversation.project_id == project_id)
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
