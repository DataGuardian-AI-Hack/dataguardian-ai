from datetime import datetime, timezone

import pytest

from agent.policy import (
    PolicyViolation,
    evaluate_plan,
    recheck_before_execution,
)
from database.ledger import record_attempt, record_incident


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "policy.db"


def _plan(actions_value, **overrides):
    plan = {
        "root_cause": "The input customer column was renamed.",
        "confidence": 0.9,
        "actions": actions_value,
        "skipped": [],
        "cited_incidents": [],
    }
    plan.update(overrides)
    return plan


def _action(tool, args, reason="Restore the expected pipeline state"):
    return {"tool": tool, "args": args, "reason": reason}


def _record_failure(db_path, failure_type, tool):
    record_incident(
        {
            "id": f"incident-{failure_type}",
            "timestamp": datetime.now(timezone.utc),
            "failure_type": failure_type,
            "failed_step": "validate_schema",
            "error": "A test failure",
            "input_version": "test-version",
        },
        db_path,
    )
    record_attempt(
        f"incident-{failure_type}",
        tool,
        {},
        "FAILED",
        db_path=db_path,
    )


def test_allowlisted_actions_and_exact_arguments_are_accepted(db_path):
    remap = _action("remap_columns", {"mapping": {"customer_id": "cust_id"}})
    quarantine = _action("quarantine_duplicates", {})
    rerun = _action("rerun_pipeline", {})

    decision = evaluate_plan(_plan([remap, quarantine, rerun]), "schema_rename", db_path)

    assert decision.rejected is False
    assert decision.approved_actions == (remap, quarantine, rerun)
    assert decision.skipped == ()


def test_unknown_tools_and_unsafe_arguments_are_skipped_with_reasons(db_path):
    unknown = _action("delete_rows", {})
    extra_arg = _action(
        "quarantine_duplicates",
        {"path": "data/orders.csv"},
    )
    unsafe_mapping = _action(
        "remap_columns",
        {"mapping": {"customer_id": "order_id"}},
    )

    decision = evaluate_plan(
        _plan([unknown, extra_arg, unsafe_mapping]),
        "schema_rename",
        db_path,
    )

    assert decision.approved_actions == ()
    assert len(decision.skipped) == 3
    assert "Unknown or disallowed tool" in decision.skipped[0]["reason"]
    assert "exactly match" in decision.skipped[1]["reason"]
    assert "exactly match" in decision.skipped[2]["reason"]


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"confidence": 1.1}, "confidence"),
        ({"confidence": True}, "confidence"),
        ({"root_cause": ""}, "root_cause"),
        ({"actions": "not a list"}, "actions"),
        ({"unexpected": "field"}, "unsupported fields"),
    ],
)
def test_malformed_plan_is_rejected(overrides, reason, db_path):
    action = _action("quarantine_duplicates", {})
    decision = evaluate_plan(_plan([action], **overrides), "duplicates", db_path)

    assert decision.rejected is True
    assert decision.approved_actions == ()
    assert reason in decision.reason
    if "actions" in overrides:
        assert decision.skipped == ()
    else:
        assert decision.skipped[0]["action"] == action
        assert "Plan rejected" in decision.skipped[0]["reason"]


def test_failed_tool_is_filtered_only_for_its_failure_type(db_path):
    _record_failure(db_path, "schema_rename", "remap_columns")
    remap = _action("remap_columns", {"mapping": {"customer_id": "cust_id"}})

    same_type = evaluate_plan(_plan([remap]), "schema_rename", db_path)
    other_type = evaluate_plan(_plan([remap]), "duplicate_order_ids", db_path)

    assert same_type.approved_actions == ()
    assert "previously failed" in same_type.skipped[0]["reason"]
    assert other_type.approved_actions == (remap,)


def test_failure_type_must_be_nonempty_text(db_path):
    action = _action("quarantine_duplicates", {})

    decision = evaluate_plan(_plan([action]), "", db_path)

    assert decision.rejected is True
    assert "failure_type must be a non-empty string" in decision.reason
    with pytest.raises(PolicyViolation, match="failure_type must be a non-empty string"):
        recheck_before_execution(action, "", db_path)


def test_recheck_queries_ledger_again_immediately_before_execution(db_path):
    action = _action("quarantine_duplicates", {})
    initially_approved = evaluate_plan(_plan([action]), "duplicate_order_ids", db_path)
    assert initially_approved.approved_actions == (action,)

    _record_failure(db_path, "duplicate_order_ids", "quarantine_duplicates")

    with pytest.raises(PolicyViolation, match="previously failed"):
        recheck_before_execution(action, "duplicate_order_ids", db_path)


@pytest.mark.parametrize(
    "action",
    [
        {"tool": "quarantine_duplicates", "args": {}},
        {
            "tool": "quarantine_duplicates",
            "args": {},
            "reason": "valid",
            "path": "data/orders.csv",
        },
    ],
)
def test_recheck_rejects_malformed_actions(action, db_path):
    with pytest.raises(PolicyViolation, match="Action has invalid fields"):
        recheck_before_execution(action, "duplicate_order_ids", db_path)
