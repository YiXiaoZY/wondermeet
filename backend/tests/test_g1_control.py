import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.config import Settings


TOKEN = 'unitree-g1-control-test-token-0000000001'
NUMBER = 'G1-001'


class FakePublisher:
    def __init__(self):
        self.connected = True
        self.messages = []
        self.fail = False

    def publish(self, topic, payload):
        self.messages.append((topic, payload))
        return not self.fail


def sign(body, token=TOKEN):
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False)


def telemetry_body(number=NUMBER):
    return {
        'schema': 'wondermeet.g1.v1',
        'brand': 'unitree',
        'model': 'G1',
        'device_number': number,
        'state': {
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'battery_percent': 62,
            'health_status': 'normal',
        },
    }


def create_g1(client, number=NUMBER, ip='192.168.1.129'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': '宇树 G1',
        'brand': 'unitree',
        'model': 'G1',
        'ip': ip,
        'zone': '主展厅',
        'source': 'real',
    })
    assert response.status_code == 201, response.text
    return response.json()


def make_online(client, number=NUMBER):
    client.app.state.mqtt_ingest(
        f'wondermeet/robot/{number}/state', sign(telemetry_body(number)).encode()
    )


def decode_command(envelope):
    outer = json.loads(envelope)
    payload = outer['payload']
    expected = hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert hmac.compare_digest(outer['signature'], expected)
    return json.loads(payload)


def ack_body(session_id, sequence, *, action='state', status='succeeded', state='damp'):
    ack = {
        'session_id': session_id,
        'sequence': sequence,
        'action': action,
        'status': status,
        'code': 'state_call_succeeded',
        'message': 'Unitree state API returned success',
        'processed_at': datetime.now(timezone.utc).isoformat(),
        'return_code': 0,
    }
    if action == 'state':
        ack['state'] = state
    return {
        'schema': 'wondermeet.control.ack.v1',
        'brand': 'unitree',
        'model': 'G1',
        'device_number': NUMBER,
        'ack': ack,
    }


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def client(tmp_path, publisher):
    settings = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=True,
        bridge_env={'WONDERMEET_BRIDGE_TOKEN': TOKEN},
    )
    with TestClient(create_app(settings, control_publisher=publisher)) as value:
        yield value


def test_only_real_g1_001_is_authorised(client):
    target = create_g1(client)
    other = create_g1(client, number='G1-002', ip='192.168.1.130')
    assert target['control_supported'] is True
    assert other['control_supported'] is False

    target_status = client.get(f"/api/v1/g1/robots/{target['id']}/control").json()
    assert target_status['supported'] is True
    assert target_status['online'] is False
    assert '不在线' in target_status['reason']

    other_status = client.get(f"/api/v1/g1/robots/{other['id']}/control").json()
    assert other_status['supported'] is False
    response = client.post(f"/api/v1/g1/robots/{other['id']}/control/takeover", json={})
    assert response.status_code == 409


def test_takeover_combined_move_state_and_release_are_isolated(client, publisher):
    robot = create_g1(client)
    make_online(client)
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    status = client.get(base).json()
    assert status['enabled'] is True
    assert status['capabilities']['states'] == [
        'damp', 'stand_up', 'start', 'squat_up', 'zero_torque',
    ]
    assert status['capabilities']['state_labels']['stand_up'] == '锁定站立'
    assert status['capabilities']['state_labels']['start'] == '运控'
    assert status['capabilities']['state_labels']['squat_up'] == '蹲起'
    assert status['capabilities']['state_labels']['zero_torque'] == '零力矩'

    takeover = client.post(f'{base}/takeover', json={'operator': '测试员'})
    assert takeover.status_code == 200, takeover.text
    session_id = takeover.json()['session_id']

    move = client.post(f'{base}/commands', json={
        'session_id': session_id,
        'action': 'move',
        'directions': ['forward', 'left', 'forward'],
    })
    assert move.status_code == 200, move.text
    assert move.json()['sequence'] == 1
    topic, envelope = publisher.messages[-1]
    assert topic == 'wondermeet/robot/G1-001/control'
    message = decode_command(envelope)
    assert message['schema'] == 'wondermeet.control.v1'
    assert message['brand'] == 'unitree'
    assert message['model'] == 'G1'
    assert message['device_number'] == 'G1-001'
    assert message['command']['directions'] == ['forward', 'left']
    assert message['command']['speed'] == 'default'

    state = client.post(f'{base}/commands', json={
        'session_id': session_id,
        'action': 'state',
        'state': 'zero_torque',
    })
    assert state.status_code == 200, state.text
    assert decode_command(publisher.messages[-1][1])['command']['state'] == 'zero_torque'

    squat_up = client.post(f'{base}/commands', json={
        'session_id': session_id,
        'action': 'state',
        'state': 'squat_up',
    })
    assert squat_up.status_code == 200, squat_up.text
    assert decode_command(publisher.messages[-1][1])['command']['state'] == 'squat_up'

    release = client.post(f'{base}/release', json={'session_id': session_id})
    assert release.status_code == 204
    assert decode_command(publisher.messages[-1][1])['command']['action'] == 'stop'


def test_g1_control_requires_canonical_device_number(client):
    robot = create_g1(client, number='g1-001')
    assert robot['control_supported'] is False
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    assert client.get(base).json()['supported'] is False
    assert client.post(f'{base}/takeover', json={}).status_code == 409


def test_release_reports_stop_publish_failure(client, publisher):
    robot = create_g1(client)
    make_online(client)
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    session_id = client.post(f'{base}/takeover', json={}).json()['session_id']

    publisher.fail = True
    response = client.post(f'{base}/release', json={'session_id': session_id})
    assert response.status_code == 502
    assert '发送失败' in response.json()['detail']
    assert client.post(f'{base}/heartbeat', json={'session_id': session_id}).status_code == 409


def test_g1_command_models_reject_cross_brand_shapes(client):
    robot = create_g1(client)
    make_online(client)
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    session_id = client.post(f'{base}/takeover', json={}).json()['session_id']

    assert client.post(f'{base}/commands', json={
        'session_id': session_id, 'action': 'move',
    }).status_code == 422
    assert client.post(f'{base}/commands', json={
        'session_id': session_id, 'action': 'move',
        'direction': 'forward', 'directions': ['left'],
    }).status_code == 422
    assert client.post(f'{base}/commands', json={
        'session_id': session_id, 'action': 'state', 'state': 'stand',
    }).status_code == 422
    for removed_state in ('sit', 'squat'):
        assert client.post(f'{base}/commands', json={
            'session_id': session_id, 'action': 'state', 'state': removed_state,
        }).status_code == 422
    assert client.post(f'{base}/commands', json={
        'session_id': session_id, 'action': 'action', 'action_id': 'dance-1',
    }).status_code == 422


def test_signed_ack_is_verified_retained_and_queryable(client):
    robot = create_g1(client)
    make_online(client)
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    session_id = client.post(f'{base}/takeover', json={}).json()['session_id']
    result = client.post(f'{base}/commands', json={
        'session_id': session_id, 'action': 'state', 'state': 'damp',
    }).json()
    sequence = result['sequence']
    pending = client.get(
        f'{base}/acks/{sequence}', params={'session_id': session_id}
    ).json()
    assert pending == {'pending': True, 'ack': None}

    packet = sign(ack_body(session_id, sequence)).encode()
    assert client.app.state.g1_ack_ingest(
        'wondermeet/robot/G1-001/control/ack', packet
    ) is True
    received = client.get(
        f'{base}/acks/{sequence}', params={'session_id': session_id}
    ).json()
    assert received['pending'] is False
    assert received['ack']['status'] == 'succeeded'
    assert received['ack']['return_code'] == 0
    assert received['ack']['state'] == 'damp'


@pytest.mark.parametrize('failure', ['signature', 'topic', 'schema', 'device'])
def test_invalid_ack_is_rejected(client, failure):
    body = ack_body('session-12345678', 1)
    topic = 'wondermeet/robot/G1-001/control/ack'
    token = TOKEN
    if failure == 'signature':
        token = 'wrong-token'
    elif failure == 'topic':
        topic = 'wondermeet/robot/G1-002/control/ack'
    elif failure == 'schema':
        body['schema'] = 'wrong.schema'
    elif failure == 'device':
        body['device_number'] = 'G1-002'
    with pytest.raises(ValueError):
        client.app.state.g1_ack_ingest(topic, sign(body, token).encode())


def test_stop_without_session_uses_unique_identity(client, publisher):
    robot = create_g1(client)
    base = f"/api/v1/g1/robots/{robot['id']}/control"
    first = client.post(f'{base}/stop', json={})
    second = client.post(f'{base}/stop', json={})
    assert first.status_code == second.status_code == 200
    first_command = decode_command(publisher.messages[-2][1])['command']
    second_command = decode_command(publisher.messages[-1][1])['command']
    assert first_command['action'] == second_command['action'] == 'stop'
    assert first_command['session_id'] != second_command['session_id']
