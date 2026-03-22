from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.repositories.annotation_repo import AnnotationRepository


router = APIRouter(prefix="/api/annotations", tags=["annotations"])


class AnnotationCreate(BaseModel):
    target_type: str  # document, chunk, message, response
    target_id: str
    content: str
    parent_id: str | None = None


class AnnotationUpdate(BaseModel):
    content: str


class AnnotationResponse(BaseModel):
    id: str
    author_id: str
    author_email: str | None = None
    target_type: str
    target_id: str
    content: str
    parent_id: str | None
    reply_count: int = 0
    created_at: str
    updated_at: str


class AnnotationWithReplies(BaseModel):
    id: str
    author_id: str
    author_email: str | None = None
    target_type: str
    target_id: str
    content: str
    parent_id: str | None
    replies: list[AnnotationResponse]
    created_at: str
    updated_at: str


class AnnotationListResponse(BaseModel):
    annotations: list[AnnotationWithReplies]
    total: int


@router.post("", response_model=AnnotationResponse, status_code=201)
async def create_annotation(
    annotation_data: AnnotationCreate,
    _perm=Depends(require_permission("annotations", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> AnnotationResponse:
    """Create a new annotation."""
    user = await get_current_user(session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    # Validate target_type
    valid_types = {"document", "chunk", "message", "response"}
    if annotation_data.target_type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid target_type. Must be one of: {', '.join(valid_types)}"
        )

    repo = AnnotationRepository(session)

    # If this is a reply, verify parent exists
    parent_uuid = None
    if annotation_data.parent_id:
        parent_uuid = uuid.UUID(annotation_data.parent_id)
        parent = await repo.get_annotation(parent_uuid)
        if parent is None:
            raise HTTPException(
                status_code=404, detail="Parent annotation not found")

    annotation = await repo.create_annotation(
        author_id=user.id,
        target_type=annotation_data.target_type,
        target_id=uuid.UUID(annotation_data.target_id),
        content=annotation_data.content,
        parent_id=parent_uuid,
    )

    return AnnotationResponse(
        id=str(annotation.id),
        author_id=str(annotation.author_id),
        author_email=user.email,
        target_type=annotation.target_type,
        target_id=str(annotation.target_id),
        content=annotation.content,
        parent_id=str(annotation.parent_id) if annotation.parent_id else None,
        reply_count=len(annotation.replies) if annotation.replies else 0,
        created_at=annotation.created_at.isoformat(),
        updated_at=annotation.updated_at.isoformat(),
    )


@router.get("", response_model=AnnotationListResponse)
async def list_annotations(
    target_type: str | None = Query(None, description="Filter by target type"),
    target_id: str | None = Query(None, description="Filter by target ID"),
    _perm=Depends(require_permission("annotations", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> AnnotationListResponse:
    """
    List annotations, optionally filtered by target.
    When target_type and target_id are provided, returns annotations for that target
    with nested replies.
    """
    repo = AnnotationRepository(session)

    if target_type and target_id:
        # Get annotations for specific target with replies
        annotations = await repo.get_annotations_with_replies(
            target_type=target_type,
            target_id=uuid.UUID(target_id),
        )

        # Organize into tree structure (top-level + replies)
        top_level = [a for a in annotations if a.parent_id is None]
        replies_map: dict[uuid.UUID, list] = {}

        for annotation in annotations:
            if annotation.parent_id:
                if annotation.parent_id not in replies_map:
                    replies_map[annotation.parent_id] = []
                replies_map[annotation.parent_id].append(annotation)

        result = []
        for annotation in top_level:
            replies = replies_map.get(annotation.id, [])
            result.append(AnnotationWithReplies(
                id=str(annotation.id),
                author_id=str(annotation.author_id),
                author_email=annotation.author.email if annotation.author else None,
                target_type=annotation.target_type,
                target_id=str(annotation.target_id),
                content=annotation.content,
                parent_id=str(
                    annotation.parent_id) if annotation.parent_id else None,
                replies=[
                    AnnotationResponse(
                        id=str(r.id),
                        author_id=str(r.author_id),
                        author_email=r.author.email if r.author else None,
                        target_type=r.target_type,
                        target_id=str(r.target_id),
                        content=r.content,
                        parent_id=str(r.parent_id) if r.parent_id else None,
                        reply_count=0,
                        created_at=r.created_at.isoformat(),
                        updated_at=r.updated_at.isoformat(),
                    )
                    for r in replies
                ],
                created_at=annotation.created_at.isoformat(),
                updated_at=annotation.updated_at.isoformat(),
            ))

        return AnnotationListResponse(annotations=result, total=len(result))
    else:
        # List all annotations (for user's own annotations)
        annotations = await repo.list_annotations(include_replies=False)
        return AnnotationListResponse(
            annotations=[
                AnnotationWithReplies(
                    id=str(a.id),
                    author_id=str(a.author_id),
                    author_email=a.author.email if a.author else None,
                    target_type=a.target_type,
                    target_id=str(a.target_id),
                    content=a.content,
                    parent_id=str(a.parent_id) if a.parent_id else None,
                    replies=[],
                    created_at=a.created_at.isoformat(),
                    updated_at=a.updated_at.isoformat(),
                )
                for a in annotations
            ],
            total=len(annotations),
        )


@router.get("/{annotation_id}", response_model=AnnotationResponse)
async def get_annotation(
    annotation_id: uuid.UUID,
    _perm=Depends(require_permission("annotations", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> AnnotationResponse:
    """Get a specific annotation."""
    repo = AnnotationRepository(session)
    annotation = await repo.get_annotation(annotation_id)

    if annotation is None:
        raise HTTPException(status_code=404, detail="Annotation not found")

    return AnnotationResponse(
        id=str(annotation.id),
        author_id=str(annotation.author_id),
        author_email=annotation.author.email if annotation.author else None,
        target_type=annotation.target_type,
        target_id=str(annotation.target_id),
        content=annotation.content,
        parent_id=str(annotation.parent_id) if annotation.parent_id else None,
        reply_count=len(annotation.replies) if annotation.replies else 0,
        created_at=annotation.created_at.isoformat(),
        updated_at=annotation.updated_at.isoformat(),
    )


@router.put("/{annotation_id}", response_model=AnnotationResponse)
async def update_annotation(
    annotation_id: uuid.UUID,
    update_data: AnnotationUpdate,
    _perm=Depends(require_permission("annotations", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> AnnotationResponse:
    """Update an annotation."""
    repo = AnnotationRepository(session)
    annotation = await repo.update_annotation(annotation_id, update_data.content)

    if annotation is None:
        raise HTTPException(status_code=404, detail="Annotation not found")

    return AnnotationResponse(
        id=str(annotation.id),
        author_id=str(annotation.author_id),
        author_email=annotation.author.email if annotation.author else None,
        target_type=annotation.target_type,
        target_id=str(annotation.target_id),
        content=annotation.content,
        parent_id=str(annotation.parent_id) if annotation.parent_id else None,
        reply_count=len(annotation.replies) if annotation.replies else 0,
        created_at=annotation.created_at.isoformat(),
        updated_at=annotation.updated_at.isoformat(),
    )


@router.delete("/{annotation_id}", status_code=204, response_model=None)
async def delete_annotation(
    annotation_id: uuid.UUID,
    _perm=Depends(require_permission("annotations", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    """Delete an annotation and all its replies."""
    repo = AnnotationRepository(session)
    deleted = await repo.delete_annotation(annotation_id)

    if not deleted:
        raise HTTPException(status_code=404, detail="Annotation not found")


@router.get("/target/{target_type}/{target_id}/count")
async def count_annotations(
    target_type: str,
    target_id: uuid.UUID,
    _perm=Depends(require_permission("annotations", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    """Get the count of annotations for a specific target."""
    repo = AnnotationRepository(session)
    count = await repo.count_annotations(target_type, str(target_id))
    return {"count": count}
