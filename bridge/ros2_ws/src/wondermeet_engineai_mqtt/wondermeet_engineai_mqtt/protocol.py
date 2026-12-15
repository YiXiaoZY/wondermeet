"""WonderMeet control wire format for the EngineAI PM01 bridge.

The bridge deliberately supports only two actions:

* ``state`` -- map a platform state to an EngineAI motion-state name.
* ``stop``  -- map to ``passive`` (damping), regardless of TTL.

Signature verification always runs over the exact payload string before that
payload is parsed as JSON.  Anything that fails validation raises a
``ControlProtocolError``; the MQTT node logs the reason and ignores the
message.  This module is pure Python so it can be unit-tested without ROS.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA_CONTROL = 'wondermeet.control.v1'
SCHEMA_TELEMETRY = 'wondermeet.engineai.v1'
SUPPORTED_BRAND = 'engineai'
SUPPORTED_MODEL = 'PM01'
STATE_TARGETS = {
    'idle': 'idle',
    'lock': 'passive',
    'stand': 'pd_stand',
    'amp': 'rl_amp',                    # LB+X 机械步态
    'terrain': 'rl_terrain',            # LB+Y 地形（全地形）行走
    'balance': 'lower_body_balance',    # LB+↓ 下肢平衡步态
}
STOP_TARGET = 'passive'
STATE_TTL_SECONDS = 30.0
# PM01 开机后系统时间跟随内部运动控制板，实测比平台快约 7 分钟；平台侧同样容忍 900 s。
MAX_CLOCK_SKEW_SECONDS = 900.0
MAX_SESSION_ID_LENGTH = 128


class ControlProtocolError(ValueError):
    """A control message failed validation and must be ignored."""

    reason = 'protocol-error'


class InvalidEnvelope(ControlProtocolError):
    reason = 'invalid-envelope'


class InvalidSignature(ControlProtocolError):
    reason = 'invalid-signature'


class UnsupportedCommand(ControlProtocolError):
    reason = 'unsupported-command'


class UnsupportedState(ControlProtocolError):
    reason = 'unsupported-state'


class ExpiredCommand(ControlProtocolError):
    reason = 'expired-command'


@dataclass(frozen=True)
class ControlCommand:
    session_id: str
    sequence: int
    action: str
    state: str | None
    issued_at: datetime | None
    expires_at: datetime | None

    @property
    def is_stop(self) -> bool:
        return self.action == 'stop'


def sign_payload(payload: str, token: str) -> str:
    """Return the lowercase hex HMAC-SHA256 of the exact payload string."""
    return hmac.new(
        token.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256
    ).hexdigest()


def make_envelope(payload: str, token: str) -> str:
    """Build the signed outer envelope used on every WonderMeet MQTT topic."""
    return json.dumps(
        {'payload': payload, 'signature': sign_payload(payload, token)},
        ensure_ascii=False,
        separators=(',', ':'),
    )


def verify_envelope(envelope: str | bytes, token: str) -> str:
    """Verify the outer signature and return the original payload string."""
    if not isinstance(token, str) or not token:
        raise InvalidSignature('控制桥令牌未配置')
    if isinstance(envelope, (bytes, bytearray)):
        try:
            envelope = bytes(envelope).decode('utf-8')
        except UnicodeDecodeError as exc:
            raise InvalidEnvelope('信封不是 UTF-8 文本') from exc
    if not isinstance(envelope, str):
        raise InvalidEnvelope('信封必须是 JSON 文本')
    try:
        outer = json.loads(envelope)
    except json.JSONDecodeError as exc:
        raise InvalidEnvelope('信封不是合法 JSON') from exc
    if not isinstance(outer, dict):
        raise InvalidEnvelope('信封必须是对象')
    payload = outer.get('payload')
    signature = outer.get('signature')
    if not isinstance(payload, str) or not isinstance(signature, str):
        raise InvalidEnvelope('信封缺少字符串 payload/signature')
    expected = sign_payload(payload, token)
    if (
        len(signature) != len(expected)
        or any(character not in '0123456789abcdef' for character in signature)
        or not hmac.compare_digest(expected, signature)
    ):
        raise InvalidSignature('控制报文签名校验失败')
    return payload


def _parse_time(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise InvalidEnvelope(f'{field} 缺失')
    text = value[:-1] + '+00:00' if value.endswith(('Z', 'z')) else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise InvalidEnvelope(f'{field} 不是 ISO 8601 时间') from exc
    if parsed.tzinfo is None:
        raise InvalidEnvelope(f'{field} 必须带时区')
    return parsed.astimezone(timezone.utc)


def _optional_time(value: Any, field: str) -> datetime | None:
    """Stop must still work when an optional timestamp is malformed."""
    try:
        return _parse_time(value, field)
    except InvalidEnvelope:
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def decode_control(
    envelope: str | bytes,
    token: str,
    *,
    expected_device_number: str,
    expected_brand: str = SUPPORTED_BRAND,
    expected_model: str = SUPPORTED_MODEL,
    now: datetime | None = None,
    received_at: datetime | None = None,
    max_clock_skew: float = MAX_CLOCK_SKEW_SECONDS,
) -> ControlCommand:
    """Verify and validate one control envelope for the local PM01.

    ``move`` and ``action`` are explicitly rejected: the PM01 bridge does not
    implement velocity control or boxing macros.  ``stop`` is accepted even if
    its TTL has elapsed; ``state`` must still be unexpired.
    """
    if not isinstance(expected_device_number, str) or not expected_device_number.strip():
        raise InvalidEnvelope('控制桥未配置 device_number')
    brand = expected_brand.strip().upper()
    model = expected_model.strip().upper()
    device_number = expected_device_number.strip()

    payload = verify_envelope(envelope, token)
    try:
        inner = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise InvalidEnvelope('payload 不是合法 JSON') from exc
    if not isinstance(inner, dict):
        raise InvalidEnvelope('payload 必须是对象')

    if inner.get('schema') != SCHEMA_CONTROL:
        raise InvalidEnvelope('schema 不是 wondermeet.control.v1')
    actual_brand = inner.get('brand')
    if not isinstance(actual_brand, str) or actual_brand.strip().upper() != brand:
        raise InvalidEnvelope('brand 与当前机器人不一致')
    actual_model = inner.get('model')
    if not isinstance(actual_model, str) or actual_model.strip().upper() != model:
        raise InvalidEnvelope('model 与当前机器人不一致')
    actual_device = inner.get('device_number')
    if not isinstance(actual_device, str) or actual_device != device_number:
        raise InvalidEnvelope('device_number 与当前机器人不一致')

    command = inner.get('command')
    if not isinstance(command, dict):
        raise InvalidEnvelope('缺少 command 对象')
    action = command.get('action')
    if action not in ('state', 'stop'):
        if action in ('move', 'action'):
            raise UnsupportedCommand(f'PM01 控制桥不支持 {action} 指令')
        raise UnsupportedCommand('未知控制指令')

    session_id = command.get('session_id')
    if (
        not isinstance(session_id, str)
        or not session_id
        or len(session_id) > MAX_SESSION_ID_LENGTH
    ):
        raise InvalidEnvelope('session_id 缺失或过长')
    sequence = command.get('sequence')
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise InvalidEnvelope('sequence 必须是非负整数')

    state: str | None = None
    issued_at: datetime | None
    expires_at: datetime | None

    if action == 'stop':
        # Do not let a TTL or clock problem block an explicit damping stop.
        issued_at = _optional_time(command.get('issued_at'), 'issued_at')
        expires_at = _optional_time(command.get('expires_at'), 'expires_at')
    else:
        state = command.get('state')
        if not isinstance(state, str) or state not in STATE_TARGETS:
            raise UnsupportedState(f'PM01 不支持平台状态 {state!r}')
        issued_at = _parse_time(command.get('issued_at'), 'issued_at')
        expires_at = _parse_time(command.get('expires_at'), 'expires_at')
        reference = _as_utc(received_at or now or datetime.now(timezone.utc))
        current = _as_utc(now or reference)
        # 机器人与平台时钟可能相差数分钟：有效期按平台给出的时长
        # （expires_at - issued_at，最多 STATE_TTL_SECONDS）从本机收到时刻起算，
        # 不拿本机绝对时间比较 expires_at。
        ttl = min((expires_at - issued_at).total_seconds(), STATE_TTL_SECONDS)
        if ttl <= 0 or current > reference + timedelta(seconds=ttl):
            raise ExpiredCommand('state 指令已过期')
        # 绝对时间只做粗检，限制旧报文被重放的窗口（会话内另有序号/签发时间递增检查）。
        if abs((issued_at - reference).total_seconds()) > max_clock_skew:
            raise ExpiredCommand('state 指令签发时间与本机时钟相差过大')

    return ControlCommand(
        session_id=session_id,
        sequence=sequence,
        action=action,
        state=state,
        issued_at=issued_at,
        expires_at=expires_at,
    )
