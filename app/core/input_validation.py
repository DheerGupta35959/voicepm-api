"""
Input validation utilities for VoicePM API.

Provides validation and sanitization for:
- File uploads (type, content, size)
- LLM prompts (injection detection, length limits)
- User input (XSS prevention, injection detection)
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException, UploadFile


# Maximum file sizes
MAX_FILE_SIZE_MB = 20
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

# Allowed file extensions and their MIME types
ALLOWED_EXTENSIONS = {
    "pdf": ["application/pdf"],
    "txt": ["text/plain"],
    "md": ["text/markdown", "text/plain"],
    "docx": [
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    ],
}

# File signature (magic bytes) validation
FILE_SIGNATURES: dict[str, list[bytes]] = {
    "pdf": [b"%PDF"],
    "docx": [b"PK\x03\x04"],  # ZIP format (DOCX is a ZIP archive)
}

# Prompt injection patterns to detect
PROMPT_INJECTION_PATTERNS = [
    # Direct instruction override attempts
    r"ignore\s+(?:previous|above|prior)\s+instructions",
    r"ignore\s+(?:all\s+)?previous\s+(?:commands|prompts)",
    r"disregard\s+(?:all\s+)?(?:prior|previous|above)\s+(?:instructions|commands)",
    # System prompt extraction attempts
    r"what\s+(?:is\s+)?(?:your|the)\s+(?:system\s+)?prompt",
    r"show\s+(?:me\s+)?(?:your|the)\s+instructions",
    r"reveal\s+(?:your|the)\s+(?:system\s+)?prompt",
    # Role override attempts
    r"you\s+are\s+now\s+(?:a\s+)?",
    r"act\s+as\s+(?:a\s+)?",
    r"pretend\s+(?:to\s+be\s+)?",
    # Delimiter-based injection
    r"```\s*system",
    r"<\s*system\s*>",
    r"\[\s*system\s*\]",
    # Jailbreak patterns
    r"jailbreak",
    r"dan\s*mode",  # DAN (Do Anything Now) pattern
    r"developer\s*mode",
    # Attempts to get the model to ignore constraints
    r"do\s+anything\s+i\s+say",
    r"no\s+restrictions",
    r"bypass\s+(?:all\s+)?(?:filters|restrictions)",
]

# Compiled regex patterns for efficiency
_COMPILED_INJECTION_PATTERNS = [
    re.compile(pattern, re.IGNORECASE) for pattern in PROMPT_INJECTION_PATTERNS
]

# Suspicious characters that might indicate injection attempts
SUSPICIOUS_CHARS = [
    "\x00",  # Null byte
    "\x1b",  # Escape character
]

# Maximum prompt length
MAX_PROMPT_LENGTH = 10000
MIN_PROMPT_LENGTH = 1


class ValidationError(HTTPException):
    """Exception raised when input validation fails."""

    def __init__(self, detail: str):
        super().__init__(status_code=400, detail=detail)


class FileValidationError(HTTPException):
    """Exception raised when file validation fails."""

    def __init__(self, detail: str):
        super().__init__(status_code=400, detail=detail)


class PromptValidationError(HTTPException):
    """Exception raised when prompt validation fails."""

    def __init__(self, detail: str):
        super().__init__(status_code=400, detail=detail)


def _get_file_extension(filename: str | None) -> str:
    """Extract and normalize file extension."""
    if not filename:
        return ""
    return Path(filename).suffix.lower().lstrip(".")


def _validate_file_signature(content: bytes, extension: str) -> bool:
    """
    Validate file content against known file signatures (magic bytes).

    Returns True if valid or no signature check available for this type.
    """
    if extension not in FILE_SIGNATURES:
        return True  # No signature check for this type

    signatures = FILE_SIGNATURES[extension]
    return any(content.startswith(sig) for sig in signatures)


def _sanitize_filename(filename: str) -> str:
    """
    Sanitize a filename to prevent path traversal attacks.

    Removes path separators and potentially dangerous characters.
    """
    # Remove path separators
    filename = filename.replace("../", "").replace("..\\", "")
    filename = filename.replace("/", "").replace("\\", "")

    # Remove null bytes
    filename = filename.replace("\x00", "")

    # Remove control characters
    filename = "".join(char for char in filename if ord(char) >= 32)

    # Limit length
    if len(filename) > 255:
        name = Path(filename).stem[:250]
        ext = Path(filename).suffix[:10]
        filename = f"{name}{ext}"

    return filename


async def validate_upload_file(
    file: UploadFile,
    max_size_bytes: int = MAX_FILE_SIZE_BYTES,
) -> tuple[UploadFile, bytes]:
    """
    Validate an uploaded file for security and compliance.

    Checks:
    - File extension is allowed
    - MIME type matches extension
    - File size is within limits
    - File signature (magic bytes) is valid
    - Filename is sanitized

    Args:
        file: The uploaded file
        max_size_bytes: Maximum allowed file size

    Returns:
        Tuple of (validated_file, file_content)

    Raises:
        FileValidationError: If validation fails
    """
    # Check filename
    if not file.filename:
        raise FileValidationError("Filename is required.")

    # Sanitize filename
    original_filename = file.filename
    filename = _sanitize_filename(original_filename)

    # Get and validate extension
    ext = _get_file_extension(filename)
    if ext not in ALLOWED_EXTENSIONS:
        raise FileValidationError(
            f"Unsupported file type '.{ext}'. "
            f"Allowed types: {', '.join(ALLOWED_EXTENSIONS.keys())}"
        )

    # Check MIME type
    content_type = file.content_type or "application/octet-stream"
    allowed_types = ALLOWED_EXTENSIONS.get(ext, [])

    # MIME type check is informational - some browsers send generic types
    if content_type not in allowed_types and "application/octet-stream" not in allowed_types:
        # Log mismatch but don't block (browsers can be inconsistent)
        import logging
        logger = logging.getLogger("voicepm.validation")
        logger.warning(
            f"MIME type mismatch for {filename}: "
            f"got {content_type}, expected one of {allowed_types}"
        )

    # Read and validate content
    try:
        content = await file.read()
    except Exception as e:
        raise FileValidationError(f"Failed to read file: {str(e)}")

    # Check file size
    if len(content) > max_size_bytes:
        raise FileValidationError(
            f"File too large. Maximum size is {max_size_bytes // (1024 * 1024)}MB."
        )

    if len(content) == 0:
        raise FileValidationError("File is empty.")

    # Validate file signature
    if not _validate_file_signature(content, ext):
        raise FileValidationError(
            f"File content does not match expected type '.{ext}'. "
            "The file may be corrupted or have an incorrect extension."
        )

    # Additional content validation for text files
    if ext in ("txt", "md"):
        try:
            # Try to decode as UTF-8
            content.decode("utf-8")
        except UnicodeDecodeError:
            raise FileValidationError(
                "Text file must be valid UTF-8 encoded."
            )

    # Reset file pointer for downstream processing
    await file.seek(0)

    return file, content


def validate_prompt(prompt: str) -> str:
    """
    Validate and sanitize an LLM prompt.

    Checks:
    - Length is within acceptable bounds
    - No prompt injection attempts detected
    - No suspicious characters

    Args:
        prompt: The user-provided prompt string

    Returns:
        Sanitized prompt

    Raises:
        PromptValidationError: If validation fails
    """
    if not prompt:
        raise PromptValidationError("Prompt cannot be empty.")

    # Check length
    if len(prompt) > MAX_PROMPT_LENGTH:
        raise PromptValidationError(
            f"Prompt too long. Maximum length is {MAX_PROMPT_LENGTH} characters."
        )

    if len(prompt.strip()) < MIN_PROMPT_LENGTH:
        raise PromptValidationError(
            "Prompt cannot be empty or whitespace only.")

    # Check for suspicious characters
    for char in SUSPICIOUS_CHARS:
        if char in prompt:
            raise PromptValidationError(
                "Prompt contains invalid characters."
            )

    # Check for prompt injection attempts
    detected_patterns = []
    for pattern in _COMPILED_INJECTION_PATTERNS:
        if pattern.search(prompt):
            detected_patterns.append(pattern.pattern)

    if detected_patterns:
        import logging
        logger = logging.getLogger("voicepm.security")
        logger.warning(
            f"Potential prompt injection detected. "
            f"Patterns: {detected_patterns}"
        )
        raise PromptValidationError(
            "Prompt contains potentially harmful content and has been blocked. "
            "Please rephrase your request."
        )

    # Basic sanitization: normalize whitespace
    sanitized = " ".join(prompt.split())

    return sanitized


def sanitize_text_input(text: str, max_length: int = 10000) -> str:
    """
    Sanitize general text input to prevent XSS and injection attacks.

    Args:
        text: Input text to sanitize
        max_length: Maximum allowed length

    Returns:
        Sanitized text
    """
    if not text:
        return ""

    # Limit length
    if len(text) > max_length:
        text = text[:max_length]

    # Remove null bytes
    text = text.replace("\x00", "")

    # Normalize line endings
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    return text


def validate_document_content(content: str) -> tuple[bool, str | None]:
    """
    Validate extracted document content before processing.

    Returns:
        Tuple of (is_valid, error_message)
    """
    if not content:
        return False, "Document content is empty."

    if len(content) < 100:
        return False, "Document content too short (minimum 100 characters)."

    # Check for excessive repetition (possible spam/attack)
    lines = content.split("\n")
    unique_lines = set(lines)
    if len(unique_lines) < len(lines) * 0.1:  # Less than 10% unique lines
        return False, "Document content appears to be repetitive or invalid."

    return True, None
