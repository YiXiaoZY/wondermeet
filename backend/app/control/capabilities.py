"""What the platform is allowed to ask a robot to do.

Only brands with a control adapter are listed. Telemetry support alone must not
make the takeover button appear: the robot-side control bridge has to implement
the ``wondermeet.control.v1`` contract first.
"""

from ..brands import adapter_supported, canonical_brand, model_key


MOVE_DIRECTIONS = ('forward', 'backward', 'left', 'right', 'turn_left', 'turn_right')
# 群控只提供原地转向；前后左右仍在单机控制台操作。
GROUP_TURN_DIRECTIONS = ('turn_left', 'turn_right')
ROBOT_STATES = ('stand', 'unlock', 'lock', 'crouch')
# One-shot actions are deliberately a server-side whitelist. The frontend only
# renders what the platform advertises, so adding an action never requires a
# frontend rebuild and an unknown action can never reach the robot.
# duration is an estimated wall-clock time for a self-running gesture. The
# platform has no completion ACK, so the schedule editor uses it as the default
# wait before the next step; otherwise a dance would be interrupted mid-way.
ACTION_SPECS = (
    {'id': 'dance-1', 'label': '跳舞1', 'duration': 12},
)
# K1 has no waists and no supported lie-down; its state keys map to Booster's
# RobotMode instead of a Hightorque FSM code. ``mode`` tells the console which
# state an action needs, so the buttons can be grouped.
# 顺序即控制台按钮顺序，按遥控器的升级顺序排：阻尼 → 准备 → 行走 → 足球 → 舞狮。
BOOSTER_STATES = ('lock', 'stand', 'unlock', 'soccer', 'lion')
BOOSTER_STATE_LABELS = {
    'lock': '阻尼模式',
    'stand': '准备模式',
    'unlock': '行走模式',
    'soccer': '足球模式',
    'lion': '舞狮模式',
}
# 遥控器上的对应按键（用户确认）：L2 + Back 阻尼 / L2 + Start 准备 / R2 + A 行走 /
# 行走中 LT + A 切足球模式，舞狮模式 L2 + R2 + UP。只用于在控制台按钮上提示操作员，
# 平台不理解按键本身，也不做模式互锁——模式切换的合法性交给控制桥的状态机兜底。
BOOSTER_STATE_KEYS = {
    'stand': 'L2 + Start',
    'unlock': 'R2 + A',
    'lock': 'L2 + Back',
    'soccer': 'LT + A',
    'lion': 'L2 + R2 + UP',
}
BOOSTER_ACTION_SPECS = (
    # 起身本身在准备模式触发，进入行走是执行结果，不是前置条件，所以 mode 仍是 prepare。
    {'id': 'get-up', 'label': '起身（进入行走）', 'mode': 'prepare', 'duration': 5},
    {'id': 'handshake', 'label': '握手', 'mode': 'walking', 'duration': 2},
    {'id': 'wave', 'label': '挥手', 'mode': 'walking', 'duration': 2},
    # 桥端用 Handshake(kHandClose) + WaveHand(kHandClose) 收手，不依赖当前手势。
    {'id': 'cancel', 'label': '取消动作', 'mode': 'walking', 'duration': 0},
    # 舞狮：先准备（LionDancePrepare），再行走（LionDanceMove）或表演（LionDanceStart）。
    # 表演只能从准备/舞狮行走进入；前端单独分组，行走模式下普通动作不混进来。
    # 这里的 duration 是“跳完大约要多久”的经验值，不是机器人回执：SDK 只确认请求
    # 已发出，平台无法感知表演结束，所以由时间线等待兜底，避免下一步打断舞蹈。
    {'id': 'lion-prepare', 'label': '舞狮准备', 'mode': 'walking', 'group': 'lion', 'duration': 4},
    {'id': 'lion-walk', 'label': '舞狮行走', 'mode': 'walking', 'group': 'lion', 'duration': 0},
    {'id': 'lion-show-1', 'label': '舞狮表演 1', 'mode': 'walking', 'group': 'lion', 'duration': 32},
    {'id': 'lion-show-2', 'label': '舞狮表演 2', 'mode': 'walking', 'group': 'lion', 'duration': 42},
    # 踢球类只在足球模式触发：行走模式下服务端对 Shoot() 返回 501。桥端在足球模式
    # 先喂 0.4 s 合成球目标、再开 VisualKick V1、再喂 3.5 s 后关闭（这段要盖住
    # 体控从 V2 切 V1 的约 1.2 s），所以不需要相机真的看到球；两次动作之间 3 s 冷却。
    {'id': 'kick', 'label': '踢球', 'mode': 'soccer', 'duration': 4},
    {'id': 'power-kick', 'label': '大力踢球', 'mode': 'soccer', 'duration': 4},
)

ENGINEAI_STATES = ('idle', 'lock', 'stand', 'unlock', 'boxing')
ENGINEAI_STATE_LABELS = {
    'idle': '零力矩状态', 'lock': '阻尼状态', 'stand': '站立保持',
    'unlock': '自然步态', 'boxing': '拳击模式',
}
ENGINEAI_ACTION_SPECS = tuple(
    {'id': f'boxing-combo-{number}', 'label': f'组合拳 {number}', 'mode': 'boxing'}
    for number in range(1, 5)
)

# PM01 只开放手柄组合键对应的原厂状态，映射到 /motion/set_motion_state：
# LB+Start -> idle、LB+RB -> passive、LB+A -> pd_stand（2026-12-15 实机验证），
# LB+X -> rl_amp（机械步态）、LB+Y -> rl_terrain（地形/全地形行走）、
# LB+↓ -> lower_body_balance（下肢平衡步态），原厂名称取自机器人 dashboard。
# 平台没有给 PM01 开放移动，进入步态后只保持原地；移动、拳击、舞蹈等不下发。
ENGINEAI_PM01_STATES = ('idle', 'lock', 'stand', 'amp', 'terrain', 'balance')
ENGINEAI_PM01_STATE_LABELS = {
    'idle': '零力矩状态', 'lock': '阻尼状态', 'stand': '预备站立',
    'amp': '机械步态', 'terrain': '地形行走', 'balance': '下肢平衡',
}
ENGINEAI_PM01_STATE_KEYS = {
    'idle': 'LB + Start', 'lock': 'LB + RB', 'stand': 'LB + A',
    'amp': 'LB + X', 'terrain': 'LB + Y', 'balance': 'LB + ↓',
}

# 型号级覆盖：同一品牌的不同机型控制能力可能差很多，不能只靠品牌级白名单。
# Mini Pi 的镜像里没有 ~/action_library 与 ~/audio，机器人控制桥只接受
# move / state / stop；Mini Hi 及以上型号仍按品牌白名单提供动作。
_MODEL_CAPABILITIES = {
    ('hightorque', 'mini pi'): {'actions': ()},
    ('engineai', 'pm01'): {
        'move': False,
        'rotate': False,
        'states': ENGINEAI_PM01_STATES,
        'state_labels': ENGINEAI_PM01_STATE_LABELS,
        'state_keys': ENGINEAI_PM01_STATE_KEYS,
        'actions': (),
    },
}

_CONTROL_ADAPTERS = {
    # Hightorque ROS1 bridge: WASD/QE movement, four FSM state keys and actions.
    'hightorque': {
        'move': True,
        'rotate': True,
        'states': ROBOT_STATES,
        'actions': ACTION_SPECS,
    },
    # Booster K1 control bridge: WASD/QE movement plus four RobotMode keys
    # (damping / prepare / walking / soccer). Only actions with a confirmed SDK
    # call are whitelisted; see docs/booster-k1-control-plan.md §4.
    'booster': {
        'move': True,
        'rotate': True,
        'states': BOOSTER_STATES,
        'state_labels': BOOSTER_STATE_LABELS,
        'state_keys': BOOSTER_STATE_KEYS,
        'actions': BOOSTER_ACTION_SPECS,
        # K1 的头部俯仰（RotateHeadWithTime）：负=抬头、正=低头，非阻尼模式可用。
        'head': True,
    },
    'engineai': {
        'move': True,
        'rotate': True,
        'states': ENGINEAI_STATES,
        'state_labels': ENGINEAI_STATE_LABELS,
        'actions': ENGINEAI_ACTION_SPECS,
    },
}


# 群控只对这些品牌开放。条件比单机接管更严：控制桥要同时实现状态、动作和原地
# 转向，并且是独立于遥测桥的控制订阅。新增品牌时在这里显式登记，不要因为“有
# 控制能力”就自动把群控入口放出来——群控一次作用于多台机器人。
GROUP_BRANDS = ('hightorque', 'booster')

# Brands whose K1 control bridges implement command.execute_at scheduling.
# Hightorque's robot-side bridge is not part of this repository and only
# implements the original receive-and-execute contract, so group commands for
# it must not change their wire format or TTL anchor.
GROUP_SCHEDULED_BRANDS = ('booster',)


def group_supported(brand) -> bool:
    """Whether the group console may drive this brand."""
    brand = canonical_brand(brand)
    return brand in GROUP_BRANDS and brand in _CONTROL_ADAPTERS


def group_scheduled_supported(brand) -> bool:
    """Whether this brand's group commands carry a shared execute_at."""
    return canonical_brand(brand) in GROUP_SCHEDULED_BRANDS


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
            'state_labels': {},
            'state_keys': {},
            'actions': [],
            'head': False,
            'stop': False,
            'speed': 'default',
        }
    return {
        'supported': True,
        'move': adapter['move'],
        'rotate': adapter['rotate'],
        'states': list(adapter['states']),
        'state_labels': dict(adapter.get('state_labels', {})),
        'state_keys': dict(adapter.get('state_keys', {})),
        'actions': [dict(item) for item in adapter.get('actions', ())],
        'head': bool(adapter.get('head', False)),
        'stop': True,
        'speed': 'default',
    }


def capabilities_for(brand, model):
    brand = canonical_brand(brand)
    if not adapter_supported(brand, model):
        return None
    capabilities = brand_capabilities(brand)
    overrides = _MODEL_CAPABILITIES.get((brand, model_key(model)), {})
    for key, value in overrides.items():
        if key in ('states', 'actions'):
            capabilities[key] = [dict(item) if isinstance(item, dict) else item for item in value]
        elif key in ('state_labels', 'state_keys'):
            capabilities[key] = dict(value)
        else:
            capabilities[key] = value
    return capabilities


def control_supported(brand, model):
    capabilities = capabilities_for(brand, model)
    return bool(capabilities and capabilities['supported'])
