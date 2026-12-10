"""SQLite persistence for scheduled action sequences."""

from __future__ import annotations

import json

from ..database import Database


class ScheduleStore:
    def __init__(self, database: Database):
        self.database = database

    def initialize(self):
        with self.database.connect(write_lock=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS schedules (
                  id TEXT PRIMARY KEY,
                  name TEXT NOT NULL,
                  mode TEXT NOT NULL,
                  brand TEXT NOT NULL,
                  model TEXT NOT NULL,
                  robot_ids TEXT NOT NULL,
                  steps TEXT NOT NULL,
                  start_at TEXT NOT NULL,
                  repeat_count INTEGER NOT NULL,
                  loop_delay_seconds REAL NOT NULL DEFAULT 0,
                  enabled INTEGER NOT NULL,
                  operator TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  last_run_at TEXT,
                  last_status TEXT,
                  last_message TEXT
                )
            """)
            db.execute(
                'CREATE INDEX IF NOT EXISTS schedules_enabled ON schedules(enabled, start_at)'
            )

    def all(self) -> list[dict]:
        with self.database.connect() as db:
            rows = db.execute('SELECT * FROM schedules ORDER BY created_at DESC').fetchall()
        return [self._decode(row) for row in rows]

    def enabled(self) -> list[dict]:
        with self.database.connect() as db:
            rows = db.execute(
                'SELECT * FROM schedules WHERE enabled=1 ORDER BY created_at'
            ).fetchall()
        return [self._decode(row) for row in rows]

    def get(self, schedule_id: str) -> dict | None:
        with self.database.connect() as db:
            row = db.execute('SELECT * FROM schedules WHERE id=?', (schedule_id,)).fetchone()
        return self._decode(row) if row is not None else None

    def create(self, record: dict) -> dict:
        with self.database.connect(write_lock=True) as db:
            db.execute("""
                INSERT INTO schedules (
                  id, name, mode, brand, model, robot_ids, steps, start_at,
                  repeat_count, loop_delay_seconds, enabled, operator,
                  created_at, updated_at, last_run_at, last_status, last_message
                ) VALUES (
                  :id, :name, :mode, :brand, :model, :robot_ids, :steps, :start_at,
                  :repeat_count, :loop_delay_seconds, :enabled, :operator,
                  :created_at, :updated_at, :last_run_at, :last_status, :last_message
                )
            """, record)
        return self.get(record['id'])

    def replace(self, schedule_id: str, record: dict):
        with self.database.connect(write_lock=True) as db:
            db.execute("""
                UPDATE schedules SET
                  name=:name, mode=:mode, brand=:brand, model=:model,
                  robot_ids=:robot_ids, steps=:steps, start_at=:start_at,
                  repeat_count=:repeat_count, loop_delay_seconds=:loop_delay_seconds,
                  enabled=:enabled, operator=:operator, updated_at=:updated_at,
                  last_run_at=NULL, last_status=NULL, last_message=NULL
                WHERE id=:id
            """, {**record, 'id': schedule_id})

    def set_enabled(self, schedule_id: str, enabled: bool, *, updated_at: str):
        with self.database.connect(write_lock=True) as db:
            db.execute(
                'UPDATE schedules SET enabled=?, updated_at=? WHERE id=?',
                (1 if enabled else 0, updated_at, schedule_id),
            )

    def disable(self, schedule_id: str, *, last_status: str, last_message: str,
                updated_at: str):
        """Stop a task that has no active worker, keeping its last run metadata."""
        with self.database.connect(write_lock=True) as db:
            db.execute(
                'UPDATE schedules SET enabled=0, last_status=?, last_message=?, updated_at=? '
                'WHERE id=?',
                (last_status, last_message, updated_at, schedule_id),
            )

    def mark_run(self, schedule_id: str, *, last_run_at: str, last_status: str,
                 last_message: str | None, enabled: bool):
        with self.database.connect(write_lock=True) as db:
            db.execute("""
                UPDATE schedules SET last_run_at=?, last_status=?, last_message=?, enabled=?
                WHERE id=?
            """, (last_run_at, last_status, last_message, 1 if enabled else 0, schedule_id))

    def delete(self, schedule_id: str):
        with self.database.connect(write_lock=True) as db:
            db.execute('DELETE FROM schedules WHERE id=?', (schedule_id,))

    @staticmethod
    def _decode(row) -> dict:
        record = dict(row)
        record['robot_ids'] = json.loads(record['robot_ids'] or '[]')
        record['steps'] = json.loads(record['steps'] or '[]')
        record['enabled'] = bool(record['enabled'])
        return record
