from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .service import BandError, BandService


class BandCommand(BaseModel):
    action: Literal[
        'connect', 'disconnect', 'prepare', 'select', 'play', 'stop', 'skip', 'finish', 'restore',
        'set_duration', 'song_ended', 'queue_next', 'queue_last', 'unqueue', 'clear_queue',
        'cancel_next',
    ]
    song_id: str | None = Field(None, max_length=8)
    seconds: int | None = None
    baud: int | None = Field(None, ge=1200, le=115200)
    flow: str | None = Field(None, max_length=20)
    key: int | None = None


def band_router(service: BandService):
    router = APIRouter(prefix='/api/v1/band')

    def unqueue(data: BandCommand):
        if data.key is None:
            raise BandError('缺少要移除的歌曲', 422)
        service.dequeue(data.key)

    handlers = {
        'connect': lambda data: service.connect(data.baud),
        'disconnect': lambda data: service.disconnect(),
        'prepare': lambda data: service.prepare(),
        'select': lambda data: service.select(data.song_id),
        'play': lambda data: service.play(data.song_id),
        'stop': lambda data: service.stop(),
        'skip': lambda data: service.stop(play_next=True),
        'finish': lambda data: service.finish(),
        'restore': lambda data: service.restore(data.flow),
        'set_duration': lambda data: service.set_duration(data.song_id, data.seconds),
        'song_ended': lambda data: service.song_ended(),
        'queue_next': lambda data: service.enqueue(data.song_id, True),
        'queue_last': lambda data: service.enqueue(data.song_id, False),
        'unqueue': unqueue,
        'clear_queue': lambda data: service.dequeue(None),
        'cancel_next': lambda data: service.cancel_next(),
    }

    @router.get('')
    def status(after: int = 0):
        return service.status(after)

    @router.get('/catalog')
    def catalog():
        return service.catalog()

    @router.post('/commands')
    def command(data: BandCommand, after: int = 0):
        try:
            handlers[data.action](data)
        except BandError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc
        return service.status(after)

    return router
