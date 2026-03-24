"""Encryption utilities for secure credential storage."""
from __future__ import annotations

import json
import logging
from typing import Any

from cryptography.fernet import Fernet

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


def get_fernet(settings: Settings | None = None) -> Fernet | None:
    """Get Fernet instance from settings encryption key.

    Args:
        settings: Optional settings instance. If not provided, will get from cache.

    Returns:
        Fernet instance or None if encryption key is not configured.
    """
    if settings is None:
        settings = get_settings()

    encryption_key = getattr(settings, "encryption_key", None)
    if not encryption_key:
        logger.warning(
            "ENCRYPTION_KEY not configured. Credentials will not be encrypted.")
        return None

    try:
        return Fernet(encryption_key.encode() if isinstance(encryption_key, str) else encryption_key)
    except Exception as e:
        logger.error(f"Failed to initialize Fernet: {e}")
        return None


def encrypt_credentials(credentials: dict[str, Any], settings: Settings | None = None) -> str:
    """Encrypt credentials dictionary to a base64-encoded string.

    Args:
        credentials: Dictionary containing credentials to encrypt.
        settings: Optional settings instance.

    Returns:
        Base64-encoded encrypted string, or JSON string if encryption is not available.
    """
    fernet = get_fernet(settings)
    json_data = json.dumps(credentials)

    if fernet is None:
        # Fallback: return JSON without encryption (for development only)
        logger.warning(
            "Encrypting credentials without encryption (ENCRYPTION_KEY not set)")
        return f"unencrypted:{json_data}"

    try:
        encrypted = fernet.encrypt(json_data.encode())
        return encrypted.decode()
    except Exception as e:
        logger.error(f"Failed to encrypt credentials: {e}")
        raise ValueError(f"Failed to encrypt credentials: {e}")


def decrypt_credentials(encrypted: str, settings: Settings | None = None) -> dict[str, Any]:
    """Decrypt base64-encoded string to credentials dictionary.

    Args:
        encrypted: Base64-encoded encrypted string.
        settings: Optional settings instance.

    Returns:
        Dictionary containing decrypted credentials.
    """
    # Handle unencrypted fallback (development only)
    if encrypted.startswith("unencrypted:"):
        json_data = encrypted[len("unencrypted:"):]
        return json.loads(json_data)

    fernet = get_fernet(settings)
    if fernet is None:
        logger.error(
            "Cannot decrypt credentials: ENCRYPTION_KEY not configured")
        raise ValueError(
            "Cannot decrypt credentials: encryption key not configured")

    try:
        decrypted = fernet.decrypt(encrypted.encode())
        return json.loads(decrypted.decode())
    except Exception as e:
        logger.error(f"Failed to decrypt credentials: {e}")
        raise ValueError(f"Failed to decrypt credentials: {e}")


def generate_encryption_key() -> str:
    """Generate a new Fernet encryption key.

    Returns:
        Base64-encoded encryption key.
    """
    return Fernet.generate_key().decode()
