import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.band.link import LinkError, LinkLost
from backend.app.band.profiles import AGIBOT, UNITREE
from backend.app.band.service import BandError, BandService, Cancelled
from backend.app.config import Settings


class FakeLink:
    port = 'COM9'

    def __init__(self):
        self.packets = []
        self.clock = lambda: 0
        self.fail = None
        self.closed = 0

    def open(self, baud):
        if self.fail:
            raise self.fail
        self.baud = baud

    def close(self):
        self.closed += 1

    def write(self, address, text):
        if self.fail:
            raise self.fail
        self.packets.append((round(self.clock() * 1000), address, text))

    def alive(self):
        return True


class VirtualBand(BandService):
    """用虚拟时钟同步执行流程；events 在指定时刻模拟操作员点击。"""

    def __init__(self, profile, data_dir):
        super().__init__(profile, FakeLink(), data_dir)
        self.time = 0.0
        self.events = []
        self.link.clock = self._now

    def _now(self):
        return self.time

    def _spawn(self, work):
        work()

    def _wait(self, run, ms):
        target = self.time + max(0, ms) / 1000
        while self.events and self.events[0][0] <= target:
            at, action = self.events.pop(0)
            self.time = max(self.time, at)
            action()
            if run.cancelled.is_set():
                raise Cancelled
        self.time = max(self.time, target)

    def _watch_link(self):
        pass


@pytest.fixture
def band(tmp_path):
    service = VirtualBand(AGIBOT, tmp_path)
    service.connect()
    service.prepare()
    service.link.packets.clear()
    service.time = 0.0
    return service


def drums(service):
    return [(at, text.strip()) for at, address, text in service.link.packets
            if address == '0011' and text != 'stop\n']


def test_prepare_seats_the_drummer_first(tmp_path):
    service = VirtualBand(AGIBOT, tmp_path)
    service.connect()
    service.prepare()
    assert service.link.packets == [
        (0, '0011', '000\n'), (300, '0044', 'ARMS_OFF\n'), (1300, '0022', 'PREPARE\n')]
    assert service.flow == 'ready'


def test_song_timeline_and_stop_order(band):
    band.events = [(40.0, band.stop)]
    band.play('007')
    assert band.link.packets[:11] == [
        (0, '0011', '007\n'), (19800, '0055', 'sing:001\n'),
        (21500, '0022', 'BPM 75.5\n'), (21560, '0022', 'BPM 75.5\n'), (21620, '0022', 'BPM 75.5\n'),
        (21920, '0044', '75.5\n'), (22070, '0044', '75.5\n'), (22220, '0044', '75.5\n'),
        (22520, '0003', '75.5\n'), (22580, '0003', '75.5\n'), (22640, '0003', '75.5\n')]
    assert [row[1] for row in band.link.packets[11:]] == [
        address for address in AGIBOT.finish_addresses for _ in range(3)]
    assert {row[2] for row in band.link.packets[11:]} == {'stop\n'}
    assert band.flow == 'ready'


def test_no_tempo_is_sent_after_stop(band):
    band.events = [(35.05, band.stop)]
    band.play('003')
    after = [text for at, _, text in band.link.packets if at >= 35050]
    assert set(after) == {'stop\n'}


def test_unitree_stops_by_broadcast(tmp_path):
    service = VirtualBand(UNITREE, tmp_path)
    service.connect()
    service.restore('ready')
    service.events = [(20.0, service.stop)]
    service.play('003')
    assert service.link.packets[-3:] == [
        (20000, 'FFFF', 'stop\n'), (20060, 'FFFF', 'stop\n'), (20120, 'FFFF', 'stop\n')]


def test_queue_plays_on_and_manual_stop_keeps_it(band):
    band.set_duration('001', 60)
    band.enqueue('003', first=True)
    band.enqueue('002', first=False)
    band.events = [(100.0, band.stop)]
    band.play('001')
    # 60 秒到时长（每 0.2 秒检查一次）→ 1 秒后停止（约 2.7 秒）→ 5 秒后下一首
    assert drums(band) == [(0, '001'), (68740, '003')]
    assert band.flow == 'ready' and not band.next_at
    assert [item['song_id'] for item in band.queue] == ['002']


def test_next_song_can_be_cancelled(band):
    band.set_duration('001', 60)
    band.enqueue('003', first=True)
    band.events = [(65.0, band.cancel_next)]
    band.play('001')
    assert drums(band) == [(0, '001')]
    assert band.flow == 'ready' and len(band.queue) == 1


def test_original_songs_enter_with_their_instrumental_versions(band):
    for number in range(1, 7):
        original, instrumental = band.songs[f'{number:03}'], band.songs[f'{number + 6:03}']
        assert (original.bpm, original.delay) == (instrumental.bpm, instrumental.delay)


def test_red_sun_uses_its_own_singer_action(band):
    start = band.time
    band.events = [(start + 38, band.stop)]
    band.play('099')
    packets = [(at - round(start * 1000), address, text) for at, address, text in band.link.packets
               if at < (start + 38) * 1000]
    assert (30600, '0055', 'sing:099\n') in packets
    assert (35000, '0022', 'BPM 100\n') in packets


def test_duration_limits_and_recording(band):
    with pytest.raises(BandError):
        band.set_duration('001', 26)
    band.events = [(90.0, band.song_ended)]
    band.play('001')
    assert band.durations['001'] == 90
    assert band.time < 100
    band.set_duration('001', None)
    assert band.status()['durations'] == {}


def test_lost_link_requires_stop_after_reconnect(band, tmp_path):
    def unplug():
        band.link.fail = LinkLost('USB 无线模块意外断开')
    band.events = [(3.0, unplug)]
    band.play('001')
    assert band.flow == 'disconnected' and band.recovery == 'stop_failed'
    assert '重新连接' in band.error

    restarted = VirtualBand(AGIBOT, tmp_path)
    restarted.initialize()
    restarted.connect()
    assert restarted.status()['can'].count('stop') == 1
    assert 'play' not in restarted.status()['can']
    restarted.stop()
    assert restarted.flow == 'ready'


def test_send_error_while_playing_waits_for_manual_stop(band):
    band.link.fail = LinkError('USB 无线模块发送超时')
    band.play('001')
    assert band.flow == 'playing' and band.error
    band.link.fail = None
    band.stop()
    assert band.flow == 'ready'


def test_switching_keeps_each_band_state(band, tmp_path):
    band.set_duration('001', 60)
    band.enqueue('003', first=True)
    band.switch('unitree')
    assert band.link.packets == [] and not band.link.closed
    assert band.flow == 'idle' and not band.queue and band.status()['durations'] == {}
    assert len(band.songs) == len(UNITREE.songs)
    band.prepare()
    assert [address for _, address, _ in band.link.packets] == ['0004', '0002']

    restarted = VirtualBand(AGIBOT, tmp_path)
    restarted.initialize()
    assert restarted.profile is UNITREE and restarted.recovery == 'ready'
    band.switch('agibot')
    assert band.flow == 'ready' and band.durations == {'001': 60}


def test_cannot_switch_while_a_song_may_be_playing(band):
    refused = []

    def attempt():
        with pytest.raises(BandError):
            band.switch('unitree')
        refused.append(band.flow)

    band.set_duration('001', 60)
    band.enqueue('003', first=True)
    band.events = [(5.0, attempt), (65.0, attempt), (66.0, band.cancel_next)]
    band.play('001')
    assert refused == ['playing', 'ready']  # 第二次是在等待自动播放下一首
    band.link.fail = LinkLost('USB 无线模块意外断开')
    band.play('001')
    assert band.flow == 'disconnected' and 'switch' not in band.status()['can']
    attempt()
    assert band.profile is AGIBOT


@pytest.fixture
def client(tmp_path):
    link = FakeLink()
    settings = Settings(data_dir=tmp_path, frontend_dir=tmp_path, poll=False)
    with TestClient(create_app(settings, band_link=link)) as value:
        value.link = link
        yield value


def test_api_flow_uses_real_threads(client):
    def command(**body):
        return client.post('/api/v1/band/commands', json={'band': 'agibot', **body})

    catalog = client.get('/api/v1/band/catalog').json()
    assert [song['id'] for song in catalog['songs']] == [song.id for song in AGIBOT.songs]
    assert command(action='play', song_id='001').status_code == 409
    assert command(action='connect', baud=9600).json()['flow'] == 'idle'
    assert command(action='connect').status_code == 409
    assert command(action='restore', flow='ready').json()['flow'] == 'ready'
    playing = command(action='play', song_id='000').json()
    assert playing['flow'] == 'playing' and playing['can'] == ['stop']
    assert command(action='play', song_id='001').status_code == 409
    assert command(action='stop').json()['flow'] == 'stopping'
    last = client.get('/api/v1/band').json()['log'][-1]['id']
    assert all(row['id'] > last for row in client.get(f'/api/v1/band?after={last}').json()['log'])
    assert command(action='queue_last', song_id='999').status_code == 404
    assert command(action='unqueue').status_code == 422
    assert command(action='fly').status_code == 422
    client.app.state.band.shutdown()
    assert client.link.closed and client.get('/api/v1/band').json()['recovery'] == 'stop_failed'


def test_stale_page_cannot_control_the_other_band(client):
    def command(**body):
        return client.post('/api/v1/band/commands', json=body)

    assert command(action='switch', band='nobody').status_code == 404
    command(action='connect', band='agibot')
    assert command(action='switch', band='unitree').json()['band'] == 'unitree'
    catalog = client.get('/api/v1/band/catalog?band=unitree').json()
    assert catalog['id'] == 'unitree' and [row['id'] for row in catalog['bands']] == ['unitree', 'agibot']
    assert command(action='restore', flow='ready', band='agibot').status_code == 409
    assert command(action='restore', flow='ready').status_code == 409
    command(action='restore', flow='ready', band='unitree')
    command(action='play', song_id='003', band='unitree')
    assert command(action='switch', band='agibot').status_code == 409
    assert command(action='stop', band='agibot').json()['flow'] == 'stopping'


def test_connect_failure_is_reported(client):
    client.link.fail = LinkError('没有找到 USB 无线模块')
    body = client.post('/api/v1/band/commands', json={'action': 'connect', 'band': 'agibot'}).json()
    assert body['flow'] == 'disconnected' and not body['linking']
    assert body['error'] == '没有找到 USB 无线模块'


def test_control_switch_disables_the_band(tmp_path):
    settings = Settings(data_dir=tmp_path, frontend_dir=tmp_path, poll=False, control_enabled=False)
    with TestClient(create_app(settings, band_link=FakeLink())) as client:
        response = client.post('/api/v1/band/commands', json={'action': 'connect', 'band': 'agibot'})
        assert response.status_code == 409
