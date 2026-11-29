"""Clinical Intake specialist agent (Gemini Flash)."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from app.config.models import ModelRouterConfig, get_model_router
from app.prompts.constitutions import CLINICAL_INTAKE_CONSTITUTION
from app.storage.knowledge_store import get_knowledge_store
from app.tools.intake_tools import (
    lookup_clinical_guidelines,
    parse_synthetic_patient_intake,
)


def build_clinical_intake_agent(
    router: ModelRouterConfig | None = None,
) -> LlmAgent:
    """Build the Flash-routed `clinical_intake_agent` specialist."""
    active_router = router or get_model_router()
    tools: list[object] = [
        parse_synthetic_patient_intake,
        lookup_clinical_guidelines,
    ]
    vertex_search = get_knowledge_store().get_vertex_search_tool_if_configured()
    if vertex_search is not None:
        tools.append(vertex_search)

    return LlmAgent(
        name="clinical_intake_agent",
        model=active_router.build_gemini_for_role("clinical_intake_agent"),
        description=(
            "Normalizes synthetic patient intake demographics, ICD-10 diagnoses, "
            "biomarkers, and prior therapies, and retrieves synthetic clinical guidelines."
        ),
        instruction=CLINICAL_INTAKE_CONSTITUTION,
        tools=tools,
        output_key="intake_summary",
    )
