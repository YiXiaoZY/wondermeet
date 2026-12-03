#!/usr/bin/env python3
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import rospy
from diagnostic_msgs.msg import DiagnosticArray
from sensor_msgs.msg import JointState
from std_msgs.msg import Float32, Int8, Int32, UInt8


FSM_NAMES = {
    0: "INIT",
    1: "ERROR",
    2: "CANDIDATE_DEFAULT",
    3: "CANDIDATE_CUSTOM",
    4: "CANDIDATE_REMOTE",
    5: "EXEC_DEFAULT",
    6: "EXEC_CUSTOM",
    7: "EXEC_REMOTE",
    8: "PROTECTION_SHUTDOWN",
    9: "CANDIDATE_CALIBRATION",
    10: "EXEC_CALIBRATING",
    11: "EXEC_CALIBRATION_SUCCESSFULLY",
    12: "EXEC_CALIBRATION_FAILED",
    13: "CANDIDATE_TEACHING",
    14: "EXEC_TEACHING",
    15: "CANDIDATE_DEVELOP",
    16: "EXEC_DEVELOP",
}


def finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def load_token():
    token = os.environ.get("WONDERMEET_BRIDGE_TOKEN", "").strip()
    if not token:
        token_path = rospy.get_param("~token_file", "").strip()
        if not token_path:
            token_path = "~/.config/wondermeet/bridge_token"
        token_path = os.path.expanduser(token_path)
        with open(token_path, "r", encoding="utf-8") as token_file:
            token = token_file.readline().rstrip("\r\n")

    if len(token) < 32:
        raise RuntimeError("HMAC token must contain at least 32 characters")
    return token


def detect_source_ip(host, port, override=""):
    """本机连到 broker 时使用的 IPv4，也就是 broker 侧看到的来源地址。"""
    override = (override or os.environ.get("WONDERMEET_SOURCE_IP", "")).strip()
    if override:
        try:
            return str(ipaddress.IPv4Address(override))
        except ValueError:
            raise RuntimeError("invalid source_ip: {}".format(override))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.settimeout(0.5)
            probe.connect((host, port))
            candidate = probe.getsockname()[0]
    except OSError:
        return ""
    try:
        return str(ipaddress.IPv4Address(candidate))
    except ValueError:
        return ""


class RobotMqttBridge:
    def __init__(self):
        self.lock = threading.Lock()

        self.device_number = rospy.get_param("~device_number", "HT-001")
        self.schema = rospy.get_param("~schema", "wondermeet.hightorque.v1")
        self.brand = rospy.get_param("~brand", "hightorque")
        self.model = rospy.get_param("~model", "Mini Hi")

        self.mqtt_host = rospy.get_param("~mqtt_host", "192.168.1.128")
        self.mqtt_port = int(rospy.get_param("~mqtt_port", 1884))
        self.topic_prefix = rospy.get_param(
            "~topic_prefix", "wondermeet/robot"
        ).rstrip("/")
        self.topic = "{}/{}/state".format(
            self.topic_prefix, self.device_number
        )

        # 上报给平台的自身地址：平台据此在设备卡片上显示「上报 IP」。
        self.source_ip = detect_source_ip(
            self.mqtt_host, self.mqtt_port, rospy.get_param("~source_ip", "")
        )
        if self.source_ip:
            rospy.loginfo("Reporting source_ip=%s", self.source_ip)
        else:
            rospy.logwarn(
                "source_ip detection failed; platform will fall back to the registered IP"
            )

        self.publish_period = float(rospy.get_param("~publish_period", 1.0))
        self.fsm_timeout = float(rospy.get_param("~fsm_timeout", 3.0))
        self.min_publish_interval = float(
            rospy.get_param("~min_publish_interval", 0.2)
        )

        self.fsm_topic = rospy.get_param("~fsm_topic", "/fsm_state")
        self.battery_level_topic = rospy.get_param(
            "~battery_level_topic", "/battery_level"
        )
        self.battery_current_topic = rospy.get_param(
            "~battery_current_topic", "/battery_current"
        )
        self.battery_voltage_topic = rospy.get_param(
            "~battery_voltage_topic", "/battery_voltage"
        )
        self.battery_temperature_topic = rospy.get_param(
            "~battery_temperature_topic", "/battery_temperature"
        )
        self.bms_error_topic = rospy.get_param(
            "~bms_error_topic", "/bms_error"
        )
        self.error_joint_states_topic = rospy.get_param(
            "~error_joint_states_topic", "/error_joint_states"
        )
        self.diagnostics_topic = rospy.get_param(
            "~diagnostics_topic", "/diagnostics"
        )

        self.cache = {
            "fsm_code": None,
            "fsm_seen_at": None,
            "battery_percent": None,
            "battery_current": None,
            "battery_voltage": None,
            "battery_temperature": None,
            "bms_error_raw": None,
            "faults": [],
        }
        self.last_sent_fsm = None
        self.last_sent_at = 0.0

        self.token = load_token()
        self.client = self._make_mqtt_client()
        self._connect_mqtt()

        self.subscribers = [
            rospy.Subscriber(
                self.fsm_topic, Int32, self.on_fsm, queue_size=10
            ),
            rospy.Subscriber(
                self.battery_level_topic,
                UInt8,
                self.on_battery_level,
                queue_size=10,
            ),
            rospy.Subscriber(
                self.battery_current_topic,
                Float32,
                self.on_battery_current,
                queue_size=10,
            ),
            rospy.Subscriber(
                self.battery_voltage_topic,
                Float32,
                self.on_battery_voltage,
                queue_size=10,
            ),
            rospy.Subscriber(
                self.battery_temperature_topic,
                Float32,
                self.on_battery_temperature,
                queue_size=10,
            ),
            rospy.Subscriber(
                self.bms_error_topic, Int8, self.on_bms_error, queue_size=10
            ),
            rospy.Subscriber(
                self.error_joint_states_topic,
                JointState,
                self.on_error_joint_states,
                queue_size=10,
            ),
            rospy.Subscriber(
                self.diagnostics_topic,
                DiagnosticArray,
                self.on_diagnostics,
                queue_size=10,
            ),
        ]

        self.heartbeat = rospy.Timer(
            rospy.Duration(self.publish_period), self.on_heartbeat
        )
        rospy.on_shutdown(self.shutdown)

        rospy.loginfo("MQTT bridge publishing to %s", self.topic)

    def _make_mqtt_client(self):
        # 一个 client_id 在 broker 上只保留一条会话。两个节点实例（或残留的
        # 旧进程）用同一个 id 时会互相踢下线，日志表现为
        #   MQTT disconnected, return code 1      （被 broker 断开）
        #   MQTT publish failed with code 4       （重连窗口里 publish 报 NO_CONN）
        # 所以默认把 设备号 + 主机名 + 进程号 组合成唯一 id。
        client_id = rospy.get_param("~client_id", "").strip()
        if not client_id:
            client_id = "{}-telemetry-{}-{}".format(
                self.device_number,
                socket.gethostname(),
                os.getpid(),
            )
        self.client_id = client_id
        client = mqtt.Client(client_id=client_id)

        username = os.environ.get("MQTT_USERNAME", "")
        password = os.environ.get("MQTT_PASSWORD", "")
        if username:
            client.username_pw_set(username, password or None)

        tls_setting = os.environ.get("MQTT_TLS", "").strip().lower()
        if tls_setting in ("1", "true", "yes"):
            client.tls_set()

        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.on_disconnect = self.on_disconnect
        return client

    def _connect_mqtt(self):
        while not rospy.is_shutdown():
            try:
                self.client.connect(
                    self.mqtt_host, self.mqtt_port, keepalive=30
                )
                self.client.loop_start()
                # 用 .format 而不是 %，并且加保护：日志本身出错不能把已经建立的
                # 连接当成失败（曾出现 3 个参数对 2 个占位符 -> TypeError ->
                # 一直打印 "MQTT connection failed (not all arguments converted
                # during string formatting)"，但实际连接是好的）。
                try:
                    rospy.loginfo(
                        "Connected to MQTT broker {}:{} as {}".format(
                            self.mqtt_host, self.mqtt_port, self.client_id
                        )
                    )
                except Exception:
                    pass
                return
            except Exception as exc:
                rospy.logerr(
                    "MQTT connection failed (%s); retrying in 5 seconds", exc
                )
                rospy.sleep(5.0)

        raise RuntimeError("ROS shutdown before MQTT connection")

    def on_disconnect(self, _client, _userdata, rc):
        if rc != 0:
            rospy.logwarn("MQTT disconnected, return code %s", rc)

    def on_fsm(self, msg):
        code = int(msg.data)
        now = time.monotonic()
        with self.lock:
            changed = code != self.cache["fsm_code"]
            self.cache["fsm_code"] = code
            self.cache["fsm_seen_at"] = now

        self._publish_if_due(force=changed)

    def on_battery_level(self, msg):
        value = int(msg.data)
        with self.lock:
            self.cache["battery_percent"] = (
                value if 0 <= value <= 100 else None
            )

    def on_battery_current(self, msg):
        with self.lock:
            self.cache["battery_current"] = finite_number(msg.data)

    def on_battery_voltage(self, msg):
        with self.lock:
            self.cache["battery_voltage"] = finite_number(msg.data)

    def on_battery_temperature(self, msg):
        with self.lock:
            self.cache["battery_temperature"] = finite_number(msg.data)

    def on_bms_error(self, msg):
        raw_value = int(msg.data)
        with self.lock:
            self.cache["bms_error_raw"] = raw_value
            faults = list(self.cache["faults"])
            faults = [
                item for item in faults if item.get("code") != "HT_BMS_ERROR"
            ]
            if raw_value != 0:
                fault = {
                    "code": "HT_BMS_ERROR",
                    "severity": "fault",
                    "source": self.bms_error_topic,
                    "message": "BMS error code {}".format(raw_value),
                }
                # The platform only accepts non-negative raw_value values.
                if raw_value >= 0:
                    fault["raw_value"] = raw_value
                faults.append(fault)
            self.cache["faults"] = faults[:100]

    def on_error_joint_states(self, msg):
        faults = []
        for name in msg.name:
            if not name:
                continue
            faults.append(
                {
                    "code": "HT_ERROR_JOINT_{}".format(name)[:80],
                    "severity": "fault",
                    "source": self.error_joint_states_topic,
                    "message": "Error joint: {}".format(name)[:300],
                }
            )
        with self.lock:
            existing = [
                item
                for item in self.cache["faults"]
                if not item.get("code", "").startswith("HT_ERROR_JOINT_")
            ]
            self.cache["faults"] = (existing + faults)[:100]

    def on_diagnostics(self, msg):
        faults = []
        for status in msg.status:
            if int(status.level) <= 0:
                continue
            safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", status.name).strip("_")
            if not safe_name:
                safe_name = "UNKNOWN"
            faults.append(
                {
                    "code": "HT_DIAGNOSTIC_{}".format(safe_name)[:80],
                    "severity": "warning",
                    "source": self.diagnostics_topic,
                    "message": "{}: {}".format(
                        status.name, status.message
                    )[:300],
                }
            )
        with self.lock:
            existing = [
                item
                for item in self.cache["faults"]
                if not item.get("code", "").startswith("HT_DIAGNOSTIC_")
            ]
            self.cache["faults"] = (existing + faults)[:100]

    def on_heartbeat(self, _event):
        self._publish_if_due(force=True)

    def _build_payload(self):
        with self.lock:
            data = dict(self.cache)
            data["faults"] = list(self.cache["faults"])

        code = data["fsm_code"]
        if code is None:
            return None

        now_mono = time.monotonic()
        fsm_seen_at = data["fsm_seen_at"]
        if fsm_seen_at is None or now_mono - fsm_seen_at > self.fsm_timeout:
            return None

        battery_temperature = data["battery_temperature"]
        # No separate BMS temperature topic is available; report null.
        bms_temperature = None
        usable_temperatures = [
            value
            for value in (battery_temperature, bms_temperature)
            if value is not None and -50.0 <= value <= 200.0
        ]
        temperature = (
            max(usable_temperatures) if usable_temperatures else None
        )

        faults = data["faults"][:100]
        has_fault = any(item.get("severity") == "fault" for item in faults)
        has_warning = any(
            item.get("severity") == "warning" for item in faults
        )
        health_status = (
            "fault"
            if has_fault
            else "warning"
            if has_warning
            else "unknown"
        )

        observed_at = datetime.now(timezone.utc).isoformat(
            timespec="microseconds"
        ).replace("+00:00", "Z")

        fsm_name = FSM_NAMES.get(code, "UNKNOWN")
        state = {
            "observed_at": observed_at,
            "battery_percent": data["battery_percent"],
            "temperature": temperature,
            "temperature_source": "battery_or_bms_max",
            "operating_state": "fsm:{}:{}".format(code, fsm_name),
            "health_status": health_status,
            "faults": faults,
            "battery_current": data["battery_current"],
            "battery_voltage": data["battery_voltage"],
            "battery_temperature": battery_temperature,
            "battery_bms_temperature": None,
            "bms_error_raw": data["bms_error_raw"],
            "diagnostic_scope": (
                "ROS1 /fsm_state、battery、bms_error、error_joint_states、"
                "diagnostics；高擎原始字段按话题上传。"
            ),
        }
        payload = {
            "schema": self.schema,
            "brand": self.brand,
            "model": self.model,
            "device_number": self.device_number,
            "state": state,
        }
        # 可选字段：平台存为「上报 IP」，前端优先显示它。
        if getattr(self, "source_ip", ""):
            payload["source_ip"] = self.source_ip
        return payload

    def _publish_if_due(self, force=False):
        now = time.monotonic()
        with self.lock:
            code = self.cache["fsm_code"]
            seen_at = self.cache["fsm_seen_at"]
            last_sent_fsm = self.last_sent_fsm
            last_sent_at = self.last_sent_at

        if code is None or seen_at is None:
            return
        if now - seen_at > self.fsm_timeout:
            return

        changed = code != last_sent_fsm
        if not changed and now - last_sent_at < self.min_publish_interval:
            return
        if not force and not changed:
            return

        payload = self._build_payload()
        if payload is None:
            return

        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        )
        signature = hmac.new(
            self.token.encode("utf-8"),
            body.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        envelope = json.dumps(
            {"payload": body, "signature": signature},
            ensure_ascii=False,
            separators=(",", ":"),
        )

        try:
            info = self.client.publish(
                self.topic, envelope.encode("utf-8"), qos=1, retain=False
            )
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                rospy.logwarn("MQTT publish failed with code %s", info.rc)
                return

            with self.lock:
                self.last_sent_fsm = code
                self.last_sent_at = time.monotonic()
        except Exception as exc:
            rospy.logerr("MQTT publish failed: %s", exc)

    def shutdown(self):
        try:
            self.heartbeat.shutdown()
        except Exception:
            pass
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


if __name__ == "__main__":
    rospy.init_node("fsm_mqtt_bridge")
    try:
        RobotMqttBridge()
        rospy.spin()
    except Exception as exc:
        rospy.logfatal("robot_mqtt_bridge stopped: %s", exc)
        raise