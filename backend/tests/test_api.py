import base64
import hashlib
import hmac
import json
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.application import create_app
from backend.app.brands import adapter_supported, canonical_brand, schema_for
from backend.app.brands.unitree import motion_fields
from backend.app.config import ROOT, Settings
from backend.app.database import Database
from backend.app.telemetry.credentials import BridgeCredentials, token_variable


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, poll=False, bridge_env={'WONDERMEET_BRIDGE_TOKEN': 'test-bridge-token'})


@pytest.fixture
def client(client_factory):
    with client_factory() as c:
        yield c


@pytest.fixture
def client_factory(settings):
    def bridge_unavailable(request):
        raise httpx.ConnectError('Bridge unavailable', request=request)

    def make(**bridge_env):
        configured = replace(settings, bridge_env={**settings.bridge_env, **bridge_env})
        return TestClient(create_app(configured, http_transport=httpx.MockTransport(bridge_unavailable)))

    return make


@pytest.fixture
def database(settings):
    return Database(settings.data_dir)


@pytest.fixture
def credentials_factory(settings, database):
    def make(**bridge_env):
        return BridgeCredentials(database, {**settings.bridge_env, **bridge_env})

    return make


def ingest_mqtt(client, topic, raw):
    return client.app.state.mqtt_ingest(topic, raw)


def create(client, **kwargs):
    body = {'number': 'G1-001', 'name': '测试机器人', 'brand': 'unitree', 'model': 'G1', 'ip': '192.168.1.120', 'zone': '主展厅', **kwargs}
    return client.post('/api/v1/robots', json=body)

def state(**kwargs):
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'battery_percent': 81, 'health_status': 'normal', **kwargs}

def test_create_duplicate_ip_and_identity(client):
    assert client.get('/api/v1/robots').json() == []
    r = create(client)
    assert r.status_code == 201
    assert r.json()['connection_status'] == 'pending'
    assert r.json()['health_status'] == 'unknown'
    assert create(client).status_code == 409
    assert create(client, number='G1-002').status_code == 409
    assert create(client, number='G1-002', port=8092).status_code == 201
    assert len(client.get('/api/v1/robots?brand=unitree').json()) == 2

@pytest.mark.parametrize('ip', ['127.0.0.1', '0.0.0.0', '8.8.8.8', '169.254.1.1', 'not-ip', '::1', '224.0.0.1'])
def test_invalid_ip(client, ip):
    assert create(client, ip=ip).status_code == 422

def test_unknown_brand_and_input_constraints(client):
    assert create(client, brand='bad').status_code == 422
    assert create(client, number='中文编号').status_code == 422
    assert create(client, port=0).status_code == 422
    assert create(client, name='   ').status_code == 422

def test_ingest_auth_staleness_history_delete(client, database):
    robot = create(client).json()
    url = f"/api/v1/robots/{robot['id']}/telemetry"
    assert client.post(url, json=state()).status_code == 401
    assert client.post(url, json=state(), headers={'X-Bridge-Token':'bad'}).status_code == 401
    result = client.post(url, json=state(), headers={'X-Bridge-Token':'test-bridge-token'})
    assert result.status_code == 200
    assert result.json()['connection_status'] == 'online'
    assert result.json()['battery_percent'] == 81
    assert len(client.get(url).json()) == 1
    assert client.get(url+'?limit=0').status_code == 422
    with database.connect() as db:
        db.execute('UPDATE robots SET last_received=? WHERE id=?', (time.time()-8,robot['id']))
    stale = client.get(f"/api/v1/robots/{robot['id']}").json()
    assert stale['connection_status'] == 'stale' and stale['health_status'] == 'unknown'
    with database.connect() as db:
        db.execute('UPDATE robots SET last_received=? WHERE id=?', (time.time()-18,robot['id']))
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['connection_status'] == 'offline'
    assert client.delete(f"/api/v1/robots/{robot['id']}").status_code == 204
    assert client.get(url).status_code == 404

def test_delete_robot_releases_history_and_identity_slot(client, database):
    robot = create(client).json()
    url = f"/api/v1/robots/{robot['id']}/telemetry"
    headers = {'X-Bridge-Token': 'test-bridge-token'}
    assert client.post(url, json=state(), headers=headers).status_code == 200
    with database.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM telemetry WHERE robot_id=?', (robot['id'],)).fetchone()[0] == 1
    assert client.delete(f"/api/v1/robots/{robot['id']}").status_code == 204
    # 设备的历史状态（缓存）随设备一起清除，不残留记录
    with database.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM telemetry WHERE robot_id=?', (robot['id'],)).fetchone()[0] == 0
    # 删除后把腾出的页归还文件，而不是留在数据库里
    with database.connect() as db:
        assert db.execute('PRAGMA auto_vacuum').fetchone()[0] == 2  # 2 = INCREMENTAL
        assert db.execute('PRAGMA freelist_count').fetchone()[0] == 0
    assert client.get(f"/api/v1/robots/{robot['id']}").status_code == 404
    assert client.get(url).status_code == 404
    # 编号与 IP+端口 唯一位已释放：同一台设备可以立刻重新登记
    again = create(client)
    assert again.status_code == 201
    assert again.json()['id'] != robot['id']
    assert client.get(f"/api/v1/robots/{again.json()['id']}/telemetry").json() == []
    assert client.delete('/api/v1/robots/not-a-real-id').status_code == 404


def test_update_robot_changes_name_and_model(client):
    robot = create(client).json()
    result = client.patch(f"/api/v1/robots/{robot['id']}", json={'name': '  迎宾区小宇  '})
    assert result.status_code == 200
    updated = result.json()
    assert updated['name'] == '迎宾区小宇'  # 首尾空白被去掉
    # 编号、IP、端口、品牌等登记信息保持固定
    assert (updated['model'], updated['number'], updated['ip'], updated['port'], updated['zone'], updated['brand']) == (
        robot['model'], robot['number'], robot['ip'], robot['port'], robot['zone'], robot['brand'])
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['name'] == '迎宾区小宇'
    # 只改型号：名称保持不变，型号写入磁盘
    renamed = client.patch(f"/api/v1/robots/{robot['id']}", json={'model': '  H1  '}).json()
    assert (renamed['name'], renamed['model']) == ('迎宾区小宇', 'H1')
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['model'] == 'H1'
    # 名称与型号可以一次改完
    both = client.patch(f"/api/v1/robots/{robot['id']}", json={'name': '前台二号', 'model': 'Go2'}).json()
    assert (both['name'], both['model']) == ('前台二号', 'Go2')
    assert client.patch(f"/api/v1/robots/{robot['id']}", json={'name': '   '}).status_code == 422
    assert client.patch(f"/api/v1/robots/{robot['id']}", json={'model': ''}).status_code == 422
    assert client.patch(f"/api/v1/robots/{robot['id']}", json={}).status_code == 422
    assert client.patch('/api/v1/robots/not-a-real-id', json={'name': '新备注'}).status_code == 404


def test_old_snapshot_invalid_and_faults_override_normal(client):
    robot = create(client).json()
    url = f"/api/v1/robots/{robot['id']}/telemetry"
    headers={'X-Bridge-Token':'test-bridge-token'}
    assert client.post(url, json=state(observed_at=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat()), headers=headers).status_code == 422
    assert client.post(url, json=state(battery_percent=130), headers=headers).status_code == 422
    result = client.post(url, json=state(faults=[{'code':'E001','message':'测试故障','severity':'fault'}]), headers=headers)
    assert result.json()['health_status'] == 'fault'

def test_demo_clear_keeps_real(client):
    create(client)
    assert client.post('/api/v1/demo').json()['added'] == 3
    assert client.post('/api/v1/demo').json()['added'] == 0
    robots = client.get('/api/v1/robots').json()
    assert len(robots) == 4
    assert len([r for r in robots if r['source']=='demo']) == 3
    assert any(r['health_status']=='warning' for r in robots)
    client.delete('/api/v1/demo')
    assert len(client.get('/api/v1/robots').json()) == 1

def test_camera_placeholder(client):
    assert client.post('/api/v1/cameras', json={'name':'入口','ip':'bad'}).status_code == 422
    result=client.post('/api/v1/cameras', json={'name':'入口','ip':'192.168.1.201'})
    assert result.status_code == 201 and result.json()['status'] == 'unconfigured'
    assert len(client.get('/api/v1/cameras').json()) == 1
    assert client.delete('/api/v1/cameras/'+result.json()['id']).status_code == 204

def test_bridge_contract_and_device_mismatch(settings):
    body = {'schema': 'wondermeet.g1.v1', 'device_number': 'G1-001', 'brand': 'unitree', 'model': 'G1', 'state': state()}
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=body))
    with TestClient(create_app(settings, http_transport=transport)) as client:
        robot = create(client).json()
        url = f"/api/v1/robots/{robot['id']}/refresh"
        assert client.post(url).json()['connection_status'] == 'online'
        body['device_number'] = 'G1-OTHER'
        assert '不匹配' in client.post(url).json()['last_error']


def test_other_brand_never_fake_online(client):
    robot=create(client,brand='hightorque',model='Mini Hi').json()
    result=client.post(f"/api/v1/robots/{robot['id']}/refresh").json()
    assert result['connection_status']=='pending'
    assert result['health_status']=='unknown'
    assert result['last_error'] is not None

def test_six_brand_catalog_and_registration(client):
    brands = client.get('/api/v1/brands').json()
    assert [b['id'] for b in brands] == ['unitree','hightorque','future_dynamics','booster','engineai','agibot']
    assert [b['name'] for b in brands] == ['宇树科技','高擎机器人','未来动力机器人','Booster机器人','众擎机器人','智元机器人']
    assert [b['english'] for b in brands] == ['UNITREE','HIGH TORQUE','','BOOSTER','ENGINEAI','AGIBOT']
    for index, brand in enumerate(brands):
        model = brand['models'][0] if brand['models'] else '现场自定义型号'
        result = create(client, number=f'BRAND-{index}', brand=brand['id'], model=model, ip=f'192.168.1.{130+index}')
        assert result.status_code == 201
        assert result.json()['brand'] == brand['id']
        assert result.json()['model'] == model
        if brand['id'] == 'unitree' and model == 'G1':
            assert result.json()['adapter_supported'] is True
        elif brand['id'] in ('hightorque', 'agibot', 'future_dynamics', 'booster', 'engineai'):
            assert result.json()['adapter_supported'] is True
        else:
            assert result.json()['adapter_supported'] is False

def test_homepage_and_linked_assets(client):
    import re
    page = client.get('/')
    assert page.status_code == 200
    assert 'text/html' in page.headers['content-type']
    assert '<div id="app"></div>' in page.text
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
    assert assets
    for asset in assets:
        assert client.get(asset).status_code == 200
    assert client.get('/favicon.svg').status_code == 200
    health = client.get('/api/v1/health').json()
    assert health['project_root'] == str(ROOT)
    assert health['frontend_ready'] is True

def test_missing_frontend_reports_actionable_error(settings, tmp_path):
    with TestClient(create_app(replace(settings, frontend_dir=tmp_path / 'missing-dist'))) as client:
        response = client.get('/')
        assert response.status_code == 503
        assert '重启服务' in response.json()['detail']
        assert client.get('/api/v1/health').json()['frontend_ready'] is False


def signed_mqtt(body, token='test-bridge-token'):
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return json.dumps({'payload': payload, 'signature': signature}).encode()

def mqtt_body(**overrides):
    return {'schema': 'wondermeet.g1.v1', 'device_number': 'G1-001',
            'brand': 'unitree', 'model': 'G1', 'state': state(), **overrides}

def test_mqtt_signed_ingestion_duplicate_and_out_of_order(client):
    robot = create(client).json()
    body = mqtt_body()
    topic = 'wondermeet/robot/G1-001/state'
    assert ingest_mqtt(client, topic, signed_mqtt(body)) is True
    assert ingest_mqtt(client, topic, signed_mqtt(body)) is False
    body['state']['observed_at'] = (datetime.now(timezone.utc)-timedelta(seconds=5)).isoformat()
    assert ingest_mqtt(client, topic, signed_mqtt(body)) is False
    rows = client.get(f"/api/v1/robots/{robot['id']}/telemetry").json()
    assert len(rows) == 1
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['connection_status'] == 'online'

@pytest.mark.parametrize('failure', ['bad_key', 'tampered', 'unsigned', 'topic', 'schema', 'brand', 'model', 'old', 'future', 'unknown', 'oversized'])
def test_mqtt_rejects_invalid_messages_without_touching_state(client, failure):
    robot = create(client).json()
    body = mqtt_body()
    topic = 'wondermeet/robot/G1-001/state'
    if failure in ('schema', 'brand', 'model'):
        body[failure] = 'invalid'
    if failure in ('old', 'future'):
        seconds = -60 if failure == 'old' else 60
        body['state']['observed_at'] = (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat()
    if failure == 'unknown':
        body['device_number'] = 'G1-002'
        topic = 'wondermeet/robot/G1-002/state'
    raw = signed_mqtt(body, 'wrong-key' if failure == 'bad_key' else 'test-bridge-token')
    if failure == 'tampered':
        raw = raw.replace(b'G1-001', b'G1-002')
    if failure == 'unsigned':
        raw = json.dumps(body).encode()
    if failure == 'oversized':
        raw = b'x' * 65537
    if failure == 'topic':
        topic = 'wondermeet/robot/G1-OTHER/state'
    with pytest.raises(ValueError):
        ingest_mqtt(client, topic, raw)
    assert client.get(f"/api/v1/robots/{robot['id']}/telemetry").json() == []
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['connection_status'] == 'pending'

def test_mqtt_reports_sender_ip_without_touching_registration(client):
    robot = create(client).json()
    topic = 'wondermeet/robot/G1-001/state'
    body = mqtt_body(source_ip='192.168.1.119')
    assert ingest_mqtt(client, topic, signed_mqtt(body)) is True
    row = client.get(f"/api/v1/robots/{robot['id']}").json()
    assert row['reported_ip'] == '192.168.1.119'
    # 登记 IP 仍是 HTTP 轮询目标，不因上报被改写
    assert row['ip'] == '192.168.1.120'
    body['state']['observed_at'] = (datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
    body['source_ip'] = '192.168.1.130'
    assert ingest_mqtt(client, topic, signed_mqtt(body)) is True
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['reported_ip'] == '192.168.1.130'

@pytest.mark.parametrize('bad', ['8.8.8.8', '127.0.0.1', '169.254.1.1', 'not-an-ip', '::1', '', 42, None])
def test_mqtt_ignores_untrusted_source_ip(client, bad):
    robot = create(client).json()
    assert ingest_mqtt(client, 'wondermeet/robot/G1-001/state', signed_mqtt(mqtt_body(source_ip=bad))) is True
    row = client.get(f"/api/v1/robots/{robot['id']}").json()
    assert row['reported_ip'] is None
    assert row['battery_percent'] == 81

def test_mqtt_never_writes_into_demo_device(client):
    robot = create(client, source='demo').json()
    with pytest.raises(ValueError):
        ingest_mqtt(client, 'wondermeet/robot/G1-001/state', signed_mqtt(mqtt_body()))
    assert client.get(f"/api/v1/robots/{robot['id']}").json()['battery_percent'] != 81

class FakeSubscriber:
    def __init__(self, settings, ingest):
        self.running = False
        self.ingest = ingest

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def status(self):
        return {'enabled': True, 'connected': self.running}


def test_mqtt_refresh_never_calls_legacy_bridge(settings):
    def forbidden(request):
        raise AssertionError('MQTT devices must not be polled over HTTP')

    app = create_app(
        replace(settings, mqtt_host='192.168.1.128'),
        http_transport=httpx.MockTransport(forbidden),
        subscriber_factory=FakeSubscriber,
    )
    with TestClient(app) as client:
        robot = create(client).json()
        result = client.post(f"/api/v1/robots/{robot['id']}/refresh").json()
        assert result['last_error'] is None
        assert result['connection_status'] == 'pending'
        assert result['adapter'] == 'G1 ROS2 → MQTT'


def test_mqtt_lifecycle_starts_and_stops_with_api(settings):
    app = create_app(replace(settings, mqtt_host='192.168.1.128'), subscriber_factory=FakeSubscriber)
    with TestClient(app) as client:
        assert client.get('/api/v1/health').json()['mqtt']['connected'] is True
        assert app.state.mqtt.ingest is app.state.mqtt_ingest
    assert app.state.mqtt.running is False


def test_app_instances_isolate_registrations_mqtt_settings_and_lifecycle(settings, tmp_path):
    first = create_app(
        replace(settings, data_dir=tmp_path / 'first', mqtt_host='first-broker', mqtt_prefix='first/robot'),
        subscriber_factory=FakeSubscriber,
    )
    second = create_app(
        replace(settings, data_dir=tmp_path / 'second', mqtt_host='second-broker', mqtt_prefix='second/robot',
                bridge_env={'WONDERMEET_BRIDGE_TOKEN': 'second-token'}),
        subscriber_factory=FakeSubscriber,
    )
    with TestClient(first) as first_client:
        first_robot = create(first_client).json()
        with TestClient(second) as second_client:
            assert second_client.get('/api/v1/robots').json() == []
            second_robot = create(second_client).json()
            state_topic = 'second/robot/G1-001/state'
            packet = mqtt_body()
            with pytest.raises(ValueError, match='Invalid signature'):
                second.state.mqtt.ingest(state_topic, signed_mqtt(packet))
            with pytest.raises(ValueError, match='MQTT topic identity mismatch'):
                second.state.mqtt.ingest('first/robot/G1-001/state', signed_mqtt(packet, 'second-token'))
            assert second.state.mqtt.ingest(state_topic, signed_mqtt(packet, 'second-token'))
            assert second_client.get(f"/api/v1/robots/{second_robot['id']}").json()['battery_percent'] == 81
            assert first_client.get(f"/api/v1/robots/{first_robot['id']}").json()['battery_percent'] is None
        assert second.state.mqtt.running is False
        assert first.state.mqtt.running is True
        assert first.state.mqtt.ingest('first/robot/G1-001/state', signed_mqtt(mqtt_body()))


@pytest.mark.parametrize('code,label', [(1, '阻尼'), (4, '锁定站立'), (500, '常规运控'), (801, '走跑运控'), (802, '走跑运控'), (9999, '未识别运控模式（9999）')])
def test_g1_official_motion_labels(client, code, label):
    robot = create(client).json()
    result = client.post(f"/api/v1/robots/{robot['id']}/telemetry", headers={'X-Bridge-Token': 'test-bridge-token'}, json=state(
        mode_machine=5, fsm_id=code, fsm_mode=0, motion_state_status='fresh', motion_observed_at=datetime.now(timezone.utc).isoformat())).json()
    assert result['operating_state'] == label + ' · 静态'
    assert result['mode_machine'] == 5
    history = client.get(f"/api/v1/robots/{robot['id']}/telemetry").json()
    assert history[0]['operating_state'] == label + ' · 静态'


def test_g1_legacy_hardware_mode_is_not_motion(client):
    robot = create(client).json()
    result = client.post(f"/api/v1/robots/{robot['id']}/telemetry", headers={'X-Bridge-Token': 'test-bridge-token'}, json=state(operating_state='mode_machine:5')).json()
    assert result['operating_state'] == '运控状态未采集'
    assert result['mode_machine'] == 5


def test_motion_expires_independently_at_sample_time(client):
    robot = create(client).json()
    url = f"/api/v1/robots/{robot['id']}/telemetry"
    result = client.post(url, headers={'X-Bridge-Token': 'test-bridge-token'}, json=state(
        fsm_id=801, fsm_mode=1, motion_state_status='fresh',
        motion_observed_at=(datetime.now(timezone.utc)-timedelta(seconds=6)).isoformat())).json()
    assert result['connection_status'] == 'online'
    assert result['operating_state'] == '运控数据超时'
    assert result['motion_state_status'] == 'timeout'
    assert client.get(url).json()[0]['operating_state'] == '运控数据超时'


def test_motion_history_preserves_fresh_sample_after_time_passes():
    sample_time = datetime.now(timezone.utc)-timedelta(hours=1)
    sample = {'observed_at': sample_time.isoformat(), 'motion_observed_at': sample_time.isoformat(),
              'motion_state_status': 'fresh', 'fsm_id': 801, 'fsm_mode': 1}
    assert motion_fields(sample)['operating_state'] == '运控数据超时'
    assert motion_fields(sample, live=False)['operating_state'] == '走跑运控 · 动态'


def test_missing_or_naive_motion_time_is_not_fresh(client):
    robot = create(client).json()
    for stamp in (None, datetime.now().isoformat()):
        result = client.post(f"/api/v1/robots/{robot['id']}/telemetry", headers={'X-Bridge-Token': 'test-bridge-token'}, json=state(
            fsm_id=500, fsm_mode=0, motion_state_status='fresh', motion_observed_at=stamp)).json()
        assert result['operating_state'] == '运控数据超时'


def test_mqtt_motor_fault_enters_fault_health(client):
    robot = create(client).json()
    body = mqtt_body(state=state(faults=[{
        'code': 'G1_MOTOR_7_0x200', 'message': '电机 7：绕组过热（原始码 0x200）',
        'severity': 'fault', 'source': 'Unitree MotorState.motorstate', 'raw_value': 0x200,
    }], health_status='fault'))
    assert ingest_mqtt(client, 'wondermeet/robot/G1-001/state', signed_mqtt(body)) is True
    result = client.get(f"/api/v1/robots/{robot['id']}").json()
    assert result['health_status'] == 'fault'
    assert result['faults'][0]['code'] == 'G1_MOTOR_7_0x200'


def test_model_families_share_schema_and_token(credentials_factory):
    credentials = credentials_factory(WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token')
    # 同族型号：Mini Hi_Plus 与 Mini Hi 共用高擎协议和密钥
    assert schema_for('hightorque', 'Mini Hi') == 'wondermeet.hightorque.v1'
    assert schema_for('hightorque', 'Mini Hi_Plus') == 'wondermeet.hightorque.v1'
    assert credentials.token_for('hightorque', 'Mini Hi_Plus') == 'hightorque-token'
    # Mini Pi 产品线同样是高擎协议，'+'/'_'/大小写写法都应归到同一族
    for model in ('Mini Pi', 'Mini Pi+', 'Mini Pi_Plus', 'mini pi', 'MINI PI PLUS'):
        assert schema_for('hightorque', model) == 'wondermeet.hightorque.v1', model
        assert credentials.token_for('hightorque', model) == 'hightorque-token', model
    assert schema_for('unitree', 'G1') == 'wondermeet.g1.v1'
    assert credentials.token_for('unitree', 'G1') == 'test-bridge-token'
    # 不同品牌、不同族不能串用
    assert schema_for('hightorque', 'G1') is None
    assert adapter_supported('hightorque', 'Mini Hi_Plus') is True
    assert adapter_supported('future_dynamics', 'X1') is True
    # 未来动力的桥把品牌写成 'Vlai'，归一化后要能落到平台品牌上
    assert canonical_brand('Vlai') == 'future_dynamics'
    assert schema_for('Vlai', 'X1') == 'wondermeet.vlai.v1'


def test_switch_hightorque_model_to_mini_pi_keeps_ingest(client_factory):
    with client_factory(WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token') as client:
        robot = create(client, number='HT-005', brand='hightorque', model='Mini Hi_Plus',
                       ip='192.168.1.135').json()
        assert robot['adapter_supported'] is True
        # 平台里把型号改成 Mini Pi：协议族不变，遥测仍应被接收而不是拒收
        assert client.patch(f"/api/v1/robots/{robot['id']}", json={'model': 'Mini Pi'}).json()['adapter_supported'] is True
        body = {'schema': 'wondermeet.hightorque.v1', 'device_number': 'HT-005',
                'brand': 'hightorque', 'model': 'Mini Pi',
                'state': state(), 'source_ip': '192.168.1.135'}
        assert ingest_mqtt(client, 'wondermeet/robot/HT-005/state', signed_mqtt(body, 'hightorque-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert (row['model'], row['connection_status'], row['reported_ip']) == ('Mini Pi', 'online', '192.168.1.135')


def test_hightorque_mini_pi_battery_temperature_source_ingests(client_factory, database):
    # Mini Pi 的新桥（robot_mqtt_ws）把电池温度标成 "battery"，平台应按
    # battery_temperature 归一化后正常入库，而不是整条报文被拒。
    with client_factory(WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token') as client:
        robot = create(client, number='HT-001', brand='hightorque', model='Mini Pi',
                       ip='192.168.1.131').json()
        body = {'schema': 'wondermeet.hightorque.v1', 'device_number': 'HT-001',
                'brand': 'hightorque', 'model': 'Mini Pi',
                'state': state(temperature=64.3, temperature_source='battery',
                               battery_temperature=64.3),
                'source_ip': '192.168.1.131'}
        assert ingest_mqtt(client, 'wondermeet/robot/HT-001/state', signed_mqtt(body, 'hightorque-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert (row['connection_status'], row['temperature']) == ('online', 64.3)
    with database.connect() as db:
        snapshot = json.loads(db.execute('SELECT snapshot FROM robots WHERE id=?', (robot['id'],)).fetchone()[0])
    assert snapshot['temperature_source'] == 'battery_temperature'


def test_second_hightorque_robot_ingests_with_same_secret(client_factory):
    with client_factory(WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token') as client:
        robot = create(client, number='HT-002', brand='hightorque', model='Mini Hi_Plus',
                       ip='192.168.1.117').json()
        assert robot['adapter_supported'] is True

        def body(**overrides):
            return {'schema': 'wondermeet.hightorque.v1', 'device_number': 'HT-002',
                    'brand': 'hightorque', 'model': 'Mini Hi_Plus',
                    'state': state(), 'source_ip': '192.168.1.117', **overrides}

        topic = 'wondermeet/robot/HT-002/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'hightorque-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['reported_ip'] == '192.168.1.117'

        # 用通用（宇树）密钥签高擎的包必须被拒，反之亦然
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'test-bridge-token'))


def test_booster_k1_legacy_identity_ingests(client_factory, credentials_factory):
    env = dict(WONDERMEET_BOOSTER_BRIDGE_TOKEN='booster-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        # Booster K1 的桥目前报 device_number='K1'、schema='k1-001'，平台登记的是
        # K1-001；签名用 Booster 专用密钥。这三种写法差异都应被正常兼容。
        robot = create(client, number='K1-001', brand='booster', model='K1', ip='192.168.1.127').json()
        assert robot['adapter_supported'] is True

        def body(**overrides):
            return {'schema': 'k1-001', 'device_number': 'K1', 'brand': 'booster', 'model': 'K1',
                    'state': state(battery_percent=60, health_status='unknown'), 'source_ip': '192.168.1.127',
                    **overrides}

        topic = 'wondermeet/robot/K1/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'booster-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['reported_ip'] == '192.168.1.127'
        assert row['battery_percent'] == 60

        # 型号族识别：K1 家族支持
        assert schema_for('booster', 'K1') == 'wondermeet.booster.v1'
        assert credentials.token_for('booster', 'K1') == 'booster-token'

        # 未知 schema、别的品牌密钥都不能放行
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(schema='k1-999'), 'booster-token'))
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'test-bridge-token'))


def test_agibot_x2_ingests_with_dedicated_token(client_factory, credentials_factory):
    env = dict(WONDERMEET_AGIBOT_BRIDGE_TOKEN='agibot-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        # 智元灵犀 X2：独立密钥 + wondermeet.agibot.x2.v1。
        # 桥上的 config 用短型号名 'X2'，平台型号目录里还有 '灵犀 X2' / '灵犀 X2 Ultra'，
        # 三种写法都要落在同一协议族上，否则用户在界面上选型号后遥测会被拒收。
        robot = create(client, number='X2-001', brand='agibot', model='X2', ip='192.168.1.121').json()
        assert robot['adapter_supported'] is True

        def body(**overrides):
            return {'schema': 'wondermeet.agibot.x2.v1', 'device_number': 'X2-001', 'brand': 'agibot',
                    'model': 'X2', 'state': state(battery_percent=73, health_status='unknown'),
                    'source_ip': '192.168.1.121', **overrides}

        topic = 'wondermeet/robot/X2-001/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'agibot-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['reported_ip'] == '192.168.1.121'
        assert row['battery_percent'] == 73

        # 型号目录里的中文型号也归同一协议族
        assert schema_for('agibot', 'X2') == 'wondermeet.agibot.x2.v1'
        assert schema_for('agibot', '灵犀 X2') == 'wondermeet.agibot.x2.v1'
        assert schema_for('agibot', '灵犀 X2 Ultra') == 'wondermeet.agibot.x2.v1'
        assert credentials.token_for('agibot', 'X2') == 'agibot-token'
        assert schema_for('agibot', 'X3') is None

        # 别的品牌的密钥、别的 schema 都不能放行
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'test-bridge-token'))
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(schema='wondermeet.hightorque.v1'), 'agibot-token'))

        # 桥端用旧配置启动时仍会拿高擎密钥签名（灵犀 X2 当前就是这种状态）：
        # 平台要把这类报文当成合法遥测收下，否则机器人明明在发、界面却一直是离线。
        assert credentials.tokens_for('agibot', 'X2') == ['agibot-token']
    env = dict(WONDERMEET_AGIBOT_BRIDGE_TOKEN='agibot-token', WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        assert credentials.tokens_for('agibot', 'X2') == ['agibot-token', 'hightorque-token']
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'hightorque-token')) is True
        # 高擎候选密钥只对配了它的品牌生效，宇树 G1 不能借它通过
        assert credentials.tokens_for('unitree', 'G1') == ['test-bridge-token']


def test_agibot_a3_gets_its_own_token(client_factory, credentials_factory):
    env = dict(WONDERMEET_AGIBOT_BRIDGE_TOKEN='agibot-token', WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN='a3-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        # 同品牌多台机器人各用一把密钥：A3 配 WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN，
        # 优先级高于品牌级 WONDERMEET_AGIBOT_BRIDGE_TOKEN。
        assert token_variable('agibot', 'A3') == 'WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN'
        assert token_variable('agibot', '灵犀 X2') == 'WONDERMEET_AGIBOT_X2_BRIDGE_TOKEN'

        robot = create(client, number='A3-001', brand='agibot', model='A3', ip='192.168.1.122').json()
        assert robot['adapter_supported'] is True
        assert schema_for('agibot', 'A3') == 'wondermeet.agibot.a3.v1'
        assert credentials.token_for('agibot', 'A3') == 'a3-token'
        assert credentials.token_for('agibot', 'X2') == 'agibot-token'

        def body(**overrides):
            return {'schema': 'wondermeet.agibot.a3.v1', 'device_number': 'A3-001', 'brand': 'agibot',
                    'model': 'A3', 'state': state(battery_percent=88, health_status='unknown'),
                    'source_ip': '192.168.1.122', **overrides}

        topic = 'wondermeet/robot/A3-001/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'a3-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['battery_percent'] == 88

        # A3 的密钥不能拿去签 X2，品牌级密钥也不能顶替 A3 的专属密钥
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'agibot-token'))


def test_agibot_a3_zhiyuan_bridge_payload_ingests(client_factory):
    """192.168.1.136 的 A3 桥把品牌写成 zhiyuan、schema 写成 wondermeet.zhiyuan.a3.v1，
    state 只有 battery_1/battery_2 + robot_state + 故障汇总，平台要能收下并折算成通用字段。"""
    env = dict(WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN='a3-token')
    with client_factory(**env) as client:
        robot = create(client, number='A3-001', brand='agibot', model='A3', ip='192.168.1.136').json()
        assert robot['adapter_supported'] is True
        assert canonical_brand('zhiyuan') == 'agibot'

        def body(state_overrides=None, **overrides):
            packs = {
                'battery_1': {'connected': True, 'charge_percent': 59.0, 'temperature_c': 32.7},
                'battery_2': {'connected': True, 'charge_percent': 61.0, 'temperature_c': 32.4},
            }
            payload_state = {
                'observed_at': datetime.now(timezone.utc).isoformat(),
                **packs,
                'robot_state': '待机',
                'has_fault': False,
                'active_fault_count': 0,
                **(state_overrides or {}),
            }
            return {'schema': 'wondermeet.zhiyuan.a3.v1', 'brand': 'zhiyuan', 'model': 'A3',
                    'device_number': 'A3-001', 'state': payload_state,
                    'source_ip': '192.168.1.136', **overrides}

        topic = 'wondermeet/robot/A3-001/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'a3-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['battery_percent'] == 59.0       # 双电池取较低的一块
        assert row['temperature'] == 32.7           # 取较高的电池温度
        assert row['temperature_source'] == 'battery_or_bms_max'
        assert row['operating_state'] == '待机'
        assert row['health_status'] == 'normal'
        assert row['faults'] == []
        assert row['adapter'].startswith('智元机器人')   # 无 MQTT 订阅时显示 HTTP 采集的文案

        # has_fault 为真时要落成一条故障，界面才显示「存在故障」
        assert ingest_mqtt(client, topic, signed_mqtt(
            body({'has_fault': True, 'active_fault_count': 2}), 'a3-token')) is True
        faulted = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert faulted['health_status'] == 'fault'
        assert faulted['faults'][0]['code'] == 'A3_ACTIVE_FAULT'
        assert '2 项' in faulted['faults'][0]['message']

        # 品牌/协议名没对上仍然拒收
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(schema='wondermeet.agibot.x2.v1'), 'a3-token'))


def test_future_dynamics_vlai_ingests_with_its_own_token(client_factory, credentials_factory):
    env = dict(WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN='vlai-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        # 未来动力 Vlai X1：桥报的 brand 是 'Vlai'、schema 是 wondermeet.vlai.v1，
        # 平台品牌 id 是 future_dynamics；两者要能对上，密钥走未来动力专用变量。
        robot = create(client, number='Vlai-001', brand='future_dynamics', model='X1',
                       ip='192.168.1.140').json()
        assert robot['adapter_supported'] is True
        assert robot['adapter'].startswith('未来动力')

        def body(**overrides):
            return {'schema': 'wondermeet.vlai.v1', 'device_number': 'Vlai-001', 'brand': 'Vlai',
                    'model': 'X1', 'state': state(battery_percent=81, health_status='unknown'),
                    'source_ip': '192.168.1.140', **overrides}

        topic = 'wondermeet/robot/Vlai-001/state'
        assert credentials.token_for('Vlai', 'X1') == 'vlai-token'
        assert credentials.token_for('future_dynamics', 'X1') == 'vlai-token'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'vlai-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['battery_percent'] == 81

        # 别的品牌的 schema、通用密钥都不能顶替
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(schema='wondermeet.agibot.x2.v1'), 'vlai-token'))
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'test-bridge-token'))


def test_future_dynamics_vlai_arm_joints_pass_through(client_factory):
    with client_factory(WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN='vlai-token') as client:
        """Vlai 没有电池/温度，只有左右臂 leader/follower 关节角与夹爪；这些字段要能穿过 Snapshot 存下来。"""
        robot = create(client, number='Vlai-001', brand='future_dynamics', model='X1',
                       ip='192.168.1.140').json()
        joints = [0.21, -0.06, 0.05, 0.31, 0.02, 0.12, -0.03]
        arms = {side: {role: {'joints': joints, 'gripper': 0.0, 'fresh': True}
                       for role in ('leader', 'follower')}
                for side in ('left', 'right')}
        state_payload = state(health_status='unknown', arms=arms)
        state_payload.pop('battery_percent', None)
        body = {'schema': 'wondermeet.vlai.v1', 'device_number': 'Vlai-001', 'brand': 'Vlai',
                'model': 'X1', 'state': state_payload, 'source_ip': '192.168.1.140'}

        assert ingest_mqtt(client, 'wondermeet/robot/Vlai-001/state', signed_mqtt(body, 'vlai-token')) is True

        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['battery_percent'] is None
        assert len(row['arms']['left']['leader']['joints']) == 7
        assert row['arms']['left']['follower']['gripper'] == 0.0
        assert row['arms']['right']['leader']['joints'][0] == pytest.approx(0.21)
        assert row['arms']['right']['follower']['fresh'] is True
        assert set(row['arms']['left']) == {'leader', 'follower'}


def test_engineai_zq_dedicated_token_ingests(client_factory, credentials_factory):
    env = dict(WONDERMEET_ENGINEAI_BRIDGE_TOKEN='engineai-token')
    credentials = credentials_factory(**env)
    with client_factory(**env) as client:
        # 众擎 ZQ 的机上桥是从高擎模板改的：schema 写作 'zq-001'、model 写作 'ZQ'，
        # 平台协议名是 wondermeet.engineai.v1。这些差异都要兼容，否则机器人一直
        # 在发报文，界面却停在「品牌接口待接入」。
        robot = create(client, number='ZQ-001', brand='engineai', model='ZQ',
                       ip='192.168.1.130').json()
        assert robot['adapter_supported'] is True
        assert robot['adapter'].startswith('众擎')

        def state_payload(**overrides):
            return {
                'observed_at': datetime.now(timezone.utc).isoformat(),
                'operating_state': 'idle',
                'current_motion_task': 'idle',
                'available_transition_motions': ['passive'],
                'battery_percent': None,
                'temperature': None,
                'health_status': 'unknown',
                'faults': [],
                'diagnostic_scope': 'EngineAI ROS 2 /motion/motion_state',
                **overrides,
            }

        def body(**overrides):
            return {'schema': 'zq-001', 'brand': 'engineai', 'model': 'ZQ',
                    'device_number': 'ZQ-001', 'state': state_payload(),
                    'source_ip': '192.168.1.130', **overrides}

        topic = 'wondermeet/robot/ZQ-001/state'
        assert ingest_mqtt(client, topic, signed_mqtt(body(), 'engineai-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert (row['connection_status'], row['reported_ip']) == ('online', '192.168.1.130')
        assert row['operating_state'] == 'idle'
        # 运动任务字段要穿过 Snapshot 存下来，不能被静默丢弃
        assert row['current_motion_task'] == 'idle'
        assert row['available_transition_motions'] == ['passive']

        # 平台标准协议名与桥端旧写法同属一个型号族
        assert schema_for('engineai', 'ZQ') == 'wondermeet.engineai.v1'
        # PM01 首期只开放 idle/lock/stand 状态，但遥测协议与 ZQ 共用
        assert schema_for('engineai', 'PM01') == 'wondermeet.engineai.v1'
        assert credentials.token_for('engineai', 'ZQ') == 'engineai-token'
        assert credentials.token_for('engineai', 'PM01') == 'engineai-token'
        assert ingest_mqtt(
            client, topic,
            signed_mqtt(body(schema='wondermeet.engineai.v1'), 'engineai-token'),
        ) is True

        # 通用密钥、别的品牌 schema 都不能放行
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'test-bridge-token'))
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(schema='wondermeet.agibot.x2.v1'), 'engineai-token'))

    # 众擎已切到独立令牌：就算 .env 里还留着高擎令牌，也不能再拿它给 ZQ 验签
    env = dict(WONDERMEET_ENGINEAI_BRIDGE_TOKEN='engineai-token',
               WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN='hightorque-token')
    credentials = credentials_factory(**env)
    assert credentials.tokens_for('engineai', 'ZQ') == ['engineai-token']
    with client_factory(**env) as client:
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(body(), 'hightorque-token'))
        assert credentials.tokens_for('unitree', 'G1') == ['test-bridge-token']



# 1x1 baseline JPEG, enough for the SOF dimension parser and a real content-type.
TINY_JPEG = base64.b64decode(
    '/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////'
    '2wBDAf//////////////////////////////////////////////////////////////////////////////////////'
    'wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oADAMB'
    'AAIQAxAAAAF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABBQJ//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgB'
    'AwEBPwF//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEBPwF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQAG'
    'PwJ//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPyF//9oADAMBAAIAAwAAABD/xAAUEQEAAAAAAAAAAAAAAAAA'
    'AAAA/9oACAEDAQE/EB//xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/EB//xAAUEAEAAAAAAAAAAAAAAAAAAAAA'
    '/9oACAEBAAE/EB//2Q=='
)


def camera_robot(client):
    return create(
        client, brand='booster', model='K1', number='K1-002', ip='192.168.1.127'
    ).json()


def camera_push(client, robot, frame=TINY_JPEG, **headers):
    return client.post(
        f"/api/v1/robots/{robot['number']}/camera/frames",
        content=frame,
        headers={
            'X-Bridge-Token': 'test-bridge-token',
            'X-Device-Number': robot['number'],
            'Content-Type': 'image/jpeg',
            **headers,
        },
    )


def test_camera_frame_snapshot_and_status(client):
    robot = camera_robot(client)
    base = f"/api/v1/robots/{robot['number']}/camera"

    pushed = camera_push(client, robot)
    assert pushed.status_code == 202, pushed.text
    assert pushed.json()['sequence'] == 1

    snapshot = client.get(base + '/snapshot')
    assert snapshot.status_code == 200
    assert snapshot.headers['content-type'] == 'image/jpeg'
    assert snapshot.content == TINY_JPEG
    assert snapshot.headers['x-frame-sequence'] == '1'

    status = client.get(base).json()
    assert status['available'] is True
    assert status['width'] == 1 and status['height'] == 1
    assert status['sequence'] == 1
    assert status['last_frame_at']


def test_camera_rejects_bad_frames(client):
    robot = camera_robot(client)
    base = f"/api/v1/robots/{robot['number']}/camera"
    assert camera_push(client, robot, **{'X-Bridge-Token': 'bad'}).status_code == 401
    assert camera_push(client, robot, **{'X-Device-Number': 'G1-001'}).status_code == 400
    assert camera_push(client, robot, **{'Content-Type': 'text/plain'}).status_code == 415
    assert camera_push(client, robot, frame=b'not a jpeg').status_code == 400
    oversized = TINY_JPEG + b'\x00' * (1024 * 1024)
    assert camera_push(client, robot, frame=oversized).status_code == 413
    assert client.get('/api/v1/robots/K1-999/camera/snapshot').status_code == 404


def test_camera_stale_and_rate_limit(client):
    robot = camera_robot(client)
    base = f"/api/v1/robots/{robot['number']}/camera"
    store = client.app.state.frames
    assert camera_push(client, robot).status_code == 202
    store.stale_after = 0.01
    time.sleep(0.02)
    assert client.get(base + '/snapshot').status_code == 204
    assert client.get(base).json()['available'] is False

    store.stale_after = 5.0
    store.max_fps = 1
    store._arrivals.pop(robot['number'], None)
    assert camera_push(client, robot).status_code == 202
    assert camera_push(client, robot).status_code == 429

def test_stream_fps_env_override(monkeypatch):
    """WONDERMEET_STREAM_FPS 调整 MJPEG 推送帧率，越界夹紧、坏值退回默认 20。"""
    import importlib

    from backend.app import video

    try:
        for value, expected in (('12', 12), ('999', video.MAX_FPS), ('0', 1), ('abc', 20)):
            monkeypatch.setenv('WONDERMEET_STREAM_FPS', value)
            assert importlib.reload(video).STREAM_FPS == expected
    finally:
        monkeypatch.delenv('WONDERMEET_STREAM_FPS', raising=False)
        assert importlib.reload(video).STREAM_FPS == 20


def test_engineai_pm01_clock_skew_is_compensated(client_factory):
    # PM01 开机后厂商软件把系统时间设成运动控制板时间（实测快约 7 分钟），
    # 平台按接收时间入库，并拒绝原始时间戳不递增的重放报文。
    env = dict(WONDERMEET_ENGINEAI_BRIDGE_TOKEN='engineai-token')
    with client_factory(**env) as client:
        robot = create(client, number='PM01-001', brand='engineai', model='PM01',
                       ip='192.168.160.109').json()
        topic = 'wondermeet/robot/PM01-001/state'
        base = datetime.now(timezone.utc) + timedelta(seconds=434)

        def body(observed):
            return {'schema': 'wondermeet.engineai.v1', 'brand': 'engineai', 'model': 'PM01',
                    'device_number': 'PM01-001',
                    'state': {'observed_at': observed.isoformat(), 'operating_state': 'idle',
                              'current_motion_task': 'idle', 'battery_percent': 76,
                              'temperature': 38.7, 'temperature_source': 'motor_max'}}

        assert ingest_mqtt(client, topic, signed_mqtt(body(base), 'engineai-token')) is True
        row = client.get(f"/api/v1/robots/{robot['id']}").json()
        assert row['connection_status'] == 'online'
        assert row['battery_percent'] == 76
        observed = datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00'))
        assert abs((observed - datetime.now(timezone.utc)).total_seconds()) < 5

        # 同一条报文重放、或原始时间戳倒退，都不入库
        assert ingest_mqtt(client, topic, signed_mqtt(body(base), 'engineai-token')) is False
        assert ingest_mqtt(client, topic, signed_mqtt(body(base - timedelta(seconds=1)), 'engineai-token')) is False
        assert ingest_mqtt(client, topic, signed_mqtt(body(base + timedelta(seconds=1)), 'engineai-token')) is True

        # 超出 PM01 容忍范围仍然拒收
        with pytest.raises(ValueError):
            ingest_mqtt(client, topic, signed_mqtt(
                body(datetime.now(timezone.utc) + timedelta(hours=1)), 'engineai-token'))


def test_clock_skew_tolerance_is_model_specific(client_factory):
    from backend.app.brands import clock_skew_tolerance

    assert clock_skew_tolerance('engineai', 'PM01') == 900
    assert clock_skew_tolerance('engineai', 'ZQ') == 0
    assert clock_skew_tolerance('unitree', 'G1') == 0
    env = dict(WONDERMEET_ENGINEAI_BRIDGE_TOKEN='engineai-token')
    with client_factory(**env) as client:
        create(client, number='ZQ-001', brand='engineai', model='ZQ', ip='192.168.1.130')
        body = {'schema': 'wondermeet.engineai.v1', 'brand': 'engineai', 'model': 'ZQ',
                'device_number': 'ZQ-001',
                'state': {'observed_at': (datetime.now(timezone.utc) + timedelta(seconds=434)).isoformat()}}
        with pytest.raises(ValueError):
            ingest_mqtt(client, 'wondermeet/robot/ZQ-001/state', signed_mqtt(body, 'engineai-token'))
