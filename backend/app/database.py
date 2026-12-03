import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Database:
    def __init__(self, data_dir: Path):
        self.path = data_dir / 'wondermeet.db'

    @contextmanager
    def connect(self, *, write_lock=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                if write_lock:
                    conn.execute('BEGIN IMMEDIATE')
                yield conn
        finally:
            conn.close()

    def prepare(self):
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA auto_vacuum=INCREMENTAL')
            if db.execute('PRAGMA auto_vacuum').fetchone()[0] == 0:
                db.execute('VACUUM')

    def reclaim_pages(self):
        with self.connect() as db:
            # Stepping all rows reclaims all free pages.
            db.execute('PRAGMA incremental_vacuum').fetchall()
