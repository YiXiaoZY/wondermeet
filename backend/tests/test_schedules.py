import hashlib
import hmac
import json
import threading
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


# -- races between the scheduler thread, workers and HTTP requests -----------
#
# Each test forces one specific interleaving instead of hoping for it: a store
# method is wrapped so that the competing operation runs at the critical moment.


def run_meanwhile(operation, timeout=1.0):
    """Run a competing operation in another thread, as the real one would be.

    It may legitimately block on the service lock until the caller is done, so
    the wait is bounded rather than required to finish.
    """
    thread = threading.Thread(target=operation, daemon=True)
    thread.start()
    thread.join(timeout)
    return thread


def sent_actions(publisher, token=TOKEN):
    return [
        decode(envelope, token)['command']['action']
        for _, envelope in list(publisher.messages)
    ]


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def worker_threads(schedule_id):
    name = f'wondermeet-schedule-{schedule_id}'
    return [item for item in threading.enumerate() if item.name == name]


def wait_schedule(client, seconds):
    robot = make_booster(client)
    ingest(client)
    return create_schedule(client, payload(
        [robot['id']], [{'type': 'wait', 'seconds': seconds}],
    ))


@pytest.mark.parametrize('brand', ['booster', 'engineai'])
def test_tick_while_result_is_persisted_does_not_run_twice(
    client, publisher, monkeypatch, brand
):
    if brand == 'booster':
        robot, model, state, token = make_booster(client), 'K1', 'stand', TOKEN
        ingest(client)
        expected = ['state', 'stop']
    else:
        robot, model, state, token = make_engineai(client), 'PM01', 'lock', ENGINEAI_TOKEN
        ingest_engineai(client)
        expected = ['state']  # PM01 must never be damped automatically
    service = client.app.state.schedules
    mark_run = service.store.mark_run
    calls = []

    def racing_mark_run(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            run_meanwhile(service._tick)
        mark_run(*args, **kwargs)

    monkeypatch.setattr(service.store, 'mark_run', racing_mark_run)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': state}], brand=brand, model=model,
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    done = wait_for(client, schedule['id'])
    assert wait_until(lambda: not worker_threads(schedule['id']))
    assert done['enabled'] is False
    assert sent_actions(publisher, token) == expected
    assert len(calls) == 1


def test_persist_failure_never_repeats_the_task(client, publisher, monkeypatch):
    robot = make_booster(client)
    ingest(client)
    service = client.app.state.schedules
    mark_run = service.store.mark_run
    broken = threading.Event()
    broken.set()

    def failing_mark_run(*args, **kwargs):
        if broken.is_set():
            raise RuntimeError('database is locked')
        mark_run(*args, **kwargs)

    monkeypatch.setattr(service.store, 'mark_run', failing_mark_run)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    wait_for(client, schedule['id'])
    for _ in range(3):
        service._tick()
    time.sleep(0.6)  # the background scheduler gets its turns as well
    assert sent_actions(publisher) == ['state', 'stop']

    # Once the database recovers the switch is turned off for good, so a
    # backend restart does not run the task again either.
    broken.clear()
    service._tick()
    row = service.store.get(schedule['id'])
    assert row['enabled'] is False
    assert row['last_status'] == 'done'

    # An explicit start is still allowed.
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    wait_for(client, schedule['id'])
    assert sent_actions(publisher) == ['state', 'stop'] * 2


def test_stop_disables_a_task_whose_result_could_not_be_persisted(
    client, publisher, monkeypatch
):
    robot = make_booster(client)
    ingest(client)
    service = client.app.state.schedules

    def failing_mark_run(*args, **kwargs):
        raise RuntimeError('database is locked')

    monkeypatch.setattr(service.store, 'mark_run', failing_mark_run)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    wait_for(client, schedule['id'])
    client.post(f"/api/v1/schedules/{schedule['id']}/stop")
    assert service.store.get(schedule['id'])['enabled'] is False


def test_launch_does_not_act_on_a_switch_read_before_the_run_finished(
    client, publisher, monkeypatch
):
    """A tick reads enabled=1, then the whole run completes, then it launches."""
    robot = make_booster(client)
    ingest(client)
    service = client.app.state.schedules
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand', 'wait_after': 0.5}],
    ))
    get = service.store.get
    enabled_read, resume = threading.Event(), threading.Event()

    def paused_get(schedule_id):
        row = get(schedule_id)
        if threading.current_thread().name == 'racing-tick':
            enabled_read.set()
            resume.wait(2)
        return row

    monkeypatch.setattr(service.store, 'get', paused_get)
    service.store.set_enabled(schedule['id'], True, updated_at=schedule['updated_at'])
    tick = threading.Thread(target=service._tick, name='racing-tick', daemon=True)
    tick.start()
    assert enabled_read.wait(2)
    start = run_meanwhile(
        lambda: client.post(f"/api/v1/schedules/{schedule['id']}/start")
    )
    wait_until(lambda: 'stop' in sent_actions(publisher), timeout=1)
    resume.set()
    tick.join(3)
    start.join(3)
    wait_for(client, schedule['id'])
    assert wait_until(lambda: not worker_threads(schedule['id']))
    assert sent_actions(publisher) == ['state', 'stop']


def test_stop_wins_over_a_concurrent_launch(client, publisher, monkeypatch):
    """stop() saw no worker, then a tick launched one: it must not keep running."""
    publisher.connected = False
    schedule = wait_schedule(client, 5)
    service = client.app.state.schedules
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    disable = service.store.disable

    def racing_disable(*args, **kwargs):
        publisher.connected = True
        run_meanwhile(service._tick)
        disable(*args, **kwargs)

    monkeypatch.setattr(service.store, 'disable', racing_disable)
    client.post(f"/api/v1/schedules/{schedule['id']}/stop")
    assert wait_until(lambda: not worker_threads(schedule['id']), timeout=2)
    assert service.store.get(schedule['id'])['enabled'] is False


def test_delete_never_leaves_an_orphan_worker(client, publisher, monkeypatch):
    publisher.connected = False
    schedule = wait_schedule(client, 5)
    service = client.app.state.schedules
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    delete = service.store.delete

    def racing_delete(*args, **kwargs):
        publisher.connected = True
        run_meanwhile(service._tick)
        delete(*args, **kwargs)

    monkeypatch.setattr(service.store, 'delete', racing_delete)
    assert client.delete(f"/api/v1/schedules/{schedule['id']}").status_code == 204
    assert wait_until(lambda: not worker_threads(schedule['id']), timeout=2)
    assert client.get(f"/api/v1/schedules/{schedule['id']}").status_code == 404


def test_update_never_detaches_a_running_worker(client, publisher, monkeypatch):
    schedule = wait_schedule(client, 5)
    service = client.app.state.schedules
    replace = service.store.replace
    racers = []

    def racing_replace(*args, **kwargs):
        racers.append(run_meanwhile(
            lambda: client.post(f"/api/v1/schedules/{schedule['id']}/start")
        ))
        replace(*args, **kwargs)

    monkeypatch.setattr(service.store, 'replace', racing_replace)
    client.put(f"/api/v1/schedules/{schedule['id']}", json=payload(
        [schedule['robot_ids'][0]], [{'type': 'wait', 'seconds': 4}],
    ))
    racers[0].join(3)
    # Whoever wins, a live worker must stay reachable through the stop switch
    # and must be running the sequence that is stored.
    current = client.get(f"/api/v1/schedules/{schedule['id']}").json()
    assert current['status'] == 'running'
    assert current['steps'][0]['seconds'] == 4
    assert len(worker_threads(schedule['id'])) == 1
    client.post(f"/api/v1/schedules/{schedule['id']}/stop")
    assert wait_until(lambda: not worker_threads(schedule['id']), timeout=2)


def test_two_simultaneous_starts_run_once(client, publisher, monkeypatch):
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand', 'wait_after': 0.5}],
    ))
    service = client.app.state.schedules
    set_enabled = service.store.set_enabled
    racers = []

    def racing_set_enabled(*args, **kwargs):
        if not racers:
            racers.append(None)
            racers[0] = run_meanwhile(
                lambda: client.post(f"/api/v1/schedules/{schedule['id']}/start"),
                timeout=0.5,
            )
            # Without the lock the second start completes a whole run here.
            wait_until(lambda: 'stop' in sent_actions(publisher), timeout=1.5)
        set_enabled(*args, **kwargs)

    monkeypatch.setattr(service.store, 'set_enabled', racing_set_enabled)
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    racers[0].join(3)
    wait_for(client, schedule['id'])
    assert wait_until(lambda: not worker_threads(schedule['id']))
    assert sent_actions(publisher) == ['state', 'stop']


def test_restarted_task_waiting_for_the_channel_can_be_switched_off(client, publisher):
    """The previous finished run must not hide that the task is pending again."""
    robot = make_booster(client)
    ingest(client)
    schedule = create_schedule(client, payload(
        [robot['id']], [{'type': 'state', 'state': 'stand'}],
    ))
    client.post(f"/api/v1/schedules/{schedule['id']}/start")
    wait_for(client, schedule['id'])
    publisher.messages.clear()

    publisher.connected = False
    again = client.post(f"/api/v1/schedules/{schedule['id']}/start").json()
    assert again['status'] == 'pending'
    assert again['enabled'] is True
    stopped = client.post(f"/api/v1/schedules/{schedule['id']}/stop").json()
    assert stopped['enabled'] is False

    publisher.connected = True
    time.sleep(0.8)
    assert publisher.messages == []
