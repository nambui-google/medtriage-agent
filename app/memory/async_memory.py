"""Non-blocking asynchronous memory consolidation with PII scrubbing.

Adapted from ADK's `cross-session-memory` recipe:
- `after_agent_callback` (`schedule_async_memory_consolidation`) schedules memory
  consolidation via `asyncio.create_task` so it never blocks the clinician's turn.
- Before calling `callback_context.add_session_to_memory()` (Vertex AI Memory Bank
  in cloud), all text parts are scrubbed through `PIIRedactor`.
- Also persists a PII-scrubbed local SQLite audit/fallback snapshot so durable
  cross-session notes survive local restarts even without a cloud Memory Bank.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext

from app.observability.logging import emit_structured_event
from app.security.pii_redactor import PIIRedactor, get_pii_redactor

_DEFAULT_MEMORY_DB = (
    Path(__file__).resolve().parents[2] / "data" / "medtriage_memory.db"
)


class AsyncMemoryConsolidator:
    """Manages non-blocking PII-scrubbed memory consolidation tasks."""

    def __init__(
        self,
        *,
        db_path: str | Path | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        env_path = os.getenv("MEDTRIAGE_MEMORY_DB_PATH")
        self.db_path = Path(db_path or env_path or _DEFAULT_MEMORY_DB)
        self._redactor = redactor or get_pii_redactor()
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._init_local_db()

    def _init_local_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    scrubbed_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _scrub_session_events(self, callback_context: CallbackContext) -> str:
        """Scrub PII/PHI from session events in-place and return a compact summary."""
        session = getattr(callback_context, "session", None)
        events = getattr(session, "events", None) or []
        scrubbed_lines: list[str] = []
        for event in events[-8:]:
            content = getattr(event, "content", None)
            parts = getattr(content, "parts", None) if content else None
            if not parts:
                continue
            for part in parts:
                text = getattr(part, "text", None)
                if text:
                    clean = self._redactor.redact_text(text)
                    part.text = clean
                    author = getattr(event, "author", "unknown")
                    scrubbed_lines.append(f"{author}: {clean[:240]}")
        return "\n".join(scrubbed_lines)

    def _persist_local_snapshot(
        self,
        *,
        session_id: str,
        user_id: str,
        agent_name: str,
        scrubbed_summary: str,
    ) -> None:
        if not scrubbed_summary:
            return
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO memory_snapshots (
                    session_id, user_id, agent_name, scrubbed_summary, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    user_id,
                    agent_name,
                    self._redactor.redact_text(scrubbed_summary),
                    datetime.datetime.now(datetime.UTC).isoformat(),
                ),
            )

    def list_local_snapshots(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """Read persisted PII-scrubbed local memory snapshots (for tests/diagnostics)."""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM memory_snapshots WHERE session_id = ? ORDER BY id DESC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memory_snapshots ORDER BY id DESC LIMIT 20"
                ).fetchall()
        return [dict(row) for row in rows]

    async def _consolidate_worker(self, callback_context: CallbackContext) -> None:
        session = getattr(callback_context, "session", None)
        session_id = str(getattr(session, "id", "unknown"))
        user_id = str(getattr(session, "user_id", "unknown"))
        agent_name = str(getattr(callback_context, "agent_name", "medtriage_agent"))

        try:
            scrubbed_summary = self._scrub_session_events(callback_context)
            await asyncio.to_thread(
                self._persist_local_snapshot,
                session_id=session_id,
                user_id=user_id,
                agent_name=agent_name,
                scrubbed_summary=scrubbed_summary,
            )

            add_fn = getattr(callback_context, "add_session_to_memory", None)
            if callable(add_fn):
                await add_fn()

            emit_structured_event(
                event_type="memory_consolidation_complete",
                message="Completed asynchronous PII-scrubbed memory consolidation.",
                payload={
                    "session_id": session_id,
                    "summary_chars": len(scrubbed_summary),
                },
                session_id=session_id,
                agent_name=agent_name,
            )
        except Exception as exc:
            emit_structured_event(
                event_type="memory_consolidation_skipped",
                message="Async memory consolidation skipped or failed gracefully.",
                payload={"error": json.dumps(str(exc))},
                session_id=session_id,
                agent_name=agent_name,
                level=logging.WARNING,
            )

    def schedule(self, callback_context: CallbackContext) -> asyncio.Task[Any] | None:
        """Schedule non-blocking memory consolidation on the active event loop."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        task = loop.create_task(
            self._consolidate_worker(callback_context),
            name="medtriage-async-memory-consolidation",
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task


_CONSOLIDATOR_SINGLETON: AsyncMemoryConsolidator | None = None


def get_memory_consolidator() -> AsyncMemoryConsolidator:
    """Return process-wide `AsyncMemoryConsolidator` singleton."""
    global _CONSOLIDATOR_SINGLETON
    if _CONSOLIDATOR_SINGLETON is None:
        _CONSOLIDATOR_SINGLETON = AsyncMemoryConsolidator()
    return _CONSOLIDATOR_SINGLETON


async def schedule_async_memory_consolidation(
    callback_context: CallbackContext,
) -> None:
    """ADK `after_agent_callback` that triggers non-blocking memory consolidation."""
    get_memory_consolidator().schedule(callback_context)
