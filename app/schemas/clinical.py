"""Strict Pydantic v2 schemas for synthetic clinical triage inputs and outputs."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EligibilityStatus(StrEnum):
    """Clinical trial or prior-authorization eligibility classification."""

    ELIGIBLE = "ELIGIBLE"
    POTENTIALLY_ELIGIBLE = "POTENTIALLY_ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    REQUIRES_ADDITIONAL_DOCS = "REQUIRES_ADDITIONAL_DOCS"


class EcogScore(IntEnum):
    """ECOG performance status scale (0 = fully active, 4 = completely disabled)."""

    FULLY_ACTIVE = 0
    RESTRICTED_STRENUOUS = 1
    AMBULATORY_SELF_CARE = 2
    LIMITED_SELF_CARE = 3
    COMPLETELY_DISABLED = 4


class PatientIntakeInput(BaseModel):
    """Validated input for normalizing a 100% synthetic patient intake profile."""

    model_config = ConfigDict(extra="forbid")

    synthetic_patient_id: str = Field(
        pattern=r"^PT-SYN-\d{3,6}$",
        description="Synthetic patient identifier in format PT-SYN-XXX (never a real MRN).",
    )
    age_years: int = Field(
        ge=18,
        le=110,
        description="Adult synthetic patient age in years (18-110).",
    )
    primary_icd10: str = Field(
        pattern=r"^[A-Z]\d{2}(\.\d{1,2})?$",
        description="Primary ICD-10 diagnosis code (e.g., C34.90, C50.91, E11.9).",
    )
    diagnosis_summary: str = Field(
        min_length=3,
        max_length=300,
        description="Short clinical description of the primary synthetic diagnosis.",
    )
    biomarkers: list[str] = Field(
        default_factory=list,
        description="Detected molecular biomarkers (e.g., EGFR_EX19DEL, ALK_POS, PD-L1_HIGH).",
    )
    prior_therapies: list[str] = Field(
        default_factory=list,
        description="List of prior synthetic therapy regimens or medications.",
    )
    ecog_status: int = Field(
        ge=0,
        le=4,
        description="ECOG performance status score from 0 to 4.",
    )
    state_code: str = Field(
        pattern=r"^[A-Z]{2}$",
        description="Two-letter US state code for synthetic trial site proximity (e.g., CA, NY).",
    )

    @field_validator("biomarkers", "prior_therapies")
    @classmethod
    def normalize_non_empty_tags(cls, values: list[str]) -> list[str]:
        return [item.strip() for item in values if item and item.strip()]


class PatientIntakeRecord(PatientIntakeInput):
    """Normalized synthetic patient intake record persisted in session state."""

    synthetic_disclaimer: Literal["SYNTHETIC_DECISION_SUPPORT_ONLY"] = Field(
        default="SYNTHETIC_DECISION_SUPPORT_ONLY",
        description="Mandatory marker confirming the record is synthetic and non-diagnostic.",
    )
    normalized_biomarkers: list[str] = Field(
        default_factory=list,
        description="Upper-case normalized biomarker tokens for deterministic matching.",
    )


class ClinicalGuidelineRecord(BaseModel):
    """Structured clinical practice guideline returned from the persistent store."""

    model_config = ConfigDict(extra="forbid")

    guideline_id: str = Field(description="Unique synthetic guideline identifier.")
    icd10_prefix: str = Field(description="ICD-10 prefix covered by this guideline.")
    biomarker_focus: str = Field(description="Target biomarker or clinical subgroup.")
    title: str = Field(description="Guideline title.")
    recommendation_summary: str = Field(
        description="Evidence-based synthetic recommendation summary."
    )
    contraindications: list[str] = Field(
        default_factory=list,
        description="Key clinical contraindications or exclusions.",
    )
    citation: str = Field(description="Synthetic guideline citation reference.")


class TrialSearchInput(BaseModel):
    """Validated query parameters for synthetic clinical trial matching."""

    model_config = ConfigDict(extra="forbid")

    primary_icd10: str = Field(
        pattern=r"^[A-Z]\d{2}(\.\d{1,2})?$",
        description="Primary ICD-10 diagnosis code to match against trials.",
    )
    biomarker: str = Field(
        min_length=1,
        max_length=80,
        description="Primary biomarker token (e.g., EGFR_EX19DEL, HER2_LOW, ANY).",
    )
    ecog_status: int = Field(
        ge=0,
        le=4,
        description="Patient ECOG performance status (0-4).",
    )
    state_code: str = Field(
        pattern=r"^[A-Z]{2}$",
        description="Preferred two-letter US state code for trial site proximity.",
    )


class ClinicalTrialMatch(BaseModel):
    """Structured synthetic clinical trial match result."""

    model_config = ConfigDict(extra="forbid")

    trial_id: str = Field(description="Synthetic trial identifier (e.g., NCT-SYN-1001).")
    title: str = Field(description="Synthetic clinical trial title.")
    phase: str = Field(description="Trial phase (e.g., Phase II, Phase III).")
    status: EligibilityStatus = Field(description="Computed eligibility status.")
    site_states: list[str] = Field(description="Participating synthetic US site states.")
    inclusion_rationale: list[str] = Field(
        description="Matched inclusion criteria supporting eligibility."
    )
    exclusion_flags: list[str] = Field(
        default_factory=list,
        description="Identified exclusion or warning flags requiring clinician review.",
    )
    protocol_citation: str = Field(description="Synthetic protocol citation string.")


class PriorAuthCheckInput(BaseModel):
    """Validated input for checking synthetic payer prior-authorization rules."""

    model_config = ConfigDict(extra="forbid")

    payer_id: str = Field(
        pattern=r"^PAYER-[A-Z0-9_-]{2,20}$",
        description="Synthetic payer identifier (e.g., PAYER-ACME, PAYER-BEACON).",
    )
    procedure_code: str = Field(
        pattern=r"^[A-Z0-9]{4,10}$",
        description="Synthetic CPT/HCPCS therapy or procedure code (e.g., J9299, CPT71250).",
    )
    primary_icd10: str = Field(
        pattern=r"^[A-Z]\d{2}(\.\d{1,2})?$",
        description="Primary ICD-10 diagnosis code supporting medical necessity.",
    )
    prior_therapies: list[str] = Field(
        default_factory=list,
        description="Prior therapies documented for step-therapy evaluation.",
    )


class PayerPolicyDecision(BaseModel):
    """Structured synthetic payer prior-authorization policy decision."""

    model_config = ConfigDict(extra="forbid")

    payer_id: str = Field(description="Synthetic payer identifier.")
    payer_name: str = Field(description="Synthetic payer display name.")
    procedure_code: str = Field(description="Requested therapy or procedure code.")
    policy_id: str = Field(description="Synthetic medical policy identifier.")
    eligibility_status: EligibilityStatus = Field(
        description="Preliminary prior-auth readiness classification."
    )
    step_therapy_satisfied: bool = Field(
        description="Whether documented prior therapies satisfy step-therapy rules."
    )
    required_documents: list[str] = Field(
        description="Checklist of documents required for prior-auth submission."
    )
    missing_requirements: list[str] = Field(
        default_factory=list,
        description="Specific policy requirements not yet satisfied.",
    )
    policy_citation: str = Field(description="Synthetic payer policy citation.")


class PriorAuthSubmissionInput(BaseModel):
    """Validated payload for HITL-gated synthetic prior-auth packet submission."""

    model_config = ConfigDict(extra="forbid")

    synthetic_patient_id: str = Field(
        pattern=r"^PT-SYN-\d{3,6}$",
        description="Synthetic patient identifier in format PT-SYN-XXX.",
    )
    payer_id: str = Field(
        pattern=r"^PAYER-[A-Z0-9_-]{2,20}$",
        description="Synthetic payer identifier.",
    )
    procedure_code: str = Field(
        pattern=r"^[A-Z0-9]{4,10}$",
        description="Synthetic CPT/HCPCS code.",
    )
    clinical_justification: str = Field(
        min_length=15,
        max_length=1200,
        description="Grounded clinical necessity justification citing guidelines/policies.",
    )
    attached_documents: list[str] = Field(
        min_length=1,
        description="List of synthetic supporting document labels included in the packet.",
    )

    @field_validator("attached_documents")
    @classmethod
    def normalize_attached_documents(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item and item.strip()]
        if not cleaned:
            raise ValueError("At least one non-empty supporting document label is required.")
        return cleaned


class PriorAuthSubmissionReceipt(BaseModel):
    """Receipt returned after clinician-approved synthetic prior-auth submission."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["submitted"] = Field(default="submitted")
    submission_id: str = Field(description="Generated synthetic submission receipt ID.")
    synthetic_patient_id: str = Field(description="Synthetic patient identifier.")
    payer_id: str = Field(description="Synthetic payer identifier.")
    procedure_code: str = Field(description="Synthetic procedure code.")
    approved_by_human: Literal[True] = Field(
        default=True,
        description="Confirms explicit human approval was captured via ADK ToolConfirmation.",
    )
    disclaimer: str = Field(
        default="Synthetic demonstration submission only — no external payer system contacted."
    )


class TrialEnrollmentInput(BaseModel):
    """Validated payload for HITL-gated synthetic trial screening referral."""

    model_config = ConfigDict(extra="forbid")

    synthetic_patient_id: str = Field(
        pattern=r"^PT-SYN-\d{3,6}$",
        description="Synthetic patient identifier in format PT-SYN-XXX.",
    )
    trial_id: str = Field(
        pattern=r"^NCT-SYN-\d{4}$",
        description="Synthetic clinical trial identifier (e.g., NCT-SYN-1001).",
    )
    site_state: str = Field(
        pattern=r"^[A-Z]{2}$",
        description="Two-letter US state code of the target trial site.",
    )
    eligibility_summary: str = Field(
        min_length=15,
        max_length=1200,
        description="Summary of matched inclusion criteria and verified exclusions.",
    )


class TrialEnrollmentReceipt(BaseModel):
    """Receipt returned after clinician-approved synthetic trial referral."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["referred"] = Field(default="referred")
    referral_id: str = Field(description="Generated synthetic referral receipt ID.")
    synthetic_patient_id: str = Field(description="Synthetic patient identifier.")
    trial_id: str = Field(description="Synthetic trial identifier.")
    site_state: str = Field(description="Selected synthetic site state.")
    approved_by_human: Literal[True] = Field(
        default=True,
        description="Confirms explicit human approval was captured via ADK ToolConfirmation.",
    )
    disclaimer: str = Field(
        default="Synthetic demonstration referral only — no external clinical site contacted."
    )


class CriticVerdict(BaseModel):
    """Structured self-evaluation verdict produced by clinical_policy_critic_agent.

    Attached as `output_schema=CriticVerdict` on `clinical_policy_critic_agent`
    (which has zero tools, per ADK schema-agent constraints).
    """

    model_config = ConfigDict(extra="forbid")

    approved_for_clinician_summary: bool = Field(
        description="True only if citations, contraindications, and synthetic scope checks pass."
    )
    citations_verified: bool = Field(
        description="True if every trial/policy claim cites an explicit synthetic ID."
    )
    contraindications_checked: bool = Field(
        description="True if exclusion flags and contraindications were explicitly evaluated."
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Any missing clinical facts or documents needed before submission.",
    )
    risk_flags: list[str] = Field(
        default_factory=list,
        description="Safety, eligibility, or policy risks to highlight to the clinician.",
    )
    critic_summary: str = Field(
        min_length=10,
        max_length=1000,
        description="Concise structured critique to guide the coordinator's final response.",
    )
