"""Clinical intake and guideline lookup tools for MedTriage."""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from app.schemas.clinical import PatientIntakeInput, PatientIntakeRecord
from app.schemas.errors import ErrorCode
from app.storage.knowledge_store import get_knowledge_store
from app.tools.helpers import format_validation_error, make_tool_error, parse_csv_list


def parse_synthetic_patient_intake(
    synthetic_patient_id: str,
    age_years: int,
    primary_icd10: str,
    diagnosis_summary: str,
    biomarkers_csv: str,
    prior_therapies_csv: str,
    ecog_status: int,
    state_code: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate and normalize a 100% synthetic patient intake profile into session state.

    Purpose:
        Converts clinician-provided synthetic patient demographics, ICD-10 diagnosis,
        biomarkers, prior therapies, ECOG score, and US state into a strict Pydantic
        `PatientIntakeRecord` and persists it in `session.state["patient_intake"]`
        for downstream eligibility and submission agents.

    Args:
        synthetic_patient_id: Synthetic patient ID matching `PT-SYN-XXX` (e.g., `PT-SYN-001`).
        age_years: Adult synthetic patient age in years (integer between 18 and 110).
        primary_icd10: Primary ICD-10 diagnosis code (e.g., `C34.90`, `C50.91`, `C43.9`).
        diagnosis_summary: Concise text description of the primary synthetic diagnosis.
        biomarkers_csv: Comma-separated biomarker tokens (e.g., `EGFR_EX19DEL,PD-L1_HIGH`)
            or `none` if no biomarkers are reported.
        prior_therapies_csv: Comma-separated prior synthetic therapy names (e.g., `Carboplatin,Pemetrexed`)
            or `none` if treatment-naive.
        ecog_status: ECOG performance status integer from 0 to 4.
        state_code: Two-letter US state code for synthetic trial site proximity (e.g., `CA`).

    Returns:
        Dictionary containing `status="ok"` and `patient_intake` (normalized
        `PatientIntakeRecord` dict with `synthetic_disclaimer`).

    Error Behavior:
        Returns a structured `ToolErrorResponse` (`status="error"`,
        `error_code="VALIDATION_ERROR"`) with `missing_fields` and
        `recovery_instructions` if any field violates schema constraints (such as
        an invalid `PT-SYN-XXX` ID, out-of-range ECOG score, or malformed ICD-10 code).
    """
    try:
        validated = PatientIntakeInput(
            synthetic_patient_id=synthetic_patient_id.strip().upper(),
            age_years=age_years,
            primary_icd10=primary_icd10.strip().upper(),
            diagnosis_summary=diagnosis_summary.strip(),
            biomarkers=parse_csv_list(biomarkers_csv),
            prior_therapies=parse_csv_list(prior_therapies_csv),
            ecog_status=ecog_status,
            state_code=state_code.strip().upper(),
        )
    except ValidationError as exc:
        return format_validation_error(
            exc,
            recovery_instructions=(
                "Ask the clinician to provide or correct the invalid synthetic intake fields. "
                "Use synthetic_patient_id format PT-SYN-XXX, adult age 18-110, valid ICD-10 "
                "(e.g., C34.90), ECOG 0-4, and a 2-letter US state code (e.g., CA)."
            ),
            suggested_next_tool="parse_synthetic_patient_intake",
        )

    record = PatientIntakeRecord(
        **validated.model_dump(),
        normalized_biomarkers=[b.upper() for b in validated.biomarkers],
    )
    payload = record.model_dump()
    if tool_context is not None:
        tool_context.state["patient_intake"] = payload
    return {
        "status": "ok",
        "patient_intake": payload,
    }


def lookup_clinical_guidelines(
    query: str,
    icd10_prefix: str,
) -> dict[str, Any]:
    """Query the persistent SQLite FTS5 store for synthetic clinical practice guidelines.

    Purpose:
        Retrieves evidence-based synthetic clinical guidelines, contraindications,
        and guideline citations matching a diagnosis prefix and clinical query terms.

    Args:
        query: Search terms such as biomarker names or diagnosis keywords
            (e.g., `EGFR_EX19DEL NSCLC`, `HER2_LOW breast cancer`).
        icd10_prefix: Three-character ICD-10 prefix or full code (e.g., `C34`, `C50.91`)
            used to narrow guideline results; pass `ALL` to search across all diagnoses.

    Returns:
        Dictionary containing `status="ok"`, `count`, and `guidelines` (list of
        `ClinicalGuidelineRecord` dicts with `guideline_id`, `recommendation_summary`,
        `contraindications`, and `citation`).

    Error Behavior:
        Returns a structured `ToolErrorResponse` (`error_code="VALIDATION_ERROR"` if
        `query` is empty, `error_code="RECORD_NOT_FOUND"` if no matching synthetic
        guideline exists, or `error_code="STORAGE_ERROR"` if the persistent store fails)
        with explicit `recovery_instructions`.
    """
    if not query or not query.strip():
        return make_tool_error(
            error_code=ErrorCode.VALIDATION_ERROR,
            message="Search query cannot be empty.",
            recovery_instructions=(
                "Provide at least one clinical keyword or biomarker token "
                "(e.g., 'EGFR_EX19DEL', 'HER2_LOW', 'BRAF_V600E') and retry."
            ),
            suggested_next_tool="lookup_clinical_guidelines",
            missing_fields=["query"],
        )

    prefix = "" if icd10_prefix.strip().upper() in {"", "ALL"} else icd10_prefix.strip()
    try:
        store = get_knowledge_store()
        records = store.search_guidelines(query=query.strip(), icd10_prefix=prefix)
    except Exception as exc:
        return make_tool_error(
            error_code=ErrorCode.STORAGE_ERROR,
            message=f"Failed to query synthetic guidelines store: {exc}",
            recovery_instructions=(
                "Inform the clinician that the local guidelines database is temporarily "
                "unavailable and verify MEDTRIAGE_KNOWLEDGE_DB_PATH."
            ),
        )

    if not records:
        return make_tool_error(
            error_code=ErrorCode.RECORD_NOT_FOUND,
            message=f"No synthetic guidelines found for query='{query}' and icd10_prefix='{icd10_prefix}'.",
            recovery_instructions=(
                "Retry with a broader 3-character ICD-10 prefix (C34, C50, or C43) "
                "or pass icd10_prefix='ALL'."
            ),
            suggested_next_tool="lookup_clinical_guidelines",
            valid_options=["C34", "C50", "C43", "ALL"],
        )

    return {
        "status": "ok",
        "count": len(records),
        "guidelines": [r.model_dump() for r in records],
    }
