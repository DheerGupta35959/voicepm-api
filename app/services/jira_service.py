"""Jira integration service for OAuth and API operations."""
from __future__ import annotations

import base64
import secrets
from typing import Any

import httpx

from app.core.config import Settings


class JiraService:
    """Service for interacting with Atlassian Jira API."""

    OAUTH_AUTHORIZE_URL = "https://auth.atlassian.com/authorize"
    OAUTH_TOKEN_URL = "https://auth.atlassian.com/oauth/token"
    API_BASE_URL = "https://api.atlassian.com"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client_id = settings.jira_client_id
        self._client_secret = settings.jira_client_secret
        self._redirect_uri = settings.jira_redirect_uri

    def get_oauth_url(self, base_url: str) -> tuple[str, str]:
        """Generate OAuth URL and state for Jira authorization.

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
            "audience": "api.atlassian.com",
            "client_id": self._client_id,
            "scope": "read:jira-work write:jira-work read:project:jira",
            "redirect_uri": redirect_uri,
            "state": state,
            "response_type": "code",
            "prompt": "consent",
        }

        query = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{self.OAUTH_AUTHORIZE_URL}?{query}"

        return url, state

    async def exchange_code_for_token(self, code: str) -> dict[str, Any]:
        """Exchange authorization code for access token.

        Args:
            code: The authorization code from OAuth callback.

        Returns:
            Dictionary containing access_token, refresh_token, expires_in, etc.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.OAUTH_TOKEN_URL,
                json={
                    "grant_type": "authorization_code",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Content-Type": "application/json"},
            )
            response.raise_for_status()
            return response.json()

    async def refresh_access_token(self, refresh_token: str) -> dict[str, Any]:
        """Refresh an expired access token.

        Args:
            refresh_token: The refresh token.

        Returns:
            Dictionary containing new access_token, refresh_token, etc.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.OAUTH_TOKEN_URL,
                json={
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": refresh_token,
                },
                headers={"Content-Type": "application/json"},
            )
            response.raise_for_status()
            return response.json()

    async def _get_accessible_resources(
        self, credentials: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Get list of accessible Jira sites/cloud IDs.

        Args:
            credentials: Dictionary containing access_token.

        Returns:
            List of accessible resources with cloudId, name, url.
        """
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.API_BASE_URL}/oauth/token/accessible-resources",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            return response.json()

    async def get_projects(self, credentials: dict[str, Any]) -> list[dict[str, Any]]:
        """Get list of Jira projects.

        Args:
            credentials: Dictionary containing access_token.

        Returns:
            List of projects with key, name, id.
        """
        # Get accessible resources (Jira sites)
        resources = await self._get_accessible_resources(credentials)
        if not resources:
            return []

        # Use the first accessible resource
        cloud_id = resources[0]["id"]
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.API_BASE_URL}/ex/jira/{cloud_id}/rest/api/3/project",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            projects = response.json()

            return [
                {
                    "key": p["key"],
                    "name": p["name"],
                    "id": str(p["id"]),
                }
                for p in projects
            ]

    async def get_issue_types(
        self, credentials: dict[str, Any], project_key: str
    ) -> list[dict[str, Any]]:
        """Get available issue types for a project.

        Args:
            credentials: Dictionary containing access_token.
            project_key: The project key.

        Returns:
            List of issue types with id, name, description.
        """
        resources = await self._get_accessible_resources(credentials)
        if not resources:
            return []

        cloud_id = resources[0]["id"]
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.API_BASE_URL}/ex/jira/{cloud_id}/rest/api/3/issuetype",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            issue_types = response.json()

            return [
                {
                    "id": str(it["id"]),
                    "name": it["name"],
                    "description": it.get("description", ""),
                }
                for it in issue_types
            ]

    async def create_issue(
        self,
        credentials: dict[str, Any],
        project_key: str,
        issue_type: str,
        summary: str,
        description: str,
        acceptance_criteria: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a Jira issue.

        Args:
            credentials: Dictionary containing access_token.
            project_key: The project key.
            issue_type: The issue type name (e.g., "Task", "Story").
            summary: The issue summary/title.
            description: The issue description.
            acceptance_criteria: Optional list of acceptance criteria.

        Returns:
            Dictionary containing key, id, url of created issue.
        """
        resources = await self._get_accessible_resources(credentials)
        if not resources:
            raise ValueError("No accessible Jira resources found")

        cloud_id = resources[0]["id"]
        access_token = credentials.get("access_token")

        # Build description with acceptance criteria
        full_description = description or ""
        if acceptance_criteria:
            full_description += "\n\n*Acceptance Criteria:*\n"
            for i, ac in enumerate(acceptance_criteria, 1):
                full_description += f"#{i}. {ac}\n"

        # Build ADF (Atlassian Document Format) description
        description_adf = {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": full_description}],
                }
            ],
        }

        payload = {
            "fields": {
                "project": {"key": project_key},
                "summary": summary,
                "description": description_adf,
                "issuetype": {"name": issue_type},
            }
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.API_BASE_URL}/ex/jira/{cloud_id}/rest/api/3/issue",
                json=payload,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            result = response.json()

            return {
                "key": result["key"],
                "id": result["id"],
                "url": f"{resources[0]['url']}/browse/{result['key']}",
            }

    async def get_issue(
        self, credentials: dict[str, Any], issue_key: str
    ) -> dict[str, Any]:
        """Get details of a Jira issue.

        Args:
            credentials: Dictionary containing access_token.
            issue_key: The issue key (e.g., "PROJ-123").

        Returns:
            Dictionary containing issue details.
        """
        resources = await self._get_accessible_resources(credentials)
        if not resources:
            raise ValueError("No accessible Jira resources found")

        cloud_id = resources[0]["id"]
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.API_BASE_URL}/ex/jira/{cloud_id}/rest/api/3/issue/{issue_key}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            return response.json()
