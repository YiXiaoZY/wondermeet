from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

from .service import MAX_UPLOAD_BYTES, UPLOAD_SECONDS, AgentSync, Kind, MusicError, MusicService, PlayMode


class MusicCommand(BaseModel):
    action: Literal['play', 'pause', 'stop', 'next', 'previous', 'seek', 'volume', 'mode', 'effect', 'effect_stop']
    track: str | None = Field(default=None, max_length=255)
    position: float | None = Field(default=None, ge=0, le=86400)
    volume: int | None = Field(default=None, ge=0, le=100)
    mode: PlayMode | None = None

    @model_validator(mode='after')
    def required_value(self):
        needed = {'seek': 'position', 'volume': 'volume', 'mode': 'mode', 'effect': 'track'}.get(self.action)
        if needed and getattr(self, needed) is None:
            raise ValueError(f'{self.action} 缺少 {needed}')
        return self


def music_router(music: MusicService):
    router = APIRouter(prefix='/api/v1/music')

    def fail(exc: MusicError):
        return HTTPException(exc.status, str(exc))

    def require_agent(token: str | None):
        if not music.authorized(token):
            raise HTTPException(401, '播放端密钥无效')

    @router.get('')
    async def status():
        return music.view()

    @router.post('/command')
    async def command(body: MusicCommand):
        fields = {}
        try:
            if body.action == 'play' and body.track is not None:
                fields['track'] = music.require_track(body.track)
            elif body.action == 'effect':
                fields['track'] = music.require_track(body.track, 'effect')
            elif body.action in ('seek', 'volume', 'mode'):
                key = 'position' if body.action == 'seek' else body.action
                fields[key] = getattr(body, key)
            return await music.execute(body.action, **fields)
        except MusicError as exc:
            raise fail(exc) from exc

    @router.post('/tracks', status_code=201)
    async def upload(request: Request, name: str = Query(max_length=255), kind: Kind = 'music'):
        path, size, chunks = None, 0, request.stream()
        try:
            name, upload_id, path = music.prepare_upload(name, kind)
            with path.open('wb') as target:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise MusicError(413, '单个文件不能超过 200 MB')
                    target.write(chunk)
            if not size:
                raise MusicError(400, '文件是空的')
            return await music.execute(
                'download', timeout=UPLOAD_SECONDS, track=name, kind=kind,
                upload_id=upload_id, size=size,
            )
        except MusicError as exc:
            # Answering with unread data resets the connection and hides the reason.
            async for chunk in chunks:
                size += len(chunk)
                if size > 2 * MAX_UPLOAD_BYTES:
                    break
            raise fail(exc) from exc
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    @router.delete('/tracks/{name}')
    async def remove(name: str, kind: Kind = 'music'):
        try:
            return await music.execute('delete', track=music.require_track(name, kind), kind=kind)
        except MusicError as exc:
            raise fail(exc) from exc

    @router.post('/agent/sync')
    async def agent_sync(
        body: AgentSync, x_music_token: str | None = Header(default=None, alias='X-Music-Token')
    ):
        require_agent(x_music_token)
        return {'commands': await music.sync(body)}

    @router.get('/agent/uploads/{upload_id}')
    async def agent_upload(
        upload_id: str, x_music_token: str | None = Header(default=None, alias='X-Music-Token')
    ):
        require_agent(x_music_token)
        path = music.upload_file(upload_id)
        if path is None:
            raise HTTPException(404, '上传文件不存在')
        return FileResponse(path, media_type='application/octet-stream')

    return router
