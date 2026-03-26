"""
Redis-based rate limiting for VoicePM API.

Provides rate limiting by IP address and by user ID with configurable limits.
"""

from __future__ import annotations

import time
from enum import Enum
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.redis import get_redis_client


class RateLimitTier(Enum):
    """Rate limit tiers for different endpoint types."""
    STRICT = "strict"      # Very limited (login, register)
    STANDARD = "standard"  # Normal API usage
    LENIENT = "lenient"    # Generous limits (file uploads, queries)
    PUBLIC = "public"      # Public endpoints (health, docs)


# Default rate limits: requests per window (seconds)
DEFAULT_LIMITS: dict[RateLimitTier, tuple[int, int]] = {
    RateLimitTier.STRICT: (5, 60),      # 5 requests per minute
    RateLimitTier.STANDARD: (100, 60),  # 100 requests per minute
    # 20 requests per minute (heavy operations)
    RateLimitTier.LENIENT: (20, 60),
    RateLimitTier.PUBLIC: (1000, 60),   # 1000 requests per minute
}

# Path prefixes and their rate limit tiers
PATH_TIERS: list[tuple[str, RateLimitTier]] = [
    ("/auth/login", RateLimitTier.STRICT),
    ("/auth/register", RateLimitTier.STRICT),
    ("/auth/refresh", RateLimitTier.STRICT),
    ("/auth/tenant-resolve", RateLimitTier.STRICT),
    ("/api/upload", RateLimitTier.LENIENT),
    ("/api/query", RateLimitTier.LENIENT),
    ("/api/voice", RateLimitTier.LENIENT),
    ("/health", RateLimitTier.PUBLIC),
    ("/healthz", RateLimitTier.PUBLIC),
    ("/ready", RateLimitTier.PUBLIC),
    ("/docs", RateLimitTier.PUBLIC),
    ("/redoc", RateLimitTier.PUBLIC),
    ("/openapi.json", RateLimitTier.PUBLIC),
]


def _get_tier_for_path(path: str) -> RateLimitTier:
    """Get the rate limit tier for a given path."""
    for prefix, tier in PATH_TIERS:
        if path.startswith(prefix):
            return tier
    return RateLimitTier.STANDARD


def _get_client_identifier(request: Request) -> str:
    """
    Get a unique identifier for the client.

    Uses X-Forwarded-For header if present (for proxied requests),
    otherwise uses the direct client IP.
    """
    # Check for forwarded IP (when behind proxy/load balancer)
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        # Take the first IP in the chain
        client_ip = forwarded_for.split(",")[0].strip()
    else:
        client_ip = request.client.host if request.client else "unknown"

    # Also consider user ID if authenticated (from token in cookie or header)
    # This is handled by extracting from the Authorization header or cookie
    auth_header = request.headers.get("authorization", "")
    user_id = ""

    if auth_header.startswith("Bearer "):
        # Use a hash of the token to identify the user
        import hashlib
        token = auth_header[7:]
        user_id = hashlib.sha256(token.encode()).hexdigest()[:16]
    else:
        # Check for cookie-based token
        token = request.cookies.get("voicepm_access_token")
        if token:
            import hashlib
            user_id = hashlib.sha256(token.encode()).hexdigest()[:16]

    if user_id:
        return f"user:{user_id}"
    return f"ip:{client_ip}"


class RateLimitExceeded(Exception):
    """Exception raised when rate limit is exceeded."""

    def __init__(self, limit: int, window: int, retry_after: int):
        self.limit = limit
        self.window = window
        self.retry_after = retry_after
        super().__init__(
            f"Rate limit exceeded. Retry after {retry_after} seconds.")


class RateLimiter:
    """Redis-based rate limiter using sliding window algorithm."""

    def __init__(self, redis_client=None):
        self._redis = redis_client

    def _get_redis(self):
        if self._redis is None:
            self._redis = get_redis_client()
        return self._redis

    async def is_allowed(
        self,
        key: str,
        limit: int,
        window: int
    ) -> tuple[bool, dict]:
        """
        Check if a request is allowed under the rate limit.

        Uses a sliding window counter algorithm.

        Args:
            key: Unique identifier for the client
            limit: Maximum number of requests allowed
            window: Time window in seconds

        Returns:
            Tuple of (allowed, metadata) where metadata contains rate limit info
        """
        redis = self._get_redis()
        now = time.time()
        window_start = now - window

        # Use Redis sorted set for sliding window
        # Key format: ratelimit:{tier}:{identifier}
        redis_key = f"ratelimit:{key}"

        # Remove old entries outside the window
        await redis.zremrangebyscore(redis_key, 0, window_start)

        # Count current requests in window
        current_count = await redis.zcard(redis_key)

        if current_count >= limit:
            # Get the oldest entry to calculate retry-after
            oldest = await redis.zrange(redis_key, 0, 0, withscores=True)
            if oldest:
                retry_after = int(oldest[0][1] + window - now)
            else:
                retry_after = window

            metadata = {
                "limit": limit,
                "remaining": 0,
                "window": window,
                "retry_after": max(1, retry_after),
            }
            return False, metadata

        # Add current request to the window
        await redis.zadd(redis_key, {str(now): now})

        # Set expiry on the key to auto-cleanup
        await redis.expire(redis_key, window)

        metadata = {
            "limit": limit,
            "remaining": limit - current_count - 1,
            "window": window,
            "retry_after": 0,
        }
        return True, metadata


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Middleware that enforces rate limits on incoming requests.

    Rate limits are applied per-client based on IP address or user ID.
    Different endpoints have different rate limit tiers.
    """

    def __init__(
        self,
        app,
        limits: dict[RateLimitTier, tuple[int, int]] | None = None,
        enabled: bool = True
    ):
        super().__init__(app)
        self.limits = limits or DEFAULT_LIMITS
        self.enabled = enabled
        self._limiter: RateLimiter | None = None

    def _get_limiter(self) -> RateLimiter:
        if self._limiter is None:
            self._limiter = RateLimiter()
        return self._limiter

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Response]
    ) -> Response:
        if not self.enabled:
            return await call_next(request)

        # Skip rate limiting for certain paths in development
        settings = get_settings()
        if settings.environment == "development" and not settings.redis_url:
            return await call_next(request)

        path = request.url.path
        tier = _get_tier_for_path(path)
        limit, window = self.limits.get(
            tier, DEFAULT_LIMITS[RateLimitTier.STANDARD])

        # Public endpoints skip rate limiting
        if tier == RateLimitTier.PUBLIC:
            return await call_next(request)

        client_id = _get_client_identifier(request)
        key = f"{tier.value}:{client_id}"

        try:
            limiter = self._get_limiter()
            allowed, metadata = await limiter.is_allowed(key, limit, window)

            if not allowed:
                from fastapi.responses import JSONResponse
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Rate limit exceeded. Please try again later.",
                        "retry_after": metadata["retry_after"],
                    },
                    headers={
                        "Retry-After": str(metadata["retry_after"]),
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Window": str(window),
                    }
                )

            # Process the request
            response = await call_next(request)

            # Add rate limit headers to response
            response.headers["X-RateLimit-Limit"] = str(limit)
            response.headers["X-RateLimit-Remaining"] = str(
                metadata["remaining"])
            response.headers["X-RateLimit-Window"] = str(window)

            return response

        except Exception as e:
            # Log error but don't block the request if rate limiting fails
            import logging
            logger = logging.getLogger("voicepm.rate_limit")
            logger.error(f"Rate limiting error: {e}")
            return await call_next(request)


def get_rate_limiter() -> RateLimiter:
    """Get a rate limiter instance."""
    return RateLimiter()
