"""Parameterized persistence operations for safety and recovery records."""

from collections.abc import Mapping
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from .db import DB_PATH, transaction


_OUTCOME_STATUSES = {"WORKED", "FAILED", "PARTIAL"}
_APPROVAL_EVENTS = {"APPROVED", "REJECTED"}


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _required_text(value: Any, field_name: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        raise ValueError(f"{field_name} must be a non-empty string")
    return text


def _utc_timestamp(value: Any = None) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be an ISO-8601 datetime") from exc
    else:
        raise TypeError("timestamp must be a datetime or ISO-8601 string")
    if timestamp.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return timestamp.astimezone(timezone.utc).isoformat()


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return _utc_timestamp(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "dict"):
        return value.dict()
    raise TypeError(f"Value of type {type(value).__name__} is not JSON serializable")


def _encode_args(args: Any) -> str:
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        raise TypeError("attempt args must be a mapping")
    return json.dumps(args, sort_keys=True, separators=(",", ":"), default=_json_default)


def _outcome_status(value: Any, field_name: str = "status") -> str:
    status = _required_text(value, field_name).upper()
    if status not in _OUTCOME_STATUSES:
        raise ValueError(
            f"{field_name} must be one of {', '.join(sorted(_OUTCOME_STATUSES))}"
        )
    return status


def record_incident(incident: Any, db_path: str | Path = DB_PATH) -> str:
    """Persist an Incident model or mapping idempotently; reject conflicting IDs."""
    incident_id = _required_text(_field(incident, "id"), "incident.id")
    values = (
        incident_id,
        _utc_timestamp(_field(incident, "timestamp")),
        _required_text(_field(incident, "failure_type"), "incident.failure_type"),
        _required_text(_field(incident, "failed_step"), "incident.failed_step"),
        _required_text(_field(incident, "error"), "incident.error"),
        _required_text(_field(incident, "input_version"), "incident.input_version"),
    )
    with transaction(db_path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO incidents
                (incident_id, timestamp, failure_type, failed_step, error, input_version)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        stored = connection.execute(
            """
            SELECT incident_id, timestamp, failure_type, failed_step, error, input_version
            FROM incidents
            WHERE incident_id = ?
            """,
            (incident_id,),
        ).fetchone()
        if stored is None or tuple(stored) != values:
            raise ValueError(f"incident ID {incident_id!r} already has different data")
    return incident_id


def _next_attempt_index(connection: sqlite3.Connection, incident_id: str) -> int:
    row = connection.execute(
        "SELECT COALESCE(MAX(attempt_index), -1) + 1 FROM attempts WHERE incident_id = ?",
        (incident_id,),
    ).fetchone()
    return int(row[0])


def _insert_attempt(
    connection: sqlite3.Connection,
    incident_id: str,
    attempt_index: int,
    tool: str,
    args_json: str,
    status: str,
    error: str | None,
    created_at: str,
) -> None:
    connection.execute(
        """
        INSERT INTO attempts
            (attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (incident_id, attempt_index) DO UPDATE SET
            tool = excluded.tool,
            args_json = excluded.args_json,
            status = excluded.status,
            error = excluded.error,
            created_at = excluded.created_at
        """,
        (
            str(uuid.uuid4()),
            incident_id,
            attempt_index,
            tool,
            args_json,
            status,
            error,
            created_at,
        ),
    )


def record_attempt(
    incident_id: str,
    tool: str,
    args: Mapping[str, Any],
    status: str,
    error: str | None = None,
    db_path: str | Path = DB_PATH,
) -> str:
    """Record one tool attempt and return its unique attempt ID."""
    incident_id = _required_text(incident_id, "incident_id")
    tool = _required_text(tool, "tool")
    status = _outcome_status(status)
    args_json = _encode_args(args)
    created_at = _utc_timestamp()
    with transaction(db_path) as connection:
        attempt_index = _next_attempt_index(connection, incident_id)
        attempt_id = str(uuid.uuid4())
        connection.execute(
            """
            INSERT INTO attempts
                (attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                attempt_id,
                incident_id,
                attempt_index,
                tool,
                args_json,
                status,
                error,
                created_at,
            ),
        )
    return attempt_id


def get_failed_tools(
    failure_type: str, db_path: str | Path = DB_PATH
) -> set[str]:
    """Return tools that failed for any incident of this failure type."""
    with transaction(db_path) as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT attempts.tool
            FROM attempts
            JOIN incidents ON incidents.incident_id = attempts.incident_id
            WHERE incidents.failure_type = ? AND attempts.status = 'FAILED'
            ORDER BY attempts.tool
            """,
            (_required_text(failure_type, "failure_type"),),
        ).fetchall()
    return {str(row["tool"]) for row in rows}


def is_tool_blocked(
    failure_type: str, tool: str, db_path: str | Path = DB_PATH
) -> bool:
    """Check whether this tool has previously failed for the failure type."""
    with transaction(db_path) as connection:
        row = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM attempts
                JOIN incidents ON incidents.incident_id = attempts.incident_id
                WHERE incidents.failure_type = ?
                  AND attempts.tool = ?
                  AND attempts.status = 'FAILED'
            )
            """,
            (
                _required_text(failure_type, "failure_type"),
                _required_text(tool, "tool"),
            ),
        ).fetchone()
    return bool(row[0])


def record_approval_event(
    plan_id: str,
    event: str,
    note: str,
    input_version: str,
    incident_id: str | None = None,
    db_path: str | Path = DB_PATH,
) -> str:
    """Append an approval/rejection event tied to a plan and input version."""
    plan_id = _required_text(plan_id, "plan_id")
    event = _required_text(event, "event").upper()
    if event not in _APPROVAL_EVENTS:
        raise ValueError("event must be APPROVED or REJECTED")
    event_id = str(uuid.uuid4())
    with transaction(db_path) as connection:
        connection.execute(
            """
            INSERT INTO approval_events
                (event_id, plan_id, incident_id, event, note, input_version, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                plan_id,
                incident_id,
                event,
                str(note),
                _required_text(input_version, "input_version"),
                _utc_timestamp(),
            ),
        )
    return event_id


def _attempt_fields(item: Any) -> tuple[str, str, str, str | None]:
    action = _field(item, "action", item)
    tool = _required_text(_field(action, "tool"), "attempted_action.tool")
    args_json = _encode_args(_field(action, "args", {}))
    status_value = _field(item, "status", _field(item, "outcome"))
    status = _outcome_status(status_value, "attempted_action.status")
    error_value = _field(item, "error")
    error = None if error_value is None else str(error_value)
    return tool, args_json, status, error


def record_outcome(outcome: Any, db_path: str | Path = DB_PATH) -> None:
    """Atomically persist an Outcome and its per-action results."""
    incident_id = _required_text(_field(outcome, "incident_id"), "outcome.incident_id")
    status = _outcome_status(_field(outcome, "status"), "outcome.status")
    try:
        seconds = float(_field(outcome, "seconds_to_recover"))
    except (TypeError, ValueError) as exc:
        raise ValueError("seconds_to_recover must be a non-negative number") from exc
    if seconds < 0:
        raise ValueError("seconds_to_recover must be a non-negative number")
    note = str(_field(outcome, "approver_note", "") or "")
    attempted_actions = _field(outcome, "attempted_actions", [])
    if not isinstance(attempted_actions, (list, tuple)):
        raise TypeError("attempted_actions must be a list or tuple")
    action_rows = [_attempt_fields(item) for item in attempted_actions]
    recorded_at = _utc_timestamp()

    with transaction(db_path) as connection:
        connection.execute(
            """
            INSERT INTO outcomes
                (incident_id, status, seconds_to_recover, approver_note, recorded_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (incident_id) DO UPDATE SET
                status = excluded.status,
                seconds_to_recover = excluded.seconds_to_recover,
                approver_note = excluded.approver_note,
                recorded_at = excluded.recorded_at
            """,
            (incident_id, status, seconds, note, recorded_at),
        )
        for attempt_index, (tool, args_json, attempt_status, error) in enumerate(action_rows):
            _insert_attempt(
                connection,
                incident_id,
                attempt_index,
                tool,
                args_json,
                attempt_status,
                error,
                recorded_at,
            )


def save_prevention_rule(
    failure_type: str,
    rule_text: str,
    rule_id: str | None = None,
    db_path: str | Path = DB_PATH,
) -> str:
    """Save a proposed rule, returning the existing ID for duplicate proposals."""
    failure_type = _required_text(failure_type, "failure_type")
    rule_text = _required_text(rule_text, "rule_text")
    rule_id = _required_text(rule_id or uuid.uuid4(), "rule_id")
    created_at = _utc_timestamp()
    with transaction(db_path) as connection:
        return _save_prevention_rule(
            connection,
            failure_type,
            rule_text,
            rule_id,
            created_at,
        )


def _save_prevention_rule(
    connection: sqlite3.Connection,
    failure_type: str,
    rule_text: str,
    rule_id: str,
    created_at: str,
) -> str:
    connection.execute(
        """
        INSERT OR IGNORE INTO prevention_rules
            (rule_id, failure_type, rule_text, status, created_at, accepted_at)
        VALUES (?, ?, ?, 'PROPOSED', ?, NULL)
        """,
        (rule_id, failure_type, rule_text, created_at),
    )
    row = connection.execute(
        """
        SELECT rule_id
        FROM prevention_rules
        WHERE failure_type = ? AND rule_text = ?
        """,
        (failure_type, rule_text),
    ).fetchone()
    if row is None:
        raise ValueError("rule ID already exists with different rule content")
    return str(row["rule_id"])


def count_distinct_incidents(
    failure_type: str, db_path: str | Path = DB_PATH
) -> int:
    """Count distinct persisted incidents for one failure type."""
    with transaction(db_path) as connection:
        row = connection.execute(
            "SELECT COUNT(DISTINCT incident_id) FROM incidents WHERE failure_type = ?",
            (_required_text(failure_type, "failure_type"),),
        ).fetchone()
    return int(row[0])


def claim_reflection_request(
    failure_type: str,
    threshold_bucket: int,
    incident_count: int,
    db_path: str | Path = DB_PATH,
) -> tuple[bool, str | None]:
    """Atomically claim one reflection per threshold bucket."""
    failure_type = _required_text(failure_type, "failure_type")
    if threshold_bucket < 1 or incident_count < 1:
        raise ValueError("threshold_bucket and incident_count must be positive")
    requested_at = _utc_timestamp()
    with transaction(db_path) as connection:
        row = connection.execute(
            """
            SELECT status, rule_id
            FROM reflection_requests
            WHERE failure_type = ? AND threshold_bucket = ?
            """,
            (failure_type, threshold_bucket),
        ).fetchone()
        if row is None:
            connection.execute(
                """
                INSERT INTO reflection_requests
                    (failure_type, threshold_bucket, incident_count, status,
                     rule_id, requested_at, completed_at, error)
                VALUES (?, ?, ?, 'PENDING', NULL, ?, NULL, NULL)
                """,
                (failure_type, threshold_bucket, incident_count, requested_at),
            )
            return True, None
        if row["status"] == "COMPLETED":
            return False, str(row["rule_id"])
        if row["status"] == "PENDING":
            return False, None
        connection.execute(
            """
            UPDATE reflection_requests
            SET incident_count = ?, status = 'PENDING', rule_id = NULL,
                requested_at = ?, completed_at = NULL, error = NULL
            WHERE failure_type = ? AND threshold_bucket = ?
            """,
            (incident_count, requested_at, failure_type, threshold_bucket),
        )
        return True, None


def complete_reflection_request(
    failure_type: str,
    threshold_bucket: int,
    rule_text: str,
    db_path: str | Path = DB_PATH,
) -> str:
    """Persist the reflected proposal and mark its request complete atomically."""
    failure_type = _required_text(failure_type, "failure_type")
    rule_text = _required_text(rule_text, "rule_text")
    completed_at = _utc_timestamp()
    rule_id = str(uuid.uuid4())
    with transaction(db_path) as connection:
        request = connection.execute(
            """
            SELECT status, rule_id
            FROM reflection_requests
            WHERE failure_type = ? AND threshold_bucket = ?
            """,
            (failure_type, threshold_bucket),
        ).fetchone()
        if request is None:
            raise KeyError("reflection request does not exist")
        if request["status"] == "COMPLETED":
            return str(request["rule_id"])
        if request["status"] != "PENDING":
            raise ValueError("reflection request is not pending")

        rule_id = _save_prevention_rule(
            connection,
            failure_type,
            rule_text,
            rule_id,
            completed_at,
        )
        connection.execute(
            """
            UPDATE reflection_requests
            SET status = 'COMPLETED', rule_id = ?, completed_at = ?, error = NULL
            WHERE failure_type = ? AND threshold_bucket = ? AND status = 'PENDING'
            """,
            (rule_id, completed_at, failure_type, threshold_bucket),
        )
    return rule_id


def fail_reflection_request(
    failure_type: str,
    threshold_bucket: int,
    error: str,
    db_path: str | Path = DB_PATH,
) -> None:
    """Persist a failed callback attempt so a later call can safely retry."""
    with transaction(db_path) as connection:
        cursor = connection.execute(
            """
            UPDATE reflection_requests
            SET status = 'FAILED', error = ?
            WHERE failure_type = ? AND threshold_bucket = ? AND status = 'PENDING'
            """,
            (
                str(error),
                _required_text(failure_type, "failure_type"),
                threshold_bucket,
            ),
        )
        if cursor.rowcount == 0:
            raise ValueError("reflection request is not pending")


def get_reflection_request(
    failure_type: str,
    threshold_bucket: int,
    db_path: str | Path = DB_PATH,
) -> dict[str, Any] | None:
    """Read the status of one reflection request."""
    with transaction(db_path) as connection:
        row = connection.execute(
            """
            SELECT failure_type, threshold_bucket, incident_count, status,
                   rule_id, requested_at, completed_at, error
            FROM reflection_requests
            WHERE failure_type = ? AND threshold_bucket = ?
            """,
            (_required_text(failure_type, "failure_type"), threshold_bucket),
        ).fetchone()
    return dict(row) if row is not None else None


def accept_rule(rule_id: str, db_path: str | Path = DB_PATH) -> None:
    """Accept a proposed rule; repeated acceptance is safe and idempotent."""
    rule_id = _required_text(rule_id, "rule_id")
    accepted_at = _utc_timestamp()
    with transaction(db_path) as connection:
        row = connection.execute(
            "SELECT status, accepted_at FROM prevention_rules WHERE rule_id = ?",
            (rule_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"prevention rule {rule_id!r} does not exist")
        if row["status"] == "ACCEPTED":
            connection.execute(
                """
                INSERT OR IGNORE INTO prevention_rule_events
                    (event_id, rule_id, event, created_at)
                VALUES (?, ?, 'ACCEPTED', ?)
                """,
                (str(uuid.uuid4()), rule_id, row["accepted_at"] or accepted_at),
            )
            return
        dismissed = connection.execute(
            """
            SELECT 1 FROM prevention_rule_events
            WHERE rule_id = ? AND event = 'DISMISSED'
            """,
            (rule_id,),
        ).fetchone()
        if dismissed is not None:
            raise ValueError(f"prevention rule {rule_id!r} was dismissed")
        connection.execute(
            """
            UPDATE prevention_rules
            SET status = 'ACCEPTED', accepted_at = ?
            WHERE rule_id = ? AND status = 'PROPOSED'
            """,
            (accepted_at, rule_id),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO prevention_rule_events
                (event_id, rule_id, event, created_at)
            VALUES (?, ?, 'ACCEPTED', ?)
            """,
            (str(uuid.uuid4()), rule_id, accepted_at),
        )


def dismiss_rule(rule_id: str, db_path: str | Path = DB_PATH) -> None:
    """Persist dismissal of a proposed rule; repeated dismissal is idempotent."""
    rule_id = _required_text(rule_id, "rule_id")
    dismissed_at = _utc_timestamp()
    with transaction(db_path) as connection:
        row = connection.execute(
            "SELECT status FROM prevention_rules WHERE rule_id = ?",
            (rule_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"prevention rule {rule_id!r} does not exist")
        if row["status"] == "ACCEPTED":
            raise ValueError(f"prevention rule {rule_id!r} is already accepted")
        connection.execute(
            """
            INSERT OR IGNORE INTO prevention_rule_events
                (event_id, rule_id, event, created_at)
            VALUES (?, ?, 'DISMISSED', ?)
            """,
            (str(uuid.uuid4()), rule_id, dismissed_at),
        )


def list_proposed_rules(
    failure_type: str | None = None, db_path: str | Path = DB_PATH
) -> list[dict[str, Any]]:
    """List proposals that have not been accepted or dismissed."""
    with transaction(db_path) as connection:
        if failure_type is None:
            rows = connection.execute(
                """
                SELECT rule_id, failure_type, rule_text, status, created_at, accepted_at
                FROM prevention_rules AS rules
                WHERE status = 'PROPOSED'
                  AND NOT EXISTS (
                      SELECT 1 FROM prevention_rule_events AS events
                      WHERE events.rule_id = rules.rule_id AND events.event = 'DISMISSED'
                  )
                ORDER BY created_at, rule_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT rule_id, failure_type, rule_text, status, created_at, accepted_at
                FROM prevention_rules AS rules
                WHERE status = 'PROPOSED' AND failure_type = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM prevention_rule_events AS events
                      WHERE events.rule_id = rules.rule_id AND events.event = 'DISMISSED'
                  )
                ORDER BY created_at, rule_id
                """,
                (_required_text(failure_type, "failure_type"),),
            ).fetchall()
    return [dict(row) for row in rows]


def list_accepted_rules(
    failure_type: str | None = None, db_path: str | Path = DB_PATH
) -> list[dict[str, Any]]:
    """List accepted rules, optionally filtered by failure type."""
    with transaction(db_path) as connection:
        if failure_type is None:
            rows = connection.execute(
                """
                SELECT rule_id, failure_type, rule_text, status, created_at, accepted_at
                FROM prevention_rules
                WHERE status = 'ACCEPTED'
                ORDER BY accepted_at, rule_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT rule_id, failure_type, rule_text, status, created_at, accepted_at
                FROM prevention_rules
                WHERE status = 'ACCEPTED' AND failure_type = ?
                ORDER BY accepted_at, rule_id
                """,
                (_required_text(failure_type, "failure_type"),),
            ).fetchall()
    return [dict(row) for row in rows]


def get_approval_events(
    plan_id: str, db_path: str | Path = DB_PATH
) -> list[dict[str, Any]]:
    """Read an immutable plan's approval history in time order."""
    with transaction(db_path) as connection:
        rows = connection.execute(
            """
            SELECT event_id, plan_id, incident_id, event, note, input_version, created_at
            FROM approval_events
            WHERE plan_id = ?
            ORDER BY created_at, event_id
            """,
            (_required_text(plan_id, "plan_id"),),
        ).fetchall()
    return [dict(row) for row in rows]


def get_outcome(
    incident_id: str, db_path: str | Path = DB_PATH
) -> dict[str, Any] | None:
    """Retrieve a recorded outcome and its attempts."""
    with transaction(db_path) as connection:
        outcome = connection.execute(
            """
            SELECT incident_id, status, seconds_to_recover, approver_note, recorded_at
            FROM outcomes
            WHERE incident_id = ?
            """,
            (_required_text(incident_id, "incident_id"),),
        ).fetchone()
        if outcome is None:
            return None
        attempts = connection.execute(
            """
            SELECT attempt_id, attempt_index, tool, args_json, status, error, created_at
            FROM attempts
            WHERE incident_id = ?
            ORDER BY attempt_index
            """,
            (incident_id,),
        ).fetchall()
    result = dict(outcome)
    result["attempted_actions"] = [
        {
            "attempt_id": row["attempt_id"],
            "attempt_index": row["attempt_index"],
            "tool": row["tool"],
            "args": json.loads(row["args_json"]),
            "status": row["status"],
            "error": row["error"],
            "created_at": row["created_at"],
        }
        for row in attempts
    ]
    return result
