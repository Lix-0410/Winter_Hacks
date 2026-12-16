"""SQLite + JSON persistence for wedding events and seating plans."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from src.config import DATA_DIR, DEFAULT_DB_PATH
from src.models import SeatingPlan, WeddingEvent


class SeatingRepository:
    """Stores WeddingEvent instances and versioned SeatingPlans in SQLite and JSON."""

    def __init__(self, db_path: Path | None = None, json_dir: Path | None = None) -> None:
        self.db_path = db_path or DEFAULT_DB_PATH
        self.json_dir = json_dir or DATA_DIR
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.json_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS plans (
                    event_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (event_id, revision)
                )
                """
            )
            conn.commit()

    def save_event(self, event: WeddingEvent) -> None:
        payload = event.model_dump_json(indent=2)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO events (id, name, payload, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    payload = excluded.payload,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (event.id, event.name, payload),
            )
            conn.commit()
        (self.json_dir / f"{event.id}.event.json").write_text(payload, encoding="utf-8")

    def get_event(self, event_id: str) -> WeddingEvent | None:
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM events WHERE id = ?", (event_id,)).fetchone()
        if row:
            return WeddingEvent.model_validate_json(row[0])

        json_path = self.json_dir / f"{event_id}.event.json"
        if json_path.exists():
            return WeddingEvent.model_validate_json(json_path.read_text(encoding="utf-8"))
        return None

    def list_events(self) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, name FROM events ORDER BY updated_at DESC").fetchall()
        return [{"id": r[0], "name": r[1]} for r in rows]

    def save_plan(self, plan: SeatingPlan) -> None:
        payload = plan.model_dump_json(indent=2)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO plans (event_id, revision, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(event_id, revision) DO UPDATE SET
                    payload = excluded.payload
                """,
                (plan.event_id, plan.revision, payload),
            )
            conn.commit()
        (self.json_dir / f"{plan.event_id}.plan.json").write_text(payload, encoding="utf-8")

    def delete_plans(self, event_id: str) -> None:
        """Delete all stored plan revisions for an event from SQLite and JSON."""
        with self._connect() as conn:
            conn.execute("DELETE FROM plans WHERE event_id = ?", (event_id,))
        json_path = self.json_dir / f"{event_id}.plan.json"
        if json_path.exists():
            json_path.unlink()

    def get_latest_plan(self, event_id: str) -> SeatingPlan | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM plans WHERE event_id = ? ORDER BY revision DESC LIMIT 1",
                (event_id,),
            ).fetchone()
        if row:
            return SeatingPlan.model_validate_json(row[0])

        json_path = self.json_dir / f"{event_id}.plan.json"
        if json_path.exists():
            return SeatingPlan.model_validate(json.loads(json_path.read_text(encoding="utf-8")))
        return None
