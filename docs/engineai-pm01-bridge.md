# 众擎 PM01 接入说明（状态切换）

状态：2026-12-15 已在真实 PM01（设备号 `PM01-001`）上完成联调，`idle`/`lock`/`stand` 三态均可从 web 控制台正常切换；同日新增 LB+X/Y/↓ 三个步态状态（待现场验证）。机器人上包位于 `~/wondermeet_engineai_mqtt`，遥测与控制分别以 `wondermeet-pm01-telemetry`、`wondermeet-pm01-control` 两个 systemd 服务开机自启。

## 1. 范围与状态映射

PM01 只接入实体遥控器的状态组合键，不接入移动、动作、群控和定时任务。平台状态与 ROS 2 状态的对应关系：

| 实体遥控器 | 平台状态键 | ROS 2 `target_motion_name` | 界面名称 | 语义 |
|---|---|---|---|---|
| `LB+Start` | `idle` | `idle` | 零力矩 | 关节去使能，机器人可能失去支撑 |
| `LB+RB` | `lock` | `passive` | 阻尼 | 阻尼/全局软急停，机器人可能倒下 |
| `LB+A` | `stand` | `pd_stand` | 预备站立 | 预备站立（用户图中称“四肢硬化”），受状态机白名单约束 |
| `LB+X` | `amp` | `rl_amp` | 机械步态 | 机械步态行走；平台不开放移动，只原地保持 |
| `LB+Y` | `terrain` | `rl_terrain` | 地形行走 | 行走模式（全地形）；平台不开放移动，只原地保持 |
| `LB+↓` | `balance` | `lower_body_balance` | 下肢平衡 | 下肢平衡步态 |

映射依据：用户现场确认（`LB+RB` 为阻尼、`LB+Start` 为零力矩、`LB+A` 为预备站立、`LB+X` 为机械步态、`LB+Y` 为全地形行走、`LB+↓` 为下肢平衡）；步态的原厂名称取自机器人自带 dashboard 的运动状态表；实体机器人 `/motion/motion_state` 只读观测；以及厂商 Native SDK 的 PM01 遥控器配置（其按键映射同样为 `LB+Start→idle`、`LB+RB→passive`、`LB+A→pd_stand`）。接线前仍应以实机固件的 `MotionState` 与 `available_transition_motions` 为准。

## 2. 平台行为

- `backend/app/brands/engineai.py` 的 PM01 型号族复用 `wondermeet.engineai.v1`；ZQ 的既有行为保持不变。
- `backend/app/control/capabilities.py` 中 PM01 仅暴露上表六个状态，禁用 `move`、`rotate`、动作，且不加入群控。
- 前端 PM01 只显示上表的状态键，不显示移动卡片和定时任务入口。
- `backend/app/control/service.py`：
  - `state` 指令经白名单校验后发布到独立控制话题；
  - `stop` 仅由显式急停触发，映射为机器人侧 `passive`；
  - `release`、租约到期清理等不会自动替 PM01 发送 `stop`；
  - 控制状态中附带 `current_motion_task` 与 `available_transition_motions`，控制台按真实状态机白名单判断按钮是否可用。
- 定时任务：`backend/app/schedules/service.py` 在任务结束、失败、手动停止时对普通品牌补发 `stop`，但 PM01 只释放租约，不自动发送 `stop`。

该行为是对通用控制协议的明确例外，通用规则见 [接管控制通道接口文档](robot-control-channel.md)，差异以本文为准。

## 3. 机器人侧桥接包

新包位于 `bridge/ros2_ws/src/wondermeet_engineai_mqtt/`（Python / `ament_python`），由两个独立进程组成：

```text
/platform MQTT
  wondermeet/robot/<device_number>/control
              │
              ▼
pm01_control_node ──(验签/会话/序号/TTL/白名单)──► /motion/set_motion_state
                                                        │
                                                        ▼
                                           locomotion_interface_node
                                                        │
                                                        ▼
                                              /motion/motion_state

pm01_telemetry_node ◄── 只读 /motion/motion_state
              │
              ▼
  wondermeet/robot/<device_number>/state（签名遥测，1 Hz）
```

### 遥测节点（只读）

- 只订阅 `/motion/motion_state`，不发布任何 ROS 话题。
- 以 1 Hz 发布签名遥测，`schema=wondermeet.engineai.v1`、`brand=engineai`、`model=PM01`。
- `state` 携带 `observed_at`、`operating_state`、`current_motion_task`、`available_transition_motions`、`health_status`、`diagnostic_scope`；可选择携带顶层 `source_ip`。
- 连续 2 秒没有收到新状态时停止发布遥测，避免发布过期状态；重新收到后恢复。

### 控制节点（独立）

- 只订阅平台 `.../control` 话题；只接受 `state` 与 `stop`，拒绝 `move`、`action` 以及未知字段组合。
- 校验顺序：HMAC-SHA256 原始载荷签名 → schema → 品牌/型号/设备号 → 会话/序号/过期时间 → 目标状态是否在当前帧或 `available_transition_motions` 中。
- `state` 的有效期从机器人**收到指令**时开始计，取 `expires_at - issued_at` 与 30 秒中的较小值；`issued_at` 与本机时钟相差超过 900 秒直接拒收。这样 PM01 开机被 `system_monitor` 按运动板对时（时钟约快 7 分钟）时指令仍可用。
- `stop` 映射为 `passive`，始终优先处理，不要求会话、序号或未过期的 `expires_at`；同一会话的 `stop` 会推进序号，防止旧指令在之后被重复执行。
- 执行后不会自动恢复、不会自动重试其他状态。
- MQTT 断线、节点退出、平台释放接管、租约到期、定时任务结束均**不会**自动切到阻尼；需要人工用遥控器或控制台显式急停处理。
- 没有移动能力，因此没有 `move` 看门狗；也没有动作能力。

### 密钥

- 平台 `.env`：`WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN`（优先）或 `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`。
- 机器人令牌文件：`~/.config/wondermeet/engineai_bridge_token`，权限 `600`。
- 控制与遥测共用桥接令牌，但使用独立 MQTT 客户端、独立话题；令牌内容不写入代码、配置、日志或 MQTT 报文。

## 4. 构建、部署与运行

机器人上只放桥接包本身（`~/wondermeet_engineai_mqtt`，在该目录内 `colcon build`），不放平台源码。设备号、Broker 写在用户维护的 `~/.config/wondermeet/pm01_telemetry.yaml`、`pm01_control.yaml`，改动前先确认。

```bash
source /opt/ros/humble/setup.bash
source /home/ubuntu/source/engineai_workspace/install/setup.bash

# 在仓库的 bridge/ros2_ws 下构建
colcon build --packages-select wondermeet_engineai_mqtt
source install/setup.bash
```

首次只启动遥测节点（只读，不改变运动状态）：

```bash
ros2 launch wondermeet_engineai_mqtt pm01_telemetry.launch.py
```

控制节点只有在负责人明确同意、现场具备防倾倒保护和急停措施后才可启动：

```bash
ros2 launch wondermeet_engineai_mqtt pm01_control.launch.py
```

开机自启（实机已安装）：

```bash
sudo bash ~/wondermeet_engineai_mqtt/scripts/install_pm01_telemetry_service.sh
sudo bash ~/wondermeet_engineai_mqtt/scripts/install_pm01_control_service.sh
systemctl status wondermeet-pm01-telemetry wondermeet-pm01-control
journalctl -u wondermeet-pm01-control -f
```

两个服务互相独立，异常退出 5 s 后自动重启。控制服务停止、重启或断线都不会发布任何运动状态；
需要临时关闭控制时 `sudo systemctl stop wondermeet-pm01-control`（`disable` 取消自启），遥测不受影响。

参数说明、令牌读取顺序和离线测试命令见 [桥包 README](../bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md)。

## 5. 上线前确认与验收

1. **不动作阶段**：完成离线测试（后端 pytest、前端构建、桥包 pytest）；在机器人上只启动遥测节点，核对平台显示 online、`current_motion_task=idle`、`available_transition_motions=[passive]`。此阶段不应启动控制节点。
2. **现场安全确认**：确认“硬化/准备”流程、机器人姿态、支撑/防倾倒措施、人员距离、实体急停可用；确认实体遥控器始终可接管。具体流程以厂商手册为准，不把自动化脚本当作安全措施。
3. **显式确认后**：经负责人同意后启动控制节点；一次只验证一个状态，先核对界面与实际 `current_motion_task` 一致。由于 `idle` 通常只允许转到 `passive`，不要期望直接从 `idle` 到 `pd_stand`。
4. **停止语义**：控制台显式急停会发送 `stop→passive`（阻尼），物理急停仍是最终保护；不要在站立时用关闭页面、断网或结束定时任务的方式期望机器人自动切阻尼——本设计故意不自动发送，避免突然失控跌倒。
5. **完成标准**：控制台三个状态键与实机状态按白名单一致；遥测在线、签名校验通过；非法/重复/过期指令被拒绝；`stop` 在任意会话状态都优先，且不被自动触发。

## 6. 已知限制

- 仅支持状态切换；无移动、动作、群控和定时任务。
- 没有执行 ACK，平台以遥测状态为准；状态刚切换时界面可能短暂滞后于机器人实际状态，不能在切换过程中重复点击多个目标。
- `idle/lock/stand` 映射已在本机固件上实测通过（2026-12-15）；三个步态待现场验证。其他转换（如 `joint_bridge`、`pd_sitground`、舞蹈、拳击）未登记，平台不会下发。
- 机器人桥、平台和 MQTT Broker 之间的网络延迟、QoS 1 重投递等仍需要现场验证；桥端按会话/序号去重。
- 当前仓库的通用控制文档和验收用例仍以 Hightorque/Booster 为主，PM01 的差异以本文及 [桥包 README](../bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md) 为准。
