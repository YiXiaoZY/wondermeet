# 众擎 PM01 接入说明（三状态）

状态：平台侧、前端与机器人侧桥接代码已完成并通过离线测试；**尚未在真实 PM01 上联调，也未部署到机器人**。在获得机器人负责人明确同意前，不得启动控制节点或发布状态指令。

## 1. 范围与状态映射

PM01 首期只接入实体遥控器的三个状态键，不接入移动、动作、群控和定时任务。平台状态与 ROS 2 状态的对应关系：

| 实体遥控器 | 平台状态键 | ROS 2 `target_motion_name` | 界面名称 | 语义 |
|---|---|---|---|---|
| `LB+Start` | `idle` | `idle` | 零力矩 | 关节去使能，机器人可能失去支撑 |
| `LB+RB` | `lock` | `passive` | 阻尼 | 阻尼/全局软急停，机器人可能倒下 |
| `LB+A` | `stand` | `pd_stand` | 预备站立 | 预备站立（用户图中称“四肢硬化”），受状态机白名单约束 |

映射依据：用户现场确认（`LB+RB` 为阻尼、`LB+Start` 为零力矩、`LB+A` 为预备站立）；实体机器人 `/motion/motion_state` 只读观测；以及厂商 Native SDK 的 PM01 遥控器配置（其按键映射同样为 `LB+Start→idle`、`LB+RB→passive`、`LB+A→pd_stand`）。接线前仍应以实机固件的 `MotionState` 与 `available_transition_motions` 为准。

## 2. 平台行为

- `backend/app/brands/engineai.py` 的 PM01 型号族复用 `wondermeet.engineai.v1`；ZQ 的既有行为保持不变。
- `backend/app/control/capabilities.py` 中 PM01 仅暴露 `idle`、`lock`、`stand`，禁用 `move`、`rotate`、动作，且不加入群控。
- 前端 PM01 只显示三个状态键，不显示移动卡片和定时任务入口。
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
- `state` 的机器人侧有效期不超过 30 秒，并额外受平台报文 `expires_at` 限制。
- `stop` 映射为 `passive`，始终优先处理，不要求会话、序号或未过期的 `expires_at`；同一会话的 `stop` 会推进序号，防止旧指令在之后被重复执行。
- 执行后不会自动恢复、不会自动重试其他状态。
- MQTT 断线、节点退出、平台释放接管、租约到期、定时任务结束均**不会**自动切到阻尼；需要人工用遥控器或控制台显式急停处理。
- 没有移动能力，因此没有 `move` 看门狗；也没有动作能力。

### 密钥

- 平台 `.env`：`WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN`（优先）或 `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`。
- 机器人令牌文件：`~/.config/wondermeet/engineai_bridge_token`，权限 `600`。
- 控制与遥测共用桥接令牌，但使用独立 MQTT 客户端、独立话题；令牌内容不写入代码、配置、日志或 MQTT 报文。

## 4. 构建、部署与运行

以下操作尚未在真实机器人上执行。实际部署前需由负责人确认路径、设备号和 Broker，并遵守机器人上既有服务的约定。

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

参数说明、令牌读取顺序和离线测试命令见 [桥包 README](../bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md)。

## 5. 上线前确认与验收

1. **不动作阶段**：完成离线测试（后端 pytest、前端构建、桥包 pytest）；在机器人上只启动遥测节点，核对平台显示 online、`current_motion_task=idle`、`available_transition_motions=[passive]`。此阶段不应启动控制节点。
2. **现场安全确认**：确认“硬化/准备”流程、机器人姿态、支撑/防倾倒措施、人员距离、实体急停可用；确认实体遥控器始终可接管。具体流程以厂商手册为准，不把自动化脚本当作安全措施。
3. **显式确认后**：经负责人同意后启动控制节点；一次只验证一个状态，先核对界面与实际 `current_motion_task` 一致。由于 `idle` 通常只允许转到 `passive`，不要期望直接从 `idle` 到 `pd_stand`。
4. **停止语义**：控制台显式急停会发送 `stop→passive`（阻尼），物理急停仍是最终保护；不要在站立时用关闭页面、断网或结束定时任务的方式期望机器人自动切阻尼——本设计故意不自动发送，避免突然失控跌倒。
5. **完成标准**：控制台三个状态键与实机状态按白名单一致；遥测在线、签名校验通过；非法/重复/过期指令被拒绝；`stop` 在任意会话状态都优先，且不被自动触发。

## 6. 已知限制

- 仅支持三状态；无移动、动作、群控和定时任务。
- 没有执行 ACK，平台以遥测状态为准；状态刚切换时界面可能短暂滞后于机器人实际状态，不能在切换过程中重复点击多个目标。
- 映射来自官方 Native SDK 参考配置与用户确认，尚未在本机固件上实测；接线前必须在获准的实机联调中验证。
- 机器人桥、平台和 MQTT Broker 之间的网络延迟、QoS 1 重投递等仍需要现场验证；桥端按会话/序号去重。
- 当前仓库的通用控制文档和验收用例仍以 Hightorque/Booster 为主，PM01 的差异以本文及 [桥包 README](../bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md) 为准。
