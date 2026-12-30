"""Structured logging configuration using structlog with secret/PII scrubbing."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

_SENSITIVE_KEY_FRAGMENTS = (
    "api_key",
    "x-api-key",
    "authorization",
    "bearer",
    "secret",
    "password",
    "passcode",
    "token",
    "raw_text",
    "redacted_text",
    "contact_header",
    "claim_text",
    "full_name",
    "email",
    "phone",
    "postal",
    "cookie",
)

_SECRET_VALUE_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]+"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"(?i)\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b"),
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "daily_tokens",
        "max_daily_tokens",
    }:
        return False
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        scrubbed = value
        for pattern in _SECRET_VALUE_PATTERNS:
            scrubbed = pattern.sub("[REDACTED]", scrubbed)
        return scrubbed
    if isinstance(value, dict):
        return {
            k: "[REDACTED]" if _is_sensitive_key(str(k)) else _scrub_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    return value


def scrub_sensitive_fields(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Defense-in-depth structlog processor keeping secrets and personal data out of logs."""
    for key in list(event_dict.keys()):
        if key == "event":
            event_dict[key] = _scrub_value(event_dict[key])
        elif _is_sensitive_key(key):
            event_dict[key] = "[REDACTED]"
        else:
            event_dict[key] = _scrub_value(event_dict[key])
    return event_dict


def configure_logging(log_level: str = "INFO") -> None:
    """Configure stdlib + structlog JSON logging with sensitive-field scrubbing."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )
    # Provider URLs and transport details belong outside application logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            scrub_sensitive_fields,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
