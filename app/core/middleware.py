from __future__ import annotations

import uuid
from typing import Callable

from fastapi import Request, Response
from jose import JWTError
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.security import decode_token
from app.core.tenancy import set_current_tenant_id


# Public paths that don't require authentication
PUBLIC_PATHS: set[str] = {
    "/health",
    "/healthz",
    "/ready",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
}


def _is_public_path(path: str) -> bool:
    """Check if the request path is public (no auth required)."""
    if path in PUBLIC_PATHS:
        return True
    # Auth endpoints are mostly public (except /auth/me/*)
    if path.startswith("/auth/"):
        # These auth endpoints require authentication
        auth_protected = {
            "/auth/me/settings",
            "/auth/me/app-config",
            "/auth/change-password",
            "/auth/refresh",
        }
        if path in auth_protected or path.startswith("/auth/me/"):
            return False
        return True
    # Tenant resolve is public
    if path == "/auth/tenant-resolve":
        return True
    return False


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Middleware that extracts tenant ID from JWT token and sets it in context.

    This middleware:
    1. Skips authentication for public paths
    2. Extracts Bearer token from Authorization header
    3. Validates token and extracts tenant_id from 'tid' claim
    4. Sets tenant context via set_current_tenant_id()

    After this middleware runs, get_current_tenant_id() will return
    the tenant ID from the validated JWT token.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Response]
    ) -> Response:
        # Reset tenant context at start of each request
        set_current_tenant_id(None)

        path = request.url.path

        # Skip auth for public paths
        if _is_public_path(path):
            return await call_next(request)

        # Extract Authorization header
        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            # Let the endpoint handle authentication errors
            return await call_next(request)

        token = auth_header[7:]  # Remove "Bearer " prefix
        if not token:
            return await call_next(request)

        # Decode and validate token
        try:
            settings = get_settings()
            payload = decode_token(token, settings)
        except (ValueError, JWTError):
            # Let the endpoint handle invalid tokens
            return await call_next(request)

        # Validate token type
        token_type = payload.get("type") or payload.get("typ")
        if token_type != "access":
            return await call_next(request)

        # Extract tenant_id from token
        try:
            tenant_id = uuid.UUID(str(payload.get("tid")))
            set_current_tenant_id(tenant_id)
        except (ValueError, TypeError, AttributeError):
            # Invalid tenant in token
            pass

        return await call_next(request)
