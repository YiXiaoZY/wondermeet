"""订阅 wondermeet/# 十秒，统计每个主题的帧数与最新载荷里的关键字段（不打印签名与密钥）。

用法：python scripts/sniff_mqtt.py [seconds]
"""
import json
import sys
import time
from collections import Counter, OrderedDict

import paho.mqtt.client as mqtt

ROOT_ENV = None
SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
TOPIC = "wondermeet/#"

seen = Counter()
latest = OrderedDict()


def load_env():
    from pathlib import Path

    env = {}
    for line in (Path(__file__).resolve().parents[1] / ".env").read_text(
        encoding="utf-8"
    ).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def on_connect(client, userdata, flags, rc):
    client.subscribe(TOPIC, qos=0)
    print("subscribed", TOPIC, "rc=", rc)


def on_message(client, userdata, msg):
    seen[msg.topic] += 1
    try:
        outer = json.loads(msg.payload.decode("utf-8"))
        inner = json.loads(outer.get("payload", "{}"))
    except Exception:
        return
    latest[msg.topic] = {
        "brand": inner.get("brand"),
        "model": inner.get("model"),
        "device_number": inner.get("device_number"),
        "source_ip": inner.get("source_ip"),
        "battery": inner.get("state", {}).get("battery_percentage")
        if isinstance(inner.get("state"), dict)
        else None,
        "keys": sorted(inner.keys()),
    }


def main():
    env = load_env()
    client = mqtt.Client(client_id="wondermeet-sniff")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(env.get("WONDERMEET_MQTT_HOST", "127.0.0.1"),
                   int(env.get("WONDERMEET_MQTT_PORT", "1883")), 30)
    client.loop_start()
    time.sleep(SECONDS)
    client.loop_stop()
    client.disconnect()
    print("\n==== topic counts ====")
    for topic, count in seen.most_common():
        print("{:6d}  {}".format(count, topic))
    print("\n==== latest payload per topic ====")
    for topic, info in latest.items():
        print(topic, "->", json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
