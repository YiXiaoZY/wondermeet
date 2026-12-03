from .definition import Brand

BRAND = Brand(
    catalog={
        'id': 'booster',
        'name': 'Booster机器人',
        'english': 'BOOSTER',
        'models': ['K1'],
        'color': 'sand',
        'adapter': 'booster-k1-bridge',
        'description': '为具身智能而生',
        'supported_models': ['K1'],
    },
    families=(
        ('K1', 'wondermeet.booster.v1'),
    ),
    adapter_labels=('Booster K1 ROS2 → MQTT', 'Booster K1 只读采集服务'),
    token_variable='WONDERMEET_BOOSTER_BRIDGE_TOKEN',
    # 兼容早期 K1 桥发送的协议名和设备编号。
    schema_aliases={'wondermeet.booster.v1': ('k1-001',)},
    device_number_aliases={'K1': 'K1-001'},
)
