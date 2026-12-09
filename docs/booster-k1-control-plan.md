# Booster K1 接管控制 + 摄像头接入方案

范围按当时要求收窄：**只做单机接管，不做群控、不做舞蹈**（群控已于 2026-12-09 追加开放，见第 11 节）；遥控器白名单共 11 条，其中 6 条
有确定的 SDK 调用（含足球模式下的踢球 / 大力踢球），先只登记这 6 条；额外新增 K1 摄像头接入后端。
SDK 参考 `bridge/booster_robotics_sdk-main`（`include/booster/robot/b1/b1_loco_client.hpp`、
`b1_api_const.hpp`、`camera/camera_client.hpp`、`vision/vision_client.hpp`）。

## 1. 本次范围

| 做 | 不做 |
|---|---|
| 单机接管（租约 + 心跳 + 急停）、方向键运动 | 群控（`GroupControl.vue`、`service.group_command` 不动） |
| 状态键：`stand` / `unlock` / `lock` / `soccer` | 舞蹈（`DanceId` / `WholeBodyDanceId` 不接进白名单） |
| 6 条已确认可触发的动作（起身/握手/挥手/取消动作/踢球/大力踢球），见 §4 | `crouch`（K1 的 `LieDown` 是占位实现）、以及其余 5 条待实机确认的动作 |
| K1 前视摄像头接进后端，控制台可看 | 多路/录像/回放 |

### 实施进度（2026-12-03）

- [x] 能力白名单：`backend/app/control/capabilities.py` 增加 booster 适配器（3 状态 + 4 动作 + 状态标签 + 遥控器按键提示 `state_keys`）
- [x] 前端控制台：状态键按品牌文案显示并在按钮下方标出遥控器按键（L2 + Start / R2 + A / L2 + Back，其他品牌没有就不显示）、动作按「准备模式 / 行走模式」分组、移动提示随状态变化
- [x] 测试：`backend/tests/test_control.py::test_booster_k1_capabilities_match_the_confirmed_actions`
- [x] 机器人侧控制桥 `wondermeet_booster_control`（2026-12-07 实测通过：状态 `soccer`、动作 `kick` / `power-kick`）
- [x] 头部俯仰 `head`（4 状态之外的首类指令，见 §4.2）
- [x] 摄像头链路（`backend/app/video.py` + 机器人推帧进程）
- [ ] 其余 5 条动作（盯球/追球/Siuuu/抱胸/指天/摇篮里剩下的几条，需实机抓包确认）

## 2. 总链路

```
浏览器 ──HTTP──> FastAPI ──MQTT(wondermeet/robot/K1-001/control)──> K1 控制桥 ──DDS RPC──> booster_loco
                                   │                                     └─(可选)VisionClient
浏览器 <──MJPEG── FastAPI <──HTTP POST 帧── K1 摄像头桥 <──DDS/`v4l2`── K1 相机
```

两条链路互相独立：控制走 MQTT（已验证的签名信封），视频走 HTTP 推帧（MQTT 不适合大块视频数据）。
遥测桥 `wondermeet_booster_mqtt` 保持只读、不改动。

## 3. 状态键：四个 RobotMode（遥控器已确认）

遥控器上 K1 有四个模式键，平台侧一一对应，不做别的花活：

| 平台状态 | 控制台文案 | 遥控器 | 机器人侧调用 |
|---|---|---|---|
| `lock` | 阻尼模式 | L2 + Back | `client.ChangeMode(RobotMode::kDamping)` |
| `stand` | 准备模式 | L2 + Start | `client.ChangeMode(RobotMode::kPrepare)` |
| `unlock` | 行走模式 | R2 + A（**必须先在准备模式**） | `client.ChangeMode(RobotMode::kWalking)`；要跟遥控器一样固定成拟人步态，再补一句 `client.SwitchGait(GaitType::kWholeBodyHumanlikeGait)` |
| `soccer` | 足球模式 | 行走中 LT + A | `client.ChangeMode(RobotMode::kSoccer)`，等模式真正生效再 ack（最多 12 s）；从足球回行走仍用 `unlock` |

要点：

- 遥控器上 R2 + A 是在**准备模式**下按的；SDK 侧从阻尼直接 `kWalking` 大概率返回
  `kRpcStatusCodeStateTransitionFailed`（502，「当前状态不允许」）。控制桥**不自动补按准备**，
  把 502 原样报给操作员，让他先点「准备」——和拿遥控器时的操作顺序一致。
- `SwitchGait` 只改「行走模式的默认步态」，是持久设置；控制桥在 `unlock` 时调一次，失败只记日志、
  不阻断切模式（默认步态可能已经是拟人步态，见待实机确认项）。`GaitType` 可选
  `kWholeBodyHumanlikeGait` / `kHalfBodyHumanlikeGait` / `kHalfBodyHumanlikeGaitV2` / `kWholeBodyHumanlikeGaitV2`。
- 没有 `crouch`：K1 的 `LieDown()` 会「返回成功但执行零位轨迹」（见 §4 警告），不登记。
- 足球模式是行走模式的下游：桥端只允许从 `kWalking` 进、回行走也走 `unlock`。切换实测 1–3 s，
  ack 最多等 12 s，前端点了按钮会短暂转圈，属正常。
- 四档强弱关系：阻尼（软趴趴但会倒）→ 准备（双足站住，能起身/握手前的稳态）→ 行走（能动）→ 足球。
  控制台按钮就按这个顺序排（`BOOSTER_STATES` 的顺序即按钮顺序），文案写全成「阻尼模式 / 准备模式 /
  行走模式」，遥控器按键作为提示下发（`state_keys`）显示在按钮下方，操作员一眼能对上手里的遥控器。
- 移动键盘：方向键按钮改成「W 前进 / A 左移 / S 后退 / D 右移」，和「Q 左转 / E 右转」一致；
  这是通用控制台改动，所有品牌都一样。

## 4. 动作白名单（先登记 6 条）

平台侧 ID 必须符合 `^[a-z][a-z0-9_-]{0,31}$`（`backend/app/control/models.py` 的正则）。

| # | action_id | 名称 | 遥控键 | 前置模式 | 机器人侧调用 | 状态 |
|---|---|---|---|---|---|---|
| 1 | `get-up` | 起身（进入行走） | L2+UP | 阻尼/准备 | `client.GetUp(GetUpVersion::kV2)`；想直接进行走用 `GetUpWithMode(RobotMode::kWalking, kV2)` | 已登记 |
| 2 | `handshake` | 握手 | A | 行走 | `client.Handshake(HandAction::kHandOpen)`（`kHandshake=2015`） | 已登记 |
| 3 | `wave` | 挥手 | B | 行走 | `client.WaveHand(HandAction::kHandOpen)`（`kWaveHand=2005`） | 已登记 |
| 4 | `cancel` | 取消动作 | — | 行走 | `client.Handshake(HandAction::kHandClose)` + `WaveHand(HandAction::kHandClose)` | 已登记 |
| 5 | `kick` | 踢球 | L2+X | 足球 | 桥端喂 0.4 s 合成球目标 → `VisualKick(true, kV1)` → 再喂 3.5 s → 关闭 | 已登记（2026-12-07 实测） |
| 6 | `power-kick` | 大力踢球 | L2+Y | 足球 | 同 `kick`，功率 1.0（`kick` 为 0.5） | 已登记（2026-12-07 实测） |

`kick` 早先在行走模式下登记过，实测 `Shoot()` 被服务端 501 拒绝；现在改为足球模式下由桥端驱动
`VisualKick` 实现，**不需要相机真的看到球**，机器人摆一次腿后站稳。

每条动作带一个 `mode` 字段（`prepare` / `walking`），它表示**这个动作在哪个模式下可用**（前端据此分组），不是执行后的目标状态；
机器人侧执行前先 `GetStatus()` 校验当前模式，不满足就拒绝并记日志，**不自动切模式**。

其余 5 条**暂不登记**（没办法确认怎么触发，先不上按钮）：

| action_id | 名称 | 遥控键 | 卡在哪 |
|---|---|---|---|
| `ball-look` | 盯球 | L2+A | SDK 没有盯球 RPC；足球模式（`kSoccer`）内置行为是否已包含盯球，需实机确认 |
| `ball-chase` | 追球 | L2+B | 同上 |
| `siuuu` | Siuuu | L+Y | `LocoApiId` / `DanceId` / `WholeBodyDanceId` 都没有对应项 |
| `chest-hug` | 抱胸 | L+B | 同上；`HandOnChestGreeting()` 是 T2 专属，K1 直接拒绝 |
| `point-sky` | 指天 | L+UP | 同上 |
| `cradle` | 摇篮 | L+DOWN | 同上 |

加一条动作只需要在 `capabilities.py` 里补一行，前端按 `capabilities.actions` 渲染，不用重新编译前端。

### 4.1 动作前置约束

- `get-up` 在阻尼/准备模式可用；握手/挥手/取消动作要求行走模式（`kWalking`）；踢球/大力踢球要求足球模式（`kSoccer`）。
- 足球模式边界（桥端已实现）：`move()` 只放行 `kWalking`，所以在足球模式里点方向键会返回
  `state_not_allowed: move requires kWalking`；要放开得把桥里 `move()` 的判断扩到 `{2, 4}` 并确认
  `kSoccer` 下的速度安全（现有限幅 vx 0.30 / vy 0.20 / vyaw 0.50）。两次踢球动作之间有 3 s 冷却（喂球窗口 3.5 s 要盖住体控从 V2 切到 V1 的约 1.2 s），
  连点会返回 `action_cooldown`；机器人缺足球 agent 库时返回 `kick_unavailable`（桥已用 `LD_LIBRARY_PATH`
  指向 `/opt/booster/booster_agent_data/data/agents/extract/com.boosterobotics.soccer/agent/brain/lib`）。
- 机器人侧用 `GetStatus()` 的 `current_mode_` / `current_body_control_` 做门禁，不满足直接拒绝并记日志；
  **不要自动改模式**——遥控器上也是人自己先按 UP 起身。
- 平台侧白名单只存 id + 中文标签，不存模式；前端按「站立时可用」/「行走时可用」分组展示一行提示即可
  （控制台已按 `mode` 分成「准备 / 阻尼模式下」「行走模式下」「足球模式下」三组，加动作只改后端）。

### 4.2 头部俯仰（`head`）

K1 的头是独立俯仰关节，与移动/动作正交，所以做成第四种 `action`（不是状态、不是动作白名单条目）：

| 字段 | 值 |
|---|---|
| 指令 | `action: "head"`，参数 `pitch`（弧度，绝对角度） |
| 方向 | 负 = 抬头，正 = 低头 |
| 范围 | `[-0.2967, 0.7505]`（K1 `robot_config.yaml` 的 `Head_pitch` 限位；桥端越界会夹紧，平台这层提前 422） |
| 前置 | 非阻尼模式（准备/行走/足球都行），且必须在接管会话里 |
| TTL | 5 s（一次最大 3 s 的转头动作要能跑完） |
| 机器人侧 | 读 `/joint_states` 当前头姿 → 按时长折算（约 0.5 rad/s，夹 400–3000 ms）→ `RotateHeadWithTime(pitch, yaw, duration_ms)`，yaw 保持当前值，到位才回 ack |
| 能力位 | `capabilities.head`（只有 booster 为 true），前端据此显示滑条；其它品牌服务端直接 409 |

平台侧改动（已落地）：

- `backend/app/control/models.py`：`action` 字面量加 `head`，`pitch: float | None`，
  校验「head 必须带 pitch / 超出限位 / 只有 head 能带 pitch」。
- `backend/app/control/service.py`：`command()` 里 `capabilities['head']` 不成立返回 409「该设备不支持头部控制」；
  `_publish(..., pitch=None)` 与 TTL 表加 `'head': 5.0`，命令体写 `command['pitch']`。
- `backend/app/control/capabilities.py`：booster 适配器加 `'head': True`，无适配器/其它品牌为 `False`。
- `frontend/src/components/RobotControl.vue`：抬头 / 回正 / 低头三个按钮 + 滑条（拖动节流 150 ms，
  松手再发一次），角度按度显示；`capabilities.head` 不成立时不渲染整块。
- 测试：`test_control.py` 覆盖 head 发布（payload 带 pitch）、越界/缺参/挂错指令 422、高擎 409。

## 5. `siuuu` / `chest-hug` / `point-sky` / `cradle` 怎么落地

这四条在本版 SDK 的 `DanceId`（0–7）、`WholeBodyDanceId`（0–9）、`kHandOnChestGreeting` 里都没有对应项，
说明它们是 K1 出厂动作服务里的扩展动作，SDK 这版的枚举还没暴露。按下面的顺序处理：

1. **抓一次真实请求**（实机在线时做，10 分钟）：控制桥加一个调试模式，每 100 ms 打印
   `GetStatus()` 的 `current_actions_` / `current_body_control_`；用遥控器依次触发这四个动作，
   记录动作期间的状态值。若 `current_actions_` 出现了新枚举值 → 用 `SendApiRequest` 的通用入口
   （`LocoApiId` 里同一数值）直接下发即可。
2. **抓 DDS 请求报文**：`rt/LocoApiTopic` 上是一个 `rpc::msg::RpcReqMsg` 订阅点，
   可以用 SDK 的 `ChannelFactory::CreateRecvChannel` 旁路订阅一次，看遥控器动作实际发的 `api_id` 和参数。
3. **降级实现**：如果确认是出厂 `lua/轨迹` 动作且有轨迹文件，用 `client.ReplayTrajectory(path)` 播放；
   若要自定义，用 `client.RecordTrajectory(true/false)` 录一次再回放（需人工示教）。
4. **兜底**：以上都拿不到就请 Booster 补一个 RPC id，平台侧白名单先占位，机器人侧遇未实现返回
   `unsupported` 并在日志里明确写出来（**不要假装成功**）。

这四条不阻塞 §6 的摄像头和其它 5 条动作，可以并行。

## 6. 摄像头接入

### 6.1 现状

平台目前没有任何视频通路：`backend/app/cameras.py` 只是「场馆监控点位」的 IP 登记表，
前端 `App.vue:128` 直接渲染「视频暂未接入」占位。K1 这一路等于新建一条最小的视频链路。

### 6.2 架构选择

| 方案 | 延迟 | 依赖 | 结论 |
|---|---|---|---|
| **机器人推 JPEG 帧 → 后端缓存 → 浏览器 MJPEG** | 0.3–0.8 s | 后端零新依赖，机器人一个进程 | **采用** |
| 机器人直出 MJPEG，后端反向代理 | 0.2–0.4 s | 机器人要开 HTTP 服务、后端要透传 | 备选，做 P2 可选 |
| WebRTC / SRS / ffmpeg HLS | 0.1–2 s | 要引入媒体服务器 | 不做，展台监控用不到 |

选第一种的理由：机器人本来就只往平台推数据（和 MQTT 遥测同方向），不用给机器人开入站端口；
后端只在内存里留「每个设备最后一帧」，多浏览器同时看也是这一帧的 fans out，成本恒定。

### 6.3 机器人侧：`wondermeet_booster_camera`

独立进程，和遥测桥、控制桥都分开（掉帧不能拖慢控制）。

1. **取帧来源**（按可用性依次尝试，实机确认后固定一种）：
   - `CameraClient::GetCameras(b1::DeviceInfo&)`（`rt/CameraApiTopic`，`kGetCameras=3100`）拿
     `cameras[]` 目录，条目里带 **published topics、mounting position、stream encodings**；
     需要机器人上 `booster_camera` 服务在跑。按 `mounting position` 选前视/头部相机。
   - 若话题是 `sensor_msgs/msg::CompressedImage`（SDK 自带该 IDL，JPEG 已压缩）→ 直接转发，零转码。
   - 若只有 raw `sensor_msgs/msg::Image`（rgb8/bgr8）→ 用 libjpeg-turbo 压成 JPEG（640×360，q70）。
   - 若相机是 UVC 且 `v4l2-ctl --list-formats-ext` 显示支持 MJPG → 直接读 `/dev/videoX` 取 MJPEG 帧，
     这条路最省 CPU，优先。
   - 兜底：`X5CameraApiId::kChangeMode`（`rt/X5CameraControl`）只能切分辨率，不提供取图，别指望它。
2. **推帧**：`POST http://<平台>:8000/api/v1/robots/K1-001/camera/frames`，
   `Content-Type: image/jpeg`，`X-Bridge-Token: <booster token>`，`X-Device-Number: K1-001`。
   默认 640×360@8 fps（≈240 KB/s，局域网够用；WiFi 弱就降 480×270@5fps）。
3. **断线策略**：连接失败退避 1 s 重试；连续失败 30 s 停止推流并重新拉 camera catalog；
   推流失败绝不影响控制桥和遥测桥。
4. **密钥**：复用 `WONDERMEET_BOOSTER_BRIDGE_TOKEN` / `~/.config/wondermeet/booster_bridge_token`，
   不要新开一把。

### 6.4 后端：新增 `backend/app/video.py`

- `FrameStore`：内存字典 `device_number -> (jpeg bytes, received_at, seq, width, height)`，
  每设备只留 1 帧，超过 5 s 视为离线；启动时不建表（重启即丢，符合"实时画面"语义）。
- 路由（都挂在 `/api/v1/robots/{robot_id}` 下，和 `control.py` 风格一致）：
  - `POST .../camera/frames` — 收帧，校验 `X-Bridge-Token`（用 `BridgeCredentials.token_for(brand, model)`）
    与 `X-Device-Number` 和路径一致；限 1 MB/帧、每设备 30 fps 上限，超限 429。
  - `GET .../camera/snapshot` — 返回 `image/jpeg`，无帧返回 204。
  - `GET .../camera/stream` — `StreamingResponse` 的 `multipart/x-mixed-replace; boundary=frame`，
    从缓存 10 fps 推送，无帧时 1 s 心跳空行；`<img src>` 可直接用。
  - `GET .../camera` — `{available, last_frame_at, fps, width, height}`，给前端做状态角标。
- 注意：不要塞进 `cameras` 表——那张表是固定 IP 的场馆点位，语义不同。
- CORS：`application.py:65` 的 `allow_headers` 需要加 `X-Device-Number`。

### 6.5 前端

- 控制台按钮区（**已落地**）：动作按 `mode` 分成「准备 / 阻尼模式下」和「行走模式下」两组；
  状态键文案取自 `capabilities.state_labels`，高擎没有该字段就回退到原来的 站立/解锁/锁定/蹲下；
  移动提示会自动带上「移动前需先切到『行走模式』」。加动作/加状态只改后端，前端不用动。
- 摄像头窗口（待 `video.py`）：接管成功后显示 `<img :src="streamUrl">`（带 `?t=Date.now()` 防缓存），
  右上角标 `available` 状态；断开接管即停流。
- 场馆监控页可加一张「机器人视角」卡片（可选，读同一 `/camera/stream`）。

## 7. 平台侧改动清单

1. `backend/app/control/capabilities.py` 加 booster 适配器（**已落地**）：

```python
BOOSTER_STATES = ('lock', 'stand', 'unlock')  # 顺序即按钮顺序：阻尼 → 准备 → 行走
BOOSTER_STATE_LABELS = {'lock': '阻尼模式', 'stand': '准备模式', 'unlock': '行走模式'}
BOOSTER_STATE_KEYS = {'stand': 'L2 + Start', 'unlock': 'R2 + A', 'lock': 'L2 + Back'}
BOOSTER_ACTION_SPECS = (
    {'id': 'get-up', 'label': '起身（进入行走）', 'mode': 'prepare'},
    {'id': 'handshake', 'label': '握手', 'mode': 'walking'},
    {'id': 'wave', 'label': '挥手', 'mode': 'walking'},
    {'id': 'cancel', 'label': '取消动作', 'mode': 'walking'},
)
# _CONTROL_ADAPTERS['booster'] = {'move': True, 'rotate': True, 'states': BOOSTER_STATES,
#                                 'state_labels': BOOSTER_STATE_LABELS, 'state_keys': BOOSTER_STATE_KEYS,
#                                 'actions': BOOSTER_ACTION_SPECS}
```

`brand_capabilities()` 现在会把 `state_labels` 和 `state_keys` 一起下发（没有这两个键的品牌拿到空 dict，行为不变——高擎不会多出按键提示）。

2. `backend/app/control/service.py`：本次不动（群控已在 2026-12-09 按第 11 节放开）。
3. `backend/app/application.py`：注册 `video_router`，CORS 头补 `X-Device-Number`。
4. `backend/tests/test_control.py` + `backend/tests/test_video.py`（新）：
   K1 能力含 move/三状态/4 动作；`crouch` 返回 409；未登记动作（如 `dance-1`）409；
   推帧→快照能取回字节；token 错返回 403；超 1 MB 返回 413。—— 控制部分**已落地**：
   `test_booster_k1_capabilities_match_the_confirmed_actions`。
5. 前端（**已落地**）：`RobotControl.vue` 状态键按后端文案显示并带遥控器按键提示、动作按模式分组、移动提示随状态变化；`api.ts` 的 `ControlCapabilities` 增加 `state_keys`；
   摄像头窗口等 `video.py` 就绪后再加。`npm run build` 通过。
6. 文档：`docs/robot-control-channel.md` 的映射表补 K1 一行；新增本文件。

## 8. 机器人侧控制桥 `wondermeet_booster_control`

（与上一版方案一致，这里只列与动作相关的部分）

- 启动：`ChannelFactory::Instance()->Init(0, "<网卡>")` → `B1LocoClient::Init()` → `WaitForService(3000)`。
- 订阅 `wondermeet/robot/<device_number>/control`，验签、`session_id`/`sequence`/`expires_at` 校验同遥测。
- 命令串行执行：`move` 用 `MoveCommand`（fire-and-forget，平台 300 ms 一条），800 ms 无新包发零速；
  `stop` = 零速 + `Dance(DanceId::kStop)`；`state` 三条见 §3；`action` 按 §4 表。
- 动作执行后把结果打到本地日志（成功/`kRpcStatusCodeStateTransitionFailed`/`ServerRefused`/`LowBattery`）；
  **建议 P2 增加回执**：控制桥发 `wondermeet/robot/<id>/control/ack`（同签名信封），
  后端订阅后在 `GET /robots/{id}/control` 里带 `last_result`，否则动作按下去没反馈，展台体验差。

## 9. 分阶段

| 阶段 | 内容 | 验收 |
|---|---|---|
| P0 | 控制桥骨架（连接/验签/move/零速看门狗/stop）——平台侧能力条目与前端**已完成** | 控制台推着 K1 走，松手停 |
| P1 | `stand`/`unlock`/`lock` + `get-up`（平台侧已就绪，只差桥） | 起身→行走→锁定闭环 |
| P2 | `handshake`/`wave`/`cancel` + 摄像头整链（推帧→快照→MJPEG→前端） | 控制台看到 K1 视角并挥手 |
| P3 | `ball-look`/`ball-chase`/`power-kick`（实机确认足球行为接口后再登记） | 盯球/追球可复现 |
| P4 | `siuuu`/`chest-hug`/`point-sky`/`cradle`（抓包确认后登记）+ 控制回执 | 剩下 4 条能点 |

## 10. 待实机确认（K1 当前 192.168.1.126:22 超时，以下都要在线做一次）

1. `ls /usr/local/include/booster` — SDK 是否已装；没装先 `sudo ./install.sh`。
2. `ip -br a` — 网卡名，`Init(0, "<网卡>")` 用。
3. `CameraClient::GetCameras` 能否返回目录；相机话题名与编码（compressed / raw / UVC）。
4. `v4l2-ctl --list-formats-ext` — 是否可直接拿 MJPG（决定要不要编码）。
5. 遥控器触发 4 个未知动作时 `GetStatus().current_actions_` / `current_body_control_` 的实际取值。
6. `kSoccer` 模式下 `Shoot()` / `VisualKick(kV2)` 的真实行为（是否会自己走位，展台要留空间）。
7. kWalking 下 `Move` 的实际限速（文档说按 mode 限幅，具体数值要试）。
8. 阻尼态直接 `ChangeMode(kWalking)` 是否返回 502；`ChangeMode(kWalking)` 之后 `GetStatus().current_body_control_`
   是否已经是 `kHumanlikeGait`（是就不用每次补 `SwitchGait`）。
9. 机器人在不在 WiFi 同一网段：视频推流 240 KB/s 对现场 AP 是否可承受。
## 11. 群控（2026-12-09 追加）

单机接管上线后，用户要求给 K1 增加群控。平台侧改动：

1. `backend/app/control/capabilities.py`：新增显式名单 `GROUP_BRANDS = ('hightorque', 'booster')` 和
   `group_supported(brand)`。群控不按“有控制适配器”自动放开——它一次作用于多台机器人。
2. `backend/app/control/service.py`：`group_status()` / `group_command()` 改用 `group_supported()`；
   `GET /control/group?brand=booster` 返回 K1 的五个状态及其中文名、动作白名单和转向；
   `POST /control/group/commands` 对未登记品牌返回 409「该品牌暂不支持群控」。
3. `backend/app/control/models.py`：`ControlAction` 补 `mode`/`group`（与单机控制台同一份白名单），
   `GroupControlStatus` 补 `state_labels`。
4. 前端 `GroupControl.vue` 改为接收 `brand` / `brandName`：状态和动作完全按后端返回渲染，
   舞狮四步单独成组；`App.vue` 按同一份名单显示「群控」入口。
5. 未做：群控不提供前后左右移动（与高擎一致）、不建租约、不做逐台模式预检；动作是否执行
   成功仍只能看机器人侧控制桥日志。