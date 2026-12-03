import secrets

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from .common import now, validate_lan_ip
from .database import Database


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    ip: str
    zone: str = Field(default='主展厅', min_length=1, max_length=40)
    _ip = field_validator('ip')(validate_lan_ip)


class CameraStore:
    def __init__(self, database: Database):
        self.database = database

    def initialize(self):
        with self.database.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS cameras (
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, ip TEXT NOT NULL,
                  zone TEXT NOT NULL, created_at TEXT NOT NULL
                )
            """)

    def list(self):
        with self.database.connect() as db:
            return db.execute('SELECT * FROM cameras ORDER BY created_at DESC').fetchall()

    def create(self, data: CameraCreate):
        record = {'id': secrets.token_hex(8), **data.model_dump(), 'created_at': now()}
        with self.database.connect() as db:
            db.execute('INSERT INTO cameras VALUES (:id,:name,:ip,:zone,:created_at)', record)
        return record

    def delete(self, camera_id: str):
        with self.database.connect() as db:
            return db.execute('DELETE FROM cameras WHERE id=?', (camera_id,)).rowcount != 0


def camera_router(store: CameraStore):
    router = APIRouter(prefix='/api/v1')

    @router.get('/cameras')
    def cameras():
        return [{**dict(row), 'status': 'unconfigured'} for row in store.list()]

    @router.post('/cameras', status_code=201)
    def create_camera(data: CameraCreate):
        return {**store.create(data), 'status': 'unconfigured'}

    @router.delete('/cameras/{camera_id}', status_code=204)
    def delete_camera(camera_id: str):
        if not store.delete(camera_id):
            raise HTTPException(404, '监控点位不存在')

    return router
