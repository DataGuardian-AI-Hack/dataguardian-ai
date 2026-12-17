"""Cross-module acceptance tests.

Acceptance path: SQLite incidents -> memory-gated reflection callback ->
validated, user-accepted rule -> policy/pipeline callers can read advice.
The callback is an in-process test double; no external AI or memory API is used.
"""

from datetime import datetime, timezone

import pandas as pd
import pytest

from agent.policy import evaluate_plan
from agent.prevention import PreventionService, get_accepted_rules
from database import ledger
from pipeline import generate_data, pipeline, validator


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "safety.db"


@pytest.fixture
def pipeline_data(tmp_path, monkeypatch):
    data_dir = tmp_path / "pipeline-data"
    data_dir.mkdir()
    orders_file = data_dir / "orders.csv"
    for module in (generate_data, pipeline, validator):
        monkeypatch.setattr(module, "DATA_DIR", data_dir)
        monkeypatch.setattr(module, "ORDERS_FILE", orders_file)
    return data_dir


def _record_incidents(db_path, failure_type, incident_ids):
    for incident_id in incident_ids:
        ledger.record_incident(
            {
                "id": incident_id,
                "timestamp": datetime(2026, 12, 17, tzinfo=timezone.utc),
                "failure_type": failure_type,
                "failed_step": "validate_schema",
                "error": "A test-only schema failure",
                "input_version": incident_id,
            },
            db_path,
        )


def _plan(action):
    return {
        "root_cause": "The input schema changed.",
        "confidence": 0.8,
        "actions": [action],
        "skipped": [],
        "cited_incidents": [],
    }


def test_memory_off_skips_callback_but_keeps_sqlite_policy_active(db_path):
    calls = []

    def reflect(failure_type):
        calls.append(failure_type)
        return "Flag a likely schema rename for human review."

    service = PreventionService(reflect, db_path)
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2", "i-3"])
    ledger.record_attempt(
        "i-1",
        "remap_columns",
        {},
        "FAILED",
        db_path=db_path,
    )

    assert service.propose_rule("schema_rename", memory_enabled=False) is None
    decision = evaluate_plan(
        _plan({
            "tool": "remap_columns",
            "args": {"mapping": {"customer_id": "cust_id"}},
            "reason": "restore schema",
        }),
        "schema_rename",
        db_path,
    )
    assert calls == []
    assert decision.approved_actions == ()
    assert "previously failed" in decision.skipped[0]["reason"]
    assert ledger.get_reflection_request("schema_rename", 1, db_path) is None


def test_reflection_starts_at_three_distinct_incidents_and_runs_once(db_path):
    calls = []

    def reflect(failure_type):
        calls.append(failure_type)
        return "Flag likely customer column renames for human review."

    service = PreventionService(reflect, db_path)
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2"])
    assert service.propose_rule("schema_rename", True) is None
    assert calls == []

    _record_incidents(db_path, "schema_rename", ["i-3"])
    rule_id = service.propose_rule("schema_rename", True)

    assert rule_id is not None
    assert calls == ["schema_rename"]
    assert service.propose_rule("schema_rename", True) == rule_id
    assert calls == ["schema_rename"]
    request = ledger.get_reflection_request("schema_rename", 1, db_path)
    assert request["status"] == "COMPLETED"
    assert request["incident_count"] == 3
    assert service.proposed_rules("schema_rename")[0]["rule_id"] == rule_id


def test_duplicate_incident_id_does_not_inflate_reflection_threshold(db_path):
    calls = []
    service = PreventionService(
        lambda failure_type: calls.append(failure_type)
        or "Flag repeated schema changes for review.",
        db_path,
    )
    _record_incidents(db_path, "schema_rename", ["same-id", "same-id", "another-id"])

    assert ledger.count_distinct_incidents("schema_rename", db_path) == 2
    assert service.propose_rule("schema_rename", True) is None
    assert calls == []


def test_failed_reflection_request_can_be_retried(db_path):
    results = iter(
        [
            RuntimeError("temporary callback failure"),
            "Flag likely schema changes and request human review.",
        ]
    )

    def reflect(_failure_type):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    service = PreventionService(reflect, db_path)
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2", "i-3"])

    with pytest.raises(RuntimeError, match="temporary callback failure"):
        service.propose_rule("schema_rename", True)
    assert ledger.get_reflection_request("schema_rename", 1, db_path)["status"] == "FAILED"

    rule_id = service.propose_rule("schema_rename", True)
    assert rule_id
    assert ledger.get_reflection_request("schema_rename", 1, db_path)["status"] == "COMPLETED"


@pytest.mark.parametrize(
    ("proposal", "error"),
    [
        ("", "cannot be empty"),
        ("A possible change occurred.", "must describe"),
        ("Automatically apply the suggested fix and flag the result.", "must not auto-apply"),
        ("x" * 501, "cannot exceed"),
        (None, "must be text"),
    ],
)
def test_invalid_reflection_is_rejected_and_marked_failed(db_path, proposal, error):
    service = PreventionService(lambda _failure_type: proposal, db_path)
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2", "i-3"])

    with pytest.raises((TypeError, ValueError), match=error):
        service.propose_rule("schema_rename", True)

    request = ledger.get_reflection_request("schema_rename", 1, db_path)
    assert request["status"] == "FAILED"
    assert error in request["error"]
    assert service.proposed_rules() == []


def test_accept_and_dismiss_are_persisted_and_only_accepted_rules_are_exposed(db_path):
    service = PreventionService(
        lambda _failure_type: "Flag likely customer renames for human review.",
        db_path,
    )
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2", "i-3"])
    accepted_id = service.propose_rule("schema_rename", True)
    dismissed_id = ledger.save_prevention_rule(
        "duplicate_order_ids",
        "Flag duplicate order IDs and request a human review.",
        db_path=db_path,
    )

    service.accept_rule(accepted_id)
    service.dismiss_rule(dismissed_id)

    assert service.accepted_rules("schema_rename")[0]["rule_id"] == accepted_id
    assert get_accepted_rules(db_path=db_path)[0]["rule_id"] == accepted_id
    assert service.proposed_rules() == []
    with pytest.raises(ValueError, match="was dismissed"):
        service.accept_rule(dismissed_id)


def test_accepted_rules_are_advisory_and_pipeline_still_runs_normally(
    db_path, pipeline_data
):
    service = PreventionService(
        lambda _failure_type: "Flag likely customer renames for human review.",
        db_path,
    )
    _record_incidents(db_path, "schema_rename", ["i-1", "i-2", "i-3"])
    rule_id = service.propose_rule("schema_rename", True)
    service.accept_rule(rule_id)

    visible_to_pipeline = get_accepted_rules("schema_rename", db_path)
    assert visible_to_pipeline[0]["rule_id"] == rule_id
    assert "Flag likely customer renames" in visible_to_pipeline[0]["rule_text"]

    generate_data.generate_orders()
    result = pipeline.run_pipeline()
    validation = validator.validate()

    assert result["success"] is True
    assert validation["passed"] is True
    assert len(pd.read_csv(pipeline_data / "orders.csv")) == 5000
