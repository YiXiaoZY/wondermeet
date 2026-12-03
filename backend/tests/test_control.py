import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.config import Settings


TOKEN = 'hightorque-token'
NUMBER = 'HQ-001'


class FakePublisher:
    def __init__(self):
        self.connected = True
        self.messages = []
        self.fail = False

    def publish(self, topic, payload):
        if self.fail:
            return False
        self.messages.append((topic, payload))
        return True


def hightorque_state(number=NUMBER, model='Mini Hi', **overrides):
    inner = {
        'observed_at': datetime.now(timezone.utc).isoformat(),
        'battery_percent': 88,
        'health_status': 'normal',
    }
    inner.update(overrides)
    return {
        'schema': 'wondermeet.hightorque.v1',
        'brand': 'hightorque',
        'model': model,
        'device_number': number,
        'state': inner,
    }


def signed(body):
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False)


def ingest(client, number=NUMBER, model='Mini Hi', body=None):
    client.app.state.mqtt_ingest(
        f'wondermeet/robot/{number}/state',
        signed(body or hightorque_state(number=number, model=model)),
    )


def decode(envelope):
    outer = json.loads(envelope)
    payload = outer['payload']
    expected = hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert outer['signature'] == expected
    return json.loads(payload)


def make_hightorque(client, number=NUMBER, name='高擎测试机', model='Mini Hi',
                    ip='192.168.1.130', zone='主展厅'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': name,
        'brand': 'hightorque',
        'model': model,
        'ip': ip,
        'zone': zone,
    })
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def client(tmp_path, publisher):
    configured = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=True,
        bridge_env={'WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN': TOKEN},
    )
    with TestClient(create_app(configured, control_publisher=publisher)) as test_client:
        yield test_client


def test_takeover_requires_online_robot(client):
    robot = make_hightorque(client)
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['supported'] is True
    assert status['enabled'] is True
    assert status['online'] is False
    assert '不在线' in status['reason']
    assert client.post(f"/api/v1/robots/{robot['id']}/control/takeover", json={}).status_code == 409


def test_move_state_and_release_are_signed(client, publisher):
    robot = make_hightorque(client)
    ingest(client)
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['online'] is True
    assert status['reason'] is None
    assert status['capabilities']['states'] == ['stand', 'unlock', 'lock', 'crouch']

    takeover = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '测试员'}
    )
    assert takeover.status_code == 200, takeover.text
    session_id = takeover.json()['session_id']
    assert takeover.json()['lease_seconds'] == 15

    move = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'forward',
    })
    assert move.status_code == 200, move.text
    topic, envelope = publisher.messages[-1]
    assert topic == 'wondermeet/robot/HQ-001/control'
    message = decode(envelope)
    assert message['schema'] == 'wondermeet.control.v1'
    assert message['brand'] == 'hightorque'
    assert message['device_number'] == 'HQ-001'
    command = message['command']
    assert command['action'] == 'move'
    assert command['direction'] == 'forward'
    assert command['speed'] == 'default'
    assert command['sequence'] == 1
    issued = datetime.fromisoformat(command['issued_at'])
    expires = datetime.fromisoformat(command['expires_at'])
    assert 0.5 <= (expires - issued).total_seconds() <= 1.5

    stand = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'stand',
    })
    assert stand.status_code == 200, stand.text
    assert decode(publisher.messages[-1][1])['command']['state'] == 'stand'

    assert client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).status_code == 409

    release = client.post(
        f"/api/v1/robots/{robot['id']}/control/release", json={'session_id': session_id}
    )
    assert release.status_code == 204
    assert decode(publisher.messages[-1][1])['command']['action'] == 'stop'

    after = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'left',
    })
    assert after.status_code == 409


def test_action_command_is_whitelisted_and_published(client, publisher):
    robot = make_hightorque(client)
    ingest(client)
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['capabilities']['actions'] == [{'id': 'dance-1', 'label': '跳舞1'}]

    takeover = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '测试员'}
    )
    assert takeover.status_code == 200, takeover.text
    session_id = takeover.json()['session_id']

    response = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action', 'action_id': 'dance-1',
    })
    assert response.status_code == 200, response.text
    assert response.json()['action_id'] == 'dance-1'
    command = decode(publisher.messages[-1][1])['command']
    assert command['action'] == 'action'
    assert command['action_id'] == 'dance-1'
    issued = datetime.fromisoformat(command['issued_at'])
    expires = datetime.fromisoformat(command['expires_at'])
    assert 9 <= (expires - issued).total_seconds() <= 11

    before = len(publisher.messages)
    rejected = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action', 'action_id': 'dance',
    })
    assert rejected.status_code == 409
    assert len(publisher.messages) == before


def test_action_payload_validation(client):
    robot = make_hightorque(client)
    ingest(client)
    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).json()['session_id']

    missing = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action',
    })
    assert missing.status_code == 422

    wrong = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'forward', 'action_id': 'dance-1',
    })
    assert wrong.status_code == 422


def test_stop_without_session_is_allowed(client, publisher):
    robot = make_hightorque(client)
    ingest(client)
    response = client.post(f"/api/v1/robots/{robot['id']}/control/stop", json={})
    assert response.status_code == 200, response.text
    command = decode(publisher.messages[-1][1])['command']
    assert command['action'] == 'stop'
    assert command['session_id'] == 'emergency-stop'


def test_expired_session_is_stopped_and_dropped(client, publisher):
    robot = make_hightorque(client)
    ingest(client)
    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).json()['session_id']
    control = client.app.state.control
    real_clock = control.clock
    control.clock = lambda: real_clock() + 100
    control.sweep()
    control.clock = real_clock
    assert control.sessions == {}
    assert decode(publisher.messages[-1][1])['command']['action'] == 'stop'
    response = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'forward',
    })
    assert response.status_code == 409


def test_control_disabled_returns_503(tmp_path, publisher):
    configured = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=False,
        bridge_env={'WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN': TOKEN},
    )
    with TestClient(create_app(configured, control_publisher=publisher)) as client:
        robot = make_hightorque(client)
        ingest(client)
        status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
        assert status['configured'] is False
        assert status['enabled'] is False
        assert '未启用' in status['reason']
        response = client.post(f"/api/v1/robots/{robot['id']}/control/takeover", json={})
        assert response.status_code == 503


def test_unsupported_brand_cannot_take_over(client):
    response = client.post('/api/v1/robots', json={
        'number': 'G1-009',
        'name': '宇树测试机',
        'brand': 'unitree',
        'model': 'G1',
        'ip': '192.168.1.120',
    })
    assert response.status_code == 201, response.text
    robot = response.json()
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['supported'] is False
    assert status['reason'] == '该设备暂不支持接管控制'
    assert client.post(f"/api/v1/robots/{robot['id']}/control/takeover", json={}).status_code == 409


def test_group_status_groups_same_model_robots(client):
    first = make_hightorque(client)
    second = make_hightorque(
        client, number='HQ-002', name='高擎二号', ip='192.168.1.131'
    )
    ingest(client)
    ingest(client, number='HQ-002')

    status = client.get('/api/v1/control/group?brand=hightorque')
    assert status.status_code == 200, status.text
    body = status.json()
    assert body['enabled'] is True
    assert body['brand'] == 'hightorque'
    assert body['states'] == ['stand', 'unlock', 'lock', 'crouch']
    assert body['actions'] == [{'id': 'dance-1', 'label': '跳舞1'}]
    assert len(body['models']) == 1
    model = body['models'][0]
    assert model['model'] == 'Mini Hi'
    assert {robot['id'] for robot in model['robots']} == {first['id'], second['id']}
    assert all(robot['selectable'] for robot in model['robots'])


def test_group_state_command_is_published_to_every_robot(client, publisher):
    first = make_hightorque(client)
    second = make_hightorque(
        client, number='HQ-002', name='高擎二号', ip='192.168.1.131'
    )
    ingest(client)
    ingest(client, number='HQ-002')
    before = len(publisher.messages)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'operator': '群控员',
        'command': {'type': 'state', 'state': 'stand'},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['command'] == {'type': 'state', 'state': 'stand'}
    assert body['rejected'] == []
    assert {item['robot_id'] for item in body['accepted']} == {first['id'], second['id']}
    assert len(publisher.messages) == before + 2

    messages = [decode(envelope) for _, envelope in publisher.messages[before:]]
    assert {message['device_number'] for message in messages} == {'HQ-001', 'HQ-002'}
    for message in messages:
        command = message['command']
        assert command['action'] == 'state'
        assert command['state'] == 'stand'
        assert command['session_id'].startswith('group-')
        issued = datetime.fromisoformat(command['issued_at'])
        expires = datetime.fromisoformat(command['expires_at'])
        assert 29 <= (expires - issued).total_seconds() <= 31


def test_group_action_command_uses_whitelist_and_ttl(client, publisher):
    robot = make_hightorque(client)
    ingest(client)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [robot['id']],
        'command': {'type': 'action', 'action_id': 'dance-1'},
    })
    assert response.status_code == 200, response.text
    command = decode(publisher.messages[-1][1])['command']
    assert command['action'] == 'action'
    assert command['action_id'] == 'dance-1'
    issued = datetime.fromisoformat(command['issued_at'])
    expires = datetime.fromisoformat(command['expires_at'])
    assert 9 <= (expires - issued).total_seconds() <= 11

    before = len(publisher.messages)
    rejected = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [robot['id']],
        'command': {'type': 'action', 'action_id': 'dance'},
    })
    assert rejected.status_code == 409
    assert len(publisher.messages) == before


def test_group_rejects_offline_robot_before_publishing(client, publisher):
    first = make_hightorque(client)
    second = make_hightorque(
        client, number='HQ-002', name='高擎二号', ip='192.168.1.131'
    )
    ingest(client)
    before = len(publisher.messages)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'state', 'state': 'stand'},
    })
    assert response.status_code == 409
    assert '不在线' in response.json()['detail']
    assert len(publisher.messages) == before


def test_group_rejects_robot_under_single_control(client, publisher):
    first = make_hightorque(client)
    second = make_hightorque(
        client, number='HQ-002', name='高擎二号', ip='192.168.1.131'
    )
    ingest(client)
    ingest(client, number='HQ-002')
    takeover = client.post(
        f"/api/v1/robots/{first['id']}/control/takeover", json={'operator': '单机操作员'}
    )
    assert takeover.status_code == 200, takeover.text
    before = len(publisher.messages)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'state', 'state': 'stand'},
    })
    assert response.status_code == 409
    assert '正在被' in response.json()['detail']
    assert len(publisher.messages) == before


def test_group_rejects_mixed_model(client, publisher):
    first = make_hightorque(client)
    second = make_hightorque(
        client, number='HQ-003', name='高擎 Mini Pi', model='Mini Pi',
        ip='192.168.1.132',
    )
    ingest(client)
    ingest(client, number='HQ-003', model='Mini Pi')
    before = len(publisher.messages)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'state', 'state': 'stand'},
    })
    assert response.status_code == 409
    assert '型号不一致' in response.json()['detail']
    assert len(publisher.messages) == before


def test_group_disabled_returns_503_and_reason(tmp_path, publisher):
    configured = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=False,
        bridge_env={'WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN': TOKEN},
    )
    with TestClient(create_app(configured, control_publisher=publisher)) as client:
        status = client.get('/api/v1/control/group?brand=hightorque').json()
        assert status['enabled'] is False
        assert '未启用' in status['reason']

        response = client.post('/api/v1/control/group/commands', json={
            'brand': 'hightorque',
            'model': 'Mini Hi',
            'robot_ids': ['missing'],
            'command': {'type': 'state', 'state': 'stand'},
        })
        assert response.status_code == 503


def test_control_environment_settings(monkeypatch):
    monkeypatch.setenv('WONDERMEET_CONTROL_ENABLED', 'yes')
    monkeypatch.setenv('WONDERMEET_CONTROL_LEASE_SECONDS', '999')
    settings = Settings.from_env()
    assert settings.control_enabled is True
    assert settings.control_lease_seconds == 120