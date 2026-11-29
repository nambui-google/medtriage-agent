"""Deterministic unit tests for HITL gating, async memory, compaction, and App wiring."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from app.agent import app as adk_app
from app.agent import root_agent
from app.config.models import ModelTier, get_model_router
from app.memory.async_memory import AsyncMemoryConsolidator
from app.schemas.clinical import CriticVerdict
from app.schemas.errors import ErrorCode
from app.security.pii_redactor import PIIRedactor
from app.storage.knowledge_store import KnowledgeStore, reset_knowledge_store
from app.tools.submission_tools import (
    enroll_synthetic_trial_referral,
    enroll_synthetic_trial_referral_tool,
    submit_prior_auth_packet,
    submit_prior_auth_packet_tool,
)


@pytest.fixture
def isolated_store(tmp_path):
    store = KnowledgeStore(db_path=tmp_path / "hitl_knowledge.db")
    reset_knowledge_store(store)
    yield store
    reset_knowledge_store(None)


@pytest.mark.asyncio
async def test_hitl_function_tool_run_async_validates_before_confirmation(
    isolated_store,
) -> None:
    captured: list[dict] = []

    class FakeToolContext:
        def __init__(self, confirmation=None):
            self.tool_confirmation = confirmation
            self.state = {}

        def request_confirmation(self, *, hint: str, payload: dict) -> None:
            captured.append({"hint": hint, "payload": payload})

    # Invalid payer returns guided error BEFORE requesting human confirmation
    bad = await submit_prior_auth_packet_tool.run_async(
        args={
            "synthetic_patient_id": "PT-SYN-001",
            "payer_id": "PAYER-INVALID",
            "procedure_code": "J9299",
            "clinical_justification": "Metastatic NSCLC C34.90 meeting policy criteria.",
            "attached_documents_csv": "Pathology report",
        },
        tool_context=FakeToolContext(confirmation=None),  # type: ignore[arg-type]
    )
    assert bad["status"] == "error"
    assert bad["error_code"] == ErrorCode.UNKNOWN_PAYER_ID
    assert len(captured) == 0

    # Valid payload without confirmation pauses via request_confirmation
    pending = await submit_prior_auth_packet_tool.run_async(
        args={
            "synthetic_patient_id": "PT-SYN-001",
            "payer_id": "PAYER-ACME",
            "procedure_code": "J9299",
            "clinical_justification": "Metastatic NSCLC C34.90 meeting POL-ACME-ONC-2026-01.",
            "attached_documents_csv": "Pathology report, NGS report",
        },
        tool_context=FakeToolContext(confirmation=None),  # type: ignore[arg-type]
    )
    assert pending["status"] == "pending_human_confirmation"
    assert len(captured) == 1
    assert enroll_synthetic_trial_referral_tool.name == "enroll_synthetic_trial_referral"


def test_submit_prior_auth_pauses_then_accepts_or_rejects(isolated_store) -> None:
    requests_captured: list[dict] = []

    class FakeToolContext:
        def __init__(self, confirmation=None):
            self.tool_confirmation = confirmation
            self.state = {}

        def request_confirmation(self, *, hint: str, payload: dict) -> None:
            requests_captured.append({"hint": hint, "payload": payload})

    # 1. Unconfirmed call MUST pause and invoke request_confirmation
    pending = submit_prior_auth_packet(
        synthetic_patient_id="PT-SYN-001",
        payer_id="PAYER-ACME",
        procedure_code="J9299",
        clinical_justification="Metastatic NSCLC C34.90 with EGFR_EX19DEL meeting POL-ACME-ONC-2026-01.",
        attached_documents_csv="Pathology report, NGS report",
        tool_context=FakeToolContext(confirmation=None),  # type: ignore[arg-type]
    )
    assert pending["status"] == "pending_human_confirmation"
    assert len(requests_captured) == 1
    assert "HUMAN APPROVAL REQUIRED" in requests_captured[0]["hint"]

    # 2. Rejected confirmation MUST return CONFIRMATION_REJECTED
    rejected = submit_prior_auth_packet(
        synthetic_patient_id="PT-SYN-001",
        payer_id="PAYER-ACME",
        procedure_code="J9299",
        clinical_justification="Metastatic NSCLC C34.90 with EGFR_EX19DEL meeting POL-ACME-ONC-2026-01.",
        attached_documents_csv="Pathology report, NGS report",
        tool_context=FakeToolContext(
            confirmation=SimpleNamespace(confirmed=False)
        ),  # type: ignore[arg-type]
    )
    assert rejected["status"] == "error"
    assert rejected["error_code"] == ErrorCode.CONFIRMATION_REJECTED

    # 3. Approved confirmation executes and returns receipt
    approved = submit_prior_auth_packet(
        synthetic_patient_id="PT-SYN-001",
        payer_id="PAYER-ACME",
        procedure_code="J9299",
        clinical_justification="Metastatic NSCLC C34.90 with EGFR_EX19DEL meeting POL-ACME-ONC-2026-01.",
        attached_documents_csv="Pathology report, NGS report",
        tool_context=FakeToolContext(
            confirmation=SimpleNamespace(confirmed=True)
        ),  # type: ignore[arg-type]
    )
    assert approved["status"] == "ok"
    assert approved["receipt"]["approved_by_human"] is True
    assert approved["receipt"]["submission_id"].startswith("PA-SYN-")


def test_trial_referral_unknown_trial_guided_error(isolated_store) -> None:
    err = enroll_synthetic_trial_referral(
        synthetic_patient_id="PT-SYN-001",
        trial_id="NCT-SYN-9999",
        site_state="CA",
        eligibility_summary="Matched criteria for NSCLC EGFR_EX19DEL.",
        tool_context=SimpleNamespace(tool_confirmation=None),  # type: ignore[arg-type]
    )
    assert err["status"] == "error"
    assert err["error_code"] == ErrorCode.UNKNOWN_TRIAL_ID
    assert "NCT-SYN-1001" in err["valid_options"]


@pytest.mark.asyncio
async def test_async_memory_consolidator_is_non_blocking_and_scrubs_phi(
    tmp_path,
) -> None:
    consolidator = AsyncMemoryConsolidator(
        db_path=tmp_path / "memory.db",
        redactor=PIIRedactor(enable_cloud_dlp=False),
    )
    memory_called = False

    async def fake_add_session_to_memory() -> None:
        nonlocal memory_called
        await asyncio.sleep(0.01)
        memory_called = True

    event = SimpleNamespace(
        author="user",
        content=types.Content(
            role="user",
            parts=[
                types.Part.from_text(
                    text="Remember clinician prefers concise bullets. Test SSN 123-45-6789."
                )
            ],
        ),
    )
    cb_ctx = SimpleNamespace(
        agent_name="medtriage_agent",
        session=SimpleNamespace(id="sess-mem-1", user_id="clinician-1", events=[event]),
        add_session_to_memory=fake_add_session_to_memory,
    )

    task = consolidator.schedule(cb_ctx)  # type: ignore[arg-type]
    assert task is not None
    assert not task.done()  # Non-blocking scheduling
    await task

    assert memory_called is True
    snapshots = consolidator.list_local_snapshots("sess-mem-1")
    assert len(snapshots) == 1
    assert "123-45-6789" not in snapshots[0]["scrubbed_summary"]
    assert "[REDACTED_SSN]" in snapshots[0]["scrubbed_summary"]


def test_app_wiring_compaction_resumability_routing_and_critic_schema() -> None:
    assert adk_app.name == "app"
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True
    assert adk_app.events_compaction_config is not None
    assert adk_app.events_compaction_config.token_threshold == 24000
    assert adk_app.events_compaction_config.event_retention_size == 6
    assert adk_app.context_cache_config is not None

    plugin_names = [p.name for p in (adk_app.plugins or [])]
    assert "medtriage_safety_plugin" in plugin_names
    assert "medtriage_observability_plugin" in plugin_names

    assert any(isinstance(t, PreloadMemoryTool) for t in root_agent.tools)
    sub_agent_names = [a.name for a in root_agent.sub_agents]
    assert sub_agent_names == [
        "clinical_intake_agent",
        "eligibility_pipeline",
        "submission_action_agent",
    ]

    pipeline = root_agent.sub_agents[1]
    matcher, critic, synthesizer = pipeline.sub_agents
    assert matcher.name == "trial_matcher_agent"
    assert critic.name == "clinical_policy_critic_agent"
    assert synthesizer.name == "clinician_summary_agent"
    assert critic.output_schema is CriticVerdict
    assert not critic.tools  # ADK rule: zero tools on output_schema agent

    router = get_model_router()
    assert router.tier_for_role("medtriage_agent") == ModelTier.PRO
    assert router.tier_for_role("trial_matcher_agent") == ModelTier.PRO
    assert router.tier_for_role("clinical_intake_agent") == ModelTier.FLASH
    assert router.tier_for_role("clinical_policy_critic_agent") == ModelTier.FLASH
    assert router.tier_for_role("submission_action_agent") == ModelTier.FLASH
