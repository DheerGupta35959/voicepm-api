from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from langchain_text_splitters import TokenTextSplitter
from pypdf import PdfReader, PdfReadError

from app.core.config import Settings


@dataclass
class DocumentValidationResult:
    is_valid: bool
    warnings: list[str]
    quality_score: float  # 0.0 to 1.0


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
        if ext == "docx":
            from docx import Document
            doc = Document(str(file_path))
            parts = [para.text for para in doc.paragraphs if para.text.strip()]
            return "\n".join(parts).strip()
        raise ValueError(f"Unsupported file extension: {ext}")

    def chunk_text(self, text: str) -> list[str]:
        if not text.strip():
            return []
        chunks = self._splitter.split_text(text)
        return [c.strip() for c in chunks if c and c.strip()]

    def validate_document(self, text: str, file_path: Path) -> DocumentValidationResult:
        warnings: list[str] = []
        quality_score = 1.0

        # Check minimum text length
        min_length = self._settings.document_min_text_length
        if len(text) < min_length:
            warnings.append(
                f"Document text length ({len(text)} chars) is below minimum ({min_length} chars).")
            quality_score -= 0.3

        # Check for empty text
        if not text.strip():
            warnings.append("Document contains no extractable text.")
            quality_score = 0.0

        # Check character variety (not just numbers/symbols)
        letter_count = sum(1 for c in text if c.isalpha())
        total_count = sum(1 for c in text if c.isalnum())
        if total_count > 0 and letter_count / total_count < 0.3:
            warnings.append(
                "Document may contain mostly numbers or symbols rather than readable text.")
            quality_score -= 0.2

        # Check for potential encoding issues (repeated replacement characters)
        replacement_char_count = text.count('\ufffd')
        if replacement_char_count > len(text) * 0.01:
            warnings.append(
                "Document may have encoding issues (many replacement characters found).")
            quality_score -= 0.2

        # Check for reasonable word count
        word_count = len(text.split())
        if word_count < 20:
            warnings.append(
                f"Document contains very few words ({word_count}). Quality may be low.")
            quality_score -= 0.1

        # Clamp quality score
        quality_score = max(0.0, min(1.0, quality_score))

        # Determine validity based on quality threshold
        is_valid = quality_score >= self._settings.document_min_quality_score

        return DocumentValidationResult(
            is_valid=is_valid,
            warnings=warnings,
            quality_score=quality_score,
        )
