"""端到端验证：抓一帧真实的 HT-002 报文，喂给（临时库中的）后端，确认能入库。

不碰生产库：api.DATA 指向临时目录。
"""
import hashlib
import hmac
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))          # 让 backend.app.* 可导入
os.environ["WONDERMEET_POLL"] = "0"


def load_env():
    env = {}
    path = ROOT / ".env"
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.strip()] = v
    return env


def capture(topic="wondermeet/robot/HT-002/state", secs=4):
    import paho.mqtt.client as mqtt
    got = []

    def on_message(_c, _u, msg):
        got.append(msg.payload)

    c = mqtt.Client(client_id="verify-ht002-{}".format(os.getpid()))
    c.on_message = on_message
    c.connect("192.168.1.128", 1883, keepalive=10)
    c.subscribe(topic, qos=1)
    c.loop_start()
    time.sleep(secs)
    c.loop_stop()
    c.disconnect()
    return got


def main():
    env = load_env()
    ht_token = env["WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN"]
    g1_token = env["WONDERMEET_BRIDGE_TOKEN"]
    os.environ["WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN"] = ht_token
    os.environ["WONDERMEET_BRIDGE_TOKEN"] = g1_token

    msgs = capture()
    if not msgs:
        print("FAIL: 4 秒内没抓到 HT-002 的报文")
        return 1
    raw = msgs[-1]
    data = json.loads(json.loads(raw)["payload"])
    print("收到 HT-002 报文: brand={} model={} source_ip={}".format(
        data["brand"], data["model"], data.get("source_ip")))

    spec = importlib.util.spec_from_file_location("wondermeet_api_verify",
                                                  ROOT / "backend" / "app" / "main.py")
    api = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = api
    spec.loader.exec_module(api)

    tmp = tempfile.mkdtemp(prefix="wondermeet-verify-")
    api.DATA = Path(tmp)
    from fastapi.testclient import TestClient

    with TestClient(api.app) as client:
        created = client.post("/api/v1/robots", json={
            "number": "HT-002", "name": "高擎 Mini Hi_Plus", "brand": "hightorque",
            "model": "Mini Hi_Plus", "ip": "192.168.1.118", "port": 8091,
            "zone": "主展厅", "source": "real",
        })
        print("登记 HT-002 ->", created.status_code,
              "adapter_supported=", created.json().get("adapter_supported"))
        assert created.status_code == 201, created.text

        # 1) 用高擎密钥：应当被接受
        result = api.ingest_mqtt("wondermeet/robot/HT-002/state", raw)
        row = client.get("/api/v1/robots/" + created.json()["id"]).json()
        print("ingest(高擎密钥) ->", result,
              "| connection_status =", row["connection_status"],
              "| reported_ip =", row["reported_ip"],
              "| health =", row["health_status"])
        assert result is True
        assert row["reported_ip"] == "192.168.1.117"

        # 2) 用通用/宇树密钥重签同一份载荷：应当被拒（签名不匹配）
        envelope = json.loads(raw)
        forged = json.dumps({"payload": envelope["payload"],
                             "signature": hmac.new(g1_token.encode(),
                                                   envelope["payload"].encode(),
                                                   hashlib.sha256).hexdigest()}).encode()
        try:
            api.ingest_mqtt("wondermeet/robot/HT-002/state", forged)
        except ValueError as exc:
            print("ingest(宇树密钥) -> 拒绝:", exc)
        else:
            raise AssertionError("通用密钥竟然通过了高擎包的验签")

    print("PASS  HT-002 的真实报文可以被接收")
    return 0


if __name__ == "__main__":
    sys.exit(main())
