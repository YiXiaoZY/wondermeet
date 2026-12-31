"""Takeover leases and signed control commands.

Safety model
------------
* One robot has at most one platform session. A second takeover is refused while
  the first lease is alive.
* A session only authorises commands; it never keeps a robot moving. Every move
  command expires on the robot side (default 800 ms), so a lost network or a
  closed browser leaves the robot stopped.
* ``stop`` is always accepted, even without a live session.
* Commands are signed with the same per-brand bridge token as telemetry, but are
  published on a separate ``.../control`` topic. The telemetry bridge stays
  read-only.

This module deliberately does not know how to talk to a vendor robot. The
robot-side control bridge is the missing piece and must implement the documented
``wondermeet.control.v1`` payload.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..brands import canonical_brand, canonical_device_number, model_key
from ..config import Settings
from ..robots.store import RobotNotFound, RobotStore
from ..telemetry.credentials import BridgeCredentials
from .capabilities import (
    GROUP_TURN_DIRECTIONS, brand_capabilities, capabilities_for, group_scheduled_supported,
    group_supported,
)
from .models import CommandRequest, GroupCommandRequest


logger = logging.getLogger(__name__)

ENGINEAI_MOTIONS = {
    'idle': 'idle', 'lock': 'passive', 'stand': 'pd_stand',
    'unlock': 'rl_basic', 'boxing': 'rl_mimic_boxing',
    'amp': 'rl_amp', 'terrain': 'rl_terrain', 'balance': 'lower_body_balance',
}


class ControlError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class ControlSession:
    id: str
    robot_id: str
    operator: str
    created_at: float
    expires_at: float
    sequence: int = 0


class ControlService:
    def __init__(
        self,
        store: RobotStore,
        credentials: BridgeCredentials,
        settings: Settings,
        view: Callable[[dict], dict],
        *,
        publisher=None,
        clock: Callable[[], float] = time.time,
    ):
        self.store = store
        self.credentials = credentials
        self.settings = settings
        self.view = view
        self.publisher = publisher
        self.clock = clock
        self.lock = threading.Lock()
        self.sessions: dict[str, ControlSession] = {}

    @property
    def configured(self) -> bool:
        return bool(self.settings.control_enabled)

    @property
    def available(self) -> bool:
        return self.configured and self.publisher is not None

    @property
    def channel_connected(self) -> bool:
        return self._channel_connected()

    @property
    def lease_seconds(self) -> int:
        return max(5, min(120, int(self.settings.control_lease_seconds)))

    def attach_publisher(self, publisher):
        self.publisher = publisher

    def _channel_connected(self) -> bool:
        return self.publisher is not None and bool(getattr(self.publisher, 'connected', True))

    def status(self, robot_id: str) -> dict:
        robot = self.store.get(robot_id)
        capabilities = capabilities_for(robot['brand'], robot['model'])
        view = self.view(robot)
        with self.lock:
            session = self.sessions.get(robot_id)
            if session is not None and session.expires_at <= self.clock():
                self.sessions.pop(robot_id, None)
                expired = session
                session = None
            else:
                expired = None
        if expired is not None:
            self._publish_stop_safely(expired)
        reason = self._reason(robot, capabilities, view)
        result = {
            'robot_id': robot_id,
            'supported': bool(capabilities and capabilities['supported']),
            'configured': self.configured,
            'enabled': self.available and self._channel_connected(),
            'channel_connected': self._channel_connected(),
            'online': view.get('connection_status') == 'online',
            'reason': reason,
            'capabilities': capabilities,
            'session': None if session is None else {
                'operator': session.operator,
                'expires_at': self._iso(session.expires_at),
                'remaining_seconds': max(0, int(session.expires_at - self.clock())),
            },
        }
        if robot['brand'] == 'engineai':
            result['current_motion_task'] = view.get('current_motion_task')
            result['available_transition_motions'] = view.get('available_transition_motions', [])
        return result

    def takeover(self, robot_id: str, operator: str | None = None) -> dict:
        robot = self.store.get(robot_id)
        capabilities = self._require_supported(robot)
        self._require_available()
        self._require_online(robot)
        operator = (operator or '').strip()[:32] or '本机操作员'
        expired = None
        with self.lock:
            existing = self.sessions.get(robot_id)
            if existing is not None:
                if existing.expires_at > self.clock():
                    raise ControlError(409, f'机器人已被 {existing.operator} 接管')
                expired = self.sessions.pop(robot_id, None)
            now = self.clock()
            session = ControlSession(
                id=secrets.token_urlsafe(24),
                robot_id=robot_id,
                operator=operator,
                created_at=now,
                expires_at=now + self.lease_seconds,
            )
            self.sessions[robot_id] = session
        if expired is not None:
            self._publish_stop_safely(expired)
        return self._session_payload(session, capabilities)

    def heartbeat(self, robot_id: str, session_id: str) -> dict:
        self.store.get(robot_id)
        self._require_available()
        with self.lock:
            session, expired = self._session_locked(robot_id, session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise ControlError(409, '接管已过期，请重新接管')
            session.expires_at = self.clock() + self.lease_seconds
            return self._session_payload(session)

    def command(self, robot_id: str, data: CommandRequest) -> dict:
        robot = self.store.get(robot_id)
        capabilities = self._require_supported(robot)
        self._require_available()
        self._require_online(robot)
        with self.lock:
            session, expired = self._session_locked(robot_id, data.session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise ControlError(409, '接管已过期，请重新接管')
            if data.action == 'move' and not capabilities['move']:
                raise ControlError(409, '该设备不支持移动控制')
            if data.action == 'state' and data.state not in capabilities['states']:
                raise ControlError(409, '该设备不支持此状态指令')
            if data.action == 'action':
                allowed = {item['id'] for item in capabilities.get('actions', [])}
                if data.action_id not in allowed:
                    raise ControlError(409, '该设备不支持此动作')
            if data.action == 'head' and not capabilities.get('head'):
                raise ControlError(409, '该设备不支持头部控制')
            if robot['brand'] == 'engineai':
                self._validate_engineai(robot, data)
            session.sequence += 1
            session.expires_at = self.clock() + self.lease_seconds
            return self._publish(
                robot, session.id, session.sequence, data.action,
                data.direction, data.state, data.action_id, data.pitch,
            )

    def _validate_engineai(self, robot, data: CommandRequest) -> None:
        view = self.view(robot)
        task = view.get('current_motion_task')
        if data.action == 'move' and task not in ('rl_basic', 'rl_mimic_boxing'):
            raise ControlError(409, '当前姿态不能移动；请先进入自然步态或拳击模式')
        if data.action == 'action' and task != 'rl_mimic_boxing':
            raise ControlError(409, '组合拳只能在拳击模式下发送')
        if data.action == 'state':
            target = ENGINEAI_MOTIONS[data.state]
            if target != task and target not in (view.get('available_transition_motions') or []):
                raise ControlError(409, '原厂当前状态不允许直接切换到该姿态')

    def group_status(self, brand: str = 'hightorque') -> dict:
        """List selectable robots grouped by model for the group console."""
        brand = canonical_brand(brand)
        capabilities = brand_capabilities(brand)
        supported = group_supported(brand)
        enabled = bool(supported and self.available and self._channel_connected())
        if not supported:
            reason = '该品牌暂不支持群控'
        elif not self.configured:
            reason = '群控功能未启用（WONDERMEET_CONTROL_ENABLED=0）'
        elif self.publisher is None:
            reason = '控制通道未就绪（MQTT 发布端未启动）'
        elif not self._channel_connected():
            reason = '控制通道正在连接 MQTT，请稍后重试'
        else:
            reason = None

        models: dict[str, dict] = {}
        if supported:
            for row in self.store.list(brand):
                robot = dict(row)
                view = self.view(robot)
                online = view.get('connection_status') == 'online'
                robot_caps = capabilities_for(robot['brand'], robot['model'])
                model_supported = bool(robot_caps and robot_caps['supported'])
                selectable = online and robot['source'] == 'real' and model_supported
                if not model_supported:
                    why = '该型号暂不支持控制'
                elif robot['source'] != 'real':
                    why = '演示设备'
                elif not online:
                    why = '设备不在线'
                else:
                    why = None
                key = model_key(robot['model'])
                group = models.setdefault(key, {
                    'model': robot['model'],
                    'robots': [],
                    # 同一型号的动作白名单可能不同（Mini Pi 没有动作库），群控台按
                    # 当前选中的型号渲染按钮。
                    'actions': (
                        [dict(item) for item in robot_caps['actions']]
                        if model_supported else []
                    ),
                })
                group['robots'].append({
                    'id': robot['id'],
                    'name': robot['name'],
                    'number': robot['number'],
                    'zone': robot['zone'],
                    'model': robot['model'],
                    'online': online,
                    'selectable': selectable,
                    'reason': why,
                })

        return {
            'enabled': enabled,
            'brand': brand,
            'reason': reason,
            'states': list(capabilities['states']) if supported else [],
            'state_labels': dict(capabilities['state_labels']) if supported else {},
            'actions': [dict(item) for item in capabilities['actions']] if supported else [],
            'moves': list(GROUP_TURN_DIRECTIONS) if supported else [],
            'scheduled': group_scheduled_supported(brand),
            'models': list(models.values()),
        }

    def group_command(self, data: GroupCommandRequest) -> dict:
        """Apply one state, action, turn or stop to several same-model robots.

        The batch is pre-checked as a whole: a missing, offline, demo, mixed-model
        or currently single-controlled robot rejects the complete batch before
        anything is published. Publish failures are reported per robot because a
        broker can drop individual messages after the pre-check.
        """
        brand = canonical_brand(data.brand)
        if not group_supported(brand):
            raise ControlError(409, '该品牌暂不支持群控')
        capabilities = brand_capabilities(brand)
        self._require_available()

        command = data.command
        if command.type == 'state':
            if command.state not in capabilities['states']:
                raise ControlError(409, '该设备不支持此状态指令')
        elif command.type == 'action':
            allowed = {item['id'] for item in capabilities['actions']}
            if command.action_id not in allowed:
                raise ControlError(409, '该设备不支持此动作')
        elif command.type == 'move':
            if (
                not capabilities['rotate']
                or command.direction not in GROUP_TURN_DIRECTIONS
            ):
                raise ControlError(409, '该设备不支持此转向指令')

        requested_model = model_key(data.model)
        robots: list[dict] = []
        expired: list[ControlSession] = []
        now = self.clock()
        with self.lock:
            for robot_id in data.robot_ids:
                try:
                    robot = dict(self.store.get(robot_id))
                except RobotNotFound as exc:
                    raise ControlError(404, f'设备不存在：{robot_id}') from exc
                if canonical_brand(robot['brand']) != brand:
                    raise ControlError(409, f"{robot['name']} 不属于所选品牌")
                if model_key(robot['model']) != requested_model:
                    raise ControlError(409, f"{robot['name']} 型号不一致")
                self._require_supported(robot)
                self._require_online(robot)
                session = self.sessions.get(robot_id)
                if session is not None:
                    if session.expires_at > now:
                        raise ControlError(
                            409, f"{robot['name']} 正在被 {session.operator} 接管"
                        )
                    expired.append(session)
                robots.append(robot)
            for session in expired:
                self.sessions.pop(session.robot_id, None)

        for session in expired:
            self._publish_stop_safely(session)

        # 品牌级白名单只决定“这个品牌有没有控制能力”，动作还要按实际型号收窄：
        # Mini Pi 镜像里没有动作库，发 dance-1 只会被机器人侧拒绝。
        model_capabilities = capabilities_for(brand, robots[0]['model'])
        if command.type == 'action':
            allowed = {item['id'] for item in model_capabilities.get('actions', [])}
            if command.action_id not in allowed:
                raise ControlError(409, '该型号不支持此动作')

        group_id = secrets.token_urlsafe(12)
        command_session = f'group-{group_id}'
        # One shared execution instant for the whole batch. The lead time absorbs
        # WiFi/MQTT arrival jitter; K1 control bridges queue the command until
        # then. Other group brands keep the original receive-and-execute contract.
        if group_scheduled_supported(brand):
            lead = max(0.05, min(3.0, float(self.settings.group_execute_lead_seconds)))
            execute_at = self.clock() + lead
            execute_iso = self._iso(execute_at)
        else:
            execute_at = None
            execute_iso = None
        accepted: list[dict] = []
        rejected: list[dict] = []
        for sequence, robot in enumerate(robots, start=1):
            try:
                if command.type == 'state':
                    self._publish(
                        robot, command_session, sequence, 'state', state=command.state,
                        execute_at=execute_at,
                    )
                elif command.type == 'action':
                    self._publish(
                        robot, command_session, sequence, 'action',
                        action_id=command.action_id,
                        execute_at=execute_at,
                    )
                elif command.type == 'move':
                    self._publish(
                        robot, command_session, sequence, 'move',
                        direction=command.direction,
                        execute_at=execute_at,
                    )
                else:
                    self._publish(
                        robot, command_session, sequence, 'stop', execute_at=execute_at
                    )
            except ControlError as exc:
                rejected.append({
                    'robot_id': robot['id'],
                    'reason': exc.detail,
                    'code': str(exc.status_code),
                })
            else:
                accepted.append({'robot_id': robot['id'], 'sequence': sequence})

        logger.info(
            'Group %s %s by %s: %s accepted, %s rejected, execute_at=%s',
            group_id, command.type, (data.operator or 'anonymous'),
            len(accepted), len(rejected), execute_iso,
        )
        return {
            'group_id': group_id,
            'command': command.model_dump(),
            'execute_at': execute_iso,
            'accepted': accepted,
            'rejected': rejected,
        }

    def stop(self, robot_id: str, session_id: str | None = None) -> dict:
        robot = self.store.get(robot_id)
        self._require_supported(robot)
        self._require_available()
        with self.lock:
            session = self.sessions.get(robot_id)
            if session is not None and session_id and hmac.compare_digest(
                session.id.encode('utf-8'), session_id.encode('utf-8')
            ):
                session.sequence += 1
                sequence = session.sequence
                command_session = session.id
            else:
                sequence = 0
                command_session = session_id or 'emergency-stop'
            return self._publish(robot, command_session, sequence, 'stop')

    def release(self, robot_id: str, session_id: str) -> None:
        robot = self.store.get(robot_id)
        self._require_available()
        capabilities = capabilities_for(robot['brand'], robot['model'])
        with self.lock:
            session, expired = self._session_locked(robot_id, session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise ControlError(409, '接管已过期，请重新接管')
            self.sessions.pop(robot_id, None)
            session.sequence += 1
            # 只支持离散状态、没有移动能力的型号（如 PM01），stop 会被映射为
            # 阻尼姿态。释放控制时不能因此改变机器人当前姿态，否则站立的机器人
            # 会突然失去支撑；显式急停仍然可以发送 stop。
            if not capabilities or not capabilities.get('move'):
                return
            try:
                self._publish(robot, session.id, session.sequence, 'stop')
            except ControlError as exc:
                # The platform lease is already gone; the robot stops on the
                # expiry of the last move command even if this publish failed.
                logger.warning('Control release stop publish failed: %s', exc.detail)

    def sweep(self):
        """Stop sessions whose lease expired without a release."""
        now = self.clock()
        with self.lock:
            expired = [session for session in self.sessions.values() if session.expires_at <= now]
            for session in expired:
                self.sessions.pop(session.robot_id, None)
        for session in expired:
            self._publish_stop_safely(session)

    def _reason(self, robot, capabilities, view) -> str | None:
        if not capabilities or not capabilities['supported']:
            return '该设备暂不支持接管控制'
        if robot['source'] != 'real':
            return '演示设备不支持控制'
        if not self.configured:
            return '控制通道未启用（WONDERMEET_CONTROL_ENABLED=0）'
        if self.publisher is None:
            return '控制通道未就绪（MQTT 发布端未启动）'
        if not self._channel_connected():
            return '控制通道正在连接 MQTT，请稍后重试'
        if view.get('connection_status') != 'online':
            return '机器人当前不在线，无法接管'
        return None

    def _require_supported(self, robot) -> dict:
        capabilities = capabilities_for(robot['brand'], robot['model'])
        if not capabilities or not capabilities['supported']:
            raise ControlError(409, '该设备暂不支持接管控制')
        if robot['source'] != 'real':
            raise ControlError(409, '演示设备不支持控制')
        return capabilities

    def _require_available(self):
        if not self.configured:
            raise ControlError(503, '控制通道未启用（WONDERMEET_CONTROL_ENABLED=0）')
        if self.publisher is None:
            raise ControlError(503, '控制通道未就绪（MQTT 发布端未启动）')
        if not self._channel_connected():
            raise ControlError(503, '控制通道正在连接 MQTT，请稍后重试')

    def _require_online(self, robot):
        if self.view(robot).get('connection_status') != 'online':
            raise ControlError(409, '机器人当前不在线，无法接管')

    def _session_locked(self, robot_id: str, session_id: str):
        session = self.sessions.get(robot_id)
        if session is None or not hmac.compare_digest(
            session.id.encode('utf-8'), session_id.encode('utf-8')
        ):
            raise ControlError(409, '接管会话不存在或已结束')
        if session.expires_at <= self.clock():
            self.sessions.pop(robot_id, None)
            return None, session
        return session, None

    def _session_payload(self, session: ControlSession, capabilities: dict | None = None) -> dict:
        payload = {
            'session_id': session.id,
            'robot_id': session.robot_id,
            'operator': session.operator,
            'lease_seconds': self.lease_seconds,
            'expires_at': self._iso(session.expires_at),
            'remaining_seconds': max(0, int(session.expires_at - self.clock())),
        }
        if capabilities is not None:
            payload['capabilities'] = capabilities
        return payload

    def _publish(self, robot, session_id: str, sequence: int, action: str,
                 direction: str | None = None, state: str | None = None,
                 action_id: str | None = None, pitch: float | None = None,
                 execute_at: float | None = None) -> dict:
        if self.publisher is None:
            raise ControlError(503, '控制通道未就绪')
        token = self.credentials.token_for(robot['brand'], robot['model'])
        issued = datetime.fromtimestamp(self.clock(), timezone.utc)
        ttl = {'move': 0.8, 'state': 30.0, 'stop': 5.0, 'action': 10.0, 'head': 5.0}[action]
        if execute_at is not None:
            # Scheduled commands are valid from their shared execution instant;
            # otherwise a short move TTL would expire before the queue reaches it.
            expires = datetime.fromtimestamp(execute_at, timezone.utc) + timedelta(seconds=ttl)
        else:
            expires = issued + timedelta(seconds=ttl)
        command = {
            'session_id': session_id,
            'sequence': sequence,
            'action': action,
            'issued_at': issued.isoformat(),
            'expires_at': expires.isoformat(),
        }
        if execute_at is not None:
            command['execute_at'] = datetime.fromtimestamp(execute_at, timezone.utc).isoformat()
        if action == 'move':
            command['direction'] = direction
            command['speed'] = 'default'
        elif action == 'state':
            command['state'] = state
        elif action == 'action':
            command['action_id'] = action_id
        elif action == 'head':
            command['pitch'] = pitch
        message = {
            'schema': 'wondermeet.control.v1',
            'brand': robot['brand'],
            'model': robot['model'],
            'device_number': canonical_device_number(robot['number']),
            'command': command,
        }
        payload = json.dumps(message, ensure_ascii=False, separators=(',', ':'))
        signature = hmac.new(token.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()
        envelope = json.dumps(
            {'payload': payload, 'signature': signature}, ensure_ascii=False, separators=(',', ':')
        )
        topic = f"{self.settings.mqtt_prefix.rstrip('/')}/{message['device_number']}/control"
        if not self.publisher.publish(topic, envelope):
            raise ControlError(502, '控制指令发送失败，请检查 MQTT 连接')
        result = {
            'accepted': True,
            'action': action,
            'sequence': sequence,
            'expires_at': command['expires_at'],
        }
        if action_id is not None:
            result['action_id'] = action_id
        return result

    def _publish_stop_safely(self, session: ControlSession):
        try:
            robot = self.store.get(session.robot_id)
            capabilities = capabilities_for(robot['brand'], robot['model'])
            # 没有移动能力的型号不因租约到期/断线自动下发 stop：这类型号的
            # stop 是阻尼姿态切换，自动补发可能让处于站立保持的机器人跌坐。
            if not capabilities or not capabilities.get('move'):
                return
            self._publish(robot, session.id, session.sequence + 1, 'stop')
        except Exception as exc:
            detail = getattr(exc, 'detail', str(exc))
            logger.warning('Failed to publish expired-session stop for %s: %s', session.robot_id, detail)

    @staticmethod
    def _iso(timestamp: float) -> str:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
