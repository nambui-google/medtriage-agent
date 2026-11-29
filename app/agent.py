# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""MedTriage ADK App entrypoint wiring multi-agent hierarchy, compaction, HITL, and plugins."""

from __future__ import annotations

from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig, ResumabilityConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer

from app.agents.coordinator import build_medtriage_coordinator
from app.config.models import ModelRouterConfig, get_model_router
from app.config.settings import MedTriageSettings, get_settings
from app.observability.tracing import configure_tracing
from app.plugins.observability_plugin import MedTriageObservabilityPlugin
from app.plugins.safety_plugin import MedTriageSafetyPlugin


def build_app(
    *,
    settings: MedTriageSettings | None = None,
    router: ModelRouterConfig | None = None,
) -> tuple[App, object]:
    """Construct the configured ADK `App` and root coordinator agent."""
    active_settings = settings or get_settings()
    active_router = router or get_model_router()

    configure_tracing(service_name="medtriage-agent")

    coordinator = build_medtriage_coordinator(active_router)

    compaction_config = EventsCompactionConfig(
        compaction_interval=active_settings.compaction_interval,
        overlap_size=active_settings.compaction_overlap_size,
        token_threshold=active_settings.compaction_token_threshold,
        event_retention_size=active_settings.compaction_event_retention_size,
        summarizer=LlmEventSummarizer(
            llm=active_router.build_gemini_for_role("compaction_summarizer")
        ),
    )

    context_cache_config = ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    )

    resumability_config = ResumabilityConfig(is_resumable=True)

    adk_app = App(
        # Must match the agent directory basename (`app/`) for `agents-cli eval`.
        name="app",
        root_agent=coordinator,
        plugins=[
            MedTriageSafetyPlugin(),
            MedTriageObservabilityPlugin(),
        ],
        events_compaction_config=compaction_config,
        context_cache_config=context_cache_config,
        resumability_config=resumability_config,
    )
    return adk_app, coordinator


app, root_agent = build_app()
