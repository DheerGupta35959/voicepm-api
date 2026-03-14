from __future__ import annotations

from pathlib import Path

from langchain_text_splitters import TokenTextSplitter
from pypdf import PdfReader

from app.core.config import Settings


class DocumentProcessor:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._splitter = TokenTextSplitter(
            chunk_size=settings.chunk_size_tokens,
            chunk_overlap=settings.chunk_overlap_tokens,
            encoding_name="cl100k_base",
        )

    def extract_text(self, file_path: Path) -> str:
        ext = file_path.suffix.lower().lstrip(".")
        if ext == "pdf":
            reader = PdfReader(str(file_path))
            parts: list[str] = []
            for page in reader.pages:
                parts.append(page.extract_text() or "")
            return "\n".join(parts).strip()
        if ext in {"txt", "md"}:
            return file_path.read_text(encoding="utf-8", errors="ignore").strip()
        raise ValueError(f"Unsupported file extension: {ext}")

    def chunk_text(self, text: str) -> list[str]:
        if not text.strip():
            return []
        chunks = self._splitter.split_text(text)
        return [c.strip() for c in chunks if c and c.strip()]
