# WonderMeet 机器人接管控制通道接口文档

版本：`wondermeet.control.v1`  
适用品牌：高擎 `hightorque`（Mini Hi / Mini Pi，首期）  
文档面向：机器人侧控制桥开发、联调、验收人员

> **适用范围说明**：本文第 0–10 节的一般规则（`stop` 优先级、TTL、状态切换前先 `stop`、释放/断线停止等）适用于高擎、Booster K1 等具备移动能力的控制适配器。众擎 PM01 仅支持三个状态，且明确取消了“释放/租约到期/断线/定时任务结束时自动发 stop”的要求；其映射与例外规则见 [众擎 PM01 接入说明](engineai-pm01-bridge.md)。两者不一致时，PM01 以该接入说明为准。

---

## 0. 结论先行

1. **机器人侧不需要开放 HTTP 端口，也不需要调用平台 HTTP API。** 机器人侧唯一要开通的是 **MQTT 控制通道**：能连上 Broker，并订阅自己设备号对应的 `.../control` 话题。
2. 平台前端 → 平台后端的 HTTP 接口已经实现；平台后端 → 机器人的控制指令走 MQTT，使用与遥测相同的 HMAC-SHA256 信封，但走**独立话题、独立客户端**。
3. 现有遥测桥（`bridge/ros1_ws`）必须保持只读。控制逻辑要放在**新的独立节点/进程**里，不要塞进遥测节点。
4. 平台默认关闭控制（`WONDERMEET_CONTROL_ENABLED=0`）。联调前在平台 `.env` 设置 `WONDERMEET_CONTROL_ENABLED=1` 并重启后端。
5. 控制通道是**单向**的：平台发指令，机器人执行；v1 没有 ACK 话题。机器人通过原有遥测 `.../state` 反映状态，平台界面以遥测为准。
6. 平台的「急停」是**软件停车指令**，不等同于硬件急停。机器人侧必须保留物理急停/安全链路。

---

## 1. 数据流

```text
浏览器（WASD/QE/状态键）
        │ HTTP /api/v1/robots/{id}/control/...
        ▼
平台后端 ControlService
        │ MQTT QoS 1, topic: wondermeet/robot/<device_number>/control
        │ 外层 {payload, signature}，HMAC-SHA256
        ▼
机器人侧控制桥（新增，独立于遥测桥）
        │ 验签、校验、TTL、看门狗、动作映射
        ▼
机器人 ROS / 厂商接口（运动、站立、解锁、锁定、蹲下）

机器人遥测桥（现有，只读）
        │ MQTT: wondermeet/robot/<device_number>/state
        ▼
平台后端 → 设备详情/控制台状态显示
```

---

## 2. 平台侧 HTTP 接口（平台内部使用）

> 这一节是平台前端/运维调试用的接口。机器人侧不需要实现或调用它，了解即可。

### 2.1 基础信息

- Base URL：`http://<平台地址>:8000/api/v1`
- 数据格式：`application/json`
- 当前 HTTP 接口**没有登录鉴权**，只应部署在可信内网；不要直接暴露到公网。
- `robot_id` 是平台数据库里的设备 UUID，不是设备编号；设备编号在 `number` 字段。
- 只有满足以下条件的设备才能接管：
  - 真实设备（`source=real`），演示设备不支持；
  - 品牌/型号已登记控制适配器（首期只有 `hightorque`）；
  - 设备当前 `connection_status=online`；
  - 平台控制开关已打开，MQTT 控制发布端已连接。

### 2.2 查询控制状态

```http
GET /api/v1/robots/{robot_id}/control
```

响应示例：

```json
{
  "robot_id": "c3f0b0e2-...",
  "supported": true,
  "configured": true,
  "enabled": true,
  "channel_connected": true,
  "online": true,
  "reason": null,
  "capabilities": {
    "supported": true,
    "move": true,
    "rotate": true,
    "states": ["stand", "unlock", "lock", "crouch"],
    "actions": [{"id": "dance-1", "label": "跳舞1"}],
    "stop": true,
    "speed": "default"
  },
  "session": null
}
```

> 动作白名单按型号收窄：Mini Pi 镜像里没有 `~/action_library` 与 `~/audio`，机器人控制桥只接受
> `move / state / stop`，因此它的 `capabilities.actions` 是空数组，控制台不渲染动作按钮；
> Mini Hi / Mini Hi_Plus 仍返回 `dance-1`。群控 `GET /control/group` 里
> `models[].actions` 同理，前端按当前选中的型号渲染动作按钮。

字段说明：

| 字段 | 含义 |
|---|---|
| `supported` | 该品牌/型号是否有控制适配器 |
| `configured` | 平台是否打开 `WONDERMEET_CONTROL_ENABLED` |
| `enabled` | 控制通道是否真正可用（已配置 + 发布端存在 + MQTT 已连接） |
| `channel_connected` | 控制 MQTT 客户端是否已连接 Broker |
| `online` | 机器人遥测是否在线（5 秒内有状态；5–15 秒为 `stale`，不算在线） |
| `reason` | 不能接管时的中文原因，可展示给操作员 |
| `capabilities` | 能力协商结果 |
| `session` | 当前会话；没有则为 `null` |

注意：`session` 只包含 `operator`、`expires_at`、`remaining_seconds`，**不包含 `session_id`**。`session_id` 只在接管响应里返回一次。

### 2.3 接管

```http
POST /api/v1/robots/{robot_id}/control/takeover
Content-Type: application/json

{"operator": "张工"}
```

`operator` 可省略，最长 32 字符，缺省为「本机操作员」。

响应：

```json
{
  "session_id": "vJ8...32字符...",
  "robot_id": "c3f0b0e2-...",
  "operator": "张工",
  "lease_seconds": 15,
  "expires_at": "2026-11-30T06:00:15+00:00",
  "remaining_seconds": 15,
  "capabilities": {
    "supported": true,
    "move": true,
    "rotate": true,
    "states": ["stand", "unlock", "lock", "crouch"],
    "actions": [{"id": "dance-1", "label": "跳舞1"}],
    "stop": true,
    "speed": "default"
  }
}
```

规则：

- 同一台机器人同时只允许一个会话；第二个接管返回 `409`。
- 接管要求设备在线、真实、品牌支持、通道可用。
- 会话默认 15 秒租约；每次心跳或成功指令都会把租约续到「当前时间 + 15 秒」。
- 租约过期后平台会自动清掉会话，并尽力补发一条 `stop`；但机器人侧不能依赖这条补发，必须有自己的 800 ms 看门狗。

### 2.4 心跳

```http
POST /api/v1/robots/{robot_id}/control/heartbeat
Content-Type: application/json

{"session_id": "vJ8..."}
```

响应与接管响应类似，但不含 `capabilities`：

```json
{
  "session_id": "vJ8...",
  "robot_id": "c3f0b0e2-...",
  "operator": "张工",
  "lease_seconds": 15,
  "expires_at": "2026-11-30T06:00:30+00:00",
  "remaining_seconds": 15
}
```

前端每 5 秒发一次心跳。会话过期后再发心跳返回 `409`，需要重新接管。

### 2.5 指令

```http
POST /api/v1/robots/{robot_id}/control/commands
Content-Type: application/json
```

移动：

```json
{
  "session_id": "vJ8...",
  "action": "move",
  "direction": "forward",
  "speed": "default"
}
```

状态：

```json
{
  "session_id": "vJ8...",
  "action": "state",
  "state": "stand"
}
```

停止：

```json
{
  "session_id": "vJ8...",
  "action": "stop"
}
```

一次性动作：

```json
{
  "session_id": "vJ8...",
  "action": "action",
  "action_id": "dance-1"
}
```

字段约束：

| 字段 | 取值 |
|---|---|
| `action` | `move` / `state` / `stop` / `action` |
| `direction` | `forward` / `backward` / `left` / `right` / `turn_left` / `turn_right` |
| `state` | `stand` / `unlock` / `lock` / `crouch` |
| `action_id` | 平台能力列表 `capabilities.actions[].id` 中的值，当前为 `dance-1` |
| `speed` | 固定 `default`；平台不做调速 |

- `move` 必须带 `direction`，不能带 `state` / `action_id`。
- `state` 必须带 `state`，不能带 `direction` / `action_id`。
- `stop` 不接受 `direction`、`state` 或 `action_id`。
- `action` 必须带 `action_id`，不能带 `direction` / `state`；不在能力白名单返回 `409`。
- 字段不合法返回 `422`（FastAPI 参数校验）。
- 成功响应：

```json
{
  "accepted": true,
  "action": "move",
  "sequence": 12,
  "expires_at": "2026-11-30T06:00:00.800000+00:00"
}
```

动作指令的成功响应会多一个 `action_id`：

```json
{
  "accepted": true,
  "action": "action",
  "action_id": "dance-1",
  "sequence": 13,
  "expires_at": "2026-11-30T06:00:10.000000+00:00"
}
```

`action_id` 只能来自 `GET /control` 返回的 `capabilities.actions`；平台不把任意字符串转发给机器人。

前端按住 WASD/QE 时约每 300 ms 发一条 `move`；松开/指针离开/页面隐藏时发 `stop`。

群控面板复用同一套控制报文，但**不建立租约**：

- 开放品牌：`backend/app/control/capabilities.py` 的 `GROUP_BRANDS` 显式登记，目前是高擎 Mini Hi/Pi 与 Booster K1；`GET /control/group?brand=<brand>` 返回 `enabled/states/state_labels/actions/moves/models`，未登记品牌返回 `enabled=false` 且 `reason` 为「该品牌暂不支持群控」，`POST /control/group/commands` 一律 409。
- K1 的 `states` 是 `lock/stand/unlock/soccer/lion`，`state_labels` 为阻尼 / 准备 / 行走 / 足球 / 舞狮模式；`actions` 与单机控制台同一份白名单（含 `mode`/`group` 字段，舞狮四步 `group=lion`）。
- 左转/右转：`POST /api/v1/control/group/commands`，`command` 为 `{"type":"move","direction":"turn_left"|"turn_right"}`；前端按住约每 300 ms 发一次，TTL 0.8 s。
- 松开/离开：`command` 为 `{"type":"stop"}`，TTL 5 s。
- 群控的 `session_id` 以 `group-` 开头，每台机器人 `sequence` 从 1 开始；HTTP 结果只表示平台已发布，不代表机器人已执行。
- Booster K1 的每次群控请求会为这一批所有机器人写入**同一个** `command.execute_at`（UTC ISO 8601，平台时间 + `group_execute_lead_seconds`，默认 0.8 s，可用环境变量 `WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS` 在 0.05–3.0 s 内调整），`expires_at` 以 `execute_at` 为起点加 TTL；`POST /control/group/commands` 的响应顶层也返回 `execute_at`。K1 控制桥到点才执行。高擎群控桥不在本仓库且未实现定时执行，平台对它的群控报文、TTL 和立即执行行为保持不变。
- 群控转向不需要二次确认；状态和一次性动作仍由前端二次确认。
- 群控左转/右转的机器人侧施工方案、接口回填表和验收用例见 [2026-12-04 群控转向方案](2026-12-04.md)。

键盘与方向的对应关系（平台前端固定）：

| 按键 | `direction` |
|---|---|
| `W` | `forward` |
| `S` | `backward` |
| `A` | `left` |
| `D` | `right` |
| `Q` | `turn_left` |
| `E` | `turn_right` |

所有 `action`、`direction`、`state` 取值均为**小写**，区分大小写。

### 2.6 停止 / 急停

```http
POST /api/v1/robots/{robot_id}/control/stop
Content-Type: application/json

{"session_id": "vJ8..."}
```

- `session_id` 可以省略；省略时按「紧急停车」处理，平台仍会发布 `stop`，`session_id` 使用 `emergency-stop`，`sequence` 为 `0`。
- `stop` **不结束会话**，只停车；要结束接管请调用 `release`。
- 机器人侧必须最高优先级处理 `stop`，且 `stop` 应幂等。

### 2.7 释放

```http
POST /api/v1/robots/{robot_id}/control/release
Content-Type: application/json

{"session_id": "vJ8..."}
```

- 成功返回 `204 No Content`。
- 平台先清除会话，再尽力发布一条 `stop`。即使这条 `stop` 发送失败，平台也会释放会话；机器人仍会因最后一条 `move` 的 TTL 到期而停车。
- 页面关闭时前端会尽力发送 `stop` + `release`；切后台/页面隐藏时发送 `stop`；租约过期时平台清会话并尽力补发 `stop`。这些都不能替代机器人侧的 800 ms 看门狗。

### 2.8 HTTP 错误码

| 状态码 | 场景 |
|---|---|
| `404` | 设备不存在 |
| `409` | 设备不支持控制 / 演示设备 / 机器人离线 / 已被他人接管 / 会话过期或不存在 / 指令与能力不匹配 |
| `422` | 请求字段缺失或取值不合法 |
| `502` | MQTT 发布失败（Broker 断连等） |
| `503` | 控制未启用，或控制发布端未就绪/未连接 |

---

## 3. MQTT 控制通道（机器人侧真正要实现的）

### 3.1 连接与话题

- Broker：与遥测使用同一个 Broker，地址/端口以平台 `.env` 的 `WONDERMEET_MQTT_HOST` / `WONDERMEET_MQTT_PORT` 为准（默认 `1883`）。
- 话题前缀：默认 `wondermeet/robot`，可用 `WONDERMEET_MQTT_TOPIC_PREFIX` 修改；机器人侧必须与平台一致。
- 控制话题：

```text
wondermeet/robot/<device_number>/control
```

例如设备编号 `HQ-001`：

```text
wondermeet/robot/HQ-001/control
```

- QoS：`1`（至少一次，可能重复）。
- Retain：`false`；新订阅者不会收到历史指令。
- 机器人侧只订阅**自己设备号**的控制话题，不要使用 `#` 通配符。
- 机器人侧**不要**向该话题发布任何消息；v1 没有 ACK/回报话题。
- `device_number` 必须与平台登记的设备编号一致，大小写敏感；建议机器人配置和平台登记使用同一个值。
- **控制通道不能替代遥测桥**：平台在接管和每条指令前都会检查遥测是否在线（5 秒内有 `.../state`）。遥测断了，控制指令会被拒绝，所以两个桥要同时运行。

### 3.2 外层信封与验签

MQTT 消息体是一个 JSON 对象，`payload` 是**字符串**，不是对象：

```json
{
  "payload": "<内层 JSON 的原始字符串>",
  "signature": "<小写十六进制 HMAC-SHA256>"
}
```

验签规则：

- 算法：`HMAC-SHA256`
- 密钥：与遥测相同的机器人 token（高擎为 `WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN`，或平台端实际生效的型号级 token）
- 被签名内容：`payload` 字段的**原始 UTF-8 字节**，不要先 `json.loads` 再 `json.dumps`
- 输出：小写十六进制
- 比较：使用常量时间比较（如 Python `hmac.compare_digest`）

Python 示例：

```python
import hashlib
import hmac
import json

raw = message_bytes.decode("utf-8")
envelope = json.loads(raw)
payload = envelope["payload"]
signature = envelope["signature"]

expected = hmac.new(
    token.encode("utf-8"),
    payload.encode("utf-8"),
    hashlib.sha256,
).hexdigest()

if not hmac.compare_digest(expected, signature):
    return  # 验签失败，直接丢弃并记录告警（不要打印 token）
```

验签通过后再解析 `json.loads(payload)`。如果先重新序列化再验签，字段顺序、空格、Unicode 转义都会变，签名必然失败。

### 3.3 内层报文

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8...",
    "sequence": 12,
    "action": "move",
    "issued_at": "2026-11-30T06:00:00.000000+00:00",
    "expires_at": "2026-11-30T06:00:00.800000+00:00",
    "direction": "forward",
    "speed": "default"
  }
}
```

字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | string | 固定 `wondermeet.control.v1`；未知版本直接丢弃 |
| `brand` | string | `hightorque` |
| `model` | string | 平台登记的型号，如 `Mini Hi`；建议按型号族接受，不要依赖过期别名 |
| `device_number` | string | 平台登记的设备编号，必须与机器人本机编号一致 |
| `command.session_id` | string | 平台会话 ID，8–64 字符；`stop` 可能是 `emergency-stop` |
| `command.sequence` | integer | 同一会话内递增；`emergency-stop` 为 0 |
| `command.action` | string | `move` / `state` / `stop` / `action` |
| `command.issued_at` | string | 平台签发时间，UTC，ISO 8601 |
| `command.expires_at` | string | 平台计算的过期时间，UTC |
| `command.execute_at` | string? | 可选，平台下发的统一执行时间，UTC，ISO 8601；目前仅 Booster K1 群控必带，单机和其他品牌群控不带；缺省表示收到立即执行 |
| `command.direction` | string? | 仅 `move`：六个方向之一 |
| `command.state` | string? | 仅 `state`：四个状态之一 |
| `command.action_id` | string? | 仅 `action`：能力白名单里的动作 ID，当前为 `dance-1` |
| `command.speed` | string? | 仅 `move`：固定 `default` |

### 3.4 四种报文的完整示例

移动（前进）：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8c2...",
    "sequence": 1,
    "action": "move",
    "issued_at": "2026-11-30T06:00:00.000000+00:00",
    "expires_at": "2026-11-30T06:00:00.800000+00:00",
    "direction": "forward",
    "speed": "default"
  }
}
```

状态（站立）：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8c2...",
    "sequence": 2,
    "action": "state",
    "issued_at": "2026-11-30T06:00:01.000000+00:00",
    "expires_at": "2026-11-30T06:00:31.000000+00:00",
    "state": "stand"
  }
}
```

停止：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8c2...",
    "sequence": 3,
    "action": "stop",
    "issued_at": "2026-11-30T06:00:02.000000+00:00",
    "expires_at": "2026-11-30T06:00:07.000000+00:00"
  }
}
```

动作（跳舞1）：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HQ-001",
  "command": {
    "session_id": "vJ8c2...",
    "sequence": 4,
    "action": "action",
    "issued_at": "2026-11-30T06:00:03.000000+00:00",
    "expires_at": "2026-11-30T06:00:13.000000+00:00",
    "action_id": "dance-1"
  }
}
```

移动指令一定带 `direction` 和 `speed`；状态指令一定带 `state`；动作指令一定带 `action_id`；停止指令都不带。

### 3.5 TTL 与看门狗（最关键）

| 动作 | 平台 TTL | 机器人侧要求 |
|---|---|---|
| `move` | 800 ms | 收到后立即执行，并重置 800 ms 看门狗；超时没有新 `move` 必须自动停车 |
| `state` | 30 s | 过期后不得再执行；状态切换一旦开始，按机器人自身状态机完成。若厂商状态机不可中断，必须在映射表备注，并保证 `stop` 不会造成危险 |
| `stop` | 5 s | **停车是安全动作，TTL 过期也应执行**；只要求验签通过 |
| `action` | 10 s | 一次性动作：过期不执行；执行前先确认已停车，执行中收到 `stop` 立即中止（能安全中止的前提下） |

必须实现的行为：

1. **看门狗**：每收到一条有效 `move`，把定时器重置为 800 ms；定时器到期立即输出零线速度/零角速度，并记录日志。不要等平台的 `stop`。
2. **本地过期**：`move` / `state` 如果 `now > expires_at`，丢弃；`stop` 例外。
3. **时钟**：机器人应开启 NTP。若无法保证时钟同步，使用「本地收到时间 + TTL」和 `expires_at` 中**更早**的那个作为过期时间。
4. **断网/进程退出**：MQTT 断连、节点退出、程序异常时，必须在退出路径和看门狗里停车；重启后保持静止，不恢复上一条指令。
5. **状态指令先停车**：收到 `state` 时先输出零速度，再执行站立/解锁/锁定/蹲下。平台前端在状态指令前通常会先发一条 `stop`，但机器人侧不能依赖它一定到达，仍应自己先停车。

群控定时执行（`command.execute_at`，可选）：

- 平台对 Booster K1 的每次群控请求只计算一个 `execute_at`，写入该批所有机器人的指令；`expires_at = execute_at + TTL`，因此 TTL 从预定执行时刻起算。单机控制和其他品牌群控不带该字段，仍是收到即执行。群控状态接口的 `scheduled` 表示该品牌是否启用统一执行时间。
- 支持该字段的机器人桥（目前为 Booster K1）收到后先做验签、格式、过期/租约/提前量等静态校验并排队，不提前占用会话或推进序号；到 `execute_at` 时再校验会话、序号与 TTL，然后执行。提前到达不会提前动作，晚到但未过期则立即执行，并在日志记录 `scheduled=1 execute_at=... late_ms=...`。
- 到点时已过期的非 `stop` 指令拒绝（`expired`）；`stop` 仍不受 TTL 限制，且旧会话的 `stop` 仍可执行。已执行更新的指令后，更早排队的定时指令失效（`stale_schedule`）；不带 `execute_at` 的立即指令会清空尚未执行的定时队列。
- `execute_at` 是各机器人**本机时钟**的绝对时刻，必须开启 NTP 对时。若某台机器人的 WiFi 送达延迟超过提前量，它仍会迟到；默认 0.8 s 针对实测最大约 0.5 s 的送达抖动。
- 旧版 K1 控制桥忽略未知字段，会按收到即执行；升级控制桥后才会生效。两端升级顺序不限，单边升级不破坏现有控制。

### 3.6 会话、序号与重复消息

- `session_id` 对机器人是不透明字符串；收到新的 `session_id` 时切换当前会话。
- `sequence` 在同一 `session_id` 内递增；QoS 1 可能重复投递：
  - `move` / `state`：同一会话收到 `sequence <= 已处理序号` 时丢弃；
  - `stop`：永远执行，不做序号过滤；
  - `emergency-stop`：永远执行。
- 旧会话的 `move` / `state` 在新会话开始后应拒绝；旧会话的 `stop` 仍应执行（停车是安全的）。
- 机器人侧**不需要复制平台的 15 秒租约逻辑**。租约由平台管理，机器人靠 800 ms 看门狗保证失联停车。

### 3.7 移动与状态语义

坐标约定：机器人本体坐标系，ROS REP-103（x 向前、y 向左、z 向上）。

| 平台 `direction` | 语义 | 备注 |
|---|---|---|
| `forward` | 沿 +X 前进 | W |
| `backward` | 沿 -X 后退 | S |
| `left` | 沿 +Y 左移 | A |
| `right` | 沿 -Y 右移 | D |
| `turn_left` | 绕 +Z 左转（逆时针） | Q |
| `turn_right` | 绕 -Z 右转（顺时针） | E |

速度：

- 平台永远只发 `speed: "default"`，不传线速度/角速度数值。
- 机器人侧使用本机配置的默认速度；平台不做调速。
- 如果现场需要限速，在机器人本机配置里限制，不要修改协议，也不要偷偷把 `default` 解释成别的档位。

| 平台 `state` | 语义（平台约定） | 机器人侧映射 |
|---|---|---|
| `stand` | 站立/起身 | 机器人侧填写实际服务/话题 |
| `unlock` | 解锁（允许运动/释放关节锁定） | 机器人侧填写 |
| `lock` | 锁定（禁止运动/锁定关节） | 机器人侧填写 |
| `crouch` | 蹲下/坐下 | 机器人侧填写 |

平台不假设状态机的合法顺序。机器人侧必须自行处理非法转移：例如 `lock` 状态下收到 `move` 应拒绝并保持锁定；`crouch` 过程中收到 `move` 应先保证安全。无法执行时记录日志，不要盲目动作。

### 3.8 一次性动作与手柄组合键

> 本期「跳舞1 + 手柄组合键」的机器人侧交付清单、接口回填表和验收用例，见 [机器人侧动作接入需求](robot-side-action-requirements.md)。

`action` 是「一次性动作」，不是持续控制。平台每次只发一个 `action_id`，机器人执行一次后回到待机；不需要也不应该持续重发。当前白名单只有：

| `action_id` | 语义 | 机器人侧映射 |
|---|---|---|
| `dance-1` | 跳舞1 | 待填：实际服务/话题/Action |

执行要求：

1. **先停车再执行**：收到 `action` 先按 `stop` 处理（输出零速度），再调用本机 `run_action(action_id)`；动作结束后保持静止，不恢复之前的运动。
2. **TTL 10 秒**：`now > expires_at` 直接丢弃；执行过程中收到 `stop` 或会话切换，能安全中止的必须中止。
3. **去重**：同一 `session_id` 下 `sequence <= 已处理序号` 的动作丢弃；QoS 1 重复投递不能触发两次。
4. **白名单**：只执行平台能力列表里出现过的 `action_id`；未知 ID 丢弃并记录告警，不要透传给 ROS。
5. **状态机**：`lock` / `crouch` 等不允许动作的状态应拒绝；动作执行期间是否接受 `move` 由机器人状态机决定，但 `stop` 永远优先。
6. **无 ACK**：v1 没有动作完成回执；结果通过遥测 `.../state` 的 `operating_state` / `fsm_mode` 等字段体现（可选），平台不会等待。

#### 手柄组合键：LT + RT + 十字键上

手柄触发在**机器人侧本地识别**，不经过平台网络链路：

```text
手柄 ──/joy(sensor_msgs/Joy)──> 控制桥本地回调 ──run_action('dance-1')──> ROS
平台控制台「跳舞1」按钮 ──HTTP──> MQTT action ──> 同一个 run_action('dance-1')
```

- 话题与类型：ROS1 通常是 `/joy` + `sensor_msgs/Joy`；ROS2 对应 `sensor_msgs/msg/Joy`。实际话题名、`axes` / `buttons` 下标必须按现场手柄型号核对，**不要照抄示例下标**。
- 组合键判定：`LT` 和 `RT` 都处于按下状态，且十字键「上」出现**上升沿**时触发一次；按住不放不重复触发，松开任一键后重新武装。
- 去抖：建议 50–100 ms；如果手柄驱动会连发，必须在边沿检测后再去重。
- 两个触发源最终调用同一个 `run_action('dance-1')`，不要在机器人侧维护两套动作实现。
- 安全：手柄动作同样受本地急停和 800 ms 看门狗约束；如果平台控制未开启，手柄仍可触发本地动作，但必须确保不会与平台会话争抢运动控制。建议手柄动作只在机器人静止时执行。

### 3.9 安全规则（必须全部满足）

1. 先验签，再解析，再执行；验签失败不得执行任何动作。
2. 校验 `schema`、`brand`、`model`、`device_number`；不匹配直接丢弃。
3. `move` / `state` / `action` 必须校验 TTL；`stop` 不受 TTL 限制。
4. 800 ms 看门狗必须独立于 MQTT 回调线程运行；不能因为回调阻塞而失效。
5. `stop` 优先级最高；任何状态下收到合法 `stop` 都立即停车。
6. 机器人侧只允许一个控制写入者；不要同时让遥测节点、旧遥控器、Web 控制并发写运动接口。
7. 不要把 token 写进日志、异常、MQTT 报文或命令行历史。
8. 生产环境建议 Broker 启用 TLS/账号 ACL：平台只能发布 `.../control`，机器人只能订阅自己的 `.../control`。
9. 平台的软件急停不能替代物理急停；现场必须保留硬件急停和人员安全距离。
10. 上线前必须做实机失联测试：拔网线、杀进程、关 Broker，确认机器人在 800 ms 内停住。

---

## 4. 机器人侧实现清单

### 4.1 最小实现步骤

- [ ] 新增独立控制桥节点/进程，不复用只读遥测节点。
- [ ] 保持原有遥测桥同时运行；平台靠遥测判断在线，遥测断了控制也会被拒绝。
- [ ] 读取与遥测相同的 token 文件（600 权限，至少 32 字符）。
- [ ] 连接 Broker，订阅 `wondermeet/robot/<device_number>/control`，QoS 1。
- [ ] 实现外层信封解析与 HMAC-SHA256 验签（对原始 `payload` 字符串验签）。
- [ ] 校验 `schema=wondermeet.control.v1`、`brand`、`model`、`device_number`。
- [ ] 实现 `move` / `state` / `stop` / `action` 四类指令解析和 TTL 校验。
- [ ] 实现六个方向的运动映射，固定默认速度。
- [ ] 实现四个状态键的厂商接口映射。
- [ ] 实现 `action` 白名单与 `run_action(action_id)`，未知动作丢弃。
- [ ] 如果要做手柄组合键：订阅本机 `/joy`，检测 `LT + RT + 十字键上` 上升沿，调用同一个 `run_action('dance-1')`。
- [ ] 实现 800 ms 看门狗、退出/断连停车、启动静止。
- [ ] 实现 QoS 1 重复消息/序号/会话切换处理。
- [ ] 把控制结果反映到原有遥测 `.../state`（建议，便于平台显示）。
- [ ] 完成第 5 节联调与验收。

### 4.2 建议的节点结构

```text
mqtt_control_bridge (新)
├── mqtt client        # 只订阅 control，QoS 1
├── verifier           # HMAC + schema/device 校验
├── command_router     # move / state / stop / action
├── watchdog           # 800 ms，独立线程/定时器
├── motion_adapter     # 六方向、默认速度
├── state_adapter      # stand / unlock / lock / crouch
├── action_adapter     # dance-1 等一次性动作，run_action(id)
├── joy_input          # 可选：/joy 的 LT+RT+十字键上，调用同一个 run_action
└── safety             # stop、断连、退出、异常
```

遥测桥保持现状：只订阅状态、只发布 `.../state`，不订阅 `.../control`。

### 4.3 机器人侧待确认映射表

> 下面这些是平台协议里的抽象动作。实际 ROS 话题/服务名、参数、单位、状态机顺序，必须由机器人侧实机核对后填写；不要照抄猜测的名称。

| 平台动作 | 期望效果 | 实际 ROS 话题/服务 | 参数/单位 | 备注 |
|---|---|---|---|---|
| `forward` | 前进 | 待填 | 待填 | 默认速度 |
| `backward` | 后退 | 待填 | 待填 | 默认速度 |
| `left` | 左移 | 待填 | 待填 | 默认速度 |
| `right` | 右移 | 待填 | 待填 | 默认速度 |
| `turn_left` | 左转 | 待填 | 待填 | 默认角速度 |
| `turn_right` | 右转 | 待填 | 待填 | 默认角速度 |
| `stop` | 立即停车 | 待填 | 待填 | 最高优先级、幂等 |
| `stand` | 站立/起身 | 待填 | 待填 | 先停车 |
| `unlock` | 解锁 | 待填 | 待填 | 先停车 |
| `lock` | 锁定 | 待填 | 待填 | 先停车 |
| `crouch` | 蹲下 | 待填 | 待填 | 先停车 |
| `action:dance-1` | 跳舞1 | 待填 | 待填 | 一次性；先停车 |

---

## 5. 联调与验收

### 5.1 观察控制报文

在能访问 Broker 的机器上：

```bash
mosquitto_sub -h <broker> -p 1883 -t 'wondermeet/robot/+/control' -v
```

然后在平台控制台点「开始接管」，按住 W。应能看到 `.../control` 话题持续出现消息，松手后出现 `stop`。

如果看不到消息：

- 平台 `WONDERMEET_CONTROL_ENABLED` 是否为 `1`，后端是否重启；
- `GET /api/v1/robots/{id}/control` 的 `channel_connected` 是否为 `true`；
- 平台 `.env` 的 Broker 地址/端口/前缀是否与机器人侧一致；
- 设备是否在线（`online=true`）。

### 5.2 HTTP 联调流程

以 PowerShell 为例（`<platform>` 换成平台地址；`session_id` 是占位符，必须用 takeover 的返回值）：

```powershell
$base = 'http://<platform>:8000/api/v1'

# 1. 找到设备 id
$robots = Invoke-RestMethod "$base/robots"
$robot = $robots | Where-Object { $_.number -eq 'HQ-001' }
$id = $robot.id

# 2. 查看控制状态
Invoke-RestMethod "$base/robots/$id/control" | ConvertTo-Json -Depth 6

# 3. 接管
$session = Invoke-RestMethod -Method Post -Uri "$base/robots/$id/control/takeover" `
  -ContentType 'application/json' -Body '{"operator":"联调"}'
$sid = $session.session_id

# 4. 前进（前端实际每 300ms 发一次；这里手动发一次）
$body = @{ session_id = $sid; action = 'move'; direction = 'forward'; speed = 'default' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/robots/$id/control/commands" `
  -ContentType 'application/json' -Body $body

# 5. 停车
$body = @{ session_id = $sid; action = 'stop' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/robots/$id/control/commands" `
  -ContentType 'application/json' -Body $body

# 6. 释放
$body = @{ session_id = $sid } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/robots/$id/control/release" `
  -ContentType 'application/json' -Body $body
```

Linux/macOS 可用 `curl`；`jq` 只是方便取字段：

```bash
BASE=http://<platform>:8000/api/v1
ID=$(curl -s "$BASE/robots" | jq -r '.[] | select(.number=="HQ-001") | .id')
SID=$(curl -s -X POST "$BASE/robots/$ID/control/takeover" \
  -H 'Content-Type: application/json' -d '{"operator":"联调"}' | jq -r .session_id)
curl -s -X POST "$BASE/robots/$ID/control/commands" \
  -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"action\":\"move\",\"direction\":\"forward\"}"
```

### 5.3 验收用例

| # | 场景 | 期望 |
|---|---|---|
| 1 | 平台按住 W | 机器人前进；松开 800 ms 内停住 |
| 2 | 平台按住 S/A/D/Q/E | 对应方向/转向正确，松开停住 |
| 3 | 不接管直接按键 | 平台拒绝，机器人不动 |
| 4 | 第二个人接管 | 返回 409，第一个人继续有效 |
| 5 | 租约过期不心跳 | 平台清会话并补发 stop；机器人最迟 800 ms 停住 |
| 6 | 关闭浏览器/切后台 | 平台发 stop，机器人停住 |
| 7 | 拔掉机器人网线 | 机器人 800 ms 内停住 |
| 8 | 杀掉控制桥进程 | 机器人停住；重启后保持静止 |
| 9 | Broker 断开 | 机器人停住；恢复后不自动恢复运动 |
| 10 | 发送重复 QoS 1 报文 | 不产生重复动作；stop 幂等 |
| 11 | 改坏签名 | 机器人丢弃并告警，不动作 |
| 12 | 发过期 move | 机器人丢弃，不动作 |
| 13 | 站立/解锁/锁定/蹲下 | 先停车，再执行对应状态；非法转移保持安全 |
| 14 | 锁定状态按 W | 机器人拒绝移动并保持锁定 |
| 15 | 平台急停 | 机器人立即停车；物理急停仍独立有效 |

---

## 6. 已知限制（联调前必须知道）

1. **仓库里还没有机器人侧控制桥。** 当前高擎 ROS1 桥是只读的；平台按键只会发布 MQTT 控制消息，真实机器人不会动作。
2. 首期只登记了高擎控制能力（`backend/app/control/capabilities.py`）；其他品牌即使能遥测，也不会显示控制入口。
3. 平台控制默认关闭，需要 `.env` 设置 `WONDERMEET_CONTROL_ENABLED=1` 并重启后端。
4. HTTP 接口当前没有登录鉴权，只适合可信内网；不要暴露到公网。
5. v1 没有 ACK/回报话题。平台无法确认机器人是否执行，只能通过遥测状态间接判断。
6. 站立/解锁/锁定/蹲下的真实 ROS API 仓库里没有定义，必须由机器人侧实机确认后填入映射表。
7. 平台默认速度不是数值，具体的线速度/角速度由机器人本机配置决定；平台不做调速。
8. 平台「急停」是软件指令，不能替代硬件急停。

---

## 7. 平台侧实现位置（维护用）

- HTTP 路由：[backend/app/control/routes.py](../backend/app/control/routes.py)
- 会话/指令/TTL：[backend/app/control/service.py](../backend/app/control/service.py)
- MQTT 发布端：[backend/app/control/publisher.py](../backend/app/control/publisher.py)
- 能力开关：[backend/app/control/capabilities.py](../backend/app/control/capabilities.py)
- 启停与后台清理：[backend/app/lifecycle.py](../backend/app/lifecycle.py)
- 前端控制台：[frontend/src/components/RobotControl.vue](../frontend/src/components/RobotControl.vue)
- 后端测试：[backend/tests/test_control.py](../backend/tests/test_control.py)

## 8. 变更记录

| 日期 | 版本 | 说明 |
|---|---|---|
| 2026-11-30 | v1 | 首版：HTTP 控制接口 + MQTT `wondermeet.control.v1` + 机器人侧实现要求 |
