"""Durable incident, approval, action, and retention records."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from database.db import DEFAULT_DB_PATH, connect, initialize
from schemas import Incident, Plan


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


class Ledger:
    """Small SQLite repository; callers may pass a temporary path in tests."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        connection = connect(self.db_path)
        try:
            initialize(connection)
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def record_incident(self, incident: Incident) -> None:
        payload = canonical_json(incident.model_dump(mode="json"))
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO incidents(id, payload) VALUES (?, ?)",
                (incident.id, payload),
            )
            row = connection.execute(
                "SELECT payload FROM incidents WHERE id = ?", (incident.id,)
            ).fetchone()
            if row["payload"] != payload:
                raise LedgerError("An incident ID cannot be reused with different content")

    def save_pending_plan(
        self,
        incident: Incident,
        plan_id: str,
        plan: Plan,
        input_hash: str,
        memory_enabled: bool,
    ) -> None:
        self.record_incident(incident)
        plan_json = canonical_json(plan.model_dump(mode="json"))
        plan_hash = _digest(plan_json)
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT plan_id FROM pending_plans WHERE plan_id = ?", (plan_id,)
                ).fetchone()
                if existing:
                    raise LedgerError("A plan ID cannot be reused")

                stale_rows = connection.execute(
                    "SELECT plan_id FROM pending_plans "
                    "WHERE status = 'pending' AND input_hash <> ?",
                    (input_hash,),
                ).fetchall()
                connection.execute(
                    "UPDATE pending_plans SET status = 'invalidated', updated_at = ? "
                    "WHERE status = 'pending' AND input_hash <> ?",
                    (now, input_hash),
                )
                for row in stale_rows:
                    connection.execute(
                        "INSERT INTO approval_events(plan_id, event, note, created_at) "
                        "VALUES (?, 'invalidated', ?, ?)",
                        (row["plan_id"], "Input or memory mode changed", now),
                    )
                connection.execute(
                    """INSERT INTO pending_plans
                    (plan_id, incident_id, input_hash, memory_enabled, plan_json,
                     plan_hash, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                    (
                        plan_id,
                        incident.id,
                        input_hash,
                        int(memory_enabled),
                        plan_json,
                        plan_hash,
                        now,
                        now,
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def load_plan(self, plan_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT p.*, i.payload AS incident_json
                FROM pending_plans AS p
                JOIN incidents AS i ON i.id = p.incident_id
                WHERE p.plan_id = ?""",
                (plan_id,),
            ).fetchone()
        if row is None:
            raise PlanNotFoundError(f"No saved plan exists for ID {plan_id}")
        return dict(row)

    def claim_plan(
        self, plan_id: str, input_hash: str, memory_enabled: bool, note: str
    ) -> dict[str, Any]:
        stale = False
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    """SELECT p.*, i.payload AS incident_json
                    FROM pending_plans AS p
                    JOIN incidents AS i ON i.id = p.incident_id
                    WHERE p.plan_id = ?""",
                    (plan_id,),
                ).fetchone()
                if row is None:
                    raise PlanNotFoundError(f"No saved plan exists for ID {plan_id}")

                state = row["status"]
                if state == "completed":
                    connection.commit()
                    return {"status": state, "result_json": row["result_json"]}
                if state == "executing":
                    raise PlanNotPendingError("This plan is already claimed for execution")
                if state != "pending":
                    raise PlanNotPendingError(f"This plan is {state} and cannot be approved")

                if row["input_hash"] != input_hash or bool(row["memory_enabled"]) != memory_enabled:
                    connection.execute(
                        "UPDATE pending_plans SET status = 'invalidated', updated_at = ? "
                        "WHERE plan_id = ?",
                        (now, plan_id),
                    )
                    connection.execute(
                        "INSERT INTO approval_events(plan_id, event, note, created_at) "
                        "VALUES (?, 'invalidated', ?, ?)",
                        (plan_id, "Input version or memory mode changed", now),
                    )
                    stale = True
                    connection.commit()
                else:
                    plan_data = json.loads(row["plan_json"])
                    if _digest(canonical_json(plan_data)) != row["plan_hash"]:
                        connection.execute(
                            "UPDATE pending_plans SET status = 'invalidated', updated_at = ? "
                            "WHERE plan_id = ?",
                            (now, plan_id),
                        )
                        connection.commit()
                        stale = True
                    else:
                        connection.execute(
                            "UPDATE pending_plans SET status = 'executing', updated_at = ? "
                            "WHERE plan_id = ? AND status = 'pending'",
                            (now, plan_id),
                        )
                        connection.execute(
                            "INSERT INTO approval_events(plan_id, event, note, created_at) "
                            "VALUES (?, 'approved', ?, ?)",
                            (plan_id, note, now),
                        )
                        connection.commit()
                        return dict(row)
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
        if stale:
            raise StalePlanError("The saved plan is stale or has been modified")
        raise LedgerError("Unable to claim the pending plan")

    def complete_plan(self, plan_id: str, result_json: str) -> None:
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    """UPDATE pending_plans SET status = 'completed', result_json = ?,
                    updated_at = ? WHERE plan_id = ? AND status = 'executing'""",
                    (result_json, now, plan_id),
                )
                if cursor.rowcount != 1:
                    raise PlanNotPendingError("Only an executing plan can be completed")
                connection.execute(
                    "INSERT INTO approval_events(plan_id, event, note, created_at) "
                    "VALUES (?, 'completed', '', ?)",
                    (plan_id, now),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def update_completed_result(self, plan_id: str, result_json: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE pending_plans SET result_json = ?, updated_at = ?
                WHERE plan_id = ? AND status = 'completed'""",
                (result_json, _now(), plan_id),
            )
            if cursor.rowcount != 1:
                raise PlanNotPendingError("Only a completed plan result can be updated")

    def reject_plan(self, plan_id: str, note: str) -> None:
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    """UPDATE pending_plans SET status = 'rejected', updated_at = ?
                    WHERE plan_id = ? AND status = 'pending'""",
                    (now, plan_id),
                )
                if cursor.rowcount != 1:
                    raise PlanNotPendingError("Only a pending plan can be rejected")
                connection.execute(
                    "INSERT INTO approval_events(plan_id, event, note, created_at) "
                    "VALUES (?, 'rejected', ?, ?)",
                    (plan_id, note, now),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def invalidate_pending_plans(self, note: str) -> None:
        now = _now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                rows = connection.execute(
                    "SELECT plan_id FROM pending_plans WHERE status = 'pending'"
                ).fetchall()
                connection.execute(
                    "UPDATE pending_plans SET status = 'invalidated', updated_at = ? "
                    "WHERE status = 'pending'",
                    (now,),
                )
                for row in rows:
                    connection.execute(
                        "INSERT INTO approval_events(plan_id, event, note, created_at) "
                        "VALUES (?, 'invalidated', ?, ?)",
                        (row["plan_id"], note, now),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def record_attempt(
        self,
        incident: Incident,
        tool: str,
        status: str,
        details: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO fix_attempts
                (incident_id, failure_type, tool, status, details, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (incident.id, incident.failure_type, tool, status, details, _now()),
            )

    def has_failed_tool(self, failure_type: str, tool: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT 1 FROM fix_attempts
                WHERE failure_type = ? AND tool = ? AND status = 'FAILED' LIMIT 1""",
                (failure_type, tool),
            ).fetchone()
        return row is not None

    def save_retention_payload(self, incident_id: str, payload: dict[str, Any]) -> None:
        encoded = canonical_json(payload)
        with self._connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO retention_records
                (incident_id, payload, status) VALUES (?, ?, 'pending')""",
                (incident_id, encoded),
            )
            row = connection.execute(
                "SELECT payload, status FROM retention_records WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
            if row["payload"] != encoded and row["status"] == "pending":
                connection.execute(
                    "UPDATE retention_records SET payload = ? WHERE incident_id = ?",
                    (encoded, incident_id),
                )
            elif row["payload"] != encoded and row["status"] == "in_progress":
                raise LedgerError("A retention record cannot change while it is being sent")

    def claim_retention(self, incident_id: str) -> bool:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    """UPDATE retention_records SET status = 'in_progress', last_error = ''
                    WHERE incident_id = ? AND status = 'pending'""",
                    (incident_id,),
                )
                connection.commit()
                return cursor.rowcount == 1
            except Exception:
                connection.rollback()
                raise

    def finish_retention(self, incident_id: str, error: str | None = None) -> None:
        status = "pending" if error is not None else "retained"
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE retention_records SET status = ?, last_error = ?
                WHERE incident_id = ? AND status = 'in_progress'""",
                (status, error or "", incident_id),
            )
            if cursor.rowcount != 1:
                raise LedgerError("No in-progress retention attempt exists")

    def load_retention_payload(self, incident_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM retention_records WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def count_incidents(self, failure_type: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM incidents WHERE json_extract(payload, '$.failure_type') = ?",
                (failure_type,),
            ).fetchone()
        return int(row["count"])

    def save_rule_proposal(self, failure_type: str, rule_text: str) -> str:
        rule_id = str(uuid4())
        with self._connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO prevention_rules
                (rule_id, failure_type, rule_text, status, created_at)
                VALUES (?, ?, ?, 'proposed', ?)""",
                (rule_id, failure_type, rule_text, _now()),
            )
            row = connection.execute(
                """SELECT rule_id FROM prevention_rules
                WHERE failure_type = ? AND rule_text = ?""",
                (failure_type, rule_text),
            ).fetchone()
        return str(row["rule_id"])

    def find_rule(self, failure_type: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT * FROM prevention_rules WHERE failure_type = ?
                ORDER BY CASE status WHEN 'accepted' THEN 0 ELSE 1 END,
                         created_at DESC LIMIT 1""",
                (failure_type,),
            ).fetchone()
        return dict(row) if row else None

    def accept_rule(self, rule_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE prevention_rules SET status = 'accepted', accepted_at = ?
                WHERE rule_id = ? AND status = 'proposed'""",
                (_now(), rule_id),
            )
        return cursor.rowcount == 1

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM prevention_rules WHERE rule_id = ?", (rule_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_rules(self, status: str | None = None) -> list[dict[str, Any]]:
        if status not in {None, "proposed", "accepted"}:
            raise ValueError("Rule status must be proposed, accepted, or None")
        query = "SELECT * FROM prevention_rules"
        parameters: tuple[str, ...] = ()
        if status is not None:
            query += " WHERE status = ?"
            parameters = (status,)
        query += " ORDER BY created_at, rule_id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]