"""Read-only PM01 telemetry bridge: ROS 2 -> signed MQTT state.

Subscribes only to state topics (/motion/motion_state, /hardware/power_info,
/hardware/motor_debug); never publishes ROS topics.
"""
from __future__ import annotations

import sys
import time

import rclpy
from interface_protocol.msg import MotionState, MotorDebug, PowerInfo
from rclpy.clock import Clock, ClockType
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

from .common import create_mqtt_client, detect_source_ip, load_token
from .telemetry import (
    PowerReading,
    build_telemetry_envelope,
    max_motor_temperature,
    power_reading,
)


def validate_device_number(value: str) -> str:
    value = str(value).strip()
    if not value or any(character in value for character in '/+#'):
        raise ValueError('device_number 不能为空，也不能包含 / + #')
    if any(character.isspace() for character in value):
        raise ValueError('device_number 不能包含空白字符')
    return value


class Pm01TelemetryNode(Node):
    """Publishes signed PM01 motion-state telemetry; never publishes commands."""

    def __init__(self):
        super().__init__('pm01_telemetry_node')
        self.declare_parameter('device_number', '')
        self.declare_parameter('model', 'PM01')
        self.declare_parameter('mqtt_host', '127.0.0.1')
        self.declare_parameter('mqtt_port', 1883)
        self.declare_parameter('topic_prefix', 'wondermeet/robot')
        self.declare_parameter('motion_state_topic', '/motion/motion_state')
        self.declare_parameter('power_info_topic', '/hardware/power_info')
        self.declare_parameter('motor_debug_topic', '/hardware/motor_debug')
        self.declare_parameter('telemetry_period', 1.0)
        self.declare_parameter('state_timeout', 2.0)
        self.declare_parameter('token_file', '')
        self.declare_parameter('client_id', '')
        self.declare_parameter('source_ip', '')

        try:
            self._device_number = validate_device_number(
                str(self.get_parameter('device_number').value)
            )
            self._model = str(self.get_parameter('model').value).strip() or 'PM01'
            self._mqtt_host = str(self.get_parameter('mqtt_host').value).strip()
            if not self._mqtt_host:
                raise ValueError('mqtt_host 不能为空')
            self._mqtt_port = int(self.get_parameter('mqtt_port').value)
            if not 1 <= self._mqtt_port <= 65535:
                raise ValueError('mqtt_port 必须在 1..65535 之间')
            prefix = str(self.get_parameter('topic_prefix').value).strip().rstrip('/')
            if not prefix:
                raise ValueError('topic_prefix 不能为空')
            self._motion_topic = str(
                self.get_parameter('motion_state_topic').value
            ).strip()
            if not self._motion_topic:
                raise ValueError('motion_state_topic 不能为空')
            # 电量/温度话题留空表示不采集该项。
            self._power_topic = str(self.get_parameter('power_info_topic').value).strip()
            self._motor_debug_topic = str(
                self.get_parameter('motor_debug_topic').value
            ).strip()
            self._period = float(self.get_parameter('telemetry_period').value)
            if self._period <= 0:
                raise ValueError('telemetry_period 必须大于 0')
            self._timeout = float(self.get_parameter('state_timeout').value)
            if self._timeout <= 0:
                raise ValueError('state_timeout 必须大于 0')
            token_file = str(self.get_parameter('token_file').value).strip()
            self._token = load_token(token_file=token_file)
            self._state_topic = f'{prefix}/{self._device_number}/state'
            self._client_id = (
                str(self.get_parameter('client_id').value).strip()
                or f'wondermeet-engineai-telemetry-{self._device_number}'
            )
            self._source_ip = (
                str(self.get_parameter('source_ip').value).strip()
                or detect_source_ip(self._mqtt_host)
            )
            self._mqtt = create_mqtt_client(self._client_id)
        except Exception as exc:
            self.get_logger().fatal(f'遥测节点启动失败：{exc}')
            raise

        self._task: str | None = None
        self._available: tuple[str, ...] = ()
        self._state_at: float | None = None
        self._power: PowerReading | None = None
        self._power_at: float | None = None
        self._motor_temp: float | None = None
        self._motor_temp_at: float | None = None
        self._motor_debug_seen_at: float = 0.0
        self._mqtt_connected = False

        state_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.create_subscription(
            MotionState, self._motion_topic, self._on_motion_state, state_qos
        )
        # 硬件话题高频发布（power_info 20 Hz、motor_debug 100 Hz），只取最新值；
        # BEST_EFFORT 可同时匹配 BEST_EFFORT 与 RELIABLE 发布端。
        hardware_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        if self._power_topic:
            self.create_subscription(
                PowerInfo, self._power_topic, self._on_power_info, hardware_qos
            )
        if self._motor_debug_topic:
            self.create_subscription(
                MotorDebug, self._motor_debug_topic, self._on_motor_debug, hardware_qos
            )
        # 发布节拍用单调时钟：机器人没有 NTP，对时把系统时间往回拨时，
        # 默认（系统时间）定时器会停到系统时间追上原触发点才恢复，遥测随之中断。
        # observed_at 仍取系统时间，平台据此校验时钟偏差。
        self.create_timer(
            self._period,
            self._publish_tick,
            clock=Clock(clock_type=ClockType.STEADY_TIME),
        )

        self._mqtt.on_connect = self._on_connect
        self._mqtt.on_disconnect = self._on_disconnect
        self._mqtt.connect_async(self._mqtt_host, self._mqtt_port, keepalive=30)
        self._mqtt.loop_start()
        self.get_logger().info(
            f'PM01 遥测节点已启动: device={self._device_number}, '
            f'state_topic={self._state_topic}, mqtt={self._mqtt_host}:{self._mqtt_port}'
        )

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self._mqtt_connected = True
            self.get_logger().info(
                f'MQTT 已连接，开始发布 {self._state_topic}（只读遥测）'
            )
        else:
            self._mqtt_connected = False
            self.get_logger().warning(f'MQTT 连接失败 rc={rc}，将自动重试')

    def _on_disconnect(self, client, userdata, rc):
        self._mqtt_connected = False
        self.get_logger().warning(f'MQTT 连接断开 rc={rc}，将自动重试')

    def _on_motion_state(self, message: MotionState):
        self._task = str(message.current_motion_task)
        self._available = tuple(
            str(item) for item in message.available_transition_motions
        )
        self._state_at = time.monotonic()

    def _on_power_info(self, message: PowerInfo):
        self._power = power_reading(
            message.percentage, message.voltage, message.current
        )
        self._power_at = time.monotonic()

    def _on_motor_debug(self, message: MotorDebug):
        # 100 Hz 话题：每个发布周期内只解析一次即可。
        now = time.monotonic()
        if now - self._motor_debug_seen_at < min(self._period, 0.5):
            return
        self._motor_debug_seen_at = now
        self._motor_temp = max_motor_temperature(
            message.motor_temperature, message.offline
        )
        self._motor_temp_at = now

    def _fresh(self, stamp: float | None) -> bool:
        return stamp is not None and time.monotonic() - stamp <= self._timeout

    def _publish_tick(self):
        if self._task is None:
            self.get_logger().warning(
                f'尚未收到 {self._motion_topic}，暂无遥测可发',
                throttle_duration_sec=5.0,
            )
            return
        if self._state_at is None or time.monotonic() - self._state_at > self._timeout:
            self.get_logger().warning(
                f'{self._motion_topic} 已过期，暂停发布遥测',
                throttle_duration_sec=5.0,
            )
            return
        if not self._mqtt_connected:
            self.get_logger().warning(
                'MQTT 未连接，跳过本次遥测发布',
                throttle_duration_sec=5.0,
            )
            return
        try:
            envelope = build_telemetry_envelope(
                device_number=self._device_number,
                current_motion_task=self._task,
                available_transition_motions=self._available,
                token=self._token,
                model=self._model,
                source_ip=self._source_ip or None,
                power=self._power if self._fresh(self._power_at) else None,
                motor_temperature=(
                    self._motor_temp if self._fresh(self._motor_temp_at) else None
                ),
            )
        except Exception as exc:
            self.get_logger().warning(f'遥测报文构造失败，已跳过：{exc}')
            return
        info = self._mqtt.publish(
            self._state_topic, payload=envelope.encode('utf-8'), qos=1, retain=False
        )
        if info.rc != 0:
            self.get_logger().warning(
                '遥测发布失败（paho rc=%s）', info.rc, throttle_duration_sec=5.0
            )

    def shutdown_mqtt(self):
        try:
            self._mqtt.disconnect()
            self._mqtt.loop_stop()
        except Exception:
            pass
        self._mqtt_connected = False


def main(args=None):
    rclpy.init(args=args)
    node = None
    code = 0
    try:
        node = Pm01TelemetryNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f'pm01_telemetry_node 运行结束：{exc}', file=sys.stderr)
        code = 1
    finally:
        if node is not None:
            node.shutdown_mqtt()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return code


if __name__ == '__main__':
    sys.exit(main())
