"""SQLite connection and schema management."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator


DB_PATH = Path(__file__).resolve().parents[1] / "data" / "dataguardian.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    failure_type TEXT NOT NULL,
    failed_step TEXT NOT NULL,
    error TEXT NOT NULL,
    input_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    attempt_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(incident_id),
    attempt_index INTEGER NOT NULL CHECK (attempt_index >= 0),
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'PARTIAL')),
    error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (incident_id, attempt_index)
);

CREATE INDEX IF NOT EXISTS idx_attempts_status_incident
    ON attempts(status, incident_id);

CREATE TABLE IF NOT EXISTS outcomes (
    incident_id TEXT PRIMARY KEY REFERENCES incidents(incident_id),
    status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'PARTIAL')),
    seconds_to_recover REAL NOT NULL CHECK (seconds_to_recover >= 0),
    approver_note TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_events (
    event_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    incident_id TEXT REFERENCES incidents(incident_id),
    event TEXT NOT NULL CHECK (event IN ('APPROVED', 'REJECTED')),
    note TEXT NOT NULL,
    input_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_approval_events_plan
    ON approval_events(plan_id, created_at);

CREATE TABLE IF NOT EXISTS prevention_rules (
    rule_id TEXT PRIMARY KEY,
    failure_type TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PROPOSED', 'ACCEPTED')),
    created_at TEXT NOT NULL,
    accepted_at TEXT,
    UNIQUE (failure_type, rule_text)
);

CREATE INDEX IF NOT EXISTS idx_prevention_rules_accepted
    ON prevention_rules(status, failure_type);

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
"""


def connect(db_path: str | Path = DB_PATH) -> sqlite3.Connection:
    """Open a database connection and ensure its tables and indexes exist."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.executescript(_SCHEMA)
    return connection


@contextmanager
def transaction(db_path: str | Path = DB_PATH) -> Iterator[sqlite3.Connection]:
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


def initialize_database(db_path: str | Path = DB_PATH) -> None:
    """Create the database schema without changing existing records."""
    connection = connect(db_path)
    connection.close()
