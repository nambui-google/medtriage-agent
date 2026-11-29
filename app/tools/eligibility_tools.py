"""Clinical trial matching and payer prior-authorization policy tools."""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from app.schemas.clinical import PriorAuthCheckInput, TrialSearchInput
from app.schemas.errors import ErrorCode
from app.storage.knowledge_store import get_knowledge_store
from app.tools.helpers import format_validation_error, make_tool_error, parse_csv_list


def search_synthetic_clinical_trials(
    primary_icd10: str,
    biomarker: str,
    ecog_status: int,
    state_code: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Search persistent synthetic clinical trial protocols and rank eligibility.

    Purpose:
        Evaluates synthetic clinical trials stored in the persistent SQLite
        knowledge base against diagnosis ICD-10 prefix, required biomarkers,
        ECOG ceiling, and US state site availability, storing matched trials in
        `session.state["matched_trials"]`.

    Args:
        primary_icd10: Primary ICD-10 diagnosis code (e.g., `C34.90`, `C50.91`).
        biomarker: Primary molecular biomarker token (e.g., `EGFR_EX19DEL`, `HER2_LOW`)
            or `ANY` to match across biomarkers.
        ecog_status: Patient ECOG performance status integer (0-4).
        state_code: Two-letter US state code for site proximity (e.g., `CA`, `NY`).

    Returns:
        Dictionary containing `status="ok"`, `count`, and `trials` (ranked list of
        `ClinicalTrialMatch` dicts including `trial_id`, `status`, `inclusion_rationale`,
        `exclusion_flags`, and `protocol_citation`).

    Error Behavior:
        Returns a structured `ToolErrorResponse` on schema validation failure
        (`VALIDATION_ERROR`), when no trials match (`RECORD_NOT_FOUND` with
        recovery instructions to try `biomarker="ANY"`), or on storage errors.
    """
    try:
        query = TrialSearchInput(
            primary_icd10=primary_icd10.strip().upper(),
            biomarker=biomarker.strip().upper(),
            ecog_status=ecog_status,
            state_code=state_code.strip().upper(),
        )
    except ValidationError as exc:
        return format_validation_error(
            exc,
            recovery_instructions=(
                "Correct the trial search parameters (valid ICD-10 code like C34.90, "
                "non-empty biomarker or 'ANY', ECOG 0-4, and 2-letter US state code) and retry."
            ),
            suggested_next_tool="search_synthetic_clinical_trials",
        )

    try:
        store = get_knowledge_store()
        matches = store.search_trials(
            primary_icd10=query.primary_icd10,
            biomarker=query.biomarker,
            ecog_status=query.ecog_status,
            state_code=query.state_code,
        )
    except Exception as exc:
        return make_tool_error(
            error_code=ErrorCode.STORAGE_ERROR,
            message=f"Failed to query synthetic clinical trials store: {exc}",
            recovery_instructions="Report the storage failure and retry once database access is restored.",
        )

    if not matches:
        return make_tool_error(
            error_code=ErrorCode.RECORD_NOT_FOUND,
            message=(
                f"No synthetic trials matched ICD-10={query.primary_icd10} "
                f"and biomarker={query.biomarker}."
            ),
            recovery_instructions=(
                "Retry search_synthetic_clinical_trials with biomarker='ANY', or verify "
                "that the primary_icd10 prefix is in supported synthetic oncology domains (C34, C50, C43)."
            ),
            suggested_next_tool="search_synthetic_clinical_trials",
            valid_options=["C34", "C50", "C43"],
        )

    serialized = [m.model_dump() for m in matches]
    if tool_context is not None:
        tool_context.state["matched_trials"] = serialized
    return {
        "status": "ok",
        "count": len(serialized),
        "trials": serialized,
    }


def check_payer_prior_auth_policy(
    payer_id: str,
    procedure_code: str,
    primary_icd10: str,
    prior_therapies_csv: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Evaluate synthetic payer prior-authorization medical-necessity criteria.

    Purpose:
        Checks whether a requested synthetic therapy or procedure code is covered
        under a synthetic payer's medical policy for the patient's ICD-10 diagnosis
        and prior therapy history, returning required documentation and policy citations.

    Args:
        payer_id: Synthetic payer identifier (e.g., `PAYER-ACME`, `PAYER-BEACON`).
        procedure_code: Synthetic CPT or HCPCS code (e.g., `J9299`, `J9358`, `CPT71250`).
        primary_icd10: Primary ICD-10 diagnosis code (e.g., `C34.90`).
        prior_therapies_csv: Comma-separated prior therapies for step-therapy checks,
            or `none` if no prior therapies are documented.

    Returns:
        Dictionary containing `status="ok"` and `policy_decision` (`PayerPolicyDecision`
        dict with `eligibility_status`, `step_therapy_satisfied`, `required_documents`,
        `missing_requirements`, and `policy_citation`).

    Error Behavior:
        Returns a guided `ToolErrorResponse` with `valid_options` whenever `payer_id`
        is unknown (`UNKNOWN_PAYER_ID`), `procedure_code` is not covered by that payer
        (`UNKNOWN_PROCEDURE_CODE`), or input validation fails (`VALIDATION_ERROR`),
        enabling the agent to self-correct or ask a targeted clarifying question.
    """
    try:
        store = get_knowledge_store()
        valid_payers = store.list_valid_payers()
    except Exception as exc:
        return make_tool_error(
            error_code=ErrorCode.STORAGE_ERROR,
            message=f"Failed to read payer catalog from persistent store: {exc}",
            recovery_instructions="Report the storage error and retry once database access is restored.",
        )

    norm_payer = payer_id.strip().upper()
    norm_proc = procedure_code.strip().upper()

    if norm_payer not in valid_payers:
        return make_tool_error(
            error_code=ErrorCode.UNKNOWN_PAYER_ID,
            message=f"Synthetic payer '{payer_id}' was not found in the payer policy catalog.",
            recovery_instructions=(
                f"Ask the clinician to select a valid synthetic payer_id from {valid_payers} "
                "and re-run check_payer_prior_auth_policy."
            ),
            suggested_next_tool="check_payer_prior_auth_policy",
            valid_options=valid_payers,
        )

    try:
        valid_procs = store.list_valid_procedures_for_payer(norm_payer)
    except Exception as exc:
        return make_tool_error(
            error_code=ErrorCode.STORAGE_ERROR,
            message=f"Failed to list procedures for {norm_payer}: {exc}",
            recovery_instructions="Report the storage error and retry once database access is restored.",
        )
    if norm_proc not in valid_procs:
        return make_tool_error(
            error_code=ErrorCode.UNKNOWN_PROCEDURE_CODE,
            message=f"Procedure code '{procedure_code}' has no synthetic policy under {norm_payer}.",
            recovery_instructions=(
                f"Use one of the supported synthetic procedure codes for {norm_payer}: "
                f"{valid_procs}, or confirm the correct CPT/HCPCS code with the clinician."
            ),
            suggested_next_tool="check_payer_prior_auth_policy",
            valid_options=valid_procs,
        )

    try:
        validated = PriorAuthCheckInput(
            payer_id=norm_payer,
            procedure_code=norm_proc,
            primary_icd10=primary_icd10.strip().upper(),
            prior_therapies=parse_csv_list(prior_therapies_csv),
        )
    except ValidationError as exc:
        return format_validation_error(
            exc,
            recovery_instructions=(
                "Fix the invalid prior-auth check input (valid payer_id, procedure_code, "
                "and ICD-10 diagnosis code) and retry."
            ),
            suggested_next_tool="check_payer_prior_auth_policy",
        )

    decision = store.evaluate_payer_policy(
        payer_id=validated.payer_id,
        procedure_code=validated.procedure_code,
        primary_icd10=validated.primary_icd10,
        prior_therapies=validated.prior_therapies,
    )
    if decision is None:
        return make_tool_error(
            error_code=ErrorCode.RECORD_NOT_FOUND,
            message=f"No policy decision could be computed for {norm_payer} / {norm_proc}.",
            recovery_instructions="Verify payer_id and procedure_code against valid_options.",
            suggested_next_tool="check_payer_prior_auth_policy",
            valid_options=valid_procs,
        )

    payload = decision.model_dump()
    if tool_context is not None:
        tool_context.state["payer_policy_decision"] = payload
    return {
        "status": "ok",
        "policy_decision": payload,
    }
