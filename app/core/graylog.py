"""
Graylog/GELF logging handler for structured logging to Graylog servers.

This module provides:
- GELF format message construction
- UDP-based Graylog handler with connection failure handling
- Structured log metadata support
"""

from __future__ import annotations

import json
import logging
import socket
import struct
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings


# GELF version
GELF_VERSION = "1.1"

# Maximum message size for UDP (subtract GELF header overhead)
MAX_GELF_MESSAGE_SIZE = 8192

# Sensitive header keys to exclude from logging
SENSITIVE_HEADERS: set[str] = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "proxy-authorization",
    "x-tenant-id",  # Keep tenant ID internal only
}


@dataclass
class GELFMessage:
    """
    Represents a GELF (Graylog Extended Log Format) message.

    GELF is a JSON-based format for sending logs to Graylog.
    See: https://docs.graylog.org/docs/gelf
    """
    version: str = GELF_VERSION
    host: str = "voicepm"
    short_message: str = ""
    full_message: str = ""
    timestamp: float = field(default_factory=time.time)
    level: int = 6  # INFO by default (syslog levels)
    facility: str = "voicepm"
    extra: dict[str, Any] = field(default_factory=dict)

    # Additional GELF 1.1 fields
    line: int = 0
    file: str = ""

    def to_json(self) -> dict[str, Any]:
        """Convert to GELF-compatible JSON dict."""
        message: dict[str, Any] = {
            "version": self.version,
            "host": self.host,
            "short_message": self.short_message,
            "full_message": self.full_message,
            "timestamp": self.timestamp,
            "level": self.level,
            "facility": self.facility,
        }

        # Add optional fields
        if self.line:
            message["_line"] = self.line
        if self.file:
            message["_file"] = self.file

        # Add extra fields with underscore prefix (GELF convention)
        for key, value in self.extra.items():
            if value is not None:
                # Ensure key starts with underscore
                prefixed_key = key if key.startswith("_") else f"_{key}"
                message[prefixed_key] = value

        return message

    def to_bytes(self) -> bytes:
        """Serialize to bytes for UDP transmission."""
        json_str = json.dumps(self.to_json(), default=str)
        # GELF compression is optional but recommended
        return json_str.encode("utf-8", errors="replace")


class GraylogHandler(logging.Handler):
    """
    Custom logging handler that sends logs to Graylog via GELF over UDP.

    Features:
    - GELF 1.1 format compliance
    - Connection failure graceful handling
    - Configurable facility and host
    - Correlation ID support for distributed tracing
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 12201,
        facility: str = "voicepm",
        timeout: float = 5.0,
        app_name: str = "voicepm",
    ) -> None:
        super().__init__()
        self.host = host
        self.port = port
        self.facility = facility
        self.timeout = timeout
        self.app_name = app_name
        self._socket: socket.socket | None = None
        self._fallback_logger = logging.getLogger("voicepm.graylog.fallback")

    def _get_socket(self) -> socket.socket | None:
        """Get or create UDP socket with error handling."""
        if self._socket is not None:
            return self._socket

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self.timeout)
            self._socket = sock
            return sock
        except OSError as e:
            self._fallback_logger.warning(
                f"Failed to create Graylog socket: {e}")
            return None

    def _map_log_level(self, level: int) -> int:
        """Map Python log levels to Syslog levels used by GELF."""
        if level >= logging.CRITICAL:
            return 2  # CRITICAL/ALERT/EMERGENCY
        elif level >= logging.ERROR:
            return 3  # ERROR
        elif level >= logging.WARNING:
            return 4  # WARNING
        elif level >= logging.INFO:
            return 6  # INFO
        else:
            return 7  # DEBUG

    def _truncate_message(self, message: str, max_length: int = 10000) -> str:
        """Truncate message to prevent oversized packets."""
        if len(message) > max_length:
            return message[:max_length] + "... [truncated]"
        return message

    def emit(
        self,
        record: logging.LogRecord,
        correlation_id: str | None = None,
        extra_data: dict[str, Any] | None = None,
    ) -> None:
        """Send a log record to Graylog."""
        try:
            # Build extra fields from record
            extra: dict[str, Any] = {
                "logger_name": record.name,
                "logger_func": record.funcName,
                "logger_line": record.lineno,
                "thread_id": record.thread,
                "process_id": record.process,
            }

            # Add correlation ID if provided
            if correlation_id:
                extra["correlation_id"] = correlation_id

            # Add any additional data
            if extra_data:
                extra.update(extra_data)

            # Add exception info if present
            if record.exc_info:
                extra["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None

            # Build GELF message
            gelf_msg = GELFMessage(
                host=self.app_name,
                short_message=self._truncate_message(record.getMessage()),
                full_message=self._truncate_message(
                    record.getMessage() + "\n" + record.exc_text if record.exc_text else "",
                    max_length=50000,
                ),
                timestamp=record.created,
                level=self._map_log_level(record.levelno),
                facility=self.facility,
                file=record.pathname,
                line=record.lineno,
                extra=extra,
            )

            # Send via UDP
            sock = self._get_socket()
            if sock is None:
                # Fallback to standard logging
                self._fallback_logger.log(
                    record.levelno,
                    f"[Graylog fallback] {record.getMessage()}",
                )
                return

            try:
                message_bytes = gelf_msg.to_bytes()
                sock.sendto(message_bytes, (self.host, self.port))
            except OSError as e:
                # Connection failed - fallback to standard logging
                self._fallback_logger.warning(
                    f"Graylog send failed, falling back to stdout: {e}")
                self._fallback_logger.log(
                    record.levelno,
                    f"[Graylog fallback] {record.getMessage()}",
                )
                # Reset socket for next attempt
                self._socket = None

        except Exception as e:
            # Never let logging failures propagate
            self._fallback_logger.exception(
                f"Graylog handler exception: {e}")


class GraylogHandlerManager:
    """
    Manages Graylog handlers with lazy initialization and configuration updates.

    Usage:
        manager = GraylogHandlerManager()
        handler = manager.get_handler()
        logger.addHandler(handler)
    """

    _instance: GraylogHandlerManager | None = None

    def __init__(self) -> None:
        self._handler: GraylogHandler | None = None
        self._settings_hash: str = ""

    @classmethod
    def get_instance(cls) -> "GraylogHandlerManager":
        """Get singleton instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_handler(self) -> GraylogHandler | None:
        """Get or create Graylog handler based on current settings."""
        settings = get_settings()

        # Check if handler needs recreation (settings changed)
        settings_key = (
            f"{settings.graylog_host}:{settings.graylog_port}:"
            f"{settings.graylog_facility}:{settings.graylog_enabled}"
        )

        if settings.graylog_enabled:
            if self._handler is None or settings_key != self._settings_hash:
                self._handler = GraylogHandler(
                    host=settings.graylog_host,
                    port=settings.graylog_port,
                    facility=settings.graylog_facility,
                    timeout=settings.graylog_timeout_seconds,
                    app_name=settings.app_name,
                )
                self._settings_hash = settings_key
            return self._handler
        else:
            self._handler = None
            self._settings_hash = ""
            return None

    def setup_logging() -> None:
        """Configure Graylog handler for all relevant loggers."""
        manager = GraylogHandlerManager.get_instance()
        handler = manager.get_handler()

        if handler is None:
            return

        # Add handler to key loggers
        loggers_to_configure = [
            "voicepm",
            "voicepm.http",
            "voicepm.requests",
        ]

        for logger_name in loggers_to_configure:
            logger = logging.getLogger(logger_name)
            # Avoid duplicate handlers
            if not any(isinstance(h, GraylogHandler) for h in logger.handlers):
                logger.addHandler(handler)

        # Set log level from settings
        log_level = getattr(logging, get_settings().log_level, logging.INFO)
        root_logger = logging.getLogger("voicepm")
        root_logger.setLevel(log_level)


def generate_correlation_id() -> str:
    """Generate a unique correlation ID for request tracing."""
    return str(uuid.uuid4())


def get_correlation_id_from_request(request_headers: dict[str, str]) -> str | None:
    """
    Extract correlation ID from request headers.

    Checks common header names used for correlation/tracing:
    - X-Correlation-ID
    - X-Request-ID
    - X-Trace-ID
    - Request-ID
    """
    # Normalize header names to lowercase for lookup
    normalized_headers = {k.lower(): v for k, v in request_headers.items()}

    correlation_header_names = [
        "x-correlation-id",
        "x-request-id",
        "x-trace-id",
        "request-id",
    ]

    for header_name in correlation_header_names:
        if header_name in normalized_headers:
            return normalized_headers[header_name]

    return None
