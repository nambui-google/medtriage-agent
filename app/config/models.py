"""Strategic Gemini model routing (Flash vs. Pro) for MedTriage agents."""

from __future__ import annotations

from enum import StrEnum

from google.adk.models import Gemini
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from app.config.settings import get_settings


class ModelTier(StrEnum):
    """Logical model tiers mapped to cost/latency vs. reasoning workloads."""

    FLASH = "flash"
    PRO = "pro"


class ModelRouterConfig(BaseModel):
    """Centralized routing table assigning Gemini Flash vs. Pro per workload."""

    model_config = ConfigDict(extra="forbid")

    flash_model: str = Field(
        description="Low-latency Gemini Flash model for structured intake, critic, compaction, and submission formatting."
    )
    pro_model: str = Field(
        description="Deep-reasoning Gemini Pro model for root coordination and clinical eligibility synthesis."
    )
    retry_attempts: int = Field(
        default=3,
        ge=1,
        le=6,
        description="HTTP retry attempts for transient Vertex AI / Gemini API failures.",
    )

    def model_id_for_role(self, role: str) -> str:
        """Return the assigned Gemini model ID for a named MedTriage role."""
        pro_roles = {
            "medtriage_agent",
            "medtriage_coordinator",
            "trial_matcher_agent",
        }
        return self.pro_model if role in pro_roles else self.flash_model

    def tier_for_role(self, role: str) -> ModelTier:
        """Return the logical tier (FLASH or PRO) for a named MedTriage role."""
        return (
            ModelTier.PRO
            if self.model_id_for_role(role) == self.pro_model
            else ModelTier.FLASH
        )

    def build_gemini_for_role(self, role: str) -> Gemini:
        """Construct a configured ADK `Gemini` LLM wrapper for the given role."""
        return Gemini(
            model=self.model_id_for_role(role),
            retry_options=types.HttpRetryOptions(attempts=self.retry_attempts),
        )


def get_model_router() -> ModelRouterConfig:
    """Build `ModelRouterConfig` from typed application settings."""
    settings = get_settings()
    return ModelRouterConfig(
        flash_model=settings.flash_model,
        pro_model=settings.pro_model,
    )
