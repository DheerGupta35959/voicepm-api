from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import JiraTask, Risk, UserStory
from app.schemas.response import RisksOutput, StructuredOutput, TasksOutput, UserStoriesOutput


class StructuredOutputRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # User Stories
    async def create_user_story(
        self,
        document_id: uuid.UUID,
        role: str,
        feature: str,
        benefit: str,
        acceptance_criteria: list[str] | None = None,
        priority: str = "Medium",
    ) -> UserStory:
        user_story = UserStory(
            document_id=document_id,
            role=role,
            feature=feature,
            benefit=benefit,
            acceptance_criteria=acceptance_criteria or [],
            priority=priority,
        )
        self._session.add(user_story)
        await self._session.commit()
        await self._session.refresh(user_story)
        return user_story

    async def get_user_stories(self, document_id: uuid.UUID) -> list[UserStory]:
        result = await self._session.execute(
            select(UserStory)
            .where(UserStory.document_id == document_id)
            .order_by(UserStory.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_user_story(self, user_story_id: uuid.UUID) -> UserStory | None:
        result = await self._session.execute(
            select(UserStory).where(UserStory.id == user_story_id)
        )
        return result.scalar_one_or_none()

    async def update_user_story(
        self,
        user_story_id: uuid.UUID,
        role: str | None = None,
        feature: str | None = None,
        benefit: str | None = None,
        acceptance_criteria: list[str] | None = None,
        priority: str | None = None,
    ) -> UserStory | None:
        user_story = await self.get_user_story(user_story_id)
        if user_story is None:
            return None

        if role is not None:
            user_story.role = role
        if feature is not None:
            user_story.feature = feature
        if benefit is not None:
            user_story.benefit = benefit
        if acceptance_criteria is not None:
            user_story.acceptance_criteria = acceptance_criteria
        if priority is not None:
            user_story.priority = priority

        user_story.is_edited = True
        await self._session.commit()
        await self._session.refresh(user_story)
        return user_story

    async def delete_user_story(self, user_story_id: uuid.UUID) -> bool:
        user_story = await self.get_user_story(user_story_id)
        if user_story is None:
            return False

        await self._session.delete(user_story)
        await self._session.commit()
        return True

    async def delete_user_stories_by_document(self, document_id: uuid.UUID) -> int:
        """Delete all user stories for a document.

        Returns: Number of user stories deleted
        """
        from sqlalchemy import delete
        result = await self._session.execute(
            delete(UserStory).where(UserStory.document_id == document_id)
        )
        await self._session.commit()
        return result.rowcount or 0

    # Jira Tasks
    async def create_jira_task(
        self,
        document_id: uuid.UUID,
        title: str,
        description: str,
        acceptance_criteria: list[str] | None = None,
        estimated_effort: str | None = None,
    ) -> JiraTask:
        jira_task = JiraTask(
            document_id=document_id,
            title=title,
            description=description,
            acceptance_criteria=acceptance_criteria or [],
            estimated_effort=estimated_effort,
        )
        self._session.add(jira_task)
        await self._session.commit()
        await self._session.refresh(jira_task)
        return jira_task

    async def get_jira_tasks(self, document_id: uuid.UUID) -> list[JiraTask]:
        result = await self._session.execute(
            select(JiraTask)
            .where(JiraTask.document_id == document_id)
            .order_by(JiraTask.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_jira_task(self, task_id: uuid.UUID) -> JiraTask | None:
        result = await self._session.execute(
            select(JiraTask).where(JiraTask.id == task_id)
        )
        return result.scalar_one_or_none()

    async def update_jira_task(
        self,
        task_id: uuid.UUID,
        title: str | None = None,
        description: str | None = None,
        acceptance_criteria: list[str] | None = None,
        estimated_effort: str | None = None,
    ) -> JiraTask | None:
        task = await self.get_jira_task(task_id)
        if task is None:
            return None

        if title is not None:
            task.title = title
        if description is not None:
            task.description = description
        if acceptance_criteria is not None:
            task.acceptance_criteria = acceptance_criteria
        if estimated_effort is not None:
            task.estimated_effort = estimated_effort

        task.is_edited = True
        await self._session.commit()
        await self._session.refresh(task)
        return task

    async def delete_jira_task(self, task_id: uuid.UUID) -> bool:
        task = await self.get_jira_task(task_id)
        if task is None:
            return False

        await self._session.delete(task)
        await self._session.commit()
        return True

    async def delete_jira_tasks_by_document(self, document_id: uuid.UUID) -> int:
        """Delete all Jira tasks for a document.

        Returns: Number of tasks deleted
        """
        from sqlalchemy import delete
        result = await self._session.execute(
            delete(JiraTask).where(JiraTask.document_id == document_id)
        )
        await self._session.commit()
        return result.rowcount or 0

    # Risks
    async def create_risk(
        self,
        document_id: uuid.UUID,
        description: str,
        severity: str = "Medium",
        category: str = "General",
        mitigation: str | None = None,
    ) -> Risk:
        risk = Risk(
            document_id=document_id,
            description=description,
            severity=severity,
            category=category,
            mitigation=mitigation or "",
        )
        self._session.add(risk)
        await self._session.commit()
        await self._session.refresh(risk)
        return risk

    async def get_risks(self, document_id: uuid.UUID) -> list[Risk]:
        result = await self._session.execute(
            select(Risk)
            .where(Risk.document_id == document_id)
            .order_by(Risk.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_risk(self, risk_id: uuid.UUID) -> Risk | None:
        result = await self._session.execute(
            select(Risk).where(Risk.id == risk_id)
        )
        return result.scalar_one_or_none()

    async def update_risk(
        self,
        risk_id: uuid.UUID,
        description: str | None = None,
        severity: str | None = None,
        category: str | None = None,
        mitigation: str | None = None,
    ) -> Risk | None:
        risk = await self.get_risk(risk_id)
        if risk is None:
            return None

        if description is not None:
            risk.description = description
        if severity is not None:
            risk.severity = severity
        if category is not None:
            risk.category = category
        if mitigation is not None:
            risk.mitigation = mitigation

        risk.is_edited = True
        await self._session.commit()
        await self._session.refresh(risk)
        return risk

    async def delete_risk(self, risk_id: uuid.UUID) -> bool:
        risk = await self.get_risk(risk_id)
        if risk is None:
            return False

        await self._session.delete(risk)
        await self._session.commit()
        return True

    async def delete_risks_by_document(self, document_id: uuid.UUID) -> int:
        """Delete all risks for a document.

        Returns: Number of risks deleted
        """
        from sqlalchemy import delete
        result = await self._session.execute(
            delete(Risk).where(Risk.document_id == document_id)
        )
        await self._session.commit()
        return result.rowcount or 0

    async def create_from_query_structured_output(
        self,
        document_id: uuid.UUID,
        structured_output: StructuredOutput,
    ) -> None:
        if isinstance(structured_output, TasksOutput):
            for item in structured_output.items:
                title = (item.title or "").strip()
                description = (item.description or "").strip()
                if not title or not description:
                    continue
                self._session.add(
                    JiraTask(
                        document_id=document_id,
                        title=title,
                        description=description,
                        acceptance_criteria=[],
                        estimated_effort=None,
                    )
                )
            await self._session.commit()
            return

        if isinstance(structured_output, UserStoriesOutput):
            for item in structured_output.items:
                feature = (item.title or "").strip()
                story = (item.story or "").strip()
                if not feature or not story:
                    continue
                role, parsed_feature, benefit = _parse_user_story(
                    story, fallback_feature=feature)
                self._session.add(
                    UserStory(
                        document_id=document_id,
                        role=role,
                        feature=parsed_feature,
                        benefit=benefit,
                        acceptance_criteria=[],
                        priority="Medium",
                    )
                )
            await self._session.commit()
            return

        if isinstance(structured_output, RisksOutput):
            for item in structured_output.items:
                risk = (item.risk or "").strip()
                impact = (item.impact or "").strip()
                if not risk:
                    continue
                description = risk
                mitigation = impact or "TBD"
                self._session.add(
                    Risk(
                        document_id=document_id,
                        description=description,
                        severity="Medium",
                        category="General",
                        mitigation=mitigation,
                    )
                )
            await self._session.commit()
            return


_USER_STORY_RE = re.compile(
    r"^\s*as\s+an?\s+(?P<role>.+?)\s*,?\s*i\s+want\s+(?P<feature>.+?)(?:\s*,?\s*so\s+that\s+(?P<benefit>.+?))?\s*\.?\s*$",
    re.IGNORECASE,
)


def _parse_user_story(story: str, fallback_feature: str) -> tuple[str, str, str]:
    m = _USER_STORY_RE.match(story)
    if not m:
        role = "User"
        feature = fallback_feature
        benefit = story
        return role, feature, benefit

    role = (m.group("role") or "").strip() or "User"
    feature = (m.group("feature") or "").strip() or fallback_feature
    benefit = (m.group("benefit") or "").strip() or story
    return role, feature, benefit
