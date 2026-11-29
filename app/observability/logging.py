"""Structured JSON logging with mandatory PII/PHI redaction and trace correlation.

Zero `print()` statements are used anywhere in `app/`; all operational telemetry
and intent/outcome records flow through `StructuredJsonFormatter`.
"""

from __future__ import annotations

import datetime
import json
import logging
import sys
from typing import Any

from app.observability.tracing import get_current_trace_context
from app.security.pii_redactor import PIIRedactor, get_pii_redactor


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line Cloud Logging-compatible JSON objects."""

    def __init__(self, redactor: PIIRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or get_pii_redactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_ctx = get_current_trace_context()
        raw_payload = getattr(record, "structured_payload", {})
        redacted_payload = self._redactor.redact_value(raw_payload)
        redacted_message = self._redactor.redact_text(record.getMessage())

        log_obj: dict[str, Any] = {
            "timestamp_utc": datetime.datetime.now(datetime.UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event_type": getattr(record, "event_type", "application_log"),
            "message": redacted_message,
            "trace_id": getattr(record, "trace_id", None) or trace_ctx["trace_id"],
            "span_id": getattr(record, "span_id", None) or trace_ctx["span_id"],
            "session_id": getattr(record, "session_id", None),
            "agent_name": getattr(record, "agent_name", None),
            "payload": redacted_payload,
        }
        return json.dumps(log_obj, default=str)


def get_structured_logger(
    name: str = "medtriage",
    *,
    redactor: PIIRedactor | None = None,
) -> logging.Logger:
    """Return a logger configured with `StructuredJsonFormatter`."""
    logger = logging.getLogger(name)
    if not any(
        isinstance(h.formatter, StructuredJsonFormatter) for h in logger.handlers
    ):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(StructuredJsonFormatter(redactor=redactor))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def emit_structured_event(
    *,
    event_type: str,
    message: str,
    payload: dict[str, Any] | None = None,
    session_id: str | None = None,
    agent_name: str | None = None,
    level: int = logging.INFO,
    logger: logging.Logger | None = None,
) -> None:
    """Emit a PII-scrubbed structured JSON log event correlated to active OTEL trace."""
    target_logger = logger or get_structured_logger()
    target_logger.log(
        level,
        message,
        extra={
            "event_type": event_type,
            "structured_payload": payload or {},
            "session_id": session_id,
            "agent_name": agent_name,
        },
    )
