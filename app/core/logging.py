"""
Logging configuration and HTTP request/response middleware for VoicePM.

This module provides:
- Application-wide logging configuration
- Comprehensive HTTP request/response logging middleware
- Graylog integration for structured logging
- Prometheus metrics for request observability
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import time
from typing import Callable
from uuid import UUID

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings
from app.core.graylog import (
    GraylogHandler,
    GraylogHandlerManager,
    generate_correlation_id,
    get_correlation_id_from_request,
)


# Prometheus metrics
REQUEST_COUNT = Counter(
    "voicepm_http_requests_total",
    "Total HTTP requests.",
    labelnames=("method", "path", "status"),
)
REQUEST_LATENCY = Histogram(
    "voicepm_http_request_duration_seconds",
    "HTTP request latency in seconds.",
    labelnames=("method", "path"),
    buckets=(0.005, 0.01, 0.02, 0.05, 0.1, 0.15,
             0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)

# Sensitive headers to exclude from logging
SENSITIVE_HEADERS: set[str] = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "proxy-authorization",
}

# Content types that are safe to log
SAFE_CONTENT_TYPES: set[str] = {
    "application/json",
    "text/plain",
    "text/html",
    "application/xml",
}


class LoggableRequest:
    """
    Wrapper around Request that captures all relevant information for logging.

    This class ensures we don't interfere with the request lifecycle while
    capturing all necessary data for comprehensive logging.
    """

    def __init__(self, request: Request) -> None:
        self.method = request.method
        self.url = str(request.url)
        self.path = request.url.path
        self.query_params = dict(request.query_params)
        self._headers: dict[str, str] = {}
        self._client_ip: str | None = None
        self._user_agent: str | None = None
        self._correlation_id: str | None = None

        # Capture headers safely
        self._capture_headers(request.headers)

        # Capture client info
        self._capture_client_info(request)

    def _capture_headers(self, headers: Headers) -> None:
        """Capture headers excluding sensitive ones."""
        for key, value in headers.items():
            if key.lower() not in SENSITIVE_HEADERS:
                self._headers[key] = value
            else:
                self._headers[key] = "[REDACTED]"

    def _capture_client_info(self, request: Request) -> None:
        """Extract client IP and user agent."""
        # Check for forwarded headers (common with proxies/load balancers)
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for:
            self._client_ip = forwarded_for.split(",")[0].strip()
        elif request.client:
            self._client_ip = request.client.host

        self._user_agent = request.headers.get("user-agent")

        # Check for existing correlation ID
        self._correlation_id = get_correlation_id_from_request(
            dict(request.headers))

    @property
    def headers(self) -> dict[str, str]:
        return self._headers

    @property
    def client_ip(self) -> str | None:
        return self._client_ip

    @property
    def user_agent(self) -> str | None:
        return self._user_agent

    @property
    def correlation_id(self) -> str | None:
        return self._correlation_id


class LoggableResponse:
    """
    Wrapper that captures response data for logging.
    """

    def __init__(self, response: Response) -> None:
        self.status_code = response.status_code
        self._headers: dict[str, str] = {}

        # Capture headers excluding sensitive ones
        for key, value in response.headers.items():
            if key.lower() not in SENSITIVE_HEADERS:
                self._headers[key] = value
            else:
                self._headers[key] = "[REDACTED]"

    @property
    def headers(self) -> dict[str, str]:
        return self._headers


class RequestLoggingMiddleware:
    """
    Comprehensive HTTP request/response logging middleware for FastAPI.

    Features:
    - Logs request method, path, query parameters, headers, and body
    - Logs response status code, headers, and body
    - Tracks request duration
    - Generates/extracts correlation IDs for distributed tracing
    - Integrates with Graylog for structured logging
    - Configurable via environment variables
    - Excludes sensitive paths and headers

    Inspired by ASP.NET Core request logging middleware patterns.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._settings = get_settings()
        self._logger = logging.getLogger("voicepm.http")
        self._graylog_manager = GraylogHandlerManager.get_instance()

    def _should_exclude_path(self, path: str) -> bool:
        """Check if the path should be excluded from logging."""
        exclude_paths = self._settings.log_middleware_exclude_paths
        return any(
            path == excluded or path.startswith(excluded.rstrip("/") + "/")
            for excluded in exclude_paths
        )

    def _is_safe_content_type(self, content_type: str | None) -> bool:
        """Check if content type is safe to log."""
        if not content_type:
            return False
        return any(ct in content_type for ct in SAFE_CONTENT_TYPES)

    def _format_body(
        self,
        body: bytes | None,
        max_size: int | None = None,
    ) -> str | None:
        """
        Format request/response body for logging.

        Args:
            body: Raw body bytes
            max_size: Maximum size to log (truncates if larger)

        Returns:
            Formatted body string or None
        """
        if not body:
            return None

        if not self._settings.log_middleware_log_body:
            return "[BODY LOGGING DISABLED]"

        max_size = max_size or self._settings.log_middleware_max_body_size

        if len(body) > max_size:
            return f"[BODY TRUNCATED: {len(body)} bytes -> {max_size} bytes]"

        try:
            # Try to format as JSON for readability
            text = body.decode("utf-8", errors="replace")
            try:
                parsed = json.loads(text)
                return json.dumps(parsed, indent=2, ensure_ascii=False)
            except json.JSONDecodeError:
                return text
        except Exception:
            return f"[BINARY BODY: {len(body)} bytes]"

    def _build_request_log_data(
        self,
        log_request: LoggableRequest,
        correlation_id: str,
    ) -> dict:
        """Build structured data for request logging."""
        data = {
            "type": "request",
            "http_method": log_request.method,
            "path": log_request.url,
            "query_params": log_request.query_params,
            "client_ip": log_request.client_ip,
            "user_agent": log_request.user_agent,
            "correlation_id": correlation_id,
        }

        if self._settings.log_middleware_log_headers:
            data["request_headers"] = log_request.headers

        return data

    def _build_response_log_data(
        self,
        log_response: LoggableResponse,
        duration_ms: float,
        correlation_id: str,
        response_body: str | None = None,
    ) -> dict:
        """Build structured data for response logging."""
        data = {
            "type": "response",
            "status_code": log_response.status_code,
            "duration_ms": round(duration_ms, 2),
            "correlation_id": correlation_id,
        }

        if self._settings.log_middleware_log_headers:
            data["response_headers"] = log_response.headers

        if response_body:
            data["response_body"] = response_body

        return data

    def _log_structured(
        self,
        message: str,
        level: int,
        extra_data: dict,
        correlation_id: str | None = None,
    ) -> None:
        """Log a structured message to both standard logger and Graylog."""
        # Add extra data to logger
        extra_keys = {f"_{k}": v for k, v in extra_data.items()}

        # Log to standard logger
        record = self._logger.makeRecord(
            self._logger.name,
            level,
            "",
            0,
            message,
            (),
            None,
        )

        # Add extra fields
        for key, value in extra_keys.items():
            setattr(record, key, value)
        if correlation_id:
            setattr(record, "_correlation_id", correlation_id)

        self._logger.handle(record)

        # Send to Graylog if configured
        graylog_handler = self._graylog_manager.get_handler()
        if graylog_handler:
            try:
                graylog_handler.emit(
                    record,
                    correlation_id=correlation_id,
                    extra_data=extra_data,
                )
            except Exception:
                pass  # Never let Graylog failures affect request handling

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """ASGI application handler."""
        # Only process HTTP requests
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Extract request info
        method = scope["method"]
        path = scope.get("root_path", "") + scope["path"]

        # Check exclusion
        if self._should_exclude_path(path):
            await self.app(scope, receive, send)
            return

        # Extract correlation ID from headers
        headers = dict(scope.get("headers", []))
        correlation_id = get_correlation_id_from_request(headers)
        if not correlation_id:
            correlation_id = generate_correlation_id()

        # Create loggable request
        log_request = LoggableRequest(Request(scope, receive))

        # Start timing
        start_time = time.perf_counter()

        # Log incoming request
        request_data = self._build_request_log_data(
            log_request, correlation_id)
        self._log_structured(
            f"Incoming request: {method} {path}",
            logging.INFO,
            request_data,
            correlation_id,
        )

        # Response tracking
        response_body_chunks: list[bytes] = []
        status_code = 500
        response_headers: dict[str, str] = {}

        async def send_wrapper(message: dict) -> None:
            """Capture response data."""
            nonlocal status_code, response_headers

            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = {
                    k.decode(): v.decode()
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                if message.get("body"):
                    response_body_chunks.append(message["body"])

            await send(message)

        try:
            # Process request
            await self.app(scope, receive, send_wrapper)

        except Exception as e:
            duration = (time.perf_counter() - start_time) * 1000

            # Log error
            error_data = {
                **request_data,
                "type": "request_error",
                "duration_ms": round(duration, 2),
                "error_type": type(e).__name__,
                "error_message": str(e),
            }
            self._log_structured(
                f"Request error: {method} {path} - {type(e).__name__}: {e}",
                logging.ERROR,
                error_data,
                correlation_id,
            )
            raise

        # Calculate duration
        duration_ms = (time.perf_counter() - start_time) * 1000

        # Build response info
        log_response = LoggableResponse(
            Response(
                status_code=status_code,
                headers=response_headers,
            )
        )

        # Get response body
        response_body = None
        if response_body_chunks:
            full_body = b"".join(response_body_chunks)
            content_type = response_headers.get("content-type", "")
            if self._is_safe_content_type(content_type):
                response_body = self._format_body(full_body)
            else:
                response_body = f"[NON-TEXT BODY: {len(full_body)} bytes]"

        # Log response
        response_data = self._build_response_log_data(
            log_response,
            duration_ms,
            correlation_id,
            response_body,
        )

        self._log_structured(
            f"Response: {method} {path} - {status_code} ({duration_ms:.2f}ms)",
            logging.INFO if status_code < 400 else logging.WARNING,
            response_data,
            correlation_id,
        )

        # Update Prometheus metrics
        route = scope.get("route")
        route_path = getattr(route, "path", path) if route else path
        REQUEST_COUNT.labels(method, route_path, str(status_code)).inc()
        REQUEST_LATENCY.labels(method, route_path).observe(duration_ms / 1000)


def configure_logging() -> None:
    """
    Configure application-wide logging based on settings.

    Sets up:
    - Console handler with colored output
    - Graylog handler if enabled
    - Log levels from settings
    """
    settings = get_settings()

    # Determine log level
    log_level = getattr(logging, settings.log_level, logging.INFO)

    # Configure root logger
    root_logger = logging.getLogger("voicepm")
    root_logger.setLevel(log_level)

    # Remove existing handlers to avoid duplicates
    root_logger.handlers.clear()

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)

    # Format matching existing style
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    # Setup Graylog if enabled
    if settings.graylog_enabled:
        try:
            GraylogHandlerManager.setup_logging()
            root_logger.info(
                f"Graylog logging enabled: {settings.graylog_host}:{settings.graylog_port}"
            )
        except Exception as e:
            root_logger.warning(f"Failed to setup Graylog logging: {e}")

    # Set specific logger levels
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.error").setLevel(log_level)


def _path_template(request: Request) -> str:
    """Extract path template from request for consistent metric labeling."""
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    return str(path)


def register_observability(app: FastAPI) -> None:
    """
    Register observability features including:
    - Prometheus metrics endpoint
    - Basic request logging (for metrics)

    Note: The comprehensive request logging middleware is registered
    separately in main.py after CORS and tenant middleware.
    """
    logger = logging.getLogger("voicepm.http")

    @app.middleware("http")
    async def basic_request_logging_middleware(
        request: Request, call_next: Callable[[Request], Response]
    ) -> Response:
        """
        Basic request logging for metrics collection.

        This middleware complements Prometheus metrics with structured
        log output. The comprehensive logging is handled separately.
        """
        start = time.perf_counter()
        path = _path_template(request)
        try:
            response = await call_next(request)
        except Exception:
            duration = time.perf_counter() - start
            REQUEST_COUNT.labels(request.method, path, "500").inc()
            REQUEST_LATENCY.labels(request.method, path).observe(duration)
            logger.exception(
                "Unhandled error method=%s path=%s duration_ms=%.2f",
                request.method,
                path,
                duration * 1000,
            )
            raise

        duration = time.perf_counter() - start
        REQUEST_COUNT.labels(request.method, path,
                             str(response.status_code)).inc()
        REQUEST_LATENCY.labels(request.method, path).observe(duration)
        logger.info(
            "request method=%s path=%s status=%s duration_ms=%.2f",
            request.method,
            path,
            response.status_code,
            duration * 1000,
        )
        return response

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        """Prometheus metrics endpoint."""
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def register_request_logging_middleware(app: FastAPI) -> None:
    """
    Register the comprehensive request logging middleware.

    This should be called after CORS and tenant middleware in main.py.
    """
    settings = get_settings()

    if not settings.log_middleware_enabled:
        logging.getLogger("voicepm").info(
            "Request logging middleware is disabled")
        return

    app.add_middleware(RequestLoggingMiddleware)
    logging.getLogger("voicepm").info(
        f"Request logging middleware enabled "
        f"(log_body={settings.log_middleware_log_body}, "
        f"log_headers={settings.log_middleware_log_headers})"
    )
