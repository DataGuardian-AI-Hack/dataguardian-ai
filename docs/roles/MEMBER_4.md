# Member 4 — Safety, database & QA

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
