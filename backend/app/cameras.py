import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from .common import now, validate_lan_ip
from .database import Database
from .venue_nvr import NvrChannelNotFound, NvrError, NvrUnavailable
from .venue_video import GatewayError, GatewayUnavailable

MAX_SDP_BYTES = 64 * 1024


class CameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    ip: str
    zone: str = Field(default='主展厅', min_length=1, max_length=40)
    _ip = field_validator('ip')(validate_lan_ip)


class WebRTCOffer(BaseModel):
    type: Literal['offer'] = 'offer'
    sdp: str = Field(min_length=10, max_length=MAX_SDP_BYTES)
    quality: Literal['sub', 'hd'] = 'sub'


class DuplicateCamera(ValueError):
    pass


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

    def get(self, camera_id: str):
        with self.database.connect() as db:
            return db.execute('SELECT * FROM cameras WHERE id=?', (camera_id,)).fetchone()

    def create(self, data: CameraCreate):
        record = {'id': secrets.token_hex(8), **data.model_dump(), 'created_at': now()}
        with self.database.connect() as db:
            if db.execute('SELECT 1 FROM cameras WHERE ip=?', (record['ip'],)).fetchone():
                raise DuplicateCamera(record['ip'])
            db.execute('INSERT INTO cameras VALUES (:id,:name,:ip,:zone,:created_at)', record)
        return record

    def delete(self, camera_id: str):
        with self.database.connect() as db:
            return db.execute('DELETE FROM cameras WHERE id=?', (camera_id,)).rowcount != 0


STATUS_BY_STATE = {'running': 'ready', 'starting': 'starting', 'error': 'error'}


def camera_router(store: CameraStore, gateway, nvr=None):
    router = APIRouter(prefix='/api/v1')

    def view(row) -> dict:
        gateway_status = gateway.status()
        return {
            **dict(row),
            'status': STATUS_BY_STATE.get(gateway_status['state'], 'unconfigured'),
            'status_reason': gateway_status['reason'],
        }

    @router.get('/cameras')
    def cameras():
        return [view(row) for row in store.list()]

    @router.get('/cameras/gateway')
    def gateway_status():
        return gateway.status()

    @router.get('/cameras/nvr')
    async def nvr_status():
        if nvr is None:
            return {'state': 'unconfigured', 'reason': '未启用录像机', 'device': None, 'channels': [], 'disks': []}
        return await nvr.status()

    @router.get('/cameras/{camera_id}/snapshot')
    async def camera_snapshot(camera_id: str):
        row = store.get(camera_id)
        if row is None:
            raise HTTPException(404, '监控点位不存在')
        if nvr is None:
            raise HTTPException(503, '未启用录像机')
        try:
            image = await nvr.snapshot(row['ip'])
        except NvrUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except NvrChannelNotFound as exc:
            raise HTTPException(404, f'录像机里没有 {row["ip"]} 这路摄像头') from exc
        except NvrError as exc:
            raise HTTPException(502, str(exc)) from exc
        return Response(image, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    @router.post('/cameras', status_code=201)
    def create_camera(data: CameraCreate):
        try:
            record = store.create(data)
        except DuplicateCamera as exc:
            raise HTTPException(409, f'监控 IP {exc} 已登记') from exc
        gateway.reload()
        return view(record)

    @router.delete('/cameras/{camera_id}', status_code=204)
    def delete_camera(camera_id: str):
        if not store.delete(camera_id):
            raise HTTPException(404, '监控点位不存在')
        gateway.reload()

    @router.post('/cameras/{camera_id}/webrtc')
    async def camera_webrtc(camera_id: str, offer: WebRTCOffer):
        if store.get(camera_id) is None:
            raise HTTPException(404, '监控点位不存在')
        try:
            return await gateway.offer(camera_id, offer.quality, offer.sdp)
        except GatewayUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(502, str(exc)) from exc

    return router
