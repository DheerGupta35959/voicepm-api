"""Slack integration service for OAuth and API operations."""
from __future__ import annotations

import secrets
from typing import Any

import httpx

from app.core.config import Settings


class SlackService:
    """Service for interacting with Slack API."""

    OAUTH_AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
    OAUTH_TOKEN_URL = "https://slack.com/api/oauth.v2.access"
    API_BASE_URL = "https://slack.com/api"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client_id = settings.slack_client_id
        self._client_secret = settings.slack_client_secret
        self._redirect_uri = settings.slack_redirect_uri

    def get_oauth_url(self, base_url: str) -> tuple[str, str]:
        """Generate OAuth URL and state for Slack authorization.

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

        # Slack OAuth v2 scopes
        scopes = "chat:write,channels:read,groups:read,im:read,mpim:read"

        params = {
            "client_id": self._client_id,
            "scope": scopes,
            "redirect_uri": redirect_uri,
            "state": state,
        }

        query = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{self.OAUTH_AUTHORIZE_URL}?{query}"

        return url, state

    async def exchange_code_for_token(self, code: str) -> dict[str, Any]:
        """Exchange authorization code for access token.

        Args:
            code: The authorization code from OAuth callback.

        Returns:
            Dictionary containing access_token, team info, etc.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.OAUTH_TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
            data = response.json()

            if not data.get("ok"):
                error = data.get("error", "Unknown error")
                raise ValueError(f"Slack OAuth error: {error}")

            return {
                "access_token": data["access_token"],
                "token_type": data.get("token_type", "bot"),
                "scope": data.get("scope", ""),
                "bot_user_id": data.get("bot_user_id"),
                "team_id": data.get("team", {}).get("id"),
                "team_name": data.get("team", {}).get("name"),
                "enterprise_id": data.get("enterprise", {}).get("id") if data.get("enterprise") else None,
            }

    async def _make_api_call(
        self,
        credentials: dict[str, Any],
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make an authenticated API call to Slack.

        Args:
            credentials: Dictionary containing access_token.
            method: The API method (e.g., "conversations.list").
            params: Optional parameters.

        Returns:
            API response data.
        """
        access_token = credentials.get("access_token")

        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.API_BASE_URL}/{method}",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                json=params or {},
            )
            response.raise_for_status()
            data = response.json()

            if not data.get("ok"):
                error = data.get("error", "Unknown error")
                raise ValueError(f"Slack API error: {error}")

            return data

    async def get_channels(self, credentials: dict[str, Any]) -> list[dict[str, Any]]:
        """Get list of accessible Slack channels.

        Args:
            credentials: Dictionary containing access_token.

        Returns:
            List of channels with id and name.
        """
        data = await self._make_api_call(
            credentials,
            "conversations.list",
            {"types": "public_channel,private_channel", "exclude_archived": True},
        )

        channels = []
        for ch in data.get("channels", []):
            channels.append({
                "id": ch["id"],
                "name": ch["name"],
            })

        return channels

    async def post_message(
        self,
        credentials: dict[str, Any],
        channel_id: str,
        text: str,
        blocks: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Post a message to a Slack channel.

        Args:
            credentials: Dictionary containing access_token.
            channel_id: The channel ID.
            text: The message text (fallback for notifications).
            blocks: Optional rich message blocks.

        Returns:
            Dictionary containing message_ts (timestamp) and channel.
        """
        params = {
            "channel": channel_id,
            "text": text,
        }

        if blocks:
            params["blocks"] = blocks

        data = await self._make_api_call(credentials, "chat.postMessage", params)

        return {
            "ts": data.get("ts"),
            "channel": data.get("channel"),
        }

    def format_conversation_for_slack(
        self,
        messages: list[dict[str, Any]],
        document_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Format conversation messages as Slack blocks.

        Args:
            messages: List of message dictionaries with role and content.
            document_name: Optional document name for context.

        Returns:
            List of Slack block objects.
        """
        blocks = []

        # Header
        header_text = f"Conversation from VoicePM"
        if document_name:
            header_text += f" - {document_name}"

        blocks.append({
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": header_text,
            },
        })

        blocks.append({"type": "divider"})

        # Messages
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")

            role_label = "User" if role == "user" else "AI"
            emoji = ":bust_in_silhouette:" if role == "user" else ":robot_face:"

            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{emoji} *{role_label}:*\n{content[:3000]}",  # Slack has limits
                },
            })

        blocks.append({"type": "divider"})
        blocks.append({
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "Shared from <https://voicepm.io|VoicePM>",
                }
            ],
        })

        return blocks

    def format_structured_outputs_for_slack(
        self,
        user_stories: list[Any] | None = None,
        jira_tasks: list[Any] | None = None,
        risks: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Format structured outputs as Slack blocks.

        Args:
            user_stories: Optional list of user story objects.
            jira_tasks: Optional list of Jira task objects.
            risks: Optional list of risk objects.

        Returns:
            List of Slack block objects.
        """
        blocks = []

        blocks.append({
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": "VoicePM Structured Outputs",
            },
        })

        blocks.append({"type": "divider"})

        # User Stories
        if user_stories:
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*User Stories ({len(user_stories)})*",
                },
            })

            for story in user_stories[:5]:  # Limit to 5
                story_text = f"• As a {story.role}, I want {story.feature}"
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": story_text,
                    },
                })

            if len(user_stories) > 5:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"_... and {len(user_stories) - 5} more_",
                    },
                })

            blocks.append({"type": "divider"})

        # Jira Tasks
        if jira_tasks:
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Jira Tasks ({len(jira_tasks)})*",
                },
            })

            for task in jira_tasks[:5]:
                task_text = f"• {task.title}"
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": task_text,
                    },
                })

            if len(jira_tasks) > 5:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"_... and {len(jira_tasks) - 5} more_",
                    },
                })

            blocks.append({"type": "divider"})

        # Risks
        if risks:
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Risks ({len(risks)})*",
                },
            })

            for risk in risks[:5]:
                risk_text = f"• [{risk.severity}] {risk.description[:100]}"
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": risk_text,
                    },
                })

        blocks.append({
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "Shared from <https://voicepm.io|VoicePM>",
                }
            ],
        })

        return blocks
