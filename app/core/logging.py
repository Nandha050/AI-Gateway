from __future__ import annotations

import logging
import re
import sys
from typing import Any

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE),
    re.compile(r"(tai_[A-Za-z0-9_\-]{6,})"),
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(gsk_[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(AIza[0-9A-Za-z_\-]{10,})"),
    re.compile(r"(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^\s,'\"\}]+", re.IGNORECASE),
)


def redact_secrets(text: str) -> str:
    """Mask API keys, bearer tokens, and provider credentials in log output."""
    masked = text
    for pattern in SECRET_PATTERNS:
        if pattern.groups == 2:
            masked = pattern.sub(r"\1[REDACTED]", masked)
        elif pattern.groups == 1:
            if pattern.pattern.startswith("(Bearer"):
                masked = pattern.sub(r"\1[REDACTED]", masked)
            elif pattern.pattern.startswith("(x-goog"):
                masked = pattern.sub(r"\1[REDACTED]", masked)
            else:
                masked = pattern.sub("[REDACTED]", masked)
    return masked


class SecretRedactionFilter(logging.Filter):
    """Logging filter that strips secrets from formatted messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


class KeyValueFormatter(logging.Formatter):
    """Readable structured log formatter for gateway services."""

    def format(self, record: logging.LogRecord) -> str:
        base = (
            f"{self.formatTime(record, '%Y-%m-%dT%H:%M:%S%z')} "
            f"| {record.levelname:<8} "
            f"| {record.name} "
            f"| {redact_secrets(record.getMessage())}"
        )
        extras: dict[str, Any] = {
            k: v
            for k, v in record.__dict__.items()
            if k not in {
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "exc_info", "exc_text", "stack_info",
                "lineno", "funcName", "created", "msecs", "relativeCreated",
                "thread", "threadName", "processName", "process", "message",
                "taskName",
            }
        }
        if extras:
            pairs = " ".join(
                f"{k}={redact_secrets(str(v))}" for k, v in sorted(extras.items())
            )
            base = f"{base} | {pairs}"
        if record.exc_info:
            base = f"{base}\n{redact_secrets(self.formatException(record.exc_info))}"
        return base


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with secret redaction."""
    root = logging.getLogger()
    root.setLevel(level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(KeyValueFormatter())
    handler.addFilter(SecretRedactionFilter())

    root.handlers.clear()
    root.addHandler(handler)

    # Reduce noise from verbose HTTP clients while preserving errors.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
