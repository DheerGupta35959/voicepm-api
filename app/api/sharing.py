from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.sharing_repo import SharingRepository
from app.repositories.document_repo import DocumentRepository


router = APIRouter(prefix="/api/documents", tags=["sharing"])


class ShareRequest(BaseModel):
    shared_with_user_id: str | None = None
    team_id: str | None = None
    permission: str = "view"  # view, comment, edit


class ShareResponse(BaseModel):
    id: str
    document_id: str
    shared_by_user_id: str
    shared_by_email: str | None = None
    shared_with_user_id: str | None = None
    shared_with_email: str | None = None
    team_id: str | None = None
    team_name: str | None = None
    permission: str
    created_at: str


class ShareUpdateRequest(BaseModel):
    permission: str


class SharedDocumentResponse(BaseModel):
    id: str
    filename: str
    status: str
    owner_id: str | None
    visibility: str
    created_at: str
    updated_at: str


class SharedDocumentsListResponse(BaseModel):
    documents: list[SharedDocumentResponse]
    total: int


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    return uuid.UUID(value)


@router.post("/{document_id}/share", response_model=ShareResponse, status_code=201)
async def share_document(
    document_id: uuid.UUID,
    share_request: ShareRequest,
    _perm=Depends(require_permission("sharing", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ShareResponse:
    """Share a document with a user or team."""
    user = await get_current_user(session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    # Validate permission
    valid_permissions = {"view", "comment", "edit"}
    if share_request.permission not in valid_permissions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid permission. Must be one of: {', '.join(valid_permissions)}"
        )

    # Validate that at least one of user_id or team_id is provided
    shared_with_uuid = _uuid_or_none(share_request.shared_with_user_id)
    team_uuid = _uuid_or_none(share_request.team_id)
    if shared_with_uuid is None and team_uuid is None:
        raise HTTPException(
            status_code=400,
            detail="Either shared_with_user_id or team_id must be provided"
        )

    # Verify document exists
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    # Check if already shared with this user/team
    sharing_repo = SharingRepository(session)
    existing = await sharing_repo.get_share_for_user_or_team(
        document_id=document_id,
        user_id=shared_with_uuid,
        team_id=team_uuid,
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail="Document is already shared with this user or team"
        )

    # Create share
    share = await sharing_repo.share_document(
        document_id=document_id,
        shared_by_user_id=user.id,
        permission=share_request.permission,
        shared_with_user_id=shared_with_uuid,
        team_id=team_uuid,
    )

    # Update document visibility
    await doc_repo.update_document_visibility(document_id, "shared")

    return ShareResponse(
        id=str(share.id),
        document_id=str(share.document_id),
        shared_by_user_id=str(share.shared_by_user_id),
        shared_by_email=user.email,
        shared_with_user_id=str(
            share.shared_with_user_id) if share.shared_with_user_id else None,
        shared_with_email=share.shared_with_user.email if share.shared_with_user else None,
        team_id=str(share.team_id) if share.team_id else None,
        team_name=share.team.name if share.team else None,
        permission=share.permission,
        created_at=share.created_at.isoformat(),
    )


@router.get("/{document_id}/shares")
async def list_document_shares(
    document_id: uuid.UUID,
    _perm=Depends(require_permission("sharing", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    """List all shares for a document."""
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    sharing_repo = SharingRepository(session)
    shares = await sharing_repo.list_document_shares(document_id)

    share_responses = []
    for share in shares:
        share_responses.append(ShareResponse(
            id=str(share.id),
            document_id=str(share.document_id),
            shared_by_user_id=str(share.shared_by_user_id),
            shared_by_email=share.shared_by_user.email if share.shared_by_user else None,
            shared_with_user_id=str(
                share.shared_with_user_id) if share.shared_with_user_id else None,
            shared_with_email=share.shared_with_user.email if share.shared_with_user else None,
            team_id=str(share.team_id) if share.team_id else None,
            team_name=share.team.name if share.team else None,
            permission=share.permission,
            created_at=share.created_at.isoformat(),
        ))

    return {"shares": share_responses, "total": len(share_responses)}


@router.put("/{document_id}/share/{share_id}", response_model=ShareResponse)
async def update_share_permission(
    document_id: uuid.UUID,
    share_id: uuid.UUID,
    update_request: ShareUpdateRequest,
    _perm=Depends(require_permission("sharing", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ShareResponse:
    """Update the permission for a share."""
    valid_permissions = {"view", "comment", "edit"}
    if update_request.permission not in valid_permissions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid permission. Must be one of: {', '.join(valid_permissions)}"
        )

    sharing_repo = SharingRepository(session)
    share = await sharing_repo.update_share_permission(share_id, update_request.permission)

    if share is None:
        raise HTTPException(status_code=404, detail="Share not found")

    return ShareResponse(
        id=str(share.id),
        document_id=str(share.document_id),
        shared_by_user_id=str(share.shared_by_user_id),
        shared_by_email=share.shared_by_user.email if share.shared_by_user else None,
        shared_with_user_id=str(
            share.shared_with_user_id) if share.shared_with_user_id else None,
        shared_with_email=share.shared_with_user.email if share.shared_with_user else None,
        team_id=str(share.team_id) if share.team_id else None,
        team_name=share.team.name if share.team else None,
        permission=share.permission,
        created_at=share.created_at.isoformat(),
    )


@router.delete("/{document_id}/share/{share_id}", status_code=204, response_model=None)
async def remove_share(
    document_id: uuid.UUID,
    share_id: uuid.UUID,
    _perm=Depends(require_permission("sharing", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    """Remove a share."""
    sharing_repo = SharingRepository(session)
    deleted = await sharing_repo.remove_share(share_id)

    if not deleted:
        raise HTTPException(status_code=404, detail="Share not found")


@router.get("/shared", response_model=SharedDocumentsListResponse)
async def list_shared_with_me(
    _perm=Depends(require_permission("sharing", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> SharedDocumentsListResponse:
    """List documents shared with the current user."""
    user = await get_current_user(session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    sharing_repo = SharingRepository(session)
    documents = await sharing_repo.list_shared_documents(user.id)

    doc_responses = []
    for doc in documents:
        doc_responses.append(SharedDocumentResponse(
            id=str(doc.id),
            filename=doc.filename,
            status=doc.status,
            owner_id=str(doc.owner_id) if doc.owner_id else None,
            visibility=doc.visibility.value if hasattr(
                doc.visibility, 'value') else str(doc.visibility),
            created_at=doc.created_at.isoformat(),
            updated_at=doc.updated_at.isoformat(),
        ))

    return SharedDocumentsListResponse(documents=doc_responses, total=len(doc_responses))
