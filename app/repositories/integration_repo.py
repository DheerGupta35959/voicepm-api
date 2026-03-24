"""Repository for integration credentials."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_credentials, encrypt_credentials
from app.models.integration import IntegrationCredential


class IntegrationRepository:
    """Repository for managing integration credentials."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_credential(
        self,
        user_id: uuid.UUID,
        provider: str,
    ) -> IntegrationCredential | None:
        """Get integration credential for a user and provider.

        Args:
            user_id: The user ID.
            provider: The provider name (jira, notion, slack).

        Returns:
            The credential if found, None otherwise.
        """
        result = await self._session.execute(
            select(IntegrationCredential)
            .where(IntegrationCredential.user_id == user_id)
            .where(IntegrationCredential.provider == provider)
            .where(IntegrationCredential.is_active == True)
        )
        return result.scalar_one_or_none()

    async def get_credential_by_id(
        self,
        credential_id: uuid.UUID,
    ) -> IntegrationCredential | None:
        """Get integration credential by ID.

        Args:
            credential_id: The credential ID.

        Returns:
            The credential if found, None otherwise.
        """
        result = await self._session.execute(
            select(IntegrationCredential)
            .where(IntegrationCredential.id == credential_id)
            .where(IntegrationCredential.is_active == True)
        )
        return result.scalar_one_or_none()

    async def list_credentials(
        self,
        user_id: uuid.UUID | None = None,
        provider: str | None = None,
    ) -> list[IntegrationCredential]:
        """List integration credentials.

        Args:
            user_id: Optional user ID filter.
            provider: Optional provider filter.

        Returns:
            List of credentials.
        """
        query = select(IntegrationCredential).where(
            IntegrationCredential.is_active == True
        )

        if user_id:
            query = query.where(IntegrationCredential.user_id == user_id)
        if provider:
            query = query.where(IntegrationCredential.provider == provider)

        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def create_credential(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        provider: str,
        credentials: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> IntegrationCredential:
        """Create a new integration credential.

        Args:
            tenant_id: The tenant ID.
            user_id: The user ID.
            provider: The provider name.
            credentials: The credentials to encrypt and store.
            settings: Optional provider-specific settings.

        Returns:
            The created credential.
        """
        encrypted = encrypt_credentials(credentials)

        credential = IntegrationCredential(
            tenant_id=tenant_id,
            user_id=user_id,
            provider=provider,
            credentials_encrypted=encrypted,
            settings=settings or {},
            is_active=True,
        )

        self._session.add(credential)
        await self._session.commit()
        await self._session.refresh(credential)

        return credential

    async def update_credential(
        self,
        credential_id: uuid.UUID,
        credentials: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
        is_active: bool | None = None,
    ) -> IntegrationCredential | None:
        """Update an integration credential.

        Args:
            credential_id: The credential ID.
            credentials: Optional new credentials to encrypt.
            settings: Optional new settings.
            is_active: Optional active status.

        Returns:
            The updated credential if found, None otherwise.
        """
        credential = await self.get_credential_by_id(credential_id)
        if not credential:
            return None

        if credentials is not None:
            credential.credentials_encrypted = encrypt_credentials(credentials)

        if settings is not None:
            credential.settings = settings

        if is_active is not None:
            credential.is_active = is_active

        await self._session.commit()
        await self._session.refresh(credential)

        return credential

    async def delete_credential(
        self,
        credential_id: uuid.UUID,
    ) -> bool:
        """Soft delete an integration credential (mark as inactive).

        Args:
            credential_id: The credential ID.

        Returns:
            True if deleted, False if not found.
        """
        credential = await self.get_credential_by_id(credential_id)
        if not credential:
            return False

        credential.is_active = False
        await self._session.commit()

        return True

    async def get_decrypted_credentials(
        self,
        credential_id: uuid.UUID,
    ) -> dict[str, Any] | None:
        """Get decrypted credentials for a credential.

        Args:
            credential_id: The credential ID.

        Returns:
            Decrypted credentials dict if found, None otherwise.
        """
        credential = await self.get_credential_by_id(credential_id)
        if not credential:
            return None

        return decrypt_credentials(credential.credentials_encrypted)

    async def get_decrypted_credentials_for_user(
        self,
        user_id: uuid.UUID,
        provider: str,
    ) -> dict[str, Any] | None:
        """Get decrypted credentials for a user and provider.

        Args:
            user_id: The user ID.
            provider: The provider name.

        Returns:
            Decrypted credentials dict if found, None otherwise.
        """
        credential = await self.get_credential(user_id, provider)
        if not credential:
            return None

        return decrypt_credentials(credential.credentials_encrypted)
