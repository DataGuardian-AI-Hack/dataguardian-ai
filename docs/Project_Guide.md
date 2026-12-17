[Project_Guide.md](https://github.com/user-attachments/files/36476725/Project_Guide.md)
# DataGuardian AI — Five-member development handbook
Version 2.0 | Hack with Hyderabad 4.0 | Proposed implementation contract

## 1. Product requirements
Based on the supplied DataGuardian AI PRD dated 16 December 2026. Build a self-learning data pipeline recovery agent, not a new LLM. Groq provides reasoning; Hindsight provides persistent experience; Python controls execution. Use synthetic data only. No production databases, automatic recovery, authentication or React in the MVP.

Pipeline: extract_orders → validate_schema → transform_orders → load_warehouse → refresh_dashboard. Generate 5,000 orders with order_id, cust_id, product, quantity, unit_price, order_date, region. Support rename_column (cust_id becomes customer_id), duplicates and reset. Report structured errors and stage statuses. Back up files before changes.

Workflow: detect → recall → plan → policy → approve → act → rerun → validate → retain. Hindsight ON: two recall queries (error/type and fixes/outcomes), deduplicate, retain incident and fix attempts, reflect after three incidents of a type. OFF: zero Hindsight calls, including initialization; SQLite safety ledger stays active. Never invent recalled incidents. LLM returns strict JSON; retry up to three times with backoff, then deterministic fallback. Block unknown tools, unsafe arguments and previously failed tools for the same failure type. Require explicit approval for the exact plan and input version. Reject records an event without execution. Quarantine duplicates rather than deleting them. All file operations stay under data/. Validate row count within 5% of expected, zero duplicate order IDs, zero null customer IDs and matching types. Check quarantine + kept equals original. Record WORKED/FAILED/PARTIAL, elapsed recovery time and approver note. Replan after failure/partial, excluding failed actions; stop for manual intervention if none remain. Accepted prevention rules flag likely renames before processing; never auto-apply fixes.


## 2. Ownership and stack
Python 3.11 proposed, Pandas, Streamlit, Groq, Hindsight, SQLite, Pydantic, pytest. Verify SDK compatibility first.
- Member 1: Leader & agent architect; branch `feature/agent-core`; owns agent/orchestrator.py, app.py, shared foundation.
- Member 2: AI & memory; branch `feature/ai-memory`; owns ai/llm_client.py, ai/hindsight_client.py, ai/planner.py.
- Member 3: Data pipeline; branch `feature/pipeline`; owns pipeline/generate_data.py, pipeline/pipeline.py, pipeline/failure_injector.py, pipeline/recovery_tools.py, pipeline/validator.py.
- Member 4: Safety, database & QA; branch `feature/safety-database`; owns database/db.py, database/ledger.py, agent/policy.py, agent/prevention.py.
- Member 5: Dashboard & Band; branch `feature/dashboard`; owns ui/dashboard.py, integrations/band_adapter.py.

## 3. Repository and shared contracts
 (proposed; freeze before branching)
Use Pydantic models in schemas.py. Incident: id, timestamp, failure_type, failed_step, error, input_version. PipelineResult: success, stages (mapping step to status), incident (optional). Action: tool, args, reason. Plan: root_cause, confidence (0–1), actions, skipped (action/reason), cited_incidents (IDs). ValidationResult: passed, row_count, duplicate_count, null_customer_count, types_ok, details. Outcome: incident_id, status, seconds_to_recover, approver_note, attempted_actions with per-action outcomes. MemoryRecord: incident_id, failure_type, text, outcome. DiagnosisResult: plan, recalled_records, notices, plan_id. RecoveryResult: outcome, validation, notices. Use UTC timestamps and unique IDs. No arbitrary paths in tool arguments.

Public functions (all synchronous for MVP):
- pipeline.generate_data.generate_orders() -> None
- pipeline.failure_injector.inject(kind: str) -> None
- pipeline.pipeline.run_pipeline() -> PipelineResult
- pipeline.recovery_tools.apply_action(action: Action) -> None (only called by approved orchestrator)
- pipeline.validator.validate() -> ValidationResult
- ai.hindsight_client.recall(incident: Incident) -> list[MemoryRecord]; retain(outcome: Outcome, incident: Incident, plan: Plan) -> None; reflect(failure_type: str) -> str. Adapter handles create_bank and retain_batch internally; lazy initialization only when enabled.
- ai.planner.make_plan(incident: Incident, memories: list[MemoryRecord]) -> Plan
- agent.orchestrator.run() -> PipelineResult; diagnose(incident: Incident, memory_enabled: bool) -> DiagnosisResult; approve(plan_id: str, note: str) -> RecoveryResult; reject(plan_id: str, note: str) -> None; propose_rule(failure_type: str, memory_enabled: bool) -> str | None; accept_rule(rule_id: str) -> None.
- ui.dashboard.render() -> None; app.py calls render().

Allowed actions: remap_columns with args {"mapping":{"customer_id":"cust_id"}}; quarantine_duplicates with args {}; rerun_pipeline with args {}. Rerun is handled by orchestrator exactly once. Reject unknown tools; validate arguments and block failed tools using SQLite. Bind approval to immutable plan ID and input hash; invalidate on reset, new injection or memory mode change. Do not reuse approvals. Store incident, fix ledger, approval events and accepted rules. Persist outcome locally even if Hindsight fails; show a notice and allow explicit retention retry without duplicate records. Memory OFF must not invoke reflect or retention retry.


Member 4 additionally exposes database.db.initialize(), database.ledger.record_incident(incident), record_outcome(outcome), record_approval(plan_id, decision, note), failed_tools(failure_type) -> set[str], count_incidents(failure_type) -> int; agent.policy.filter_plan(incident, plan, failed_tools) -> Plan (raise on unsafe tools/args); agent.prevention.propose(failure_type, count, memory_enabled, reflect_callback) -> str | None. Leader owns shared schema revisions. Agree on rule IDs, persistence, error types and dependency injection before coding. UI calls orchestrator only; pipeline tools are not exposed to LLM directly. Add scripts/ for smoke checks, tests/ for each owner.

## 4. Team leader setup (before parallel work)
Organization and invitations already completed. Create private dataguardian-ai repository with README and Python gitignore if not already created. Give all members Write access. Clone using actual organization slug. Copy this handbook to docs/PROJECT_GUIDE.md and original PRD to docs/PRD.docx. Upload the original only if authorized to share it. Keep repo private until submission rules are verified.
```bash
git clone https://github.com/YOUR-ORG/dataguardian-ai.git
cd dataguardian-ai
git switch -c develop
```
If develop exists use `git switch develop` instead. Leader runs foundation prompt below, creates files, then:
```bash
git add docs/ schemas.py config.py requirements.txt .env.example .gitignore README.md agent/ ai/ pipeline/ database/ ui/ integrations/ tests/
git diff --cached
git commit -m "Freeze shared development contract"
git push -u origin develop
```
Stage only existing paths; never stage secrets. Verify the remote files and share the commit hash (`git rev-parse HEAD`). Protect main and develop with PR reviews if supported; otherwise enforce manually. Each member creates a ChatGPT Project or dedicated chat, uploads PRD, this handbook, latest schemas.py and config.py. Upload updated files when contracts change. Do not upload .env, keys or real customer data.

## 5. Common local setup (all members)
Install Git, VS Code and compatible Python. Check `git --version` and `python --version` (macOS may require python3 before activation). Each member clones after foundation is pushed, or uses their existing clone.
```bash
git clone https://github.com/YOUR-ORG/dataguardian-ai.git
cd dataguardian-ai
git fetch origin
git switch develop
git pull --ff-only origin develop
python -m venv .venv
```
Windows PowerShell: `.venv\Scripts\Activate.ps1`; macOS/Linux: `source .venv/bin/activate`. If activation is blocked use the virtual environment's Python executable directly. Then `python -m pip install -r requirements.txt`. Copy .env.example to .env locally; use separate Hindsight test banks. Never share credentials. Ignore data/, .env, .venv/, caches and database files. Dependencies verified by Member 2/5 are added via leader-approved PR.

## 6. Individual implementation playbooks
Use each prompt in sequence in your own ChatGPT project. Save generated files in VS Code, run the commands, and send actual output back before proceeding. Prompts are instructions for generating code, not evidence that code exists.

### Member 1 — Leader & agent architect
Owned files: agent/orchestrator.py, app.py, shared foundation.

After the shared foundation is pushed (leader uses existing clone):
```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/agent-core
git push -u origin feature/agent-core
```

#### Prompt 1.1 — Foundation
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 1, Leader & agent architect. Create schemas.py, config.py, requirements.txt, .env.example, .gitignore, README, package __init__.py files and smoke test. Freeze interfaces with all members before branching. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

Run this foundation prompt on develop BEFORE creating the feature branch. Run `python -m pytest tests/test_smoke.py -q` after generating that test.

#### Prompt 1.2 — Orchestration
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 1, Leader & agent architect. Implement run and diagnose, dependency injection, immutable pending plan IDs and input hashes, approval/rejection, exactly-once execution, rerun and validation, local persistence and conditional Hindsight retention. Use fake dependencies first. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 1.3 — Integration
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 1, Leader & agent architect. Connect real pipeline, planner, memory and safety services; handle exceptions, stale approvals, partial recovery and retention retry. Expose UI-facing functions and prevention delegation. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 1.4 — Testing
> Review my attached implementation and shared contracts. Generate tests in tests/test_agent.py using temporary directories and mocked external APIs where appropriate. Cover: Reject and stale approval execute nothing; duplicate approval cannot execute twice; memory OFF has zero calls; API failure leaves local outcome; no recovery without approval. Give exact commands, fixtures and expected assertions. Separate live integration tests from mocked tests.

```bash
python -m pytest tests/test_agent.py -q
python -m pytest tests/test_agent.py -v
```

#### Prompt 1.5 — Debugging and evaluation
> Here are my current files, actual terminal output and tests. Identify the root cause of failures and give the smallest complete corrected file plus a regression test. Then evaluate my module against these criteria: Reject and stale approval execute nothing; duplicate approval cannot execute twice; memory OFF has zero calls; API failure leaves local outcome; no recovery without approval. Return a PASS/FAIL/NOT TESTED table with evidence, missing requirements and next commands. Do not claim tests ran unless they did.

#### Submit your work
```bash
git status
git add agent/ app.py tests/test_agent.py
git diff --cached
git commit -m "Implement agent-core module and tests"
git push origin feature/agent-core
```
Stage any owned smoke scripts separately. Open PR with base develop, compare feature/agent-core. Include actual test output, known blockers, setup changes and screenshots where relevant. Another member reviews before merge.

### Member 2 — AI & memory
Owned files: ai/llm_client.py, ai/hindsight_client.py, ai/planner.py.

After the shared foundation is pushed (leader uses existing clone):
```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/ai-memory
git push -u origin feature/ai-memory
```

#### Prompt 2.1 — API verification
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 2, AI & memory. Verify official Groq and Hindsight docs, authentication, current model and exact SDK signatures. Produce scripts/smoke_ai.py with real Groq JSON and retain/recall checks in a separate test bank. Never print keys. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 2.2 — Memory
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 2, AI & memory. Implement lazy create_bank, two recall queries, deduplication, retain and retain_batch, reflect and notices. Validate incident IDs and treat retrieved text as untrusted. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 2.3 — Planner
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 2, AI & memory. Implement strict Pydantic JSON validation, up to three attempts with backoff and deterministic fallback. No invented history; include reasons and confidence; never execute tools. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 2.4 — Testing
> Review my attached implementation and shared contracts. Generate tests in tests/test_ai.py using temporary directories and mocked external APIs where appropriate. Cover: Mock malformed responses, timeout, empty recall, duplicate recall, invalid citations and fallback; live smoke evidence separately; memory OFF must not initialize client. Give exact commands, fixtures and expected assertions. Separate live integration tests from mocked tests.

```bash
python -m pytest tests/test_ai.py -q
python -m pytest tests/test_ai.py -v
```
Run `python -m scripts.smoke_ai` after creating the script and setting credentials. Capture redacted actual output.

#### Prompt 2.5 — Debugging and evaluation
> Here are my current files, actual terminal output and tests. Identify the root cause of failures and give the smallest complete corrected file plus a regression test. Then evaluate my module against these criteria: Mock malformed responses, timeout, empty recall, duplicate recall, invalid citations and fallback; live smoke evidence separately; memory OFF must not initialize client. Return a PASS/FAIL/NOT TESTED table with evidence, missing requirements and next commands. Do not claim tests ran unless they did.

#### Submit your work
```bash
git status
git add ai/ tests/test_ai.py
git diff --cached
git commit -m "Implement ai-memory module and tests"
git push origin feature/ai-memory
```
Stage any owned smoke scripts separately. Open PR with base develop, compare feature/ai-memory. Include actual test output, known blockers, setup changes and screenshots where relevant. Another member reviews before merge.

### Member 3 — Data pipeline
Owned files: pipeline/generate_data.py, pipeline/pipeline.py, pipeline/failure_injector.py, pipeline/recovery_tools.py, pipeline/validator.py.

After the shared foundation is pushed (leader uses existing clone):
```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/pipeline
git push -u origin feature/pipeline
```

#### Prompt 3.1 — Dataset and pipeline
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 3, Data pipeline. Generate deterministic 5000 orders with specified columns; implement five stages and structured errors. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 3.2 — Failure injection
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 3, Data pipeline. Implement CLI rename_column, duplicates and reset, timestamped backups, structured errors naming both columns or duplicate count. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 3.3 — Recovery and validation
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 3, Data pipeline. Implement safe remap, quarantine and validation, using atomic writes and project-contained paths. Never delete records. Rerun handled by orchestrator. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 3.4 — Testing
> Review my attached implementation and shared contracts. Generate tests in tests/test_pipeline.py using temporary directories and mocked external APIs where appropriate. Cover: Clean run passes; both failures detected; backups exist; remap restores schema; kept plus quarantine equals input; row count within 5%, zero duplicates/null customer IDs and correct types; path escape rejected. Give exact commands, fixtures and expected assertions. Separate live integration tests from mocked tests.

```bash
python -m pytest tests/test_pipeline.py -q
python -m pytest tests/test_pipeline.py -v
```
Ask the pipeline prompt to implement module CLIs, then run `python -m pipeline.generate_data`, `python -m pipeline.pipeline`, `python -m pipeline.failure_injector rename_column`, `python -m pipeline.pipeline`, and `python -m pipeline.failure_injector reset`. Repeat with duplicates. Use test data only.

#### Prompt 3.5 — Debugging and evaluation
> Here are my current files, actual terminal output and tests. Identify the root cause of failures and give the smallest complete corrected file plus a regression test. Then evaluate my module against these criteria: Clean run passes; both failures detected; backups exist; remap restores schema; kept plus quarantine equals input; row count within 5%, zero duplicates/null customer IDs and correct types; path escape rejected. Return a PASS/FAIL/NOT TESTED table with evidence, missing requirements and next commands. Do not claim tests ran unless they did.

#### Submit your work
```bash
git status
git add pipeline/ tests/test_pipeline.py
git diff --cached
git commit -m "Implement pipeline module and tests"
git push origin feature/pipeline
```
Stage any owned smoke scripts separately. Open PR with base develop, compare feature/pipeline. Include actual test output, known blockers, setup changes and screenshots where relevant. Another member reviews before merge.

### Member 4 — Safety, database & QA
Owned files: database/db.py, database/ledger.py, agent/policy.py, agent/prevention.py.

After the shared foundation is pushed (leader uses existing clone):
```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/safety-database
git push -u origin feature/safety-database
```

#### Prompt 4.1 — Database
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 4, Safety, database & QA. Implement SQLite schema and parameterized queries for incidents, attempts, approval events and prevention rules; transaction-safe unique IDs and outcome recording. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 4.2 — Policy
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 4, Safety, database & QA. Implement strict allowlist and exact arguments, failed-tool filter by failure type, reject unsafe plans, return skipped reasons; recheck before execution. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 4.3 — Prevention and QA
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 4, Safety, database & QA. Count distinct incidents, request reflect through injected callback only when memory enabled and threshold reached, validate proposed rule, persist accept/dismiss and expose accepted rules to pipeline. Create cross-module acceptance test plan. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 4.4 — Testing
> Review my attached implementation and shared contracts. Generate tests in tests/test_safety.py using temporary directories and mocked external APIs where appropriate. Cover: Unknown tools rejected; failed tool filtered for same type only; no SQL injection; duplicate outcome idempotent; rule threshold three; no reflect when OFF; accepted rules flag likely renames without applying fixes. Give exact commands, fixtures and expected assertions. Separate live integration tests from mocked tests.

```bash
python -m pytest tests/test_safety.py -q
python -m pytest tests/test_safety.py -v
```

#### Prompt 4.5 — Debugging and evaluation
> Here are my current files, actual terminal output and tests. Identify the root cause of failures and give the smallest complete corrected file plus a regression test. Then evaluate my module against these criteria: Unknown tools rejected; failed tool filtered for same type only; no SQL injection; duplicate outcome idempotent; rule threshold three; no reflect when OFF; accepted rules flag likely renames without applying fixes. Return a PASS/FAIL/NOT TESTED table with evidence, missing requirements and next commands. Do not claim tests ran unless they did.

#### Submit your work
```bash
git status
git add database/ agent/policy.py agent/prevention.py tests/test_safety.py
git diff --cached
git commit -m "Implement safety-database module and tests"
git push origin feature/safety-database
```
Stage any owned smoke scripts separately. Open PR with base develop, compare feature/safety-database. Include actual test output, known blockers, setup changes and screenshots where relevant. Another member reviews before merge.

### Member 5 — Dashboard & Band
Owned files: ui/dashboard.py, integrations/band_adapter.py.

After the shared foundation is pushed (leader uses existing clone):
```bash
git switch develop
git pull --ff-only origin develop
git switch -c feature/dashboard
git push -u origin feature/dashboard
```

#### Prompt 5.1 — Band verification
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 5, Dashboard & Band. Read official Band Desktop and organizer instructions; document required setup and actual integration mechanism. Build minimal verified smoke demo; if unavailable report blocker, do not invent API. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 5.2 — Dashboard
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 5, Dashboard & Band. Build dark teal Streamlit UI with five stages, failure controls, memory toggle, incident cards, plan, skipped actions, approval/rejection, validation, recovery chart and rule controls. Use clearly labeled mock data initially. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 5.3 — Live integration
> Act as a senior Python developer for DataGuardian AI. Read the attached original PRD, five-member handbook and current shared contracts. I am Member 5, Dashboard & Band. Connect real orchestrator, invalidate pending approval on input/mode change, handle session reruns, notices and Band integration. Display only actual measured metrics. Follow the frozen signatures. Generate complete files with exact paths, beginner-friendly explanations, runnable commands and tests. Do not modify other owners’ files or invent SDK methods. Stop after this milestone and wait for my actual output.

#### Prompt 5.4 — Testing
> Review my attached implementation and shared contracts. Generate tests in tests/test_ui.py using temporary directories and mocked external APIs where appropriate. Cover: UI shows errors, memory states and validation; reject never executes; repeated clicks do not execute twice; no fake metrics; demonstrate actual Band usage with evidence. Give exact commands, fixtures and expected assertions. Separate live integration tests from mocked tests.

```bash
python -m pytest tests/test_ui.py -q
python -m pytest tests/test_ui.py -v
```
Run `python -m streamlit run app.py` after app.py is wired; use localhost:8501. Run verified Band smoke steps from official instructions.

#### Prompt 5.5 — Debugging and evaluation
> Here are my current files, actual terminal output and tests. Identify the root cause of failures and give the smallest complete corrected file plus a regression test. Then evaluate my module against these criteria: UI shows errors, memory states and validation; reject never executes; repeated clicks do not execute twice; no fake metrics; demonstrate actual Band usage with evidence. Return a PASS/FAIL/NOT TESTED table with evidence, missing requirements and next commands. Do not claim tests ran unless they did.

#### Submit your work
```bash
git status
git add ui/ integrations/ tests/test_ui.py
git diff --cached
git commit -m "Implement dashboard module and tests"
git push origin feature/dashboard
```
Stage any owned smoke scripts separately. Open PR with base develop, compare feature/dashboard. Include actual test output, known blockers, setup changes and screenshots where relevant. Another member reviews before merge.

## 7. Integration and review
Merge pipeline and AI first, then safety/database, then agent, then dashboard. Resolve shared contract changes before merging. On each feature branch use `git fetch origin` and `git merge origin/develop` to incorporate reviewed changes; resolve conflicts with file owners. Do not force push. After each merge run `git switch develop`, `git pull --ff-only origin develop`, `python -m pip install -r requirements.txt`, `python -m pytest -q`. Start with `python -m streamlit run app.py` after UI is merged.

### Review prompt (all reviewers)
> Review this PR against the attached PRD and frozen contracts. Inspect changed files and actual test logs. Identify blocking correctness, security, integration and requirement gaps. Check no credentials, unsafe paths, arbitrary execution or fake metrics. Return APPROVE or REQUEST CHANGES with evidence and exact regression tests. Mark untested claims NOT TESTED.

### Final integration prompt (leader)
> Read the latest repository snapshot and PRD. Check all imports, dependency versions, contracts and end-to-end flow. Generate an integration test suite for clean run, rename, duplicates, rejection, stale and repeated approval, failed-tool filtering, memory OFF, API outage, fallback, retention and prevention. Provide only necessary fixes and commands. Report actual results separately from expected results. Do not replace real Hindsight or Band with mocks in the final demo.

## 8. Acceptance and evaluation matrix
| Check | Owner | Pass evidence |
|---|---|---|
| AC1 clean run | 3 | Five stages pass |
| AC2 rename | 3 | Error names cust_id and customer_id |
| AC3 blocked tool | 4 | Policy rejects |
| AC4 failed fix | 4 | Removed and skipped reason |
| AC5 memory OFF | 1/2 | Zero SDK calls including initialization |
| AC6 approved rename | 1/3 | Validation passes |
| AC7 duplicates | 3 | Kept + quarantine = original |
| AC8 malformed JSON | 2 | Three attempts then fallback |
| Approval and backups | 1/3/4 | No unapproved change, stale plan blocked |
| Real memory | 2 | Actual retain, recall and reflect evidence |
| Prevention | 4/1 | Third incident proposes rule; acceptance flags rename |
| Band | 5 | Verified organizer-required usage |
| UI | 5 | Actual backend data, clear errors and controls |

Measure recovery from failure detection to validated outcome and separately approve-to-validation (PRD target under 10 seconds). Compare same dataset and failure in ON/OFF modes, record human wait and API latency, use multiple trials if time permits. Record trial ID, mode, failure type, recalled IDs, proposed fix, outcome, elapsed seconds and attempted actions. Report observed results, not guaranteed improvements. Demonstrate a genuine failed action or explicitly labeled controlled fixture. Never manufacture history or metrics.

## 9. Timeline and submission
Hour 0–1: leader freezes foundation; Members 2 and 5 verify APIs/Band in parallel. Hours 1–4: modules. Hours 4–7: integration. Hours 7–10: acceptance tests, actual memory and Band demo, performance measurements. Hours 10–12: README, video, individual content and final PR. Estimates only; allow more time for beginners and external setup.
Demo: clean run, first rename with empty bank, approve and retain, repeat and recall, failed-fix blocking, third incident and reflect rule, memory OFF comparison, duplicate quarantine and Band evidence. PRD judging weights: innovation 30%, Hindsight 25%, implementation 20%, UX 15%, impact 10%. Submission: documented repo, demo video, live demo, Hindsight explanation, Band usage, article/social post/video from each of five members. Verify deadline and visibility requirements. Final tested develop-to-main PR; tag release if desired.

## 10. Limitations and decisions
This is a proposed implementation handbook, not a built or tested application. Original PRD is the requirements authority. Five-member ownership, interfaces, Python version and branch strategy are proposed decisions. Hindsight authentication/signatures, Groq model, Band integration, credits and submission rules remain unverified. Resolve in first hour. Do not cut mandatory integrations or claim completion if blocked. Source: supplied DataGuardian AI Product Requirements Document, 16 December 2026; prior four-member handbook revised for five members.
