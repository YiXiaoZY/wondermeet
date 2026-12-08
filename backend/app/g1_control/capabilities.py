"""Unitree G1-001 control whitelist.

This deliberately lives outside the shared multi-brand control capability map:
the G1 receiver has its own SDK vocabulary and ACK contract.
"""

from ..brands import canonical_brand, canonical_device_number, model_key


DEVICE_NUMBER = 'G1-001'
MOVE_DIRECTIONS = ('forward', 'backward', 'left', 'right', 'turn_left', 'turn_right')
ROBOT_STATES = ('damp', 'stand_up', 'start', 'squat_up', 'zero_torque')
STATE_LABELS = {
    'damp': '阻尼',
    'stand_up': '锁定站立',
    'start': '运控',
    'squat_up': '蹲起',
    'zero_torque': '零力矩',
}


def is_g1_control_target(robot) -> bool:
    """Only the explicitly authorised real G1-001 exposes this console.

    The device number must match the constant exactly: MQTT topics are
    case-sensitive, and the G1 bridge is configured for ``G1-001``. Accepting
    another casing would publish control to a topic nobody subscribes to.
    """
    return bool(
        robot
        and robot.get('source') == 'real'
        and canonical_brand(robot.get('brand')) == 'unitree'
        and model_key(robot.get('model')) == 'g1'
        and canonical_device_number(robot.get('number', '')) == DEVICE_NUMBER
    )


def capabilities() -> dict:
    return {
        'supported': True,
        'move': True,
        'rotate': True,
        'states': list(ROBOT_STATES),
        'state_labels': dict(STATE_LABELS),
        'stop': True,
        'speed': 'default',
        'ack_timeout_seconds': 3,
    }
