# DataGuardian AI

DataGuardian AI is a Python MVP for recovering a synthetic data pipeline. Groq is intended for reasoning, Hindsight for persistent experience, and Python for controlled execution. The system uses synthetic data only; it is not intended to connect to production databases or apply recovery actions without approval.

## Foundation status

The shared Pydantic models in `schemas.py` represent the interface fields and function-facing data described in `docs/PROJECT_GUIDE.md`, section 4. That guide calls the contract proposed, and the linked five-member handbook and original PRD were not present in this checkout. Have all members review and freeze these interfaces before feature work; do not treat team approval as completed by this foundation commit.

The foundation deliberately includes no Groq, Hindsight, Band, or other provider SDK calls. Verify provider documentation and approved versions before adding those dependencies or relying on SDK methods.

## Requirements

- Python 3.11 or newer
- Git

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

The example environment file is a reference. Copy it to `.env` only when provider integrations are being configured, then fill in credentials locally. Never commit `.env` or share its secrets.

## Smoke test

Run from the repository root:

```bash
python -m pytest tests/test_smoke.py -q
```

The test checks imports, model construction and validation, UTC timestamps, and optional environment configuration. A passing result means the foundation works; it does not verify live provider credentials or integrations.

## Shared contracts

`schemas.py` defines `Incident`, `PipelineResult`, `Action`, `Plan`, `ValidationResult`, `Outcome`, `MemoryRecord`, `DiagnosisResult`, and `RecoveryResult`, plus nested skipped-action and action-attempt records. Keep public synchronous function signatures aligned with section 4 of the guide. Changes to these shared contracts require team review before implementation proceeds.

## Orchestration

`agent/orchestrator.py` exposes the synchronous `run()`, `diagnose(incident, memory_enabled)`, `approve(plan_id, note)`, and `reject(plan_id, note)` functions. `run()` starts the pipeline and saves any detected incident. `diagnose()` recalls memories only when enabled, asks the planner for a plan, applies the tool policy, and saves an immutable plan snapshot. `approve()` checks that the saved input and memory mode are still current, claims the plan in SQLite, executes approved actions, reruns the pipeline once, and validates the result. `reject()` records the decision without running recovery actions.

Dashboard helpers in the same module include `set_memory_enabled()`, `pending_diagnosis(plan_id)`, `retry_retention(incident_id)`, `propose_rule(failure_type, memory_enabled)`, `accept_rule(rule_id)`, and `prevention_rules(status)`. Failed or partial recoveries trigger a new diagnosis and expose its plan ID in the recovery notices; the new plan must still be approved explicitly. Prevention proposals are stored locally after three incidents of a type and must be accepted by a person. Accepted rules are exposed for display/flagging only; they never apply fixes.

The `Orchestrator` class accepts pipeline, planner, validator, action, memory, input-version, and memory-mode dependencies in its constructor. Tests use fakes; the module-level functions lazily import the real pipeline and AI adapters when called. Hindsight recall and retention callbacks are not invoked when memory is disabled. Local safety records default to `data/dataguardian.db`; the input fingerprint covers regular files under `data/` and excludes SQLite database files.

In this checkout, the other member branches contain only the shared guide; `pipeline/` and `ai/` have package markers but no service implementations. The default adapters use only the documented function names and imports, and missing pipeline/planner services produce a structured pipeline failure or a no-action manual-intervention plan. Live integration cannot be verified until the owning members merge those modules. Missing Hindsight operations surface as notices or an unavailable proposal; no SDK methods are fabricated here.

SQLite atomically claims a pending plan before any action runs. A repeated approval returns the saved result and does not dispatch actions again. This is replay-safe at-most-once dispatch, not a transactional exactly-once guarantee: if the process stops after claiming a plan, it remains `executing` and is not automatically retried, because the local database cannot know whether an external file action already took effect. Resolve such an interrupted recovery manually before creating a new plan.

Run the backend tests from the repository root:

```bash
python -m pytest tests/test_orchestrator.py -q
python -m pytest -q
```

On macOS installations where the `python` command is unavailable, use `python3` in these commands.