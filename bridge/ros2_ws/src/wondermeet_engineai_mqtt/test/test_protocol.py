import json
from datetime import datetime, timedelta, timezone

import pytest

from wondermeet_engineai_mqtt.protocol import (
    SCHEMA_CONTROL,
    InvalidEnvelope,
    InvalidSignature,
    ExpiredCommand,
    UnsupportedCommand,
    UnsupportedState,
    decode_control,
    make_envelope,
    verify_envelope,
)

TOKEN = 'unit-test-token'
NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
DEVICE = 'PM01-001'


def make_control(
    action='state',
    *,
    state='stand',
    seq=1,
    session='session-1',
    issued_at=NOW,
    expires_at=NOW + timedelta(seconds=20),
    brand='engineai',
    model='PM01',
    device_number=DEVICE,
    schema=SCHEMA_CONTROL,
    include_times=True,
):
    command = {
        'session_id': session,
        'sequence': seq,
        'action': action,
    }
    if include_times:
        command['issued_at'] = (
            issued_at.isoformat() if isinstance(issued_at, datetime) else issued_at
        )
        command['expires_at'] = (
            expires_at.isoformat() if isinstance(expires_at, datetime) else expires_at
        )
    if action == 'state':
        command['state'] = state
    inner = {
        'schema': schema,
        'brand': brand,
        'model': model,
        'device_number': device_number,
        'command': command,
    }
    payload = json.dumps(inner, ensure_ascii=False, separators=(',', ':'))
    return make_envelope(payload, TOKEN)


def test_state_round_trip():
    command = decode_control(
        make_control(), TOKEN, expected_device_number=DEVICE, now=NOW, received_at=NOW
    )
    assert command.action == 'state'
    assert command.state == 'stand'
    assert command.session_id == 'session-1'
    assert command.sequence == 1
    assert not command.is_stop


def test_verify_envelope_returns_exact_payload():
    envelope = make_control()
    payload = verify_envelope(envelope, TOKEN)
    assert json.loads(payload)['brand'] == 'engineai'


def test_signature_is_over_exact_payload_and_rejects_tampering():
    outer = json.loads(make_control())
    outer['payload'] = outer['payload'].replace('"stand"', '"idle"')
    with pytest.raises(InvalidSignature):
        decode_control(
            json.dumps(outer), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


def test_rejects_wrong_token():
    with pytest.raises(InvalidSignature):
        decode_control(
            make_control(), 'wrong-token', expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


@pytest.mark.parametrize(
    'overrides',
    [
        {'schema': 'wondermeet.control.v0'},
        {'brand': 'booster'},
        {'model': 'ZQ'},
        {'device_number': 'PM01-002'},
    ],
)
def test_rejects_identity_mismatch(overrides):
    with pytest.raises(InvalidEnvelope):
        decode_control(
            make_control(**overrides), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


@pytest.mark.parametrize('action', ['move', 'action'])
def test_rejects_move_and_action(action):
    with pytest.raises(UnsupportedCommand):
        decode_control(
            make_control(action=action), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


def test_rejects_unknown_action():
    with pytest.raises(UnsupportedCommand):
        decode_control(
            make_control(action='dance'), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


def test_rejects_unsupported_platform_state():
    with pytest.raises(UnsupportedState):
        decode_control(
            make_control(state='boxing'), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


def test_rejects_expired_state():
    with pytest.raises(ExpiredCommand):
        decode_control(
            make_control(expires_at=NOW - timedelta(seconds=1)), TOKEN,
            expected_device_number=DEVICE, now=NOW, received_at=NOW,
        )


def test_rejects_state_when_local_receipt_window_expired():
    with pytest.raises(ExpiredCommand):
        decode_control(
            make_control(
                issued_at=NOW - timedelta(seconds=31),
                expires_at=NOW + timedelta(seconds=20),
            ),
            TOKEN,
            expected_device_number=DEVICE,
            now=NOW,
            received_at=NOW - timedelta(seconds=31),
        )


def test_accepts_within_local_receipt_window():
    command = decode_control(
        make_control(expires_at=NOW + timedelta(seconds=60)), TOKEN,
        expected_device_number=DEVICE, now=NOW, received_at=NOW - timedelta(seconds=5),
    )
    assert command.state == 'stand'


def test_state_requires_timestamps():
    with pytest.raises(InvalidEnvelope):
        decode_control(
            make_control(include_times=False), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )
    with pytest.raises(InvalidEnvelope):
        decode_control(
            make_control(issued_at=None), TOKEN, expected_device_number=DEVICE,
            now=NOW, received_at=NOW,
        )


def test_stop_ignores_expiry_and_optional_timestamps():
    expired = decode_control(
        make_control(
            action='stop', expires_at=NOW - timedelta(hours=1)
        ),
        TOKEN, expected_device_number=DEVICE, now=NOW, received_at=NOW,
    )
    assert expired.is_stop and expired.state is None

    no_times = decode_control(
        make_control(action='stop', include_times=False), TOKEN,
        expected_device_number=DEVICE, now=NOW, received_at=NOW,
    )
    assert no_times.is_stop
    assert no_times.issued_at is None and no_times.expires_at is None

    malformed = decode_control(
        make_control(
            action='stop', issued_at='not-a-time', expires_at='also-not-a-time'
        ),
        TOKEN, expected_device_number=DEVICE, now=NOW, received_at=NOW,
    )
    assert malformed.is_stop


@pytest.mark.parametrize(
    'session,sequence',
    [('', 1), ('x' * 129, 1), ('session-1', True), ('session-1', -1), ('session-1', '1')],
)
def test_rejects_invalid_session_or_sequence(session, sequence):
    with pytest.raises(InvalidEnvelope):
        decode_control(
            make_control(session=session, seq=sequence), TOKEN,
            expected_device_number=DEVICE, now=NOW, received_at=NOW,
        )


def test_state_accepted_when_robot_clock_runs_minutes_fast():
    # PM01 系统时间跟随运动控制板，实测比平台快约 7 分钟。
    robot_now = NOW + timedelta(seconds=434)
    command = decode_control(
        make_control(), TOKEN, expected_device_number=DEVICE,
        now=robot_now, received_at=robot_now,
    )
    assert command.state == 'stand'


def test_state_ttl_counts_from_local_receipt():
    received = NOW + timedelta(seconds=434)
    with pytest.raises(ExpiredCommand):
        decode_control(
            make_control(), TOKEN, expected_device_number=DEVICE,
            now=received + timedelta(seconds=21), received_at=received,
        )


def test_state_rejected_when_clock_skew_exceeds_limit():
    robot_now = NOW + timedelta(seconds=901)
    with pytest.raises(ExpiredCommand):
        decode_control(
            make_control(), TOKEN, expected_device_number=DEVICE,
            now=robot_now, received_at=robot_now,
        )
