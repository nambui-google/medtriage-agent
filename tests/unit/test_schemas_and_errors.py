"""Deterministic unit tests for strict Pydantic schemas and guided error recovery."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.clinical import CriticVerdict, PatientIntakeInput
from app.schemas.errors import ErrorCode
from app.storage.knowledge_store import KnowledgeStore, reset_knowledge_store
from app.tools.eligibility_tools import (
    check_payer_prior_auth_policy,
    search_synthetic_clinical_trials,
)
from app.tools.intake_tools import (
    lookup_clinical_guidelines,
    parse_synthetic_patient_intake,
)


@pytest.fixture
def isolated_store(tmp_path):
    store = KnowledgeStore(db_path=tmp_path / "test_knowledge.db")
    reset_knowledge_store(store)
    yield store
    reset_knowledge_store(None)


def test_patient_intake_schema_rejects_extra_fields_and_bad_id() -> None:
    with pytest.raises(ValidationError):
        PatientIntakeInput(
            synthetic_patient_id="MRN-99999",
            age_years=55,
            primary_icd10="C34.90",
            diagnosis_summary="Metastatic NSCLC",
            biomarkers=["EGFR_EX19DEL"],
            prior_therapies=[],
            ecog_status=1,
            state_code="CA",
        )

    with pytest.raises(ValidationError):
        PatientIntakeInput(
            synthetic_patient_id="PT-SYN-001",
            age_years=55,
            primary_icd10="C34.90",
            diagnosis_summary="Metastatic NSCLC",
            biomarkers=[],
            prior_therapies=[],
            ecog_status=1,
            state_code="CA",
            unexpected_field="nope",  # type: ignore[call-arg]
        )


def test_critic_verdict_schema_contract() -> None:
    verdict = CriticVerdict(
        approved_for_clinician_summary=True,
        citations_verified=True,
        contraindications_checked=True,
        missing_information=[],
        risk_flags=["Verify baseline QTc < 500 ms."],
        critic_summary="All synthetic protocol and payer citations verified.",
    )
    assert verdict.approved_for_clinician_summary is True
    assert verdict.citations_verified is True


def test_parse_intake_valid_and_guided_validation_error() -> None:
    ctx = SimpleNamespace(state={})
    ok = parse_synthetic_patient_intake(
        synthetic_patient_id="pt-syn-001",
        age_years=58,
        primary_icd10="c34.90",
        diagnosis_summary="Metastatic NSCLC",
        biomarkers_csv="egfr_ex19del, PD-L1_HIGH",
        prior_therapies_csv="Carboplatin",
        ecog_status=1,
        state_code="ca",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert ok["status"] == "ok"
    assert ctx.state["patient_intake"]["synthetic_patient_id"] == "PT-SYN-001"
    assert "EGFR_EX19DEL" in ctx.state["patient_intake"]["normalized_biomarkers"]

    err = parse_synthetic_patient_intake(
        synthetic_patient_id="REAL-123",
        age_years=10,
        primary_icd10="INVALID",
        diagnosis_summary="x",
        biomarkers_csv="",
        prior_therapies_csv="",
        ecog_status=9,
        state_code="CAL",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert err["status"] == "error"
    assert err["error_code"] == ErrorCode.VALIDATION_ERROR
    assert err["suggested_next_tool"] == "parse_synthetic_patient_intake"
    assert len(err["missing_fields"]) >= 3
    assert "PT-SYN-XXX" in err["recovery_instructions"]


def test_payer_policy_guided_error_recovery_unknown_payer_and_procedure(
    isolated_store,
) -> None:
    ctx = SimpleNamespace(state={})
    bad_payer = check_payer_prior_auth_policy(
        payer_id="PAYER-DOES-NOT-EXIST",
        procedure_code="J9299",
        primary_icd10="C34.90",
        prior_therapies_csv="Carboplatin",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert bad_payer["status"] == "error"
    assert bad_payer["error_code"] == ErrorCode.UNKNOWN_PAYER_ID
    assert "PAYER-ACME" in bad_payer["valid_options"]
    assert bad_payer["suggested_next_tool"] == "check_payer_prior_auth_policy"

    bad_proc = check_payer_prior_auth_policy(
        payer_id="PAYER-ACME",
        procedure_code="CPT99999",
        primary_icd10="C34.90",
        prior_therapies_csv="Carboplatin",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert bad_proc["status"] == "error"
    assert bad_proc["error_code"] == ErrorCode.UNKNOWN_PROCEDURE_CODE
    assert "J9299" in bad_proc["valid_options"]


def test_empty_guideline_query_and_unmatched_trials_return_guided_errors(
    isolated_store,
) -> None:
    empty_err = lookup_clinical_guidelines(query="   ", icd10_prefix="C34")
    assert empty_err["status"] == "error"
    assert empty_err["error_code"] == ErrorCode.VALIDATION_ERROR

    ctx = SimpleNamespace(state={})
    no_trial = search_synthetic_clinical_trials(
        primary_icd10="E11.9",
        biomarker="UNKNOWN_MARKER",
        ecog_status=1,
        state_code="CA",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert no_trial["status"] == "error"
    assert no_trial["error_code"] == ErrorCode.RECORD_NOT_FOUND
    assert "C34" in no_trial["valid_options"]
