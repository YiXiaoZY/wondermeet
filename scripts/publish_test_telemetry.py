"""Publish one signed G1 telemetry sample to WonderMeet's MQTT topic.

This is a loopback test tool: it proves broker + signature + API acceptance
without touching the real robot. It never publishes control commands.

Usage (from the project root):
    .\\.venv-win\\Scripts\\python.exe scripts\\publish_test_telemetry.py
    .\\.venv-win\\Scripts\\python.exe scripts\\publish_test_telemetry.py --count 5 --interval 1
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parents[1]


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    env_file = ROOT / '.env'
    if env_file.is_file():
        for line in env_file.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith('WONDERMEET_')})
    return env


def resolve_token(env: dict[str, str], brand: str = 'unitree', model: str = 'G1') -> str:
    # 高擎在 .env 里有独立的 WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN，后端也按品牌取不同的密钥。
    if (brand, model) == ('hightorque', 'Mini Hi'):
        token = env.get('WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN', '').strip()
        if token:
            return token
    token = env.get('WONDERMEET_BRIDGE_TOKEN', '').strip()
    if token:
        return token
    db_path = Path(env.get('WONDERMEET_DATA_DIR') or ROOT / 'backend' / 'data') / 'wondermeet.db'
    if db_path.is_file():
        with sqlite3.connect(db_path) as db:
            row = db.execute("SELECT value FROM settings WHERE key='bridge_token'").fetchone()
        if row:
            return row[0]
    raise SystemExit('找不到共享密钥：请设置 WONDERMEET_BRIDGE_TOKEN 或先启动一次后端。')


def build_message(number: str, token: str, battery: float, temperature: float,
                  source_ip: str = '', brand: str = 'unitree', model: str = 'G1') -> tuple[str, str]:
    schema = {('unitree', 'G1'): 'wondermeet.g1.v1',
              ('hightorque', 'Mini Hi'): 'wondermeet.hightorque.v1'}.get((brand, model))
    if schema is None:
        raise SystemExit(f'不支持的品牌 / 型号组合：{brand} / {model}')
    state = {
        'observed_at': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
        'battery_percent': battery,
        'health_status': 'normal',
        'operating_state': '本地回环测试',
        'temperature': temperature,
        'faults': [],
        'diagnostic_scope': '本地签名回环测试，非真实机器人数据',
    }
    body = {
        'schema': schema,
        'brand': brand,
        'model': model,
        'device_number': number,
        'state': state,
    }
    if source_ip:
        body['source_ip'] = source_ip
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    signature = hmac.new(token.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()
    envelope = json.dumps({'payload': payload, 'signature': signature}, ensure_ascii=False, separators=(',', ':'))
    return envelope, state['observed_at']


def main() -> int:
    env = load_env()
    parser = argparse.ArgumentParser(description='Publish signed test telemetry to the WonderMeet broker.')
    parser.add_argument('--host', default=env.get('WONDERMEET_MQTT_HOST', '127.0.0.1').strip() or '127.0.0.1')
    parser.add_argument('--port', type=int, default=int(env.get('WONDERMEET_MQTT_PORT', '1883')))
    parser.add_argument('--prefix', default=env.get('WONDERMEET_MQTT_TOPIC_PREFIX', 'wondermeet/robot').strip('/'))
    parser.add_argument('--number', default='G1-001', help='必须与网页里登记的真实设备编号一致')
    parser.add_argument('--brand', default='unitree', choices=['unitree', 'hightorque'])
    parser.add_argument('--model', default='G1', help='unitree 用 G1，高擎用 "Mini Hi"')
    parser.add_argument('--battery', type=float, default=88.0)
    parser.add_argument('--temperature', type=float, default=37.0)
    parser.add_argument('--count', type=int, default=1)
    parser.add_argument('--interval', type=float, default=1.0)
    parser.add_argument('--source-ip', default='', help='模拟发送端上报的自身 IP，例如 192.168.1.119')
    args = parser.parse_args()

    token = resolve_token(env, args.brand, args.model)
    topic = f'{args.prefix}/{args.number}/state'
    fingerprint = hashlib.sha256(token.encode()).hexdigest()[:12]
    print(f'broker : {args.host}:{args.port}')
    print(f'topic  : {topic}')
    print(f'token  : sha256 前 12 位 = {fingerprint}（应与机器人 ~/.config/wondermeet/bridge_token 一致）')

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'wondermeet-test-{os.getpid()}')
    try:
        client.connect(args.host, args.port, keepalive=15)
    except OSError as exc:
        print(f'连接 Broker 失败：{exc}', file=sys.stderr)
        return 1
    client.loop_start()
    try:
        for index in range(max(1, args.count)):
            envelope, observed_at = build_message(args.number, token, args.battery, args.temperature,
                                                  args.source_ip, args.brand, args.model)
            info = client.publish(topic, envelope, qos=1)
            info.wait_for_publish(timeout=5)
            print(f'[{index + 1}/{args.count}] published qos1 observed_at={observed_at} rc={info.rc}')
            if index + 1 < args.count:
                time.sleep(max(0.0, args.interval))
    finally:
        client.loop_stop()
        client.disconnect()
    print('完成。在网页设备列表中查看该设备的电量 / 采集时间是否刷新。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
