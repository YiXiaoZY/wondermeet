"""PM01 control bridge: signed MQTT control -> /motion/set_motion_state.

This process is intentionally separate from the read-only telemetry node.
It accepts only ``state`` and ``stop`` commands, re-checks the live motion
state whitelist, and never publishes an automatic transition on MQTT loss or
shutdown (PM01 state changes are postures, not velocity holds).
"""
from __future__ import annotations

import sys

import rclpy
from interface_protocol.msg import MotionState, MotionStateRequest
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

from .common import create_mqtt_client, load_token
from .control_logic import ControlLogic
from .protocol import ControlProtocolError, decode_control
from .telemetry_node import validate_device_number


class Pm01ControlNode(Node):
    def __init__(self):
        super().__init__('pm01_control_node')
        self.declare_parameter('device_number', '')
        self.declare_parameter('model', 'PM01')
        self.declare_parameter('mqtt_host', '127.0.0.1')
        self.declare_parameter('mqtt_port', 1883)
        self.declare_parameter('topic_prefix', 'wondermeet/robot')
        self.declare_parameter('motion_state_topic', '/motion/motion_state')
        self.declare_parameter('set_motion_state_topic', '/motion/set_motion_state')
        self.declare_parameter('state_timeout', 2.0)
        self.declare_parameter('token_file', '')
        self.declare_parameter('client_id', '')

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
            self._set_motion_topic = str(
                self.get_parameter('set_motion_state_topic').value
            ).strip()
            if not self._motion_topic or not self._set_motion_topic:
                raise ValueError('motion_state_topic/set_motion_state_topic 不能为空')
            timeout = float(self.get_parameter('state_timeout').value)
            token_file = str(self.get_parameter('token_file').value).strip()
            self._token = load_token(token_file=token_file)
            self._control_topic = f'{prefix}/{self._device_number}/control'
            self._client_id = (
                str(self.get_parameter('client_id').value).strip()
                or f'wondermeet-engineai-control-{self._device_number}'
            )
            self._mqtt = create_mqtt_client(self._client_id)
            self._logic = ControlLogic(state_timeout=timeout)
        except Exception as exc:
            self.get_logger().fatal(f'控制节点启动失败：{exc}')
            raise

        qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.create_subscription(
            MotionState, self._motion_topic, self._on_motion_state, qos
        )
        self._publisher = self.create_publisher(
            MotionStateRequest, self._set_motion_topic, qos
        )

        self._mqtt.on_connect = self._on_connect
        self._mqtt.on_message = self._on_message
        self._mqtt.on_disconnect = self._on_disconnect
        self._mqtt.connect_async(self._mqtt_host, self._mqtt_port, keepalive=30)
        self._mqtt.loop_start()
        self.get_logger().warning(
            'PM01 控制节点已启动：仅接受 state/stop；stop→passive；'
            '不自动切阻尼；拒绝 move/action'
        )

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            result, _ = client.subscribe(self._control_topic, qos=1)
            if result == 0:
                self.get_logger().info(f'已订阅控制话题 {self._control_topic}（QoS 1）')
            else:
                self.get_logger().error(
                    f'订阅 {self._control_topic} 失败（paho rc={result}）'
                )
        else:
            self.get_logger().warning(f'MQTT 连接失败 rc={rc}，将自动重试')

    def _on_disconnect(self, client, userdata, rc):
        self.get_logger().warning(
            f'MQTT 连接断开 rc={rc}，将自动重试；不会自动切换机器人状态'
        )

    def _on_motion_state(self, message: MotionState):
        self._logic.update_motion_state(
            str(message.current_motion_task),
            [str(item) for item in message.available_transition_motions],
        )

    def _on_message(self, client, userdata, message):
        if message.topic != self._control_topic:
            return
        try:
            command = decode_control(
                message.payload,
                self._token,
                expected_device_number=self._device_number,
                expected_model=self._model,
            )
        except ControlProtocolError as exc:
            self.get_logger().warning(
                f'忽略控制报文（{exc.reason}）：{exc}'
            )
            return

        decision = self._logic.handle(command)
        session = command.session_id
        short_session = session if len(session) <= 12 else f'{session[:8]}…'
        if not decision.accepted:
            self.get_logger().warning(
                f'拒绝控制指令（session={short_session}, seq={command.sequence}）：'
                f'{decision.reason}'
            )
            return
        if decision.target is None:
            self.get_logger().info(
                f'控制指令无需发布（session={short_session}, seq={command.sequence}）：'
                f'{decision.reason}'
            )
            return

        request = MotionStateRequest()
        request.target_motion_name = decision.target
        self._publisher.publish(request)
        kind = 'stop' if decision.is_stop else 'state'
        self.get_logger().info(
            f'执行 {kind}（session={short_session}, seq={command.sequence}）：'
            f'{decision.reason}'
        )

    def shutdown_mqtt(self):
        try:
            self._mqtt.disconnect()
            self._mqtt.loop_stop()
        except Exception:
            pass


def main(args=None):
    rclpy.init(args=args)
    node = None
    code = 0
    try:
        node = Pm01ControlNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f'pm01_control_node 运行结束：{exc}', file=sys.stderr)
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
