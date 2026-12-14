import asyncio
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.config import Settings
from backend.app.venue_nvr import NvrClient, NvrUnavailable

NS = 'xmlns="http://www.hikvision.com/ver20/XMLSchema"'
DEVICE = f'<DeviceInfo {NS}><deviceName>NVR</deviceName><model>DS-7832N-R2(D)</model><firmwareVersion>V4.84.105</firmwareVersion></DeviceInfo>'
CHANNELS = f'''<InputProxyChannelList {NS}>
<InputProxyChannel><id>1</id><name>IPC</name><sourceInputPortDescriptor><ipAddress>192.168.1.70</ipAddress></sourceInputPortDescriptor></InputProxyChannel>
<InputProxyChannel><id>15</id><name>IPC</name><sourceInputPortDescriptor><ipAddress>192.168.1.85</ipAddress></sourceInputPortDescriptor></InputProxyChannel>
</InputProxyChannelList>'''
STATUS = f'''<InputProxyChannelStatusList {NS}>
<InputProxyChannelStatus><id>1</id><online>true</online></InputProxyChannelStatus>
<InputProxyChannelStatus><id>15</id><online>false</online></InputProxyChannelStatus>
</InputProxyChannelStatusList>'''
STORAGE = f'<storage {NS}><hddList><hdd><id>2</id><status>ok</status><capacity>7630885</capacity><freeSpace>0</freeSpace><property>RW</property></hdd></hddList></storage>'
JPEG = b'\xff\xd8\xff\xe0fake-jpeg'
SECRET = 'not-a-real-nvr-password'


def nvr_handler(calls):
    def handler(request: httpx.Request):
        if request.url.host != '192.168.1.118':
            return httpx.Response(404)
        calls.append(request.url.path)
        routes = {
            '/ISAPI/System/deviceInfo': DEVICE,
            '/ISAPI/ContentMgmt/InputProxy/channels': CHANNELS,
            '/ISAPI/ContentMgmt/InputProxy/channels/status': STATUS,
            '/ISAPI/ContentMgmt/Storage': STORAGE,
        }
        if request.url.path in routes:
            return httpx.Response(200, text=routes[request.url.path])
        if request.url.path.endswith('/picture'):
            return httpx.Response(200, content=JPEG, headers={'content-type': 'image/jpeg'})
        return httpx.Response(404)
    return handler


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, poll=False, nvr_host='192.168.1.118', nvr_password=SECRET)


def test_settings_repr_hides_nvr_password(settings):
    assert SECRET not in repr(settings)


def test_unconfigured_nvr(tmp_path):
    client = NvrClient(Settings(data_dir=tmp_path))
    status = asyncio.run(client.status())
    assert status['state'] == 'unconfigured' and 'WONDERMEET_NVR_HOST' in status['reason']
    no_pass = NvrClient(Settings(data_dir=tmp_path, nvr_host='192.168.1.118'))
    assert 'WONDERMEET_NVR_PASSWORD' in asyncio.run(no_pass.status())['reason']


def test_status_parses_channels_and_disks_and_is_cached(settings):
    calls = []
    client = NvrClient(settings, httpx.MockTransport(nvr_handler(calls)))

    async def run():
        first = await client.status()
        second = await client.status()
        return first, second

    status, again = asyncio.run(run())
    assert status['state'] == 'online' and status['reason'] == ''
    assert status['device'] == {'name': 'NVR', 'model': 'DS-7832N-R2(D)', 'firmware': 'V4.84.105'}
    assert status['channels'] == [
        {'id': 1, 'name': 'IPC', 'ip': '192.168.1.70', 'online': True},
        {'id': 15, 'name': 'IPC', 'ip': '192.168.1.85', 'online': False},
    ]
    assert status['disks'] == [{'id': '2', 'status': 'ok', 'capacity_gb': 7452, 'free_gb': 0, 'property': 'RW'}]
    assert again is status and calls.count('/ISAPI/System/deviceInfo') == 1


def test_snapshot_maps_ip_to_channel_and_caches(settings):
    calls = []
    client = NvrClient(settings, httpx.MockTransport(nvr_handler(calls)))

    async def run():
        return await client.snapshot('192.168.1.85'), await client.snapshot('192.168.1.85')

    assert asyncio.run(run()) == (JPEG, JPEG)
    assert calls.count('/ISAPI/Streaming/channels/1501/picture') == 1


def test_auth_failure_backs_off_instead_of_retrying(settings):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(401, headers={'www-authenticate': 'Digest realm="x", nonce="n", qop="auth"'},
                              text=f'<userCheck {NS}><statusValue>401</statusValue><lockStatus>unlock</lockStatus><retryLoginTime>5</retryLoginTime></userCheck>')

    client = NvrClient(settings, httpx.MockTransport(handler))
    status = asyncio.run(client.status())
    assert status['state'] == 'error' and '防止锁定' in status['reason']
    assert '剩余尝试次数 5' in status['reason'] and SECRET not in status['reason']
    used = len(calls)
    client._status = None  # force a refresh: the backoff must still block the request
    assert asyncio.run(client.status())['state'] == 'error'
    with pytest.raises(NvrUnavailable):
        asyncio.run(client.snapshot('192.168.1.70'))
    assert len(calls) == used


def test_nvr_api(settings):
    app = create_app(settings, http_transport=httpx.MockTransport(nvr_handler([])))
    with TestClient(app) as client:
        camera = client.post('/api/v1/cameras', json={'name': '入口', 'ip': '192.168.1.70'}).json()
        other = client.post('/api/v1/cameras', json={'name': '侧门', 'ip': '192.168.1.99'}).json()
        status = client.get('/api/v1/cameras/nvr').json()
        assert status['state'] == 'online' and len(status['channels']) == 2
        assert SECRET not in str(status)
        shot = client.get(f"/api/v1/cameras/{camera['id']}/snapshot")
        assert shot.status_code == 200 and shot.content == JPEG
        assert shot.headers['content-type'] == 'image/jpeg' and shot.headers['cache-control'] == 'no-store'
        assert client.get(f"/api/v1/cameras/{other['id']}/snapshot").status_code == 404
        assert client.get('/api/v1/cameras/missing/snapshot').status_code == 404


def test_snapshot_without_nvr_is_503(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, poll=False))
    with TestClient(app) as client:
        camera = client.post('/api/v1/cameras', json={'name': '入口', 'ip': '192.168.1.70'}).json()
        assert client.get(f"/api/v1/cameras/{camera['id']}/snapshot").status_code == 503
        assert client.get('/api/v1/cameras/nvr').json()['state'] == 'unconfigured'
