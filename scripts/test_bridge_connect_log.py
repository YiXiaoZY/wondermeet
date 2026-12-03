"""离线验证 _connect_mqtt 的成功日志不会把连接误判为失败。

复现用户现场：一个 3 参数对 2 占位符的 loginfo 会抛
    TypeError: not all arguments converted during string formatting
被 except 捕获后打印 "MQTT connection failed (...)"，其实连接是好的。
"""
import importlib.util
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = os.path.join(ROOT, "bridge", "ros1_ws", "src", "robot_mqtt_bridge",
                    "scripts", "robot_mqtt_bridge.py")

LOGS = []


def _mk_rospy():
    m = types.ModuleType("rospy")

    def _fmt(msg, *args):
        # 与 ROS 真实行为一致：有额外参数时用 % 插值
        return msg % args if args else msg

    def loginfo(msg, *args, **kwargs):
        LOGS.append(("INFO", _fmt(msg, *args)))

    def logwarn(msg, *args, **kwargs):
        LOGS.append(("WARN", _fmt(msg, *args)))

    def logerr(msg, *args, **kwargs):
        LOGS.append(("ERROR", _fmt(msg, *args)))

    m.loginfo, m.logwarn, m.logerr = loginfo, logwarn, logerr
    m.logdebug = lambda *a, **k: None
    m.get_param = lambda name, default=None: default
    m.set_param = lambda *a, **k: None
    m.sleep = lambda *a, **k: None
    budget = [5]

    def is_shutdown():
        budget[0] -= 1
        return budget[0] < 0      # 只放行有限轮，避免失败时死循环

    m.is_shutdown = is_shutdown
    m.init_node = lambda *a, **k: None
    m.on_shutdown = lambda *a, **k: None
    m.get_time = lambda: 0.0
    m.Publisher = type("Publisher", (), {"__init__": lambda self, *a, **k: None,
                                        "publish": lambda self, *a, **k: None})
    m.Subscriber = type("Subscriber", (), {"__init__": lambda self, *a, **k: None})
    m.Rate = type("Rate", (), {"__init__": lambda self, *a, **k: None,
                              "sleep": lambda self: None})
    m.Timer = type("Timer", (), {"__init__": lambda self, *a, **k: None})
    m.ROSInterruptException = type("ROSInterruptException", (Exception,), {})
    return m


def _mk(name, attrs):
    m = types.ModuleType(name)
    for a in attrs:
        setattr(m, a, type(a, (), {}))
    return m


class FakeClient:
    def __init__(self):
        self.connected = None

    def connect(self, host, port, keepalive=30):
        self.connected = (host, port, keepalive)

    def loop_start(self):
        pass


def load_node():
    sys.modules["rospy"] = _mk_rospy()
    paho = types.ModuleType("paho")
    paho.__path__ = []
    client = types.ModuleType("paho.mqtt.client")
    client.MQTT_ERR_SUCCESS = 0
    client.Client = lambda *a, **k: FakeClient()
    paho.mqtt = types.ModuleType("paho.mqtt")
    paho.mqtt.client = client
    sys.modules["paho"] = paho
    sys.modules["paho.mqtt"] = paho.mqtt
    sys.modules["paho.mqtt.client"] = client
    sys.modules["std_msgs"] = _mk("std_msgs", [])
    sys.modules["std_msgs.msg"] = _mk("std_msgs.msg",
                                      ["Float32", "Int8", "Int32", "UInt8"])
    sys.modules["sensor_msgs"] = _mk("sensor_msgs", [])
    sys.modules["sensor_msgs.msg"] = _mk("sensor_msgs.msg", ["JointState"])
    sys.modules["diagnostic_msgs"] = _mk("diagnostic_msgs", [])
    sys.modules["diagnostic_msgs.msg"] = _mk("diagnostic_msgs.msg",
                                             ["DiagnosticArray"])
    spec = importlib.util.spec_from_file_location("bridge_node", NODE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    mod = load_node()
    node = mod.RobotMqttBridge.__new__(mod.RobotMqttBridge)
    node.mqtt_host = "192.168.1.128"
    node.mqtt_port = 1883
    node.client_id = "HT-001-telemetry-lubancat-262194"
    node.client = FakeClient()

    # 1) 现在仓库里的代码：必须不抛异常，并打印 as <client_id>
    node._connect_mqtt()
    assert node.client.connected == ("192.168.1.128", 1883, 30), node.client.connected
    ok = [t for t in LOGS if "as HT-001-telemetry-lubancat-262194" in t[1]]
    assert ok, LOGS
    assert not [t for t in LOGS if t[0] == "ERROR"], LOGS
    print("PASS 1 repo code:", ok[0][1])

    # 2) 复现机器人终端里的旧写法：2 个占位符 + 3 个参数
    LOGS.clear()
    try:
        mod.rospy.loginfo("Connected to MQTT broker %s:%d", "192.168.1.128", 1883,
                          "HT-001-telemetry")
    except TypeError as exc:
        print("PASS 2 reproduced robot error:", exc)
        assert str(exc) == "not all arguments converted during string formatting"
    else:
        raise AssertionError("mismatch did not raise")

    # 3) 新版即使在 loginfo 里塞错也不会把连接判失败（try/except 保护）
    LOGS.clear()
    orig = mod.rospy.loginfo

    def broken(msg, *args, **kwargs):
        raise TypeError("not all arguments converted during string formatting")

    mod.rospy.loginfo = broken
    try:
        node._connect_mqtt()
    finally:
        mod.rospy.loginfo = orig
    assert not [t for t in LOGS if t[0] == "ERROR"], LOGS
    print("PASS 3 logging failure no longer fakes a connection failure")


if __name__ == "__main__":
    main()
