"""Sequential eligibility matching and policy self-evaluation pipeline.

Pipeline stages:
1. `trial_matcher_agent` (Gemini Pro): Matches synthetic clinical trials and
   evaluates payer prior-authorization policy criteria.
2. `clinical_policy_critic_agent` (Gemini Flash, `output_schema=CriticVerdict`):
   Zero-tool self-evaluation guardrail auditing citations, contraindications,
   and completeness before returning to the coordinator.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent

from app.config.models import ModelRouterConfig, get_model_router
from app.prompts.constitutions import (
    CLINICAL_POLICY_CRITIC_CONSTITUTION,
    CLINICIAN_SUMMARY_CONSTITUTION,
    TRIAL_MATCHER_CONSTITUTION,
)
from app.schemas.clinical import CriticVerdict
from app.tools.eligibility_tools import (
    check_payer_prior_auth_policy,
    search_synthetic_clinical_trials,
)


def build_eligibility_pipeline(
    router: ModelRouterConfig | None = None,
) -> SequentialAgent:
    """Build `eligibility_pipeline` (`trial_matcher_agent` -> `clinical_policy_critic_agent`)."""
    active_router = router or get_model_router()

    trial_matcher_agent = LlmAgent(
        name="trial_matcher_agent",
        model=active_router.build_gemini_for_role("trial_matcher_agent"),
        description=(
            "Evaluates synthetic clinical trial eligibility and payer prior-authorization "
            "medical-necessity policies using persistent clinical records."
        ),
        instruction=TRIAL_MATCHER_CONSTITUTION,
        tools=[
            search_synthetic_clinical_trials,
            check_payer_prior_auth_policy,
        ],
        output_key="eligibility_analysis",
    )

    # ADK rule: `output_schema` disables tool calling, so it is attached ONLY
    # to the zero-tool critic agent.
    clinical_policy_critic_agent = LlmAgent(
        name="clinical_policy_critic_agent",
        model=active_router.build_gemini_for_role("clinical_policy_critic_agent"),
        description=(
            "Audits trial_matcher_agent output for valid synthetic citations, "
            "contraindication checks, and completeness, emitting a strict CriticVerdict."
        ),
        instruction=CLINICAL_POLICY_CRITIC_CONSTITUTION,
        output_schema=CriticVerdict,
        output_key="critic_verdict",
    )

    clinician_summary_agent = LlmAgent(
        name="clinician_summary_agent",
        model=active_router.build_gemini_for_role("clinician_summary_agent"),
        description=(
            "Synthesizes trial_matcher_agent findings and clinical_policy_critic_agent's "
            "CriticVerdict into a structured clinician-facing Markdown triage summary."
        ),
        instruction=CLINICIAN_SUMMARY_CONSTITUTION,
        output_key="clinician_summary",
    )

    return SequentialAgent(
        name="eligibility_pipeline",
        description=(
            "Sequential clinical eligibility and self-evaluation pipeline: "
            "runs trial_matcher_agent (Pro) -> clinical_policy_critic_agent (Flash) "
            "-> clinician_summary_agent (Flash)."
        ),
        sub_agents=[
            trial_matcher_agent,
            clinical_policy_critic_agent,
            clinician_summary_agent,
        ],
    )
