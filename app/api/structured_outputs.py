from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.core.config import get_settings
from app.models.document import Document
from app.repositories.document_repo import DocumentRepository
from app.repositories.structured_output_repo import StructuredOutputRepository
from app.schemas.structured_output import (
    JiraTaskCreate,
    JiraTaskResponse,
    JiraTaskUpdate,
    RegenerateResponse,
    RiskCreate,
    RiskResponse,
    RiskUpdate,
    StructuredOutputsResponse,
    UserStoryCreate,
    UserStoryResponse,
    UserStoryUpdate,
)
from app.services.llm_service import LlmService
from app.services.regenerate_service import RegenerateStructuredOutputService

router = APIRouter(prefix="/api/structured-outputs",
                   tags=["structured-outputs"])


def get_structured_output_repo(session: AsyncSession = Depends(get_tenant_session)) -> StructuredOutputRepository:
    return StructuredOutputRepository(session)


async def get_document_or_404(
    document_id: uuid.UUID,
    session: AsyncSession = Depends(get_tenant_session),
) -> Document:
    doc_repo = DocumentRepository(session)
    document = await doc_repo.get_document(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if document.status != "completed":
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Document is not ready for structured outputs yet.",
                "status": document.status,
            },
        )
    return document


# Get all structured outputs for a document
@router.get("/documents/{document_id}", response_model=StructuredOutputsResponse)
async def get_structured_outputs(
    document_id: uuid.UUID,
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> StructuredOutputsResponse:
    """Get all structured outputs for a document."""
    user_stories = await repo.get_user_stories(document_id)
    jira_tasks = await repo.get_jira_tasks(document_id)
    risks = await repo.get_risks(document_id)

    return StructuredOutputsResponse(
        user_stories=[UserStoryResponse.model_validate(
            story) for story in user_stories],
        jira_tasks=[JiraTaskResponse.model_validate(
            task) for task in jira_tasks],
        risks=[RiskResponse.model_validate(risk) for risk in risks],
    )


# User Stories endpoints
@router.post("/documents/{document_id}/user-stories", response_model=UserStoryResponse)
async def create_user_story(
    document_id: uuid.UUID,
    request: UserStoryCreate,
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> UserStoryResponse:
    """Create a new user story for a document."""
    user_story = await repo.create_user_story(
        document_id=document_id,
        role=request.role,
        feature=request.feature,
        benefit=request.benefit,
        acceptance_criteria=request.acceptance_criteria,
        priority=request.priority,
    )
    return UserStoryResponse.model_validate(user_story)


@router.put("/user-stories/{story_id}", response_model=UserStoryResponse)
async def update_user_story(
    story_id: uuid.UUID,
    request: UserStoryUpdate,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> UserStoryResponse:
    """Update an existing user story."""
    updated = await repo.update_user_story(
        user_story_id=story_id,
        role=request.role,
        feature=request.feature,
        benefit=request.benefit,
        acceptance_criteria=request.acceptance_criteria,
        priority=request.priority,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="User story not found")
    return UserStoryResponse.model_validate(updated)


@router.delete("/user-stories/{story_id}")
async def delete_user_story(
    story_id: uuid.UUID,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> dict:
    """Delete a user story."""
    success = await repo.delete_user_story(story_id)
    if not success:
        raise HTTPException(status_code=404, detail="User story not found")
    return {"message": "User story deleted successfully"}


# Jira Tasks endpoints
@router.post("/documents/{document_id}/jira-tasks", response_model=JiraTaskResponse)
async def create_jira_task(
    document_id: uuid.UUID,
    request: JiraTaskCreate,
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> JiraTaskResponse:
    """Create a new Jira task for a document."""
    task = await repo.create_jira_task(
        document_id=document_id,
        title=request.title,
        description=request.description,
        acceptance_criteria=request.acceptance_criteria,
        estimated_effort=request.estimated_effort,
    )
    return JiraTaskResponse.model_validate(task)


@router.put("/jira-tasks/{task_id}", response_model=JiraTaskResponse)
async def update_jira_task(
    task_id: uuid.UUID,
    request: JiraTaskUpdate,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> JiraTaskResponse:
    """Update an existing Jira task."""
    updated = await repo.update_jira_task(
        task_id=task_id,
        title=request.title,
        description=request.description,
        acceptance_criteria=request.acceptance_criteria,
        estimated_effort=request.estimated_effort,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return JiraTaskResponse.model_validate(updated)


@router.delete("/jira-tasks/{task_id}")
async def delete_jira_task(
    task_id: uuid.UUID,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> dict:
    """Delete a Jira task."""
    success = await repo.delete_jira_task(task_id)
    if not success:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"message": "Task deleted successfully"}


# Risks endpoints
@router.post("/documents/{document_id}/risks", response_model=RiskResponse)
async def create_risk(
    document_id: uuid.UUID,
    request: RiskCreate,
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> RiskResponse:
    """Create a new risk for a document."""
    risk = await repo.create_risk(
        document_id=document_id,
        description=request.description,
        severity=request.severity,
        category=request.category,
        mitigation=request.mitigation,
    )
    return RiskResponse.model_validate(risk)


@router.put("/risks/{risk_id}", response_model=RiskResponse)
async def update_risk(
    risk_id: uuid.UUID,
    request: RiskUpdate,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> RiskResponse:
    """Update an existing risk."""
    updated = await repo.update_risk(
        risk_id=risk_id,
        description=request.description,
        severity=request.severity,
        category=request.category,
        mitigation=request.mitigation,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Risk not found")
    return RiskResponse.model_validate(updated)


@router.delete("/risks/{risk_id}")
async def delete_risk(
    risk_id: uuid.UUID,
    _perm=Depends(require_permission("query", "execute")),
    repo: StructuredOutputRepository = Depends(get_structured_output_repo),
) -> dict:
    """Delete a risk."""
    success = await repo.delete_risk(risk_id)
    if not success:
        raise HTTPException(status_code=404, detail="Risk not found")
    return {"message": "Risk deleted successfully"}


# Regenerate endpoints
@router.post("/documents/{document_id}/regenerate/user-stories", response_model=RegenerateResponse)
async def regenerate_user_stories(
    document_id: uuid.UUID,
    replace: bool = Query(
        default=True, description="If true, replaces existing user stories; if false, adds new ones"),
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    session: AsyncSession = Depends(get_tenant_session),
) -> RegenerateResponse:
    """Regenerate user stories from document content using AI."""
    try:
        doc_repo = DocumentRepository(session)
        output_repo = StructuredOutputRepository(session)
        llm_service = LlmService(settings=get_settings())

        regenerate_service = RegenerateStructuredOutputService(
            settings=get_settings(),
            llm_service=llm_service,
            doc_repo=doc_repo,
            output_repo=output_repo,
        )

        count = await regenerate_service.regenerate_user_stories(document_id, clear_existing=replace)

        return RegenerateResponse(
            message=f"Successfully regenerated {count} user stories",
            count=count,
            type="user_stories",
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.exception(
            f"Failed to regenerate user stories for document {document_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Failed to regenerate: {str(e)}")


@router.post("/documents/{document_id}/regenerate/jira-tasks", response_model=RegenerateResponse)
async def regenerate_jira_tasks(
    document_id: uuid.UUID,
    replace: bool = Query(
        default=True, description="If true, replaces existing tasks; if false, adds new ones"),
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    session: AsyncSession = Depends(get_tenant_session),
) -> RegenerateResponse:
    """Regenerate Jira tasks from document content using AI."""
    try:
        doc_repo = DocumentRepository(session)
        output_repo = StructuredOutputRepository(session)
        llm_service = LlmService(settings=get_settings())

        regenerate_service = RegenerateStructuredOutputService(
            settings=get_settings(),
            llm_service=llm_service,
            doc_repo=doc_repo,
            output_repo=output_repo,
        )

        count = await regenerate_service.regenerate_jira_tasks(document_id, clear_existing=replace)

        return RegenerateResponse(
            message=f"Successfully regenerated {count} Jira tasks",
            count=count,
            type="jira_tasks",
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.exception(
            f"Failed to regenerate Jira tasks for document {document_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Failed to regenerate: {str(e)}")


@router.post("/documents/{document_id}/regenerate/risks", response_model=RegenerateResponse)
async def regenerate_risks(
    document_id: uuid.UUID,
    replace: bool = Query(
        default=True, description="If true, replaces existing risks; if false, adds new ones"),
    _perm=Depends(require_permission("query", "execute")),
    document: Document = Depends(get_document_or_404),
    session: AsyncSession = Depends(get_tenant_session),
) -> RegenerateResponse:
    """Regenerate risks from document content using AI."""
    try:
        doc_repo = DocumentRepository(session)
        output_repo = StructuredOutputRepository(session)
        llm_service = LlmService(settings=get_settings())

        regenerate_service = RegenerateStructuredOutputService(
            settings=get_settings(),
            llm_service=llm_service,
            doc_repo=doc_repo,
            output_repo=output_repo,
        )

        count = await regenerate_service.regenerate_risks(document_id, clear_existing=replace)

        return RegenerateResponse(
            message=f"Successfully regenerated {count} risks",
            count=count,
            type="risks",
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.exception(
            f"Failed to regenerate risks for document {document_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Failed to regenerate: {str(e)}")
