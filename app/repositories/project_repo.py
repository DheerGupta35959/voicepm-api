from __future__ import annotations

import uuid

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.document import Document
from app.models.message import Conversation


class ProjectRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_project(
        self,
        name: str,
        owner_id: uuid.UUID,
        description: str | None = None,
    ) -> Project:
        project = Project(
            name=name,
            owner_id=owner_id,
            description=description,
        )
        self._session.add(project)
        await self._session.commit()
        await self._session.refresh(project)
        return project

    async def get_project(self, project_id: uuid.UUID) -> Project | None:
        result = await self._session.execute(
            select(Project).where(Project.id == project_id)
        )
        return result.scalar_one_or_none()

    async def list_projects(
        self,
        owner_id: uuid.UUID | None = None,
        limit: int = 50,
    ) -> list[Project]:
        query = select(Project)
        if owner_id is not None:
            query = query.where(Project.owner_id == owner_id)
        query = query.order_by(Project.updated_at.desc()).limit(limit)
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def update_project(
        self,
        project_id: uuid.UUID,
        name: str | None = None,
        description: str | None = None,
    ) -> Project | None:
        project = await self.get_project(project_id)
        if project is None:
            return None
        if name is not None:
            project.name = name
        if description is not None:
            project.description = description
        await self._session.commit()
        await self._session.refresh(project)
        return project

    async def delete_project(self, project_id: uuid.UUID) -> bool:
        project = await self.get_project(project_id)
        if project is None:
            return False
        await self._session.delete(project)
        await self._session.commit()
        return True

    async def add_document_to_project(
        self,
        project_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> Document | None:
        document = await self._session.execute(
            select(Document).where(Document.id == document_id)
        )
        document = document.scalar_one_or_none()
        if document is None:
            return None
        document.project_id = project_id
        await self._session.commit()
        await self._session.refresh(document)
        return document

    async def remove_document_from_project(
        self,
        project_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> bool:
        result = await self._session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.project_id == project_id,
            )
        )
        document = result.scalar_one_or_none()
        if document is None:
            return False
        document.project_id = None
        await self._session.commit()
        return True

    async def get_project_conversations(
        self,
        project_id: uuid.UUID,
        limit: int = 100,
    ) -> list[Conversation]:
        result = await self._session.execute(
            select(Conversation)
            .where(Conversation.project_id == project_id)
            .order_by(Conversation.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_project_with_stats(self, project_id: uuid.UUID) -> dict | None:
        project = await self.get_project(project_id)
        if project is None:
            return None

        # Count documents
        docs_result = await self._session.execute(
            select(func.count(Document.id)).where(
                Document.project_id == project_id)
        )
        document_count = docs_result.scalar() or 0

        # Count conversations
        convs_result = await self._session.execute(
            select(func.count(Conversation.id)).where(
                Conversation.project_id == project_id
            )
        )
        conversation_count = convs_result.scalar() or 0

        return {
            "project": project,
            "document_count": document_count,
            "conversation_count": conversation_count,
        }
