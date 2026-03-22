from __future__ import annotations

import uuid

from app.core.config import Settings
from app.repositories.document_repo import DocumentRepository
from app.repositories.structured_output_repo import StructuredOutputRepository
from app.services.llm_service import LlmService


class RegenerateStructuredOutputService:
    """Service to regenerate structured outputs (user stories, tasks, risks) from document content."""

    def __init__(
        self,
        settings: Settings,
        llm_service: LlmService,
        doc_repo: DocumentRepository,
        output_repo: StructuredOutputRepository,
    ) -> None:
        self._settings = settings
        self._llm_service = llm_service
        self._doc_repo = doc_repo
        self._output_repo = output_repo

    async def regenerate_user_stories(self, document_id: uuid.UUID, clear_existing: bool = True) -> int:
        """Regenerate user stories from document content.

        Args:
            document_id: UUID of the document to regenerate from
            clear_existing: If True, delete existing user stories before regenerating

        Returns: Number of user stories created
        """
        # Get document with chunks
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")

        # Clear existing user stories if requested
        if clear_existing:
            await self._output_repo.delete_user_stories_by_document(document_id)

        # Build prompt for user story extraction
        # Limit to first 10 chunks
        chunk_contents = "\n\n".join(
            [chunk.content for chunk in document.chunks[:10]])
        prompt = f"""You are an AI product assistant specializing in requirements analysis.

Based on the following product document, extract comprehensive user stories.

For each user story, provide:
- role: The type of user (e.g., "admin", "end user", "customer")
- feature: What they want to do (specific functionality)
- benefit: Why they want to do it (the business value)
- acceptance_criteria: List of 2-4 acceptance criteria that are concrete and testable
- priority: High, Medium, or Low based on business impact

IMPORTANT:
- Every user story MUST have 2-4 acceptance_criteria items. Do NOT return empty arrays.
- Acceptance criteria must be specific, testable conditions (not vague descriptions).
- Use format: "Given [context], when [action], then [expected result]" or just clear testable statements.

Example acceptance criteria:
- "User can login with email and password"
- "Session persists for 30 days without re-authentication"
- "Logout clears all session data"

Document content:
{chunk_contents}

Respond in JSON format with this structure:
{{
  "answer": "Brief summary of user stories identified",
  "structuredOutput": {{
    "type": "user_stories",
    "items": [
      {{
        "title": "Feature title",
        "story": "As a [role], I want [feature], so that [benefit]",
        "acceptance_criteria": ["criteria 1", "criteria 2", "criteria 3"]
      }}
    ]
  }}
}}
"""

        # Call LLM
        result = await self._llm_service.generate(prompt)

        # Parse and save user stories
        if result.structuredOutput and result.structuredOutput.type == "user_stories":
            count = 0
            for item in result.structuredOutput.items:
                # Extract role from story text if present
                story_text = item.story if hasattr(
                    item, 'story') else str(item)
                role = "User"
                if hasattr(item, 'role') and item.role:
                    role = item.role
                elif "As a" in story_text:
                    role = story_text.split("As a")[1].split(
                        ",")[0].strip() if "," in story_text else "User"

                # Extract acceptance criteria from item
                acceptance_criteria = []
                if hasattr(item, 'acceptance_criteria') and item.acceptance_criteria:
                    if isinstance(item.acceptance_criteria, list):
                        acceptance_criteria = [
                            str(c) for c in item.acceptance_criteria if c]
                    elif isinstance(item.acceptance_criteria, str):
                        acceptance_criteria = [
                            c.strip() for c in item.acceptance_criteria.split('\n') if c.strip()]

                # Extract priority if available
                priority = "Medium"
                if hasattr(item, 'priority') and item.priority:
                    priority = item.priority if item.priority in [
                        "High", "Medium", "Low"] else "Medium"

                await self._output_repo.create_user_story(
                    document_id=document_id,
                    role=role,
                    feature=item.title if hasattr(
                        item, 'title') and item.title else story_text,
                    benefit=story_text,
                    acceptance_criteria=acceptance_criteria if acceptance_criteria else [
                        "Implementation meets feature requirements"],
                    priority=priority,
                )
                count += 1

            return count

        return 0

    async def regenerate_jira_tasks(self, document_id: uuid.UUID, clear_existing: bool = True) -> int:
        """Regenerate Jira tasks from document content.

        Args:
            document_id: UUID of the document to regenerate from
            clear_existing: If True, delete existing tasks before regenerating

        Returns: Number of tasks created
        """
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")

        # Clear existing tasks if requested
        if clear_existing:
            await self._output_repo.delete_jira_tasks_by_document(document_id)

        chunk_contents = "\n\n".join(
            [chunk.content for chunk in document.chunks[:10]])
        prompt = f"""You are an AI technical lead specializing in software development planning.

Based on the following product document, extract all technical tasks that need to be implemented.

For each task, provide:
- title: Short, action-oriented title (e.g., "Implement OAuth2 login", "Create user dashboard")
- description: Detailed description of what needs to be done
- acceptance_criteria: List of 2-4 acceptance criteria that are concrete and testable
- estimated_effort: Story points, time estimate, or size indicator (e.g., "3 points", "2 days", "Medium")

IMPORTANT:
- Every task MUST have 2-4 acceptance_criteria items. Do NOT return empty arrays.
- Every task MUST include an estimated_effort value.
- Acceptance criteria must be specific, testable conditions.

Example acceptance criteria:
- "API returns 200 OK for valid login credentials"
- "Invalid credentials return 401 Unauthorized"
- "Rate limiting triggers after 5 failed attempts"

Document content:
{chunk_contents}

Respond in JSON format with this structure:
{{
  "answer": "Brief summary of tasks identified",
  "structuredOutput": {{
    "type": "tasks",
    "items": [
      {{
        "title": "Task title",
        "description": "Detailed description of the task",
        "acceptance_criteria": ["criteria 1", "criteria 2", "criteria 3"],
        "estimated_effort": "3 points"
      }}
    ]
  }}
}}
"""

        result = await self._llm_service.generate(prompt)

        if result.structuredOutput and result.structuredOutput.type == "tasks":
            count = 0
            for item in result.structuredOutput.items:
                # Extract acceptance criteria from item
                acceptance_criteria = []
                if hasattr(item, 'acceptance_criteria') and item.acceptance_criteria:
                    if isinstance(item.acceptance_criteria, list):
                        acceptance_criteria = [
                            str(c) for c in item.acceptance_criteria if c]
                    elif isinstance(item.acceptance_criteria, str):
                        acceptance_criteria = [
                            c.strip() for c in item.acceptance_criteria.split('\n') if c.strip()]

                # Extract estimated effort
                estimated_effort = None
                if hasattr(item, 'estimated_effort') and item.estimated_effort:
                    estimated_effort = str(item.estimated_effort).strip()

                await self._output_repo.create_jira_task(
                    document_id=document_id,
                    title=item.title if hasattr(
                        item, 'title') and item.title else str(item),
                    description=item.description if hasattr(
                        item, 'description') and item.description else str(item),
                    acceptance_criteria=acceptance_criteria if acceptance_criteria else [
                        "Task implementation completed"],
                    estimated_effort=estimated_effort,
                )
                count += 1

            return count

        return 0

    async def regenerate_risks(self, document_id: uuid.UUID, clear_existing: bool = True) -> int:
        """Regenerate risks from document content.

        Args:
            document_id: UUID of the document to regenerate from
            clear_existing: If True, delete existing risks before regenerating

        Returns: Number of risks identified
        """
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")

        # Clear existing risks if requested
        if clear_existing:
            await self._output_repo.delete_risks_by_document(document_id)

        chunk_contents = "\n\n".join(
            [chunk.content for chunk in document.chunks[:10]])
        prompt = f"""You are an AI risk analyst specializing in project risk identification.

Based on the following product document, identify potential project risks.

For each risk, provide:
- description: What is the risk (specific and clear)
- severity: High, Medium, or Low based on potential impact
- category: Type of risk (e.g., "Technical", "Business", "Operational", "Security", "Schedule")
- mitigation: Specific mitigation or contingency strategy

IMPORTANT:
- Provide realistic, actionable mitigations.
- Consider technical dependencies, integration risks, and requirement clarity.

Document content:
{chunk_contents}

Respond in JSON format with this structure:
{{
  "answer": "Brief summary of risks identified",
  "structuredOutput": {{
    "type": "risks",
    "items": [
      {{
        "risk": "Risk description",
        "severity": "High|Medium|Low",
        "category": "Technical",
        "impact": "Mitigation strategy"
      }}
    ]
  }}
}}
"""

        result = await self._llm_service.generate(prompt)

        if result.structuredOutput and result.structuredOutput.type == "risks":
            count = 0
            for item in result.structuredOutput.items:
                # Extract severity if available
                severity = "Medium"
                if hasattr(item, 'severity') and item.severity:
                    severity = item.severity if item.severity in [
                        "High", "Medium", "Low"] else "Medium"

                # Extract category if available
                category = "General"
                if hasattr(item, 'category') and item.category:
                    category = str(item.category)

                await self._output_repo.create_risk(
                    document_id=document_id,
                    description=item.risk if hasattr(
                        item, 'risk') else str(item),
                    severity=severity,
                    category=category,
                    mitigation=item.impact if hasattr(
                        item, 'impact') else "Review and address during development",
                )
                count += 1

            return count

        return 0
