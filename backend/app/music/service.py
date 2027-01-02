"""Relay between the browser player and the playback agent on the amplifier PC.

The agent owns the music folder, the audio device and the playback state. It
calls the platform (never the other way round), so the amplifier PC needs no
open port: each sync uploads its state and is held briefly until a command is
waiting. Commands are delivered at most once and only while the agent is
online, so a click can never start music minutes later.
"""

import asyncio
import hmac
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

AUDIO_EXTENSIONS = ('.mp3', '.wav', '.flac', '.m4a', '.wma', '.aac')
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
ONLINE_SECONDS = 6.0
HOLD_SECONDS = 1.0
COMMAND_SECONDS = 6.0
UPLOAD_SECONDS = 120.0
RESERVED_NAME = re.compile(r'(con|prn|aux|nul|com\d|lpt\d)(\..*)?', re.IGNORECASE)

PlayMode = Literal['order', 'loop', 'one', 'shuffle']
# Effects live in their own folder and play over the music, never in its queue.
Kind = Literal['music', 'effect']


class MusicError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Track(BaseModel):
    name: str = Field(max_length=255)
    size: int = Field(ge=0)
    duration: float | None = Field(default=None, ge=0)


class AgentState(BaseModel):
    version: str = Field(default='', max_length=32)
    device: str = Field(default='', max_length=200)
    device_connected: bool = False
    status: Literal['playing', 'paused', 'stopped'] = 'stopped'
    track: str | None = Field(default=None, max_length=255)
    position: float = Field(default=0, ge=0)
    duration: float = Field(default=0, ge=0)
    volume: int | None = Field(default=None, ge=0, le=100)
    mode: PlayMode = 'loop'
    message: str = Field(default='', max_length=300)
    tracks: list[Track] = Field(default_factory=list, max_length=5000)
    effect: str | None = Field(default=None, max_length=255)
    effects: list[Track] = Field(default_factory=list, max_length=5000)


class CommandResult(BaseModel):
    id: str = Field(max_length=64)
    ok: bool
    error: str = Field(default='', max_length=300)


class AgentSync(BaseModel):
    state: AgentState
    results: list[CommandResult] = Field(default_factory=list, max_length=100)


def track_name(value: str) -> str:
    """Accept a plain audio file name that is safe inside one Windows folder."""
    name = value.strip()
    if (
        not name or len(name) > 200 or name.startswith('.')
        or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or RESERVED_NAME.fullmatch(name)
    ):
        raise MusicError(422, '文件名无效')
    if Path(name).suffix.lower() not in AUDIO_EXTENSIONS:
        raise MusicError(415, '只支持 MP3、WAV、FLAC、M4A、WMA、AAC 文件')
    return name


class MusicService:
    def __init__(self, token: str, data_dir: Path):
        self._token = token
        self.upload_dir = data_dir / 'music-uploads'
        self.state: AgentState | None = None
        self._seen = 0.0
        self._seen_at: str | None = None
        self._queue: list[dict] = []
        self._waiting: dict[str, asyncio.Future] = {}
        self._wake = asyncio.Event()

    def initialize(self):
        # Uploads only live until the agent has fetched them.
        shutil.rmtree(self.upload_dir, ignore_errors=True)

    @property
    def configured(self) -> bool:
        return bool(self._token)

    @property
    def online(self) -> bool:
        return self.state is not None and time.monotonic() - self._seen < ONLINE_SECONDS

    def authorized(self, token: str | None) -> bool:
        return self.configured and hmac.compare_digest((token or '').encode(), self._token.encode())

    def view(self) -> dict:
        return {
            'configured': self.configured,
            'online': self.online,
            'last_seen_at': self._seen_at,
            'state': self.state.model_dump() if self.state else None,
        }

    async def sync(self, payload: AgentSync) -> list[dict]:
        self._touch(payload.state)
        for result in payload.results:
            future = self._waiting.get(result.id)
            if future is not None and not future.done():
                future.set_result(result)
        if not self._queue:
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), HOLD_SECONDS)
            except asyncio.TimeoutError:
                pass
        commands, self._queue = self._queue, []
        return commands

    def _touch(self, state: AgentState):
        self.state = state
        self._seen = time.monotonic()
        self._seen_at = datetime.now(timezone.utc).isoformat()

    async def execute(self, action: str, *, timeout: float = COMMAND_SECONDS, **fields) -> dict:
        if not self.configured:
            raise MusicError(503, '功放音乐尚未配置')
        if not self.online:
            raise MusicError(503, '功放电脑未连接，请确认它已开机并登录')
        command = {'id': uuid.uuid4().hex, 'action': action, **fields}
        future = asyncio.get_running_loop().create_future()
        self._waiting[command['id']] = future
        self._queue.append(command)
        self._wake.set()
        try:
            result = await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError as exc:
            raise MusicError(504, '功放电脑没有响应，请稍后重试') from exc
        finally:
            self._waiting.pop(command['id'], None)
            self._queue = [item for item in self._queue if item['id'] != command['id']]
        if not result.ok:
            raise MusicError(409, result.error or '功放电脑执行失败')
        return self.view()

    def _files(self, kind: Kind) -> list[Track]:
        if self.state is None:
            return []
        return self.state.effects if kind == 'effect' else self.state.tracks

    def require_track(self, name: str, kind: Kind = 'music') -> str:
        if all(item.name != name for item in self._files(kind)):
            raise MusicError(404, '文件不存在，列表可能已更新')
        return name

    def prepare_upload(self, name: str, kind: Kind) -> tuple[str, str, Path]:
        name = track_name(name)
        if not self.configured or not self.online:
            raise MusicError(503, '功放电脑未连接，暂时不能上传')
        if any(item.name.lower() == name.lower() for item in self._files(kind)):
            raise MusicError(409, f'已有同名文件：{name}')
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        upload_id = uuid.uuid4().hex
        return name, upload_id, self.upload_dir / upload_id

    def upload_file(self, upload_id: str) -> Path | None:
        if not re.fullmatch(r'[0-9a-f]{32}', upload_id):
            return None
        path = self.upload_dir / upload_id
        return path if path.is_file() else None
