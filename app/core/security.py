from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import Settings


_pwd_context = CryptContext(schemes=[
                            "bcrypt"], deprecated="auto", bcrypt__rounds=12, bcrypt__truncate_error=False)


def hash_password(password: str) -> str:
    # bcrypt has a 72-byte limit; truncate to avoid ValueError
    truncated = password.encode("utf-8")[:72].decode("utf-8", errors="ignore")
    return _pwd_context.hash(truncated)


def verify_password(password: str, password_hash: str) -> bool:
    # bcrypt has a 72-byte limit; truncate to match hash_password
    truncated = password.encode("utf-8")[:72].decode("utf-8", errors="ignore")
    return _pwd_context.verify(truncated, password_hash)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_access_token(*, user_id: uuid.UUID, tenant_id: uuid.UUID, settings: Settings) -> str:
    expires = _now() + timedelta(minutes=settings.jwt_access_token_minutes)
    payload: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "sub": str(user_id),
        "tid": str(tenant_id),
        "type": "access",
        "exp": expires,
        "iat": _now(),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(*, user_id: uuid.UUID, tenant_id: uuid.UUID, settings: Settings) -> str:
    expires = _now() + timedelta(days=settings.jwt_refresh_token_days)
    payload: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "sub": str(user_id),
        "tid": str(tenant_id),
        "type": "refresh",
        "exp": expires,
        "iat": _now(),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str, settings: Settings) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require_exp": True,
                     "require_iat": True, "require_sub": True},
        )
    except JWTError as e:
        raise ValueError("Invalid token") from e
