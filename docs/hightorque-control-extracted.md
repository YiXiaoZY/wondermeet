# 高擎机器人控制通信与报文摘录

核对日期：2026-12-06。依据当前仓库代码整理，未连接实机、未下发控制指令。

## 1. 已确认的实现范围

当前能提取的是 **WonderMeet 平台给高擎控制桥下发指令的协议**。它是项目自定义协议，不能据此认定为高擎厂商原生控制协议。

```text
浏览器 → HTTP/JSON → 平台后端 → MQTT/签名 JSON → 机器人独立控制桥 → 高擎 ROS1/厂商接口
```

平台 HTTP 接口、MQTT 发布和消息封装已有实现；本仓库未包含高擎机器人侧控制桥。已有 `bridge/ros1_ws` 仅采集遥测。高擎实际运动接口名称、消息/服务类型、状态切换参数、默认速度及单位，仍未在仓库中落实。

## 2. 通信方式

| 项目 | 当前实现/约定 |
|---|---|
| 平台到机器人 | MQTT，经 Broker 转发；机器人主动连接 Broker 并订阅自己的控制话题 |
| Broker 端口 | 默认 TCP 1883；实际地址/端口读取 `WONDERMEET_MQTT_HOST` / `WONDERMEET_MQTT_PORT` |
| 仓库配置示例 | ROS1 遥测 YAML 中为 `192.168.1.128:1883`，不能作为当前现场地址的证明 |
| 控制话题 | `wondermeet/robot/<device_number>/control` |
| 可配置前缀 | `WONDERMEET_MQTT_TOPIC_PREFIX`，默认 `wondermeet/robot` |
| QoS / retain | `1` / `false`；可能重复投递 |
| 编码 | UTF-8 JSON；外层对象包裹内层 JSON 字符串 |
| 完整性/身份校验 | HMAC-SHA256，输出小写十六进制；发布代码未配置 TLS 或 MQTT 用户名/密码 |
| 指令回执 | v1 无机器人执行 ACK；HTTP accepted 仅表示平台发布调用成功 |
| 状态回传 | 独立遥测话题 `wondermeet/robot/<device_number>/state` |

源码：[`publisher.py:21`](../backend/app/control/publisher.py#L21)、[`service.py:471`](../backend/app/control/service.py#L471)、[`config.py:22`](../backend/app/config.py#L22)。

## 3. MQTT 消息格式

外层消息：

```json
{
  "payload": "<内层 JSON 原始字符串>",
  "signature": "<64 个小写十六进制字符>"
}
```

`payload` 必须是字符串。签名计算：

```python
signature = hmac.new(
    token.encode("utf-8"),
    payload.encode("utf-8"),
    hashlib.sha256,
).hexdigest()
```

平台生成内层字符串使用 `json.dumps(message, ensure_ascii=False, separators=(',', ':'))`。接收端对外层解码得到的原始 `payload` 字符串验签，用 `hmac.compare_digest` 比较，通过后再解析内层；不要重新序列化后验签。

密钥选择顺序：型号级 `WONDERMEET_<品牌_型号>_BRIDGE_TOKEN` → `WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN` → 通用 `WONDERMEET_BRIDGE_TOKEN` → 本地数据库生成的默认密钥。型号级变量将品牌和型号中的连续非字母数字替换成下划线并转大写，例如 `WONDERMEET_HIGHTORQUE_MINI_HI_BRIDGE_TOKEN`。机器人侧须使用平台实际选中的同一个密钥。

内层示例（设备编号和时间仅作格式演示）：

```json
{
  "schema": "wondermeet.control.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HT-001",
  "command": {
    "session_id": "example-session-001",
    "sequence": 1,
    "action": "move",
    "issued_at": "2026-12-06T02:00:00+00:00",
    "expires_at": "2026-12-06T02:00:00.800000+00:00",
    "direction": "forward",
    "speed": "default"
  }
}
```

顶层固定结构为 `schema / brand / model / device_number / command`。`model` 取登记型号；话题设备编号和报文编号须与本机一致。`sequence` 为整数；时间是带时区的 ISO 8601 字符串，平台生成 UTC 时间。

每条 `command` 都含 `session_id / sequence / action / issued_at / expires_at`，再按动作附加以下字段：

| action | 附加字段 | 允许值/含义 | 平台 TTL |
|---|---|---|---|
| `move` | `direction`、`speed` | 方向见下表；speed 固定 `default` | 0.8 秒 |
| `state` | `state` | `stand` 站立、`unlock` 解锁、`lock` 锁定、`crouch` 蹲下 | 30 秒 |
| `stop` | 无 | 软件停车 | 5 秒 |
| `action` | `action_id` | 当前高擎品牌动作白名单为 `dance-1`（跳舞1） | 10 秒 |

以上英文取值区分大小写。平台不传数值速度、角速度或关节角。

| direction | 语义 | 前端按键 |
|---|---|---|
| `forward` | 前进 | W |
| `backward` | 后退 | S |
| `left` | 左移 | A |
| `right` | 右移 | D |
| `turn_left` | 左转 | Q |
| `turn_right` | 右转 | E |

型号动作差异以代码为准：`_MODEL_ACTIONS` 仅对规范化后恰好为 `mini pi` 的型号清空动作；`Mini Pi+` 规范化为 `mini pi plus`，当前没有同样的空白名单覆盖。不能由注释推断所有 Pi 系列都已禁用动作。

源码：[`service.py:478`](../backend/app/control/service.py#L478)、[`models.py:31`](../backend/app/control/models.py#L31)、[`capabilities.py:45`](../backend/app/control/capabilities.py#L45)、[`credentials.py:9`](../backend/app/telemetry/credentials.py#L9)。

## 4. HTTP 控制入口

以下均是浏览器调用平台的接口，机器人侧不需要实现这些 HTTP 接口。`robot_id` 是平台设备 UUID，不是 `HT-001` 这样的设备编号。

| 方法 | 路径 | 请求体 |
|---|---|---|
| GET | `/api/v1/robots/{robot_id}/control` | 无，返回能力和控制状态 |
| POST | `/api/v1/robots/{robot_id}/control/takeover` | `{"operator":"操作员"}`，可省略，返回 session_id |
| POST | `/api/v1/robots/{robot_id}/control/heartbeat` | `{"session_id":"..."}` |
| POST | `/api/v1/robots/{robot_id}/control/commands` | 见下例 |
| POST | `/api/v1/robots/{robot_id}/control/stop` | `{"session_id":"..."}`，也可省略 |
| POST | `/api/v1/robots/{robot_id}/control/release` | `{"session_id":"..."}`，成功返回 204 |

`commands` 请求示例（每行是一条独立请求体）：

```json
{"session_id":"example-session-001","action":"move","direction":"forward","speed":"default"}
{"session_id":"example-session-001","action":"state","state":"stand"}
{"session_id":"example-session-001","action":"stop"}
{"session_id":"example-session-001","action":"action","action_id":"dance-1"}
```

平台补齐设备信息、序号和时间后封装成 MQTT 消息。默认控制关闭，由 `WONDERMEET_CONTROL_ENABLED=1` 开启。单机接管默认租约 15 秒，心跳或成功指令续租；前端每 5 秒心跳，按住移动时约每 300 ms 发送一次 move，松开发 stop。

群控使用 `POST /api/v1/control/group/commands`，支持同型号设备的状态、白名单动作、左转/右转和停止。它逐台发相同结构的 MQTT 消息，每次 HTTP 请求生成新的 `group-<group_id>` 会话，sequence 是该批设备的 1 起始序号，不是跨批次递增计数。

源码：[`routes.py:10`](../backend/app/control/routes.py#L10)、[`service.py:258`](../backend/app/control/service.py#L258)、[`RobotControl.vue:89`](../frontend/src/components/RobotControl.vue#L89)。

## 5. 机器人接收端约定与缺口

以下是仓库文档规定的接收端要求，当前仓库没有对应高擎控制桥实现：

- 先验签和核对设备身份，再执行指令；有效 stop 优先，不因 TTL 过期或旧序号而过滤。
- move/state/action 过期丢弃；move 必须有独立的 800 ms 看门狗，不能靠平台租约或 stop 保证失联停车。
- 同会话去重、拒绝倒序；群控不能跨 session 用 sequence 大小判断新旧。stop 之后迟到的旧 move 应拒绝。
- MQTT 断连时停车，重启不恢复运动；state 执行前先停车。
- 软件 stop 的实际停车与动作中止能力须由机上接口落实。

原生接口缺失项：运动话题/服务/SDK 方法、消息结构、四状态对应的控制码、速度单位与默认值、dance-1 执行接口、停止/中止行为。`/fsm_state` 的 `std_msgs/Int32` 是遥测输出，不能当作已确认的模式控制输入；也没有证据可将 `/cmd_vel` 或 `geometry_msgs/Twist` 当作本机实际控制接口。

缺口依据：[`robot-control-channel.md:648`](robot-control-channel.md#L648) 的实际接口映射表仍为“待填”；[`bridge/ros1_ws/README.md:10`](../bridge/ros1_ws/README.md#L10) 明确现有桥只读。
