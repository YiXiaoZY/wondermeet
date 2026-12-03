"""What the platform is allowed to ask a robot to do.

Only brands with a control adapter are listed. Telemetry support alone must not
make the takeover button appear: the robot-side control bridge has to implement
the ``wondermeet.control.v1`` contract first.
"""

from ..brands import adapter_supported, canonical_brand


MOVE_DIRECTIONS = ('forward', 'backward', 'left', 'right', 'turn_left', 'turn_right')
ROBOT_STATES = ('stand', 'unlock', 'lock', 'crouch')
# One-shot actions are deliberately a server-side whitelist. The frontend only
# renders what the platform advertises, so adding an action never requires a
# frontend rebuild and an unknown action can never reach the robot.
ACTION_SPECS = (
    {'id': 'dance-1', 'label': '跳舞1'},
)

_CONTROL_ADAPTERS = {
    # Hightorque ROS1 bridge: WASD/QE movement, four FSM state keys and actions.
    'hightorque': {
        'move': True,
        'rotate': True,
        'states': ROBOT_STATES,
        'actions': ACTION_SPECS,
    },
}


def brand_capabilities(brand):
    """Capabilities that do not depend on a particular model.

    Group control needs these before it knows which model the operator picked.
    """
    brand = canonical_brand(brand)
    adapter = _CONTROL_ADAPTERS.get(brand)
    if adapter is None:
        return {
            'supported': False,
            'move': False,
            'rotate': False,
            'states': [],
            'actions': [],
            'stop': False,
            'speed': 'default',
        }
    return {
        'supported': True,
        'move': adapter['move'],
        'rotate': adapter['rotate'],
        'states': list(adapter['states']),
        'actions': [dict(item) for item in adapter.get('actions', ())],
        'stop': True,
        'speed': 'default',
    }


def capabilities_for(brand, model):
    brand = canonical_brand(brand)
    if not adapter_supported(brand, model):
        return None
    return brand_capabilities(brand)


def control_supported(brand, model):
    capabilities = capabilities_for(brand, model)
    return bool(capabilities and capabilities['supported'])
