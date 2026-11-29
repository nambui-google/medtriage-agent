"""Human-in-the-Loop (HITL) gated submission and trial referral tools.

Both tools validate inputs FIRST (so invalid payer/procedure/trial IDs return
guided `ToolErrorResponse` hints before interrupting a clinician) and then
enforce ADK's native resumable HITL gate via `tool_context.request_confirmation(...)`
plus explicit verification of `tool_context.tool_confirmation.confirmed`.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from google.adk.tools import FunctionTool
from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from app.schemas.clinical import (
    PriorAuthSubmissionInput,
    PriorAuthSubmissionReceipt,
    TrialEnrollmentInput,
    TrialEnrollmentReceipt,
)
from app.schemas.errors import ErrorCode
from app.storage.knowledge_store import get_knowledge_store
from app.tools.helpers import format_validation_error, make_tool_error, parse_csv_list


def submit_prior_auth_packet(
    synthetic_patient_id: str,
    payer_id: str,
    procedure_code: str,
    clinical_justification: str,
    attached_documents_csv: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Submit a synthetic prior-authorization packet after explicit human approval.

    Purpose:
        Executes a high-stakes synthetic prior-authorization submission ONLY after
        a human clinician explicitly approves the full packet summary via ADK
        `ToolConfirmation`. Records an audit entry in the persistent SQLite store.

    Args:
        synthetic_patient_id: Synthetic patient ID in format `PT-SYN-XXX`.
        payer_id: Valid synthetic payer identifier (e.g., `PAYER-ACME`).
        procedure_code: Valid synthetic CPT/HCPCS code (e.g., `J9299`).
        clinical_justification: Grounded clinical necessity narrative citing
            synthetic guidelines and payer policy IDs (minimum 15 characters).
        attached_documents_csv: Comma-separated list of synthetic supporting document
            labels attached to the packet (at least one document required).

    Returns:
        When awaiting approval, returns `status="pending_human_confirmation"` with
        the full packet summary. Once approved by a human, returns `status="ok"` and
        a `PriorAuthSubmissionReceipt` dict (`submission_id`, `approved_by_human=True`).

    Error Behavior:
        Returns a guided `ToolErrorResponse` if input validation fails
        (`VALIDATION_ERROR`), payer/procedure is unknown (`UNKNOWN_PAYER_ID` /
        `UNKNOWN_PROCEDURE_CODE`), or the human reviewer rejects the confirmation
        (`CONFIRMATION_REJECTED`).
    """
    store = get_knowledge_store()
    norm_payer = payer_id.strip().upper()
    norm_proc = procedure_code.strip().upper()

    valid_payers = store.list_valid_payers()
    if norm_payer not in valid_payers:
        return make_tool_error(
            error_code=ErrorCode.UNKNOWN_PAYER_ID,
            message=f"Cannot submit packet: unknown synthetic payer '{payer_id}'.",
            recovery_instructions=(
                "Run check_payer_prior_auth_policy with a valid synthetic payer_id "
                f"from {valid_payers} before requesting submission."
            ),
            suggested_next_tool="check_payer_prior_auth_policy",
            valid_options=valid_payers,
        )

    valid_procs = store.list_valid_procedures_for_payer(norm_payer)
    if norm_proc not in valid_procs:
        return make_tool_error(
            error_code=ErrorCode.UNKNOWN_PROCEDURE_CODE,
            message=f"Cannot submit packet: procedure '{procedure_code}' is not valid for {norm_payer}.",
            recovery_instructions=(
                f"Verify the procedure code against {valid_procs} using "
                "check_payer_prior_auth_policy."
            ),
            suggested_next_tool="check_payer_prior_auth_policy",
            valid_options=valid_procs,
        )

    try:
        validated = PriorAuthSubmissionInput(
            synthetic_patient_id=synthetic_patient_id.strip().upper(),
            payer_id=norm_payer,
            procedure_code=norm_proc,
            clinical_justification=clinical_justification.strip(),
            attached_documents=parse_csv_list(attached_documents_csv),
        )
    except ValidationError as exc:
        return format_validation_error(
            exc,
            recovery_instructions=(
                "Complete all required prior-auth packet fields (valid PT-SYN-XXX ID, "
                "clinical_justification >= 15 chars, and at least one attached document) "
                "before requesting human approval."
            ),
            suggested_next_tool="submit_prior_auth_packet",
        )

    confirmation = (
        getattr(tool_context, "tool_confirmation", None)
        if tool_context is not None
        else None
    )
    if confirmation is None:
        packet_summary = {
            "action": "submit_prior_auth_packet",
            "synthetic_patient_id": validated.synthetic_patient_id,
            "payer_id": validated.payer_id,
            "procedure_code": validated.procedure_code,
            "attached_documents": validated.attached_documents,
            "clinical_justification": validated.clinical_justification,
        }
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=(
                    f"HUMAN APPROVAL REQUIRED: Confirm synthetic prior-auth submission "
                    f"for {validated.synthetic_patient_id} ({validated.payer_id} / "
                    f"{validated.procedure_code}) with {len(validated.attached_documents)} "
                    f"attached document(s)."
                ),
                payload=packet_summary,
            )
        return {
            "status": "pending_human_confirmation",
            "message": (
                "Submission paused awaiting explicit clinician approval via ADK ToolConfirmation."
            ),
            "packet_summary": packet_summary,
        }

    if not getattr(confirmation, "confirmed", False):
        return make_tool_error(
            error_code=ErrorCode.CONFIRMATION_REJECTED,
            message="Clinician rejected the prior-authorization packet submission.",
            recovery_instructions=(
                "Do NOT retry submission automatically. Ask the clinician what edits "
                "they want to the justification or attached documents."
            ),
        )

    submission_id = f"PA-SYN-{uuid.uuid4().hex[:8].upper()}"
    receipt = PriorAuthSubmissionReceipt(
        submission_id=submission_id,
        synthetic_patient_id=validated.synthetic_patient_id,
        payer_id=validated.payer_id,
        procedure_code=validated.procedure_code,
    )
    store.record_submission_audit(
        record_id=submission_id,
        record_type="prior_auth_submission",
        synthetic_patient_id=validated.synthetic_patient_id,
        payload=validated.model_dump(),
        created_at=datetime.datetime.now(datetime.UTC).isoformat(),
    )
    return {
        "status": "ok",
        "receipt": receipt.model_dump(),
    }


def enroll_synthetic_trial_referral(
    synthetic_patient_id: str,
    trial_id: str,
    site_state: str,
    eligibility_summary: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Create a synthetic clinical trial screening referral after human approval.

    Purpose:
        Executes a high-stakes synthetic clinical trial screening referral ONLY
        after explicit clinician approval via ADK `ToolConfirmation`. Records an
        audit entry in the persistent SQLite store.

    Args:
        synthetic_patient_id: Synthetic patient ID in format `PT-SYN-XXX`.
        trial_id: Synthetic clinical trial identifier (e.g., `NCT-SYN-1001`).
        site_state: Two-letter US state code for the selected trial site (e.g., `CA`).
        eligibility_summary: Summary of matched inclusion criteria and verified
            exclusion checks (minimum 15 characters).

    Returns:
        When awaiting approval, returns `status="pending_human_confirmation"` with
        the referral packet summary. Once approved, returns `status="ok"` and a
        `TrialEnrollmentReceipt` dict (`referral_id`, `approved_by_human=True`).

    Error Behavior:
        Returns a guided `ToolErrorResponse` if `trial_id` is unknown
        (`UNKNOWN_TRIAL_ID` with `valid_options`), if input validation fails
        (`VALIDATION_ERROR`), or if the clinician declines approval
        (`CONFIRMATION_REJECTED`).
    """
    store = get_knowledge_store()
    norm_trial = trial_id.strip().upper()
    valid_trials = store.list_valid_trial_ids()

    if norm_trial not in valid_trials:
        return make_tool_error(
            error_code=ErrorCode.UNKNOWN_TRIAL_ID,
            message=f"Synthetic trial '{trial_id}' does not exist in the trial registry.",
            recovery_instructions=(
                f"Run search_synthetic_clinical_trials or select a valid synthetic trial_id "
                f"from {valid_trials}."
            ),
            suggested_next_tool="search_synthetic_clinical_trials",
            valid_options=valid_trials,
        )

    try:
        validated = TrialEnrollmentInput(
            synthetic_patient_id=synthetic_patient_id.strip().upper(),
            trial_id=norm_trial,
            site_state=site_state.strip().upper(),
            eligibility_summary=eligibility_summary.strip(),
        )
    except ValidationError as exc:
        return format_validation_error(
            exc,
            recovery_instructions=(
                "Provide valid PT-SYN-XXX ID, NCT-SYN-XXXX trial ID, 2-letter US state, "
                "and eligibility_summary (>= 15 chars) before requesting referral approval."
            ),
            suggested_next_tool="enroll_synthetic_trial_referral",
        )

    confirmation = (
        getattr(tool_context, "tool_confirmation", None)
        if tool_context is not None
        else None
    )
    if confirmation is None:
        referral_summary = {
            "action": "enroll_synthetic_trial_referral",
            "synthetic_patient_id": validated.synthetic_patient_id,
            "trial_id": validated.trial_id,
            "site_state": validated.site_state,
            "eligibility_summary": validated.eligibility_summary,
        }
        if tool_context is not None and hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=(
                    f"HUMAN APPROVAL REQUIRED: Confirm synthetic trial screening referral "
                    f"for {validated.synthetic_patient_id} to {validated.trial_id} "
                    f"(site state: {validated.site_state})."
                ),
                payload=referral_summary,
            )
        return {
            "status": "pending_human_confirmation",
            "message": (
                "Trial referral paused awaiting explicit clinician approval via ADK ToolConfirmation."
            ),
            "referral_summary": referral_summary,
        }

    if not getattr(confirmation, "confirmed", False):
        return make_tool_error(
            error_code=ErrorCode.CONFIRMATION_REJECTED,
            message="Clinician declined the synthetic clinical trial referral.",
            recovery_instructions=(
                "Do NOT retry referral automatically. Ask the clinician whether they "
                "would like to review alternative trials or modify the eligibility summary."
            ),
        )

    referral_id = f"REF-SYN-{uuid.uuid4().hex[:8].upper()}"
    receipt = TrialEnrollmentReceipt(
        referral_id=referral_id,
        synthetic_patient_id=validated.synthetic_patient_id,
        trial_id=validated.trial_id,
        site_state=validated.site_state,
    )
    store.record_submission_audit(
        record_id=referral_id,
        record_type="trial_referral",
        synthetic_patient_id=validated.synthetic_patient_id,
        payload=validated.model_dump(),
        created_at=datetime.datetime.now(datetime.UTC).isoformat(),
    )
    return {
        "status": "ok",
        "receipt": receipt.model_dump(),
    }


submit_prior_auth_packet_tool = FunctionTool(
    func=submit_prior_auth_packet,
)

enroll_synthetic_trial_referral_tool = FunctionTool(
    func=enroll_synthetic_trial_referral,
)
