from __future__ import annotations

import uuid

from app.core.config import Settings
from app.repositories.embedding_repo import EmbeddingRepository
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmRagResult, LlmService


class RagService:
    def __init__(
        self,
        settings: Settings,
        embedding_service: EmbeddingService,
        embedding_repo: EmbeddingRepository,
        llm_service: LlmService,
    ) -> None:
        self._settings = settings
        self._embedding_service = embedding_service
        self._embedding_repo = embedding_repo
        self._llm_service = llm_service

    async def answer_question(self, document_id: uuid.UUID, question: str) -> LlmRagResult:
        query_embedding = await self._embedding_service.embed_query(question)
        chunks = await self._embedding_repo.vector_search(
            document_id=document_id,
            query_embedding=query_embedding,
            top_k=self._settings.rag_top_k,
        )
        context = "\n\n---\n\n".join(chunk.content for chunk in chunks)
        prompt = self._build_prompt(context=context, question=question)
        return await self._llm_service.generate(prompt)

    def _build_prompt(self, context: str, question: str) -> str:
        return (
            "You are an AI product assistant.\n\n"
            "Use the following context from the product documentation to answer the question.\n\n"
            f"Context:\n{context}\n\n"
            f"Question:\n{question}\n\n"
            "If appropriate, generate structured outputs like:\n"
            "- user stories\n"
            "- engineering tasks\n"
            "- risks\n\n"
            "Return a single JSON object with this shape:\n"
            "{\n"
            '  "answer": "string",\n'
            '  "structuredOutput": {\n'
            '    "type": "tasks|user_stories|risks",\n'
            '    "items": []\n'
            "  } | null\n"
            "}\n"
            "Answer clearly."
        )
