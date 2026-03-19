from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from app.core.config import Settings
from app.repositories.embedding_repo import EmbeddingRepository
from app.services.embedding_service import EmbeddingService
from app.services.llm_service import LlmService
from app.schemas.response import Citation, LlmRagResult as LlmRagResultBase

if TYPE_CHECKING:
    from app.models.message import Message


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

    async def answer_question(
        self,
        document_id: uuid.UUID,
        question: str,
        document_filename: str | None = None,
        conversation_history: list[Message] | None = None,
    ) -> LlmRagResultBase:
        has_chunks = await self._embedding_repo.has_chunks(document_id)
        if not has_chunks:
            return LlmRagResultBase(
                answer=(
                    "I don't have any processed documentation for this document yet. "
                    "If you just uploaded it, wait for processing to finish and try again."
                ),
                structuredOutput=None,
                citations=None,
            )
        query_embedding = await self._embedding_service.embed_query(question)
        chunks = await self._embedding_repo.vector_search(
            document_id=document_id,
            query_embedding=query_embedding,
            top_k=self._settings.rag_top_k,
        )
        context = "\n\n---\n\n".join(chunk.content for chunk in chunks)
        prompt = self._build_prompt(
            context=context,
            question=question,
            document_filename=document_filename,
            conversation_history=conversation_history,
        )
        result = await self._llm_service.generate(prompt)

        # Build citations from retrieved chunks
        # Score based on position (1.0 for top result, descending)
        citations = [
            Citation(
                content=chunk.content,
                chunk_index=chunk.chunk_index,
                document_name=document_filename or "Unknown",
                score=round(1.0 - (i * 0.1), 1),  # 1.0, 0.9, 0.8, etc.
            )
            for i, chunk in enumerate(chunks)
        ]

        return LlmRagResultBase(
            answer=result.answer,
            structuredOutput=result.structuredOutput,
            citations=citations,
        )

    async def answer_question_multi(
        self,
        document_ids: list[uuid.UUID],
        document_filenames: dict[uuid.UUID, str],
        question: str,
    ) -> LlmRagResultBase:
        """Query across multiple documents and aggregate results."""
        query_embedding = await self._embedding_service.embed_query(question)

        # Search all documents
        # (document_id, chunk, score)
        all_chunks: list[tuple[uuid.UUID, any, int]] = []
        for doc_id in document_ids:
            has_chunks = await self._embedding_repo.has_chunks(doc_id)
            if not has_chunks:
                continue
            chunks = await self._embedding_repo.vector_search(
                document_id=doc_id,
                query_embedding=query_embedding,
                top_k=self._settings.rag_top_k,
            )
            # Score based on position within each document
            for i, chunk in enumerate(chunks):
                score = round(1.0 - (i * 0.1), 1)
                all_chunks.append((doc_id, chunk, score))

        if not all_chunks:
            return LlmRagResultBase(
                answer=(
                    "I don't have any processed documentation for the selected documents yet. "
                    "If you just uploaded them, wait for processing to finish and try again."
                ),
                structuredOutput=None,
                citations=None,
            )

        # Sort by score descending and take top results
        all_chunks.sort(key=lambda x: x[2], reverse=True)
        top_chunks = all_chunks[:self._settings.rag_top_k]

        # Build context with document names
        context_parts = []
        citations = []
        for doc_id, chunk, score in top_chunks:
            doc_name = document_filenames.get(doc_id, "Unknown")
            context_parts.append(f"[Document: {doc_name}]\n{chunk.content}")
            citations.append(Citation(
                content=chunk.content,
                chunk_index=chunk.chunk_index,
                document_name=doc_name,
                score=score,
            ))

        context = "\n\n---\n\n".join(context_parts)
        prompt = self._build_prompt_multi(context=context, question=question)
        result = await self._llm_service.generate(prompt)

        return LlmRagResultBase(
            answer=result.answer,
            structuredOutput=result.structuredOutput,
            citations=citations,
        )

    def _build_prompt(
        self,
        context: str,
        question: str,
        document_filename: str | None,
        conversation_history: list[Message] | None = None,
    ) -> str:
        doc_line = f"Document filename: {document_filename}" if document_filename else "Document filename: (unknown)"

        history_section = ""
        if conversation_history:
            history_lines = []
            for m in conversation_history:
                role_label = "User" if m.role == "user" else "Assistant"
                history_lines.append(f"{role_label}: {m.content}")
            if history_lines:
                history_section = "\n\nConversation History:\n" + \
                    "\n".join(history_lines) + "\n"

        return (
            "You are an AI product assistant.\n\n"
            "Use ONLY the following context from the product documentation to answer the question.\n"
            "If the context does not contain the answer, say so explicitly. Do not invent names, features, or placeholders.\n\n"
            f"{doc_line}\n\n"
            f"Context:\n{context}\n\n"
            f"{history_section}"
            f"Question:\n{question}\n\n"
            "Return a JSON object with this shape:\n"
            "{\n"
            '  "answer": "string",\n'
            '  "structuredOutput": null\n'
            "}\n"
            "Answer clearly."
        )

    def _build_prompt_multi(self, context: str, question: str) -> str:
        return (
            "You are an AI product assistant.\n\n"
            "Use ONLY the following context from multiple product documents to answer the question.\n"
            "If the context does not contain the answer, say so explicitly. Do not invent names, features, or placeholders.\n"
            "When citing information, mention which document it comes from.\n\n"
            f"Context:\n{context}\n\n"
            f"Question:\n{question}\n\n"
            "Return a JSON object with this shape:\n"
            "{\n"
            '  "answer": "string",\n'
            '  "structuredOutput": null\n'
            "}\n"
            "Answer clearly."
        )
