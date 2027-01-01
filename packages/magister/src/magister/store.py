"""`magister.db`: sessions, the operation journal and the chat cursor.

The database lives in the private state dir, never in the clone. One
Magister process owns it (see `Workspace.lock`).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class Status(StrEnum):
    RUNNING = "running"
    PLAN_REVIEW = "plan_review"
    BLOCKED = "blocked"
    ENVIRONMENT = "environment"
    CONFLICT_REVIEW = "conflict_review"
    INTEGRATION = "integration"
    PR_OPEN = "pr_open"
    ADDRESSING = "addressing"
    ABORTED = "aborted"
    FAILED = "failed"


# Sessions that occupy Faber in the sandbox: only one at a time.
ACTIVE = frozenset(
    {
        Status.RUNNING,
        Status.PLAN_REVIEW,
        Status.BLOCKED,
        Status.ENVIRONMENT,
        Status.CONFLICT_REVIEW,
        Status.INTEGRATION,
    }
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    ticket_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE,
    pr_branch TEXT NOT NULL,
    pr_url TEXT,
    pr_number INTEGER,
    status TEXT NOT NULL,
    context_bundle_json TEXT,
    channel_id TEXT NOT NULL DEFAULT '',
    thread_id TEXT NOT NULL DEFAULT '',
    auto_rejects INTEGER NOT NULL DEFAULT 0,
    last_status_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operations (
    key TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    state TEXT NOT NULL,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class StoreError(RuntimeError):
    pass


@dataclass(frozen=True)
class Session:
    ticket_id: str
    session_id: str
    pr_branch: str
    status: Status
    pr_url: str | None = None
    pr_number: int | None = None
    context_bundle_json: str | None = None
    channel_id: str = ""
    thread_id: str = ""
    auto_rejects: int = 0
    last_status_json: str | None = None
    created_at: str = ""
    updated_at: str = ""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path) -> None:
        if str(path) != ":memory:":
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Agent tools run on worker threads; `Magister.lock` serializes them.
        self._db = sqlite3.connect(
            str(path), isolation_level=None, check_same_thread=False
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # ---------------------------------------------------------- sessions

    def get(self, ticket_id: str) -> Session | None:
        row = self._db.execute(
            "SELECT * FROM sessions WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        return _session(row) if row else None

    def active(self) -> Session | None:
        marks = ",".join("?" * len(ACTIVE))
        row = self._db.execute(
            f"SELECT * FROM sessions WHERE status IN ({marks}) "  # nosec B608
            "ORDER BY created_at LIMIT 1",
            tuple(ACTIVE),
        ).fetchone()
        return _session(row) if row else None

    def all(self) -> list[Session]:
        rows = self._db.execute(
            "SELECT * FROM sessions ORDER BY created_at"
        ).fetchall()
        return [_session(r) for r in rows]

    def create(
        self,
        ticket_id: str,
        session_id: str,
        pr_branch: str,
        channel_id: str,
        thread_id: str,
    ) -> Session:
        """Insert a running session; refuses duplicates and a busy project."""
        now = _now()
        with self._tx() as db:
            if db.execute(
                "SELECT 1 FROM sessions WHERE ticket_id = ?", (ticket_id,)
            ).fetchone():
                raise StoreError(f"{ticket_id} already has a session")
            busy = self.active()
            if busy is not None:
                raise StoreError(
                    f"project busy: {busy.ticket_id} is {busy.status}"
                )
            db.execute(
                "INSERT INTO sessions (ticket_id, session_id, pr_branch, "
                "status, channel_id, thread_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ticket_id,
                    session_id,
                    pr_branch,
                    Status.RUNNING,
                    channel_id,
                    thread_id,
                    now,
                    now,
                ),
            )
        session = self.get(ticket_id)
        assert session is not None
        return session

    _FIELDS = frozenset(
        {
            "status",
            "pr_url",
            "pr_number",
            "context_bundle_json",
            "auto_rejects",
            "last_status_json",
            "channel_id",
            "thread_id",
        }
    )

    def update(self, ticket_id: str, **fields: Any) -> Session:
        unknown = set(fields) - self._FIELDS
        if unknown:
            raise StoreError(f"unknown session fields: {sorted(unknown)}")
        if not fields:
            session = self.get(ticket_id)
            if session is None:
                raise StoreError(f"no session for {ticket_id}")
            return session
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [
            str(v) if isinstance(v, Status) else v for v in fields.values()
        ]
        with self._tx() as db:
            cursor = db.execute(
                f"UPDATE sessions SET {assignments}, updated_at = ? "  # nosec B608
                "WHERE ticket_id = ?",
                (*values, _now(), ticket_id),
            )
            if cursor.rowcount != 1:
                raise StoreError(f"no session for {ticket_id}")
        session = self.get(ticket_id)
        assert session is not None
        return session

    def delete(self, ticket_id: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM sessions WHERE ticket_id = ?", (ticket_id,))
            db.execute(
                "DELETE FROM operations WHERE ticket_id = ?", (ticket_id,)
            )

    # ------------------------------------------------- operation journal

    def operation(self, key: str) -> tuple[str, Any] | None:
        """(state, result) of a journaled side effect, if any."""
        row = self._db.execute(
            "SELECT state, result_json FROM operations WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return row["state"], result

    def begin(self, key: str, ticket_id: str) -> None:
        now = _now()
        with self._tx() as db:
            db.execute(
                "INSERT INTO operations (key, ticket_id, state, created_at, "
                "updated_at) VALUES (?, ?, 'started', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET "
                "updated_at = excluded.updated_at",
                (key, ticket_id, now, now),
            )

    def finish(self, key: str, result: Any = None) -> None:
        with self._tx() as db:
            db.execute(
                "UPDATE operations SET state = 'done', result_json = ?, "
                "updated_at = ? WHERE key = ?",
                (json.dumps(result), _now(), key),
            )

    # -------------------------------------------------------------- meta

    def meta(self, key: str) -> str | None:
        row = self._db.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def delete_meta(self, key: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM meta WHERE key = ?", (key,))


def _session(row: sqlite3.Row) -> Session:
    data = dict(row)
    data["status"] = Status(data["status"])
    return Session(**data)
