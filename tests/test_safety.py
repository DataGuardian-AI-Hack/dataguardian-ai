"""Safety unit/acceptance tests.

All external-facing reflection is mocked with local callbacks. No live AI or
memory integration tests belong in this module; the pipeline and SQLite paths
are exercised locally with temporary directories/databases.
"""

from datetime import datetime, timezone
from unittest.mock import Mock

import pandas as pd
import pytest

from agent.policy import evaluate_plan
from agent.prevention import PreventionService, get_accepted_rules
from database import ledger
from database.db import connect
from pipeline import failure_injector, generate_data, pipeline


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "safety-ledger.db"


def _record_incident(db_path, incident_id, failure_type):
    ledger.record_incident(
        {
            "id": incident_id,
            "timestamp": datetime(2026, 12, 17, tzinfo=timezone.utc),
            "failure_type": failure_type,
            "failed_step": "validate_schema",
            "error": "Synthetic test failure",
            "input_version": f"version-{incident_id}",
        },
        db_path,
    )


def _plan(action):
    return {
        "root_cause": "The input data does not match the expected schema.",
        "confidence": 0.9,
        "actions": [action],
        "skipped": [],
        "cited_incidents": [],
    }


def _valid_remap():
    return {
        "tool": "remap_columns",
        "args": {"mapping": {"customer_id": "cust_id"}},
        "reason": "Restore the expected customer column",
    }


def test_unknown_tool_is_rejected_with_skip_reason(db_path):
    action = {
        "tool": "execute_shell",
        "args": {"command": "remove data"},
        "reason": "untrusted test action",
    }

    decision = evaluate_plan(_plan(action), "schema_rename", db_path)

    assert decision.approved_actions == ()
    assert decision.rejected is False
    assert decision.skipped[0]["action"] == action
    assert "Unknown or disallowed tool" in decision.skipped[0]["reason"]


def test_failed_tool_is_filtered_for_same_failure_type_only(db_path):
    _record_incident(db_path, "rename-incident", "schema_rename")
    _record_incident(db_path, "duplicate-incident", "duplicate_order_ids")
    ledger.record_attempt(
        "rename-incident",
        "remap_columns",
        {"mapping": {"customer_id": "cust_id"}},
        "FAILED",
        db_path=db_path,
    )

    same_type = evaluate_plan(_plan(_valid_remap()), "schema_rename", db_path)
    other_type = evaluate_plan(_plan(_valid_remap()), "duplicate_order_ids", db_path)

    assert same_type.approved_actions == ()
    assert "previously failed" in same_type.skipped[0]["reason"]
    assert other_type.approved_actions == (_valid_remap(),)
    assert other_type.skipped == ()


def test_sql_values_are_parameterized_and_cannot_change_query_structure(db_path):
    hostile_failure_type = "x' OR 1=1 --"
    hostile_tool = "tool'; DROP TABLE incidents; --"
    _record_incident(db_path, "hostile-incident", hostile_failure_type)
    _record_incident(db_path, "ordinary-incident", "schema_rename")
    ledger.record_attempt(
        "hostile-incident",
        hostile_tool,
        {},
        "FAILED",
        db_path=db_path,
    )

    assert ledger.get_failed_tools(hostile_failure_type, db_path) == {hostile_tool}
    assert ledger.get_failed_tools("schema_rename", db_path) == set()
    assert not ledger.is_tool_blocked("schema_rename", hostile_tool, db_path)

    connection = connect(db_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 2
    finally:
        connection.close()


def test_duplicate_outcome_recording_is_idempotent(db_path):
    _record_incident(db_path, "outcome-incident", "schema_rename")
    outcome = {
        "incident_id": "outcome-incident",
        "status": "WORKED",
        "seconds_to_recover": 2.5,
        "approver_note": "Approved exact plan",
        "attempted_actions": [
            {
                "tool": "remap_columns",
                "args": {"mapping": {"customer_id": "cust_id"}},
                "status": "WORKED",
            }
        ],
    }

    ledger.record_outcome(outcome, db_path)
    first = ledger.get_outcome("outcome-incident", db_path)
    ledger.record_outcome(outcome, db_path)
    second = ledger.get_outcome("outcome-incident", db_path)

    assert second["status"] == first["status"] == "WORKED"
    assert len(second["attempted_actions"]) == 1
    assert second["attempted_actions"][0]["attempt_id"] == (
        first["attempted_actions"][0]["attempt_id"]
    )

    connection = connect(db_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    finally:
        connection.close()


def test_reflection_threshold_is_three_distinct_incidents(db_path):
    reflect = Mock(return_value="Flag likely customer renames for human review.")
    service = PreventionService(reflect, db_path)
    for incident_id in ("i-1", "i-2"):
        _record_incident(db_path, incident_id, "schema_rename")
    _record_incident(db_path, "i-1", "schema_rename")

    assert service.propose_rule("schema_rename", memory_enabled=True) is None
    reflect.assert_not_called()

    _record_incident(db_path, "i-3", "schema_rename")
    rule_id = service.propose_rule("schema_rename", memory_enabled=True)

    assert rule_id
    reflect.assert_called_once_with("schema_rename")
    assert service.propose_rule("schema_rename", memory_enabled=True) == rule_id
    reflect.assert_called_once()


def test_memory_off_never_invokes_reflect_or_initializes_database(tmp_path):
    db_path = tmp_path / "must-not-be-created.db"
    reflect = Mock(return_value="Flag likely renames for review.")
    service = PreventionService(reflect, db_path)

    assert service.propose_rule("schema_rename", memory_enabled=False) is None

    reflect.assert_not_called()
    assert not db_path.exists()


def test_accepted_rule_flags_rename_without_applying_a_fix(tmp_path, monkeypatch, db_path):
    data_dir = tmp_path / "pipeline-data"
    data_dir.mkdir()
    orders_file = data_dir / "orders.csv"
    for module in (generate_data, failure_injector, pipeline):
        monkeypatch.setattr(module, "DATA_DIR", data_dir)
        monkeypatch.setattr(module, "ORDERS_FILE", orders_file)

    reflect = Mock(
        return_value=(
            "Flag a likely rename when customer_id replaces cust_id "
            "and request human review."
        )
    )
    service = PreventionService(reflect, db_path)
    for incident_id in ("i-1", "i-2", "i-3"):
        _record_incident(db_path, incident_id, "schema_rename")
    rule_id = service.propose_rule("schema_rename", memory_enabled=True)
    service.accept_rule(rule_id)

    accepted = get_accepted_rules("schema_rename", db_path)
    assert len(accepted) == 1
    assert accepted[0]["rule_id"] == rule_id
    assert "Flag a likely rename" in accepted[0]["rule_text"]

    generate_data.generate_orders()
    failure_injector.inject("rename_column")
    failed_result = pipeline.run_pipeline()

    assert failed_result["success"] is False
    assert "schema_rename" == failed_result["incident"]["failure_type"]
    renamed_columns = pd.read_csv(orders_file).columns
    assert "customer_id" in renamed_columns
    assert "cust_id" not in renamed_columns
