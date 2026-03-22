from __future__ import annotations

import uuid

from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.annotation import Annotation


class AnnotationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_annotation(
        self,
        author_id: uuid.UUID,
        target_type: str,
        target_id: uuid.UUID,
        content: str,
        parent_id: uuid.UUID | None = None,
    ) -> Annotation:
        annotation = Annotation(
            author_id=author_id,
            target_type=target_type,
            target_id=target_id,
            content=content,
            parent_id=parent_id,
        )
        self._session.add(annotation)
        await self._session.commit()
        await self._session.refresh(annotation)
        return annotation

    async def get_annotation(self, annotation_id: uuid.UUID) -> Annotation | None:
        result = await self._session.execute(
            select(Annotation).where(Annotation.id == annotation_id)
        )
        return result.scalar_one_or_none()

    async def list_annotations(
        self,
        target_type: str | None = None,
        target_id: uuid.UUID | None = None,
        include_replies: bool = True,
    ) -> list[Annotation]:
        """
        List annotations for a target.
        If include_replies=True, returns top-level annotations with their replies nested.
        """
        if target_type and target_id:
            query = select(Annotation).where(
                Annotation.target_type == target_type,
                Annotation.target_id == target_id,
            )
        else:
            query = select(Annotation)

        if include_replies:
            query = query.where(Annotation.parent_id.is_(None))

        query = query.order_by(Annotation.created_at.asc())
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def get_annotations_with_replies(
        self,
        target_type: str,
        target_id: uuid.UUID,
    ) -> list[Annotation]:
        """
        Get all annotations (top-level and replies) for a target,
        organized as a tree structure.
        """
        result = await self._session.execute(
            select(Annotation)
            .where(
                Annotation.target_type == target_type,
                Annotation.target_id == target_id,
            )
            .order_by(Annotation.created_at.asc())
        )
        return list(result.scalars().all())

    async def count_annotations(
        self,
        target_type: str | None = None,
        target_id: uuid.UUID | None = None,
    ) -> int:
        """Count annotations for a target."""
        query = select(Annotation)
        if target_type and target_id:
            query = query.where(
                Annotation.target_type == target_type,
                Annotation.target_id == target_id,
            )
        result = await self._session.execute(query)
        annotations = result.scalars().all()
        return len(annotations)

    async def update_annotation(
        self,
        annotation_id: uuid.UUID,
        content: str,
    ) -> Annotation | None:
        annotation = await self.get_annotation(annotation_id)
        if annotation is None:
            return None
        annotation.content = content
        await self._session.commit()
        await self._session.refresh(annotation)
        return annotation

    async def delete_annotation(self, annotation_id: uuid.UUID) -> bool:
        """Delete an annotation. Cascades to replies."""
        annotation = await self.get_annotation(annotation_id)
        if annotation is None:
            return False
        await self._session.delete(annotation)
        await self._session.commit()
        return True

    async def get_user_annotations(
        self,
        author_id: uuid.UUID,
        limit: int = 100,
    ) -> list[Annotation]:
        """Get all annotations created by a user."""
        result = await self._session.execute(
            select(Annotation)
            .where(Annotation.author_id == author_id)
            .order_by(Annotation.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
