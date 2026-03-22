from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.models.identity import User
from app.repositories.project_repo import ProjectRepository
from app.repositories.document_repo import DocumentRepository


router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class ProjectResponse(BaseModel):
    id: str
    name: str
    description: str | None
    owner_id: str
    document_count: int = 0
    conversation_count: int = 0
    created_at: str
    updated_at: str


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]
    total: int


class DocumentToProjectRequest(BaseModel):
    document_id: str


@router.post("", response_model=ProjectResponse, status_code=201)
async def create_project(
    project_data: ProjectCreate,
    _perm=Depends(require_permission("projects", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ProjectResponse:
    """Create a new project."""
    from app.core.auth import get_current_user

    user = await get_current_user(session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    repo = ProjectRepository(session)
    project = await repo.create_project(
        name=project_data.name,
        owner_id=user.id,
        description=project_data.description,
    )

    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        owner_id=str(project.owner_id),
        document_count=0,
        conversation_count=0,
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


@router.get("", response_model=ProjectListResponse)
async def list_projects(
    owner_id: str | None = None,
    limit: int = 50,
    _perm=Depends(require_permission("projects", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ProjectListResponse:
    """List all projects for the tenant."""
    repo = ProjectRepository(session)
    owner_uuid = uuid.UUID(owner_id) if owner_id else None
    projects_data = []

    for project in await repo.list_projects(owner_id=owner_uuid, limit=limit):
        stats = await repo.get_project_with_stats(project.id)
        projects_data.append(ProjectResponse(
            id=str(project.id),
            name=project.name,
            description=project.description,
            owner_id=str(project.owner_id),
            document_count=stats["document_count"] if stats else 0,
            conversation_count=stats["conversation_count"] if stats else 0,
            created_at=project.created_at.isoformat(),
            updated_at=project.updated_at.isoformat(),
        ))

    return ProjectListResponse(projects=projects_data, total=len(projects_data))


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: uuid.UUID,
    _perm=Depends(require_permission("projects", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ProjectResponse:
    """Get a project by ID with stats."""
    repo = ProjectRepository(session)
    stats = await repo.get_project_with_stats(project_id)

    if stats is None:
        raise HTTPException(status_code=404, detail="Project not found")

    project = stats["project"]
    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        owner_id=str(project.owner_id),
        document_count=stats["document_count"],
        conversation_count=stats["conversation_count"],
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


@router.put("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: uuid.UUID,
    project_data: ProjectUpdate,
    _perm=Depends(require_permission("projects", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> ProjectResponse:
    """Update a project."""
    repo = ProjectRepository(session)
    project = await repo.update_project(
        project_id=project_id,
        name=project_data.name,
        description=project_data.description,
    )

    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    stats = await repo.get_project_with_stats(project_id)
    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        owner_id=str(project.owner_id),
        document_count=stats["document_count"] if stats else 0,
        conversation_count=stats["conversation_count"] if stats else 0,
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


@router.delete("/{project_id}", status_code=204, response_model=None)
async def delete_project(
    project_id: uuid.UUID,
    _perm=Depends(require_permission("projects", "delete")),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    """Delete a project."""
    repo = ProjectRepository(session)
    deleted = await repo.delete_project(project_id)

    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")


@router.post("/{project_id}/documents", status_code=201)
async def add_document_to_project(
    project_id: uuid.UUID,
    request: DocumentToProjectRequest,
    _perm=Depends(require_permission("projects", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    """Add a document to a project."""
    project_repo = ProjectRepository(session)
    doc_repo = DocumentRepository(session)

    # Verify project exists
    project = await project_repo.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    # Verify document exists
    doc_id = uuid.UUID(request.document_id)
    document = await doc_repo.get_document(doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")

    # Add document to project
    updated_doc = await project_repo.add_document_to_project(project_id, doc_id)
    if updated_doc is None:
        raise HTTPException(
            status_code=404, detail="Failed to add document to project")

    return {"message": "Document added to project", "document_id": str(doc_id)}


@router.delete("/{project_id}/documents/{document_id}", status_code=204, response_model=None)
async def remove_document_from_project(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    _perm=Depends(require_permission("projects", "write")),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    """Remove a document from a project."""
    repo = ProjectRepository(session)
    removed = await repo.remove_document_from_project(project_id, document_id)

    if not removed:
        raise HTTPException(
            status_code=404, detail="Document not in project or project not found")


@router.get("/{project_id}/conversations")
async def get_project_conversations(
    project_id: uuid.UUID,
    limit: int = 100,
    _perm=Depends(require_permission("projects", "read")),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    """Get all conversations in a project."""
    from app.schemas.query import ConversationSummary

    project_repo = ProjectRepository(session)
    doc_repo = DocumentRepository(session)

    project = await project_repo.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    conversations = await project_repo.get_project_conversations(project_id, limit=limit)

    # Get document names
    doc_ids = {c.document_id for c in conversations}
    documents = await doc_repo.list_documents()
    doc_map = {doc.id: doc.filename for doc in documents if doc.id in doc_ids}

    conversation_summaries = [
        ConversationSummary(
            id=c.id,
            documentId=c.document_id,
            documentName=doc_map.get(
                c.document_id, f"Document {str(c.document_id)[:8]}"),
            createdAt=c.created_at.isoformat(),
        )
        for c in conversations
    ]

    return {
        "conversations": [cs.model_dump(by_alias=True) for cs in conversation_summaries],
        "total": len(conversations),
    }
