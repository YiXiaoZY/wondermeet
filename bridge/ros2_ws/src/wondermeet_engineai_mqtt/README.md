# wondermeet_engineai_mqtt

众擎 PM01 的 ROS 2 桥接包（Python / `ament_python`）。它由两个**独立**节点组成：

- `pm01_telemetry_node`：只读遥测节点。只订阅 `/motion/motion_state`（运动状态）、`/hardware/power_info`（电量 `percentage`、电压、电流）和 `/hardware/motor_debug`（在线电机的最高 `motor_temperature`，上报为 `temperature`，来源 `motor_max`），将状态签名后发布到平台的 `.../state` 话题；不发布任何 ROS 话题。PowerInfo 没有电池温度字段，因此温度用电机最高温度；电量/温度超过 `state_timeout` 未更新时不上报。
- `pm01_control_node`：独立控制节点。只订阅平台 `.../control` 话题，验签并校验后，通过 `/motion/set_motion_state` 请求 `idle` / `passive` / `pd_stand`。

> **状态与安全**：代码和离线测试已完成，**尚未在实机上联调**。启动控制节点会真实改变机器人状态。未经机器人负责人明确同意，不得在机器人上部署或启动控制节点，也不得向机器人发布控制指令。任何时候物理急停和实体遥控器都是最高优先级的保护手段。

## 支持范围

平台状态键到 ROS 状态的固定映射：

| 平台状态 | ROS `target_motion_name` | 遥控器按键 | 含义 |
|---|---|---|---|
| `idle` | `idle` | LB+Start | 零力矩 / 去使能，机器人可能失去支撑 |
| `lock` | `passive` | LB+RB | 阻尼（全局软急停），机器人可能倒下 |
| `stand` | `pd_stand` | LB+A | 预备站立 / 四肢硬化，受状态机白名单约束 |

- 只支持 `state` 与 `stop`；`move`、`action` 会被拒绝。
- `stop` 始终映射为 `passive`（阻尼），优先处理，不要求有效会话、序号或未过期的 `expires_at`。
- 状态请求会校验 HMAC 签名、schema、品牌、型号、设备号、会话、序号、过期时间，以及实时 `available_transition_motions` 白名单。
- 控制节点不会自动切阻尼：平台释放会话、租约到期、定时任务结束、MQTT 断线或节点退出，都不会自动发送 `passive`。只有显式 `stop`（或人工用遥控器/实体急停）才会让 PM01 进入阻尼。
- 节点间互不依赖：遥测节点和控制节点可以分开部署、分开启动。遥测节点保持只读。

## 文件

```text
wondermeet_engineai_mqtt/
  protocol.py       签名信封、报文校验、状态映射与 TTL
  control_logic.py  会话/序号/白名单/状态机决策（不依赖 ROS 与 MQTT）
  telemetry.py      遥测载荷构造
  common.py         密钥、MQTT 客户端和本机 IP 工具
  telemetry_node.py 只读 ROS 2 遥测节点
  control_node.py   独立 ROS 2 控制节点
test/               协议、状态机、遥测和密钥的离线测试
config/             用户维护的设备号、Broker、令牌文件路径
launch/             两个节点各自独立的 launch 文件
```

## 依赖与构建

在机器人主机上（ROS 2 Humble，已安装 `interface_protocol` 消息包和 `paho-mqtt`）：

```bash
source /opt/ros/humble/setup.bash
source /home/ubuntu/source/engineai_workspace/install/setup.bash   # interface_protocol

# 复制或克隆仓库后，在本仓库的 bridge/ros2_ws 工作区构建
cd /path/to/wondermeet/bridge/ros2_ws
colcon build --packages-select wondermeet_engineai_mqtt
source install/setup.bash
```

若系统 Python 缺少运行依赖，请用机器人上受支持的 Python 环境安装 `paho-mqtt` 与 `pyyaml`，再把该 Python 作为构建/运行环境；不要把密钥写进构建参数。

## 配置与令牌

默认配置在 `config/pm01_telemetry.yaml` 和 `config/pm01_control.yaml`，至少按现场修改：

- `device_number`：必须与平台登记的 PM01 编号完全一致（默认 `PM01-001`）。
- `mqtt_host` / `mqtt_port`：平台 MQTT Broker。
- `token_file`：平台与机器人共用的桥接令牌文件，默认 `~/.config/wondermeet/engineai_bridge_token`，权限必须为 `600`。不要把令牌内容打印到日志或终端。
- `source_ip`（仅遥测）：留空时自动探测本机源 IP；也可以显式填写。

平台 `.env` 使用 `WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN`（优先）或 `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`。机器人侧令牌读取顺序：

1. 配置指定的 `token_file`（存在则使用）；
2. `WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN`；
3. `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`；
4. 默认令牌文件。

修改令牌后需要重启对应节点。

## 运行

遥测只读节点（不改变机器人状态）：

```bash
ros2 launch wondermeet_engineai_mqtt pm01_telemetry.launch.py
# 或指定用户维护的配置
ros2 launch wondermeet_engineai_mqtt pm01_telemetry.launch.py params_file:=/path/to/pm01_telemetry.yaml
```

开机自启（推荐，只装遥测节点）：包放在机器人 `~/wondermeet_engineai_mqtt`，在该目录 `colcon build` 后执行

```bash
sudo bash ~/wondermeet_engineai_mqtt/scripts/install_pm01_telemetry_service.sh
```

安装 `wondermeet-pm01-telemetry` systemd 服务（开机自启、退出后 5 s 自动重启），参数文件默认
`~/.config/wondermeet/pm01_telemetry.yaml`。常用：`systemctl status wondermeet-pm01-telemetry`、
`journalctl -u wondermeet-pm01-telemetry -f`、`sudo systemctl restart wondermeet-pm01-telemetry`。
更新代码后重新 `colcon build` 再 restart 即可。

控制节点开机自启（已实机联调；与遥测服务独立，退出/重启不会发布任何运动状态）：

```bash
sudo bash ~/wondermeet_engineai_mqtt/scripts/install_pm01_control_service.sh
```

安装 `wondermeet-pm01-control` 服务，参数文件默认 `~/.config/wondermeet/pm01_control.yaml`；
临时关闭控制用 `sudo systemctl stop wondermeet-pm01-control`，取消自启再加 `disable`。

手动运行控制节点（**必须先获得明确许可，并完成现场安全确认**）：

```bash
ros2 launch wondermeet_engineai_mqtt pm01_control.launch.py
ros2 launch wondermeet_engineai_mqtt pm01_control.launch.py params_file:=/path/to/pm01_control.yaml
```

平台侧需要已登记该真实 PM01 设备、开启控制，并配置相同令牌；机器人必须已上线并持续上报遥测。首次启动建议只运行遥测节点，先核对平台在线状态、`current_motion_task` 和 `available_transition_motions`。

## 离线测试

纯 Python 测试不需要 ROS 或 MQTT Broker：

```bash
cd bridge/ros2_ws/src/wondermeet_engineai_mqtt
PYTHONPATH=. python3 -m pytest -q test
```

## 首次实机联调前

1. 确认机器已完成官方“硬化/准备”流程，地面清空，急停可随时触发，机器人有防倾倒保护；具体操作按厂商手册执行。
2. 只启动遥测节点，确认平台能收到 `idle` 状态与可用转换列表；此时不要启动控制节点。
3. 核对 `idle`、`lock`、`stand` 对应关系与平台状态键，确认实机状态机的白名单行为。
4. 只有在负责人明确同意后，才启动控制节点，并按“一次只验证一个状态、每次执行前确认机器人姿态、随时可触发实体急停”的方式联调。
5. 不要从 `idle` 直接期望切到 `pd_stand`；按状态机白名单逐步切换（通常需先到 `passive`）。
6. 联调全程保留实体遥控器操作权。控制桥不会禁用或拦截遥控器。
