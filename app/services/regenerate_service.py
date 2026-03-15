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
    
    async def regenerate_user_stories(self, document_id: uuid.UUID) -> int:
        """Regenerate user stories from document content.
        
        Returns: Number of user stories created
        """
        # Get document with chunks
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")
        
        # Build prompt for user story extraction
        chunk_contents = "\n\n".join([chunk.content for chunk in document.chunks[:10]])  # Limit to first 10 chunks
        prompt = f"""Based on the following product document, extract all user stories. 
For each user story, provide:
- role: The type of user (e.g., "admin", "end user", "customer")
- feature: What they want to do
- benefit: Why they want to do it (the value)
- acceptance_criteria: List of acceptance criteria (2-4 items)
- priority: High, Medium, or Low

Document content:
{chunk_contents}

Respond in JSON format with this structure:
{{
  "answer": "Brief summary of what you found",
  "structuredOutput": {{
    "type": "user_stories",
    "items": [
      {{
        "title": "Feature title",
        "story": "As a [role], I want [feature], so that [benefit]"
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
                story_text = item.story if hasattr(item, 'story') else str(item)
                role = "User"
                if "As a" in story_text:
                    role = story_text.split("As a")[1].split(",")[0].strip() if "," in story_text else "User"
                
                await self._output_repo.create_user_story(
                    document_id=document_id,
                    role=role,
                    feature=item.title if hasattr(item, 'title') else story_text,
                    benefit=story_text,
                    acceptance_criteria=[],
                    priority="Medium",
                )
                count += 1
            
            return count
        
        return 0
    
    async def regenerate_jira_tasks(self, document_id: uuid.UUID) -> int:
        """Regenerate Jira tasks from document content.
        
        Returns: Number of tasks created
        """
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")
        
        chunk_contents = "\n\n".join([chunk.content for chunk in document.chunks[:10]])
        prompt = f"""Based on the following product document, extract all technical tasks that need to be implemented.
For each task, provide:
- title: Short descriptive title
- description: Detailed description of what needs to be done
- acceptance_criteria: List of acceptance criteria (2-4 items)
- estimated_effort: Story points or time estimate (optional)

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
        "description": "Detailed description"
      }}
    ]
  }}
}}
"""
        
        result = await self._llm_service.generate(prompt)
        
        if result.structuredOutput and result.structuredOutput.type == "tasks":
            count = 0
            for item in result.structuredOutput.items:
                await self._output_repo.create_jira_task(
                    document_id=document_id,
                    title=item.title if hasattr(item, 'title') else str(item),
                    description=item.description if hasattr(item, 'description') else str(item),
                    acceptance_criteria=[],
                    estimated_effort=None,
                )
                count += 1
            
            return count
        
        return 0
    
    async def regenerate_risks(self, document_id: uuid.UUID) -> int:
        """Regenerate risks from document content.
        
        Returns: Number of risks identified
        """
        document = await self._doc_repo.get_document(document_id)
        if not document:
            raise ValueError(f"Document {document_id} not found")
        
        chunk_contents = "\n\n".join([chunk.content for chunk in document.chunks[:10]])
        prompt = f"""Based on the following product document, identify potential project risks.
For each risk, provide:
- description: What is the risk
- severity: High, Medium, or Low
- category: Type of risk (e.g., "Technical", "Business", "Operational")
- mitigation: How to mitigate or address the risk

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
                await self._output_repo.create_risk(
                    document_id=document_id,
                    description=item.risk if hasattr(item, 'risk') else str(item),
                    severity="Medium",
                    category="General",
                    mitigation=item.impact if hasattr(item, 'impact') else "Review and address during development",
                )
                count += 1
            
            return count
        
        return 0
