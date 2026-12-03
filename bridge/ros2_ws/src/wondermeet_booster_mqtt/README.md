# wondermeet_booster_mqtt

Booster K1 机载电脑（Ubuntu 22.04 / ROS 2 Humble / aarch64）上的只读遥测发布器，
逻辑仿照 `wondermeet_g1_mqtt`：订阅状态话题 → 1 Hz 组装快照 → HMAC-SHA256 签名 →
MQTT `wondermeet/robot/<device_number>/state`。平台端接收沿用 `wondermeet_g1_mqtt`
里的 `mqtt_receiver_node`（或 Python 接收器），后端不需要额外进程。

不创建任何发布者 / RPC 请求（`/LocoApiTopicReq`、`/joint_ctrl` 等一律不碰）。

## 话题映射（2026-11-28 在 192.168.1.126 实机核对）

| K1 话题 | 类型 | 频率 | 平台字段 |
|---|---|---|---|
| `/device_gateway` | `booster_interface/msg/RobotStatusDdsMsg` | 10 Hz | 心跳（超时即暂停发布）；`temperature` = 已连接关节最高温度；关节/IMU 未连接、`status_code≠0` → fault；`is_limited≠0`、`temperature_level=1` → warning，`≥2` → fault；电池 `status_code/status_level` |
| `/battery_state` | `booster_interface/msg/BatteryState` | 1 Hz | `battery_percent`(soc)、`battery_voltage`、`battery_current`；超时退回 `/device_gateway` 的 soc |
| `/robot_states` | `booster_interface/msg/RobotStatesMsg` | 变化时（锁存） | `operating_state`：`阻尼（mode 0 / body 1）` 形式，mode 按 SDK RobotMode（-1 未知/0 阻尼/1 准备/2 行走/3 自定义） |
| `/fall_down` | `booster_interface/msg/FallDownState` | 1 Hz | `IS_FALLING`/`IS_GETTING_UP` → warning，`HAS_FALLEN` → fault |

所有发布端都是 `RELIABLE + TRANSIENT_LOCAL`，节点用同样的 QoS 订阅以立即拿到锁存值。
没有任何异常且 `/device_gateway` 新鲜时 `health_status=normal`。状态码具体含义未逐一核对，以 Booster 文档为准。
`/low_state`（500 Hz）信息与 `/device_gateway` 重复，故不订阅以节省 CPU。

报文内层：`schema=wondermeet.booster.v1`、`brand=booster`、`model=K1`、`device_number`、`state`、
`source_ip`（默认自动取连 Broker 所用网卡的地址）。

## 共享密钥（Booster 专用）

与宇树 / 高擎分开。机器人：`~/.config/wondermeet/booster_bridge_token`（权限 600），或环境变量
`WONDERMEET_BOOSTER_BRIDGE_TOKEN`。平台：`.env` 的 `WONDERMEET_BOOSTER_BRIDGE_TOKEN`。两边必须相同。

## 构建与运行（机器人上）

```bash
sudo apt install libmosquitto-dev nlohmann-json3-dev libssl-dev
cd ~/wondermeet_mqtt_ws        # 放 src/wondermeet_booster_mqtt + build_booster.sh + start_booster.sh
bash build_booster.sh           # source /opt/ros/humble + /opt/booster/BoosterRos2Interface，只构建本包
bash start_booster.sh           # 单实例锁；自动设置厂商 FASTRTPS_DEFAULT_PROFILES_FILE
bash start_booster.sh config:=/绝对路径/k1.yaml
```

参数见 `config/k1.yaml`（设备编号、Broker、话题、超时、source_ip、token_file）。改 YAML 后重新 `build_booster.sh`，或用 `config:=`。

注意：
- 厂商 `booster_interface` 导出的 Python 目标引用了不存在的 numpy 路径，CMakeLists 里只链接 C/C++ 目标。
- K1 的 Fast DDS 配置只开放 127.0.0.1 / 192.168.127.101 + SHM；不设 `FASTRTPS_DEFAULT_PROFILES_FILE` 可能发现不了话题。

开机自启：`deploy/wondermeet-booster-mqtt.service`（文件内有安装命令）。
