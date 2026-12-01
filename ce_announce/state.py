"""Persistent state in SQLite: which announcement went to which webhook."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS webhooks (
    webhook_id     TEXT PRIMARY KEY,   -- numeric ID from the URL (the token is never stored)
    name           TEXT NOT NULL,
    initialized_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    webhook_id    TEXT    NOT NULL REFERENCES webhooks(webhook_id),
    announce_id   INTEGER NOT NULL,
    status        TEXT    NOT NULL CHECK (status IN ('sent', 'skipped', 'failed')),
    message_id    TEXT,               -- Discord message, NULL if not editable
    announce_time TEXT,
    last_update   TEXT,               -- LAST_UPDATE the Discord message reflects
    error         TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    PRIMARY KEY (webhook_id, announce_id)
);
"""


@dataclass(frozen=True)
class Delivery:
    announce_id: int
    message_id: str
    last_update: str | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, path: Path | str) -> None:
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"{path} was created by a newer version (schema {version})")
        with self.conn:
            self.conn.executescript(_SCHEMA)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> State:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def is_initialized(self, webhook_id: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM webhooks WHERE webhook_id = ?", (webhook_id,)).fetchone()
        return row is not None

    def initialize(self, webhook_id: str, name: str, skipped: Iterable[tuple[int, str]]) -> None:
        """Register a new webhook and mark the given (id, time) announcements as already handled."""
        now = _now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO webhooks (webhook_id, name, initialized_at) VALUES (?, ?, ?)", (webhook_id, name, now)
            )
            self.conn.executemany(
                "INSERT OR IGNORE INTO deliveries (webhook_id, announce_id, status, announce_time, created_at, updated_at)"
                " VALUES (?, ?, 'skipped', ?, ?, ?)",
                [(webhook_id, announce_id, time, now, now) for announce_id, time in skipped],
            )

    def known_ids(self, webhook_id: str) -> set[int]:
        rows = self.conn.execute("SELECT announce_id FROM deliveries WHERE webhook_id = ?", (webhook_id,))
        return {row[0] for row in rows}

    def record(
        self,
        webhook_id: str,
        announce_id: int,
        status: str,
        *,
        announce_time: str | None = None,
        message_id: str | None = None,
        last_update: str | None = None,
        error: str | None = None,
    ) -> None:
        now = _now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO deliveries"
                " (webhook_id, announce_id, status, message_id, announce_time, last_update, error, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (webhook_id, announce_id) DO UPDATE SET"
                " status = excluded.status, message_id = excluded.message_id, announce_time = excluded.announce_time,"
                " last_update = excluded.last_update, error = excluded.error, updated_at = excluded.updated_at",
                (webhook_id, announce_id, status, message_id, announce_time, last_update, error, now, now),
            )

    def editable(self, webhook_id: str, since: str) -> list[Delivery]:
        """Sent messages for announcements published at or after ``since`` (ISO 8601 UTC)."""
        rows = self.conn.execute(
            "SELECT announce_id, message_id, last_update FROM deliveries"
            " WHERE webhook_id = ? AND status = 'sent' AND message_id IS NOT NULL AND announce_time >= ?"
            " ORDER BY announce_time",
            (webhook_id, since),
        )
        return [Delivery(*row) for row in rows]

    def set_last_update(self, webhook_id: str, announce_id: int, last_update: str | None, error: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE deliveries SET last_update = ?, error = ?, updated_at = ? WHERE webhook_id = ? AND announce_id = ?",
                (last_update, error, _now(), webhook_id, announce_id),
            )

    def forget_message(self, webhook_id: str, announce_id: int, reason: str) -> None:
        """Stop tracking edits for a message (e.g. it was deleted in Discord)."""
        with self.conn:
            self.conn.execute(
                "UPDATE deliveries SET message_id = NULL, error = ?, updated_at = ? WHERE webhook_id = ? AND announce_id = ?",
                (reason, _now(), webhook_id, announce_id),
            )
