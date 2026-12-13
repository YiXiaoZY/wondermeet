import asyncio
import sys
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.cameras import CameraStore
from backend.app.config import Settings
from backend.app.database import Database
from backend.app.venue_video import Go2rtcGateway, render_config, stream_name

SECRET = 'not-a-real-camera-password'
OFFER = 'v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\n'
ANSWER = 'v=0\r\no=- 3 4 IN IP4 127.0.0.1\r\ns=-\r\n'


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, poll=False)


def make_store(settings):
    database = Database(settings.data_dir)
    database.prepare()
    store = CameraStore(database)
    store.initialize()
    return store


def test_config_holds_references_not_secrets():
    cameras = [{'id': 'abc', 'ip': '192.168.1.70'}]
    text = render_config(
        cameras, api_listen='127.0.0.1:1984', webrtc_port=8555,
        sub_path='/cam/realmonitor?channel=1&subtype=1',
        main_path='/cam/realmonitor?channel=1&subtype=0',
    )
    assert SECRET not in text
    assert 'listen: "127.0.0.1:1984"' in text
    assert 'local_auth: true' in text
    assert 'password: ${WM_GO2RTC_PASS}' in text
    assert 'rtsp:\n  listen: ""' in text
    assert 'listen: ":8555"' in text
    assert 'cam_abc: "rtsp://${WM_CAM_USER}:${WM_CAM_PASS}@192.168.1.70:554/cam/realmonitor?channel=1&subtype=1"' in text
    assert 'cam_abc_hd: "rtsp://${WM_CAM_USER}:${WM_CAM_PASS}@192.168.1.70:554/cam/realmonitor?channel=1&subtype=0"' in text
    assert 'streams: {}' in render_config([], api_listen='127.0.0.1:1984', webrtc_port=8555, sub_path='/a', main_path='/b')


def test_unconfigured_gateway_reports_reason(settings, tmp_path):
    store = make_store(settings)
    assert Go2rtcGateway(settings, store).status() == {'state': 'unconfigured', 'reason': '未启用视频网关'}
    missing = Go2rtcGateway(replace(settings, go2rtc_bin=tmp_path / 'nope.exe'), store)
    missing.start()
    assert missing.status()['state'] == 'unconfigured' and '未找到 go2rtc' in missing.status()['reason']
    binary = tmp_path / 'go2rtc.exe'
    binary.write_bytes(b'')
    no_password = Go2rtcGateway(replace(settings, go2rtc_bin=binary), store)
    assert 'WONDERMEET_CAMERA_PASSWORD' in no_password.status()['reason']


def test_process_that_exits_is_reported_and_config_written(settings):
    store = make_store(settings)
    configured = replace(
        settings, go2rtc_bin=sys.executable, camera_password=SECRET, go2rtc_api='127.0.0.1:1',
    )
    gateway = Go2rtcGateway(configured, store)
    gateway.start()  # python.exe rejects "-config" and exits immediately
    assert gateway.status()['state'] == 'error'
    assert SECRET not in gateway.config_path.read_text(encoding='utf-8')
    gateway.stop()


def test_offer_is_forwarded_with_auth(settings):
    seen = {}

    def handler(request):
        seen['url'] = str(request.url)
        seen['auth'] = request.headers.get('authorization', '')
        seen['body'] = request.content
        return httpx.Response(201, json={'type': 'answer', 'sdp': ANSWER})

    gateway = Go2rtcGateway(settings, make_store(settings), httpx.MockTransport(handler))
    gateway._state, gateway._api_pass = 'running', 'per-run-secret'
    answer = asyncio.run(gateway.offer('abc', 'hd', OFFER))
    assert answer == {'type': 'answer', 'sdp': ANSWER}
    assert seen['url'] == 'http://127.0.0.1:1984/api/webrtc?src=cam_abc_hd'
    assert seen['auth'].startswith('Basic ')
    assert b'"type":"offer"' in seen['body'].replace(b' ', b'')


def test_camera_api_contract(settings):
    def handler(request):
        return httpx.Response(200, text=ANSWER)

    app = create_app(settings, http_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        created = client.post('/api/v1/cameras', json={'name': '入口', 'ip': '192.168.1.70'})
        assert created.status_code == 201
        camera = created.json()
        assert camera['status'] == 'unconfigured' and camera['status_reason']
        assert client.post('/api/v1/cameras', json={'name': '重复', 'ip': '192.168.1.70'}).status_code == 409
        url = f"/api/v1/cameras/{camera['id']}/webrtc"
        assert client.post(url, json={'sdp': OFFER}).status_code == 503
        assert client.post('/api/v1/cameras/missing/webrtc', json={'sdp': OFFER}).status_code == 404
        assert client.post(url, json={'sdp': OFFER, 'quality': '4k'}).status_code == 422

        app.state.venue_video._state = 'running'
        response = client.post(url, json={'sdp': OFFER, 'quality': 'sub'})
        assert response.status_code == 200 and response.json()['sdp'] == ANSWER
        assert client.get('/api/v1/cameras').json()[0]['status'] == 'ready'
        assert client.get('/api/v1/cameras/gateway').json()['state'] == 'running'


def test_stream_names():
    assert stream_name('abc') == 'cam_abc'
    assert stream_name('abc', 'hd') == 'cam_abc_hd'
