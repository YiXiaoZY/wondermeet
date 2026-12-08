"""Independent takeover service for the authorised Unitree G1-001."""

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

from ..config import Settings
from ..robots.store import RobotStore
from ..telemetry.credentials import BridgeCredentials
from .acknowledgements import G1AckStore
from .capabilities import DEVICE_NUMBER, capabilities, is_g1_control_target
from .models import CommandRequest


logger = logging.getLogger(__name__)


class G1ControlError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class G1ControlSession:
    id: str
    robot_id: str
    operator: str
    expires_at: float
    sequence: int = 0


class G1ControlService:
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
        self.acks = G1AckStore(credentials, settings.mqtt_prefix, clock=clock)
        self.ack_subscriber = None
        self.lock = threading.Lock()
        self.sessions: dict[str, G1ControlSession] = {}

    @property
    def configured(self) -> bool:
        return bool(self.settings.control_enabled)

    @property
    def lease_seconds(self) -> int:
        return max(5, min(120, int(self.settings.control_lease_seconds)))

    def attach_publisher(self, publisher):
        self.publisher = publisher

    def attach_ack_subscriber(self, subscriber):
        self.ack_subscriber = subscriber

    def status(self, robot_id: str) -> dict:
        robot = self.store.get(robot_id)
        supported = is_g1_control_target(robot)
        view = self.view(robot)
        expired = None
        with self.lock:
            session = self.sessions.get(robot_id)
            if session is not None and session.expires_at <= self.clock():
                expired = self.sessions.pop(robot_id)
                session = None
        if expired is not None:
            self._publish_stop_safely(expired)
        ack_status = self.ack_subscriber.status() if self.ack_subscriber else {
            'enabled': False, 'connected': False, 'subscribed': False,
            'accepted': 0, 'rejected': 0,
        }
        reason = self._reason(robot, supported, view)
        return {
            'robot_id': robot_id,
            'supported': supported,
            'configured': self.configured,
            'enabled': supported and reason is None,
            'channel_connected': self._channel_connected(),
            'ack_channel': ack_status,
            'online': view.get('connection_status') == 'online',
            'reason': reason,
            'capabilities': capabilities() if supported else None,
            'session': None if session is None else self._public_session(session),
        }

    def takeover(self, robot_id: str, operator: str | None) -> dict:
        robot = self.store.get(robot_id)
        self._require_target(robot)
        self._require_available()
        self._require_online(robot)
        operator = (operator or '').strip()[:32] or '本机操作员'
        expired = None
        with self.lock:
            existing = self.sessions.get(robot_id)
            if existing is not None and existing.expires_at > self.clock():
                raise G1ControlError(409, f'机器人已被 {existing.operator} 接管')
            if existing is not None:
                expired = self.sessions.pop(robot_id)
            session = G1ControlSession(
                id=secrets.token_urlsafe(24),
                robot_id=robot_id,
                operator=operator,
                expires_at=self.clock() + self.lease_seconds,
            )
            self.sessions[robot_id] = session
        if expired is not None:
            self._publish_stop_safely(expired)
        result = self._session_payload(session)
        result['capabilities'] = capabilities()
        return result

    def heartbeat(self, robot_id: str, session_id: str) -> dict:
        self._require_target(self.store.get(robot_id))
        self._require_available()
        with self.lock:
            session, expired = self._session_locked(robot_id, session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise G1ControlError(409, '接管已过期，请重新接管')
            session.expires_at = self.clock() + self.lease_seconds
            return self._session_payload(session)

    def command(self, robot_id: str, data: CommandRequest) -> dict:
        robot = self.store.get(robot_id)
        self._require_target(robot)
        self._require_available()
        self._require_online(robot)
        with self.lock:
            session, expired = self._session_locked(robot_id, data.session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise G1ControlError(409, '接管已过期，请重新接管')
            session.sequence += 1
            session.expires_at = self.clock() + self.lease_seconds
            return self._publish(robot, session.id, session.sequence, data)

    def stop(self, robot_id: str, session_id: str | None) -> dict:
        robot = self.store.get(robot_id)
        self._require_target(robot)
        self._require_available()
        with self.lock:
            session = self.sessions.get(robot_id)
            if session is not None and session_id and hmac.compare_digest(session.id, session_id):
                session.sequence += 1
                command_session, sequence = session.id, session.sequence
            else:
                command_session, sequence = f'emergency-{secrets.token_urlsafe(12)}', 0
        return self._publish_fields(robot, command_session, sequence, 'stop')

    def release(self, robot_id: str, session_id: str):
        robot = self.store.get(robot_id)
        self._require_target(robot)
        self._require_available()
        with self.lock:
            session, expired = self._session_locked(robot_id, session_id)
            if expired is not None:
                self._publish_stop_safely(expired)
                raise G1ControlError(409, '接管已过期，请重新接管')
            self.sessions.pop(robot_id, None)
            session.sequence += 1
        # Surface a failed release stop to the caller (HTTP 502) instead of
        # swallowing it: the operator must know the final stop may not have
        # reached the robot.
        try:
            self._publish_fields(robot, session.id, session.sequence, 'stop')
        except G1ControlError as exc:
            logger.error('G1 release stop publish failed: %s', exc.detail)
            raise

    def acknowledgement(self, robot_id: str, session_id: str, sequence: int) -> dict:
        self._require_target(self.store.get(robot_id))
        ack = self.acks.get(session_id, sequence)
        return {'pending': ack is None, 'ack': ack}

    def sweep(self):
        now = self.clock()
        with self.lock:
            expired = [item for item in self.sessions.values() if item.expires_at <= now]
            for item in expired:
                self.sessions.pop(item.robot_id, None)
        for item in expired:
            self._publish_stop_safely(item)

    def _publish(self, robot, session_id: str, sequence: int, data: CommandRequest) -> dict:
        return self._publish_fields(
            robot, session_id, sequence, data.action,
            directions=data.movement_directions(), state=data.state,
        )

    def _publish_fields(
        self,
        robot,
        session_id: str,
        sequence: int,
        action: str,
        *,
        directions: list[str] | None = None,
        state: str | None = None,
    ) -> dict:
        issued = datetime.fromtimestamp(self.clock(), timezone.utc)
        expires = issued + timedelta(seconds={'move': 0.8, 'state': 30.0, 'stop': 5.0}[action])
        command = {
            'session_id': session_id,
            'sequence': sequence,
            'action': action,
            'issued_at': issued.isoformat(),
            'expires_at': expires.isoformat(),
        }
        if action == 'move':
            command['directions'] = directions or []
            command['speed'] = 'default'
        elif action == 'state':
            command['state'] = state
        body = {
            'schema': 'wondermeet.control.v1',
            'brand': 'unitree',
            'model': 'G1',
            'device_number': DEVICE_NUMBER,
            'command': command,
        }
        payload = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        token = self.credentials.token_for('unitree', 'G1')
        signature = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
        envelope = json.dumps({'payload': payload, 'signature': signature},
                              ensure_ascii=False, separators=(',', ':'))
        topic = f"{self.settings.mqtt_prefix.rstrip('/')}/{DEVICE_NUMBER}/control"
        if self.publisher is None or not self.publisher.publish(topic, envelope):
            raise G1ControlError(502, '宇树控制指令发送失败，请检查 MQTT 连接')
        return {
            'accepted': True,
            'action': action,
            'sequence': sequence,
            'session_id': session_id,
            'expires_at': command['expires_at'],
            'ack_timeout_seconds': 3,
        }

    def _reason(self, robot, supported: bool, view: dict) -> str | None:
        if not supported:
            return '宇树控制仅授权真实设备 G1-001'
        if not self.configured:
            return '宇树控制通道未启用（WONDERMEET_CONTROL_ENABLED=0）'
        if self.publisher is None:
            return '宇树控制发布端未启动'
        if not self._channel_connected():
            return '宇树控制发布端正在连接 MQTT，请稍后重试'
        if view.get('connection_status') != 'online':
            return 'G1-001 遥测不在线，无法接管'
        return None

    def _require_target(self, robot):
        if not is_g1_control_target(robot):
            raise G1ControlError(409, '宇树控制仅授权真实设备 G1-001')

    def _require_available(self):
        if not self.configured:
            raise G1ControlError(503, '宇树控制通道未启用（WONDERMEET_CONTROL_ENABLED=0）')
        if self.publisher is None:
            raise G1ControlError(503, '宇树控制发布端未启动')
        if not self._channel_connected():
            raise G1ControlError(503, '宇树控制发布端正在连接 MQTT，请稍后重试')

    def _require_online(self, robot):
        if self.view(robot).get('connection_status') != 'online':
            raise G1ControlError(409, 'G1-001 遥测不在线，无法接管')

    def _channel_connected(self) -> bool:
        return self.publisher is not None and bool(getattr(self.publisher, 'connected', True))

    def _session_locked(self, robot_id: str, session_id: str):
        session = self.sessions.get(robot_id)
        if session is None or not hmac.compare_digest(session.id, session_id):
            raise G1ControlError(409, '宇树接管会话不存在或已结束')
        if session.expires_at <= self.clock():
            self.sessions.pop(robot_id, None)
            return None, session
        return session, None

    def _public_session(self, session: G1ControlSession) -> dict:
        return {
            'operator': session.operator,
            'expires_at': self._iso(session.expires_at),
            'remaining_seconds': max(0, int(session.expires_at - self.clock())),
        }

    def _session_payload(self, session: G1ControlSession) -> dict:
        return {
            'session_id': session.id,
            'robot_id': session.robot_id,
            'operator': session.operator,
            'lease_seconds': self.lease_seconds,
            **self._public_session(session),
        }

    def _publish_stop_safely(self, session: G1ControlSession):
        try:
            robot = self.store.get(session.robot_id)
            self._publish_fields(robot, session.id, session.sequence + 1, 'stop')
        except Exception as exc:
            logger.warning('Failed to publish expired G1 session stop: %s',
                           getattr(exc, 'detail', str(exc)))

    @staticmethod
    def _iso(timestamp: float) -> str:
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
