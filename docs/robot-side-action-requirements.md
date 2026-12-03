# 机器人侧动作接入需求（跳舞1 + 手柄组合键）

> 文档状态：需求稿，待机器人侧确认接口后转实现  
> 适用对象：高擎 Mini Hi / Mini Pi 机器人侧控制桥开发、联调、验收人员  
> 平台侧代码：`backend/app/control/`、`frontend/src/components/RobotControl.vue`  
> 协议总文档：[接管控制通道接口文档](robot-control-channel.md)

## 1. 背景与目标

平台已经具备「接管机器人控制」能力：浏览器通过 HTTP 接管会话，平台再把 `move` / `state` / `stop` 指令发布到 MQTT 控制话题。现有遥测桥只读，控制桥尚未实现。

本期只增加**一个**一次性动作：

| 动作 ID | 显示名 | 触发方式 |
|---|---|---|
| `dance-1` | 跳舞1 | ① 平台控制台「跳舞1」按钮；② 机器人侧手柄 `LT + RT + 十字键上` |

目标：

1. 机器人侧新增独立控制桥，订阅 MQTT 控制话题，执行 `dance-1`。
2. 机器人侧本地订阅手柄话题，识别 `LT + RT + 十字键上` 组合键，调用同一个动作实现。
3. 两条触发路径行为一致、只执行一次、可被 `stop` 抢占，并且不破坏现有只读遥测桥。
4. 明确平台与机器人之间的接口边界、安全要求和验收标准。

## 2. 范围

### 2.1 本期包含

- 高擎机器人 `dance-1` 动作的机器人侧执行接口。
- MQTT `action` 指令的解析、验签、TTL、去重和执行。
- 手柄 `/joy` 组合键的边沿检测、去抖和单次触发。
- 动作与 `stop`、`move`、`state` 的优先级和互斥处理。
- 动作执行日志、失败处理、遥测状态回填（可选但建议）。
- 联调用例和验收清单。

### 2.2 本期不包含

- 不改平台前端布局，不新增动作配置页面。
- 不做速度调节；移动仍使用机器人默认速度。
- 不新增其他动作；动作白名单当前只有 `dance-1`。
- 不把控制逻辑塞进现有只读遥测桥。
- 不替代硬件急停、安全围栏和现场人员监护。
- 不实现平台侧的动作进度回执（v1 无 ACK）。

## 3. 术语

| 术语 | 说明 |
|---|---|
| 控制桥 | 机器人侧新增的 MQTT 控制节点/进程，订阅 `.../control` 并执行指令 |
| 遥测桥 | 现有只读桥，只订阅状态话题、只发布 `.../state` |
| 动作 | 一次性执行的任务，例如 `dance-1`；不是持续运动 |
| 会话 | 平台 `takeover` 产生的控制会话；机器人侧只把 `session_id` 当作不透明字符串 |
| 看门狗 | 800 ms 内没有新的 `move` 就自动停车的本地保护 |
| 边沿触发 | 组合键从「未满足」变为「满足」的瞬间触发一次，按住不重复 |

## 4. 总体链路

```text
平台控制台「跳舞1」按钮
        │ HTTP
        ▼
平台 ControlService ──MQTT control(QoS1)──> 机器人控制桥 ──run_action('dance-1')──> ROS
                                                    ▲
手柄 ──/joy(sensor_msgs/Joy)──本地回调─────────────┘

现有遥测桥 ──只读──> 机器人状态 ──MQTT state──> 平台
```

关键原则：

- 手柄组合键在**机器人侧本地**识别，不经过平台网络链路，避免延迟和重复触发。
- 平台按钮和手柄最终调用**同一个** `run_action('dance-1')`，不要在机器人侧维护两套动作实现。
- 遥测桥保持只读；控制桥独立部署、独立配置、独立日志。

## 5. 平台侧已实现的契约

### 5.1 能力发现

`GET /api/v1/robots/{robot_id}/control` 的 `capabilities` 中会返回：

```json
{
  "supported": true,
  "move": true,
  "rotate": true,
  "states": ["stand", "unlock", "lock", "crouch"],
  "actions": [{"id": "dance-1", "label": "跳舞1"}],
  "stop": true,
  "speed": "default"
}
```

机器人侧不需要实现这个 HTTP 接口，但应理解：平台只允许 `actions[].id` 中出现的动作 ID 下发。

### 5.2 HTTP 指令

平台前端点击「跳舞1」时调用：

```http
POST /api/v1/robots/{robot_id}/control/commands
Content-Type: application/json

{
  "session_id": "vJ8c2...",
  "action": "action",
  "action_id": "dance-1"
}
```

成功响应：

```json
{
  "accepted": true,
  "action": "action",
  "action_id": "dance-1",
  "sequence": 13,
  "expires_at": "2026-11-30T06:00:10.000000+00:00"
}
```

平台侧校验：

- 没有有效接管会话：`409`；
- 动作 ID 不在白名单：`409 该设备不支持此动作`；
- `action` 缺 `action_id`，或带了 `direction` / `state`：`422`；
- 控制未启用：`503`。

### 5.3 MQTT 控制报文

Topic：

```text
wondermeet/robot/<device_number>/control
```

QoS 1，retain false。外层信封与遥测一致：

```json
{
  "payload": "<内层 JSON 字符串>",
  "signature": "<小写 hex HMAC-SHA256(payload)>"
}
```

内层：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8c2...",
    "sequence": 13,
    "action": "action",
    "action_id": "dance-1",
    "issued_at": "2026-11-30T06:00:00.000000+00:00",
    "expires_at": "2026-11-30T06:00:10.000000+00:00"
  }
}
```

字段要求：

| 字段 | 要求 |
|---|---|
| `command.action` | 固定为 `action` |
| `command.action_id` | 固定为 `dance-1`；其他值一律丢弃并记录告警 |
| `command.expires_at` | 动作 TTL 为 **10 秒**；过期不得执行 |
| `command.sequence` | 同一 `session_id` 内递增；重复或回退的序号丢弃 |
| `command.session_id` | 不透明字符串；新会话开始后旧会话的动作丢弃 |

> 动作指令不携带 `direction`、`state`、`speed`。机器人侧不要从其他字段猜测动作参数。

### 5.4 无 ACK

v1 没有动作完成回执。平台只保证「已发布」，不保证「已执行」。机器人侧必须：

- 自己记录动作开始/结束/失败日志；
- 通过遥测状态反映机器人当前状态（可选，但建议）；
- 执行失败时保持静止，不要重试到危险状态。

## 6. 机器人侧需求

### 6.1 控制桥基本要求

- [ ] 新增独立控制桥节点/进程，不复用只读遥测节点。
- [ ] 保持现有遥测桥同时运行；平台靠遥测判断在线，遥测断了控制也会被拒绝。
- [ ] 读取与遥测相同的 token 文件（600 权限，至少 32 字符）。
- [ ] 连接 Broker，订阅 `wondermeet/robot/<device_number>/control`，QoS 1。
- [ ] 对原始 `payload` 字符串做 HMAC-SHA256 验签；先验签，再解析，再执行。
- [ ] 校验 `schema=wondermeet.control.v1`、`brand`、`model`、`device_number`；不匹配直接丢弃。
- [ ] 实现 `move` / `state` / `stop` / `action` 四类指令；本期动作只实现 `dance-1`。
- [ ] 实现 800 ms 运动看门狗、断连停车、退出停车、启动静止。
- [ ] 实现 QoS 1 重复消息、序号、会话切换处理。
- [ ] 把控制结果反映到遥测 `.../state`（建议，便于平台显示）。

### 6.2 动作执行接口

机器人侧必须提供一个统一入口，建议签名：

```python
def run_action(action_id: str) -> ActionResult:
    """执行一次性动作。只接受白名单中的 action_id。"""
```

要求：

1. **白名单**：只接受 `dance-1`；未知 ID 返回「不支持」，记录告警，不调用任何 ROS 接口。
2. **先停车**：执行动作前先输出零线速度/零角速度，确保机器人处于静止。
3. **单次执行**：一次触发只执行一次；正在执行时收到新的动作触发应丢弃（`stop` 除外）。
4. **有界时长**：动作必须有明确结束条件（时长/回调/状态），不能无限阻塞控制回调线程。
5. **失败安全**：ROS 服务不可用、超时、异常时停止动作并保持静止，记录错误。
6. **可抢占**：收到合法 `stop` 时，能安全中止的动作立即中止；不能安全中止的必须在接口表中说明，并保证动作短时、可预期。
7. **不阻塞 MQTT 回调**：动作执行放到独立线程/执行器；MQTT 回调只做解析、校验和投递，避免看门狗失效。

建议伪代码：

```python
def on_control_command(command):
    if command.action != "action":
        return
    if command.action_id != "dance-1":
        log.warning("unknown action: %s", command.action_id)
        return
    if now() > command.expires_at:
        return
    if not session_accepts(command):
        return
    if action_running:
        return
    stop_motion()
    executor.submit(run_dance_1_once)
```

### 6.3 动作 `dance-1` 的语义

平台只定义「跳舞1」这个显示名，**不定义具体动作轨迹**。机器人侧必须回填：

| 项目 | 说明 | 机器人侧填写 |
|---|---|---|
| ROS 接口 | 服务 / Action / 话题 | 待填 |
| 消息类型 | 如 `std_srvs/Trigger`、自定义 Action | 待填 |
| 请求参数 | 动作名、速度、次数等 | 待填 |
| 默认速度 | 使用本机默认值 | 待填 |
| 动作时长 | 预计秒数/是否可变 | 待填 |
| 结束条件 | 完成回调 / 超时 / 状态 | 待填 |
| 是否可中止 | 收到 `stop` 能否安全停止 | 待填 |
| 前置状态 | 是否要求站立/解锁/静止 | 待填 |
| 失败表现 | 超时、服务不可用、状态非法 | 待填 |

约束：

- 动作只在机器人**静止**时开始；如果当前正在移动，先停车再执行。
- 动作执行期间收到 `stop`：立即按安全策略中止并保持静止。
- 动作执行期间收到 `move`：如果动作可安全中止，先中止再执行 `move`；如果不可中止，忽略 `move` 并记录日志。必须明确选择一种，不能静默丢弃。
- 动作执行期间收到 `state`：按 `stop` 优先级处理，先保证安全；状态机是否允许切换由机器人侧决定。
- 动作结束后回到待机状态，不自动恢复之前的运动。

### 6.4 手柄组合键

#### 6.4.1 话题与消息

| 项目 | 要求 |
|---|---|
| 话题 | 默认 `/joy`，实际以机器人本机配置为准 |
| 类型 | ROS1 `sensor_msgs/Joy`；ROS2 `sensor_msgs/msg/Joy` |
| 订阅方式 | 控制桥内订阅；不要修改只读遥测桥 |
| 按键索引 | **必须按现场手柄型号确认，不得照抄示例** |

需要回填的配置：

| 配置 | 说明 | 示例（仅占位） |
|---|---|---|
| `joy_topic` | 手柄话题 | `/joy` |
| `lt_index` | 左扳机在 `axes` 或 `buttons` 中的下标 | 待填 |
| `rt_index` | 右扳机下标 | 待填 |
| `dpad_up_index` | 十字键上下标 | 待填 |
| `pressed_threshold` | 模拟量按下阈值 | 待填 |
| `debounce_ms` | 去抖时间 | 50–100 ms |

#### 6.4.2 触发规则

组合键：`LT` 按下 **且** `RT` 按下 **且** 十字键「上」出现上升沿。

要求：

1. 只有三者在同一时刻满足才触发；单独按 LT、RT 或上不触发。
2. 按住不放只触发一次；必须松开任一键后重新满足才再次触发。
3. 去抖 50–100 ms；如果驱动会连发，必须先做边沿检测再去重。
4. 动作正在执行时，新的组合键触发丢弃；`stop` 不受此限制。
5. 组合键触发与平台按钮触发调用同一个 `run_action('dance-1')`。
6. 手柄动作同样受本地急停、状态机和 800 ms 运动看门狗约束。
7. 如果平台控制未开启，手柄仍可触发本地动作，但必须确保不会与平台会话争抢运动控制；建议只在机器人静止时执行。

建议伪代码：

```python
armed = True

def on_joy(msg):
    global armed
    combo = pressed(msg, LT) and pressed(msg, RT)
    up_edge = combo and rising_edge(msg, DPAD_UP)
    if up_edge and armed:
        armed = False
        trigger_action("dance-1")
    if not (pressed(msg, LT) and pressed(msg, RT) and pressed(msg, DPAD_UP)):
        armed = True
```

### 6.5 优先级与互斥

从高到低：

```text
stop / 硬件急停
  > 当前动作的安全中止
  > 手柄动作触发 / 平台 action
  > move
  > state（按状态机安全策略）
```

要求：

- 同一时刻只允许一个动作执行。
- `stop` 永远最高优先级，任何状态下收到合法 `stop` 都立即停车。
- 平台 `action` 与手柄动作共享同一个执行器/锁，不能并发。
- 动作执行期间的运动指令处理必须明确并记录日志。
- 旧会话的 `action` 在新会话开始后丢弃；旧会话的 `stop` 仍执行。

### 6.6 安全要求

1. 先验签，再解析，再执行；验签失败不得执行任何动作。
2. 校验 `schema`、`brand`、`model`、`device_number`；不匹配直接丢弃。
3. `action` 必须校验 TTL；过期不执行。
4. 800 ms 看门狗只作用于运动通道；动作执行期间没有 `move` 不应被误判为失联，但动作自身必须有超时。
5. 断网、进程退出、异常时停车；重启后保持静止，不恢复上一条指令。
6. 机器人侧只允许一个控制写入者；不要同时让遥测节点、旧遥控器、Web 控制并发写运动接口。
7. 不要把 token 写进日志、异常、MQTT 报文或命令行历史。
8. 生产环境建议 Broker 启用 TLS/账号 ACL：平台只能发布 `.../control`，机器人只能订阅自己的 `.../control`。
9. 平台软件急停不能替代物理急停；现场必须保留硬件急停和人员安全距离。
10. 上线前必须做实机失联测试：拔网线、杀进程、关 Broker，确认机器人在 800 ms 内停住。

### 6.7 日志与可观测性

至少记录：

- 收到动作指令：`session_id`、`sequence`、`action_id`、`expires_at`；
- 动作开始/结束时间、执行结果、失败原因；
- 组合键触发/去抖/丢弃原因；
- 未知动作、过期动作、重复序号、旧会话；
- `stop` 来源（平台/手柄/看门狗/退出）。

禁止记录：

- token、签名原文、完整环境变量；
- 用户隐私数据；
- 不必要的完整 MQTT 报文（可记录字段摘要）。

## 7. 需要机器人侧回填的接口表

> 以下内容不能由平台猜测。请在联调前填写，并作为验收依据。

| 项目 | 机器人侧填写 |
|---|---|
| 动作 `dance-1` 的 ROS 接口 |  |
| 消息/服务类型 |  |
| 请求参数与单位 |  |
| 默认速度/幅度 |  |
| 动作预计时长 |  |
| 完成判定 |  |
| 是否可中止 |  |
| 中止方式 |  |
| 前置状态 |  |
| 动作中收到 `move` 的策略 |  |
| 动作中收到 `state` 的策略 |  |
| 失败/超时行为 |  |
| 手柄话题 |  |
| 手柄消息类型 |  |
| LT 的字段与下标 |  |
| RT 的字段与下标 |  |
| 十字键上的字段与下标 |  |
| 按下阈值 |  |
| 去抖时间 |  |
| 是否支持手柄与平台同时在线 |  |
| 遥测反映字段 |  |

## 8. 联调步骤

### 8.1 平台侧准备

1. `.env` 设置 `WONDERMEET_CONTROL_ENABLED=1`；
2. 重启平台：`.\stop.ps1` 后 `.\start.ps1 -Mqtt`；
3. 确认 `GET /api/v1/robots/{id}/control` 的 `channel_connected=true`、`online=true`；
4. 进入控制台，确认出现「跳舞1」动作卡片。

### 8.2 观察 MQTT

```bash
mosquitto_sub -h <broker> -p 1883 -t 'wondermeet/robot/+/control' -v
```

点击「跳舞1」后应看到一条 `action` 报文，`action_id=dance-1`，`expires_at` 比 `issued_at` 晚 10 秒。

### 8.3 机器人侧验证

1. 启动控制桥，确认已订阅 `.../control`；
2. 点击平台按钮，确认只执行一次；
3. 按住手柄 `LT + RT + 十字键上`，确认只触发一次；松开后重新按组合键可再次触发；
4. 动作执行中发送 `stop`，确认立即停车；
5. 断网/杀进程/关 Broker，确认 800 ms 内停车；
6. 重复投递同一条 MQTT 消息，确认不会执行两次；
7. 发送过期动作、未知动作、旧会话动作，确认被丢弃并记录日志。

## 9. 验收用例

| 编号 | 场景 | 预期 |
|---|---|---|
| A-01 | 平台点击「跳舞1」 | 只执行一次，动作结束后静止 |
| A-02 | 手柄 `LT+RT+上` | 只执行一次 |
| A-03 | 单独按 LT / RT / 上 | 不触发 |
| A-04 | 按住组合键不放 | 不重复触发 |
| A-05 | 松开后重新按组合键 | 再次触发一次 |
| A-06 | 动作执行中按 `stop` | 立即停车/安全中止 |
| A-07 | 动作执行中收到 `move` | 按回填策略执行，行为可预期 |
| A-08 | 动作执行中再次触发动作 | 丢弃，不并发 |
| A-09 | 未知 `action_id` | 丢弃并记录告警 |
| A-10 | 过期动作 | 丢弃，不执行 |
| A-11 | 重复 `sequence` | 丢弃，不重复执行 |
| A-12 | 旧会话动作 | 丢弃 |
| A-13 | 验签失败 | 丢弃，不执行 |
| A-14 | Broker 断连 | 800 ms 内停车 |
| A-15 | 进程被杀/异常退出 | 停车；重启后静止 |
| A-16 | `lock` / `crouch` 状态触发动作 | 按状态机拒绝并记录 |
| A-17 | 平台按钮与手柄同时触发 | 只执行一个，另一个丢弃 |
| A-18 | 日志检查 | 不含 token/签名 |
| A-19 | 实机急停 | 硬件急停优先，软件不可绕过 |
| A-20 | 遥测在线 | 动作后状态可被平台观察 |

## 10. 交付物

机器人侧需要交付：

- [ ] 独立控制桥代码（ROS1；如后续支持 ROS2 另建）。
- [ ] `dance-1` 的 ROS 接口封装与错误处理。
- [ ] `/joy` 组合键检测模块与配置项。
- [ ] 配置样例（设备编号、Broker、token 路径、手柄下标）。
- [ ] 单元测试/集成测试或联调脚本。
- [ ] 第 7 节接口表已填写。
- [ ] 第 9 节验收用例执行记录。
- [ ] 部署说明（systemd/launch 文件、日志位置、重启方式）。

## 11. 待确认问题

1. `dance-1` 的实际 ROS 接口是什么？服务、Action 还是话题？
2. 动作是否可安全中止？收到 `stop` 时是立即停止还是等当前帧结束？
3. 动作执行期间收到 `move` 的期望行为是什么？
4. 动作是否要求先 `unlock` / `stand`？`lock` / `crouch` 状态下是否直接拒绝？
5. 手柄型号是什么？`LT`、`RT`、十字键上在 `axes` / `buttons` 中的实际下标和取值。
6. 手柄动作是否允许在平台未接管时触发？如果允许，如何避免与平台会话争抢？
7. 动作完成后是否需要通过遥测字段反映「正在跳舞/已完成/失败」？
8. 是否需要限制动作频率（例如最小间隔）？

## 12. 参考

- [接管控制通道接口文档](robot-control-channel.md)
- `backend/app/control/capabilities.py`：动作白名单 `dance-1`
- `backend/app/control/models.py`：`action` / `action_id` 校验
- `backend/app/control/service.py`：动作发布、TTL、白名单
- `frontend/src/components/RobotControl.vue`：动作按钮与 `sendAction`
- `bridge/ros1_ws/scripts/robot_mqtt_bridge.py`：现有只读遥测桥（不要改造成控制桥）
