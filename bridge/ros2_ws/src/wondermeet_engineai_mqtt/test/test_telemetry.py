import json
from datetime import datetime, timezone

import pytest

from wondermeet_engineai_mqtt.protocol import verify_envelope
from wondermeet_engineai_mqtt.telemetry import build_telemetry_envelope

TOKEN = 'unit-test-token'
OBSERVED = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)


def build(**overrides):
    arguments = {
        'device_number': 'PM01-001',
        'current_motion_task': 'idle',
        'available_transition_motions': ['passive'],
        'token': TOKEN,
        'observed_at': OBSERVED,
    }
    arguments.update(overrides)
    return build_telemetry_envelope(**arguments)


def test_builds_signed_snapshot_compatible_state():
    envelope = build()
    payload = verify_envelope(envelope, TOKEN)
    inner = json.loads(payload)

    assert inner['schema'] == 'wondermeet.engineai.v1'
    assert inner['brand'] == 'engineai'
    assert inner['model'] == 'PM01'
    assert inner['device_number'] == 'PM01-001'
    state = inner['state']
    assert state['observed_at'] == '2026-12-15T12:00:00+00:00'
    assert state['operating_state'] == 'idle'
    assert state['current_motion_task'] == 'idle'
    assert state['available_transition_motions'] == ['passive']
    assert state['health_status'] == 'normal'
    assert state['diagnostic_scope'] == 'EngineAI ROS 2 /motion/motion_state'
    assert 'source_ip' not in inner


def test_deduplicates_and_caps_available_transitions():
    transitions = [f'motion-{index}' for index in range(40)]
    transitions = ['passive', 'passive'] + transitions
    inner = json.loads(verify_envelope(build(
        available_transition_motions=transitions,
    ), TOKEN))
    available = inner['state']['available_transition_motions']
    assert len(available) == 32
    assert available[0] == 'passive'
    assert len(set(available)) == len(available)


def test_source_ip_is_top_level_not_snapshot_field():
    inner = json.loads(verify_envelope(build(source_ip='10.0.0.5'), TOKEN))
    assert inner['source_ip'] == '10.0.0.5'
    assert 'source_ip' not in inner['state']


def test_rejects_empty_device_or_naive_time():
    with pytest.raises(ValueError):
        build(device_number='')
    with pytest.raises(ValueError):
        build(observed_at=datetime(2026, 12, 15, 12, 0, 0))


def test_rejects_non_string_transition():
    with pytest.raises(ValueError):
        build(available_transition_motions=['passive', 1])


def test_power_and_motor_temperature_fields():
    from wondermeet_engineai_mqtt.telemetry import power_reading

    inner = json.loads(verify_envelope(build(
        power=power_reading(77.0, 52.3513, 12.1843),
        motor_temperature=38.693,
    ), TOKEN))
    state = inner['state']
    assert state['battery_percent'] == 77.0
    assert state['battery_voltage'] == 52.35
    assert state['battery_current'] == 12.18
    assert state['temperature'] == 38.7
    assert state['temperature_source'] == 'motor_max'


def test_power_and_temperature_omitted_when_unavailable():
    state = json.loads(verify_envelope(build(), TOKEN))['state']
    for key in ('battery_percent', 'battery_voltage', 'battery_current',
                'temperature', 'temperature_source'):
        assert key not in state


def test_power_reading_drops_invalid_values():
    from wondermeet_engineai_mqtt.telemetry import power_reading

    reading = power_reading(120.0, float('nan'), 'x')
    assert reading.percentage is None
    assert reading.voltage is None
    assert reading.current is None
    assert power_reading(0, 50, -3).percentage == 0.0


def test_max_motor_temperature_skips_offline_and_invalid():
    from wondermeet_engineai_mqtt.telemetry import max_motor_temperature

    assert max_motor_temperature([30.0, 45.0, 40.0], [0, 1, 0]) == 40.0
    assert max_motor_temperature([30.0, float('nan'), 500.0]) == 30.0
    assert max_motor_temperature([], []) is None
    assert max_motor_temperature([50.0], [1]) is None
