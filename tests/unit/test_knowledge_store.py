"""Deterministic unit tests for persistent SQLite store, session factory, and secrets."""

from __future__ import annotations

from google.adk.sessions import DatabaseSessionService

from app.schemas.clinical import EligibilityStatus
from app.security.secrets import SecretProvider
from app.storage.knowledge_store import KnowledgeStore
from app.storage.session_factory import create_session_service


def test_knowledge_store_fts_guidelines_trials_and_payer_policies(tmp_path) -> None:
    store = KnowledgeStore(db_path=tmp_path / "knowledge.db")

    guidelines = store.search_guidelines(query="EGFR_EX19DEL NSCLC", icd10_prefix="C34")
    assert len(guidelines) >= 1
    assert guidelines[0].guideline_id == "GL-SYN-NSCLC-01"
    assert guidelines[0].citation == "SYN-NCCN-NSCLC-2026-v1.0"

    trials = store.search_trials(
        primary_icd10="C34.90",
        biomarker="EGFR_EX19DEL",
        ecog_status=1,
        state_code="CA",
    )
    assert len(trials) == 2
    assert trials[0].trial_id == "NCT-SYN-1001"
    assert trials[0].status == EligibilityStatus.ELIGIBLE

    # ECOG 3 exceeds protocol ceiling -> INELIGIBLE with explicit exclusion flag
    high_ecog_trials = store.search_trials(
        primary_icd10="C34.90",
        biomarker="EGFR_EX19DEL",
        ecog_status=3,
        state_code="CA",
    )
    assert all(t.status == EligibilityStatus.INELIGIBLE for t in high_ecog_trials)

    # Payer step-therapy evaluation
    missing_step = store.evaluate_payer_policy(
        payer_id="PAYER-ACME",
        procedure_code="J9299",
        primary_icd10="C34.90",
        prior_therapies=[],
    )
    assert missing_step is not None
    assert missing_step.step_therapy_satisfied is False
    assert missing_step.eligibility_status == EligibilityStatus.REQUIRES_ADDITIONAL_DOCS

    satisfied = store.evaluate_payer_policy(
        payer_id="PAYER-ACME",
        procedure_code="J9299",
        primary_icd10="C34.90",
        prior_therapies=["Carboplatin"],
    )
    assert satisfied is not None
    assert satisfied.step_therapy_satisfied is True
    assert satisfied.eligibility_status == EligibilityStatus.ELIGIBLE


def test_session_factory_creates_persistent_sqlite_service(tmp_path) -> None:
    service = create_session_service(db_path=tmp_path / "sessions.db")
    assert isinstance(service, DatabaseSessionService)


def test_secret_provider_env_fallback_and_cache(monkeypatch) -> None:
    monkeypatch.setenv("MEDTRIAGE_DEMO_TOKEN", "synthetic-local-token")
    provider = SecretProvider(enable_secret_manager=False)

    val1 = provider.get_secret("medtriage-demo-token", env_var="MEDTRIAGE_DEMO_TOKEN")
    assert val1 == "synthetic-local-token"

    # Cached value persists until clear_cache()
    monkeypatch.setenv("MEDTRIAGE_DEMO_TOKEN", "rotated-token")
    assert (
        provider.get_secret("medtriage-demo-token", env_var="MEDTRIAGE_DEMO_TOKEN")
        == "synthetic-local-token"
    )
    provider.clear_cache()
    assert (
        provider.get_secret("medtriage-demo-token", env_var="MEDTRIAGE_DEMO_TOKEN")
        == "rotated-token"
    )
