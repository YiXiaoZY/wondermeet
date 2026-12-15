from .definition import Brand


BRAND = Brand(
    catalog={
        'id': 'engineai',
        'name': '众擎机器人',
        'english': 'ENGINEAI',
        'models': ['PM01', 'SE01', 'T800', 'ZQ'],
        'color': 'sky',
        'adapter': 'engineai-ros2-bridge',
        'description': '让智能连接每一种可能',
        'supported_models': ['PM01', 'ZQ'],
    },
    families=(
        ('PM01', 'wondermeet.engineai.v1'),
        ('ZQ', 'wondermeet.engineai.v1'),
    ),
    adapter_labels=('众擎 PM01/ZQ ROS2 → MQTT', '众擎 PM01/ZQ 只读采集服务'),
    # 众擎使用独立令牌；机器人上的令牌文件必须与 .env 的
    # WONDERMEET_ENGINEAI_BRIDGE_TOKEN（或型号级
    # WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN）一致，不再接受高擎模板的旧令牌。
    token_variable='WONDERMEET_ENGINEAI_BRIDGE_TOKEN',
    # ZQ 机上桥沿用早期模板，schema 写成设备名 zq-001；平台协议名是
    # wondermeet.engineai.v1，两种写法都要认。
    schema_aliases={'wondermeet.engineai.v1': ('zq-001',)},
    # PM01 开机时厂商 system_monitor 会关闭 NTP，把系统时间设成内部运动控制板
    # （192.168.0.163）的时间，实测比标准时间快约 7 分钟，每次重启都会复现。
    # 平台不去改机器人时钟，按接收时间入库，并用原始时间戳单调递增防重放。
    clock_skew_tolerance={'PM01': 900},
)
