"""HITL-gated submission and trial referral specialist agent (Gemini Flash)."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from app.config.models import ModelRouterConfig, get_model_router
from app.prompts.constitutions import SUBMISSION_ACTION_CONSTITUTION
from app.tools.submission_tools import (
    enroll_synthetic_trial_referral_tool,
    submit_prior_auth_packet_tool,
)


def build_submission_action_agent(
    router: ModelRouterConfig | None = None,
) -> LlmAgent:
    """Build `submission_action_agent` with HITL-gated FunctionTools."""
    active_router = router or get_model_router()
    return LlmAgent(
        name="submission_action_agent",
        model=active_router.build_gemini_for_role("submission_action_agent"),
        description=(
            "Executes high-stakes synthetic prior-authorization packet submissions and "
            "clinical trial screening referrals behind mandatory human-in-the-loop approval."
        ),
        instruction=SUBMISSION_ACTION_CONSTITUTION,
        tools=[
            submit_prior_auth_packet_tool,
            enroll_synthetic_trial_referral_tool,
        ],
        output_key="submission_result",
    )
