# Member 2 — AI & memory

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
