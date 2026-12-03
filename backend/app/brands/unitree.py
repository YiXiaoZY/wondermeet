import time
from datetime import datetime

from .definition import Brand


G1_FSM_LABELS = {
    0: '零力矩', 1: '阻尼', 2: '位控下蹲', 3: '位控落座',
    4: '锁定站立', 706: '平衡下蹲 / 蹲起', 702: '躺起',
    1000: '用户控制模式', 1001: '自适应起身',
    500: '常规运控', 501: '常规运控（三自由度腰）',
    801: '走跑运控', 802: '走跑运控',
}


def motion_fields(snapshot, live=True):
    result = {}
    legacy = snapshot.get('operating_state', '').startswith('mode_machine:')
    if legacy and snapshot.get('mode_machine') is None:
        try:
            result['mode_machine'] = int(snapshot['operating_state'].split(':')[1])
        except (ValueError, IndexError):
            pass
    if legacy or snapshot.get('motion_state_status') is not None:
        fresh = snapshot.get('motion_state_status') == 'fresh'
        if fresh:
            try:
                stamp = datetime.fromisoformat(snapshot['motion_observed_at'])
                reference = time.time() if live else datetime.fromisoformat(snapshot['observed_at']).timestamp()
                age = reference - stamp.timestamp()
                fresh = stamp.tzinfo is not None and -15 <= age <= 3
            except (KeyError, ValueError, TypeError):
                fresh = False
        code = snapshot.get('fsm_id')
        if fresh and code is not None:
            name = G1_FSM_LABELS.get(code, f'未识别运控模式（{code}）')
            phase = {0: '静态', 1: '动态'}.get(snapshot.get('fsm_mode'))
            result['operating_state'] = name + (f' · {phase}' if phase else '')
        else:
            timed_out = snapshot.get('motion_state_status') in ('fresh', 'timeout')
            result['operating_state'] = '运控数据超时' if timed_out else '运控状态未采集'
            result['motion_state_status'] = 'timeout' if timed_out else 'unavailable'
    return result


BRAND = Brand(
    catalog={
        'id': 'unitree',
        'name': '宇树科技',
        'english': 'UNITREE',
        'models': ['G1', 'H1', 'Go2'],
        'color': 'mint',
        'adapter': 'unitree-g1-bridge',
        'description': '让机器人走进每一个场景',
        'supported_models': ['G1'],
    },
    families=(
        ('G1', 'wondermeet.g1.v1'),
    ),
    adapter_labels=('G1 ROS2 → MQTT', 'G1 只读采集服务'),
    snapshot_view=motion_fields,
)
