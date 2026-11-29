"""OpenTelemetry distributed tracing setup with Cloud Trace exporter support."""

from __future__ import annotations

import os
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)

_TRACING_INITIALIZED = False


def configure_tracing(
    *,
    service_name: str = "medtriage-agent",
    exporter: SpanExporter | None = None,
    enable_cloud_trace: bool | None = None,
) -> TracerProvider:
    """Configure an OpenTelemetry `TracerProvider` for distributed tracing.

    Uses Google Cloud Trace (`CloudTraceSpanExporter`) when `GOOGLE_CLOUD_PROJECT`
    and `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true` (or `enable_cloud_trace=True`)
    are set, or attaches a caller-provided `SpanExporter` (e.g., `InMemorySpanExporter`
    in tests).
    """
    global _TRACING_INITIALIZED
    resource = Resource.create({"service.name": service_name})

    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider):
        if exporter is not None:
            current.add_span_processor(SimpleSpanProcessor(exporter))
        _TRACING_INITIALIZED = True
        return current

    provider = TracerProvider(resource=resource)

    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    else:
        should_export_cloud = (
            enable_cloud_trace
            if enable_cloud_trace is not None
            else os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY", "").lower()
            in {"1", "true", "yes"}
        )
        project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        if should_export_cloud and project_id:
            try:
                from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

                provider.add_span_processor(
                    BatchSpanProcessor(CloudTraceSpanExporter(project_id=project_id))
                )
            except Exception:
                pass

    trace.set_tracer_provider(provider)
    _TRACING_INITIALIZED = True
    return provider


def get_tracer(name: str = "medtriage.agent") -> trace.Tracer:
    """Return an OpenTelemetry tracer scoped to MedTriage."""
    if not _TRACING_INITIALIZED:
        configure_tracing()
    return trace.get_tracer(name)


def get_current_trace_context() -> dict[str, Any]:
    """Return hex `trace_id` and `span_id` for the currently active OTEL span."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span is not None else None
    if ctx is None or not ctx.is_valid:
        return {"trace_id": None, "span_id": None}
    return {
        "trace_id": f"{ctx.trace_id:032x}",
        "span_id": f"{ctx.span_id:016x}",
    }
