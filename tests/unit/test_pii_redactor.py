"""Deterministic unit tests for PII/PHI redaction."""

from __future__ import annotations

from app.security.pii_redactor import PIIRedactor


def test_pii_redactor_scrubs_all_phi_categories() -> None:
    redactor = PIIRedactor(enable_cloud_dlp=False)
    raw = (
        "Patient Name: Jane Doe | SSN 123-45-6789 | MRN: 98765432 | "
        "DOB: 04/12/1971 | Phone: (415) 555-0199 | Email: jane.doe@example.com | "
        "Address: 742 Evergreen Terrace Street"
    )
    scrubbed = redactor.redact_text(raw)

    assert "123-45-6789" not in scrubbed
    assert "98765432" not in scrubbed
    assert "04/12/1971" not in scrubbed
    assert "415" not in scrubbed
    assert "jane.doe@example.com" not in scrubbed
    assert "Jane Doe" not in scrubbed
    assert "742 Evergreen Terrace Street" not in scrubbed

    assert "[REDACTED_SSN]" in scrubbed
    assert "[REDACTED_MRN]" in scrubbed
    assert "[REDACTED_DOB]" in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed
    assert "[REDACTED_PATIENT_NAME]" in scrubbed
    assert "[REDACTED_STREET_ADDRESS]" in scrubbed


def test_pii_redactor_preserves_synthetic_ids_and_scrubs_nested_dicts() -> None:
    redactor = PIIRedactor(enable_cloud_dlp=False)
    payload = {
        "synthetic_patient_id": "PT-SYN-001",
        "trial_id": "NCT-SYN-1001",
        "notes": ["Contact test.user@example.com", "SSN 000-11-2222"],
    }
    cleaned = redactor.redact_value(payload)
    assert cleaned["synthetic_patient_id"] == "PT-SYN-001"
    assert cleaned["trial_id"] == "NCT-SYN-1001"
    assert cleaned["notes"][0] == "Contact [REDACTED_EMAIL]"
    assert cleaned["notes"][1] == "SSN [REDACTED_SSN]"
    assert set(redactor.detect_findings("SSN 123-45-6789 jane@example.com")) == {
        "SSN",
        "EMAIL",
    }
