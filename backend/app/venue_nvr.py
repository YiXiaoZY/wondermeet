"""Read-only link to the venue's Hikvision NVR over ISAPI (HTTP digest auth).

What it provides to the camera page:

* channel list with online state, matched to registered cameras by IP;
* hard-disk health;
* JPEG snapshots per camera. JPEG plays in every browser, so the camera page
  can show a refreshing picture even when the live stream is H.265 and the
  browser cannot decode it over WebRTC.

Safety: everything is GET-only. A 401 stops all requests for AUTH_BACKOFF
seconds so a wrong password in .env cannot lock the NVR account (Hikvision
locks after a few failures). Status is cached and snapshots are cached and
coalesced per channel, so many open browsers do not multiply the NVR load.
"""

import asyncio
import time
import xml.etree.ElementTree as ET

import httpx

STATUS_TTL = 10.0
SNAPSHOT_TTL = 2.0
AUTH_BACKOFF = 300.0
MAX_PARALLEL = 4


class NvrUnavailable(RuntimeError):
    """NVR not configured, or temporarily blocked after an auth failure."""


class NvrError(RuntimeError):
    """NVR reachable in principle but the request failed."""


class NvrChannelNotFound(LookupError):
    pass


def _xml(text: str) -> ET.Element:
    root = ET.fromstring(text.encode('utf-8'))
    for el in root.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return root


def _text(el: ET.Element | None, path: str, default: str = '') -> str:
    if el is None:
        return default
    found = el.find(path)
    return found.text.strip() if found is not None and found.text else default


def _int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def describe_401(response: httpx.Response) -> str:
    """What the NVR said about the failed login (lock state, tries left); never credentials."""
    try:
        root = _xml(response.text)
    except ET.ParseError:
        return ''
    parts = []
    for tag, label in (('lockStatus', '锁定状态'), ('unlockTime', '解锁剩余秒'),
                       ('retryLoginTime', '剩余尝试次数'), ('subStatusCode', '原因')):
        value = _text(root, f'.//{tag}')
        if value:
            parts.append(f'{label} {value}')
    return f"（录像机：{'，'.join(parts)}）" if parts else ''


def parse_device(text: str) -> dict:
    root = _xml(text)
    return {
        'name': _text(root, 'deviceName'),
        'model': _text(root, 'model'),
        'firmware': _text(root, 'firmwareVersion'),
    }


def parse_channels(channels_xml: str, status_xml: str | None) -> list[dict]:
    online = {}
    if status_xml:
        for st in _xml(status_xml).findall('.//InputProxyChannelStatus'):
            online[_text(st, 'id')] = _text(st, 'online') == 'true'
    result = []
    for ch in _xml(channels_xml).findall('.//InputProxyChannel'):
        cid = _text(ch, 'id')
        if not cid.isdigit():
            continue
        result.append({
            'id': int(cid),
            'name': _text(ch, 'name'),
            'ip': _text(ch, 'sourceInputPortDescriptor/ipAddress'),
            'online': online.get(cid),
        })
    return result


def parse_disks(text: str) -> list[dict]:
    disks = []
    for d in _xml(text).findall('.//hdd'):
        capacity = _int(_text(d, 'capacity'))
        free = _int(_text(d, 'freeSpace'))
        disks.append({
            'id': _text(d, 'id'),
            'status': _text(d, 'status'),
            'capacity_gb': round(capacity / 1024) if capacity is not None else None,
            'free_gb': round(free / 1024) if free is not None else None,
            'property': _text(d, 'property'),
        })
    return disks


class NvrClient:
    def __init__(self, settings, transport: httpx.AsyncBaseTransport | None = None):
        self.host = (settings.nvr_host or '').strip()
        self.port = settings.nvr_port
        self.user = settings.nvr_user
        self.transport = transport
        self._auth = httpx.DigestAuth(settings.nvr_user, settings.nvr_password) if settings.nvr_password else None
        self._blocked_until = 0.0
        self._status: dict | None = None
        self._status_at = 0.0
        self._status_lock = asyncio.Lock()
        self._limit = asyncio.Semaphore(MAX_PARALLEL)
        self._snapshots: dict[int, tuple[float, bytes]] = {}
        self._snapshot_locks: dict[int, asyncio.Lock] = {}

    # ------------------------------------------------------------ basics ----
    @property
    def configured(self) -> bool:
        return bool(self.host and self._auth)

    @property
    def base(self) -> str:
        return f'http://{self.host}' + (f':{self.port}' if self.port != 80 else '')

    def _unconfigured_reason(self) -> str:
        if not self.host:
            return '未配置录像机（.env 中设置 WONDERMEET_NVR_HOST）'
        return '未配置录像机密码（.env 中设置 WONDERMEET_NVR_PASSWORD）'

    def _check_available(self):
        if not self.configured:
            raise NvrUnavailable(self._unconfigured_reason())
        wait = self._blocked_until - time.monotonic()
        if wait > 0:
            raise NvrUnavailable(f'录像机账号或密码错误，为防止锁定暂停访问，{int(wait // 60) + 1} 分钟后重试')

    async def _get(self, path: str, timeout: float = 8.0) -> httpx.Response:
        self._check_available()
        async with self._limit:
            async with httpx.AsyncClient(
                transport=self.transport, auth=self._auth, timeout=timeout, trust_env=False
            ) as client:
                try:
                    response = await client.get(self.base + path)
                except httpx.HTTPError as exc:
                    raise NvrError(f'录像机无响应：{type(exc).__name__}') from exc
        if response.status_code == 401:
            self._blocked_until = time.monotonic() + AUTH_BACKOFF
            raise NvrUnavailable('录像机账号或密码错误，为防止锁定暂停访问 5 分钟' + describe_401(response))
        if response.status_code >= 300:
            raise NvrError(f'录像机返回 HTTP {response.status_code}')
        return response

    # ------------------------------------------------------------ status ----
    async def status(self) -> dict:
        if not self.configured:
            return {'state': 'unconfigured', 'reason': self._unconfigured_reason(),
                    'device': None, 'channels': [], 'disks': []}
        async with self._status_lock:
            if self._status is not None and time.monotonic() - self._status_at < STATUS_TTL:
                return self._status
            self._status = await self._fetch_status()
            self._status_at = time.monotonic()
            return self._status

    async def _fetch_status(self) -> dict:
        previous = self._status or {}
        try:
            device = parse_device((await self._get('/ISAPI/System/deviceInfo')).text)
            channels_xml = (await self._get('/ISAPI/ContentMgmt/InputProxy/channels')).text
            try:
                status_xml = (await self._get('/ISAPI/ContentMgmt/InputProxy/channels/status')).text
            except NvrError:
                status_xml = None
            channels = parse_channels(channels_xml, status_xml)
            try:
                disks = parse_disks((await self._get('/ISAPI/ContentMgmt/Storage')).text)
            except NvrError:
                disks = []
        except (NvrUnavailable, NvrError) as exc:
            # Keep the last known channel map so snapshots of known channels keep their mapping.
            return {'state': 'error', 'reason': str(exc), 'device': previous.get('device'),
                    'channels': previous.get('channels', []), 'disks': previous.get('disks', [])}
        except ET.ParseError:
            return {'state': 'error', 'reason': '录像机返回的不是 ISAPI 数据，确认地址是海康录像机',
                    'device': None, 'channels': [], 'disks': []}
        bad_disks = [d for d in disks if d['status'] not in ('ok', 'idle', '')]
        reason = ''
        if not disks:
            reason = '录像机未检测到硬盘'
        elif bad_disks:
            reason = '硬盘异常：' + '、'.join(f"盘{d['id']} {d['status']}" for d in bad_disks)
        return {'state': 'online', 'reason': reason, 'device': device, 'channels': channels, 'disks': disks}

    async def channel_for_ip(self, ip: str) -> int:
        self._check_available()
        status = await self.status()
        for channel in status['channels']:
            if channel['ip'] == ip:
                return channel['id']
        if status['state'] != 'online' and not status['channels']:
            raise NvrError(status['reason'] or '录像机暂不可用')
        raise NvrChannelNotFound(ip)

    # ---------------------------------------------------------- snapshot ----
    async def snapshot(self, ip: str) -> bytes:
        channel = await self.channel_for_ip(ip)
        lock = self._snapshot_locks.setdefault(channel, asyncio.Lock())
        async with lock:
            cached = self._snapshots.get(channel)
            if cached and time.monotonic() - cached[0] < SNAPSHOT_TTL:
                return cached[1]
            response = await self._get(f'/ISAPI/Streaming/channels/{channel}01/picture', timeout=10.0)
            if not response.headers.get('content-type', '').startswith('image/'):
                raise NvrError('录像机没有返回图片')
            self._snapshots[channel] = (time.monotonic(), response.content)
            return response.content
