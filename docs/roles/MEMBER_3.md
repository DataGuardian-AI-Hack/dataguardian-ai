# Member 3 — Data pipeline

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
