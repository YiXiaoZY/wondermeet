from .definition import Brand



BRAND = Brand(
    catalog={
        'id': 'hightorque',
        'name': '高擎机器人',
        'english': 'HIGH TORQUE',
        'models': ['Mini Hi', 'Mini Hi_Plus', 'Mini Pi', 'Mini Pi+'],
        'color': 'blue',
        'adapter': 'hightorque-ros1-bridge',
        'description': '人形机器人，更多可能',
        'supported_models': ['Mini Hi', 'Mini Hi_Plus', 'Mini Pi', 'Mini Pi+'],
    },
    families=(
        ('Mini Hi', 'wondermeet.hightorque.v1'),
        ('Mini Pi', 'wondermeet.hightorque.v1'),
    ),
    adapter_labels=('高擎 ROS1 → MQTT', '高擎只读采集服务'),
    token_variable='WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN',
)
