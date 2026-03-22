from __future__ import annotations

import uuid

from sqlalchemy import select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sharing import DocumentShare
from app.models.document import Document
from app.models.identity import Team, UserTeam


class SharingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def share_document(
        self,
        document_id: uuid.UUID,
        shared_by_user_id: uuid.UUID,
        permission: str = "view",
        shared_with_user_id: uuid.UUID | None = None,
        team_id: uuid.UUID | None = None,
    ) -> DocumentShare:
        share = DocumentShare(
            document_id=document_id,
            shared_by_user_id=shared_by_user_id,
            permission=permission,
            shared_with_user_id=shared_with_user_id,
            team_id=team_id,
        )
        self._session.add(share)
        await self._session.commit()
        await self._session.refresh(share)
        return share

    async def get_share(self, share_id: uuid.UUID) -> DocumentShare | None:
        result = await self._session.execute(
            select(DocumentShare).where(DocumentShare.id == share_id)
        )
        return result.scalar_one_or_none()

    async def list_document_shares(
        self,
        document_id: uuid.UUID,
    ) -> list[DocumentShare]:
        result = await self._session.execute(
            select(DocumentShare)
            .where(DocumentShare.document_id == document_id)
            .order_by(DocumentShare.created_at.desc())
        )
        return list(result.scalars().all())

    async def list_shared_documents(
        self,
        user_id: uuid.UUID,
        include_teams: bool = True,
    ) -> list[Document]:
        """
        List all documents shared with a specific user.
        This includes:
        - Documents shared directly with the user
        - Documents shared with teams the user belongs to
        """
        # Get teams user belongs to
        team_ids: list[uuid.UUID] = []
        if include_teams:
            teams_result = await self._session.execute(
                select(Team.id)
                .join(UserTeam, Team.id == UserTeam.team_id)
                .where(UserTeam.user_id == user_id)
            )
            team_ids = [row[0] for row in teams_result.fetchall()]

        # Get shares for user or their teams
        shares_query = select(DocumentShare.document_id).where(
            or_(
                DocumentShare.shared_with_user_id == user_id,
                DocumentShare.team_id.in_(team_ids) if team_ids else False,
            )
        )
        shares_result = await self._session.execute(shares_query)
        document_ids = [row[0] for row in shares_result.fetchall()]

        if not document_ids:
            return []

        # Get documents
        docs_result = await self._session.execute(
            select(Document)
            .where(Document.id.in_(document_ids))
            .order_by(Document.updated_at.desc())
        )
        return list(docs_result.scalars().all())

    async def update_share_permission(
        self,
        share_id: uuid.UUID,
        permission: str,
    ) -> DocumentShare | None:
        share = await self.get_share(share_id)
        if share is None:
            return None
        share.permission = permission
        await self._session.commit()
        await self._session.refresh(share)
        return share

    async def remove_share(self, share_id: uuid.UUID) -> bool:
        share = await self.get_share(share_id)
        if share is None:
            return False
        await self._session.delete(share)
        await self._session.commit()
        return True

    async def remove_all_shares_for_document(
        self,
        document_id: uuid.UUID,
    ) -> int:
        """Remove all shares for a document. Returns count of removed shares."""
        result = await self._session.execute(
            select(DocumentShare).where(
                DocumentShare.document_id == document_id)
        )
        shares = list(result.scalars().all())
        count = len(shares)
        for share in shares:
            await self._session.delete(share)
        await self._session.commit()
        return count

    async def check_user_can_access(
        self,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> tuple[bool, str | None]:
        """
        Check if a user can access a document.
        Returns (can_access, permission_level).
        """
        # Check if user owns the document
        doc_result = await self._session.execute(
            select(Document).where(Document.id == document_id)
        )
        document = doc_result.scalar_one_or_none()
        if document is None:
            return False, None

        # Owner always has full access
        if document.owner_id == user_id:
            return True, "owner"

        # Get user's teams
        teams_result = await self._session.execute(
            select(Team.id)
            .join(UserTeam, Team.id == UserTeam.team_id)
            .where(UserTeam.user_id == user_id)
        )
        team_ids = [row[0] for row in teams_result.fetchall()]

        # Check direct share
        direct_result = await self._session.execute(
            select(DocumentShare).where(
                DocumentShare.document_id == document_id,
                DocumentShare.shared_with_user_id == user_id,
            )
        )
        direct_share = direct_result.scalar_one_or_none()
        if direct_share:
            return True, direct_share.permission

        # Check team shares
        if team_ids:
            team_result = await self._session.execute(
                select(DocumentShare).where(
                    DocumentShare.document_id == document_id,
                    DocumentShare.team_id.in_(team_ids),
                )
            )
            team_share = team_result.scalar_one_or_none()
            if team_share:
                return True, team_share.permission

        return False, None

    async def get_share_for_user_or_team(
        self,
        document_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
        team_id: uuid.UUID | None = None,
    ) -> DocumentShare | None:
        """Get a specific share by document and user/team."""
        query = select(DocumentShare).where(
            DocumentShare.document_id == document_id)
        if user_id:
            query = query.where(DocumentShare.shared_with_user_id == user_id)
        elif team_id:
            query = query.where(DocumentShare.team_id == team_id)
        else:
            return None
        result = await self._session.execute(query)
        return result.scalar_one_or_none()
