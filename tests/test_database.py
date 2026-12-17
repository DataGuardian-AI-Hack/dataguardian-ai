from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3

import pytest

from database import db, ledger


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "data" / "test-ledger.db"


@pytest.fixture
def incident():
    return {
        "id": "incident-001",
        "timestamp": datetime(2026, 12, 17, tzinfo=timezone.utc),
        "failure_type": "schema_rename",
        "failed_step": "validate_schema",
        "error": "Expected cust_id, found customer_id",
        "input_version": "orders-hash-001",
    }


def _query(db_path, sql, parameters=()):
    connection = db.connect(db_path)
    try:
        return connection.execute(sql, parameters).fetchall()
    finally:
        connection.close()


def test_initialize_creates_all_ledger_tables(db_path):
    db.initialize_database(db_path)

    table_names = {
        row["name"]
        for row in _query(
            db_path,
            "SELECT name FROM sqlite_master WHERE type = ?",
            ("table",),
        )
    }
    assert {
        "incidents",
        "attempts",
        "outcomes",
        "approval_events",
        "prevention_rules",
    } <= table_names


def test_record_incident_is_idempotent_and_rejects_conflicting_id(db_path, incident):
    first_id = ledger.record_incident(incident, db_path)
    second_id = ledger.record_incident(incident, db_path)

    assert first_id == second_id == "incident-001"
    assert len(_query(db_path, "SELECT incident_id FROM incidents")) == 1

    conflicting = dict(incident, error="different error")
    with pytest.raises(ValueError, match="already has different data"):
        ledger.record_incident(conflicting, db_path)


def test_failed_attempt_blocks_tool_only_for_matching_failure_type(db_path, incident):
    ledger.record_incident(incident, db_path)
    ledger.record_incident(
        dict(incident, id="incident-002", failure_type="duplicate_order_ids"),
        db_path,
    )
    attempt_id = ledger.record_attempt(
        "incident-001",
        "remap_columns",
        {"mapping": {"customer_id": "cust_id"}},
        "FAILED",
        error="source column missing",
        db_path=db_path,
    )

    assert attempt_id
    assert ledger.get_failed_tools("schema_rename", db_path) == {"remap_columns"}
    assert ledger.is_tool_blocked("schema_rename", "remap_columns", db_path)
    assert not ledger.is_tool_blocked(
        "duplicate_order_ids", "remap_columns", db_path
    )
    assert not ledger.is_tool_blocked("schema_rename", "quarantine_duplicates", db_path)


def test_parameterized_queries_treat_values_as_data(db_path, incident):
    hostile_failure_type = "x' OR 1=1 --"
    ledger.record_incident(
        dict(incident, failure_type=hostile_failure_type),
        db_path,
    )
    ledger.record_attempt(
        "incident-001",
        "safe_tool",
        {},
        "FAILED",
        db_path=db_path,
    )

    assert ledger.get_failed_tools(hostile_failure_type, db_path) == {"safe_tool"}
    assert ledger.get_failed_tools("x", db_path) == set()
    assert len(_query(db_path, "SELECT incident_id FROM incidents")) == 1


def test_record_outcome_atomically_persists_outcome_and_attempts(db_path, incident):
    ledger.record_incident(incident, db_path)
    outcome = {
        "incident_id": "incident-001",
        "status": "WORKED",
        "seconds_to_recover": 1.25,
        "approver_note": "Approved exact plan",
        "attempted_actions": [
            {
                "tool": "remap_columns",
                "args": {"mapping": {"customer_id": "cust_id"}},
                "status": "WORKED",
            },
            {
                "tool": "quarantine_duplicates",
                "args": {},
                "outcome": "PARTIAL",
                "error": "No duplicate records found",
            },
        ],
    }

    ledger.record_outcome(outcome, db_path)
    stored = ledger.get_outcome("incident-001", db_path)

    assert stored["status"] == "WORKED"
    assert stored["seconds_to_recover"] == 1.25
    assert stored["approver_note"] == "Approved exact plan"
    assert len(stored["attempted_actions"]) == 2
    assert stored["attempted_actions"][0]["args"] == {
        "mapping": {"customer_id": "cust_id"}
    }
    assert stored["attempted_actions"][1]["status"] == "PARTIAL"


def test_failed_attempt_insert_rolls_back_outcome(db_path, incident):
    ledger.record_incident(incident, db_path)
    connection = db.connect(db_path)
    try:
        connection.execute(
            """
            CREATE TRIGGER reject_test_attempt
            BEFORE INSERT ON attempts
            BEGIN
                SELECT RAISE(ABORT, 'forced attempt insert failure');
            END
            """
        )
    finally:
        connection.close()

    outcome = {
        "incident_id": "incident-001",
        "status": "WORKED",
        "seconds_to_recover": 1,
        "approver_note": "",
        "attempted_actions": [
            {"tool": "some_tool", "args": {}, "status": "WORKED"},
        ],
    }

    with pytest.raises(sqlite3.IntegrityError, match="forced attempt insert failure"):
        ledger.record_outcome(outcome, db_path)

    assert ledger.get_outcome("incident-001", db_path) is None
    assert _query(db_path, "SELECT attempt_id FROM attempts") == []


def test_attempt_ids_are_unique_under_concurrent_writes(db_path, incident):
    ledger.record_incident(incident, db_path)

    def write_attempt(index):
        return ledger.record_attempt(
            "incident-001",
            f"tool_{index}",
            {"index": index},
            "WORKED",
            db_path=db_path,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        attempt_ids = list(pool.map(write_attempt, range(16)))

    stored = _query(
        db_path,
        "SELECT attempt_id, attempt_index FROM attempts ORDER BY attempt_index",
    )
    assert len(attempt_ids) == len(set(attempt_ids)) == 16
    assert len(stored) == 16
    assert [row["attempt_index"] for row in stored] == list(range(16))


def test_approval_events_and_accepted_rules_are_persisted(db_path, incident):
    ledger.record_incident(incident, db_path)
    approved_id = ledger.record_approval_event(
        "plan-001",
        "APPROVED",
        "Proceed",
        "orders-hash-001",
        incident_id="incident-001",
        db_path=db_path,
    )
    rejected_id = ledger.record_approval_event(
        "plan-002",
        "REJECTED",
        "Not approved",
        "orders-hash-001",
        incident_id="incident-001",
        db_path=db_path,
    )
    assert approved_id != rejected_id
    assert [event["event"] for event in ledger.get_approval_events("plan-001", db_path)] == [
        "APPROVED"
    ]

    rule_id = ledger.save_prevention_rule(
        "schema_rename",
        "Flag a likely cust_id rename before processing",
        db_path=db_path,
    )
    duplicate_rule_id = ledger.save_prevention_rule(
        "schema_rename",
        "Flag a likely cust_id rename before processing",
        db_path=db_path,
    )
    assert duplicate_rule_id == rule_id
    assert ledger.list_accepted_rules(db_path=db_path) == []

    ledger.accept_rule(rule_id, db_path)
    ledger.accept_rule(rule_id, db_path)
    accepted = ledger.list_accepted_rules("schema_rename", db_path)
    assert len(accepted) == 1
    assert accepted[0]["rule_id"] == rule_id
    assert accepted[0]["status"] == "ACCEPTED"


def test_foreign_keys_reject_attempt_without_incident(db_path):
    with pytest.raises(sqlite3.IntegrityError):
        ledger.record_attempt(
            "missing-incident",
            "remap_columns",
            {},
            "FAILED",
            db_path=db_path,
        )

    assert _query(db_path, "SELECT attempt_id FROM attempts") == []
