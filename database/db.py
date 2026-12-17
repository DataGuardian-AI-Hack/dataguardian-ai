"""SQLite connection and schema helpers for local safety records."""

from pathlib import Path
import sqlite3


DEFAULT_DB_PATH = Path("data/dataguardian.db")


def connect(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open the local database, creating its parent directory when necessary."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=15, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 15000")
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    """Create the safety-ledger tables if they do not already exist."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS incidents (
            id TEXT PRIMARY KEY,
            payload TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pending_plans (
            plan_id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            input_hash TEXT NOT NULL,
            memory_enabled INTEGER NOT NULL CHECK (memory_enabled IN (0, 1)),
            plan_json TEXT NOT NULL,
            plan_hash TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('pending', 'executing', 'completed', 'rejected', 'invalidated')
            ),
            result_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS approval_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id TEXT NOT NULL,
            event TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fix_attempts (
            attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id TEXT NOT NULL,
            failure_type TEXT NOT NULL,
            tool TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('WORKED', 'FAILED', 'SKIPPED')),
            details TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS fix_attempts_failure_tool
            ON fix_attempts(failure_type, tool, status);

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
            status TEXT NOT NULL CHECK (status IN ('proposed', 'accepted')),
            created_at TEXT NOT NULL,
            accepted_at TEXT,
            UNIQUE (failure_type, rule_text)
        );
        """
    )