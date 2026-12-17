from pathlib import Path

import pytest

from agent.orchestrator import Orchestrator
from agent.policy import PolicyError
from database.ledger import Ledger, PlanNotPendingError, StalePlanError
from schemas import Action, Incident, PipelineResult, Plan, ValidationResult


def make_incident(input_version: str = "input-v1") -> Incident:
    return Incident(
        failure_type="schema_mismatch",
        failed_step="validate_schema",
        error="Missing customer_id column",
        input_version=input_version,
    )


def make_plan(tool: str = "remap_columns") -> Plan:
    args = {"mapping": {"customer_id": "cust_id"}} if tool == "remap_columns" else {}
    return Plan(
        root_cause="The input column has its previous name",
        confidence=0.9,
        actions=[Action(tool=tool, args=args, reason="Restore the expected schema")],
        skipped=[],
        cited_incidents=[],
    )


def make_orchestrator(
    tmp_path: Path,
    *,
    plan: Plan | None = None,
    apply_action=None,
    recall=None,
    retain=None,
    input_version=None,
    memory_mode=None,
    reflect=None,
    run_pipeline=None,
    validate=None,
):
    calls = {
        "run": 0,
        "apply": 0,
        "validate": 0,
        "recall": 0,
        "retain": 0,
        "reflect": 0,
    }

    def default_run() -> PipelineResult:
        calls["run"] += 1
        return PipelineResult(success=True, stages={"load_warehouse": "passed"})

    def default_apply(action: Action) -> None:
        calls["apply"] += 1

    def default_validate() -> ValidationResult:
        calls["validate"] += 1
        return ValidationResult(
            passed=True,
            row_count=5000,
            duplicate_count=0,
            null_customer_count=0,
            types_ok=True,
            details={},
        )

    def default_recall(incident: Incident):
        calls["recall"] += 1
        return []

    def default_retain(outcome, incident, approved_plan) -> None:
        calls["retain"] += 1

    def default_plan(incident: Incident, memories) -> Plan:
        return plan or make_plan()

    def default_reflect(failure_type: str) -> str:
        calls["reflect"] += 1
        return "Flag inputs that use the legacy customer column name."

    orchestrator = Orchestrator(
        ledger=Ledger(tmp_path / "ledger.db"),
        run_pipeline=run_pipeline or default_run,
        apply_action=apply_action or default_apply,
        validate=validate or default_validate,
        make_plan=default_plan,
        recall=recall or default_recall,
        retain=retain or default_retain,
        input_version=input_version or (lambda: "source-v1"),
        memory_mode=memory_mode,
        reflect=reflect or default_reflect,
    )
    return orchestrator, calls


def test_memory_off_skips_recall_and_retention(tmp_path: Path) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)

    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)
    recovery = orchestrator.approve(diagnosis.plan_id, "Approved for test")

    assert recovery.outcome.status == "WORKED"
    assert calls["recall"] == 0
    assert calls["retain"] == 0
    assert calls["run"] == 1
    assert calls["validate"] == 1


def test_approval_is_replay_safe_and_executes_once(tmp_path: Path) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    first = orchestrator.approve(diagnosis.plan_id, "Approved")
    restarted_orchestrator, restarted_calls = make_orchestrator(tmp_path)
    second = restarted_orchestrator.approve(diagnosis.plan_id, "Duplicate click")

    assert first.model_dump() == second.model_dump()
    assert calls["apply"] == 1
    assert calls["run"] == 1
    assert calls["validate"] == 1
    assert restarted_calls["apply"] == 0
    assert restarted_calls["run"] == 0
    assert restarted_calls["validate"] == 0


def test_new_pipeline_run_invalidates_pending_plan(tmp_path: Path) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    result = orchestrator.run()

    assert result.success
    assert calls["run"] == 1
    with pytest.raises(PlanNotPendingError):
        orchestrator.approve(diagnosis.plan_id, "Plan predates the new run")
    assert calls["apply"] == 0


def test_pipeline_service_exception_becomes_structured_failure(tmp_path: Path) -> None:
    def unavailable_pipeline() -> PipelineResult:
        raise ModuleNotFoundError("pipeline.pipeline has not been merged")

    orchestrator, _ = make_orchestrator(tmp_path, run_pipeline=unavailable_pipeline)

    result = orchestrator.run()

    assert result.success is False
    assert result.stages == {"pipeline": "failed"}
    assert result.incident is not None
    assert result.incident.failure_type == "pipeline_unavailable"


def test_planner_service_exception_produces_manual_intervention_plan(
    tmp_path: Path,
) -> None:
    def unavailable_planner(incident: Incident, memories) -> Plan:
        raise ModuleNotFoundError("ai.planner has not been merged")

    orchestrator, _ = make_orchestrator(tmp_path)
    orchestrator._make_plan = unavailable_planner

    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    assert diagnosis.plan.actions == []
    assert diagnosis.notices and "No recovery actions" in diagnosis.notices[0]
    with pytest.raises(PolicyError):
        orchestrator.approve(diagnosis.plan_id, "Must not approve fallback")


@pytest.mark.parametrize("stale_part", ["input", "memory"])
def test_stale_input_or_memory_mode_prevents_execution(
    tmp_path: Path, stale_part: str
) -> None:
    state = {"input": "source-v1", "memory": False}
    orchestrator, calls = make_orchestrator(
        tmp_path,
        input_version=lambda: state["input"],
        memory_mode=lambda: state["memory"],
    )
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)
    state[stale_part] = "source-v2" if stale_part == "input" else True

    with pytest.raises(StalePlanError):
        orchestrator.approve(diagnosis.plan_id, "Stale approval")

    assert calls["apply"] == 0
    assert calls["run"] == 0


def test_rejection_records_without_execution(tmp_path: Path) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    orchestrator.reject(diagnosis.plan_id, "Not approved")

    assert calls["apply"] == 0
    assert calls["run"] == 0
    assert calls["validate"] == 0


@pytest.mark.parametrize(
    "action",
    [
        Action(tool="delete_files", args={}, reason="unsafe"),
        Action(
            tool="remap_columns",
            args={"mapping": {"../../outside": "customer_id"}},
            reason="path-like column",
        ),
    ],
)
def test_policy_rejects_unknown_tools_and_unsafe_arguments(
    tmp_path: Path, action: Action
) -> None:
    invalid_plan = make_plan()
    invalid_plan.actions = [action]
    orchestrator, calls = make_orchestrator(tmp_path, plan=invalid_plan)

    with pytest.raises(PolicyError):
        orchestrator.diagnose(make_incident(), memory_enabled=False)

    assert calls["apply"] == 0


def test_failed_tool_is_excluded_from_later_plan(tmp_path: Path) -> None:
    def fail_action(action: Action) -> None:
        raise RuntimeError("controlled test failure")

    orchestrator, _ = make_orchestrator(tmp_path, apply_action=fail_action)
    first_diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)
    first_recovery = orchestrator.approve(first_diagnosis.plan_id, "Approve first try")
    assert any("Follow-up diagnosis" in notice for notice in first_recovery.notices)
    second_diagnosis = orchestrator.diagnose(
        make_incident("input-v2"), memory_enabled=False
    )

    assert first_recovery.outcome.status == "PARTIAL"
    assert second_diagnosis.plan.actions == []
    assert any("previously failed" in item.reason for item in second_diagnosis.plan.skipped)


def test_pending_diagnosis_can_be_reloaded_for_ui(tmp_path: Path) -> None:
    orchestrator, _ = make_orchestrator(tmp_path)
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    loaded = orchestrator.pending_diagnosis(diagnosis.plan_id)

    assert loaded.plan_id == diagnosis.plan_id
    assert loaded.plan == diagnosis.plan
    assert loaded.notices == ["Loaded from the local approval ledger."]


def test_module_level_ui_functions_delegate_to_configured_orchestrator(
    tmp_path: Path,
) -> None:
    from agent import orchestrator as ui_api

    orchestrator, calls = make_orchestrator(tmp_path)
    ui_api.configure_orchestrator(orchestrator)
    try:
        run_result = ui_api.run()
        diagnosis = ui_api.diagnose(make_incident(), memory_enabled=False)
        loaded = ui_api.pending_diagnosis(diagnosis.plan_id)
        ui_api.reject(loaded.plan_id, "Rejected from UI")
        ui_api.set_memory_enabled(False)

        assert run_result.success
        assert loaded.plan_id == diagnosis.plan_id
        assert calls["run"] == 1
        assert calls["apply"] == 0
    finally:
        ui_api.configure_orchestrator(None)


def test_memory_mode_setter_invalidates_pending_plan(tmp_path: Path) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=False)

    orchestrator.set_memory_enabled(True)

    with pytest.raises(PlanNotPendingError):
        orchestrator.approve(diagnosis.plan_id, "Mode changed")
    assert calls["apply"] == 0


def test_prevention_rule_requires_three_incidents_and_explicit_acceptance(
    tmp_path: Path,
) -> None:
    orchestrator, calls = make_orchestrator(tmp_path)
    for index in range(3):
        orchestrator.ledger.record_incident(make_incident(f"input-{index}"))

    assert orchestrator.propose_rule("schema_mismatch", memory_enabled=False) is None
    assert calls["reflect"] == 0
    rule_id = orchestrator.propose_rule("schema_mismatch", memory_enabled=True)

    assert rule_id is not None
    assert orchestrator.propose_rule("schema_mismatch", memory_enabled=True) == rule_id
    assert calls["reflect"] == 1
    assert orchestrator.prevention_rules("proposed")[0]["rule_id"] == rule_id

    orchestrator.accept_rule(rule_id)

    assert orchestrator.prevention_rules("accepted")[0]["status"] == "accepted"
    assert calls["apply"] == 0


def test_partial_recovery_defers_retention_until_follow_up_completes(
    tmp_path: Path,
) -> None:
    plan_calls = {"count": 0}
    action_calls = {"remap": 0, "quarantine": 0}
    retain_calls = {"count": 0}

    def make_follow_up_plan(incident: Incident, memories) -> Plan:
        plan_calls["count"] += 1
        if plan_calls["count"] == 1:
            return make_plan("remap_columns")
        return make_plan("quarantine_duplicates")

    def apply_one_fails(action: Action) -> None:
        if action.tool == "remap_columns":
            action_calls["remap"] += 1
            raise RuntimeError("controlled first-attempt failure")
        action_calls["quarantine"] += 1

    def retain_once(outcome, incident, plan) -> None:
        retain_calls["count"] += 1

    orchestrator, _ = make_orchestrator(
        tmp_path,
        apply_action=apply_one_fails,
        retain=retain_once,
        memory_mode=lambda: True,
    )
    orchestrator._make_plan = make_follow_up_plan
    first_diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=True)

    first_recovery = orchestrator.approve(first_diagnosis.plan_id, "Approve first plan")
    assert first_recovery.outcome.status == "PARTIAL"
    assert "deferred" in first_recovery.notices[-1]
    assert retain_calls["count"] == 0
    follow_up_id = next(
        notice.split("ID ", 1)[1].split(";", 1)[0]
        for notice in first_recovery.notices
        if "Follow-up plan created with ID" in notice
    )
    follow_up = orchestrator.pending_diagnosis(follow_up_id)
    assert follow_up.plan.actions[0].tool == "quarantine_duplicates"

    final_recovery = orchestrator.approve(follow_up_id, "Approve follow-up")

    assert final_recovery.outcome.status == "WORKED"
    assert action_calls == {"remap": 1, "quarantine": 1}
    assert retain_calls["count"] == 1
    assert orchestrator.retry_retention(final_recovery.outcome.incident_id) is not None
    assert retain_calls["count"] == 1


def test_retention_failure_is_local_and_retry_is_deduplicated(tmp_path: Path) -> None:
    state = {"enabled": True}
    attempts = {"count": 0}

    def retain(outcome, incident, plan) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("temporary memory outage")

    orchestrator, calls = make_orchestrator(
        tmp_path,
        retain=retain,
        memory_mode=lambda: state["enabled"],
    )
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=True)
    recovery = orchestrator.approve(diagnosis.plan_id, "Approved with memory")

    assert recovery.notices and "retention failed" in recovery.notices[0]
    assert attempts["count"] == 1
    assert orchestrator.retry_retention(recovery.outcome.incident_id) is None
    assert orchestrator.retry_retention(recovery.outcome.incident_id) is not None
    assert attempts["count"] == 2
    assert calls["recall"] == 1


def test_memory_disabled_retention_retry_makes_no_call(tmp_path: Path) -> None:
    state = {"enabled": True}
    orchestrator, calls = make_orchestrator(
        tmp_path, memory_mode=lambda: state["enabled"]
    )
    diagnosis = orchestrator.diagnose(make_incident(), memory_enabled=True)
    recovery = orchestrator.approve(diagnosis.plan_id, "Approved")
    state["enabled"] = False

    message = orchestrator.retry_retention(recovery.outcome.incident_id)

    assert message and "no retention call" in message
    assert calls["retain"] == 1