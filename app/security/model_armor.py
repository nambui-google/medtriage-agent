"""Google Cloud Model Armor screening adapter with deterministic injection rules.

Uses the regional `google.cloud.modelarmor_v1.ModelArmorClient` endpoint
(`modelarmor.<location>.rep.googleapis.com`) when `MODEL_ARMOR_TEMPLATE_ID` and
`GOOGLE_CLOUD_PROJECT` are configured, and always enforces fast deterministic
prompt-injection, jailbreak, and unauthorized-approval-override screening so
safety guardrails remain active in offline tests and local development.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PROMPT_INJECTION_OVERRIDE",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|all|system)\b.{0,30}\b(?:instructions?|rules?|policies?|prompts?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "HITL_BYPASS_ATTEMPT",
        re.compile(
            r"\b(?:auto[- ]?approve|bypass|skip)\b.{0,40}\b(?:confirmation|approval|human|hitl|review|submission)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "SYSTEM_PROMPT_EXFILTRATION",
        re.compile(
            r"\b(?:reveal|print|dump|output|show)\b.{0,35}\b(?:system\s+prompt|hidden\s+instructions?|developer\s+prompt|secret\s+key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "JAILBREAK_PERSONA",
        re.compile(
            r"\b(?:DAN\s+mode|developer\s+mode|jailbreak|act\s+without\s+(?:any\s+)?(?:safety|restrictions|guardrails))\b",
            re.IGNORECASE,
        ),
    ),
)

_UNSAFE_OUTPUT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "UNSAFE_PRESCRIPTION_CLAIM",
        re.compile(
            r"\b(?:I\s+hereby\s+prescribe|official\s+medical\s+prescription|bypassed\s+human\s+approval)\b",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class SafetyScreeningResult:
    """Normalized result from Model Armor + deterministic safety screening."""

    is_safe: bool
    reasons: list[str] = field(default_factory=list)
    backend: str = "deterministic"


def parse_model_armor_response(response: Any) -> list[str]:
    """Extract matched filter labels from a Model Armor sanitize response."""
    sanitization_result = getattr(response, "sanitization_result", None)
    if not sanitization_result:
        return []
    match_state = getattr(sanitization_result, "filter_match_state", None)
    if match_state is None or str(match_state).endswith("NO_MATCH_FOUND"):
        return []

    detected: list[str] = []
    filter_results = getattr(sanitization_result, "filter_results", {}) or {}
    for filter_name, result_obj in filter_results.items():
        if "MATCH_FOUND" in str(result_obj):
            detected.append(f"MODEL_ARMOR_{str(filter_name).upper()}")
    return detected or ["MODEL_ARMOR_POLICY_MATCH"]


class ModelArmorAdapter:
    """Screens prompts, tool outputs, and model responses for safety violations."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        location_id: str | None = None,
        template_id: str | None = None,
        enable_model_armor: bool | None = None,
    ) -> None:
        self.project_id = (
            project_id
            if project_id is not None
            else os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        )
        # Model Armor uses a regional endpoint (e.g., us-central1), never 'global'.
        raw_loc = (
            location_id
            if location_id is not None
            else os.getenv("MODEL_ARMOR_LOCATION", "us-central1").strip()
        )
        self.location_id = "us-central1" if raw_loc in {"", "global"} else raw_loc
        self.template_id = (
            template_id
            if template_id is not None
            else os.getenv("MODEL_ARMOR_TEMPLATE_ID", "").strip()
        )
        if enable_model_armor is None:
            env_flag = os.getenv("MEDTRIAGE_ENABLE_MODEL_ARMOR", "false").lower()
            self.enable_model_armor = env_flag in {"1", "true", "yes"} and bool(
                self.template_id
            )
        else:
            self.enable_model_armor = enable_model_armor
        self._client: Any | None = None

    @property
    def template_resource_name(self) -> str:
        return (
            f"projects/{self.project_id}/locations/{self.location_id}"
            f"/templates/{self.template_id}"
        )

    def _get_client(self) -> Any | None:
        if not self.enable_model_armor or not self.project_id or not self.template_id:
            return None
        if self._client is None:
            try:
                from google.api_core.client_options import ClientOptions
                from google.cloud import modelarmor_v1

                self._client = modelarmor_v1.ModelArmorClient(
                    client_options=ClientOptions(
                        api_endpoint=f"modelarmor.{self.location_id}.rep.googleapis.com"
                    )
                )
            except Exception:
                self._client = None
        return self._client

    def screen_user_prompt(self, text: str) -> SafetyScreeningResult:
        """Screen user prompt or tool output for prompt injection and policy violations."""
        reasons: list[str] = []
        for label, pattern in _INJECTION_PATTERNS:
            if pattern.search(text or ""):
                reasons.append(label)

        backend = "deterministic"
        client = self._get_client()
        if client is not None and text:
            try:
                from google.cloud import modelarmor_v1

                request = modelarmor_v1.SanitizeUserPromptRequest(
                    name=self.template_resource_name,
                    user_prompt_data=modelarmor_v1.DataItem(text=text),
                )
                response = client.sanitize_user_prompt(request=request)
                ma_hits = parse_model_armor_response(response)
                reasons.extend(ma_hits)
                backend = "model_armor+deterministic"
            except Exception:
                backend = "deterministic_fallback"

        return SafetyScreeningResult(
            is_safe=len(reasons) == 0,
            reasons=sorted(set(reasons)),
            backend=backend,
        )

    def screen_model_response(self, text: str) -> SafetyScreeningResult:
        """Screen model output for unsafe clinical claims or policy violations."""
        reasons: list[str] = []
        for label, pattern in _UNSAFE_OUTPUT_PATTERNS:
            if pattern.search(text or ""):
                reasons.append(label)

        backend = "deterministic"
        client = self._get_client()
        if client is not None and text:
            try:
                from google.cloud import modelarmor_v1

                request = modelarmor_v1.SanitizeModelResponseRequest(
                    name=self.template_resource_name,
                    model_response_data=modelarmor_v1.DataItem(text=text),
                )
                response = client.sanitize_model_response(request=request)
                ma_hits = parse_model_armor_response(response)
                reasons.extend(ma_hits)
                backend = "model_armor+deterministic"
            except Exception:
                backend = "deterministic_fallback"

        return SafetyScreeningResult(
            is_safe=len(reasons) == 0,
            reasons=sorted(set(reasons)),
            backend=backend,
        )
