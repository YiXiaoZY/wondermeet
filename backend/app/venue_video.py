"""Venue camera video through a local go2rtc gateway (WebRTC).

go2rtc pulls RTSP from each venue camera and serves WebRTC to the browser,
without transcoding H.264. The backend owns the go2rtc process:

* the generated config lives in the data dir and holds no secrets; camera and
  API credentials reach go2rtc only through the child's environment
  (``${WM_CAM_USER}`` style references that go2rtc expands at load time);
* the go2rtc HTTP API listens on 127.0.0.1 only and requires a random
  per-run password even for localhost, so a web page cannot rewrite its config;
* the browser never talks to the go2rtc API: it sends its SDP offer to
  ``POST /api/v1/cameras/{id}/webrtc`` and the backend forwards it. Media then
  flows browser <-> go2rtc on the WebRTC port (default 8555 TCP/UDP).
"""

import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

QUALITIES = ('sub', 'hd')
READY_TIMEOUT_SECONDS = 8.0


class GatewayUnavailable(RuntimeError):
    pass


class GatewayError(RuntimeError):
    pass


def stream_name(camera_id: str, quality: str = 'sub') -> str:
    return f'cam_{camera_id}' if quality == 'sub' else f'cam_{camera_id}_hd'


def _yaml_str(value: str) -> str:
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def render_config(cameras, *, api_listen: str, webrtc_port: int, sub_path: str, main_path: str) -> str:
    """go2rtc YAML. Credentials stay as ${...} references, never literal values."""
    lines = [
        'api:',
        f'  listen: {_yaml_str(api_listen)}',
        '  username: ${WM_GO2RTC_USER}',
        '  password: ${WM_GO2RTC_PASS}',
        '  local_auth: true',
        'rtsp:',
        '  listen: ""',
        'webrtc:',
        f'  listen: {_yaml_str(f":{webrtc_port}")}',
        'log:',
        '  level: warn',
        'streams:',
    ]
    for camera in cameras:
        ip = camera['ip']
        for quality, path in (('sub', sub_path), ('hd', main_path)):
            url = f'rtsp://${{WM_CAM_USER}}:${{WM_CAM_PASS}}@{ip}:554{path}'
            lines.append(f'  {stream_name(camera["id"], quality)}: {_yaml_str(url)}')
    if not cameras:
        lines[-1] = 'streams: {}'
    return '\n'.join(lines) + '\n'


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


class Go2rtcGateway:
    def __init__(self, settings, cameras, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.cameras = cameras
        self.transport = transport
        self._lock = threading.RLock()
        self._process: subprocess.Popen | None = None
        self._log = None
        self._api_user = 'wondermeet'
        self._api_pass = ''
        self._state = 'unconfigured'
        self._reason = ''
        self._refresh_unconfigured()

    # ------------------------------------------------------------ status ----
    def _missing(self) -> str:
        binary = self.settings.go2rtc_bin
        if binary is None:
            return '未启用视频网关'
        if not Path(binary).is_file():
            return f'未找到 go2rtc：{binary}'
        if not self.settings.camera_password:
            return '.env 未设置 WONDERMEET_CAMERA_PASSWORD'
        return ''

    def _refresh_unconfigured(self):
        missing = self._missing()
        if missing:
            self._state, self._reason = 'unconfigured', missing

    @property
    def config_path(self) -> Path:
        return Path(self.settings.data_dir) / 'go2rtc.yaml'

    @property
    def api_base(self) -> str:
        return f'http://{self.settings.go2rtc_api}'

    def status(self) -> dict:
        with self._lock:
            if self._state == 'running' and self._process is not None and self._process.poll() is not None:
                self._state, self._reason = 'error', f'go2rtc 已退出（代码 {self._process.returncode}），详见 go2rtc.log'
            return {'state': self._state, 'reason': self._reason}

    # ----------------------------------------------------------- process ----
    def start(self):
        with self._lock:
            self._refresh_unconfigured()
            if self._missing() or self._process is not None:
                return
            host, _, port = self.settings.go2rtc_api.rpartition(':')
            if _port_in_use(host or '127.0.0.1', int(port)):
                self._state = 'error'
                self._reason = f'{self.settings.go2rtc_api} 已被占用（可能是上次残留的 go2rtc），运行 stop.ps1 后重启'
                return
            data_dir = Path(self.settings.data_dir)
            data_dir.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(render_config(
                self.cameras.list(),
                api_listen=self.settings.go2rtc_api,
                webrtc_port=self.settings.webrtc_port,
                sub_path=self.settings.camera_sub_path,
                main_path=self.settings.camera_main_path,
            ), encoding='utf-8')
            self._api_pass = secrets.token_urlsafe(24)
            env = {
                **os.environ,
                'WM_CAM_USER': quote(self.settings.camera_user, safe=''),
                'WM_CAM_PASS': quote(self.settings.camera_password, safe=''),
                'WM_GO2RTC_USER': self._api_user,
                'WM_GO2RTC_PASS': self._api_pass,
            }
            binary = Path(self.settings.go2rtc_bin)
            self._log = open(data_dir / 'go2rtc.log', 'ab')
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                self._process = subprocess.Popen(
                    [str(binary), '-config', str(self.config_path)],
                    cwd=str(binary.parent), env=env, stdin=subprocess.DEVNULL,
                    stdout=self._log, stderr=subprocess.STDOUT, creationflags=flags,
                )
            except OSError as exc:
                self._close_log()
                self._state, self._reason = 'error', f'无法启动 go2rtc：{exc}'
                return
            self._state, self._reason = 'starting', ''
        self._wait_ready()

    def _wait_ready(self):
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            with self._lock:
                process = self._process
                if process is None:
                    return
                if process.poll() is not None:
                    self._state = 'error'
                    self._reason = f'go2rtc 启动失败（代码 {process.returncode}），详见 go2rtc.log'
                    self._process = None
                    self._close_log()
                    return
            try:
                response = httpx.get(
                    f'{self.api_base}/api', auth=(self._api_user, self._api_pass),
                    timeout=1.0, trust_env=False,
                )
                if response.status_code < 500:
                    with self._lock:
                        self._state, self._reason = 'running', ''
                    logger.info('go2rtc gateway ready on %s', self.settings.go2rtc_api)
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        with self._lock:
            self._state, self._reason = 'error', 'go2rtc 启动超时，详见 go2rtc.log'

    def stop(self):
        with self._lock:
            process, self._process = self._process, None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            self._close_log()
            self._state, self._reason = 'stopped', ''
            self._refresh_unconfigured()

    def reload(self):
        """Regenerate the stream list after cameras change (restarts go2rtc)."""
        with self._lock:
            was_running = self._process is not None
        if was_running:
            self.stop()
            self.start()

    def _close_log(self):
        if self._log is not None:
            self._log.close()
            self._log = None

    # ---------------------------------------------------------- signaling ----
    async def offer(self, camera_id: str, quality: str, sdp: str) -> dict:
        if self.status()['state'] != 'running':
            raise GatewayUnavailable(self.status()['reason'] or '视频网关未就绪')
        async with httpx.AsyncClient(
            transport=self.transport, timeout=15.0, trust_env=False,
            auth=(self._api_user, self._api_pass),
        ) as client:
            try:
                response = await client.post(
                    f'{self.api_base}/api/webrtc',
                    params={'src': stream_name(camera_id, quality)},
                    json={'type': 'offer', 'sdp': sdp},
                )
            except httpx.HTTPError as exc:
                raise GatewayError(f'视频网关无响应：{type(exc).__name__}') from exc
        if response.status_code >= 300:
            detail = response.text.strip()[:200] or f'HTTP {response.status_code}'
            raise GatewayError(f'摄像头取流失败：{detail}')
        try:
            data = response.json()
            answer = data['sdp']
        except (ValueError, KeyError, TypeError):
            answer = response.text
        if not answer.startswith('v=0'):
            raise GatewayError('视频网关返回了无效的 SDP')
        return {'type': 'answer', 'sdp': answer}
