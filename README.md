# DataGuardian AI

DataGuardian AI is a Python MVP for recovering a synthetic data pipeline. Groq is intended for reasoning, Hindsight for persistent experience, and Python for controlled execution. The system uses synthetic data only; it is not intended to connect to production databases or apply recovery actions without approval.

## Runtime status

The repository includes the synthetic pipeline, SQLite safety ledger, synchronous orchestrator, Groq planner, Hindsight adapter, and Streamlit dashboard. Provider calls are lazy and optional in code; memory-off runs do not call Hindsight. Automated tests use local data and fakes and do not verify live provider credentials or service availability. The original PRD and separate five-member handbook referenced by the project materials are not present in this checkout.

## Requirements

- Python 3.11 or newer
- Git
- Dependencies listed in `requirements.txt`

## Setup

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` only when configuring provider integrations, then fill in credentials locally. Never commit `.env` or share its secrets. The app can run with memory disabled and without provider credentials; the planner then uses its deterministic fallback.

## Smoke test

Run from the repository root:

```bash
python -m pytest tests/test_smoke.py -q
```

The test checks imports, model construction and validation, UTC timestamps, and optional environment configuration. It does not verify live provider credentials or service integrations.

## Run the dashboard

From the repository root, start Streamlit:

```bash
python -m streamlit run app.py
```

The dashboard opens in mock mode by default. Select **Live pipeline** to run the synthetic pipeline and its local recovery workflow. Live mode writes generated files and backups under `data/` and safety records to `data/dataguardian.db`; it never targets a production database. Review the exact plan before approving it.

## Shared contracts

`schemas.py` defines `Incident`, `PipelineResult`, `Action`, `Plan`, `ValidationResult`, `Outcome`, `MemoryRecord`, `DiagnosisResult`, and `RecoveryResult`, plus nested skipped-action and action-attempt records. Keep public synchronous function signatures aligned with section 4 of the guide. Changes to these shared contracts require team review before implementation proceeds.

## Orchestration

`agent/orchestrator.py` exposes the synchronous `run()`, `diagnose(incident, memory_enabled)`, `approve(plan_id, note)`, and `reject(plan_id, note)` functions. `run()` starts the pipeline and saves any detected incident. `diagnose()` recalls memories only when enabled, asks the planner for a plan, applies the tool policy, and saves an immutable plan snapshot. `approve()` checks that the saved input and memory mode are still current, claims the plan in SQLite, executes approved actions, reruns the pipeline once, and validates the result. `reject()` records the decision without running recovery actions.

Dashboard helpers in the same module include `set_memory_enabled()`, `pending_diagnosis(plan_id)`, `retry_retention(incident_id)`, `propose_rule(failure_type, memory_enabled)`, `accept_rule(rule_id)`, and `prevention_rules(status)`. Failed or partial recoveries trigger a new diagnosis and expose its plan ID in the recovery notices; the new plan must still be approved explicitly. Prevention proposals are stored locally after three incidents of a type and must be accepted by a person. Accepted rules are exposed for display/flagging only; they never apply fixes.

The `Orchestrator` class accepts pipeline, planner, validator, action, memory, input-version, and memory-mode dependencies in its constructor. Tests use fakes; the module-level functions lazily import the real pipeline and AI adapters when called. Hindsight recall and retention callbacks are not invoked when memory is disabled. Local safety records default to `data/dataguardian.db`; the input fingerprint covers regular files under `data/` and excludes SQLite database files.

The dashboard's live mode uses the real local pipeline and orchestrator. Provider adapters have mocked unit coverage; a passing test suite does not establish a successful live Groq or Hindsight request. `scripts/smoke_ai.py` is an opt-in provider check and requires local credentials.

SQLite atomically claims a pending plan before any action runs. A repeated approval returns the saved result and does not dispatch actions again. This is replay-safe at-most-once dispatch, not a transactional exactly-once guarantee: if the process stops after claiming a plan, it remains `executing` and is not automatically retried, because the local database cannot know whether an external file action already took effect. Resolve such an interrupted recovery manually before creating a new plan.

Run the backend tests from the repository root:

```bash
python -m pytest tests/test_orchestrator.py -q
python -m pytest -q
```

On macOS installations where the `python` command is unavailable, use `python3` in these commands.