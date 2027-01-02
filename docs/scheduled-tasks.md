# 定时任务（动作编排）

平台用**开关**控制一串机器人动作或状态切换，支持**单机**和**群控**两种方式：打开开关立即开始执行，关闭开关立即停止并释放控制权；关着的任务不会占用机器人，也不影响正常使用。入口：机器人页面右上角「定时任务」，或品牌页「群控」弹窗、单机控制台里的「定时任务」按钮。

定时任务只是「什么时候发什么指令」的编排器，指令仍走独立控制 MQTT 话题 `wondermeet/robot/<device_number>/control`，由机器人侧控制桥验签执行。仓库里的遥测桥保持只读，定时任务不会绕过控制通道直接操作机器人。

## 能力

- 动作和状态全部来自 `backend/app/control/capabilities.py` 的白名单，前端动作库由后端 `/api/v1/schedules/catalog` 下发，不在前端硬编码。
- 单机：同一时间只服务一台机器人，执行期间建立控制租约并定时心跳；结束、失败、手动停止都会释放租约并发送 `stop`。**众擎 PM01 例外**：只释放租约，不自动发送 `stop`（避免站立时切到阻尼失去支撑）。
- 群控：同一品牌、同一型号、最多 32 台；整批预检通过才逐台发布，`session_id` 以 `group-` 开头。定时群控同样会在结束或失败时对已发过指令的机器人补发 `stop`。
- 编排：步骤可混排「状态切换」「动作」「等待」。动作节点使用白名单里的**预计动作时长**（如 K1 舞狮表演 2 实测约 40 秒、默认等待 42 秒）作为默认等待，保证舞蹈/表演跳完再发下一步；可以往上加，不能低于预计时长。状态节点默认 2 秒收尾等待，可调 0–3600 秒。整轮结束后可再等 `loop_delay_seconds` 进入下一轮。
- 循环：`repeat_count=1` 跑一次；`N` 跑 N 轮；`0` 一直循环，直到关闭开关。任务跑完或失败后开关自动关闭，避免第二天意外重跑；要再跑一次时重新打开开关即可。每次打开开关只执行一次编排：即使执行结果写库失败，也不会自动重跑，后台会重试关闭开关。
- 开关：打开即执行，关闭即停止。保存任务本身不会启动；运行中的任务不能编辑，关闭开关后才能修改。控制通道未连接（MQTT 未启用或 Broker 断开）时打开开关，任务保持 `pending` 且开关保持打开，通道恢复后自动开始，不会消耗轮次。

## 数据模型

一条任务包含任务名、模式（`single|group`）、品牌/型号、机器人 ID 列表、步骤、重复次数、轮次间隔和开关状态。`enabled=true` 表示打开开关，创建或替换后立即开始执行；不传 `enabled` 时默认关闭，只保存编排不启动。

```json
{
  "name": "K1 舞狮循环",
  "mode": "group",
  "brand": "booster",
  "model": "K1",
  "robot_ids": ["<robot-id>"],
  "repeat_count": 0,
  "loop_delay_seconds": 120,
  "enabled": false,
  "steps": [
    {"type": "state", "state": "lion", "wait_after": 3},
    {"type": "action", "action_id": "lion-show-2", "wait_after": 15},
    {"type": "action", "action_id": "lion-prepare", "wait_after": 4},
    {"type": "action", "action_id": "lion-walk", "wait_after": 0},
    {"type": "wait", "seconds": 120}
  ]
}
```

- `state`：`stand`、`unlock`、`lock`、`crouch`；Booster K1 另有 `soccer`、`lion`（足球 / 舞狮模式）；众擎 PM01 只支持 `idle`、`lock`、`stand`（零力矩 / 阻尼 / 预备站立），没有动作和群控，任务结束/失败/停止不自动发 `stop`。
- `action`：高擎 `dance-1`；K1 `get-up`、`handshake`、`wave`、`cancel`、`lion-prepare`、`lion-walk`、`lion-show-1`、`lion-show-2`、`kick`、`power-kick`。`kick` / `power-kick` 需要先进入足球模式；舞狮动作需要先进入舞狮模式。
  - 白名单动作可带 `duration`（秒），表示这段自执行动作大概要多久：高擎 `dance-1`≈12；K1 舞狮表演 1/2 实测约 31.3/40.4 秒，默认给 32/42 秒缓冲，舞狮准备≈4、起身≈5、握手/挥手≈2、踢球≈4，`lion-walk` 与 `cancel` 为 0。`/schedules/catalog` 会一并下发，前端把它作为动作节点的默认/最低等待。
  - **没有完成回执**：控制桥只确认指令已收到/开始执行，SDK 也不回报舞蹈何时结束；`duration` 是经验值，不是机器人 ACK。实际动作明显更长时，请在编辑器里把「动作时长」调大。
- `wait`：单纯等待，最短 0.1 秒，最长 3600 秒。
- 步骤上限 50 个，单机只能选一台，群控最多 32 台。

## HTTP API

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | `/api/v1/schedules/catalog?brand=booster` | 可选品牌、型号、机器人及白名单动作/状态 |
| GET / POST | `/api/v1/schedules` | 任务列表 / 新建任务 |
| GET / PUT / DELETE | `/api/v1/schedules/{id}` | 详情 / 整体替换 / 删除 |
| POST | `/api/v1/schedules/{id}/start` | 打开开关并立即执行；通道未连接时保持 `pending` |
| POST | `/api/v1/schedules/{id}/stop` | 关闭开关：停止当前轮次并停用；单机发 `stop` 并释放租约（众擎 PM01 例外，只释放租约），群控对已发指令的机器人发 `stop` |

列表和详情中的 `runtime` 是内存态，不落库：`status`（`pending`、`running`、`stopping`、`done`、`stopped`、`failed`、`disabled`）、当前轮次/步骤、`current_step`、`finished_at` 和最近 100 条 `logs`。运行中还会返回本轮计时：`cycle_seconds`（按步骤等待与轮次间隔估算的一轮时长）、`cycle_started_at`、`cycle_elapsed_seconds`、`cycle_remaining_seconds` 和 `total_elapsed_seconds`；无限循环每进入下一轮会重置 `cycle_started_at`，前端据此显示「本轮剩余」倒计时与时间进度条。重启平台后，历史日志和 `last_*` 字段仍保留；开关保持打开的任务会在控制通道就绪后重新开始。

## 安全与限制

- 只允许能力白名单内的状态和动作；品牌/型号/机器人/模式在保存时校验，执行前还会再次校验在线状态、单机租约和群控同型号。
- 定时任务不是实时遥控：网络、机器人侧状态切换耗时和动作时长都会影响实际节奏。舞蹈/表演类动作只能按预计时长等待（平台没有完成回执），实际时长以现场为准；首次使用建议在旁边观察并调整「动作时长」。
- 执行中不能编辑任务；关闭开关会停发后续步骤，正在等待的步骤会在下一次检查时退出，然后补发 `stop` 并释放租约，不会强杀机器人侧动作。
- 关闭开关不会删除任务或清空编排；再次打开就从头开始一轮。
- `kick` / `power-kick` 等有模式前置的动作，编排时请先放对应的 `state` 步骤。
- 控制桥必须实现 `stop` 最高优先级和 `move` 看门狗；定时任务里没有连续移动步骤，只有状态、动作和等待。

## 代码位置

- `backend/app/schedules/`：`models.py`（请求模型）、`store.py`（SQLite）、`service.py`（编排/执行/日志）、`routes.py`（HTTP）。
- `backend/tests/test_schedules.py`：单机、群控、停止、失败、循环、通道等待等测试。
- `frontend/src/components/SchedulePanel.vue`：任务清单、拖拽时间线、动作库。
- 控制白名单仍以 `backend/app/control/capabilities.py` 为唯一来源。
