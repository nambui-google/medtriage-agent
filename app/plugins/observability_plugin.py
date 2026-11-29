"""Runner-wide observability plugin capturing Intent vs. Outcome and linked OTEL spans.

Records:
- `before_agent_callback` / `after_agent_callback`: Activates parent OpenTelemetry
  spans (`medtriage.agent.<name>`) in OTEL context so child tool spans and JSON
  logs share the same `trace_id` and parent-child span linkage.
- `before_tool_callback`: Activates child OTEL span (`medtriage.tool.<name>`),
  starts latency timer, and emits structured JSON `event_type="tool_intent"`
  with PII-redacted args and live `trace_id`/`span_id`.
- `after_tool_callback` & `on_tool_error_callback`: Records `event_type="tool_outcome"`
  (status, `latency_ms`, `error_code`), closes the OTEL span, and detaches context
  so exceptions never leak spans or tokens.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

from app.observability.logging import emit_structured_event
from app.observability.tracing import get_tracer


class MedTriageObservabilityPlugin(BasePlugin):
    """Emits structured Intent/Outcome JSON logs and linked OpenTelemetry spans."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        super().__init__(name="medtriage_observability_plugin")
        self._logger = logger
        self._tool_starts: dict[str, tuple[float, Span, Any]] = {}
        self._agent_starts: dict[str, tuple[float, Span, Any]] = {}

    @staticmethod
    def _tool_key(tool: BaseTool, tool_context: ToolContext) -> str:
        invocation_id = getattr(tool_context, "invocation_id", "unknown")
        function_call_id = getattr(tool_context, "function_call_id", tool.name)
        return f"{invocation_id}:{tool.name}:{function_call_id}"

    @staticmethod
    def _agent_key(agent: BaseAgent, callback_context: CallbackContext) -> str:
        invocation_id = getattr(callback_context, "invocation_id", "unknown")
        return f"{invocation_id}:{agent.name}"

    async def before_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        tracer = get_tracer("medtriage.agent")
        span = tracer.start_span(f"medtriage.agent.{agent.name}")
        span.set_attribute("medtriage.agent.name", agent.name)
        session_id = getattr(getattr(callback_context, "session", None), "id", None)
        if session_id:
            span.set_attribute("medtriage.session.id", str(session_id))
        token = otel_context.attach(trace.set_span_in_context(span))
        self._agent_starts[self._agent_key(agent, callback_context)] = (
            time.perf_counter(),
            span,
            token,
        )
        emit_structured_event(
            event_type="agent_start",
            message=f"Starting agent '{agent.name}'.",
            payload={"agent_name": agent.name},
            session_id=session_id,
            agent_name=agent.name,
            logger=self._logger,
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> types.Content | None:
        key = self._agent_key(agent, callback_context)
        started = self._agent_starts.pop(key, None)
        latency_ms = 0.0
        session_id = getattr(getattr(callback_context, "session", None), "id", None)

        if started is not None:
            start_ts, span, token = started
            latency_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
            emit_structured_event(
                event_type="agent_complete",
                message=f"Completed agent '{agent.name}'.",
                payload={"agent_name": agent.name, "latency_ms": latency_ms},
                session_id=session_id,
                agent_name=agent.name,
                logger=self._logger,
            )
            span.set_attribute("medtriage.agent.latency_ms", latency_ms)
            span.set_status(Status(StatusCode.OK))
            span.end()
            otel_context.detach(token)
        else:
            emit_structured_event(
                event_type="agent_complete",
                message=f"Completed agent '{agent.name}'.",
                payload={"agent_name": agent.name, "latency_ms": latency_ms},
                session_id=session_id,
                agent_name=agent.name,
                logger=self._logger,
            )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        tracer = get_tracer("medtriage.tool")
        span = tracer.start_span(f"medtriage.tool.{tool.name}")
        span.set_attribute("medtriage.tool.name", tool.name)
        invocation_id = getattr(tool_context, "invocation_id", None)
        if invocation_id:
            span.set_attribute("medtriage.invocation.id", str(invocation_id))
        token = otel_context.attach(trace.set_span_in_context(span))

        self._tool_starts[self._tool_key(tool, tool_context)] = (
            time.perf_counter(),
            span,
            token,
        )

        session_id = getattr(getattr(tool_context, "session", None), "id", None)
        agent_name = getattr(tool_context, "agent_name", None)
        emit_structured_event(
            event_type="tool_intent",
            message=f"Tool intent recorded for '{tool.name}'.",
            payload={
                "tool_name": tool.name,
                "invocation_id": invocation_id,
                "tool_args": tool_args,
            },
            session_id=session_id,
            agent_name=agent_name,
            logger=self._logger,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        key = self._tool_key(tool, tool_context)
        started = self._tool_starts.pop(key, None)
        latency_ms = 0.0
        outcome_status = (
            str(result.get("status", "ok")) if isinstance(result, dict) else "ok"
        )
        error_code = (
            result.get("error_code") if isinstance(result, dict) else None
        )

        session_id = getattr(getattr(tool_context, "session", None), "id", None)
        agent_name = getattr(tool_context, "agent_name", None)

        if started is not None:
            start_ts, span, token = started
            latency_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
            emit_structured_event(
                event_type="tool_outcome",
                message=f"Tool outcome recorded for '{tool.name}' ({outcome_status}).",
                payload={
                    "tool_name": tool.name,
                    "status": outcome_status,
                    "error_code": error_code,
                    "latency_ms": latency_ms,
                    "result_keys": sorted(result.keys())
                    if isinstance(result, dict)
                    else [],
                },
                session_id=session_id,
                agent_name=agent_name,
                level=logging.WARNING if outcome_status == "error" else logging.INFO,
                logger=self._logger,
            )
            span.set_attribute("medtriage.tool.latency_ms", latency_ms)
            span.set_attribute("medtriage.tool.status", outcome_status)
            if error_code:
                span.set_attribute("medtriage.tool.error_code", str(error_code))
                span.set_status(Status(StatusCode.ERROR, str(error_code)))
            else:
                span.set_status(Status(StatusCode.OK))
            span.end()
            otel_context.detach(token)
        else:
            emit_structured_event(
                event_type="tool_outcome",
                message=f"Tool outcome recorded for '{tool.name}' ({outcome_status}).",
                payload={
                    "tool_name": tool.name,
                    "status": outcome_status,
                    "error_code": error_code,
                    "latency_ms": latency_ms,
                },
                session_id=session_id,
                agent_name=agent_name,
                level=logging.WARNING if outcome_status == "error" else logging.INFO,
                logger=self._logger,
            )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        key = self._tool_key(tool, tool_context)
        started = self._tool_starts.pop(key, None)
        latency_ms = 0.0
        session_id = getattr(getattr(tool_context, "session", None), "id", None)
        agent_name = getattr(tool_context, "agent_name", None)

        if started is not None:
            start_ts, span, token = started
            latency_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
            emit_structured_event(
                event_type="tool_outcome",
                message=f"Tool '{tool.name}' raised unhandled error: {type(error).__name__}.",
                payload={
                    "tool_name": tool.name,
                    "status": "error",
                    "error_code": "INTERNAL_ERROR",
                    "latency_ms": latency_ms,
                },
                session_id=session_id,
                agent_name=agent_name,
                level=logging.ERROR,
                logger=self._logger,
            )
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, type(error).__name__))
            span.end()
            otel_context.detach(token)
        return None
