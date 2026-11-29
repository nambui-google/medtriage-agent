"""Structured JSON logging and OpenTelemetry distributed tracing for MedTriage."""

from app.observability.logging import (
    StructuredJsonFormatter,
    emit_structured_event,
    get_structured_logger,
)
from app.observability.tracing import (
    configure_tracing,
    get_current_trace_context,
    get_tracer,
)

__all__ = [
    "StructuredJsonFormatter",
    "configure_tracing",
    "emit_structured_event",
    "get_current_trace_context",
    "get_structured_logger",
    "get_tracer",
]
