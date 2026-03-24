"""Integration API endpoints for Jira, Notion, and Slack."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import Settings, get_settings
from app.core.rbac import require_permission
from app.core.tenancy import get_tenant_session
from app.models.identity import User
from app.repositories.integration_repo import IntegrationRepository
from app.repositories.structured_output_repo import StructuredOutputRepository
from app.services.jira_service import JiraService
from app.services.notion_service import NotionService
from app.services.slack_service import SlackService

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


# ==================== Pydantic Models ====================

class IntegrationStatusResponse(BaseModel):
    provider: str
    connected: bool
    settings: dict[str, Any] | None = None


class OAuthUrlResponse(BaseModel):
    url: str
    state: str


class OAuthCallbackRequest(BaseModel):
    code: str
    state: str | None = None


class OAuthCallbackResponse(BaseModel):
    success: bool
    provider: str
    message: str


class JiraProject(BaseModel):
    key: str
    name: str
    id: str


class JiraIssueType(BaseModel):
    id: str
    name: str
    description: str | None = None


class JiraProjectsResponse(BaseModel):
    projects: list[JiraProject]


class JiraIssueTypesResponse(BaseModel):
    issue_types: list[JiraIssueType]


class ExportJiraTaskRequest(BaseModel):
    task_id: uuid.UUID
    project_key: str
    issue_type: str = "Task"


class ExportJiraTasksRequest(BaseModel):
    task_ids: list[uuid.UUID]
    project_key: str
    issue_type: str = "Task"


class ExportJiraResponse(BaseModel):
    success: bool
    issue_key: str | None = None
    issue_keys: list[str] | None = None
    url: str | None = None
    message: str


class NotionDatabase(BaseModel):
    id: str
    title: str


class NotionPage(BaseModel):
    id: str
    title: str


class NotionDatabasesResponse(BaseModel):
    databases: list[NotionDatabase]


class NotionPagesResponse(BaseModel):
    pages: list[NotionPage]


class ExportNotionRequest(BaseModel):
    document_id: uuid.UUID
    parent_id: str | None = None  # Database or page ID
    include_user_stories: bool = True
    include_jira_tasks: bool = True
    include_risks: bool = True


class ExportNotionResponse(BaseModel):
    success: bool
    page_id: str | None = None
    url: str | None = None
    message: str


class SlackChannel(BaseModel):
    id: str
    name: str


class SlackChannelsResponse(BaseModel):
    channels: list[SlackChannel]


class ShareSlackRequest(BaseModel):
    channel_id: str
    message: str | None = None
    document_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


class ShareSlackResponse(BaseModel):
    success: bool
    message_ts: str | None = None
    message: str


# ==================== Dependency Injection ====================

def get_integration_repo(
    session: AsyncSession = Depends(get_tenant_session),
) -> IntegrationRepository:
    return IntegrationRepository(session)


def get_structured_output_repo(
    session: AsyncSession = Depends(get_tenant_session),
) -> StructuredOutputRepository:
    return StructuredOutputRepository(session)


# ==================== Jira Integration ====================

@router.get("/jira/status", response_model=IntegrationStatusResponse)
async def jira_status(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> IntegrationStatusResponse:
    """Check Jira connection status for the current user."""
    credential = await repo.get_credential(user.id, "jira")

    if not credential:
        return IntegrationStatusResponse(
            provider="jira",
            connected=False,
            settings=None,
        )

    return IntegrationStatusResponse(
        provider="jira",
        connected=True,
        settings=credential.settings,
    )


@router.get("/jira/connect", response_model=OAuthUrlResponse)
async def jira_connect(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> OAuthUrlResponse:
    """Get Jira OAuth URL for connecting account."""
    if not settings.jira_client_id:
        raise HTTPException(
            status_code=503,
            detail="Jira integration is not configured. Please contact your administrator.",
        )

    service = JiraService(settings)
    url, state = service.get_oauth_url(str(request.base_url))

    return OAuthUrlResponse(url=url, state=state)


@router.get("/jira/callback")
async def jira_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
    settings: Settings = Depends(get_settings),
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Handle Jira OAuth callback."""
    service = JiraService(settings)

    try:
        credentials = await service.exchange_code_for_token(code)

        # Check if credential already exists
        existing = await repo.get_credential(user.id, "jira")
        if existing:
            await repo.update_credential(
                existing.id,
                credentials=credentials,
            )
        else:
            await repo.create_credential(
                tenant_id=user.tenant_id,
                user_id=user.id,
                provider="jira",
                credentials=credentials,
                settings={"default_project": None},
            )

        return OAuthCallbackResponse(
            success=True,
            provider="jira",
            message="Jira account connected successfully.",
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to connect Jira: {str(e)}",
        )


@router.post("/jira/disconnect", response_model=OAuthCallbackResponse)
async def jira_disconnect(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Disconnect Jira account."""
    credential = await repo.get_credential(user.id, "jira")
    if not credential:
        raise HTTPException(
            status_code=404,
            detail="Jira account not connected.",
        )

    await repo.delete_credential(credential.id)

    return OAuthCallbackResponse(
        success=True,
        provider="jira",
        message="Jira account disconnected successfully.",
    )


@router.get("/jira/projects", response_model=JiraProjectsResponse)
async def jira_projects(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> JiraProjectsResponse:
    """List accessible Jira projects."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "jira")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Jira account not connected. Please connect your Jira account first.",
        )

    service = JiraService(settings)
    try:
        projects = await service.get_projects(credentials)
        return JiraProjectsResponse(
            projects=[JiraProject(**p) for p in projects]
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch Jira projects: {str(e)}",
        )


@router.get("/jira/issue-types", response_model=JiraIssueTypesResponse)
async def jira_issue_types(
    project_key: str = Query(...),
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> JiraIssueTypesResponse:
    """List available issue types for a project."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "jira")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Jira account not connected.",
        )

    service = JiraService(settings)
    try:
        issue_types = await service.get_issue_types(credentials, project_key)
        return JiraIssueTypesResponse(
            issue_types=[JiraIssueType(**it) for it in issue_types]
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch issue types: {str(e)}",
        )


@router.post("/jira/export-task", response_model=ExportJiraResponse)
async def export_jira_task(
    request: ExportJiraTaskRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
    output_repo: StructuredOutputRepository = Depends(
        get_structured_output_repo),
) -> ExportJiraResponse:
    """Export a single Jira task to Jira."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "jira")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Jira account not connected.",
        )

    # Get the task
    task = await output_repo.get_jira_task(request.task_id)
    if not task:
        raise HTTPException(
            status_code=404,
            detail="Jira task not found.",
        )

    service = JiraService(settings)
    try:
        result = await service.create_issue(
            credentials=credentials,
            project_key=request.project_key,
            issue_type=request.issue_type,
            summary=task.title,
            description=task.description or "",
            acceptance_criteria=task.acceptance_criteria or [],
        )

        return ExportJiraResponse(
            success=True,
            issue_key=result["key"],
            url=result.get("url"),
            message=f"Task exported successfully as {result['key']}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to export task: {str(e)}",
        )


@router.post("/jira/export-tasks", response_model=ExportJiraResponse)
async def export_jira_tasks(
    request: ExportJiraTasksRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
    output_repo: StructuredOutputRepository = Depends(
        get_structured_output_repo),
) -> ExportJiraResponse:
    """Export multiple Jira tasks to Jira."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "jira")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Jira account not connected.",
        )

    service = JiraService(settings)
    issue_keys = []

    for task_id in request.task_ids:
        task = await output_repo.get_jira_task(task_id)
        if not task:
            continue

        try:
            result = await service.create_issue(
                credentials=credentials,
                project_key=request.project_key,
                issue_type=request.issue_type,
                summary=task.title,
                description=task.description or "",
                acceptance_criteria=task.acceptance_criteria or [],
            )
            issue_keys.append(result["key"])
        except Exception:
            # Continue with other tasks even if one fails
            continue

    if not issue_keys:
        raise HTTPException(
            status_code=502,
            detail="Failed to export any tasks.",
        )

    return ExportJiraResponse(
        success=True,
        issue_keys=issue_keys,
        message=f"Successfully exported {len(issue_keys)} tasks",
    )


# ==================== Notion Integration ====================

@router.get("/notion/status", response_model=IntegrationStatusResponse)
async def notion_status(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> IntegrationStatusResponse:
    """Check Notion connection status."""
    credential = await repo.get_credential(user.id, "notion")

    return IntegrationStatusResponse(
        provider="notion",
        connected=credential is not None,
        settings=credential.settings if credential else None,
    )


@router.get("/notion/connect", response_model=OAuthUrlResponse)
async def notion_connect(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> OAuthUrlResponse:
    """Get Notion OAuth URL."""
    if not settings.notion_client_id:
        raise HTTPException(
            status_code=503,
            detail="Notion integration is not configured.",
        )

    service = NotionService(settings)
    url, state = service.get_oauth_url(str(request.base_url))

    return OAuthUrlResponse(url=url, state=state)


@router.get("/notion/callback")
async def notion_callback(
    code: str = Query(...),
    state: str = Query(...),
    settings: Settings = Depends(get_settings),
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Handle Notion OAuth callback."""
    service = NotionService(settings)

    try:
        credentials = await service.exchange_code_for_token(code)

        existing = await repo.get_credential(user.id, "notion")
        if existing:
            await repo.update_credential(existing.id, credentials=credentials)
        else:
            await repo.create_credential(
                tenant_id=user.tenant_id,
                user_id=user.id,
                provider="notion",
                credentials=credentials,
            )

        return OAuthCallbackResponse(
            success=True,
            provider="notion",
            message="Notion account connected successfully.",
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to connect Notion: {str(e)}",
        )


@router.post("/notion/disconnect", response_model=OAuthCallbackResponse)
async def notion_disconnect(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Disconnect Notion account."""
    credential = await repo.get_credential(user.id, "notion")
    if not credential:
        raise HTTPException(
            status_code=404, detail="Notion account not connected.")

    await repo.delete_credential(credential.id)

    return OAuthCallbackResponse(
        success=True,
        provider="notion",
        message="Notion account disconnected successfully.",
    )


@router.get("/notion/databases", response_model=NotionDatabasesResponse)
async def notion_databases(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> NotionDatabasesResponse:
    """List accessible Notion databases."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "notion")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Notion account not connected.",
        )

    service = NotionService(settings)
    try:
        databases = await service.get_databases(credentials)
        return NotionDatabasesResponse(
            databases=[NotionDatabase(**db) for db in databases]
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch databases: {str(e)}",
        )


@router.get("/notion/pages", response_model=NotionPagesResponse)
async def notion_pages(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> NotionPagesResponse:
    """List accessible Notion pages."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "notion")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Notion account not connected.",
        )

    service = NotionService(settings)
    try:
        pages = await service.get_pages(credentials)
        return NotionPagesResponse(
            pages=[NotionPage(**p) for p in pages]
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch pages: {str(e)}",
        )


@router.post("/notion/export", response_model=ExportNotionResponse)
async def export_to_notion(
    request: ExportNotionRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
    output_repo: StructuredOutputRepository = Depends(
        get_structured_output_repo),
) -> ExportNotionResponse:
    """Export structured outputs to Notion."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "notion")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Notion account not connected.",
        )

    service = NotionService(settings)

    try:
        result = await service.export_structured_outputs(
            credentials=credentials,
            document_id=request.document_id,
            output_repo=output_repo,
            parent_id=request.parent_id,
            include_user_stories=request.include_user_stories,
            include_jira_tasks=request.include_jira_tasks,
            include_risks=request.include_risks,
        )

        return ExportNotionResponse(
            success=True,
            page_id=result.get("page_id"),
            url=result.get("url"),
            message="Exported to Notion successfully.",
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to export to Notion: {str(e)}",
        )


# ==================== Slack Integration ====================

@router.get("/slack/status", response_model=IntegrationStatusResponse)
async def slack_status(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> IntegrationStatusResponse:
    """Check Slack connection status."""
    credential = await repo.get_credential(user.id, "slack")

    return IntegrationStatusResponse(
        provider="slack",
        connected=credential is not None,
        settings=credential.settings if credential else None,
    )


@router.get("/slack/connect", response_model=OAuthUrlResponse)
async def slack_connect(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> OAuthUrlResponse:
    """Get Slack OAuth URL."""
    if not settings.slack_client_id:
        raise HTTPException(
            status_code=503,
            detail="Slack integration is not configured.",
        )

    service = SlackService(settings)
    url, state = service.get_oauth_url(str(request.base_url))

    return OAuthUrlResponse(url=url, state=state)


@router.get("/slack/callback")
async def slack_callback(
    code: str = Query(...),
    state: str = Query(...),
    settings: Settings = Depends(get_settings),
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Handle Slack OAuth callback."""
    service = SlackService(settings)

    try:
        credentials = await service.exchange_code_for_token(code)

        existing = await repo.get_credential(user.id, "slack")
        if existing:
            await repo.update_credential(existing.id, credentials=credentials)
        else:
            await repo.create_credential(
                tenant_id=user.tenant_id,
                user_id=user.id,
                provider="slack",
                credentials=credentials,
            )

        return OAuthCallbackResponse(
            success=True,
            provider="slack",
            message="Slack workspace connected successfully.",
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to connect Slack: {str(e)}",
        )


@router.post("/slack/disconnect", response_model=OAuthCallbackResponse)
async def slack_disconnect(
    user: User = Depends(get_current_user),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> OAuthCallbackResponse:
    """Disconnect Slack workspace."""
    credential = await repo.get_credential(user.id, "slack")
    if not credential:
        raise HTTPException(status_code=404, detail="Slack not connected.")

    await repo.delete_credential(credential.id)

    return OAuthCallbackResponse(
        success=True,
        provider="slack",
        message="Slack disconnected successfully.",
    )


@router.get("/slack/channels", response_model=SlackChannelsResponse)
async def slack_channels(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> SlackChannelsResponse:
    """List accessible Slack channels."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "slack")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Slack not connected.",
        )

    service = SlackService(settings)
    try:
        channels = await service.get_channels(credentials)
        return SlackChannelsResponse(
            channels=[SlackChannel(**ch) for ch in channels]
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch channels: {str(e)}",
        )


@router.post("/slack/share", response_model=ShareSlackResponse)
async def share_to_slack(
    request: ShareSlackRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    repo: IntegrationRepository = Depends(get_integration_repo),
) -> ShareSlackResponse:
    """Share content to Slack channel."""
    credentials = await repo.get_decrypted_credentials_for_user(user.id, "slack")
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Slack not connected.",
        )

    service = SlackService(settings)

    try:
        result = await service.post_message(
            credentials=credentials,
            channel_id=request.channel_id,
            text=request.message or "Shared from VoicePM",
        )

        return ShareSlackResponse(
            success=True,
            message_ts=result.get("ts"),
            message="Shared to Slack successfully.",
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to share to Slack: {str(e)}",
        )
