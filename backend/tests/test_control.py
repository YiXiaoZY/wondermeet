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
BOOSTER_TOKEN = 'booster-token'
BOOSTER_NUMBER = 'K1-001'
ENGINEAI_TOKEN = 'engineai-token'
ENGINEAI_NUMBER = 'PM01-001'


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


def make_booster(client, number=BOOSTER_NUMBER, name='Booster 测试机', model='K1',
                 ip='192.168.1.127', zone='主展厅'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': name,
        'brand': 'booster',
        'model': model,
        'ip': ip,
        'zone': zone,
    })
    assert response.status_code == 201, response.text
    return response.json()


def ingest_booster(client, number=BOOSTER_NUMBER):
    body = {
        'schema': 'wondermeet.booster.v1',
        'brand': 'booster',
        'model': 'K1',
        'device_number': number,
        'state': {
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'battery_percent': 72,
            'health_status': 'normal',
        },
    }
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(BOOSTER_TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    client.app.state.mqtt_ingest(
        f'wondermeet/robot/{number}/state',
        json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False),
    )


def decode_booster(envelope):
    outer = json.loads(envelope)
    payload = outer['payload']
    expected = hmac.new(BOOSTER_TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert outer['signature'] == expected
    return json.loads(payload)


def make_engineai(client, number=ENGINEAI_NUMBER, name='众擎 PM01 测试机',
                  model='PM01', ip='192.168.1.134', zone='主展厅'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': name,
        'brand': 'engineai',
        'model': model,
        'ip': ip,
        'zone': zone,
    })
    assert response.status_code == 201, response.text
    return response.json()


def ingest_engineai(client, number=ENGINEAI_NUMBER, task='idle', available=('passive',)):
    body = {
        'schema': 'wondermeet.engineai.v1',
        'brand': 'engineai',
        'model': 'PM01',
        'device_number': number,
        'state': {
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'operating_state': task,
            'current_motion_task': task,
            'available_transition_motions': list(available),
            'health_status': 'normal',
            'diagnostic_scope': 'EngineAI ROS 2 /motion/motion_state',
        },
    }
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(ENGINEAI_TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    client.app.state.mqtt_ingest(
        f'wondermeet/robot/{number}/state',
        json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False),
    )


def decode_engineai(envelope):
    outer = json.loads(envelope)
    payload = outer['payload']
    expected = hmac.new(ENGINEAI_TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert outer['signature'] == expected
    return json.loads(payload)


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def client(tmp_path, publisher):
    configured = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=True,
        bridge_env={'WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN': TOKEN,
                    'WONDERMEET_BOOSTER_BRIDGE_TOKEN': BOOSTER_TOKEN,
                    'WONDERMEET_ENGINEAI_BRIDGE_TOKEN': ENGINEAI_TOKEN},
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
    assert status['capabilities']['actions'] == [
        {'id': 'dance-1', 'label': '跳舞1', 'duration': 12}
    ]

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


def test_booster_k1_capabilities_match_the_confirmed_actions(client, publisher):
    robot = make_booster(client)
    ingest_booster(client)
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['supported'] is True
    assert status['online'] is True
    capabilities = status['capabilities']
    # K1 没有 waist、也没有可用的 lie-down，暴露四个 RobotMode 键 + 舞狮模式。
    # 顺序跟遥控器一致：阻尼 → 准备 → 行走 → 足球 → 舞狮。
    assert capabilities['states'] == ['lock', 'stand', 'unlock', 'soccer', 'lion']
    assert capabilities['state_labels'] == {
        'lock': '阻尼模式', 'stand': '准备模式', 'unlock': '行走模式',
        'soccer': '足球模式', 'lion': '舞狮模式',
    }
    # 遥控器按键提示（用户确认：L2+Start 准备 / R2+A 行走 / L2+Back 阻尼 / LT+A 足球 /
    # L2+R2+UP 舞狮模式）。
    assert capabilities['state_keys'] == {
        'stand': 'L2 + Start',
        'unlock': 'R2 + A',
        'lock': 'L2 + Back',
        'soccer': 'LT + A',
        'lion': 'L2 + R2 + UP',
    }
    # 只放行有确定 SDK 调用的动作；踢球类只在足球模式下可用。
    assert [item['id'] for item in capabilities['actions']] == [
        'get-up', 'handshake', 'wave', 'cancel',
        'lion-prepare', 'lion-walk', 'lion-show-1', 'lion-show-2',
        'kick', 'power-kick',
    ]
    assert {item['id']: item['mode'] for item in capabilities['actions']} == {
        'get-up': 'prepare', 'handshake': 'walking', 'wave': 'walking', 'cancel': 'walking',
        'lion-prepare': 'walking', 'lion-walk': 'walking',
        'lion-show-1': 'walking', 'lion-show-2': 'walking',
        'kick': 'soccer', 'power-kick': 'soccer',
    }
    assert {item['id']: item.get('group') for item in capabilities['actions']} == {
        'get-up': None, 'handshake': None, 'wave': None, 'cancel': None,
        'lion-prepare': 'lion', 'lion-walk': 'lion',
        'lion-show-1': 'lion', 'lion-show-2': 'lion',
        'kick': None, 'power-kick': None,
    }

    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '测试员'}
    ).json()['session_id']

    crouch = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'crouch',
    })
    assert crouch.status_code == 409

    dance = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action', 'action_id': 'dance-1',
    })
    assert dance.status_code == 409

    wave = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action', 'action_id': 'wave',
    })
    assert wave.status_code == 200, wave.text
    topic, envelope = publisher.messages[-1]
    assert topic == 'wondermeet/robot/K1-001/control'
    message = decode_booster(envelope)
    assert message['brand'] == 'booster'
    assert message['device_number'] == 'K1-001'
    assert message['command']['action'] == 'action'
    assert message['command']['action_id'] == 'wave'

    # 舞狮四步都要能通过平台校验并发布；平台不负责状态机，桥端校验前置相位。
    for action_id in ('lion-prepare', 'lion-walk', 'lion-show-1', 'lion-show-2'):
        lion = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
            'session_id': session_id, 'action': 'action', 'action_id': action_id,
        })
        assert lion.status_code == 200, lion.text
        assert decode_booster(publisher.messages[-1][1])['command']['action_id'] == action_id

    # 舞狮模式状态键：平台只校验白名单并发布，机器人桥注入 L2+R2+UP。
    lion_state = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'lion',
    })
    assert lion_state.status_code == 200, lion_state.text
    assert decode_booster(publisher.messages[-1][1])['command']['state'] == 'lion'

    # 足球模式状态键与两个踢球动作都要能通过平台校验并发布出去。
    soccer = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'soccer',
    })
    assert soccer.status_code == 200, soccer.text
    assert decode_booster(publisher.messages[-1][1])['command']['state'] == 'soccer'

    for action_id in ('kick', 'power-kick'):
        kick = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
            'session_id': session_id, 'action': 'action', 'action_id': action_id,
        })
        assert kick.status_code == 200, kick.text
        assert decode_booster(publisher.messages[-1][1])['command']['action_id'] == action_id

    # 头部俯仰：K1 才有，命令体里带 pitch（弧度，负=抬头）。
    assert capabilities['head'] is True
    head = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'head', 'pitch': 0.65,
    })
    assert head.status_code == 200, head.text
    head_command = decode_booster(publisher.messages[-1][1])['command']
    assert head_command['action'] == 'head'
    assert head_command['pitch'] == 0.65


def test_head_control_rejects_bad_payloads_and_other_brands(client, publisher):
    robot = make_booster(client)
    ingest_booster(client)
    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '测试员'}
    ).json()['session_id']

    # 越界、缺 pitch、把 pitch 挂到别的指令上，都应在 pydantic 层就被拒。
    out_of_range = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'head', 'pitch': 1.2,
    })
    assert out_of_range.status_code == 422
    missing = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'head',
    })
    assert missing.status_code == 422
    wrong_action = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'forward', 'pitch': 0.2,
    })
    assert wrong_action.status_code == 422

    # 其它品牌没有 head 能力，平台层直接 409，不去打扰机器人。
    other = make_hightorque(client, number='HT-HEAD-001')
    ingest(client, number='HT-HEAD-001')
    other_session = client.post(
        f"/api/v1/robots/{other['id']}/control/takeover", json={'operator': '测试员'}
    ).json()['session_id']
    rejected = client.post(f"/api/v1/robots/{other['id']}/control/commands", json={
        'session_id': other_session, 'action': 'head', 'pitch': 0.2,
    })
    assert rejected.status_code == 409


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


def test_engineai_pm01_exposes_only_the_three_confirmed_states(client, publisher):
    robot = make_engineai(client)
    ingest_engineai(client)
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['supported'] is True
    assert status['online'] is True
    capabilities = status['capabilities']
    # PM01 首期只开放图像中三键对应的原厂状态，不开放移动、动作和群控。
    assert capabilities['move'] is False
    assert capabilities['rotate'] is False
    assert capabilities['states'] == ['idle', 'lock', 'stand', 'amp', 'terrain', 'balance']
    assert capabilities['state_labels'] == {
        'idle': '零力矩状态', 'lock': '阻尼状态', 'stand': '预备站立',
        'amp': '机械步态', 'terrain': '地形行走', 'balance': '下肢平衡',
    }
    assert capabilities['state_keys'] == {
        'idle': 'LB + Start', 'lock': 'LB + RB', 'stand': 'LB + A',
        'amp': 'LB + X', 'terrain': 'LB + Y', 'balance': 'LB + ↓',
    }
    assert capabilities['actions'] == []
    assert status['current_motion_task'] == 'idle'
    assert status['available_transition_motions'] == ['passive']
    assert client.get('/api/v1/control/group?brand=engineai').json()['enabled'] is False

    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '测试员'}
    ).json()['session_id']
    before = len(publisher.messages)
    for command in (
        {'action': 'move', 'direction': 'forward'},
        {'action': 'action', 'action_id': 'boxing-combo-1'},
        {'action': 'state', 'state': 'unlock'},
        {'action': 'state', 'state': 'stand'},
        {'action': 'state', 'state': 'amp'},
        {'action': 'state', 'state': 'boxing'},
    ):
        response = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
            'session_id': session_id, **command,
        })
        assert response.status_code == 409, response.text
        assert response.json()['detail'] in (
            '该设备不支持移动控制', '该设备不支持此动作', '该设备不支持此状态指令',
            '原厂当前状态不允许直接切换到该姿态',
        )
    assert len(publisher.messages) == before

    # idle → passive 在原厂状态机白名单内，平台只映射为 lock 并发布状态指令。
    lock = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'lock',
    })
    assert lock.status_code == 200, lock.text
    topic, envelope = publisher.messages[-1]
    assert topic == 'wondermeet/robot/PM01-001/control'
    message = decode_engineai(envelope)
    assert message['brand'] == 'engineai'
    assert message['model'] == 'PM01'
    assert message['device_number'] == 'PM01-001'
    assert message['command']['action'] == 'state'
    assert message['command']['state'] == 'lock'
    issued = datetime.fromisoformat(message['command']['issued_at'])
    expires = datetime.fromisoformat(message['command']['expires_at'])
    assert 29 <= (expires - issued).total_seconds() <= 31

    # 被动状态回报后，原厂允许 passive → pd_stand；平台按钮值仍叫 stand。
    ingest_engineai(client, task='passive', available=('idle', 'pd_stand'))
    stand = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'state', 'state': 'stand',
    })
    assert stand.status_code == 200, stand.text
    assert decode_engineai(publisher.messages[-1][1])['command']['state'] == 'stand'

    # 站立后原厂列出的步态（LB+X/Y/↓）才可切换；平台按钮值分别为 amp/terrain/balance。
    ingest_engineai(
        client, task='pd_stand',
        available=('passive', 'rl_amp', 'rl_terrain', 'lower_body_balance'),
    )
    for state in ('amp', 'terrain', 'balance'):
        response = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
            'session_id': session_id, 'action': 'state', 'state': state,
        })
        assert response.status_code == 200, response.text
        assert decode_engineai(publisher.messages[-1][1])['command']['state'] == state
    # 进入步态后 PM01 仍不开放移动。
    ingest_engineai(client, task='rl_terrain', available=('pd_stand', 'passive'))
    move = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'move', 'direction': 'forward',
    })
    assert move.status_code == 409


def test_engineai_pm01_release_and_expiry_never_auto_damp(client, publisher):
    robot = make_engineai(client)
    ingest_engineai(client)
    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).json()['session_id']
    before = len(publisher.messages)
    # 释放接管不能把处于站立保持的 PM01 切到阻尼姿态。
    release = client.post(
        f"/api/v1/robots/{robot['id']}/control/release", json={'session_id': session_id}
    )
    assert release.status_code == 204
    assert len(publisher.messages) == before

    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).json()['session_id']
    control = client.app.state.control
    real_clock = control.clock
    control.clock = lambda: real_clock() + 100
    control.sweep()
    control.clock = real_clock
    assert control.sessions == {}
    assert len(publisher.messages) == before

    # 显式急停仍然必须立即发布 stop（桥端映射到 passive）。
    stop = client.post(f"/api/v1/robots/{robot['id']}/control/stop", json={})
    assert stop.status_code == 200, stop.text
    assert len(publisher.messages) == before + 1
    command = decode_engineai(publisher.messages[-1][1])['command']
    assert command['action'] == 'stop'
    assert command['session_id'] == 'emergency-stop'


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
    assert body['state_labels'] == {}
    assert body['scheduled'] is False
    assert body['actions'] == [
        {'id': 'dance-1', 'label': '跳舞1', 'mode': None, 'group': None, 'duration': 12.0}
    ]
    assert body['moves'] == ['turn_left', 'turn_right']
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
    assert body['execute_at'] is None
    assert body['rejected'] == []
    assert {item['robot_id'] for item in body['accepted']} == {first['id'], second['id']}
    assert len(publisher.messages) == before + 2

    messages = [decode(envelope) for _, envelope in publisher.messages[before:]]
    assert {message['device_number'] for message in messages} == {'HQ-001', 'HQ-002'}
    for message in messages:
        command = message['command']
        assert 'execute_at' not in command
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
    assert 'execute_at' not in command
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


def test_group_turn_and_stop_are_published_without_confirmation(client, publisher):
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
        'command': {'type': 'move', 'direction': 'turn_left'},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['command'] == {'type': 'move', 'direction': 'turn_left'}
    assert body['rejected'] == []
    assert len(publisher.messages) == before + 2

    messages = [decode(envelope) for _, envelope in publisher.messages[before:]]
    assert {message['device_number'] for message in messages} == {'HQ-001', 'HQ-002'}
    for message in messages:
        command = message['command']
        assert 'execute_at' not in command
        assert command['action'] == 'move'
        assert command['direction'] == 'turn_left'
        assert command['session_id'].startswith('group-')
        issued = datetime.fromisoformat(command['issued_at'])
        expires = datetime.fromisoformat(command['expires_at'])
        assert 0.7 <= (expires - issued).total_seconds() <= 0.9

    before_stop = len(publisher.messages)
    stop = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'stop'},
    })
    assert stop.status_code == 200, stop.text
    assert len(publisher.messages) == before_stop + 2
    for _, envelope in publisher.messages[before_stop:]:
        command = decode(envelope)['command']
        assert 'execute_at' not in command
        assert command['action'] == 'stop'
        issued = datetime.fromisoformat(command['issued_at'])
        expires = datetime.fromisoformat(command['expires_at'])
        assert 4.5 <= (expires - issued).total_seconds() <= 5.5

    invalid = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Hi',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'move', 'direction': 'forward'},
    })
    assert invalid.status_code == 422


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


def test_mini_pi_does_not_advertise_actions(client, publisher):
    robot = make_hightorque(
        client, number='HQ-003', name='高擎 Mini Pi', model='Mini Pi', ip='192.168.1.132'
    )
    ingest(client, number='HQ-003', model='Mini Pi')
    status = client.get(f"/api/v1/robots/{robot['id']}/control").json()
    assert status['capabilities']['actions'] == []
    assert status['capabilities']['states'] == ['stand', 'unlock', 'lock', 'crouch']

    session_id = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={}
    ).json()['session_id']
    before = len(publisher.messages)
    response = client.post(f"/api/v1/robots/{robot['id']}/control/commands", json={
        'session_id': session_id, 'action': 'action', 'action_id': 'dance-1',
    })
    assert response.status_code == 409
    assert response.json()['detail'] == '该设备不支持此动作'
    assert len(publisher.messages) == before


def test_group_actions_follow_the_selected_model(client, publisher):
    robot = make_hightorque(
        client, number='HQ-003', name='高擎 Mini Pi', model='Mini Pi', ip='192.168.1.132'
    )
    ingest(client, number='HQ-003', model='Mini Pi')

    status = client.get('/api/v1/control/group?brand=hightorque').json()
    model = next(item for item in status['models'] if item['model'] == 'Mini Pi')
    assert model['actions'] == []

    before = len(publisher.messages)
    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'hightorque',
        'model': 'Mini Pi',
        'robot_ids': [robot['id']],
        'command': {'type': 'action', 'action_id': 'dance-1'},
    })
    assert response.status_code == 409
    assert response.json()['detail'] == '该型号不支持此动作'
    assert len(publisher.messages) == before


def test_group_status_supports_booster_k1(client):
    first = make_booster(client)
    second = make_booster(
        client, number='K1-002', name='Booster 二号', ip='192.168.1.128'
    )
    ingest_booster(client)
    ingest_booster(client, number='K1-002')

    status = client.get('/api/v1/control/group?brand=booster')
    assert status.status_code == 200, status.text
    body = status.json()
    assert body['enabled'] is True
    assert body['brand'] == 'booster'
    assert body['scheduled'] is True
    assert body['states'] == ['lock', 'stand', 'unlock', 'soccer', 'lion']
    assert body['state_labels'] == {
        'lock': '阻尼模式',
        'stand': '准备模式',
        'unlock': '行走模式',
        'soccer': '足球模式',
        'lion': '舞狮模式',
    }
    assert body['moves'] == ['turn_left', 'turn_right']
    assert {item['id'] for item in body['actions']} == {
        'get-up', 'handshake', 'wave', 'cancel',
        'lion-prepare', 'lion-walk', 'lion-show-1', 'lion-show-2',
        'kick', 'power-kick',
    }
    lion = [item for item in body['actions'] if item['group'] == 'lion']
    assert {item['id'] for item in lion} == {
        'lion-prepare', 'lion-walk', 'lion-show-1', 'lion-show-2',
    }
    assert len(body['models']) == 1
    model = body['models'][0]
    assert model['model'] == 'K1'
    assert {robot['id'] for robot in model['robots']} == {first['id'], second['id']}
    assert all(robot['selectable'] for robot in model['robots'])


def test_group_state_and_action_reach_every_booster_robot(client, publisher):
    first = make_booster(client)
    second = make_booster(
        client, number='K1-002', name='Booster 二号', ip='192.168.1.128'
    )
    ingest_booster(client)
    ingest_booster(client, number='K1-002')
    before = len(publisher.messages)

    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id'], second['id']],
        'operator': '群控员',
        'command': {'type': 'state', 'state': 'lion'},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['execute_at'] is not None
    assert body['rejected'] == []
    assert {item['robot_id'] for item in body['accepted']} == {first['id'], second['id']}
    assert len(publisher.messages) == before + 2

    messages = [decode_booster(envelope) for _, envelope in publisher.messages[before:]]
    assert {message['device_number'] for message in messages} == {'K1-001', 'K1-002'}
    assert len({message['command']['execute_at'] for message in messages}) == 1
    assert {message['command']['execute_at'] for message in messages} == {body['execute_at']}
    for message in messages:
        command = message['command']
        assert command['action'] == 'state'
        assert command['state'] == 'lion'
        assert command['session_id'].startswith('group-')
        issued = datetime.fromisoformat(command['issued_at'])
        execute = datetime.fromisoformat(command['execute_at'])
        expires = datetime.fromisoformat(command['expires_at'])
        assert 0.7 <= (execute - issued).total_seconds() <= 0.9
        assert 29 <= (expires - execute).total_seconds() <= 31

    before_action = len(publisher.messages)
    action = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'action', 'action_id': 'lion-prepare'},
    })
    assert action.status_code == 200, action.text
    assert len(publisher.messages) == before_action + 2
    action_messages = []
    for _, envelope in publisher.messages[before_action:]:
        command = decode_booster(envelope)['command']
        action_messages.append(command)
        assert command['action'] == 'action'
        assert command['action_id'] == 'lion-prepare'
        execute = datetime.fromisoformat(command['execute_at'])
        expires = datetime.fromisoformat(command['expires_at'])
        assert 9 <= (expires - execute).total_seconds() <= 11
    assert len({command['execute_at'] for command in action_messages}) == 1

    # 高擎专有的 dance-1 不能借群控下发给 K1。
    before_invalid = len(publisher.messages)
    invalid = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id']],
        'command': {'type': 'action', 'action_id': 'dance-1'},
    })
    assert invalid.status_code == 409
    assert invalid.json()['detail'] == '该设备不支持此动作'
    assert len(publisher.messages) == before_invalid


def test_group_turn_and_stop_reach_booster_robots(client, publisher):
    first = make_booster(client)
    second = make_booster(
        client, number='K1-002', name='Booster 二号', ip='192.168.1.128'
    )
    ingest_booster(client)
    ingest_booster(client, number='K1-002')
    before = len(publisher.messages)

    turn = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'move', 'direction': 'turn_right'},
    })
    assert turn.status_code == 200, turn.text
    assert len(publisher.messages) == before + 2
    turn_commands = [decode_booster(envelope)['command'] for _, envelope in publisher.messages[before:]]
    assert len({command['execute_at'] for command in turn_commands}) == 1
    for command in turn_commands:
        assert command['action'] == 'move'
        assert command['direction'] == 'turn_right'
        assert command['session_id'].startswith('group-')

    before_stop = len(publisher.messages)
    stop = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'stop'},
    })
    assert stop.status_code == 200, stop.text
    assert len(publisher.messages) == before_stop + 2
    stop_commands = [decode_booster(envelope)['command'] for _, envelope in publisher.messages[before_stop:]]
    assert len({command['execute_at'] for command in stop_commands}) == 1
    for command in stop_commands:
        assert command['action'] == 'stop'

    invalid = client.post('/api/v1/control/group/commands', json={
        'brand': 'booster',
        'model': 'K1',
        'robot_ids': [first['id'], second['id']],
        'command': {'type': 'move', 'direction': 'forward'},
    })
    assert invalid.status_code == 422


def test_group_rejects_brand_without_group_control(client, publisher):
    body = client.get('/api/v1/control/group?brand=unitree').json()
    assert body['enabled'] is False
    assert body['states'] == []
    assert body['moves'] == []
    assert body['reason'] == '该品牌暂不支持群控'

    before = len(publisher.messages)
    response = client.post('/api/v1/control/group/commands', json={
        'brand': 'unitree',
        'model': 'G1',
        'robot_ids': ['missing'],
        'command': {'type': 'state', 'state': 'stand'},
    })
    assert response.status_code == 409
    assert response.json()['detail'] == '该品牌暂不支持群控'
    assert len(publisher.messages) == before


def test_control_environment_settings(monkeypatch):
    monkeypatch.setenv('WONDERMEET_CONTROL_ENABLED', 'yes')
    monkeypatch.setenv('WONDERMEET_CONTROL_LEASE_SECONDS', '999')
    monkeypatch.setenv('WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS', 'abc')
    settings = Settings.from_env()
    assert settings.control_enabled is True
    assert settings.control_lease_seconds == 120
    assert settings.group_execute_lead_seconds == 0.8


def test_group_execute_lead_is_bounded(monkeypatch):
    monkeypatch.setenv('WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS', '0.01')
    assert Settings.from_env().group_execute_lead_seconds == 0.05
    monkeypatch.setenv('WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS', '9')
    assert Settings.from_env().group_execute_lead_seconds == 3.0
    monkeypatch.setenv('WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS', 'nan')
    assert Settings.from_env().group_execute_lead_seconds == 0.8


def test_control_is_enabled_by_default(monkeypatch):
    monkeypatch.delenv('WONDERMEET_CONTROL_ENABLED', raising=False)
    assert Settings.from_env().control_enabled is True
    assert Settings().control_enabled is True
