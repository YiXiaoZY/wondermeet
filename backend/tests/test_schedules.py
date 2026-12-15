import hashlib
import hmac
import json
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.config import Settings


TOKEN = 'booster-token'
NUMBER = 'K1-001'
SECOND_NUMBER = 'K1-002'
HIGHTORQUE_TOKEN = 'hightorque-token'
ENGINEAI_TOKEN = 'engineai-token'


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


def signed(body, token=TOKEN):
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False)


def ingest(client, number=NUMBER):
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
    client.app.state.mqtt_ingest(f'wondermeet/robot/{number}/state', signed(body))


def decode(envelope, token=TOKEN):
    outer = json.loads(envelope)
    payload = outer['payload']
    expected = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert outer['signature'] == expected
    return json.loads(payload)


def make_booster(client, number=NUMBER, name='Booster 测试机', model='K1',
                 ip='192.168.1.127'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': name,
        'brand': 'booster',
        'model': model,
        'ip': ip,
        'zone': '主展厅',
    })
    assert response.status_code == 201, response.text
    return response.json()


def make_hightorque(client, number='HQ-001', model='Mini Hi'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': '高擎测试机',
        'brand': 'hightorque',
        'model': model,
        'ip': '192.168.1.130',
        'zone': '主展厅',
    })
    assert response.status_code == 201, response.text
    return response.json()


def ingest_engineai(client, number='PM01-001', task='idle', available=None):
    body = {
        'schema': 'wondermeet.engineai.v1',
        'brand': 'engineai',
        'model': 'PM01',
        'device_number': number,
        'state': {
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'operating_state': task,
            'current_motion_task': task,
            'available_transition_motions': list(available or ['passive']),
            'health_status': 'normal',
        },
    }
    client.app.state.mqtt_ingest(
        f'wondermeet/robot/{number}/state', signed(body, ENGINEAI_TOKEN)
    )


def make_engineai(client, number='PM01-001'):
    response = client.post('/api/v1/robots', json={
        'number': number,
        'name': '众擎 PM01 测试机',
        'brand': 'engineai',
        'model': 'PM01',
        'ip': '192.168.160.109',
        'zone': '测试区',
    })
    assert response.status_code == 201, response.text
    return response.json()


def payload(robot_ids, steps, *, mode='single', enabled=False, repeat_count=1,
            loop_delay_seconds=0, brand='booster', model='K1', name='测试编排'):
    return {
        'name': name,
        'mode': mode,
        'brand': brand,
        'model': model,
        'robot_ids': robot_ids,
        'steps': steps,
        'repeat_count': repeat_count,
        'loop_delay_seconds': loop_delay_seconds,
        'enabled': enabled,
    }


def create_schedule(client, body, expected=201):
    response = client.post('/api/v1/schedules', json=body)
    assert response.status_code == expected, response.text
    return response.json()


def wait_for(client, schedule_id, statuses=('done',), timeout=8):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get(f'/api/v1/schedules/{schedule_id}').json()
        if last['status'] in statuses:
            return last
        time.sleep(0.05)
    raise AssertionError(f'schedule did not reach {statuses}: {last}')


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def client(tmp_path, publisher):
    configured = Settings(
        data_dir=tmp_path,
        poll=False,
        control_enabled=True,
        bridge_env={
            'WONDERMEET_BOOSTER_BRIDGE_TOKEN': TOKEN,
            'WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN': HIGHTORQUE_TOKEN,
            'WONDERMEET_ENGINEAI_BRIDGE_TOKEN': ENGINEAI_TOKEN,
        },
    )
    with TestClient(create_app(configured, control_publisher=publisher)) as test_client:
        yield test_client


def test_catalog_exposes_whitelisted_states_actions_and_robots(client):
    robot = make_booster(client)
    ingest(client)
    catalog = client.get('/api/v1/schedules/catalog').json()
    booster = next(item for item in catalog['brands'] if item['id'] == 'booster')
    model = next(item for item in booster['models'] if item['model'] == 'K1')
    assert booster['group_supported'] is True
    assert 'lion' in model['states']
    assert model['state_labels']['lion'] == '舞狮模式'
    action_ids = {item['id'] for item in model['actions']}
    assert {'lion-prepare', 'lion-walk', 'lion-show-2'}.issubset(action_ids)
    durations = {item['id']: item.get('duration') for item in model['actions']}
    assert durations['lion-show-2'] == 42
    assert durations['lion-prepare'] == 4
    assert durations['lion-walk'] == 0
    entry = next(item for item in model['robots'] if item['id'] == robot['id'])
    assert entry['online'] is True
    assert entry['selectable'] is True
    assert catalog['control_enabled'] is True


def test_single_schedule_runs_state_action_and_releases(client, publisher):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload([robot['id']], [
        {'type': 'state', 'state': 'lion'},
        {'type': 'action', 'action_id': 'lion-show-2', 'wait_after': 0.1},
        {'type': 'wait', 'seconds': 0.1},
    ]))
    assert schedule['status'] == 'disabled'
    assert schedule['steps'][0]['label'] == '舞狮模式'
    assert schedule['steps'][1]['label'] == '舞狮表演 2'

    started = client.post(f"/api/v1/schedules/{schedule['id']}/start")
    assert started.status_code == 200, started.text
    done = wait_for(client, schedule['id'])
    assert done['status'] == 'done'
    assert done['last_status'] == 'done'
    assert done['enabled'] is False
    assert done['runtime']['cycle'] == 1

    commands = [
        (topic, decode(envelope)) for topic, envelope in publisher.messages
    ]
    assert all(topic == f'wondermeet/robot/{NUMBER}/control' for topic, _ in commands)
    inner = [message['command'] for _, message in commands]
    assert [item['action'] for item in inner] == ['state', 'action', 'stop']
    assert inner[0]['state'] == 'lion'
    assert inner[1]['action_id'] == 'lion-show-2'
    assert len({item['session_id'] for item in inner}) == 1


def test_creating_without_enabled_keeps_the_task_off(client, publisher):
    robot = make_booster(client)
    body = payload([robot['id']], [{'type': 'state', 'state': 'stand'}])
    body.pop('enabled')
    schedule = create_schedule(client, body)
    assert schedule['enabled'] is False
    assert schedule['status'] == 'disabled'
    assert publisher.messages == []


def test_switch_on_starts_without_a_clock(client, publisher):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}], enabled=True,
    ))
    assert schedule['status'] in ('pending', 'running')
    done = wait_for(client, schedule['id'])
    assert done['status'] == 'done'
    assert done['enabled'] is False
    assert decode(publisher.messages[0][1])['command']['state'] == 'stand'


def test_group_schedule_reaches_every_robot_and_stops_each(client, publisher):
    first = make_booster(client)
    second = make_booster(
        client, number=SECOND_NUMBER, name='Booster 二号机', ip='192.168.1.128'
    )
    ingest(client, NUMBER)
    ingest(client, SECOND_NUMBER)
    schedule = create_schedule(client, payload(
        [first['id'], second['id']],
        [
            {'type': 'state', 'state': 'lion'},
            {'type': 'action', 'action_id': 'lion-walk'},
        ],
        mode='group',
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    done = wait_for(client, schedule['id'])
    assert done['status'] == 'done'

    topics = {topic for topic, _ in publisher.messages}
    assert topics == {
        f'wondermeet/robot/{NUMBER}/control',
        f'wondermeet/robot/{SECOND_NUMBER}/control',
    }
    by_number = {NUMBER: [], SECOND_NUMBER: []}
    for topic, envelope in publisher.messages:
        number = topic.split('/')[-2]
        by_number[number].append(decode(envelope)['command'])
    for commands in by_number.values():
        assert [item['action'] for item in commands] == ['state', 'action', 'stop']
        assert commands[0]['state'] == 'lion'
        assert commands[1]['action_id'] == 'lion-walk'


def test_stop_while_waiting_releases_the_single_robot(client, publisher):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'wait', 'seconds': 5}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    running = wait_for(client, schedule['id'], statuses=('running',))
    deadline = time.time() + 2
    while running['runtime']['current_step'] is None and time.time() < deadline:
        time.sleep(0.02)
        running = client.get(f"/api/v1/schedules/{schedule['id']}").json()
    assert running['runtime']['current_step']['type'] == 'wait'
    timing = running['runtime']
    assert timing['cycle_seconds'] == 5
    assert timing['cycle_started_at']
    assert 0 <= timing['cycle_elapsed_seconds'] < 5
    assert 0 < timing['cycle_remaining_seconds'] <= 5
    assert timing['total_elapsed_seconds'] >= 0

    stopped = client.post(f"/api/v1/schedules/{schedule['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    final = wait_for(client, schedule['id'], statuses=('stopped',))
    assert final['enabled'] is False
    commands = [decode(envelope)['command'] for _, envelope in publisher.messages]
    assert [item['action'] for item in commands] == ['stop']


def test_schedule_refuses_to_interrupt_an_existing_takeover(client, publisher):
    robot = make_booster(client)
    ingest(client)
    takeover = client.post(
        f"/api/v1/robots/{robot['id']}/control/takeover", json={'operator': '人工操作'},
    )
    assert takeover.status_code == 200, takeover.text
    session_id = takeover.json()['session_id']

    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    failed = wait_for(client, schedule['id'], statuses=('failed',))
    assert '接管' in failed['last_message']
    # A failed task that never controlled anything must not publish stop to a
    # robot another operator is holding.
    assert publisher.messages == []
    client.post(
        f"/api/v1/robots/{robot['id']}/control/release",
        json={'session_id': session_id},
    )


def test_group_schedule_fails_safely_when_a_robot_is_offline(client, publisher):
    first = make_booster(client)
    second = make_booster(
        client, number=SECOND_NUMBER, name='Booster 二号机', ip='192.168.1.128'
    )
    ingest(client, NUMBER)  # second robot registered but never reports telemetry
    schedule = create_schedule(client, payload(
        [first['id'], second['id']],
        [{'type': 'state', 'state': 'lion'}],
        mode='group',
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    failed = wait_for(client, schedule['id'], statuses=('failed',))
    assert '不在线' in failed['last_message']
    assert publisher.messages == []


def test_schedule_validation_rejects_unknown_actions_and_bad_modes(client):
    robot = make_booster(client)
    ingest(client)
    bad_action = client.post('/api/v1/schedules', json=payload(
        [robot['id']], [{'type': 'action', 'action_id': 'not-whitelisted'}],
    ))
    assert bad_action.status_code == 409
    assert '不支持的动作' in bad_action.json()['detail']

    two_for_single = client.post('/api/v1/schedules', json=payload(
        [robot['id'], 'does-not-exist'], [{'type': 'state', 'state': 'lock'}],
    ))
    assert two_for_single.status_code == 422


def test_update_and_delete_a_switched_off_schedule(client):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'lock'}],
    ))
    changed = client.put(f"/api/v1/schedules/{schedule['id']}", json=payload(
        [robot['id']], [{'type': 'action', 'action_id': 'wave'}],
        name='改名后的编排', repeat_count=3,
    ))
    assert changed.status_code == 200, changed.text
    assert changed.json()['name'] == '改名后的编排'
    assert changed.json()['repeat_count'] == 3
    assert changed.json()['steps'][0]['label'] == '挥手'

    assert client.delete(f"/api/v1/schedules/{schedule['id']}").status_code == 204
    assert client.get(f"/api/v1/schedules/{schedule['id']}").status_code == 404


def test_switched_on_schedule_waits_for_the_control_channel(client, publisher):
    robot = make_booster(client)
    ingest(client)
    publisher.connected = False
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}], enabled=True,
    ))
    time.sleep(0.8)
    waiting = client.get(f"/api/v1/schedules/{schedule['id']}").json()
    assert waiting['status'] == 'pending'
    assert waiting['enabled'] is True
    assert publisher.messages == []

    # The switch stays on while the broker is down; turning it on again is a
    # no-op, not an error.
    again = client.post(f"/api/v1/schedules/{schedule['id']}/start")
    assert again.status_code == 200
    assert again.json()['status'] == 'pending'

    publisher.connected = True
    done = wait_for(client, schedule['id'])
    assert done['status'] == 'done'


def test_switching_off_a_pending_task_cancels_it(client, publisher):
    robot = make_booster(client)
    ingest(client)
    publisher.connected = False
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}], enabled=True,
    ))
    stopped = client.post(f"/api/v1/schedules/{schedule['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()['enabled'] is False
    assert stopped.json()['status'] == 'stopped'

    publisher.connected = True
    time.sleep(0.8)
    final = client.get(f"/api/v1/schedules/{schedule['id']}").json()
    assert final['status'] == 'stopped'
    assert publisher.messages == []


def test_finished_schedule_can_be_started_again_and_logs_use_api_shape(
    client, publisher
):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'action', 'action_id': 'wave'}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    first = wait_for(client, schedule['id'])
    assert first['logs']
    assert first['logs'][0]['at'].endswith('+00:00')

    again = client.post(f"/api/v1/schedules/{schedule['id']}/start")
    assert again.status_code == 200, again.text
    second = wait_for(client, schedule['id'])
    assert second['status'] == 'done'
    assert second['runtime']['cycle'] == 1
    commands = [decode(envelope)['command'] for _, envelope in publisher.messages]
    assert [item['action'] for item in commands] == ['action', 'stop', 'action', 'stop']


def test_creating_a_schedule_requires_control_to_be_enabled(tmp_path):
    configured = Settings(data_dir=tmp_path, poll=False, control_enabled=False)
    with TestClient(create_app(configured)) as test_client:
        response = test_client.post('/api/v1/schedules', json=payload(
            ['robot-1'], [{'type': 'wait', 'seconds': 1}],
        ))
    assert response.status_code == 503
    assert '控制功能未开启' in response.json()['detail']


def test_pm01_schedule_end_does_not_auto_damp(client, publisher):
    robot = make_engineai(client)
    ingest_engineai(client, task='idle', available=['passive'])
    schedule = create_schedule(client, payload(
        [robot['id']],
        [{'type': 'state', 'state': 'lock'}],
        brand='engineai',
        model='PM01',
        name='PM01 阻尼',
    ))
    started = client.post(f"/api/v1/schedules/{schedule['id']}/start")
    assert started.status_code == 200, started.text
    done = wait_for(client, schedule['id'])
    assert done['status'] == 'done', done

    commands = [
        decode(envelope, ENGINEAI_TOKEN)['command']
        for _, envelope in publisher.messages
    ]
    assert [item['action'] for item in commands] == ['state']
    assert commands[0]['state'] == 'lock'
