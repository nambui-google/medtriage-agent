# MedTriage — Synthetic Clinical Trial Eligibility & Prior-Authorization Triage Agent

MedTriage is a production-patterned multi-agent system built with **`agents-cli`** and **Google ADK (Python)** targeting **Vertex AI Agent Engine (Agent Runtime)**. It assists oncology care coordinators in triaging **100% synthetic** patient profiles against synthetic clinical trial protocols and payer prior-authorization policies, auditing citations through an automated policy critic, and enforcing explicit Human-in-the-Loop (HITL) approval before any submission or referral executes.

> **Synthetic-Only Disclaimer:** All patient profiles (`PT-SYN-*`), clinical trials (`NCT-SYN-*`), clinical guidelines (`GL-SYN-*`), and payer policies (`PAYER-*`) in this repository are strictly synthetic for educational and architectural demonstration purposes. MedTriage does not provide medical advice or process real Protected Health Information (PHI).

---

## Architecture

```mermaid
flowchart TD
    User["Clinician Query<br/>(100% Synthetic Data)"] --> App

    subgraph App["ADK App + Runner (app/agent.py)"]
        direction TB
        Compact["EventsCompactionConfig<br/>(token_threshold=24000 + Flash summarizer + ContextCacheConfig)"]
        Resumable["ResumabilityConfig<br/>(is_resumable=True for durable HITL pause/resume)"]
        Safety["MedTriageSafetyPlugin (BasePlugin)<br/>on_user_message + before_run: Model Armor/injection block & PHI scrub<br/>after_model + after_tool: output moderation & PHI scrub"]
        Obs["MedTriageObservabilityPlugin (BasePlugin)<br/>Structured JSON logs (zero print) + OpenTelemetry spans<br/>before_tool: tool_intent | after_tool: tool_outcome + latency_ms"]
    end

    App --> Coord["medtriage_agent (Root Coordinator · Gemini Pro)<br/>PreloadMemoryTool + non-blocking async after_agent_callback"]

    Coord --> Intake["clinical_intake_agent (Gemini Flash)<br/>• parse_synthetic_patient_intake<br/>• lookup_clinical_guidelines"]
    Coord --> Seq

    subgraph Seq["eligibility_pipeline (SequentialAgent)"]
        direction LR
        Matcher["trial_matcher_agent (Gemini Pro)<br/>• search_synthetic_clinical_trials<br/>• check_payer_prior_auth_policy"]
        Critic["clinical_policy_critic_agent (Gemini Flash)<br/>Zero-tool self-eval guardrail (output_schema=CriticVerdict)"]
        Synth["clinician_summary_agent (Gemini Flash)<br/>Synthesizes clinician-facing Markdown + citations"]
        Matcher --> Critic --> Synth
    end

    Coord --> Action["submission_action_agent (Gemini Flash)<br/>• submit_prior_auth_packet [HITL ToolConfirmation]<br/>• enroll_synthetic_trial_referral [HITL ToolConfirmation]"]

    Intake -.-> Store["Persistent SQLite + FTS5 Knowledge & Session Store<br/>(Vertex AI Search & Agent Engine Sessions in Cloud)"]
    Matcher -.-> Store
    Coord -.-> Mem["Async Memory Consolidation<br/>PII-scrubbed asyncio.create_task -> Memory Bank / SQLite"]
    Safety -.-> Sec["GCP Secret Manager + Cloud DLP + Model Armor"]
    Obs -.-> Trace["Cloud Trace / OpenTelemetry + Structured JSON Logs"]
```

---

## 95-Point AgentOps Rubric Evidence Map

| # | Category | Criterion | Concrete Code Evidence (File & Symbol) |
| :- | :--- | :--- | :--- |
| 1 | **1. Tool & Interface Design** | Comprehensive Tool Docstrings | `app/tools/intake_tools.py`, `app/tools/eligibility_tools.py`, `app/tools/submission_tools.py` — Google-style docstrings with Purpose, Args, Returns, and Error Behavior on all 6 tools |
| 2 | | Descriptive Naming | `parse_synthetic_patient_intake`, `lookup_clinical_guidelines`, `search_synthetic_clinical_trials`, `check_payer_prior_auth_policy`, `submit_prior_auth_packet`, `enroll_synthetic_trial_referral` |
| 3 | | Explicit JSON Schemas | `app/schemas/clinical.py` (`PatientIntakeInput`, `PatientIntakeRecord`, `ClinicalGuidelineRecord`, `ClinicalTrialMatch`, `PayerPolicyDecision`, `PriorAuthSubmissionInput`, `TrialEnrollmentInput`, `CriticVerdict` with `extra="forbid"`) + `output_schema=CriticVerdict` on `clinical_policy_critic_agent` |
| 4 | | Guided Error Handling | `app/schemas/errors.py` (`ToolErrorResponse`, `ErrorCode`) + `app/tools/helpers.py` (`make_tool_error`, `format_validation_error`) returning `recovery_instructions`, `suggested_next_tool`, `valid_options`, and `missing_fields` |
| 5 | **2. Context & Memory** | Robust System Instructions | `app/prompts/constitutions.py` — 6-part Constitution per agent (`COORDINATOR_CONSTITUTION`, `CLINICAL_INTAKE_CONSTITUTION`, `TRIAL_MATCHER_CONSTITUTION`, `CLINICAL_POLICY_CRITIC_CONSTITUTION`, `CLINICIAN_SUMMARY_CONSTITUTION`, `SUBMISSION_ACTION_CONSTITUTION`) |
| 6 | | History Compaction | `app/agent.py` — `EventsCompactionConfig(token_threshold=24000, event_retention_size=6, summarizer=LlmEventSummarizer(llm=...))` + `ContextCacheConfig` on `App` |
| 7 | | Persistent Session State | `app/storage/session_factory.py` (`create_session_service` -> `VertexAiSessionService` / SQLite `DatabaseSessionService`) + `app/storage/knowledge_store.py` (SQLite + FTS5 + `VertexAiSearchTool` adapter) |
| 8 | | Async Memory Operations | `app/memory/async_memory.py` (`AsyncMemoryConsolidator`, `schedule_async_memory_consolidation` via `asyncio.create_task` + PII scrubbing -> `add_session_to_memory()`) + `PreloadMemoryTool()` in `app/agents/coordinator.py` |
| 9 | **3. Orchestration & Logic** | Multi-Agent Patterns | `app/agents/coordinator.py` (`medtriage_agent`), `app/agents/intake_agent.py` (`clinical_intake_agent`), `app/agents/eligibility_pipeline.py` (`SequentialAgent`: `trial_matcher_agent` -> `clinical_policy_critic_agent` -> `clinician_summary_agent`), `app/agents/submission_agent.py` (`submission_action_agent`) |
| 10 | | Strategic Model Routing | `app/config/models.py` (`ModelRouterConfig`, `ModelTier`) routing Gemini Flash (`gemini-3.8-flash`) for intake/critic/compaction/submission vs. Gemini Pro (`gemini-3.1-pro-preview`) for coordination and clinical eligibility synthesis |
| 11 | | Guardrails & Policy Plugins | `app/plugins/safety_plugin.py` (`MedTriageSafetyPlugin(BasePlugin)` with session-poisoning defense + `app/security/model_armor.py` `ModelArmorAdapter`) + `clinical_policy_critic_agent` |
| 12 | | Human-in-the-Loop Hooks | `app/agent.py` (`ResumabilityConfig(is_resumable=True)`) + `app/tools/submission_tools.py` (`FunctionTool` validate-first + `tool_context.request_confirmation(...)` with explicit human-readable packet summary) |
| 13 | **4. Observability & Tracing** | Structured JSON Logging | `app/observability/logging.py` (`StructuredJsonFormatter`, `emit_structured_event`) emitting Cloud Logging-compatible JSON with trace correlation; zero `print()` in `app/` |
| 14 | | Intent vs. Outcome Capture | `app/plugins/observability_plugin.py` (`MedTriageObservabilityPlugin.before_tool_callback` -> `tool_intent`; `after_tool_callback` -> `tool_outcome` + `latency_ms` + `error_code`) |
| 15 | | Distributed Tracing | `app/observability/tracing.py` (`configure_tracing`, `CloudTraceSpanExporter`, linked spans `medtriage.agent.*` and `medtriage.tool.*`) + GEAP OTEL env vars in `deployment/terraform/single-project/service.tf` |
| 16 | | PII Redaction | `app/security/pii_redactor.py` (`PIIRedactor` combining Google Cloud DLP `deidentify_content` + deterministic regexes for SSN, MRN, DOB, phone, email, address, name) invoked before all logs and memory writes |
| 17 | **5. Infrastructure & CI/CD** | Automated Evaluation Suites | `tests/eval/eval_config.yaml`, `tests/eval/datasets/medtriage_golden.json`, `tests/unit/test_*.py`, and `.github/workflows/ci.yml` + `.github/workflows/pr_checks.yaml` |
| 18 | | Infrastructure as Code | `deployment/terraform/single-project/` (`apis.tf`, `iam.tf`, `security.tf`, `service.tf`, `telemetry.tf`) provisioning Agent Runtime, least-privilege SA, Secret Manager, DLP, Model Armor, and Cloud Trace |
| 19 | | Secure Secret Management | `app/security/secrets.py` (`SecretProvider` via `google-cloud-secret-manager` with env-var fallback & caching) + `.env.example` only (zero committed secrets) |

---

## Quick Start (`agents-cli` Lifecycle)

### 1. Install Dependencies
```bash
uv sync --all-extras
cp .env.example .env
# Edit .env with your GCP project ID or export GEMINI_API_KEY
```

### 2. Run Lint & Deterministic Unit Tests (Offline, Credential-Free)
```bash
uv run ruff check .
uv run pytest tests/unit -v
```

### 3. Local Smoke Test & Interactive Playground
```bash
agents-cli run "Evaluate synthetic patient PT-SYN-001 (age 58, C34.90 NSCLC, EGFR_EX19DEL, prior Carboplatin, ECOG 1, CA) for trials and PAYER-ACME prior-auth J9299."
agents-cli playground
```

### 4. Run Automated Behavioral Evaluation
```bash
agents-cli eval run \
  --dataset tests/eval/datasets/medtriage_golden.json \
  --config tests/eval/eval_config.yaml
```

### 5. Provision Infrastructure & Deploy to Vertex AI Agent Engine
```bash
agents-cli infra single-project
agents-cli deploy
```

> **Model Armor Floor Settings:** When enabling Model Armor on your GCP project, configure Prompt Injection & Jailbreak detection at **Block High** (rather than Medium) to avoid false positives on short greetings.

---

## Repository Layout

```text
medtriage-agent/
├── .agents-cli-spec.md
├── .env.example
├── .github/workflows/                 # ci.yml, pr_checks.yaml, staging.yaml, deploy-to-prod.yaml
├── Dockerfile
├── pyproject.toml
├── app/
│   ├── agent.py                       # App(name="app", ...) + compaction, cache, resumability, plugins
│   ├── fast_api_app.py                # FastAPI + built-in A2A server wiring
│   ├── agents/                        # coordinator, intake, sequential eligibility pipeline, submission
│   ├── config/                        # Pydantic settings + Flash/Pro ModelRouterConfig
│   ├── memory/                        # Non-blocking async PII-scrubbed memory consolidation
│   ├── observability/                 # Structured JSON logging + OpenTelemetry Cloud Trace
│   ├── plugins/                       # MedTriageSafetyPlugin + MedTriageObservabilityPlugin
│   ├── prompts/                       # 6-part Constitution system instructions
│   ├── schemas/                       # Strict Pydantic clinical schemas + guided ToolErrorResponse
│   ├── security/                      # PIIRedactor (DLP+regex), ModelArmorAdapter, SecretProvider
│   ├── storage/                       # Persistent SQLite+FTS5 store, seed_data.json, session factory
│   └── tools/                         # 6 clinical tools with docstrings, guided errors, and HITL gates
├── deployment/terraform/              # Agent Runtime IaC + least-privilege SA, Secret Manager, OTEL
└── tests/
    ├── unit/                          # Deterministic pytest suite (schemas, PII, plugins, HITL, store)
    └── eval/                          # agents-cli eval_config.yaml + medtriage_golden.json
```
