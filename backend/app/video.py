"""Robot camera frames: ingest, snapshot and MJPEG fan-out.

The robot-side camera bridge pushes one JPEG at a time over HTTP. The platform
keeps only the latest frame per device in memory, so ten browsers watching the
same robot still cost one frame. Static venue cameras stay in ``cameras.py``
and are not involved here.
"""

import asyncio
import hmac
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

STALE_AFTER_SECONDS = 5.0
MAX_FRAME_BYTES = 1024 * 1024
MAX_FPS = 30


def _env_int(name: str, default: int) -> int:
    """Read an int from the environment, falling back instead of crashing at import."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# MJPEG 推送频率，可用 WONDERMEET_STREAM_FPS 调；夹在 1..MAX_FPS，坏值退回 20。
STREAM_FPS = max(1, min(MAX_FPS, _env_int('WONDERMEET_STREAM_FPS', 20)))
STREAM_BOUNDARY = b'frame'


@dataclass(frozen=True)
class Frame:
    device_number: str
    jpeg: bytes
    width: int
    height: int
    received_at: float
    sequence: int


class FrameRateLimited(RuntimeError):
    pass


class FrameStore:
    """Latest JPEG per device plus a one-second arrival window for the FPS badge."""

    def __init__(self, stale_after: float = STALE_AFTER_SECONDS, max_fps: int = MAX_FPS):
        self.stale_after = stale_after
        self.max_fps = max_fps
        self._lock = threading.Lock()
        self._frames: dict[str, Frame] = {}
        self._arrivals: dict[str, deque[float]] = {}
        self._seq: dict[str, int] = {}

    def put(self, device_number: str, jpeg: bytes, width: int, height: int) -> Frame:
        now = time.time()
        monotonic = time.monotonic()
        with self._lock:
            arrivals = self._arrivals.setdefault(device_number, deque(maxlen=self.max_fps * 2))
            cutoff = monotonic - 1.0
            while arrivals and arrivals[0] < cutoff:
                arrivals.popleft()
            if len(arrivals) >= self.max_fps:
                raise FrameRateLimited(device_number)
            arrivals.append(monotonic)
            sequence = self._seq.get(device_number, 0) + 1
            self._seq[device_number] = sequence
            frame = Frame(device_number, jpeg, width, height, now, sequence)
            self._frames[device_number] = frame
            return frame

    def get(self, device_number: str) -> Frame | None:
        with self._lock:
            frame = self._frames.get(device_number)
            if frame is None or time.time() - frame.received_at > self.stale_after:
                return None
            return frame

    def status(self, device_number: str) -> dict:
        frame = self.get(device_number)
        with self._lock:
            arrivals = self._arrivals.get(device_number, ())
            cutoff = time.monotonic() - 1.0
            fps = len([stamp for stamp in arrivals if stamp >= cutoff])
            sequence = self._seq.get(device_number, 0)
        return {
            'available': frame is not None,
            'last_frame_at': (
                datetime.fromtimestamp(frame.received_at, tz=timezone.utc).isoformat()
                if frame is not None else None
            ),
            'fps': fps,
            'width': frame.width if frame is not None else None,
            'height': frame.height if frame is not None else None,
            'sequence': sequence,
            'stale_after_seconds': self.stale_after,
        }


def jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read width/height from a JPEG SOF segment without pulling in Pillow."""
    if len(data) < 4 or not data.startswith(b'\xff\xd8'):
        return None
    offset = 2
    while offset + 9 < len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        marker = data[offset + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            offset += 2
            continue
        length = int.from_bytes(data[offset + 2:offset + 4], 'big')
        if length < 2:
            return None
        if marker in {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }:
            height = int.from_bytes(data[offset + 5:offset + 7], 'big')
            width = int.from_bytes(data[offset + 7:offset + 9], 'big')
            return width, height
        offset += 2 + length
    return None


def _token_matches(robot: dict, token: str | None, credentials) -> bool:
    if not token:
        return False
    for candidate in credentials.tokens_for(robot['brand'], robot['model']):
        if hmac.compare_digest(token, candidate):
            return True
    return False


def camera_router(store: FrameStore, robots, credentials):
    router = APIRouter(prefix='/api/v1')

    def robot_for(device_number: str) -> dict:
        try:
            return robots.get_by_number(device_number)
        except LookupError as exc:
            raise HTTPException(404, '设备不存在') from exc

    @router.post('/robots/{device_number}/camera/frames', status_code=202)
    async def push_frame(
        device_number: str,
        request: Request,
        x_bridge_token: str | None = Header(default=None, alias='X-Bridge-Token'),
        x_device_number: str | None = Header(default=None, alias='X-Device-Number'),
    ):
        robot = robot_for(device_number)
        if x_device_number != robot['number']:
            raise HTTPException(400, 'X-Device-Number 与路径不一致')
        if not _token_matches(robot, x_bridge_token, credentials):
            raise HTTPException(401, '桥接密钥无效')
        content_type = request.headers.get('content-type', '').split(';')[0].strip().lower()
        if content_type != 'image/jpeg':
            raise HTTPException(415, '只接受 image/jpeg 帧')
        body = await request.body()
        if not body:
            raise HTTPException(400, '空帧')
        if len(body) > MAX_FRAME_BYTES:
            raise HTTPException(413, '单帧超过 1 MiB')
        size = jpeg_dimensions(body)
        if size is None:
            raise HTTPException(400, '不是有效的 JPEG 帧')
        try:
            frame = store.put(robot['number'], body, size[0], size[1])
        except FrameRateLimited as exc:
            raise HTTPException(429, '帧率超过 30 fps') from exc
        return {
            'device_number': robot['number'],
            'sequence': frame.sequence,
            'received_at': datetime.fromtimestamp(
                frame.received_at, tz=timezone.utc
            ).isoformat(),
        }

    @router.get('/robots/{device_number}/camera')
    def camera_status(device_number: str):
        robot = robot_for(device_number)
        return {'device_number': robot['number'], **store.status(robot['number'])}

    @router.get('/robots/{device_number}/camera/snapshot')
    def camera_snapshot(device_number: str):
        robot = robot_for(device_number)
        frame = store.get(robot['number'])
        if frame is None:
            return Response(status_code=204)
        return Response(
            frame.jpeg,
            media_type='image/jpeg',
            headers={
                'Cache-Control': 'no-store',
                'X-Frame-Sequence': str(frame.sequence),
            },
        )

    @router.get('/robots/{device_number}/camera/stream')
    async def camera_stream(device_number: str, request: Request):
        robot = robot_for(device_number)

        async def frames():
            last_sequence = -1
            while True:
                if await request.is_disconnected():
                    break
                frame = store.get(robot['number'])
                if frame is not None and frame.sequence != last_sequence:
                    last_sequence = frame.sequence
                    yield (
                        b'--' + STREAM_BOUNDARY + b'\r\n'
                        b'Content-Type: image/jpeg\r\n'
                        b'Content-Length: ' + str(len(frame.jpeg)).encode() + b'\r\n\r\n'
                        + frame.jpeg + b'\r\n'
                    )
                await asyncio.sleep(1.0 / STREAM_FPS)

        return StreamingResponse(
            frames(),
            media_type='multipart/x-mixed-replace; boundary=frame',
            headers={'Cache-Control': 'no-store'},
        )

    return router
