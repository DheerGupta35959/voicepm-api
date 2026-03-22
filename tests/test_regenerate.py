from __future__ import annotations

import uuid

import pytest


@pytest.mark.asyncio
async def test_regenerate_user_stories_with_acceptance_criteria(client, db_session, monkeypatch):
    """Test that regenerate endpoint creates user stories with acceptance criteria."""
    from app.models.document import Document, DocumentChunk, UserStory
    from app.services.llm_service import LlmRagResult, LlmService
    from app.schemas.response import StructuredOutput, UserStoriesOutput, UserStoryItem

    # Mock LLM to return structured output with acceptance criteria
    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(
            answer="Found 2 user stories",
            structuredOutput=UserStoriesOutput(
                type="user_stories",
                items=[
                    UserStoryItem(
                        title="User Authentication",
                        story="As a user, I want to login with email, so that I can access my account",
                        role="user",
                        acceptance_criteria=[
                            "User can login with valid email and password",
                            "Invalid credentials show error message",
                            "Session persists for 30 days"
                        ],
                        priority="High"
                    ),
                    UserStoryItem(
                        title="Password Reset",
                        story="As a user, I want to reset my password, so that I can recover access",
                        role="user",
                        acceptance_criteria=[
                            "User can request password reset via email",
                            "Reset link expires after 24 hours"
                        ],
                        priority="Medium"
                    )
                ]
            )
        )

    monkeypatch.setattr(LlmService, "generate", fake_generate)

    # Create test document with chunks
    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Authentication requirements for the application",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    # Trigger regeneration
    resp = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/user-stories?replace=true"
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == 2
    assert body["type"] == "user_stories"

    # Verify user stories were created with acceptance criteria
    stories = await db_session.execute(
        select(UserStory).where(UserStory.document_id == doc.id)
    )
    stories = list(stories.scalars().all())
    assert len(stories) == 2

    # Check first story has acceptance criteria
    first_story = next(s for s in stories if "Authentication" in s.feature)
    assert len(first_story.acceptance_criteria) == 3
    assert "User can login with valid email and password" in first_story.acceptance_criteria


@pytest.mark.asyncio
async def test_regenerate_jira_tasks_with_acceptance_criteria_and_effort(client, db_session, monkeypatch):
    """Test that regenerate endpoint creates Jira tasks with acceptance criteria and estimated effort."""
    from app.models.document import Document, DocumentChunk, JiraTask
    from app.services.llm_service import LlmRagResult, LlmService
    from app.schemas.response import StructuredOutput, TasksOutput, TaskItem

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(
            answer="Found 2 tasks",
            structuredOutput=TasksOutput(
                type="tasks",
                items=[
                    TaskItem(
                        title="Implement OAuth2 Login",
                        description="Build OAuth2 authentication flow with Google and GitHub providers",
                        acceptance_criteria=[
                            "OAuth2 flow completes successfully",
                            "User session is created after authentication",
                            "Logout clears session tokens"
                        ],
                        estimated_effort="5 points"
                    ),
                    TaskItem(
                        title="Create Password Reset API",
                        description="Build REST API endpoints for password reset functionality",
                        acceptance_criteria=[
                            "POST /password/reset sends email",
                            "PUT /password/reset validates token"
                        ],
                        estimated_effort="3 points"
                    )
                ]
            )
        )

    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Technical implementation requirements",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    resp = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/jira-tasks?replace=true"
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == 2

    # Verify tasks with acceptance criteria and effort
    tasks = await db_session.execute(
        select(JiraTask).where(JiraTask.document_id == doc.id)
    )
    tasks = list(tasks.scalars().all())
    assert len(tasks) == 2

    first_task = next(t for t in tasks if "OAuth" in t.title)
    assert len(first_task.acceptance_criteria) == 3
    assert first_task.estimated_effort == "5 points"


@pytest.mark.asyncio
async def test_regenerate_replaces_existing_items(client, db_session, monkeypatch):
    """Test that regeneration with replace=true clears existing items."""
    from app.models.document import Document, DocumentChunk, UserStory
    from app.services.llm_service import LlmRagResult, LlmService
    from app.schemas.response import UserStoriesOutput, UserStoryItem
    from sqlalchemy import select

    call_count = 0

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        nonlocal call_count
        call_count += 1
        return LlmRagResult(
            answer="Found 1 story",
            structuredOutput=UserStoriesOutput(
                type="user_stories",
                items=[
                    UserStoryItem(
                        title=f"Story {call_count}",
                        story="As a user, I want something",
                        role="user",
                        acceptance_criteria=["Criteria for story"],
                        priority="Medium"
                    )
                ]
            )
        )

    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Test content",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    # First regeneration
    resp1 = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/user-stories?replace=true"
    )
    assert resp1.status_code == 200

    # Second regeneration should replace
    resp2 = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/user-stories?replace=true"
    )
    assert resp2.status_code == 200

    # Should still have only 1 story (replaced, not added)
    stories = await db_session.execute(
        select(UserStory).where(UserStory.document_id == doc.id)
    )
    stories = list(stories.scalars().all())
    assert len(stories) == 1
    assert stories[0].feature == "Story 2"


@pytest.mark.asyncio
async def test_regenerate_adds_new_items_when_replace_false(client, db_session, monkeypatch):
    """Test that regeneration with replace=false adds new items without clearing."""
    from app.models.document import Document, DocumentChunk, UserStory
    from app.services.llm_service import LlmRagResult, LlmService
    from app.schemas.response import UserStoriesOutput, UserStoryItem
    from sqlalchemy import select

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(
            answer="Found 1 story",
            structuredOutput=UserStoriesOutput(
                type="user_stories",
                items=[
                    UserStoryItem(
                        title="Another Story",
                        story="As a user, I want more",
                        role="user",
                        acceptance_criteria=["Another criteria"],
                        priority="Low"
                    )
                ]
            )
        )

    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Test content",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    # First regeneration (replace=true)
    resp1 = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/user-stories?replace=true"
    )
    assert resp1.status_code == 200

    # Second regeneration without replace (should add)
    resp2 = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/user-stories?replace=false"
    )
    assert resp2.status_code == 200

    # Should have 2 stories
    stories = await db_session.execute(
        select(UserStory).where(UserStory.document_id == doc.id)
    )
    stories = list(stories.scalars().all())
    assert len(stories) == 2


@pytest.mark.asyncio
async def test_regenerate_risks_with_severity_and_category(client, db_session, monkeypatch):
    """Test that regenerate endpoint creates risks with severity and category."""
    from app.models.document import Document, DocumentChunk, Risk
    from app.services.llm_service import LlmRagResult, LlmService
    from app.schemas.response import RisksOutput, RiskItem

    async def fake_generate(self: LlmService, prompt: str) -> LlmRagResult:
        return LlmRagResult(
            answer="Found 2 risks",
            structuredOutput=RisksOutput(
                type="risks",
                items=[
                    RiskItem(
                        risk="Third-party API dependency may cause downtime",
                        impact="Implement circuit breaker pattern and fallback",
                        severity="High",
                        category="Technical"
                    ),
                    RiskItem(
                        risk="User data privacy compliance requirements",
                        impact="Regular security audits and GDPR compliance",
                        severity="Medium",
                        category="Security"
                    )
                ]
            )
        )

    monkeypatch.setattr(LlmService, "generate", fake_generate)

    doc = Document(filename="prd.txt", status="completed", progress=100)
    db_session.add(doc)
    await db_session.commit()
    await db_session.refresh(doc)

    db_session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="Risk assessment content",
            embedding=[0.0] * 1536,
        )
    )
    await db_session.commit()

    resp = await client.post(
        f"/api/structured-outputs/documents/{doc.id}/regenerate/risks?replace=true"
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == 2

    # Verify risks with severity and category
    risks = await db_session.execute(
        select(Risk).where(Risk.document_id == doc.id)
    )
    risks = list(risks.scalars().all())
    assert len(risks) == 2

    high_risk = next(r for r in risks if r.severity == "High")
    assert high_risk.category == "Technical"
    assert "circuit breaker" in high_risk.mitigation.lower()
