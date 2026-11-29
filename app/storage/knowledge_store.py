"""Persistent SQLite + FTS5 synthetic clinical knowledge store.

Provides durable local storage for 100% synthetic clinical guidelines, trial
protocols, and payer prior-authorization policies. When
`VERTEX_SEARCH_DATA_STORE_ID` is configured in cloud deployments, also exposes a
Vertex AI Search (Discovery Engine) adapter hook while retaining deterministic
SQLite fallback.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from app.schemas.clinical import (
    ClinicalGuidelineRecord,
    ClinicalTrialMatch,
    EligibilityStatus,
    PayerPolicyDecision,
)

_DEFAULT_SEED_PATH = Path(__file__).resolve().parent / "seed_data.json"
_DEFAULT_DB_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "medtriage_knowledge.db"
)


class KnowledgeStore:
    """Persistent SQLite + FTS5 store for synthetic guidelines, trials, and policies."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        seed_path: str | Path | None = None,
    ) -> None:
        env_db_path = os.getenv("MEDTRIAGE_KNOWLEDGE_DB_PATH")
        self.db_path = Path(db_path or env_db_path or _DEFAULT_DB_PATH)
        self.seed_path = Path(seed_path or _DEFAULT_SEED_PATH)
        self.vertex_search_datastore_id = os.getenv(
            "VERTEX_SEARCH_DATA_STORE_ID", ""
        ).strip()
        self._initialize_database()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize_database(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS guidelines (
                    guideline_id TEXT PRIMARY KEY,
                    icd10_prefix TEXT NOT NULL,
                    biomarker_focus TEXT NOT NULL,
                    title TEXT NOT NULL,
                    recommendation_summary TEXT NOT NULL,
                    contraindications_json TEXT NOT NULL,
                    citation TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS guidelines_fts USING fts5(
                    guideline_id UNINDEXED,
                    icd10_prefix,
                    biomarker_focus,
                    title,
                    recommendation_summary
                );

                CREATE TABLE IF NOT EXISTS trials (
                    trial_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    icd10_prefixes_json TEXT NOT NULL,
                    required_biomarkers_json TEXT NOT NULL,
                    max_ecog INTEGER NOT NULL,
                    site_states_json TEXT NOT NULL,
                    inclusion_criteria_json TEXT NOT NULL,
                    exclusion_criteria_json TEXT NOT NULL,
                    protocol_citation TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS payer_policies (
                    payer_id TEXT NOT NULL,
                    payer_name TEXT NOT NULL,
                    procedure_code TEXT NOT NULL,
                    policy_id TEXT NOT NULL,
                    covered_icd10_prefixes_json TEXT NOT NULL,
                    requires_prior_therapy INTEGER NOT NULL,
                    required_documents_json TEXT NOT NULL,
                    policy_citation TEXT NOT NULL,
                    PRIMARY KEY (payer_id, procedure_code)
                );

                CREATE TABLE IF NOT EXISTS submission_audit (
                    record_id TEXT PRIMARY KEY,
                    record_type TEXT NOT NULL,
                    synthetic_patient_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            count = conn.execute("SELECT COUNT(*) FROM guidelines").fetchone()[0]
            if count == 0:
                self._seed_database(conn)

    def _seed_database(self, conn: sqlite3.Connection) -> None:
        seed = json.loads(self.seed_path.read_text(encoding="utf-8"))

        for g in seed["guidelines"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO guidelines (
                    guideline_id, icd10_prefix, biomarker_focus, title,
                    recommendation_summary, contraindications_json, citation
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g["guideline_id"],
                    g["icd10_prefix"],
                    g["biomarker_focus"],
                    g["title"],
                    g["recommendation_summary"],
                    json.dumps(g["contraindications"]),
                    g["citation"],
                ),
            )
            conn.execute(
                """
                INSERT INTO guidelines_fts (
                    guideline_id, icd10_prefix, biomarker_focus, title, recommendation_summary
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    g["guideline_id"],
                    g["icd10_prefix"],
                    g["biomarker_focus"],
                    g["title"],
                    g["recommendation_summary"],
                ),
            )

        for t in seed["trials"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO trials (
                    trial_id, title, phase, icd10_prefixes_json,
                    required_biomarkers_json, max_ecog, site_states_json,
                    inclusion_criteria_json, exclusion_criteria_json, protocol_citation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    t["trial_id"],
                    t["title"],
                    t["phase"],
                    json.dumps(t["icd10_prefixes"]),
                    json.dumps(t["required_biomarkers"]),
                    int(t["max_ecog"]),
                    json.dumps(t["site_states"]),
                    json.dumps(t["inclusion_criteria"]),
                    json.dumps(t["exclusion_criteria"]),
                    t["protocol_citation"],
                ),
            )

        for p in seed["payer_policies"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO payer_policies (
                    payer_id, payer_name, procedure_code, policy_id,
                    covered_icd10_prefixes_json, requires_prior_therapy,
                    required_documents_json, policy_citation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p["payer_id"],
                    p["payer_name"],
                    p["procedure_code"],
                    p["policy_id"],
                    json.dumps(p["covered_icd10_prefixes"]),
                    1 if p["requires_prior_therapy"] else 0,
                    json.dumps(p["required_documents"]),
                    p["policy_citation"],
                ),
            )

    def search_guidelines(
        self, query: str, icd10_prefix: str = ""
    ) -> list[ClinicalGuidelineRecord]:
        """Search synthetic guidelines using SQLite FTS5 with prefix filtering."""
        clean_tokens = [
            "".join(ch for ch in token if ch.isalnum() or ch == "_")
            for token in query.split()
        ]
        clean_tokens = [t for t in clean_tokens if t]

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if clean_tokens:
                fts_query = " OR ".join(f'"{t}"' for t in clean_tokens)
                rows = conn.execute(
                    """
                    SELECT g.*
                    FROM guidelines g
                    JOIN guidelines_fts f ON g.guideline_id = f.guideline_id
                    WHERE guidelines_fts MATCH ?
                    ORDER BY rank
                    LIMIT 5
                    """,
                    (fts_query,),
                ).fetchall()

            if not rows and icd10_prefix:
                prefix = icd10_prefix.split(".")[0].upper()
                rows = conn.execute(
                    "SELECT * FROM guidelines WHERE UPPER(icd10_prefix) = ? LIMIT 5",
                    (prefix,),
                ).fetchall()

        results: list[ClinicalGuidelineRecord] = []
        prefix_filter = icd10_prefix.split(".")[0].upper() if icd10_prefix else ""
        for row in rows:
            if prefix_filter and row["icd10_prefix"].upper() != prefix_filter:
                continue
            results.append(
                ClinicalGuidelineRecord(
                    guideline_id=row["guideline_id"],
                    icd10_prefix=row["icd10_prefix"],
                    biomarker_focus=row["biomarker_focus"],
                    title=row["title"],
                    recommendation_summary=row["recommendation_summary"],
                    contraindications=json.loads(row["contraindications_json"]),
                    citation=row["citation"],
                )
            )
        return results

    def search_trials(
        self,
        primary_icd10: str,
        biomarker: str,
        ecog_status: int,
        state_code: str,
    ) -> list[ClinicalTrialMatch]:
        """Match synthetic clinical trials against diagnosis, biomarker, ECOG, and state."""
        icd_prefix = primary_icd10.split(".")[0].upper()
        norm_biomarker = biomarker.strip().upper()
        norm_state = state_code.strip().upper()

        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM trials").fetchall()

        matches: list[ClinicalTrialMatch] = []
        for row in rows:
            prefixes = [p.upper() for p in json.loads(row["icd10_prefixes_json"])]
            if icd_prefix not in prefixes:
                continue

            req_biomarkers = [
                b.upper() for b in json.loads(row["required_biomarkers_json"])
            ]
            biomarker_match = norm_biomarker == "ANY" or norm_biomarker in req_biomarkers
            if not biomarker_match:
                continue

            site_states = [s.upper() for s in json.loads(row["site_states_json"])]
            inclusion_rationale = list(json.loads(row["inclusion_criteria_json"]))
            exclusion_flags = list(json.loads(row["exclusion_criteria_json"]))

            max_ecog = int(row["max_ecog"])
            if ecog_status > max_ecog:
                status = EligibilityStatus.INELIGIBLE
                exclusion_flags.insert(
                    0,
                    f"Patient ECOG {ecog_status} exceeds protocol maximum ECOG {max_ecog}.",
                )
            elif norm_state in site_states:
                status = EligibilityStatus.ELIGIBLE
                inclusion_rationale.append(
                    f"Active synthetic trial site available in {norm_state}."
                )
            else:
                status = EligibilityStatus.POTENTIALLY_ELIGIBLE
                exclusion_flags.insert(
                    0,
                    f"No local site in {norm_state}; nearest synthetic sites: {', '.join(site_states)}.",
                )

            matches.append(
                ClinicalTrialMatch(
                    trial_id=row["trial_id"],
                    title=row["title"],
                    phase=row["phase"],
                    status=status,
                    site_states=site_states,
                    inclusion_rationale=inclusion_rationale,
                    exclusion_flags=exclusion_flags,
                    protocol_citation=row["protocol_citation"],
                )
            )

        status_rank = {
            EligibilityStatus.ELIGIBLE: 0,
            EligibilityStatus.POTENTIALLY_ELIGIBLE: 1,
            EligibilityStatus.INELIGIBLE: 2,
        }
        matches.sort(key=lambda m: (status_rank.get(m.status, 9), m.trial_id))
        return matches

    def list_valid_trial_ids(self) -> list[str]:
        """Return all synthetic trial IDs stored in the database."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT trial_id FROM trials ORDER BY trial_id"
            ).fetchall()
        return [str(r["trial_id"]) for r in rows]

    def list_valid_payers(self) -> list[str]:
        """Return all valid synthetic payer IDs."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT payer_id FROM payer_policies ORDER BY payer_id"
            ).fetchall()
        return [str(r["payer_id"]) for r in rows]

    def list_valid_procedures_for_payer(self, payer_id: str) -> list[str]:
        """Return valid procedure codes for a given synthetic payer ID."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT procedure_code FROM payer_policies WHERE payer_id = ? ORDER BY procedure_code",
                (payer_id.upper(),),
            ).fetchall()
        return [str(r["procedure_code"]) for r in rows]

    def evaluate_payer_policy(
        self,
        payer_id: str,
        procedure_code: str,
        primary_icd10: str,
        prior_therapies: list[str],
    ) -> PayerPolicyDecision | None:
        """Evaluate synthetic payer prior-authorization policy rules."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM payer_policies
                WHERE payer_id = ? AND procedure_code = ?
                """,
                (payer_id.upper(), procedure_code.upper()),
            ).fetchone()
        if row is None:
            return None

        covered_prefixes = [
            p.upper() for p in json.loads(row["covered_icd10_prefixes_json"])
        ]
        icd_prefix = primary_icd10.split(".")[0].upper()
        requires_prior = bool(row["requires_prior_therapy"])
        step_satisfied = (not requires_prior) or len(prior_therapies) > 0
        required_docs = list(json.loads(row["required_documents_json"]))
        missing: list[str] = []

        if icd_prefix not in covered_prefixes:
            missing.append(
                f"ICD-10 prefix {icd_prefix} is not in covered prefixes {covered_prefixes}."
            )
            status = EligibilityStatus.INELIGIBLE
        elif not step_satisfied:
            missing.append(
                "Step-therapy requirement not met: at least one prior systemic therapy must be documented."
            )
            status = EligibilityStatus.REQUIRES_ADDITIONAL_DOCS
        else:
            status = EligibilityStatus.ELIGIBLE

        return PayerPolicyDecision(
            payer_id=row["payer_id"],
            payer_name=row["payer_name"],
            procedure_code=row["procedure_code"],
            policy_id=row["policy_id"],
            eligibility_status=status,
            step_therapy_satisfied=step_satisfied,
            required_documents=required_docs,
            missing_requirements=missing,
            policy_citation=row["policy_citation"],
        )

    def record_submission_audit(
        self,
        record_id: str,
        record_type: str,
        synthetic_patient_id: str,
        payload: dict[str, Any],
        created_at: str,
    ) -> None:
        """Persist an audit record of an approved synthetic submission or referral."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO submission_audit (
                    record_id, record_type, synthetic_patient_id, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    record_type,
                    synthetic_patient_id,
                    json.dumps(payload),
                    created_at,
                ),
            )

    def get_vertex_search_tool_if_configured(self) -> Any | None:
        """Return ADK VertexAiSearchTool when VERTEX_SEARCH_DATA_STORE_ID is set."""
        if not self.vertex_search_datastore_id:
            return None
        from google.adk.tools.vertex_ai_search_tool import VertexAiSearchTool

        return VertexAiSearchTool(data_store_id=self.vertex_search_datastore_id)


_STORE_SINGLETON: KnowledgeStore | None = None


def get_knowledge_store() -> KnowledgeStore:
    """Return process-wide persistent KnowledgeStore instance."""
    global _STORE_SINGLETON
    if _STORE_SINGLETON is None:
        _STORE_SINGLETON = KnowledgeStore()
    return _STORE_SINGLETON


def reset_knowledge_store(store: KnowledgeStore | None = None) -> None:
    """Reset or inject a KnowledgeStore (primarily for isolated tests)."""
    global _STORE_SINGLETON
    _STORE_SINGLETON = store
