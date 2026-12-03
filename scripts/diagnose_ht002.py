"""诊断第二台高擎机器人（HT-002）为什么被拒 / 添加失败。"""
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env():
    env = {}
    path = os.path.join(ROOT, ".env")
    if not os.path.exists(path):
        return env
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            env[k.strip()] = v
    return env


def short(token):
    return hashlib.sha256(token.encode()).hexdigest()[:12] if token else "(empty)"


def capture(topic="wondermeet/robot/HT-002/state", host="192.168.1.128", port=1883, secs=4):
    import paho.mqtt.client as mqtt
    got = []

    def on_message(_c, _u, msg):
        got.append((msg.topic, msg.payload.decode("utf-8", "replace")))

    c = mqtt.Client(client_id="diag-ht002-{}".format(os.getpid()))
    c.on_message = on_message
    c.connect(host, port, keepalive=10)
    c.subscribe(topic, qos=1)
    c.loop_start()
    time.sleep(secs)
    c.loop_stop()
    c.disconnect()
    return got


def post_robot(payload):
    req = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/robots",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def main():
    env = load_env()
    g1 = env.get("WONDERMEET_BRIDGE_TOKEN", "")
    ht = env.get("WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN", "")
    print("token sha256[:12]  unitree/g1 =", short(g1), " hightorque =", short(ht))

    msgs = capture()
    print("captured", len(msgs), "messages on HT-002/state")
    if not msgs:
        print("!! no HT-002 traffic in window")
        return

    topic, raw = msgs[-1]
    env_obj = json.loads(raw)
    payload = env_obj["payload"]
    signature = env_obj["signature"]
    data = json.loads(payload)
    print("topic          :", topic)
    print("schema         :", data.get("schema"))
    print("brand/model    :", data.get("brand"), "/", data.get("model"))
    print("device_number  :", data.get("device_number"))
    print("source_ip      :", data.get("source_ip"))
    print("state keys     :", sorted((data.get("state") or {}).keys()))
    print("signature len  :", len(signature))

    for label, token in (("hightorque token", ht), ("generic/unitree token", g1)):
        if not token:
            continue
        calc = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
        print("HMAC match {:<22}: {}".format(label, hmac.compare_digest(signature, calc)))

    print("\n--- 复现前端添加 HT-002（IP 192.168.1.117:8091）---")
    status, body = post_robot({
        "number": "HT-002",
        "name": "高擎 Mini Hi_Plus",
        "brand": "hightorque",
        "model": "Mini Hi_Plus",
        "ip": "192.168.1.117",
        "port": 8091,
        "zone": "主展厅",
        "source": "real",
    })
    print("POST /api/v1/robots ->", status, body[:400])


if __name__ == "__main__":
    sys.exit(main())
