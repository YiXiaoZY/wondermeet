from .definition import Brand



BRAND = Brand(
    catalog={
        'id': 'future_dynamics',
        'name': '未来动力机器人',
        'english': '',
        'models': ['X1'],
        'color': 'violet',
        'adapter': 'future-dynamics-vlai-bridge',
        'description': '连接智能与真实世界',
        'supported_models': ['X1'],
    },
    families=(
        ('X1', 'wondermeet.vlai.v1'),
    ),
    adapter_labels=('未来动力 Vlai ROS2 → MQTT', '未来动力只读采集服务'),
    token_variable='WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN',
    aliases=('vlai',),
)
