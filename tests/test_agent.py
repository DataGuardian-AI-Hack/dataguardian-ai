"""Mocked agent acceptance tests; live provider tests belong in a separate module."""

from collections.abc import Callable
from pathlib import Path

import pytest

from agent.orchestrator import Orchestrator
from database.ledger import Ledger, PlanNotPendingError, StalePlanError
from schemas import Action, Incident, PipelineResult, Plan, ValidationResult


@pytest.fixture
def incident() -> Incident:
    return Incident(
        failure_type="schema_mismatch",
        failed_step="validate_schema",
        error="Missing customer_id column",
        input_version="input-version-1",
    )


@pytest.fixture
def make_agent(tmp_path: Path) -> Callable[..., tuple[Orchestrator, dict[str, int], dict[str, object]]]:
    created_ledgers = 0

    def factory(
        *,
        database_path: Path | None = None,
        memory_enabled: bool = False,
        run_pipeline=None,
        apply_action=None,
        validate=None,
        make_plan=None,
        recall=None,
        retain=None,
        reflect=None,
    ) -> tuple[Orchestrator, dict[str, int], dict[str, object]]:
        nonlocal created_ledgers
        if database_path is None:
            database_path = tmp_path / f"ledger-{created_ledgers}.db"
            created_ledgers += 1

        calls = {
            "pipeline": 0,
            "action": 0,
            "validation": 0,
            "recall": 0,
            "retain": 0,
            "reflect": 0,
        }
        state: dict[str, object] = {
            "memory_enabled": memory_enabled,
            "input_version": "source-version-1",
        }

        def fake_pipeline() -> PipelineResult:
            calls["pipeline"] += 1
            return PipelineResult(success=True, stages={"load_warehouse": "passed"})

        def fake_action(action: Action) -> None:
            calls["action"] += 1

        def fake_validation() -> ValidationResult:
            calls["validation"] += 1
            return ValidationResult(
                passed=True,
                row_count=5000,
                duplicate_count=0,
                null_customer_count=0,
                types_ok=True,
                details={"source": "fake validation"},
            )

        def fake_planner(incident: Incident, memories) -> Plan:
            return Plan(
                root_cause="The input column uses its previous name",
                confidence=0.9,
                actions=[
                    Action(
                        tool="remap_columns",
                        args={"mapping": {"customer_id": "cust_id"}},
                        reason="Restore the expected customer identifier column",
                    )
                ],
                skipped=[],
                cited_incidents=[],
            )

        def fake_recall(incident: Incident):
            calls["recall"] += 1
            return []

        def fake_retain(outcome, incident: Incident, plan: Plan) -> None:
            calls["retain"] += 1

        def fake_reflect(failure_type: str) -> str:
            calls["reflect"] += 1
            return "Flag inputs that use the legacy customer column name."

        orchestrator = Orchestrator(
            ledger=Ledger(database_path),
            run_pipeline=run_pipeline or fake_pipeline,
            apply_action=apply_action or fake_action,
            validate=validate or fake_validation,
            make_plan=make_plan or fake_planner,
            recall=recall or fake_recall,
            retain=retain or fake_retain,
            reflect=reflect or fake_reflect,
            input_version=lambda: str(state["input_version"]),
            memory_mode=lambda: bool(state["memory_enabled"]),
        )
        return orchestrator, calls, state

    return factory


def test_reject_records_decision_and_executes_nothing(
    make_agent, incident: Incident
) -> None:
    agent, calls, _ = make_agent()
    diagnosis = agent.diagnose(incident, memory_enabled=False)

    agent.reject(diagnosis.plan_id, "Operator rejected the proposed plan")

    with pytest.raises(PlanNotPendingError):
        agent.approve(diagnosis.plan_id, "Must not execute after rejection")
    assert calls["action"] == 0
    assert calls["pipeline"] == 0
    assert calls["validation"] == 0


@pytest.mark.parametrize("stale_field", ["input_version", "memory_enabled"])
def test_stale_approval_executes_nothing(
    make_agent, incident: Incident, stale_field: str
) -> None:
    agent, calls, state = make_agent()
    diagnosis = agent.diagnose(incident, memory_enabled=False)
    state[stale_field] = (
        "source-version-2" if stale_field == "input_version" else True
    )

    with pytest.raises(StalePlanError):
        agent.approve(diagnosis.plan_id, "Approve stale plan")

    assert calls["action"] == 0
    assert calls["pipeline"] == 0
    assert calls["validation"] == 0


def test_duplicate_approval_cannot_execute_twice(
    make_agent, incident: Incident, tmp_path: Path
) -> None:
    database_path = tmp_path / "shared-ledger.db"
    first_agent, first_calls, _ = make_agent(database_path=database_path)
    diagnosis = first_agent.diagnose(incident, memory_enabled=False)

    first_result = first_agent.approve(diagnosis.plan_id, "Approved once")
    restarted_agent, restarted_calls, _ = make_agent(database_path=database_path)
    replay_result = restarted_agent.approve(diagnosis.plan_id, "Duplicate submit")

    assert replay_result == first_result
    assert first_calls["action"] == 1
    assert first_calls["pipeline"] == 1
    assert first_calls["validation"] == 1
    assert restarted_calls["action"] == 0
    assert restarted_calls["pipeline"] == 0
    assert restarted_calls["validation"] == 0


def test_memory_off_makes_zero_recall_retention_or_reflect_calls(
    make_agent, incident: Incident
) -> None:
    agent, calls, _ = make_agent(memory_enabled=False)

    diagnosis = agent.diagnose(incident, memory_enabled=False)
    recovery = agent.approve(diagnosis.plan_id, "Approved without memory")
    proposal_id = agent.propose_rule("schema_mismatch", memory_enabled=False)

    assert recovery.outcome.status == "WORKED"
    assert proposal_id is None
    assert calls["recall"] == 0
    assert calls["retain"] == 0
    assert calls["reflect"] == 0


def test_memory_api_failure_keeps_local_outcome_and_retry_is_deduplicated(
    make_agent, incident: Incident
) -> None:
    attempts = {"count": 0}

    def failing_then_successful_retain(outcome, retained_incident, plan) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("simulated Hindsight outage")

    agent, calls, _ = make_agent(
        memory_enabled=True,
        retain=failing_then_successful_retain,
    )
    diagnosis = agent.diagnose(incident, memory_enabled=True)

    recovery = agent.approve(diagnosis.plan_id, "Approved with memory enabled")
    saved_plan = agent.ledger.load_plan(diagnosis.plan_id)
    saved_result = agent.ledger.load_retention_payload(incident.id)

    assert recovery.outcome.status == "WORKED"
    assert any("retention failed" in notice for notice in recovery.notices)
    assert saved_plan["status"] == "completed"
    assert saved_plan["result_json"] is not None
    assert saved_result is not None
    assert saved_result["outcome"]["status"] == "WORKED"
    assert attempts["count"] == 1

    assert agent.retry_retention(incident.id) is None
    assert agent.retry_retention(incident.id) is not None
    assert attempts["count"] == 2


def test_diagnosis_alone_never_executes_recovery(make_agent, incident: Incident) -> None:
    agent, calls, _ = make_agent()

    diagnosis = agent.diagnose(incident, memory_enabled=False)

    assert diagnosis.plan.actions
    assert calls["action"] == 0
    assert calls["pipeline"] == 0
    assert calls["validation"] == 0