"""PII and PHI redaction via Google Cloud DLP with deterministic regex fallback.

All structured JSON logs and cross-session memory consolidation payloads pass
through `PIIRedactor` before leaving process memory so SSNs, MRNs, DOBs, phone
numbers, emails, street addresses, and patient name patterns are never persisted.
"""

from __future__ import annotations

import os
import re
from typing import Any

_REGEX_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("MRN", re.compile(r"\b(?:MRN|Medical\s+Record\s*(?:Number|No\.?|#))[:\s#-]*[A-Z0-9-]{4,16}\b", re.IGNORECASE)),
    ("DOB", re.compile(r"\b(?:DOB|Date\s+of\s+Birth)[:\s-]*\d{1,4}[/-]\d{1,2}[/-]\d{2,4}\b", re.IGNORECASE)),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PHONE", re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")),
    (
        "STREET_ADDRESS",
        re.compile(
            r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,40}\s(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Ln\.?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PATIENT_NAME",
        re.compile(
            r"\b(?:Patient\s+Name|Patient)\s*[:=]\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b"
        ),
    ),
)

_DLP_INFO_TYPES = (
    "US_SOCIAL_SECURITY_NUMBER",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "DATE_OF_BIRTH",
    "STREET_ADDRESS",
    "PERSON_NAME",
    "MEDICAL_RECORD_NUMBER",
)


class PIIRedactor:
    """Redacts PII/PHI using Google Cloud DLP (when enabled) plus deterministic regexes."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_cloud_dlp: bool | None = None,
    ) -> None:
        self.project_id = (
            project_id
            if project_id is not None
            else os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        )
        if enable_cloud_dlp is None:
            env_flag = os.getenv("MEDTRIAGE_ENABLE_CLOUD_DLP", "false").lower()
            self.enable_cloud_dlp = env_flag in {"1", "true", "yes"}
        else:
            self.enable_cloud_dlp = enable_cloud_dlp
        self._dlp_client: Any | None = None

    def _get_dlp_client(self) -> Any | None:
        if not self.enable_cloud_dlp or not self.project_id:
            return None
        if self._dlp_client is None:
            try:
                from google.cloud import dlp_v2

                self._dlp_client = dlp_v2.DlpServiceClient()
            except Exception:
                self._dlp_client = None
        return self._dlp_client

    def _deidentify_with_cloud_dlp(self, text: str) -> str:
        client = self._get_dlp_client()
        if client is None or not text:
            return text
        try:
            parent = f"projects/{self.project_id}/locations/global"
            inspect_config = {
                "info_types": [{"name": info_type} for info_type in _DLP_INFO_TYPES],
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return str(response.item.value)
        except Exception:
            return text

    def redact_text(self, text: str) -> str:
        """Scrub PII/PHI from a string using Cloud DLP (optional) and regex rules."""
        if not text:
            return text
        scrubbed = self._deidentify_with_cloud_dlp(text)
        for label, pattern in _REGEX_RULES:
            if label == "PATIENT_NAME":
                scrubbed = pattern.sub(f"Patient: [REDACTED_{label}]", scrubbed)
            else:
                scrubbed = pattern.sub(f"[REDACTED_{label}]", scrubbed)
        return scrubbed

    def detect_findings(self, text: str) -> list[str]:
        """Return list of PII/PHI categories detected in `text` without mutating it."""
        if not text:
            return []
        found: list[str] = []
        for label, pattern in _REGEX_RULES:
            if pattern.search(text):
                found.append(label)
        return found

    def redact_value(self, value: Any) -> Any:
        """Recursively scrub PII/PHI from nested dicts, lists, tuples, and strings."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {str(k): self.redact_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_value(item) for item in value)
        return value


_REDACTOR_SINGLETON: PIIRedactor | None = None


def get_pii_redactor() -> PIIRedactor:
    """Return process-wide `PIIRedactor` instance."""
    global _REDACTOR_SINGLETON
    if _REDACTOR_SINGLETON is None:
        _REDACTOR_SINGLETON = PIIRedactor()
    return _REDACTOR_SINGLETON
