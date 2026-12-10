import json
import secrets
import sqlite3
import time
from datetime import datetime

from ..brands import adapter_supported
from ..common import now
from ..database import Database
from ..snapshots import Snapshot
from .models import RobotCreate, RobotUpdate


TELEMETRY_HISTORY_LIMIT = 1000


class RobotNotFound(LookupError):
    pass


class RobotConflict(ValueError):
    pass


class RobotStore:
    """Owns device registration, the latest snapshot and its history as one unit."""

    def __init__(self, database: Database):
        self.database = database

    def initialize(self):
        with self.database.connect(write_lock=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS robots (
                  id TEXT PRIMARY KEY, number TEXT NOT NULL COLLATE NOCASE UNIQUE, name TEXT NOT NULL,
                  brand TEXT NOT NULL, model TEXT NOT NULL, ip TEXT NOT NULL, port INTEGER NOT NULL,
                  zone TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL,
                  snapshot TEXT, last_received REAL, last_attempt TEXT, last_error TEXT,
                  reported_ip TEXT
                )
            """)
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS real_endpoint ON robots(ip,port) WHERE source='real'")
            db.execute("""
                CREATE TABLE IF NOT EXISTS telemetry (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, robot_id TEXT NOT NULL,
                  received_at TEXT NOT NULL, payload TEXT NOT NULL
                )
            """)
            db.execute('CREATE INDEX IF NOT EXISTS telemetry_robot_time ON telemetry(robot_id,id DESC)')
            if 'reported_ip' not in {row['name'] for row in db.execute('PRAGMA table_info(robots)')}:
                db.execute('ALTER TABLE robots ADD COLUMN reported_ip TEXT')

    def get(self, robot_id: str):
        with self.database.connect() as db:
            row = db.execute('SELECT * FROM robots WHERE id=?', (robot_id,)).fetchone()
        if row is None:
            raise RobotNotFound(robot_id)
        return dict(row)

    def get_by_number(self, number: str):
        with self.database.connect() as db:
            row = db.execute('SELECT * FROM robots WHERE number=?', (number,)).fetchone()
        if row is None:
            raise RobotNotFound(number)
        return dict(row)

    def list(self, brand: str | None):
        with self.database.connect() as db:
            if brand:
                return db.execute('SELECT * FROM robots WHERE brand=? ORDER BY created_at DESC', (brand,)).fetchall()
            return db.execute('SELECT * FROM robots ORDER BY created_at DESC').fetchall()

    @staticmethod
    def _insert(db, registration: RobotCreate):
        robot_id = secrets.token_hex(8)
        values = (registration.number, registration.name, registration.brand, registration.model,
                  registration.ip, registration.port, registration.zone, registration.source)
        db.execute("""
            INSERT INTO robots(id,number,name,brand,model,ip,port,zone,source,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (robot_id, *values, now()))
        return robot_id

    def create(self, registration: RobotCreate):
        try:
            with self.database.connect() as db:
                return self._insert(db, registration)
        except sqlite3.IntegrityError as exc:
            raise RobotConflict('设备编号或设备 IP + 端口已存在') from exc

    def update(self, robot_id: str, data: RobotUpdate):
        fields = {key: value for key, value in (('name', data.name), ('model', data.model)) if value is not None}
        assignments = ', '.join(f'{key}=?' for key in fields)
        with self.database.connect() as db:
            if db.execute(f'UPDATE robots SET {assignments} WHERE id=?', (*fields.values(), robot_id)).rowcount == 0:
                raise RobotNotFound(robot_id)

    def delete(self, robot_id: str):
        with self.database.connect() as db:
            if db.execute('DELETE FROM robots WHERE id=?', (robot_id,)).rowcount == 0:
                raise RobotNotFound(robot_id)
            db.execute('DELETE FROM telemetry WHERE robot_id=?', (robot_id,))
        try:
            self.database.reclaim_pages()
        except sqlite3.Error:
            # The deletion has committed. Reclaiming free pages is best effort.
            pass

    def history(self, robot_id: str, limit: int):
        with self.database.connect() as db:
            db.execute('BEGIN')
            robot = db.execute('SELECT brand,model,source FROM robots WHERE id=?', (robot_id,)).fetchone()
            if robot is None:
                raise RobotNotFound(robot_id)
            rows = db.execute(
                'SELECT received_at,payload FROM telemetry WHERE robot_id=? ORDER BY id DESC LIMIT ?',
                (robot_id, limit),
            ).fetchall()
        return robot, rows

    @staticmethod
    def _write_snapshot(db, robot_id: str, snapshot: Snapshot):
        payload = snapshot.model_dump(mode='json')
        payload['health_status'] = snapshot.effective_health()
        encoded = json.dumps(payload, ensure_ascii=False)
        received_at = now()
        db.execute("""
            UPDATE robots SET snapshot=?,last_received=?,last_attempt=?,last_error=NULL WHERE id=?
        """, (encoded, time.time(), received_at, robot_id))
        db.execute('INSERT INTO telemetry(robot_id,received_at,payload) VALUES (?,?,?)',
                   (robot_id, received_at, encoded))

    def trim_telemetry_history(self):
        with self.database.connect(write_lock=True) as db:
            robot_ids = db.execute('SELECT id FROM robots').fetchall()
            removed = 0
            for row in robot_ids:
                removed += db.execute("""
                    DELETE FROM telemetry WHERE robot_id=? AND id NOT IN
                      (SELECT id FROM telemetry WHERE robot_id=? ORDER BY id DESC LIMIT ?)
                """, (row['id'], row['id'], TELEMETRY_HISTORY_LIMIT)).rowcount
        return removed

    def save_snapshot(self, robot_id: str, snapshot: Snapshot):
        with self.database.connect(write_lock=True) as db:
            if db.execute('SELECT 1 FROM robots WHERE id=?', (robot_id,)).fetchone() is None:
                return False
            self._write_snapshot(db, robot_id, snapshot)
        return True

    def save_mqtt_snapshot(self, number: str, snapshot: Snapshot, reported_ip: str | None):
        with self.database.connect(write_lock=True) as db:
            row = db.execute('SELECT id,source,brand,model,snapshot FROM robots WHERE number=?', (number,)).fetchone()
            if row is None or row['source'] != 'real' or not adapter_supported(row['brand'], row['model']):
                raise ValueError('Register the real robot before ingesting telemetry')
            if reported_ip:
                db.execute('UPDATE robots SET reported_ip=? WHERE id=?', (reported_ip, row['id']))
            if row['snapshot']:
                previous = json.loads(row['snapshot']).get('observed_at')
                if previous and snapshot.observed_at <= datetime.fromisoformat(previous):
                    return False
            self._write_snapshot(db, row['id'], snapshot)
        return True

    def record_error(self, robot_id: str, message: str):
        with self.database.connect() as db:
            db.execute('UPDATE robots SET last_attempt=?,last_error=? WHERE id=?', (now(), message, robot_id))

    def real_ids_for_model(self, brand: str, model: str):
        with self.database.connect() as db:
            return [row['id'] for row in db.execute(
                "SELECT id FROM robots WHERE source='real' AND brand=? AND model=?", (brand, model)
            )]

    def demo_devices(self):
        with self.database.connect() as db:
            return db.execute("SELECT id,number FROM robots WHERE source='demo'").fetchall()

    def seed_demo(self, devices):
        added = 0
        with self.database.connect(write_lock=True) as db:
            for registration, offline_snapshot in devices:
                if db.execute('SELECT 1 FROM robots WHERE number=?', (registration.number,)).fetchone():
                    continue
                robot_id = self._insert(db, registration)
                if offline_snapshot is not None:
                    snapshot, received = offline_snapshot
                    db.execute('UPDATE robots SET snapshot=?,last_received=? WHERE id=?',
                               (json.dumps(snapshot, ensure_ascii=False), received, robot_id))
                added += 1
        return added

    def clear_demo(self):
        with self.database.connect() as db:
            db.execute("DELETE FROM telemetry WHERE robot_id IN (SELECT id FROM robots WHERE source='demo')")
            db.execute("DELETE FROM robots WHERE source='demo'")
