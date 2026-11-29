"""Persistent session service factory for standalone and cloud runners.

Selects `VertexAiSessionService` when `AGENT_ENGINE_ID` (Vertex AI Agent Engine)
is configured, and falls back to a durable local SQLite `DatabaseSessionService`
(via `aiosqlite`) so conversation state survives process restarts.

Note: When running inside `agents-cli` / Agent Runtime, the platform manages
sessions via `app/app_utils/services.py`; this factory is used by local scripts,
tests, and standalone runner entrypoints without interfering with Agent Runtime.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from google.adk.sessions import DatabaseSessionService, VertexAiSessionService

_DEFAULT_SESSION_DB = (
    Path(__file__).resolve().parents[2] / "data" / "medtriage_sessions.db"
)


def create_session_service(
    *,
    db_path: str | Path | None = None,
    project: str | None = None,
    location: str | None = None,
    agent_engine_id: str | None = None,
) -> Any:
    """Create a persistent ADK session service for cloud or local execution.

    Args:
        db_path: Optional override path for the local SQLite session database.
        project: Optional GCP project ID for Vertex AI Agent Engine sessions.
        location: Optional GCP region for Vertex AI Agent Engine sessions.
        agent_engine_id: Optional Vertex AI Agent Engine resource ID.

    Returns:
        A `VertexAiSessionService` when `agent_engine_id` is configured,
        otherwise a persistent `DatabaseSessionService` backed by SQLite.
    """
    resolved_engine_id = agent_engine_id or os.getenv("AGENT_ENGINE_ID", "").strip()
    if resolved_engine_id:
        resolved_project = project or os.getenv("GOOGLE_CLOUD_PROJECT", "")
        resolved_location = location or os.getenv(
            "GOOGLE_CLOUD_LOCATION", "us-central1"
        )
        return VertexAiSessionService(
            project=resolved_project,
            location=resolved_location,
            agent_engine_id=resolved_engine_id,
        )

    resolved_path = Path(
        db_path or os.getenv("MEDTRIAGE_SESSION_DB_PATH") or _DEFAULT_SESSION_DB
    )
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    return DatabaseSessionService(db_url=f"sqlite+aiosqlite:///{resolved_path}")
