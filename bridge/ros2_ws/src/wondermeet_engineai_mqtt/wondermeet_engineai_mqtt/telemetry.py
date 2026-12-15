"""Read-only telemetry payloads for the EngineAI PM01 bridge."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from .protocol import (
    SCHEMA_TELEMETRY,
    SUPPORTED_BRAND,
    SUPPORTED_MODEL,
    make_envelope,
)


@dataclass(frozen=True)
class PowerReading:
    """``/hardware/power_info`` (interface_protocol/PowerInfo) 中实机核对过的字段。"""

    percentage: float | None = None
    voltage: float | None = None
    current: float | None = None


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def power_reading(percentage, voltage, current) -> PowerReading:
    """把 PowerInfo 原始值整理成平台可接受的读数；越界或非数值的字段置空。"""
    percent = _finite(percentage)
    if percent is not None and not 0 <= percent <= 100:
        percent = None
    return PowerReading(
        percentage=percent,
        voltage=_finite(voltage),
        current=_finite(current),
    )


def max_motor_temperature(
    temperatures: Iterable[float], offline: Iterable[int] = ()
) -> float | None:
    """``/hardware/motor_debug`` 中在线电机的最高绕组温度（°C）。

    ``offline[i]`` 非零的电机不参与；超出平台 Snapshot 范围（-50..200）的读数视为无效。
    """
    flags = list(offline)
    best: float | None = None
    for index, raw in enumerate(temperatures):
        if index < len(flags) and flags[index]:
            continue
        value = _finite(raw)
        if value is None or not -50 <= value <= 200:
            continue
        if best is None or value > best:
            best = value
    return best


def build_telemetry_envelope(
    *,
    device_number: str,
    current_motion_task: str,
    available_transition_motions: Iterable[str],
    token: str,
    model: str = SUPPORTED_MODEL,
    observed_at: datetime | None = None,
    source_ip: str | None = None,
    power: PowerReading | None = None,
    motor_temperature: float | None = None,
) -> str:
    """Build a signed ``wondermeet.engineai.v1`` telemetry envelope.

    The payload only contains fields the platform's Snapshot accepts
    (plus the optional top-level ``source_ip``). ``power`` and
    ``motor_temperature`` are omitted when unavailable or stale.
    """
    if not isinstance(device_number, str) or not device_number.strip():
        raise ValueError('device_number 不能为空')
    if observed_at is None:
        observed_at = datetime.now(timezone.utc)
    if observed_at.tzinfo is None:
        raise ValueError('observed_at 必须带时区')
    observed = observed_at.astimezone(timezone.utc).isoformat()

    transitions: list[str] = []
    seen: set[str] = set()
    for item in available_transition_motions:
        if not isinstance(item, str):
            raise ValueError('available_transition_motions 只能包含字符串')
        if not item or item in seen:
            continue
        if len(transitions) >= 32:
            break
        transitions.append(item)
        seen.add(item)

    state = {
        'observed_at': observed,
        'operating_state': str(current_motion_task),
        'current_motion_task': str(current_motion_task),
        'available_transition_motions': transitions,
        'health_status': 'normal',
        'diagnostic_scope': 'EngineAI ROS 2 /motion/motion_state',
    }
    if power is not None:
        if power.percentage is not None:
            state['battery_percent'] = round(power.percentage, 1)
        if power.voltage is not None:
            state['battery_voltage'] = round(power.voltage, 2)
        if power.current is not None:
            state['battery_current'] = round(power.current, 2)
    if motor_temperature is not None:
        state['temperature'] = round(float(motor_temperature), 1)
        state['temperature_source'] = 'motor_max'
    inner = {
        'schema': SCHEMA_TELEMETRY,
        'brand': SUPPORTED_BRAND,
        'model': model,
        'device_number': device_number,
        'state': state,
    }
    if source_ip:
        inner['source_ip'] = source_ip
    payload = json.dumps(inner, ensure_ascii=False, separators=(',', ':'))
    return make_envelope(payload, token)
