"""Guided structured error response schemas for MedTriage tools.

Every tool catches validation, lookup, confirmation, and transient errors and
returns a `ToolErrorResponse` containing actionable `recovery_instructions` and
an optional `suggested_next_tool` so the LLM can self-correct rather than fail.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    """Canonical error codes emitted by MedTriage tools."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNKNOWN_PAYER_ID = "UNKNOWN_PAYER_ID"
    UNKNOWN_PROCEDURE_CODE = "UNKNOWN_PROCEDURE_CODE"
    UNKNOWN_TRIAL_ID = "UNKNOWN_TRIAL_ID"
    RECORD_NOT_FOUND = "RECORD_NOT_FOUND"
    MISSING_PREREQUISITE_STATE = "MISSING_PREREQUISITE_STATE"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_REJECTED = "CONFIRMATION_REJECTED"
    STORAGE_ERROR = "STORAGE_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ToolErrorResponse(BaseModel):
    """Structured error payload with self-correction guidance for the agent."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = Field(
        default="error",
        description="Fixed status indicator signaling a recoverable tool error.",
    )
    error_code: ErrorCode = Field(
        description="Machine-readable error classification.",
    )
    message: str = Field(
        min_length=1,
        description="Concise human- and model-readable explanation of what failed.",
    )
    recovery_instructions: str = Field(
        min_length=1,
        description=(
            "Actionable step-by-step instructions telling the agent how to recover "
            "or what missing input to request from the clinician."
        ),
    )
    suggested_next_tool: str | None = Field(
        default=None,
        description="Optional next tool name to call to resolve the issue.",
    )
    valid_options: list[str] = Field(
        default_factory=list,
        description="Optional list of valid codes, IDs, or allowed enum values.",
    )
    missing_fields: list[str] = Field(
        default_factory=list,
        description="Optional list of required input fields that were missing or invalid.",
    )
