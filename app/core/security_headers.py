"""
Security headers middleware for VoicePM API.

Adds essential security headers to all HTTP responses including:
- Content Security Policy (CSP)
- HTTP Strict Transport Security (HSTS)
- X-Frame-Options
- X-Content-Type-Options
- X-XSS-Protection
- Referrer-Policy
- Permissions-Policy
"""

from __future__ import annotations

from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings


# Default Content Security Policy
# Restrictive default that can be customized per environment
DEFAULT_CSP = {
    "default-src": ["'self'"],
    "script-src": ["'self'"],
    # unsafe-inline often needed for SPAs
    "style-src": ["'self'", "'unsafe-inline'"],
    "img-src": ["'self'", "data:", "blob:"],
    "font-src": ["'self'"],
    "connect-src": ["'self'"],
    "media-src": ["'self'"],
    "object-src": ["'none'"],
    "frame-ancestors": ["'none'"],  # Equivalent to X-Frame-Options: DENY
    "form-action": ["'self'"],
    "base-uri": ["'self'"],
    "upgrade-insecure-requests": [],
}

# Permissions Policy (formerly Feature Policy)
# Disables unnecessary browser features
DEFAULT_PERMISSIONS_POLICY = {
    "accelerometer": "",
    "camera": "",
    "geolocation": "",
    "gyroscope": "",
    "magnetometer": "",
    "microphone": "",
    "payment": "",
    "usb": "",
}


def _build_csp_header(csp_dict: dict[str, list[str]]) -> str:
    """Build a Content-Security-Policy header string from a dictionary."""
    directives = []
    for directive, values in csp_dict.items():
        if values:
            directives.append(f"{directive} {' '.join(values)}")
        else:
            directives.append(directive)
    return "; ".join(directives)


def _build_permissions_policy(policy_dict: dict[str, str]) -> str:
    """Build a Permissions-Policy header string from a dictionary."""
    policies = []
    for feature, value in policy_dict.items():
        if value:
            policies.append(f"{feature}={value}")
        else:
            policies.append(f"{feature}=()")
    return ", ".join(policies)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Middleware that adds security headers to all responses.

    Headers added:
    - Strict-Transport-Security (HSTS): Enforces HTTPS
    - X-Content-Type-Options: Prevents MIME type sniffing
    - X-Frame-Options: Prevents clickjacking
    - X-XSS-Protection: Enables browser XSS filter
    - Content-Security-Policy: Restricts resource loading
    - Referrer-Policy: Controls referrer information
    - Permissions-Policy: Restricts browser features
    """

    def __init__(
        self,
        app,
        csp: dict[str, list[str]] | None = None,
        permissions_policy: dict[str, str] | None = None,
        hsts_max_age: int = 31536000,  # 1 year
        hsts_include_subdomains: bool = True,
        hsts_preload: bool = True,
    ):
        super().__init__(app)
        self.csp = csp or DEFAULT_CSP
        self.permissions_policy = permissions_policy or DEFAULT_PERMISSIONS_POLICY
        self.hsts_max_age = hsts_max_age
        self.hsts_include_subdomains = hsts_include_subdomains
        self.hsts_preload = hsts_preload

    def _get_hsts_header(self) -> str:
        """Build the HSTS header value."""
        value = f"max-age={self.hsts_max_age}"
        if self.hsts_include_subdomains:
            value += "; includeSubDomains"
        if self.hsts_preload:
            value += "; preload"
        return value

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Response]
    ) -> Response:
        settings = get_settings()

        # Get response from next middleware/endpoint
        response = await call_next(request)

        # Add X-Content-Type-Options (prevents MIME type sniffing)
        response.headers["X-Content-Type-Options"] = "nosniff"

        # Add X-Frame-Options (prevents clickjacking)
        response.headers["X-Frame-Options"] = "DENY"

        # Add X-XSS-Protection (enables browser XSS filter)
        response.headers["X-XSS-Protection"] = "1; mode=block"

        # Add Referrer-Policy (controls referrer information)
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # Add Permissions-Policy (restricts browser features)
        response.headers["Permissions-Policy"] = _build_permissions_policy(
            self.permissions_policy
        )

        # Add HSTS in production (enforces HTTPS)
        if settings.environment == "production":
            response.headers["Strict-Transport-Security"] = self._get_hsts_header()

        # Build and add Content-Security-Policy
        # Customize CSP based on environment and endpoint
        csp = dict(self.csp)

        # Check if this is an API docs endpoint (Swagger UI or ReDoc)
        path = request.url.path
        is_docs_endpoint = path in (
            "/docs", "/redoc", "/openapi.json") or path.startswith("/docs/")

        if is_docs_endpoint:
            # Permissive CSP for API documentation pages (Swagger UI, ReDoc)
            # These pages need to load external resources from CDNs
            csp["script-src"] = ["'self'", "'unsafe-eval'",
                                 "'unsafe-inline'", "https://cdn.jsdelivr.net"]
            csp["style-src"] = ["'self'", "'unsafe-inline'",
                                "https://cdn.jsdelivr.net"]
            csp["img-src"] = ["'self'", "data:",
                              "blob:", "https://fastapi.tiangolo.com"]
        elif settings.environment == "development":
            # More permissive CSP for development (allows localhost)
            csp["connect-src"] = ["'self'",
                                  "http://localhost:*", "ws://localhost:*"]
            # For React dev tools
            csp["script-src"] = ["'self'", "'unsafe-eval'"]
        else:
            # Production CSP - more restrictive
            # Allow API connections
            api_url = str(settings.openai_base_url)
            csp["connect-src"] = ["'self'", api_url]

        response.headers["Content-Security-Policy"] = _build_csp_header(csp)

        # Add additional security headers
        response.headers["X-DNS-Prefetch-Control"] = "off"
        response.headers["X-Download-Options"] = "noopen"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"

        return response


def add_security_headers_middleware(app) -> None:
    """Add security headers middleware to a FastAPI app."""
    app.add_middleware(SecurityHeadersMiddleware)
