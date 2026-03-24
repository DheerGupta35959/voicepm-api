"""Notion integration service for OAuth and API operations."""
from __future__ import annotations

import secrets
from typing import Any

import httpx

from app.core.config import Settings
from app.repositories.structured_output_repo import StructuredOutputRepository


class NotionService:
    """Service for interacting with Notion API."""

    OAUTH_AUTHORIZE_URL = "https://api.notion.com/v1/oauth/authorize"
    OAUTH_TOKEN_URL = "https://api.notion.com/v1/oauth/token"
    API_BASE_URL = "https://api.notion.com/v1"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client_id = settings.notion_client_id
        self._client_secret = settings.notion_client_secret
        self._redirect_uri = settings.notion_redirect_uri

    def get_oauth_url(self, base_url: str) -> tuple[str, str]:
        """Generate OAuth URL and state for Notion authorization.

        Args:
            base_url: The base URL of the application.

        Returns:
            Tuple of (authorization_url, state).
        """
        state = secrets.token_urlsafe(32)

        # Ensure redirect URI is absolute
        redirect_uri = self._redirect_uri
        if not redirect_uri.startswith("http"):
            redirect_uri = f"{base_url.rstrip('/')}/{redirect_uri.lstrip('/')}"

        params = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
            "owner": "user",
        }

        query = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{self.OAUTH_AUTHORIZE_URL}?{query}"

        return url, state

    async def exchange_code_for_token(self, code: str) -> dict[str, Any]:
        """Exchange authorization code for access token.

        Args:
            code: The authorization code from OAuth callback.

        Returns:
            Dictionary containing access_token, workspace_id, etc.
        """
        import base64

        # Notion uses Basic auth with client_id:client_secret
        credentials = base64.b64encode(
            f"{self._client_id}:{self._client_secret}".encode()
        ).decode()

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.OAUTH_TOKEN_URL,
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={
                    "Authorization": f"Basic {credentials}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

            return {
                "access_token": data["access_token"],
                "workspace_id": data.get("workspace_id"),
                "workspace_name": data.get("workspace_name"),
                "bot_id": data.get("bot_id"),
            }

    async def get_databases(self, credentials: dict[str, Any]) -> list[dict[str, Any]]:
        """Get list of accessible Notion databases.

        Args:
            credentials: Dictionary containing access_token.

        Returns:
            List of databases with id and title.
        """
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.API_BASE_URL}/search",
                json={"filter": {"value": "database", "property": "object"}},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Notion-Version": "2022-06-28",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

            databases = []
            for db in data.get("results", []):
                title_parts = db.get("title", [])
                title = "".join([t.get("plain_text", "") for t in title_parts])
                databases.append({
                    "id": db["id"],
                    "title": title or "Untitled Database",
                })

            return databases

    async def get_pages(self, credentials: dict[str, Any]) -> list[dict[str, Any]]:
        """Get list of accessible Notion pages.

        Args:
            credentials: Dictionary containing access_token.

        Returns:
            List of pages with id and title.
        """
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.API_BASE_URL}/search",
                json={"filter": {"value": "page", "property": "object"}},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Notion-Version": "2022-06-28",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

            pages = []
            for page in data.get("results", []):
                # Get title from page properties
                properties = page.get("properties", {})
                title = "Untitled"

                if "title" in properties:
                    title_parts = properties["title"].get("title", [])
                    title = "".join([t.get("plain_text", "")
                                    for t in title_parts])

                pages.append({
                    "id": page["id"],
                    "title": title or "Untitled Page",
                })

            return pages

    async def create_page(
        self,
        credentials: dict[str, Any],
        parent_id: str,
        title: str,
        content_blocks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Create a new page in Notion.

        Args:
            credentials: Dictionary containing access_token.
            parent_id: The parent page or database ID.
            title: The page title.
            content_blocks: List of Notion block objects.

        Returns:
            Dictionary containing id and url of created page.
        """
        access_token = credentials.get("access_token")

        payload = {
            "parent": {"page_id": parent_id},
            "properties": {
                "title": {
                    "title": [{"text": {"content": title}}]
                }
            },
            "children": content_blocks,
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.API_BASE_URL}/pages",
                json=payload,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Notion-Version": "2022-06-28",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            result = response.json()

            return {
                "page_id": result["id"],
                "url": result.get("url", f"https://notion.so/{result['id'].replace('-', '')}"),
            }

    def _build_heading_block(self, text: str, level: int = 1) -> dict[str, Any]:
        """Build a Notion heading block."""
        heading_type = f"heading_{min(level, 3)}"
        return {
            "type": heading_type,
            heading_type: {
                "rich_text": [{"type": "text", "text": {"content": text}}]
            },
        }

    def _build_paragraph_block(self, text: str) -> dict[str, Any]:
        """Build a Notion paragraph block."""
        return {
            "type": "paragraph",
            "paragraph": {
                "rich_text": [{"type": "text", "text": {"content": text}}]
            },
        }

    def _build_bulleted_list_item(self, text: str) -> dict[str, Any]:
        """Build a Notion bulleted list item block."""
        return {
            "type": "bulleted_list_item",
            "bulleted_list_item": {
                "rich_text": [{"type": "text", "text": {"content": text}}]
            },
        }

    def _build_divider_block(self) -> dict[str, Any]:
        """Build a Notion divider block."""
        return {"type": "divider", "divider": {}}

    async def export_structured_outputs(
        self,
        credentials: dict[str, Any],
        document_id: Any,
        output_repo: StructuredOutputRepository,
        parent_id: str | None = None,
        include_user_stories: bool = True,
        include_jira_tasks: bool = True,
        include_risks: bool = True,
    ) -> dict[str, Any]:
        """Export structured outputs to Notion as a page.

        Args:
            credentials: Dictionary containing access_token.
            document_id: The document ID.
            output_repo: Repository for structured outputs.
            parent_id: Optional parent page ID. If not provided, creates in workspace.
            include_user_stories: Whether to include user stories.
            include_jira_tasks: Whether to include Jira tasks.
            include_risks: Whether to include risks.

        Returns:
            Dictionary containing page_id and url.
        """
        from uuid import UUID

        if isinstance(document_id, str):
            document_id = UUID(document_id)

        blocks = []

        # Title
        blocks.append(self._build_heading_block("VoicePM Export", level=1))
        blocks.append(self._build_paragraph_block(
            "Exported from VoicePM structured outputs."))
        blocks.append(self._build_divider_block())

        # User Stories
        if include_user_stories:
            user_stories = await output_repo.get_user_stories(document_id)
            if user_stories:
                blocks.append(self._build_heading_block(
                    "User Stories", level=2))
                for story in user_stories:
                    story_text = f"As a {story.role}, I want {story.feature} so that {story.benefit}"
                    blocks.append(self._build_paragraph_block(story_text))

                    if story.acceptance_criteria:
                        blocks.append(self._build_heading_block(
                            "Acceptance Criteria", level=3))
                        for ac in story.acceptance_criteria:
                            blocks.append(self._build_bulleted_list_item(ac))

                blocks.append(self._build_divider_block())

        # Jira Tasks
        if include_jira_tasks:
            jira_tasks = await output_repo.get_jira_tasks(document_id)
            if jira_tasks:
                blocks.append(self._build_heading_block("Jira Tasks", level=2))
                for task in jira_tasks:
                    blocks.append(self._build_heading_block(
                        task.title, level=3))
                    if task.description:
                        blocks.append(
                            self._build_paragraph_block(task.description))

                    if task.acceptance_criteria:
                        blocks.append(self._build_heading_block(
                            "Acceptance Criteria", level=4))
                        for ac in task.acceptance_criteria:
                            blocks.append(self._build_bulleted_list_item(ac))

                blocks.append(self._build_divider_block())

        # Risks
        if include_risks:
            risks = await output_repo.get_risks(document_id)
            if risks:
                blocks.append(self._build_heading_block("Risks", level=2))
                for risk in risks:
                    risk_text = f"[{risk.severity}] {risk.description}"
                    blocks.append(self._build_paragraph_block(risk_text))

                    if risk.mitigation:
                        blocks.append(self._build_paragraph_block(
                            f"Mitigation: {risk.mitigation}"))

        # Create the page
        # If no parent_id, we need to search for a default page or create without parent
        # For now, we'll require a parent_id
        if not parent_id:
            # Get first available page as parent
            pages = await self.get_pages(credentials)
            if pages:
                parent_id = pages[0]["id"]
            else:
                raise ValueError(
                    "No parent page specified and no pages available")

        return await self.create_page(
            credentials=credentials,
            parent_id=parent_id,
            title=f"VoicePM Export - {document_id}",
            content_blocks=blocks,
        )
