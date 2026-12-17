"""Durable incident, approval, action, outcome, retention, and rule records."""

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from database.db import DEFAULT_DB_PATH, connect, transaction
from schemas import Incident, Outcome, Plan


class LedgerError(RuntimeError):
    """Base exception for invalid ledger state transitions."""


class PlanNotFoundError(LedgerError):
    pass


class StalePlanError(LedgerError):
    pass


class PlanNotPendingError(LedgerError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _incident_payload(incident: Any) -> tuple[str, dict[str, Any]]:
    if hasattr(incident, "model_dump"):
        data = incident.model_dump(mode="json")
    elif hasattr(incident, "dict"):
        data = incident.dict()
    else:
        data = dict(incident)
    incident_id = str(data["id"])
    timestamp = data.get("timestamp")
    if isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            raise ValueError("incident timestamp must include a timezone")
        timestamp = timestamp.astimezone(timezone.utc).isoformat()
    elif isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    else:
        raise TypeError("incident timestamp must be a datetime or ISO-8601 string")
    data["timestamp"] = timestamp
    return incident_id, data


def record_incident(incident: Any, db_path: str | Path = DEFAULT_DB_PATH) -> str:
    """Persist an Incident or mapping idempotently; reject reuse with different content."""
    incident_id, data = _incident_payload(incident)
    payload = canonical_json(data)
    values = (
        incident_id,
        incident_id,
        data["timestamp"],
        data["failure_type"],
        data["failed_step"],
        data["error"],
        data["input_version"],
        payload,
    )
    with transaction(db_path) as connection:
        connection.execute(
            """INSERT OR IGNORE INTO incidents
               (id, incident_id, timestamp, failure_type, failed_step, error, input_version, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            values,
        )
        stored = connection.execute(
            "SELECT payload FROM incidents WHERE id = ?", (incident_id,)
        ).fetchone()
        if stored is None or stored["payload"] != payload:
            raise ValueError(f"incident ID {incident_id!r} already has different data")
    return incident_id


def _attempt_index(connection: sqlite3.Connection, incident_id: str) -> int:
    return int(connection.execute(
        "SELECT COALESCE(MAX(attempt_index), -1) + 1 FROM attempts WHERE incident_id = ?",
        (incident_id,),
    ).fetchone()[0])


def _insert_attempt(
    connection: sqlite3.Connection,
    incident_id: str,
    index: int,
    tool: str,
    args_json: str,
    status: str,
    error: str | None,
    created_at: str,
    attempt_id: str | None = None,
) -> str:
    attempt_id = attempt_id or str(uuid4())
    connection.execute(
        """INSERT INTO attempts
           (attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (incident_id, attempt_index) DO UPDATE SET
             tool=excluded.tool, args_json=excluded.args_json, status=excluded.status,
             error=excluded.error, created_at=excluded.created_at""",
        (attempt_id, incident_id, index, tool, args_json, status, error, created_at),
    )
    return attempt_id


def record_attempt(
    incident_id: str,
    tool: str,
    args: Mapping[str, Any] | None,
    status: str,
    error: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    """Record one tool attempt and return its ID."""
    normalized_status = str(status).upper()
    if normalized_status not in {"WORKED", "FAILED", "PARTIAL", "SKIPPED"}:
        raise ValueError("attempt status is invalid")
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        raise TypeError("attempt args must be a mapping")
    with transaction(db_path) as connection:
        index = _attempt_index(connection, incident_id)
        return _insert_attempt(
            connection, incident_id, index, tool,
            json.dumps(args, sort_keys=True, separators=(",", ":")),
            normalized_status, error, _now(),
        )


def get_failed_tools(failure_type: str, db_path: str | Path = DEFAULT_DB_PATH) -> set[str]:
    with transaction(db_path) as connection:
        rows = connection.execute(
            """SELECT DISTINCT a.tool FROM attempts a JOIN incidents i ON i.id = a.incident_id
               WHERE i.failure_type = ? AND a.status = 'FAILED' ORDER BY a.tool""",
            (failure_type,),
        ).fetchall()
    return {str(row["tool"]) for row in rows}


def is_tool_blocked(
    failure_type: str, tool: str, db_path: str | Path = DEFAULT_DB_PATH
) -> bool:
    return tool in get_failed_tools(failure_type, db_path)


def record_approval_event(
    plan_id: str,
    event: str,
    note: str,
    input_version: str,
    incident_id: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    with transaction(db_path) as connection:
        cursor = connection.execute(
            """INSERT INTO approval_events
               (plan_id, incident_id, event, note, input_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (plan_id, incident_id, event.upper(), str(note), input_version, _now()),
        )
        return str(cursor.lastrowid)


def _outcome_attempt(item: Any) -> tuple[str, dict[str, Any], str, str | None]:
    action = _field(item, "action", item)
    tool = str(_field(action, "tool", ""))
    args = _field(action, "args", {}) or {}
    status = str(_field(item, "status", _field(item, "outcome", ""))).upper()
    details = _field(item, "details", _field(item, "error"))
    if status not in {"WORKED", "FAILED", "PARTIAL", "SKIPPED"}:
        raise ValueError("attempt status is invalid")
    if not isinstance(args, Mapping):
        raise TypeError("attempt args must be a mapping")
    return tool, dict(args), status, str(details) if details else None


def record_outcome(outcome: Any, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Atomically store an outcome and replace its ordered action-attempt snapshot."""
    incident_id = str(_field(outcome, "incident_id"))
    status = str(_field(outcome, "status")).upper()
    seconds = float(_field(outcome, "seconds_to_recover"))
    if status not in {"WORKED", "FAILED", "PARTIAL"} or seconds < 0:
        raise ValueError("outcome status or recovery duration is invalid")
    note = str(_field(outcome, "approver_note", "") or "")
    attempts = [_outcome_attempt(item) for item in (_field(outcome, "attempted_actions", []) or [])]
    recorded_at = _now()
    with transaction(db_path) as connection:
        connection.execute(
            """INSERT INTO outcomes (incident_id, status, seconds_to_recover, approver_note, recorded_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT (incident_id) DO UPDATE SET
               status=excluded.status, seconds_to_recover=excluded.seconds_to_recover,
               approver_note=excluded.approver_note, recorded_at=excluded.recorded_at""",
            (incident_id, status, seconds, note, recorded_at),
        )
        connection.execute("DELETE FROM attempts WHERE incident_id = ?", (incident_id,))
        for index, (tool, args, attempt_status, error) in enumerate(attempts):
            stable_id = str(uuid5(NAMESPACE_URL, f"dataguardian:{incident_id}:{index}"))
            _insert_attempt(
                connection, incident_id, index, tool,
                json.dumps(args, sort_keys=True, separators=(",", ":")),
                attempt_status, error, recorded_at, stable_id,
            )


def get_outcome(incident_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    with transaction(db_path) as connection:
        outcome = connection.execute("SELECT * FROM outcomes WHERE incident_id = ?", (incident_id,)).fetchone()
        if outcome is None:
            return None
        attempts = connection.execute(
            "SELECT * FROM attempts WHERE incident_id = ? ORDER BY attempt_index", (incident_id,)
        ).fetchall()
    result = dict(outcome)
    result["attempted_actions"] = [
        {
            "attempt_id": row["attempt_id"], "attempt_index": row["attempt_index"],
            "tool": row["tool"], "args": json.loads(row["args_json"]),
            "status": row["status"], "error": row["error"], "created_at": row["created_at"],
        }
        for row in attempts
    ]
    return result


def save_prevention_rule(
    failure_type: str, rule_text: str, rule_id: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    rule_id = rule_id or str(uuid4())
    with transaction(db_path) as connection:
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='prevention_rules'"
        ).fetchone()
        definition = str(schema["sql"] or "") if schema else ""
        proposed_status = "proposed" if "'proposed'" in definition else "PROPOSED"
        connection.execute(
            """INSERT OR IGNORE INTO prevention_rules
               (rule_id, failure_type, rule_text, status, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (rule_id, failure_type, rule_text, proposed_status, _now()),
        )
        row = connection.execute(
            "SELECT rule_id FROM prevention_rules WHERE failure_type = ? AND rule_text = ?",
            (failure_type, rule_text),
        ).fetchone()
    if row is None:
        raise ValueError("rule ID already exists with different rule content")
    return str(row["rule_id"])


def count_distinct_incidents(failure_type: str, db_path: str | Path = DEFAULT_DB_PATH) -> int:
    with transaction(db_path) as connection:
        return int(connection.execute(
            "SELECT COUNT(DISTINCT id) FROM incidents WHERE failure_type = ?", (failure_type,)
        ).fetchone()[0])


def claim_reflection_request(
    failure_type: str, threshold_bucket: int, incident_count: int,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> tuple[bool, str | None]:
    with transaction(db_path) as connection:
        row = connection.execute(
            "SELECT status, rule_id FROM reflection_requests WHERE failure_type = ? AND threshold_bucket = ?",
            (failure_type, threshold_bucket),
        ).fetchone()
        if row and row["status"] == "COMPLETED":
            return False, str(row["rule_id"])
        if row and row["status"] == "PENDING":
            return False, None
        connection.execute(
            """INSERT INTO reflection_requests
               (failure_type, threshold_bucket, incident_count, status, requested_at)
               VALUES (?, ?, ?, 'PENDING', ?)
               ON CONFLICT (failure_type, threshold_bucket) DO UPDATE SET
               incident_count=excluded.incident_count, status='PENDING', rule_id=NULL,
               requested_at=excluded.requested_at, completed_at=NULL, error=NULL""",
            (failure_type, threshold_bucket, incident_count, _now()),
        )
    return True, None


def complete_reflection_request(
    failure_type: str, threshold_bucket: int, rule_text: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> str:
    with transaction(db_path) as connection:
        request = connection.execute(
            "SELECT status, rule_id FROM reflection_requests WHERE failure_type = ? AND threshold_bucket = ?",
            (failure_type, threshold_bucket),
        ).fetchone()
        if request is None:
            raise KeyError("reflection request does not exist")
        if request["status"] == "COMPLETED":
            return str(request["rule_id"])
        if request["status"] != "PENDING":
            raise ValueError("reflection request is not pending")
        rule_id = str(uuid4())
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='prevention_rules'"
        ).fetchone()
        definition = str(schema["sql"] or "") if schema else ""
        proposed_status = "proposed" if "'proposed'" in definition else "PROPOSED"
        connection.execute(
            """INSERT OR IGNORE INTO prevention_rules
               (rule_id, failure_type, rule_text, status, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (rule_id, failure_type, rule_text, proposed_status, _now()),
        )
        rule = connection.execute(
            "SELECT rule_id FROM prevention_rules WHERE failure_type = ? AND rule_text = ?",
            (failure_type, rule_text),
        ).fetchone()
        rule_id = str(rule["rule_id"])
        connection.execute(
            """UPDATE reflection_requests SET status='COMPLETED', rule_id=?, completed_at=?, error=NULL
               WHERE failure_type=? AND threshold_bucket=?""",
            (rule_id, _now(), failure_type, threshold_bucket),
        )
    return rule_id


def fail_reflection_request(
    failure_type: str, threshold_bucket: int, error: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> None:
    with transaction(db_path) as connection:
        cursor = connection.execute(
            """UPDATE reflection_requests SET status='FAILED', error=?
               WHERE failure_type=? AND threshold_bucket=? AND status='PENDING'""",
            (error, failure_type, threshold_bucket),
        )
        if cursor.rowcount == 0:
            raise ValueError("reflection request is not pending")


def get_reflection_request(
    failure_type: str, threshold_bucket: int, db_path: str | Path = DEFAULT_DB_PATH
) -> dict[str, Any] | None:
    with transaction(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM reflection_requests WHERE failure_type=? AND threshold_bucket=?",
            (failure_type, threshold_bucket),
        ).fetchone()
    return dict(row) if row else None


def accept_rule(rule_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    with transaction(db_path) as connection:
        row = connection.execute("SELECT status FROM prevention_rules WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            raise KeyError(f"prevention rule {rule_id!r} does not exist")
        if str(row["status"]).upper() == "ACCEPTED":
            return
        dismissed = connection.execute(
            "SELECT 1 FROM prevention_rule_events WHERE rule_id=? AND event='DISMISSED'",
            (rule_id,),
        ).fetchone()
        if dismissed is not None:
            raise ValueError(f"prevention rule {rule_id!r} was dismissed")
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='prevention_rules'"
        ).fetchone()
        definition = str(schema["sql"] or "") if schema else ""
        accepted_status = "accepted" if "'proposed'" in definition else "ACCEPTED"
        connection.execute(
            "UPDATE prevention_rules SET status=?, accepted_at=? WHERE rule_id=?",
            (accepted_status, _now(), rule_id),
        )
        connection.execute(
            "INSERT OR IGNORE INTO prevention_rule_events VALUES (?, ?, 'ACCEPTED', ?)",
            (str(uuid4()), rule_id, _now()),
        )


def dismiss_rule(rule_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    with transaction(db_path) as connection:
        row = connection.execute("SELECT status FROM prevention_rules WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            raise KeyError(f"prevention rule {rule_id!r} does not exist")
        if str(row["status"]).upper() == "ACCEPTED":
            raise ValueError(f"prevention rule {rule_id!r} is already accepted")
        connection.execute(
            "INSERT OR IGNORE INTO prevention_rule_events VALUES (?, ?, 'DISMISSED', ?)",
            (str(uuid4()), rule_id, _now()),
        )


def _list_rules(
    status: str | None, failure_type: str | None, db_path: str | Path
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    parameters: list[str] = []
    if status:
        clauses.append("UPPER(status) = ?")
        parameters.append(status.upper())
    if failure_type is not None:
        clauses.append("failure_type = ?")
        parameters.append(failure_type)
    query = "SELECT * FROM prevention_rules"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY created_at, rule_id"
    with transaction(db_path) as connection:
        rows = connection.execute(query, parameters).fetchall()
        result = [dict(row) for row in rows]
        if status and status.upper() == "PROPOSED":
            dismissed = {
                row[0] for row in connection.execute(
                    "SELECT rule_id FROM prevention_rule_events WHERE event='DISMISSED'"
                ).fetchall()
            }
            result = [item for item in result if item["rule_id"] not in dismissed]
    return result


def list_proposed_rules(failure_type: str | None = None, db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    return _list_rules("PROPOSED", failure_type, db_path)


def list_accepted_rules(failure_type: str | None = None, db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    return _list_rules("ACCEPTED", failure_type, db_path)


def get_approval_events(plan_id: str, db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    with transaction(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM approval_events WHERE plan_id=? ORDER BY created_at, event_id", (plan_id,)
        ).fetchall()
    return [dict(row) for row in rows]


class Ledger:
    """Repository facade used by the orchestrator and its typed plan lifecycle."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        connection = connect(self.db_path)
        connection.close()

    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def record_incident(self, incident: Incident) -> None:
        record_incident(incident, self.db_path)

    def save_pending_plan(
        self, incident: Incident, plan_id: str, plan: Plan,
        input_hash: str, memory_enabled: bool,
    ) -> None:
        self.record_incident(incident)
        plan_json = canonical_json(plan.model_dump(mode="json"))
        now = _now()
        with transaction(self.db_path) as connection:
            if connection.execute("SELECT 1 FROM pending_plans WHERE plan_id=?", (plan_id,)).fetchone():
                raise LedgerError("A plan ID cannot be reused")
            stale = connection.execute("SELECT plan_id FROM pending_plans WHERE status='pending' AND input_hash<>?", (input_hash,)).fetchall()
            connection.execute("UPDATE pending_plans SET status='invalidated', updated_at=? WHERE status='pending' AND input_hash<>?", (now, input_hash))
            for row in stale:
                connection.execute(
                    "INSERT INTO approval_events (plan_id, event, note, created_at) VALUES (?, 'INVALIDATED', ?, ?)",
                    (row["plan_id"], "Input or memory mode changed", now),
                )
            connection.execute(
                """INSERT INTO pending_plans
                   (plan_id, incident_id, input_hash, memory_enabled, plan_json, plan_hash, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                (plan_id, incident.id, input_hash, int(memory_enabled), plan_json, _digest(plan_json), now, now),
            )

    def load_plan(self, plan_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT p.*, i.payload AS incident_json FROM pending_plans p
                   JOIN incidents i ON i.id=p.incident_id WHERE p.plan_id=?""",
                (plan_id,),
            ).fetchone()
        if row is None:
            raise PlanNotFoundError(f"No saved plan exists for ID {plan_id}")
        return dict(row)

    def claim_plan(self, plan_id: str, input_hash: str, memory_enabled: bool, note: str) -> dict[str, Any]:
        stale = False
        with transaction(self.db_path) as connection:
            row = connection.execute(
                """SELECT p.*, i.payload AS incident_json FROM pending_plans p
                   JOIN incidents i ON i.id=p.incident_id WHERE p.plan_id=?""",
                (plan_id,),
            ).fetchone()
            if row is None:
                raise PlanNotFoundError(f"No saved plan exists for ID {plan_id}")
            if row["status"] == "completed":
                return {"status": "completed", "result_json": row["result_json"]}
            if row["status"] != "pending":
                raise PlanNotPendingError(f"This plan is {row['status']} and cannot be approved")
            plan_data = json.loads(row["plan_json"])
            stale = (
                row["input_hash"] != input_hash
                or bool(row["memory_enabled"]) != memory_enabled
                or _digest(canonical_json(plan_data)) != row["plan_hash"]
            )
            if stale:
                connection.execute("UPDATE pending_plans SET status='invalidated', updated_at=? WHERE plan_id=?", (_now(), plan_id))
                connection.execute(
                    "INSERT INTO approval_events (plan_id, incident_id, event, note, created_at) VALUES (?, ?, 'INVALIDATED', ?, ?)",
                    (plan_id, row["incident_id"], "Input version, memory mode, or saved plan changed", _now()),
                )
            else:
                connection.execute("UPDATE pending_plans SET status='executing', updated_at=? WHERE plan_id=?", (_now(), plan_id))
                connection.execute(
                    "INSERT INTO approval_events (plan_id, incident_id, event, note, created_at) VALUES (?, ?, 'APPROVED', ?, ?)",
                    (plan_id, row["incident_id"], note, _now()),
                )
                return dict(row)
        if stale:
            raise StalePlanError("The saved plan is stale or has been modified")
        raise LedgerError("Unable to claim the pending plan")

    def complete_plan(self, plan_id: str, result_json: str) -> None:
        with transaction(self.db_path) as connection:
            cursor = connection.execute(
                "UPDATE pending_plans SET status='completed', result_json=?, updated_at=? WHERE plan_id=? AND status='executing'",
                (result_json, _now(), plan_id),
            )
            if cursor.rowcount != 1:
                raise PlanNotPendingError("Only an executing plan can be completed")
            connection.execute(
                "INSERT INTO approval_events (plan_id, event, note, created_at) VALUES (?, 'COMPLETED', '', ?)",
                (plan_id, _now()),
            )

    def update_completed_result(self, plan_id: str, result_json: str) -> None:
        with transaction(self.db_path) as connection:
            cursor = connection.execute(
                "UPDATE pending_plans SET result_json=?, updated_at=? WHERE plan_id=? AND status='completed'",
                (result_json, _now(), plan_id),
            )
            if cursor.rowcount != 1:
                raise PlanNotPendingError("Only a completed plan result can be updated")

    def reject_plan(self, plan_id: str, note: str) -> None:
        with transaction(self.db_path) as connection:
            row = connection.execute("SELECT incident_id FROM pending_plans WHERE plan_id=? AND status='pending'", (plan_id,)).fetchone()
            if row is None:
                raise PlanNotPendingError("Only a pending plan can be rejected")
            connection.execute("UPDATE pending_plans SET status='rejected', updated_at=? WHERE plan_id=?", (_now(), plan_id))
            connection.execute(
                "INSERT INTO approval_events (plan_id, incident_id, event, note, created_at) VALUES (?, ?, 'REJECTED', ?, ?)",
                (plan_id, row["incident_id"], note, _now()),
            )

    def invalidate_pending_plans(self, note: str) -> None:
        with transaction(self.db_path) as connection:
            rows = connection.execute("SELECT plan_id FROM pending_plans WHERE status='pending'").fetchall()
            connection.execute("UPDATE pending_plans SET status='invalidated', updated_at=? WHERE status='pending'", (_now(),))
            for row in rows:
                connection.execute(
                    "INSERT INTO approval_events (plan_id, event, note, created_at) VALUES (?, 'INVALIDATED', ?, ?)",
                    (row["plan_id"], note, _now()),
                )

    def record_attempt(self, incident: Incident, tool: str, status: str, details: str) -> None:
        record_attempt(incident.id, tool, {}, status, details or None, self.db_path)

    def has_failed_tool(self, failure_type: str, tool: str) -> bool:
        return is_tool_blocked(failure_type, tool, self.db_path)

    def save_retention_payload(self, incident_id: str, payload: dict[str, Any]) -> None:
        with transaction(self.db_path) as connection:
            encoded = canonical_json(payload)
            connection.execute(
                "INSERT OR IGNORE INTO retention_records (incident_id, payload, status) VALUES (?, ?, 'pending')",
                (incident_id, encoded),
            )
            row = connection.execute("SELECT payload, status FROM retention_records WHERE incident_id=?", (incident_id,)).fetchone()
            if row["payload"] != encoded and row["status"] == "pending":
                connection.execute("UPDATE retention_records SET payload=? WHERE incident_id=?", (encoded, incident_id))
            elif row["payload"] != encoded and row["status"] == "in_progress":
                raise LedgerError("A retention record cannot change while it is being sent")

    def claim_retention(self, incident_id: str) -> bool:
        with transaction(self.db_path) as connection:
            cursor = connection.execute(
                "UPDATE retention_records SET status='in_progress', last_error='' WHERE incident_id=? AND status='pending'",
                (incident_id,),
            )
            return cursor.rowcount == 1

    def finish_retention(self, incident_id: str, error: str | None = None) -> None:
        status = "pending" if error is not None else "retained"
        with transaction(self.db_path) as connection:
            cursor = connection.execute(
                "UPDATE retention_records SET status=?, last_error=? WHERE incident_id=? AND status='in_progress'",
                (status, error or "", incident_id),
            )
            if cursor.rowcount != 1:
                raise LedgerError("No in-progress retention attempt exists")

    def load_retention_payload(self, incident_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT payload FROM retention_records WHERE incident_id=?", (incident_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def count_incidents(self, failure_type: str) -> int:
        return count_distinct_incidents(failure_type, self.db_path)

    def save_rule_proposal(self, failure_type: str, rule_text: str) -> str:
        return save_prevention_rule(failure_type, rule_text, db_path=self.db_path)

    def find_rule(self, failure_type: str) -> dict[str, Any] | None:
        rules = _list_rules(None, failure_type, self.db_path)
        if not rules:
            return None
        rules.sort(key=lambda item: (str(item["status"]).upper() != "ACCEPTED", item["created_at"]))
        result = dict(rules[-1])
        result["status"] = str(result["status"]).lower()
        return result

    def accept_rule(self, rule_id: str) -> bool:
        current = self.get_rule(rule_id)
        if current is None or str(current["status"]).lower() == "accepted":
            return False
        accept_rule(rule_id, self.db_path)
        return True

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM prevention_rules WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["status"] = str(result["status"]).lower()
        return result

    def list_rules(self, status: str | None = None) -> list[dict[str, Any]]:
        normalized = status.upper() if status else None
        rules = _list_rules(normalized, None, self.db_path)
        for rule in rules:
            rule["status"] = str(rule["status"]).lower()
        return rules