"""Root MedTriage coordinator agent (Gemini Pro) with cross-session memory."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from app.agents.eligibility_pipeline import build_eligibility_pipeline
from app.agents.intake_agent import build_clinical_intake_agent
from app.agents.submission_agent import build_submission_action_agent
from app.config.models import ModelRouterConfig, get_model_router
from app.memory.async_memory import schedule_async_memory_consolidation
from app.prompts.constitutions import COORDINATOR_CONSTITUTION


def build_medtriage_coordinator(
    router: ModelRouterConfig | None = None,
) -> LlmAgent:
    """Build the Pro-routed root coordinator (`medtriage_agent`).

    Note: `name="medtriage_agent"` stays synchronized with
    `create_params.root_agent_name` in `agents-cli-manifest.yaml` so Cloud Trace
    `gen_ai.agent.name` telemetry and `agents-cli` metadata match.
    """
    active_router = router or get_model_router()
    intake_agent = build_clinical_intake_agent(active_router)
    eligibility_pipeline = build_eligibility_pipeline(active_router)
    submission_agent = build_submission_action_agent(active_router)

    return LlmAgent(
        name="medtriage_agent",
        model=active_router.build_gemini_for_role("medtriage_agent"),
        description=(
            "Root Clinical Trial Eligibility & Prior-Authorization Triage Coordinator "
            "for 100% synthetic oncology scenarios."
        ),
        instruction=COORDINATOR_CONSTITUTION,
        tools=[
            PreloadMemoryTool(),
        ],
        sub_agents=[
            intake_agent,
            eligibility_pipeline,
            submission_agent,
        ],
        after_agent_callback=schedule_async_memory_consolidation,
    )
