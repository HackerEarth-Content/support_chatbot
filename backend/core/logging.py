"""structlog setup: JSON lines outside development (for log shipping), readable console locally."""

from __future__ import annotations

import structlog

from core.config import settings


def configure_logging() -> None:
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    if settings.ENVIRONMENT == "development":
        output_processors = [structlog.dev.ConsoleRenderer()]
    else:
        output_processors = [
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ]
    structlog.configure(
        processors=[*shared_processors, *output_processors], cache_logger_on_first_use=True
    )
