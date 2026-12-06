from .definition import Brand

BRAND = Brand(
    catalog={
        'id': 'agibot',
        'name': '智元机器人',
        'english': 'AGIBOT',
        'models': ['灵犀 X2', '灵犀 X2 Ultra', 'X2', 'A3'],
        'color': 'coral',
        'adapter': 'agibot-x2-bridge',
        'description': '以智能机器创造无限生产力',
        'supported_models': ['X2', '灵犀 X2', '灵犀 X2 Ultra', 'A3'],
    },
    families=(
        ('X2', 'wondermeet.agibot.x2.v1'),
        ('灵犀 X2', 'wondermeet.agibot.x2.v1'),
        ('灵犀 X2 Ultra', 'wondermeet.agibot.x2.v1'),
        ('A3', 'wondermeet.agibot.a3.v1'),
    ),
    adapter_labels=('智元机器人 ROS2 → MQTT', '智元机器人只读采集服务'),
    token_variable='WONDERMEET_AGIBOT_BRIDGE_TOKEN',
    # 兼容仍用高擎旧配置签名的桥进程。
    legacy_token_variables=('WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN',),
    # A3 机上的桥把品牌写成 zhiyuan、schema 写成 wondermeet.zhiyuan.a3.v1。
    aliases=('zhiyuan',),
    schema_aliases={'wondermeet.agibot.a3.v1': ('wondermeet.zhiyuan.a3.v1',)},
)
