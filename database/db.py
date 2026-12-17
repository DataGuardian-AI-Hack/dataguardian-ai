"""SQLite connection and schema management for the local safety ledger."""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Iterator


DEFAULT_DB_PATH = Path("data/dataguardian.db")
DB_PATH = DEFAULT_DB_PATH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY,
    incident_id TEXT,
    timestamp TEXT,
    failure_type TEXT,
    failed_step TEXT,
    error TEXT,
    input_version TEXT,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS pending_plans (
    plan_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id),
    input_hash TEXT NOT NULL,
    memory_enabled INTEGER NOT NULL CHECK (memory_enabled IN (0, 1)),
    plan_json TEXT NOT NULL,
    plan_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'executing', 'completed', 'rejected', 'invalidated')),
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    incident_id TEXT,
    event TEXT NOT NULL,
    note TEXT NOT NULL,
    input_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    attempt_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id),
    attempt_index INTEGER NOT NULL CHECK (attempt_index >= 0),
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'PARTIAL', 'SKIPPED')),
    error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (incident_id, attempt_index)
);
CREATE TABLE IF NOT EXISTS outcomes (
    incident_id TEXT PRIMARY KEY REFERENCES incidents(id),
    status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'PARTIAL')),
    seconds_to_recover REAL NOT NULL CHECK (seconds_to_recover >= 0),
    approver_note TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS retention_records (
    incident_id TEXT PRIMARY KEY REFERENCES incidents(id),
    payload TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'in_progress', 'retained')),
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS prevention_rules (
    rule_id TEXT PRIMARY KEY,
    failure_type TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    accepted_at TEXT,
    UNIQUE (failure_type, rule_text)
);
CREATE TABLE IF NOT EXISTS prevention_rule_events (
    event_id TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL REFERENCES prevention_rules(rule_id),
    event TEXT NOT NULL CHECK (event IN ('ACCEPTED', 'DISMISSED')),
    created_at TEXT NOT NULL,
    UNIQUE (rule_id, event)
);
CREATE TABLE IF NOT EXISTS reflection_requests (
    failure_type TEXT NOT NULL,
    threshold_bucket INTEGER NOT NULL CHECK (threshold_bucket > 0),
    incident_count INTEGER NOT NULL CHECK (incident_count > 0),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED')),
    rule_id TEXT REFERENCES prevention_rules(rule_id),
    requested_at TEXT NOT NULL,
    completed_at TEXT,
    error TEXT,
    PRIMARY KEY (failure_type, threshold_bucket),
    CHECK ((status = 'COMPLETED' AND rule_id IS NOT NULL) OR
           (status != 'COMPLETED' AND rule_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_attempts_status_incident ON attempts(status, incident_id);
CREATE INDEX IF NOT EXISTS idx_approval_events_plan ON approval_events(plan_id, created_at);
CREATE INDEX IF NOT EXISTS idx_prevention_rules_status_failure ON prevention_rules(status, failure_type);
"""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}


def _add_missing_columns(
    connection: sqlite3.Connection, table: str, definitions: dict[str, str]
) -> None:
    columns = _columns(connection, table)
    for name, definition in definitions.items():
        if name not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _migrate_incidents(connection: sqlite3.Connection) -> None:
    _add_missing_columns(
        connection,
        "incidents",
        {
            "id": "TEXT",
            "incident_id": "TEXT",
            "timestamp": "TEXT",
            "failure_type": "TEXT",
            "failed_step": "TEXT",
            "error": "TEXT",
            "input_version": "TEXT",
            "payload": "TEXT",
        },
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_id ON incidents(id)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_incident_id ON incidents(incident_id)"
    )
    rows = connection.execute("SELECT rowid, * FROM incidents").fetchall()
    fields = ("timestamp", "failure_type", "failed_step", "error", "input_version")
    for row in rows:
        incident_id = row["incident_id"] or row["id"]
        if not incident_id:
            continue
        values = {name: row[name] for name in fields}
        payload = row["payload"]
        if payload:
            try:
                parsed = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                parsed = {}
            for name in fields:
                if values[name] is None:
                    values[name] = parsed.get(name)
        if not payload and all(values[name] is not None for name in fields):
            payload = json.dumps(
                {"id": incident_id, **values}, sort_keys=True, separators=(",", ":")
            )
        connection.execute(
            """UPDATE incidents SET id = ?, incident_id = ?, timestamp = ?,
               failure_type = ?, failed_step = ?, error = ?, input_version = ?, payload = ?
               WHERE rowid = ?""",
            (
                row["id"] or incident_id,
                incident_id,
                values["timestamp"],
                values["failure_type"],
                values["failed_step"],
                values["error"],
                values["input_version"],
                payload,
                row["rowid"],
            ),
        )


def _migrate_approval_events(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='approval_events'"
    ).fetchone()
    definition = str(row["sql"] or "") if row else ""
    columns = _columns(connection, "approval_events")
    if "event_id" in columns and "INTEGER" in definition.upper() and "CHECK" not in definition.upper():
        return

    connection.execute(
        """CREATE TABLE IF NOT EXISTS approval_events_unified (
           event_id INTEGER PRIMARY KEY AUTOINCREMENT,
           plan_id TEXT NOT NULL,
           incident_id TEXT,
           event TEXT NOT NULL,
           note TEXT NOT NULL,
           input_version TEXT NOT NULL DEFAULT '',
           created_at TEXT NOT NULL)"""
    )
    if row:
        available = _columns(connection, "approval_events")
        selected = {
            name: name if name in available else default
            for name, default in (
                ("plan_id", "''"), ("incident_id", "NULL"), ("event", "''"),
                ("note", "''"), ("input_version", "''"), ("created_at", "''"),
            )
        }
        connection.execute(
            """INSERT INTO approval_events_unified
               (plan_id, incident_id, event, note, input_version, created_at)
               SELECT {plan_id}, {incident_id}, UPPER({event}), {note}, {input_version}, {created_at}
               FROM approval_events""".format(**selected)
        )
        connection.execute("DROP TABLE approval_events")
    connection.execute("ALTER TABLE approval_events_unified RENAME TO approval_events")


def _migrate_legacy_attempts(connection: sqlite3.Connection) -> None:
    tables = {
        str(row["name"])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "fix_attempts" not in tables:
        _migrate_attempt_constraints(connection)
        return
    columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(fix_attempts)")}
    if not {"incident_id", "tool", "status"} <= columns:
        _migrate_attempt_constraints(connection)
        return
    for index, row in enumerate(connection.execute("SELECT * FROM fix_attempts").fetchall()):
        incident_id = row["incident_id"]
        if connection.execute("SELECT 1 FROM incidents WHERE id = ?", (incident_id,)).fetchone() is None:
            continue
        attempt_index = int(connection.execute(
            "SELECT COALESCE(MAX(attempt_index), -1) + 1 FROM attempts WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()[0])
        connection.execute(
            """INSERT OR IGNORE INTO attempts
               (attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at)
               VALUES (?, ?, ?, ?, '{}', ?, ?, ?)""",
            (
                f"legacy-{row['attempt_id']}-{index}", incident_id, attempt_index,
                row["tool"], row["status"],
                row["details"] if "details" in columns else None,
                row["created_at"] if "created_at" in columns else "",
            ),
        )
    _migrate_attempt_constraints(connection)


def _migrate_attempt_constraints(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='attempts'"
    ).fetchone()
    definition = str(row["sql"] or "") if row else ""
    if "SKIPPED" in definition.upper() or not row:
        return
    connection.execute(
        """CREATE TABLE attempts_unified (
           attempt_id TEXT PRIMARY KEY,
           incident_id TEXT NOT NULL REFERENCES incidents(id),
           attempt_index INTEGER NOT NULL CHECK (attempt_index >= 0),
           tool TEXT NOT NULL,
           args_json TEXT NOT NULL DEFAULT '{}',
           status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'PARTIAL', 'SKIPPED')),
           error TEXT,
           created_at TEXT NOT NULL,
           UNIQUE (incident_id, attempt_index))"""
    )
    connection.execute(
        """INSERT INTO attempts_unified
           (attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at)
           SELECT attempt_id, incident_id, attempt_index, tool, args_json, status, error, created_at
           FROM attempts"""
    )
    connection.execute("DROP TABLE attempts")
    connection.execute("ALTER TABLE attempts_unified RENAME TO attempts")


def initialize(connection: sqlite3.Connection) -> None:
    """Create the unified schema and backfill the earlier incident/attempt layouts."""
    connection.executescript(_SCHEMA)
    _add_missing_columns(
        connection, "approval_events",
        {"incident_id": "TEXT", "input_version": "TEXT NOT NULL DEFAULT ''"},
    )
    _add_missing_columns(
        connection, "attempts",
        {
            "attempt_index": "INTEGER NOT NULL DEFAULT 0",
            "args_json": "TEXT NOT NULL DEFAULT '{}'",
            "error": "TEXT",
            "created_at": "TEXT NOT NULL DEFAULT ''",
        },
    )
    _migrate_incidents(connection)
    _migrate_approval_events(connection)
    _migrate_legacy_attempts(connection)


def connect(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open the local database and initialize its schema."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    initialize(connection)
    return connection


@contextmanager
def transaction(db_path: str | Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Run database changes atomically and roll back if an operation fails."""
    connection = connect(db_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Create or upgrade the database schema without dropping existing records."""
    connection = connect(db_path)
    connection.close()
