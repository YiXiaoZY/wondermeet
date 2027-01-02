# CLAUDE.md

WonderMeet 是场馆机器人工作台：Vue 3 前端 + FastAPI/SQLite 后端，多品牌机器人通过各自的
ROS 桥接节点把**只读**遥测签名后发到 MQTT，后端验签入库；控制功能另走独立 MQTT 控制话题和
独立控制桥，不复用遥测桥。项目首页是 `README.zh-CN.md`（中文）和 `README.md`（英文），详细使用与接入手册是 `docs/user-guide.zh-CN.md` 和 `docs/user-guide.md`，改动时中英文同步，回复用户时用中文。

## 目录

- `backend/app/main.py`、`application.py`、`lifecycle.py` — ASGI 入口、应用组装、订阅和后台任务的启停。
- `backend/app/brands/` — 每个品牌独立维护目录、型号族、协议别名、密钥变量和状态显示映射。新增品牌在 `brands/__init__.py` 登记。
- `backend/app/robots/` — 设备登记、状态视图与 SQLite 存储。设备及遥测缓存由同一个存储模块管理，删除和写入使用事务。
- `backend/app/telemetry/` — MQTT 验签、密钥选择、订阅传输（Python paho 或 C++ 接收进程）、旧 HTTP 采集和遥测路由。共享遥测模型 `Snapshot` 在 `backend/app/snapshots.py`。
- `backend/app/control/` — 单机接管、群控、能力/动作白名单、会话租约和独立 MQTT 控制发布。
- `backend/app/schedules/` — 定时任务：动作/状态时间线、单机与群控执行、循环/停止/运行日志，SQLite 持久化。
- `backend/app/music/` — 功放音乐：向功放电脑上的播放程序转发指令和上传文件（密钥 `WONDERMEET_MUSIC_TOKEN`），播放状态和歌曲以播放程序为准。
- `backend/app/cameras.py`、`venue_video.py`、`video.py`、`demo.py`、`web.py` — 场馆摄像头点位与 WebRTC 信令代理、go2rtc 视频网关进程管理（`tools/go2rtc/go2rtc.exe`，密码只走环境变量）、机器人相机帧缓存与 MJPEG 路由、演示数据、健康检查与前端托管。
- `backend/tests/` — pytest；控制测试在 `backend/tests/test_control.py`，定时任务测试在 `backend/tests/test_schedules.py`。
- `frontend/` — Vue 3 + TS + Vite；`frontend/dist` 由后端直接托管。控制台组件为 `RobotControl.vue`、`GroupControl.vue`，定时任务编辑器为 `SchedulePanel.vue`。
- `docs/` — 控制通道、定时任务、相机通道与机器人侧接入文档，见下文「控制协议」与 `docs/robot-camera-channel.md`。
- `bridge/ros2_ws/src/wondermeet_g1_mqtt/` — 宇树 G1 发送节点 + 平台端 `mqtt_receiver_node`。
- `bridge/ros2_ws/src/wondermeet_booster_mqtt/` — Booster K1 发送节点（只在机器人上编译，依赖厂商 `booster_interface`）。
- `bridge/ros2_ws/src/wondermeet_booster_control/` — Booster K1 机器人侧独立控制桥（Python，订阅 `.../control`、验签并执行；只在机器人上构建/安装，平台端不导入）。
- `bridge/ros2_ws/src/wondermeet_engineai_mqtt/` — 众擎 PM01 只读遥测节点 + 独立控制节点（Python，只有状态切换；2026-12-15 已实机联调，遥测与控制均为机器人上的 systemd 开机自启服务）。
- `bridge/ros2_ws/src/unitree_hg/` — 宇树消息覆盖包。
- `bridge/ros1_ws/` — 高擎 Mini Hi/Pi 的 ROS1 Python 桥。
- `bridge/windows_music_player/` — 功放电脑上的 Windows 播放程序（C# 5，用系统自带 csc 编译），只输出到指定蓝牙设备，断开即暂停。
- `scripts/` — 诊断、测试遥测发布、Mosquitto 配置脚本。`work/` 是临时工作目录，非产品代码。

## 常用命令（Windows 开发机）

```powershell
.\start.ps1 -Mqtt                                     # 启动后端（Python MQTT 传输），端口 8000
.\stop.ps1                                            # 停止
.\.venv-win\Scripts\python.exe -m pytest backend\tests -q
.\.venv-win\Scripts\python.exe -m pytest backend\tests\test_control.py -q   # 控制/群控专项
.\.venv-win\Scripts\python.exe -m pytest backend\tests\test_schedules.py -q # 定时任务专项
cd frontend; npm run build                            # 改前端后重建，再重启后端
.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py --count 3   # 无机器人自测
```

Windows 上没有 `python` 命令，一律用 `.venv-win\Scripts\python.exe`。Mosquitto 作为系统服务监听
`0.0.0.0:1883`。`.env` 中 `WONDERMEET_MQTT_TRANSPORT=cpp_ros2` 只在 Linux 有效。
控制功能默认开启；需要关闭时在 `.env` 设置 `WONDERMEET_CONTROL_ENABLED=0` 并重启后端。

## MQTT 协议（所有品牌通用）

- 话题 `wondermeet/robot/<device_number>/state`，QoS 1，不保留；后端检查话题与 `device_number` 一致。
- 外层 `{"payload": "<内层 JSON 字符串>", "signature": "<小写 hex HMAC-SHA256(payload)>"}`，验签用原始字符串，不要重新序列化。
- 内层：`schema`、`brand`、`model`、`device_number`、`state`（须通过 `Snapshot` 校验，`observed_at` 带时区，允许比平台时钟早 30 s 或晚 15 s）、可选 `source_ip`。`Snapshot` 未定义的字段会被丢弃。
- 设备必须先在平台登记为真实设备，设备编号能匹配且登记品牌/型号有已接入的协议族。

| 品牌 / 型号 | schema | 密钥（.env） | 桥接 |
|---|---|---|---|
| unitree / G1 | `wondermeet.g1.v1` | `WONDERMEET_BRIDGE_TOKEN` | `wondermeet_g1_mqtt`（ROS2 C++） |
| hightorque / Mini Hi、Mini Pi | `wondermeet.hightorque.v1` | `WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN` | `bridge/ros1_ws`（ROS1 Python） |
| booster / K1 | `wondermeet.booster.v1` | `WONDERMEET_BOOSTER_BRIDGE_TOKEN` | `wondermeet_booster_mqtt`（ROS2 C++） |
| future_dynamics / X1 | `wondermeet.vlai.v1` | `WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN` | 机器人机上 Python 包 `wondermeet_vlai_mqtt`（systemd `wondermeet-vlai-mqtt`） |
| agibot / X2、A3 | `wondermeet.agibot.x2.v1`、`wondermeet.agibot.a3.v1`（兼容 A3 桥旧写法 `wondermeet.zhiyuan.a3.v1`、品牌 `zhiyuan`） | `WONDERMEET_AGIBOT_BRIDGE_TOKEN`（可用 `WONDERMEET_AGIBOT_X2_BRIDGE_TOKEN`、`WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN` 一机一密钥） | 机器人机上的 `robot_mqtt_bridge` |
| engineai / ZQ、PM01 | `wondermeet.engineai.v1`（兼容桥端旧写法 `zq-001`） | `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`（PM01 可用 `WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN` 单机覆盖） | ZQ：机器人机上桥；PM01：`wondermeet_engineai_mqtt`（只读遥测 + 独立控制桥） |

按型号配置的密钥优先于品牌级密钥，未配置时回退 `WONDERMEET_BRIDGE_TOKEN` 或本地库生成的密钥。
增加型号或兼容旧桥报文时，修改对应的 `brands/<brand>.py`；新增品牌时登记品牌定义，再编写对应的只读桥接包。

## 控制协议（平台 → 机器人）

控制功能默认开启，`.env` 设 `WONDERMEET_CONTROL_ENABLED=0` 可关闭；单机租约默认 15 s，可用
`WONDERMEET_CONTROL_LEASE_SECONDS` 调整（5–120）。当前给高擎 Mini Hi/Pi、Booster K1 与众擎 PM01 登记了控制能力；PM01 只有状态切换：`idle/lock/stand/amp/terrain/balance`（映射到 ROS `idle/passive/pd_stand/rl_amp/rl_terrain/lower_body_balance`，对应手柄 LB+Start/RB/A/X/Y/↓），不支持移动、动作和群控。

- HTTP：`GET /api/v1/robots/{id}/control`，`POST .../control/takeover`、`/heartbeat`、`/commands`、`/stop`、`/release`。群控：`GET /api/v1/control/group?brand=hightorque`、`POST /api/v1/control/group/commands`。
- 控制话题 `wondermeet/robot/<device_number>/control`，QoS 1、不保留；外层信封与遥测相同，内层 `schema=wondermeet.control.v1`，`command` 含 `session_id`、`sequence`、`action`（`move|state|stop|action`）、`issued_at`、`expires_at` 及 `direction|state|action_id`。
- TTL：move 0.8 s、state 30 s、stop 5 s、action 10 s；`stop` 优先。状态为 `stand/unlock/lock/crouch`
  （K1 另有 `soccer`、`lion`；PM01 为 `idle/lock/stand/amp/terrain/balance`），动作白名单在 `backend/app/control/capabilities.py`：高擎 `dance-1/跳舞1`；
  K1 `get-up/handshake/wave/cancel/lion-prepare/lion-walk/lion-show-1/lion-show-2/kick/power-kick`，
  其中 `kick/power-kick` 只在足球模式下可用，舞狮四步在控制台单独分组（先准备，再行走/表演）。
- 单机接管单会话、带心跳；群控不建租约，一次预检全部通过后逐台发布，`session_id` 以 `group-` 开头，结果只表示平台已发布，不代表机器人已执行。群控对高擎与 Booster K1 开放（名单是 `backend/app/control/capabilities.py` 的 `GROUP_BRANDS`，新增品牌要显式登记），支持统一状态（K1 为阻尼/准备/行走/足球/舞狮模式，`state_labels` 由后端下发）、动作白名单和左转/右转；左转/右转按住发 `move`、松开发 `stop`，不需要二次确认，前后左右运动仍只在单机控制台。Booster K1 群控每批指令带同一个 `command.execute_at`（`issued + WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS`，默认 0.8 s，范围 0.05–3.0 s），`expires_at = execute_at + TTL`，K1 控制桥排队到点执行（名单是 `GROUP_SCHEDULED_BRANDS`）；单机指令和高擎群控不带 `execute_at`，立即执行。
- 定时任务：`GET /api/v1/schedules/catalog`、`GET/POST /api/v1/schedules`、`GET/PUT/DELETE /api/v1/schedules/{id}`、`POST .../start|stop`。任务用开关控制，打开立即执行、关闭立即停止；动作/状态从 `capabilities.py` 白名单下发；单机建租约并心跳，群控复用 `group-<token>` 会话；结束/失败/手动停止都会补发 `stop`（众擎 PM01 例外：只释放租约，不自动补发 `stop`），任务完成后开关自动关闭。控制通道未连接时打开开关保持 `pending`，通道恢复后自动开始，不消耗轮次。动作可带预计 `duration`，定时任务据此等待舞蹈/表演跳完；平台没有完成回执，`duration` 是经验值。细节见 `docs/scheduled-tasks.md`。
- 机器人侧必须由独立控制桥订阅 `.../control`、验签并执行；`bridge/ros1_ws` 仍是只读遥测桥，不包含控制订阅。接口细节见 `docs/robot-control-channel.md`，机器人侧动作接入见 `docs/robot-side-action-requirements.md`，众擎 PM01 状态接入见 `docs/engineai-pm01-bridge.md`。

## 机器人

| 机器人 | 地址 / 用户 | 工作空间 | 密钥文件 |
|---|---|---|---|
| Booster K1 | `booster@<K1 地址>`（已配置免密 SSH） | `~/wondermeet_mqtt_ws` | `~/.config/wondermeet/booster_bridge_token` |
| 宇树 G1 | `unitree@<G1 地址>`（诊断脚本读取 `G1_HOST`、`G1_PASSWORD`） | `~/wondermeet_mqtt_ws` | `~/.config/wondermeet/bridge_token` |
| 未来动力 Vlai X1 | `vlai@<X1 地址>`（已配置免密 SSH） | `~/x_air/publish/modules` | `/etc/wondermeet/bridge.env` 或 `/root/.config/wondermeet/bridge_token` |

K1 要点：ROS 2 Humble；消息包在 `/opt/booster/BoosterRos2Interface/install`（需 source）；DDS 必须用
`FASTRTPS_DEFAULT_PROFILES_FILE=/opt/booster/BoosterRos2/fastdds_profile.xml`；状态话题发布端都是
RELIABLE + TRANSIENT_LOCAL。构建 `bash build_booster.sh`，运行 `bash start_booster.sh`。

## 规则

- **遥测桥只读，控制桥独立**：遥测节点只订阅状态话题，绝不发布控制 / 运动 / RPC 请求话题（如 K1 的 `*Req`、`/joint_ctrl`，G1 的 lowcmd）；控制指令只能由独立控制桥订阅 `.../control` 后执行，不要把控制订阅混入遥测桥。
- **PM01 安全例外**：众擎 PM01 只有状态能力，释放会话、租约到期、时间线结束和控制桥断线/退出都不得自动发送 `stop`（会切阻尼失去支撑）；只有显式 `stop` 才映射 `passive`。详见 `docs/engineai-pm01-bridge.md`。
- 控制/群控/定时任务只能下发 `backend/app/control/capabilities.py` 登记的状态和动作白名单，不在前端或机器人侧硬编码未登记动作。
- 定时任务同样只走独立控制话题，不能因为「定时」就绕过租约、群控预检或 `stop` 安全规则；新增品牌要显式登记控制能力与群控名单后才能出现在定时任务动作库。
- 密钥只放 `.env`（已 gitignore）和机器人的 600 权限文件；不要写进源码、YAML、启动参数、日志或 MQTT 报文，也不要在终端输出里打印。
- 机器人上的 `config/*.yaml`（设备编号、Broker 地址）由用户维护，改动前先确认。
- 健康/故障映射只用实机核对过的字段；含义不确定的保持 `unknown` 或原样上报原始码。
- 修改后端后跑 pytest；测试通过 `create_app(Settings(...))` 使用独立数据库，可注入模拟 MQTT 订阅器和 HTTP 传输。修改前端后运行 `npm run build`。
