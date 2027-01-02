import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.config import Settings

TOKEN = 'test-music-token'
HEADERS = {'X-Music-Token': TOKEN}


def state(**changes):
    base = {
        'version': '1', 'device': 'SH-7600', 'device_connected': True, 'status': 'stopped',
        'volume': 20, 'mode': 'loop',
        'tracks': [{'name': '1.mp3', 'size': 10, 'duration': 3.5}, {'name': '夜 曲.mp3', 'size': 20}],
        'effects': [{'name': '掌声.mp3', 'size': 5, 'duration': 2}],
    }
    return {**base, **changes}


class Agent:
    """Answers commands like the Windows agent, from its own thread."""

    def __init__(self, client, reply=None):
        self.client, self.seen, self.files = client, [], []
        self.reply = reply or (lambda command: (True, ''))
        self.state, self.running = state(), True
        self.sync([])
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def sync(self, results):
        response = self.client.post(
            '/api/v1/music/agent/sync', headers=HEADERS, json={'state': self.state, 'results': results}
        )
        assert response.status_code == 200
        return response.json()['commands']

    def run(self):
        results = []
        while self.running:
            commands, results = self.sync(results), []
            for command in commands:
                self.seen.append(command)
                if command['action'] == 'download':
                    got = self.client.get(
                        f"/api/v1/music/agent/uploads/{command['upload_id']}", headers=HEADERS
                    )
                    self.files.append(got.content)
                ok, error = self.reply(command)
                if command['action'] == 'volume' and ok:
                    self.state = {**self.state, 'volume': command['volume']}
                results.append({'id': command['id'], 'ok': ok, 'error': error})

    def stop(self):
        self.running = False
        self.thread.join(5)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr('backend.app.music.service.HOLD_SECONDS', 0.05)
    settings = Settings(data_dir=tmp_path, poll=False, music_token=TOKEN)
    with TestClient(create_app(settings)) as value:
        yield value


@pytest.fixture
def agent(client):
    value = Agent(client)
    yield value
    value.stop()


def command(client, **body):
    return client.post('/api/v1/music/command', json=body)


def test_unconfigured_rejects_everyone(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path, poll=False))) as client:
        assert client.get('/api/v1/music').json()['configured'] is False
        for headers in ({}, {'X-Music-Token': ''}):
            response = client.post(
                '/api/v1/music/agent/sync', headers=headers, json={'state': state()}
            )
            assert response.status_code == 401
        assert command(client, action='pause').status_code == 503


def test_agent_needs_token(client):
    for headers in ({}, {'X-Music-Token': 'wrong'}, {'X-Music-Token': '错'.encode()}):
        assert client.post(
            '/api/v1/music/agent/sync', headers=headers, json={'state': state()}
        ).status_code == 401
        assert client.get(
            '/api/v1/music/agent/uploads/' + '0' * 32, headers=headers
        ).status_code == 401
    assert client.get('/api/v1/music').json()['online'] is False


def test_command_round_trip_returns_fresh_state(client, agent):
    response = command(client, action='volume', volume=35)
    assert response.status_code == 200
    assert response.json()['state']['volume'] == 35
    assert command(client, action='play', track='夜 曲.mp3').status_code == 200
    assert [(c['action'], c.get('track')) for c in agent.seen] == [
        ('volume', None), ('play', '夜 曲.mp3')]


def test_agent_error_reaches_the_browser(client):
    agent = Agent(client, reply=lambda c: (False, '功放蓝牙未连接'))
    try:
        response = command(client, action='play')
        assert (response.status_code, response.json()['detail']) == (409, '功放蓝牙未连接')
    finally:
        agent.stop()


def test_offline_command_is_never_delivered_later(client):
    client.post('/api/v1/music/agent/sync', headers=HEADERS, json={'state': state()})
    music = client.app.state.music
    music._seen = time.monotonic() - 60
    assert command(client, action='play').status_code == 503
    assert music._queue == []


def test_unanswered_command_is_dropped(client):
    client.post('/api/v1/music/agent/sync', headers=HEADERS, json={'state': state()})
    music = client.app.state.music

    async def run():
        from backend.app.music.service import MusicError
        with pytest.raises(MusicError) as error:
            await music.execute('play', timeout=0.05)
        return error.value.status

    assert client.portal.call(run) == 504
    assert music._queue == [] and music._waiting == {}


@pytest.mark.parametrize('body', [
    {'action': 'volume'}, {'action': 'volume', 'volume': 101}, {'action': 'seek'},
    {'action': 'mode', 'mode': 'x'}, {'action': 'delete'}, {'action': 'effect'},
])
def test_invalid_commands(client, body):
    assert command(client, **body).status_code == 422


def test_unknown_track(client, agent):
    assert command(client, action='play', track='没有.mp3').status_code == 404
    assert client.delete('/api/v1/music/tracks/没有.mp3').status_code == 404
    assert agent.seen == []


def test_upload_is_handed_to_agent_and_removed(client, agent):
    response = client.post('/api/v1/music/tracks', params={'name': '新歌.mp3'}, content=b'ID3data')
    assert response.status_code == 201
    assert agent.files == [b'ID3data']
    assert agent.seen[0]['track'] == '新歌.mp3' and agent.seen[0]['size'] == 7
    assert list(client.app.state.music.upload_dir.iterdir()) == []


@pytest.mark.parametrize('name,status', [
    ('../x.mp3', 422), ('a\\b.mp3', 422), ('C:x.mp3', 422), ('.x.mp3', 422), ('nul.mp3', 422),
    ('x.exe', 415), ('x', 415), ('1.MP3', 409),
])
def test_upload_rejects_bad_names(client, agent, name, status):
    response = client.post('/api/v1/music/tracks', params={'name': name}, content=b'x')
    assert response.status_code == status
    assert agent.seen == []


def test_upload_limits(client, agent, monkeypatch):
    monkeypatch.setattr('backend.app.music.routes.MAX_UPLOAD_BYTES', 4)
    for content, status in ((b'12345', 413), (b'', 400)):
        assert client.post(
            '/api/v1/music/tracks', params={'name': 'n.mp3'}, content=content
        ).status_code == status
    assert list(client.app.state.music.upload_dir.iterdir()) == []


def test_delete(client, agent):
    assert client.delete('/api/v1/music/tracks/夜 曲.mp3').status_code == 200
    assert agent.seen[0]['action'] == 'delete'


def test_effects_are_separate_from_music(client, agent):
    assert command(client, action='effect', track='掌声.mp3').status_code == 200
    assert command(client, action='effect_stop').status_code == 200
    assert command(client, action='effect', track='1.mp3').status_code == 404
    assert command(client, action='play', track='掌声.mp3').status_code == 404
    assert client.delete('/api/v1/music/tracks/掌声.mp3').status_code == 404
    assert client.delete('/api/v1/music/tracks/掌声.mp3?kind=effect').status_code == 200
    for name, kind, status in (('1.mp3', 'effect', 201), ('掌声.mp3', 'effect', 409),
                               ('掌声.mp3', 'music', 201), ('x.mp3', 'other', 422)):
        response = client.post(
            '/api/v1/music/tracks', params={'name': name, 'kind': kind}, content=b'x')
        assert response.status_code == status
    assert [(c['action'], c.get('kind')) for c in agent.seen] == [
        ('effect', None), ('effect_stop', None), ('delete', 'effect'),
        ('download', 'effect'), ('download', 'music')]


def test_agent_without_effects_still_syncs(client):
    old = {key: value for key, value in state().items() if key != 'effects'}
    response = client.post('/api/v1/music/agent/sync', headers=HEADERS, json={'state': old})
    assert response.status_code == 200
    assert client.get('/api/v1/music').json()['state']['effects'] == []
