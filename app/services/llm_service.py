from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import Settings
from app.schemas.response import Citation, StructuredOutput


class LlmRagResult(BaseModel):
    answer: str
    structuredOutput: StructuredOutput | None = None
    citations: list[Citation] | None = None


class LlmService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(**settings.to_openai_kwargs())

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=0.5, max=4))
    async def generate(self, prompt: str) -> LlmRagResult:
        response = await self._client.chat.completions.create(
            model=self._settings.openai_chat_model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are an AI product assistant."},
                {"role": "user", "content": prompt},
            ],
        )

        content = response.choices[0].message.content or "{}"
        payload = self._safe_json_loads(content)
        try:
            return LlmRagResult.model_validate(payload)
        except ValidationError:
            answer = str(payload.get("answer")
                         or payload.get("response") or "").strip()
            if answer:
                return LlmRagResult(answer=answer, structuredOutput=None)
            return LlmRagResult(answer=content.strip(), structuredOutput=None)

    def _safe_json_loads(self, content: str) -> dict[str, Any]:
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return parsed
            return {"answer": str(parsed)}
        except json.JSONDecodeError:
            start = content.find("{")
            end = content.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    parsed = json.loads(content[start: end + 1])
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    pass
            return {"answer": content.strip()}
