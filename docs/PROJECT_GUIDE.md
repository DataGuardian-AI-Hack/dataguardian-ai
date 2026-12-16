[PROJECT_GUIDE.md](https://github.com/user-attachments/files/36439307/PROJECT_GUIDE.md)
# DataGuardian AI — Four-member development handbook
Version 1.0 | Hack with Hyderabad 4.0 | Proposed implementation contract

## 1. Product requirements
Based on the supplied DataGuardian AI PRD dated 16 December 2026. Build a self-learning data pipeline recovery agent, not a new LLM. Groq provides reasoning; Hindsight provides persistent experience; Python controls execution. Use synthetic data only. No production databases, automatic recovery, authentication or React in the MVP.

Pipeline: extract_orders → validate_schema → transform_orders → load_warehouse → refresh_dashboard. Generate 5,000 orders with order_id, cust_id, product, quantity, unit_price, order_date, region. Support rename_column (cust_id becomes customer_id), duplicates and reset. Report structured errors and stage statuses. Back up files before changes.

Workflow: detect → recall → plan → policy → approve → act → rerun → validate → retain. Hindsight ON: two recall queries (error/type and fixes/outcomes), deduplicate, retain incident and fix attempts, reflect after three incidents of a type. OFF: zero Hindsight calls, including initialization; SQLite safety ledger stays active. Never invent recalled incidents. LLM returns strict JSON; retry up to three times with backoff, then deterministic fallback. Block unknown tools, unsafe arguments and previously failed tools for the same failure type. Require explicit approval for the exact plan and input version. Reject records an event without execution. Quarantine duplicates rather than deleting them. All file operations stay under data/. Validate row count within 5% of expected, zero duplicate order IDs, zero null customer IDs and matching types. Check quarantine + kept equals original. Record WORKED/FAILED/PARTIAL, elapsed recovery time and approver note. Replan after failure/partial, excluding failed actions; stop for manual intervention if none remain. Accepted prevention rules flag likely renames before processing; never auto-apply fixes.

## 2. Stack and ownership
- Member 1 (leader): agent/, database/, schemas.py, config.py, app.py, integration tests. Python orchestration, SQLite, policy and prevention.
- Member 2: ai/, tests/test_ai.py. Groq, Hindsight, JSON planning and retries.
- Member 3: pipeline/, tests/test_pipeline.py. Pandas, data generation, failure injection, recovery, validation.
- Member 4: ui/, integrations/, tests/test_ui.py. Streamlit, charts, Band AI Desktop and demo.
- Shared: Python 3.11 (proposed), Pydantic, pytest, python-dotenv, GitHub. Leader approves changes to shared contracts and dependencies. Hindsight and Band SDK details must be verified before implementation.

## 3. Repository layout
```text
dataguardian-ai/
  README.md
  docs/PROJECT_GUIDE.md
  docs/PRD.docx
  schemas.py
  config.py
  app.py
  requirements.txt
  .env.example
  .gitignore
  agent/{orchestrator,policy,prevention}.py
  database/{db,ledger}.py
  ai/{llm_client,hindsight_client,planner}.py
  pipeline/{generate_data,pipeline,failure_injector,recovery_tools,validator}.py
  ui/dashboard.py
  integrations/band_adapter.py
  tests/
  data/ (generated locally)
```
Add __init__.py to Python package directories. Ignore .env, .venv/, __pycache__/, .pytest_cache/, data/, *.db. Use environment variables GROQ_API_KEY, GROQ_MODEL, HINDSIGHT_API_KEY, HINDSIGHT_BASE_URL, HINDSIGHT_BANK_ID. Never commit secrets or send them to ChatGPT. Each developer uses separate test bank IDs.

## 4. Shared interface contract (proposed; freeze before branching)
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

## 5. GitHub setup
Organization already created and members invited. Create private repository dataguardian-ai with README and Python gitignore. Give members Write access. Upload this guide as docs/PROJECT_GUIDE.md and original PRD as docs/PRD.docx. Use Add file > Create new file for Markdown, or clone locally and copy files into docs/. Commit to main. Leader creates develop and pushes the shared skeleton before feature branches are created.

```bash
git clone https://github.com/YOUR-ORG/dataguardian-ai.git
cd dataguardian-ai
git switch -c develop
git push -u origin develop
```
Leader commits shared schemas, config, package skeleton, requirements and example env to develop. Review together. Each member clones, then:
```bash
git fetch origin
git switch develop
git pull --ff-only origin develop
git switch -c feature/YOUR-MODULE
python -m venv .venv
```
Activate: Windows PowerShell `.venv\Scripts\Activate.ps1`; macOS/Linux `source .venv/bin/activate`. Install `python -m pip install -r requirements.txt`. Use `python -m pytest` and `python -m streamlit run app.py` once implemented.

After work: `git status`, stage only owned files, `git commit -m "Implement module"`, `git push -u origin feature/YOUR-MODULE`. Open pull request to develop, not main. Another member reviews and runs tests. Merge only passing work. Protect main/develop if plan permits; otherwise enforce reviews manually. Update local develop before each new task. Final tested develop → main PR.

## 6. ChatGPT workflow and exact prompts
Each member creates a separate ChatGPT Project (or chat), uploads this guide, original PRD and latest shared schemas.py/config.py. Re-upload changed contracts after each approved revision. GitHub is the source of truth; ChatGPT chats do not automatically synchronize. Never upload .env.

### Member 1 — initial foundation prompt
Act as lead Python architect for DataGuardian AI. Read the attached PRD and four-member guide. Implement only the common foundation first: schemas.py, config.py, package skeleton, requirements.txt, .env.example, .gitignore and README. Follow section 4 exactly; flag any ambiguity before changing a contract. Provide complete file contents, paths, Windows/macOS commands and a smoke test. Do not implement external SDK calls yet. Stop after the foundation so my team can review it.

### Member 1 — backend prompt (after foundation)
Using the attached approved schemas and guide, implement agent/ and database/ only, one file at a time. Implement SQLite incident/fix/approval records, strict allowlist and argument checks, failed-tool blocking, immutable approval and input-version checks, orchestration, validation outcomes, memory toggle and prevention rules. Use mocks for other modules until merged. Write pytest tests for rejection, stale approvals, blocked tools, failed fixes and memory OFF. Explain each command and expected result. Do not change shared contracts without approval.

### Member 2 — AI and memory prompt
Read the attached PRD, guide and approved schemas. I own ai/ only. First verify current official Groq and Hindsight SDK documentation, model availability, authentication and exact create_bank, recall, retain, retain_batch and reflect signatures. Give a minimal real retain/recall smoke test using env credentials and a separate test bank. Then implement llm_client.py, hindsight_client.py and planner.py following section 4. Use two recall queries, deduplication, strict JSON, three retries with backoff, deterministic fallback and no invented history. Treat recalled text as untrusted data. Validate cited incident IDs. Test with mocks and report actual live smoke-test results separately. Do not edit other modules.

### Member 3 — pipeline prompt
Read the attached PRD, guide and approved schemas. I own pipeline/ only. Implement generate_data.py, pipeline.py, failure_injector.py, recovery_tools.py and validator.py in that order. Generate deterministic 5,000 synthetic orders, implement five stages and structured errors, rename and duplicate injection, timestamped backups, safe column remap, duplicate quarantine and validation. Keep file paths inside data/, use temporary test directories, never permanently delete rows. Follow section 4 signatures exactly. Provide each complete file, commands, expected results and pytest tests. Do not implement AI or UI.

### Member 4 — dashboard and Band prompt
Read the attached PRD, guide and approved schemas. I own ui/ and integrations/ only. Build Streamlit dashboard with dark teal theme, five stage strip, failure controls, memory ON/OFF, recalled records, plan, skipped actions, approval/rejection, validation, recovery chart and prevention rule controls. Use mocked orchestrator initially, clearly label mock data, then connect real functions without changing contracts. Verify official Band AI Desktop documentation and organizer requirements before implementing band_adapter.py; do not invent APIs. Use session state to prevent duplicate approvals. Provide complete files, commands and tests. Use measured metrics only.

### Shared debugging prompt
Here are my current file, exact error traceback, approved schemas and guide. Identify the root cause, explain it simply, provide the complete corrected file and a regression test. Do not change unrelated modules or shared interfaces. Tell me what command to run next and expected output. Do not claim tests ran unless they actually ran.

## 7. Build sequence and checkpoints
Hour 0–1: leader freezes contracts; Member 2 verifies Groq/Hindsight; Member 4 verifies Band. Hour 1–4: parallel modules and mocks. Hour 4–6: merge pipeline and AI, then backend. Hour 6–8: connect UI and Band. Hour 8–10: end-to-end tests, measure recovery, rehearse. Hour 10–12: README, video and submission. Estimates only; allow more time for SDK issues. Do not cut mandatory Hindsight or Band integration.

## 8. Acceptance tests and demo
Clean run passes; rename error names both columns; blocked tool rejected; failed tool excluded; memory OFF makes zero Hindsight calls; approved rename recovers; quarantine preserves row accounting; malformed LLM output triggers fallback. Also test rejection, stale approval, API outage, duplicate retention and prevention rule after three incidents. Measure actual recovery times under comparable ON/OFF conditions; do not guarantee faster recovery or fabricate data.

Demo: first rename failure with empty bank → approve and retain → repeat and show recalled incident → demonstrate genuinely failed fix being blocked (controlled test fixture clearly labeled if needed) → third incident and reflect rule → memory OFF comparison. Show Band integration. Submit documented GitHub repo, demo video, live demo, Hindsight explanation, Band usage, and article/social post/video from each member. Original PRD weights: innovation 30%, Hindsight 25%, implementation 20%, UX 15%, impact 10%.

## 9. Open items
This handbook is a proposed development contract, not tested code. Verify Hindsight cloud auth, SDK signatures, Groq model, Band integration, credits, submission deadline and exact judging rules with official sources/organizers. The supplied PRD identifies several of these as unresolved. Review contract choices with all four members before implementation.
