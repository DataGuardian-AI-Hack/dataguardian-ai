# Member 5 — Dashboard & Band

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
