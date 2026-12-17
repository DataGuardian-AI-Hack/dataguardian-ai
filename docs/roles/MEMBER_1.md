# Member 1 — Leader & agent architect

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
