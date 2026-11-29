"""Shared validation and guided error-handling helpers for MedTriage tools."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.schemas.errors import ErrorCode, ToolErrorResponse


def make_tool_error(
    *,
    error_code: ErrorCode,
    message: str,
    recovery_instructions: str,
    suggested_next_tool: str | None = None,
    valid_options: list[str] | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable `ToolErrorResponse` dictionary."""
    return ToolErrorResponse(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
        suggested_next_tool=suggested_next_tool,
        valid_options=valid_options or [],
        missing_fields=missing_fields or [],
    ).model_dump()


def format_validation_error(
    exc: ValidationError,
    *,
    recovery_instructions: str,
    suggested_next_tool: str | None = None,
) -> dict[str, Any]:
    """Convert a Pydantic `ValidationError` into a guided `ToolErrorResponse`."""
    missing_fields: list[str] = []
    details: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        if loc:
            missing_fields.append(loc)
        details.append(f"{loc}: {err.get('msg', 'invalid value')}")
    return make_tool_error(
        error_code=ErrorCode.VALIDATION_ERROR,
        message="Input validation failed: " + "; ".join(details),
        recovery_instructions=recovery_instructions,
        suggested_next_tool=suggested_next_tool,
        missing_fields=sorted(set(missing_fields)),
    )


def parse_csv_list(raw_csv: str) -> list[str]:
    """Split a comma-separated string into a clean list of non-empty items."""
    if not raw_csv or raw_csv.strip().lower() in {"none", "n/a", ""}:
        return []
    return [part.strip() for part in raw_csv.split(",") if part.strip()]
