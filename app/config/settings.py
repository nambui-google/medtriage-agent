"""Typed application settings combining environment variables and SecretProvider."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.security.secrets import get_secret_provider


class MedTriageSettings(BaseSettings):
    """Runtime settings for MedTriage (zero hardcoded secrets)."""

    model_config = SettingsConfigDict(
        env_prefix="MEDTRIAGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    flash_model: str = Field(
        default="gemini-3.8-flash",
        description="Fast Gemini Flash model for intake, critic, compaction, and submission formatting.",
    )
    pro_model: str = Field(
        default="gemini-3.1-pro-preview",
        description="High-reasoning Gemini Pro model for root coordination and eligibility synthesis.",
    )
    compaction_token_threshold: int = Field(
        default=24000,
        ge=1000,
        description="Token threshold triggering sliding-window event compaction.",
    )
    compaction_event_retention_size: int = Field(
        default=6,
        ge=1,
        description="Number of most recent events retained verbatim during compaction.",
    )
    compaction_interval: int = Field(
        default=8,
        ge=1,
        description="Invocation interval between compaction checks.",
    )
    compaction_overlap_size: int = Field(
        default=2,
        ge=0,
        description="Number of overlapping events included for summary continuity.",
    )
    enable_cloud_dlp: bool = Field(
        default=False,
        description="Enable Google Cloud DLP API in addition to deterministic regex PHI scrubbing.",
    )
    enable_model_armor: bool = Field(
        default=False,
        description="Enable Google Cloud Model Armor API in addition to deterministic safety rules.",
    )
    use_secret_manager: bool = Field(
        default=False,
        description="Fetch runtime secrets from Google Cloud Secret Manager before env fallback.",
    )

    def resolve_runtime_secret(self, secret_id: str, env_var: str) -> str | None:
        """Resolve an optional secret via SecretProvider (Secret Manager -> env fallback)."""
        return get_secret_provider().get_secret(secret_id, env_var=env_var)


_SETTINGS_SINGLETON: MedTriageSettings | None = None


def get_settings() -> MedTriageSettings:
    """Return cached `MedTriageSettings` instance."""
    global _SETTINGS_SINGLETON
    if _SETTINGS_SINGLETON is None:
        _SETTINGS_SINGLETON = MedTriageSettings()
    return _SETTINGS_SINGLETON
