# WonderMeet · 场馆机器人工作台

[English](README.md) | 简体中文

按照提供的移动端参考图实现的第一阶段本地项目：浅色背景、蓝绿配色、圆角品牌卡片、底部「机器人 / 场馆监控 / 我的」三栏，同时适配电脑和手机浏览器。

## 目前已实现

- 品牌入口：宇树科技、高擎机器人、未来动力机器人、Booster机器人、众擎机器人、智元机器人。品牌卡片是入口预设；目前宇树 G1、高擎 Mini Hi/Pi、Booster K1、智元 X2、未来动力 Vlai X1、众擎 ZQ 已接通 MQTT；众擎 PM01 的遥测与控制桥接代码已在本仓库实现，尚待实机联调；其余品牌尚未验证。机器人插画为概念示意，不是产品照片。型号可手动输入，预设型号仅用于填写提示，未来动力具体机型待现场确认。
- 品牌下多设备列表、搜索、在线 / 告警筛选、设备详情、最近采集记录。
- 添加设备：品牌、型号、编号、名称、局域网 IPv4、采集服务端口、区域。编号全局唯一，真实设备 IP + 端口不可重复；同一 IP 可配置不同采集服务端口。
- 删除设备：进入设备详情后点底部「移除设备」并确认。删除会同时清除该设备的采集历史（缓存位），释放编号与 IP + 端口占用，数据库开启了增量自动回收，腾出的页会归还文件，可立即用同一编号重新添加。
- 修改设备信息：添加设备后，进入设备详情点「设备名称」或「设备型号」右侧的「修改」；名称最多 60 字，型号最多 40 字（高擎可选 Mini Hi / Mini Hi_Plus / Mini Pi / Mini Pi+，也可手输），编号、IP、端口等登记信息固定不变，修改不影响采集。
- 接管控制台：设备详情内点「进入控制台」，用 W/A/S/D 前后左右、Q/E 左右转，移动固定使用机器人默认速度，松开按键即停止；高擎机器人额外提供站立 / 解锁 / 锁定 / 蹲下四个状态键、动作按钮（当前示例为「跳舞1」，Mini Pi 型号没有动作库，按钮按型号隐藏）和急停。动作也可以由机器人侧手柄 `LT + RT + 十字键上` 触发，但手柄识别需在机器人侧实现。众擎 PM01 只有「零力矩（LB+Start）/ 阻尼（LB+RB）/ 预备站立（LB+A）」三个状态键，没有移动、动作或定时任务入口；释放接管、租约到期和定时任务结束不会自动让它切到阻尼，只有控制台的显式急停才发送 `stop`。平台侧接口已接通且默认开启，可在 `.env` 设置 `WONDERMEET_CONTROL_ENABLED=0` 关闭；机器人侧控制桥目前只有众擎 PM01 已实现（尚未实机联调），其他品牌尚未实现。
- 定时任务：把控制台支持的状态切换和动作编成时间线，用开关控制运行，支持单机与群控；动作库由后端白名单下发，可拖动排序、设置每一步的收尾等待、重复轮次和轮次间隔。打开开关立即执行，关闭即停止并释放控制权；任务跑完或失败后开关自动关闭，避免任务一直挂着。详见 [定时任务（动作编排）](docs/scheduled-tasks.md)。
- G1 只读采集服务协议与后台自动轮询（每 3 秒），接口校验协议、品牌、型号、编号和采集时间。
- 设备与采集记录持久化到 SQLite；遥测到达时立即更新最新快照，历史超量记录在 15 秒内批量裁剪到最近 1000 条，界面显示最近 30 条。
- 演示数据需要主动点「体验演示」载入，所有演示设备均带「演示」标识；可单独清除，不影响真实设备。默认数据库为空。
- 场馆监控：点位添加、删除、持久化；配置 go2rtc 后卡片直接播放摄像头实时画面（WebRTC 子码流），点开看高清主码流。未配置时只显示占位和原因，不显示虚假的在线状态。
- 我的页面：工作人员名称、本地连接设置、接入帮助、数据说明、退出 / 进入本地工作台。工作人员名称仅存在当前浏览器，不是正式账号认证。

## 技术结构

```text
frontend/       Vue 3 + TypeScript + Vite + SVG/Lucide，响应式界面
backend/app/    FastAPI + SQLite，本地持久化和查询 API
backend/tests/  API 数据校验、采集协议、时效及隔离测试
bridge/ros2_ws/ 独立 ROS2 → MQTT 包（wondermeet_g1_mqtt：G1 + 平台接收端；wondermeet_booster_mqtt：Booster K1；wondermeet_engineai_mqtt：众擎 PM01 只读遥测 + 独立控制桥，Python）
bridge/         保留的 SDK2 → HTTP 适配器
start.sh        单一端口启动，后端同时提供已构建的前端
```

本阶段采用 SQLite，免装数据库即可在个人电脑运行。后续设备规模扩大时可迁移 PostgreSQL；MQTT 作为可选的状态上传链路，未启用时仍可使用原有 HTTP 采集服务。前端与后端走 `/api/v1`，不直接访问机器人的 DDS 网络。

品牌和型号接入集中在 `backend/app/brands/` 对应的品牌文件，遥测协议与传输在 `backend/app/telemetry/`，设备登记与数据写入在 `backend/app/robots/`，定时任务编排与执行在 `backend/app/schedules/`。并行运行开发实例时，每个实例使用自己的 `WONDERMEET_DATA_DIR` 和 HTTP 端口；共用 MQTT Broker 时，可给测试桥与对应实例配置独立的话题前缀。测试也可以通过 `create_app(Settings(...))` 注入独立配置。更多开发说明见 [CLAUDE.md](CLAUDE.md)。

### 高擎 Mini Hi 接入

高擎采用 ROS1 / Noetic → MQTT 签名遥测链路。话题、字段映射、签名协议、部署步骤、平台 API 和当前限制见 [高擎机器人接口对接说明](bridge/ros1_ws/README.md)。当前高擎不支持旧 HTTP `/v1/state` 轮询；需启用 MQTT 并注册 `hightorque / Mini Hi`（或 `Mini Pi`）真实设备。Mini Hi 与 Mini Pi 属同一协议族，共用 `wondermeet.hightorque.v1` 与同一桥接密钥。

### 接管控制（平台侧）

控制台只是平台侧的一端。目前只有众擎 PM01 新增了独立控制桥（代码与离线测试完成，尚未实机联调）；高擎 ROS1 桥、宇树 / Booster / 智元 / 未来动力桥都保持只读，这些品牌还没有机器人侧控制桥，所以现在点按键会发布控制消息，但真实机器人不会动作。上线前必须先写控制桥，并逐项核对实机服务名、参数和急停行为。

给机器人侧的实现文档见 [接管控制通道接口文档](docs/robot-control-channel.md)：含 HTTP 接口、MQTT 报文/验签、TTL/看门狗、动作语义、安全规则和联调验收用例；本期「跳舞1 + 手柄组合键」的机器人侧需求见 [机器人侧动作接入需求](docs/robot-side-action-requirements.md)。

- 入口：真实设备详情 → 「进入控制台」。只有 `backend/app/control/capabilities.py` 登记了控制适配器的品牌才显示入口，目前有高擎 Mini Hi/Pi、Booster K1 与众擎 PM01（PM01 仅三个状态键，无移动/动作）。
- 开关：默认开启；`.env` 中设 `WONDERMEET_CONTROL_ENABLED=0` 可关闭。租约默认 15 秒，可用 `WONDERMEET_CONTROL_LEASE_SECONDS` 调整（5–120）。
- HTTP：`GET /api/v1/robots/{id}/control`、`POST .../control/takeover`、`.../heartbeat`、`.../commands`、`.../stop`、`.../release`。同一台机器人同时只允许一个接管会话，第二个接管返回 409；未启用返回 503。
- 群控：高擎 / Booster K1 品牌页 → 「群控」，可选同一型号的 1 台及以上在线真实设备，统一执行状态（高擎为站立 / 解锁 / 锁定 / 蹲下；K1 为阻尼 / 准备 / 行走 / 足球 / 舞狮模式）、动作白名单或左转/右转；左转/右转按住即发、松开停止，不需要二次确认，前后左右运动仍回单机控制台。接口为 `GET /api/v1/control/group?brand=<品牌>` 和 `POST /api/v1/control/group/commands`，开放名单在 `backend/app/control/capabilities.py` 的 `GROUP_BRANDS`；同型号/在线/真实设备全部预检通过才发布，已被单机接管的机器人会拒绝整批。群控不建立租约，使用 `group-` 前缀的一次性 `session_id`，MQTT 报文与单机指令相同；结果只表示「平台已发送」，不表示机器人已执行。K1 动作需机器人处于对应模式（舞狮四步先准备再行走/表演），机器人侧接入方案见 [2026-12-04 群控转向方案](docs/2026-12-04.md) 与 [K1 控制方案](docs/booster-k1-control-plan.md)。
- 指令：`move` 支持 `forward/backward/left/right/turn_left/turn_right`，`state` 支持 `stand/unlock/lock/crouch`，速度字段固定为 `default`。众擎 PM01 只支持 `state` 的 `idle/lock/stand`（对应零力矩 / 阻尼 / 预备站立），不接受 `move` 和 `action`；`stop` 映射为 `passive`（阻尼），仅在显式急停时发送，详见 [众擎 PM01 接入说明](docs/engineai-pm01-bridge.md)。
- MQTT：平台向 `wondermeet/robot/<device_number>/control` 发布 QoS 1 消息，外层仍是 `{payload, signature}` HMAC-SHA256 信封；内层 `schema=wondermeet.control.v1`，`command` 含 `session_id/sequence/action/direction|state|action_id/speed/issued_at/expires_at`。`move` 800 ms 过期，`state` 30 秒，`stop` 5 秒，一次性 `action` 10 秒；`action_id` 只来自能力白名单。
- 安全：会话只授权指令，不维持运动；松开按键、页面隐藏、关闭页面和断网都会停止。`stop` 不要求有效会话，平台侧始终接受。控制消息与遥测使用同一品牌密钥，但走独立话题和独立 MQTT 客户端。**众擎 PM01 例外**：状态切换是姿态指令，释放接管、租约到期、关闭页面、定时任务结束/失败以及控制桥断线或退出都不会自动发送 `stop` 或切到 passive，避免站立时突然失去支撑；只有显式 `stop` 才发送阻尼指令。该例外需要平台与控制桥同时遵守。
- 控制桥要求：只订阅 `.../control`，验签后按 `expires_at` 丢弃过期指令；`move` 必须带看门狗，超过 800 ms 没有新指令就停；`stop` 最高优先级；不要把这部分逻辑塞进只读遥测节点。

### 定时任务（平台侧）

定时任务在控制台能力之上做时间编排：机器人页面右上角「定时任务」打开编辑器，群控弹窗和单机控制台里也能带着当前品牌/型号/机器人直接进入。动作库来自后端 `GET /api/v1/schedules/catalog`，只包含 `backend/app/control/capabilities.py` 白名单里的状态和动作，可以拖动排序、给每一步加收尾等待，并设置重复次数和轮次间隔。任务用开关控制：打开立即执行，关闭立即停止并释放租约；保存编排本身不会启动任务。运行中会显示本轮剩余时间、已用/预计时长和时间进度条，无限循环每轮结束自动重置。

- 单机模式只选一台机器人，执行期间建立控制租约并心跳，结束、失败或手动停止时释放租约并补发 `stop`。**众擎 PM01 例外**：结束/失败/手动停止只释放租约，不自动补发 `stop`。
- 群控模式要求同品牌同型号、最多 32 台，整批预检通过后逐台发布，结束或失败时对已发过指令的机器人补发 `stop`。
- `repeat_count=0` 表示一直循环到关闭开关；普通任务执行完自动关闭开关，重新打开即可再跑。控制通道未连接时打开开关，任务保持 `pending` 且开关保持打开，通道恢复后自动开始。
- 接口：`GET /api/v1/schedules/catalog`、`GET/POST /api/v1/schedules`、`GET/PUT/DELETE /api/v1/schedules/{id}`、`POST /api/v1/schedules/{id}/start|stop`。数据模型、K1 舞狮示例和安全限制见 [定时任务（动作编排）](docs/scheduled-tasks.md)。

### Booster K1 接入

Booster K1（ROS 2 Humble，机载 Ubuntu 22.04 aarch64）走同一条 MQTT 签名链路。发送端是独立包 `bridge/ros2_ws/src/wondermeet_booster_mqtt`（C++，仿照 G1 包），机器人上位于 `~/wondermeet_mqtt_ws`，1 Hz 发布：

- 订阅：`/device_gateway`（心跳、关节温度与关节/IMU/电池状态码）、`/battery_state`（电量/电压/电流）、`/robot_states`（运行模式）、`/fall_down`（摔倒状态）。完整映射见 [包内 README](bridge/ros2_ws/src/wondermeet_booster_mqtt/README.md)。
- 话题：`wondermeet/robot/<device_number>/state`，默认 `K1-001`（`config/k1.yaml`），平台按 `device_number` 校验话题。
- 报文：`schema=wondermeet.booster.v1`、`brand=booster`、`model=K1`，带 `source_ip`。
- 密钥：Booster 专用 `WONDERMEET_BOOSTER_BRIDGE_TOKEN`（与宇树、高擎均不同；未设置时回退通用 `WONDERMEET_BRIDGE_TOKEN`）。机器人侧在 `~/.config/wondermeet/booster_bridge_token`（600）。
- 机器人上：`bash ~/wondermeet_mqtt_ws/build_booster.sh` 构建，`bash ~/wondermeet_mqtt_ws/start_booster.sh` 启动；开机自启见 `bridge/ros2_ws/deploy/wondermeet-booster-mqtt.service`。
- 兼容别名：早期 Booster 桥把 `schema` 写成 `k1-001`、`device_number` 写成 `K1`；映射保存在 `backend/app/brands/booster.py`。新包已发标准值，旧桥全部下线后可删除。
- 自检：`GET /api/v1/health` 的 `mqtt.accepted` 持续增长、`rejected` 不增长；设备详情显示 `Booster K1 ROS2 → MQTT`。

### 智元 灵犀 X2 / A3 接入

智元灵犀 X2（ROS 2 Humble，机载 Ubuntu 22.04）也走 MQTT 签名链路，发送端是机器人自带的 C++ 包 `/home/agi/aimdk/src/robot_mqtt_bridge`（不在本仓库内），1 Hz 发布：

- 订阅：`/aima/hal/pmu/state`（电量/电压/电流/电池温度）、`/aima/sm/system_state`（运行状态）、`/aima/hds/diag_code_list`（诊断码）。只读，不发布任何控制话题。
- 话题：`wondermeet/robot/<device_number>/state`，默认 `X2-001`（`config/x2.yaml`）。
- 报文：`schema=wondermeet.agibot.x2.v1`、`brand=agibot`、`model=X2`。型号族同时接受 `X2 / 灵犀 X2 / 灵犀 X2 Ultra` 三种写法，都映射到同一 schema。
- 密钥：智元专用 `WONDERMEET_AGIBOT_BRIDGE_TOKEN`（未设置时回退通用 `WONDERMEET_BRIDGE_TOKEN`）。机器人侧在 `~/.config/wondermeet/bridge_token`（600）。
- 一机一密钥：同一品牌想给每台机器人单独发密钥时，按「品牌 + 型号」配变量即可，优先级高于品牌级密钥：`WONDERMEET_AGIBOT_X2_BRIDGE_TOKEN`（灵犀 X2）、`WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN`（A3）。变量名由 `token_variable()` 生成，规则是品牌_型号 转大写、非字母数字换成下划线。
- A3（192.168.1.136，机载桥沿用「灵犀 A3」模板）：型号族 `wondermeet.agibot.a3.v1`，桥端实际把品牌写成 `zhiyuan`、schema 写成 `wondermeet.zhiyuan.a3.v1`，平台在 `backend/app/brands/agibot.py` 用 `aliases=('zhiyuan',)` 和 `schema_aliases` 兼容，登记品牌仍写「智元 / agibot」即可。
- A3 报文形状与 X2 不同：`state` 只有 `battery_1`、`battery_2`（各自 `connected / charge_percent / temperature_c`）、`robot_state`（如「待机」）、`has_fault`、`active_fault_count`，没有顶层电量和温度。平台按「双电池取较低一块做电量、取较高温度做温度、`temperature_source=battery_or_bms_max`、`robot_state` 作为工作状态」折算成通用字段；`has_fault=true` 时落一条 `A3_ACTIVE_FAULT` 故障，界面的健康状态变「存在故障」。两块电池的原始读数在设备详情接口的 `battery_1` / `battery_2` 里；前端详情弹窗对这类双电池设备拆成「电池1 / 电池2」两格显示，单电池设备仍显示一格「电池电量」。
- 旧密钥兼容：桥进程在启动时读取 token，改文件后要重启桥。如果旧配置仍使用高擎密钥，`backend/app/brands/agibot.py` 的 `legacy_token_variables` 允许智元遥测用 `WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN` 验签。确认机器人端已切换到智元密钥后，可以删掉这条兼容。
- 温度来源：X2 桥上报 `temperature_source=battery_temperature`（用电池温度本身作来源），平台 `Snapshot` 同时接受 `motor_max`、`battery_or_bms_max`、`battery_temperature` 三种写法；高擎 Mini Pi 新桥的旧写法 `battery` 会归一化成 `battery_temperature` 后入库。
- 依赖：宿主机需要 paho 运行库；本机放在 `/opt/robot_mqtt_bridge_vendor/lib`（`libpaho-mqtt3a/3c/pp3`），由 systemd 单元注入 `LD_LIBRARY_PATH`。
- 手动启动：`bash ~/start_x2_bridge.sh`（前台运行，Ctrl-C 停止；脚本会先检查是否已有实例）。机上另装了 `/etc/systemd/system/x2-mqtt-bridge.service`（`User=agi`，已 `disable`，不开机自启），需要时也可 `sudo systemctl start x2-mqtt-bridge`。
- 常见坑：launch 读的是 **install 里的** `share/robot_mqtt_bridge/config/x2.yaml`，改完 `src/.../config/x2.yaml` 必须 `cp` 到 install 再重启；同一台机器只能有一个 `robot_mqtt_bridge_node`，重复实例会因相同 `client_id` 互相踢下线，旧实例还可能带着旧密钥发报文（被验签拒收）。
- 自检：`GET /api/v1/health` 的 `mqtt.accepted` 持续增长、`rejected` 不增长；设备详情显示 `智元机器人 ROS2 → MQTT`。

### 未来动力 Vlai X1 接入

未来动力 Vlai X1 的桥是机器人机上的 Python 包（`vlai@192.168.1.140`，Ubuntu 22.04），1 Hz 发布签名遥测：

- 话题：`wondermeet/robot/Vlai-001/state`；桥端 systemd 单元 `wondermeet-vlai-mqtt.service`（root 运行，读 `/opt/ros/humble` 与 `/home/vlai/x_air/publish/modules/install`），只作为客户端连 `192.168.1.128:1883`，机器人侧不需要开端口。
- 报文：`brand="Vlai"`、`model="X1"`、`schema="wondermeet.vlai.v1"`。平台品牌 id 是 `future_dynamics`，别名和型号族定义在 `backend/app/brands/future_dynamics.py`。
- 密钥：`WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN`（品牌级），也可用 `WONDERMEET_FUTURE_DYNAMICS_X1_BRIDGE_TOKEN` 做单机密钥。
- `state` 里目前是 `online`、`mqtt_connected`、`service{unit,state,active}`、左右臂 `leader/follower.joints[7] + gripper`，**没有电池/温度字段**。平台的 `Snapshot.arms`（`ArmsSnapshot → ArmPair → ArmReading`）原样接收这四组读数，前端详情弹窗对 `future_dynamics` 品牌显示「左臂/右臂 × 主臂/从臂」的 J1–J7 关节角（由弧度换算为度，1 位小数）与夹爪开合量，不再显示电量、温度；列表卡片显示「双臂 28 轴」。要从桥端补电池/温度，需要先在 payload 里加 `battery_percent`/`temperature` 等字段。
- 自检：`ping 192.168.1.128`（机内 <10ms）、`python3 -c "import socket;s=socket.create_connection(('192.168.1.128',1883),3)"`、`systemctl status wondermeet-vlai-mqtt`；平台侧 `accepted` 增长、`Vlai-001` 变 online、adapter 显示「未来动力 Vlai ROS2 → MQTT」，详情里四个臂组都有数据。

### 众擎 ZQ 接入

众擎 ZQ（EngineAI，ROS 2）的机上桥是从高擎 Mini Pi 模板改出来的，1 Hz 向 `wondermeet/robot/ZQ-001/state` 发布签名遥测，报文里还留着几处旧写法，协议定义在 `backend/app/brands/engineai.py`：

- 报文：`schema="zq-001"`（桥端旧写法，平台协议名是 `wondermeet.engineai.v1`，两者都接受，映射在 `schema_aliases`）、`brand="engineai"`、`model="ZQ"`，带 `source_ip`。
- `state`：`operating_state`、`current_motion_task`、`available_transition_motions`、`battery_percent`、`temperature`、`health_status`、`faults`、`diagnostic_scope`。当前桥还没有接电池话题，电量 / 温度上报 `null`，界面显示为未知。
- 密钥：平台只认专用 `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`（值只在 `.env`；单机 `WONDERMEET_ENGINEAI_ZQ_BRIDGE_TOKEN` 可覆盖），不再接受高擎模板的旧令牌。机器人上的令牌文件（600 权限）必须写入同一个值，改完重启 ZQ 桥；`.env` 只在后端启动时加载，改完要重启后端。
- 型号族目前已接入 `ZQ` 与 `PM01`（PM01 为三状态能力，桥接代码已完成、待实机联调）；`SE01`、`T800` 在品牌目录里可见，但登记后仍显示「品牌接口待接入」，等对应机型的桥接字段核对后再开。
- 只读：平台只订阅状态话题，不向 ZQ 发布任何控制 / 运动话题。
- 自检：`GET /api/v1/health` 的 `mqtt.accepted` 持续增长、`rejected` 不增长；`ZQ-001` 变为 online，设备详情显示「众擎 ZQ ROS2 → MQTT」。

### 众擎 PM01 接入（三状态）

众擎 PM01 复用 `wondermeet.engineai.v1` 协议族，由本仓库的独立包 `bridge/ros2_ws/src/wondermeet_engineai_mqtt` 提供**只读遥测节点**和**独立控制节点**。平台侧能力、前端状态键与机器人侧桥接代码已经完成并通过离线测试，但**尚未在实机上验证**；在获得明确同意前不要部署控制节点，也不要向机器人发送状态指令。

- 状态映射（平台状态键 → ROS2 `/motion/set_motion_state` 的 `target_motion_name`）：

| 遥控器按键 | 平台状态键 | ROS2 状态 | 含义与注意 |
|---|---|---|---|
| LB+Start | `idle` | `idle` | 零力矩，关节去使能，机器人可能失去支撑 |
| LB+RB | `lock` | `passive` | 阻尼（全局软急停），机器人可能倒下 |
| LB+A | `stand` | `pd_stand` | 预备站立 / 四肢硬化；必须满足当前状态机的 `available_transition_motions` 白名单（例如当前为 `idle` 时通常只允许先到 `passive`） |

- 平台显示「零力矩 / 阻尼 / 预备站立」三个状态键；PM01 在 `capabilities.py` 中禁用 `move`、`rotate`、动作和群控，前端隐藏移动卡片和定时任务入口。
- 机器人侧：遥测节点只订阅 `/motion/motion_state`，以 1 Hz 向 `wondermeet/robot/<device_number>/state` 发布签名遥测；控制节点作为独立进程订阅 `.../control`，只接受 `state` 与 `stop`，验签、校验设备号/型号/过期时间/会话与序号，并在执行前核对实时状态白名单。`stop` 映射到 `passive`，始终优先且不要求会话。节点不会自动停用状态，也不会在断线或退出时切到被动阻尼；需要人工通过显式急停或物理遥控器处理。
- 密钥：平台 `.env` 使用 `WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN`（优先）或 `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`；机器人上放在 `~/.config/wondermeet/engineai_bridge_token`（权限 600）。配置文件（设备号、Broker 地址）由使用者维护。
- 构建与运行命令、安全前提和联调清单见 [众擎 PM01 接入说明](docs/engineai-pm01-bridge.md) 与 [桥包 README](bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md)。

### 场馆监控视频（go2rtc + WebRTC）

场馆摄像头不走机器人推帧通道，而是由后端拉起本地 **go2rtc** 视频网关：go2rtc 从摄像头拉 RTSP，H.264 不转码，直接以 WebRTC 推给浏览器。

1. 下载 go2rtc Windows 版（`go2rtc_win64.zip`，GitHub AlexxIT/go2rtc Releases），把 `go2rtc.exe` 放到 `tools\go2rtc\go2rtc.exe`（该目录已在 `.gitignore`）。
2. 在 `.env` 写摄像头账号：`WONDERMEET_CAMERA_USER=admin`、`WONDERMEET_CAMERA_PASSWORD=...`。默认按大华路径拉流（子码流 `subtype=1`，主码流 `subtype=0`），海康等其他品牌用 `WONDERMEET_CAMERA_SUB_PATH` / `WONDERMEET_CAMERA_MAIN_PATH` 改。
3. `.\start.ps1` 启动后，后端自动生成 `backend/data/go2rtc.yaml` 并拉起 go2rtc；增删点位会自动重载。`.\stop.ps1` 会一并结束 go2rtc。
4. 手机等其他设备观看时，Windows 防火墙需放行 WebRTC 端口 `8555`（TCP 和 UDP，可用 `WONDERMEET_WEBRTC_PORT` 改）。首次运行 go2rtc 时系统弹窗选「允许专用网络」即可。

安全设计：

- 生成的 `go2rtc.yaml` 只含 `${WM_CAM_PASS}` 这类引用，密码只通过子进程环境变量传给 go2rtc，不落盘。
- go2rtc 管理 API 只监听 `127.0.0.1:1984`，且每次启动生成随机口令（`local_auth`），网页无法改写它的配置；go2rtc 自带的 RTSP 转发服务（8554）已关闭。
- 浏览器只把 SDP offer 发给 `POST /api/v1/cameras/{id}/webrtc`（`quality=sub|hd`），后端代为转发，前端拿不到 RTSP 地址和密码。
- 视频不落盘、不录像，录像仍由现场 NVR 负责。

注意事项：

- 浏览器 WebRTC 只普遍支持 H.264。若某路黑屏而状态正常，到摄像头网页把对应码流编码改成 H.264（大华子码流通常默认 H.264，主码流可能是 H.265）。
- 进入「场馆监控」页后所有卡片立即连接并持续实时播放（子码流），断线后自动重连（3 秒起逐次加倍，最长 1 分钟；浏览器不支持 H.265 时每分钟重试一次）；离开该页才断开。16 路子码流约 704×576，局域网带宽可承受，手机流量模式下注意用量。
- 卡片右下角按钮可全屏：全屏时自动切到高清主码流，浏览器解不了（如 H.265）会在 8 秒内退回子码流；点卡片本身打开高清弹窗，弹窗里同样可全屏。
- 接口：`GET /api/v1/cameras`（`status`: `ready` / `starting` / `error` / `unconfigured`，附 `status_reason`）、`GET /api/v1/cameras/gateway`、`POST /api/v1/cameras/{id}/webrtc`。同一 IP 不能重复登记（409）。

录像机（海康 NVR，只读）：

- 在 `.env` 写 `WONDERMEET_NVR_HOST=192.168.1.118`、`WONDERMEET_NVR_PASSWORD=...`（账号默认 `admin`）。后端通过 ISAPI（Digest 认证）只读取，不修改录像机任何设置。
- 监控页显示录像机在线路数和硬盘状态（悬停徽标看型号、固件和每块硬盘）；每张卡片按 IP 对应录像机通道，显示「录像机 D15 在线/离线」。
- 实时画面播不出来时（例如 Chrome 不支持 H.265），卡片自动改为显示录像机抓图：卡片每 5 秒刷新，高清弹窗和全屏每 2 秒刷新；实时画面恢复后自动切回视频。
- 录像机状态缓存 10 秒，同一通道抓图缓存 2 秒并合并并发请求，最多 4 个请求同时打到录像机；密码错误（401）后暂停访问 5 分钟，避免录像机锁定账号。
- 接口：`GET /api/v1/cameras/nvr`、`GET /api/v1/cameras/{id}/snapshot`（`image/jpeg`；录像机未配置 503，该 IP 不在录像机里 404）。
- 排查录像机可用脚本：`scripts\probe_hik_nvr.py --scan`（找设备，不需要密码）、`--ip 192.168.1.118`（只读探测）。

### 乐队控制（USB 无线模块）

底部导航「乐队控制」用于宇树乐队和智元（灵犀）乐队演出：连接 → 准备 → 选歌演奏 → 停止 → 结束。USB 无线模块（CH340 / WSN-31，默认 9600 8N1）插在**运行 WonderMeet 的系统电脑**上，由后端直接给乐队设备发指令，不经过 MQTT。

- 手机、平板和其他电脑连同一局域网，打开 `http://<系统电脑 IP>:8000` 就能完成全部操控，不需要 HTTPS，也不限浏览器；多台设备同时打开看到的是同一份状态。能打开网站的人都能操控乐队，请只在可信的局域网使用。
- 演出流程在后端执行：手机锁屏、断网或关掉网页都不影响演奏、自动停止和播放列表。系统电脑不能关机或休眠。
- 点「连接设备」时后端自动查找 CH340 串口；插了多个 CH340 设备时，在 `.env` 用 `WONDERMEET_BAND_PORT=COM3` 指定。提示串口被占用时，关闭系统电脑上正在用它的旧控制页或串口软件。
- 页面右上角可以在宇树乐队和智元乐队之间切换，所有打开的页面一起切换，后端重启后仍是上次选的乐队（首次启动是智元，见 `profiles.py` 的 `DEFAULT_BAND`）。切换不发设备指令、不断开 USB，会清空播放列表；两队各自记住流程状态和歌曲时长。演奏中、等待播放下一首或上次演奏没有停止时不能切换。
- 两队的吉他设备地址都是 `0003`。如果两队在同一信道同时开机，给一队发的吉他指令另一队也会收到；宇树的停止广播也会停到智元的设备。
- 停止方式不同：宇树发广播 `FFFF`，同一信道上的所有设备都会收到；智元不用广播，逐个停止自己的 5 个地址，约需 3 秒。
- 无线模块只发不收，页面状态只表示指令已发出。到歌曲时长后自动停止，也可以随时点「停止演奏」。
- 播放列表：点歌曲右侧的加号（电脑上也可以右键歌曲）选「下一首播放」或「加到列表末尾」。当前歌曲放完 1 秒后发停止，再等 5 秒播下一首；人工停止不会接着播，列表保留。
- 设备不回传播放进度，「放完」按歌曲时长判断，所有歌默认 5 分钟（`DEFAULT_SONG_SECONDS`）。个别歌的时长可在页面上填写，或在歌曲刚放完时点「刚放完，记录时长」，保存在后端数据目录的 `band-<乐队>.json`，所有设备通用。
- 模块被拔出或后端重启后要重新点「连接设备」，并按上次状态恢复（演奏中断开的必须先停止）；播放列表不保留。
- 接口：`GET /api/v1/band`（状态与日志）、`GET /api/v1/band/catalog`（曲目）、`POST /api/v1/band/commands`。`WONDERMEET_CONTROL_ENABLED=0` 时乐队控制也不能连接。
- 曲目编号、BPM、进奏时间和歌手动作在 `backend/app/band/songs.py`，两队的设备地址在 `profiles.py`，发送间隔在 `service.py`，修改后重启后端即可。

### 机器人视频（相机推流）

接管控制台里的「前视画面」不走场馆摄像头，而是由机器人侧的独立推帧桥把 JPEG 帧推给平台；平台只在内存里保留每台设备最新一帧，多开浏览器也只占一份带宽。协议细节见 `docs/robot-camera-channel.md`。

- 推帧：`POST /api/v1/robots/{device_number}/camera/frames`，`Content-Type: image/jpeg`，头带 `X-Bridge-Token`（与遥测同一个 bridge token）和 `X-Device-Number`；单帧 ≤ 1 MiB、每台上限 30 fps，成功返回 `202`。
- 读取：`GET .../camera`（状态）、`.../camera/snapshot`（单帧，无帧 204）、`.../camera/stream`（MJPEG）。控制台每 20 秒查询相机状态；超过 5 s 没有新帧视为断流，前端显示占位并按 20 秒间隔重查状态。MJPEG 默认 20 fps，可用 `WONDERMEET_STREAM_FPS` 调（1–30，非数字退回 20），改完重启后端。
- 机器人侧（K1）：`booster@192.168.1.127:/home/booster/wondermeet_camera`，订阅 `/boostercamera/head/rgb`（NV12 544×448），8 fps、JPEG q70 约 37 KB/帧；`bash run.sh` 启动，`bash run.sh --dry-run --max-frames 3 --save-first /tmp/k1.jpg` 可离线自测。
- 视频不落盘、不录像；推帧桥只发 HTTP，不订阅控制话题，控制链路和急停不受影响。
- 自检：平台更新后 `GET /api/v1/robots/K1-002/camera` 返回 `available:true`、`width/height`，接管面板「前视画面」出图。

### MQTT / C++ ROS2 接入（当前推荐）

链路：G1 的 C++ ROS2 发送节点 → 192.168.1.128:1883 Mosquitto → 本地 C++ ROS2 接收节点 → FastAPI 验签 / SQLite / 前端。后端自动管理 C++ 接收节点的启动、退出和异常重启，不需要单独启动消费者。Mosquitto 由已启用的系统服务启动；它不是 Python/C++ 后端进程的一部分。

本机的 `.env` 已生成随机共享密钥（权限 600，已被 Git 忽略），`bash start.sh` 会自动加载。密钥已同步到 G1 的 `~/.config/wondermeet/bridge_token`（权限 600）。密钥不写进源码、YAML、启动参数或 MQTT 消息；节点用 HMAC-SHA256 签名，后端验证签名、设备编号、采集时间和状态字段。Mosquitto 当前沿用可信局域网的匿名监听；HMAC 验证消息来源和完整性，不加密遥测数据，也不是 Broker 登录口令。

电脑端只需：

```bash
cd /home/yixiao/wondermeet
bash start.sh
```

前端访问 `http://192.168.1.128:8000`。`GET /api/v1/health` 的 `mqtt` 字段给出连接、订阅、接收 / 拒绝计数。配置 `WONDERMEET_MQTT_HOST` 时自动跳过真实 G1 的旧 HTTP 轮询，保留演示设备刷新；清空该变量可恢复 HTTP 模式。设备列表里需登记真实宇树 G1，编号与节点 `device_number` 相同。MQTT 按编号匹配，设备表中的 8091 端口仅供旧 HTTP 适配器使用，不是 MQTT Broker 端口。

独立 ROS2 包 `wondermeet_g1_mqtt` 位于 `bridge/ros2_ws/src/`，G1 已同步到 `/home/unitree/wondermeet_mqtt_ws/src/`，使用同一份源码，包含 g1_mqtt_node（机器人发送端）和 mqtt_receiver_node（本地接收端）。依赖 `rclcpp`、`unitree_hg`、`libmosquitto-dev`、`nlohmann-json3-dev`、`libssl-dev`，首次构建：

```bash
sudo apt install libmosquitto-dev nlohmann-json3-dev libssl-dev
source ~/unitree_ros2/setup.sh
cd ~/wondermeet_mqtt_ws
bash build.sh
```

本地也已编译同一个包，重建执行 `bash bridge/ros2_ws/build.sh`；本地依赖存于被忽略的 .deps/，G1 使用系统依赖。WONDERMEET_MQTT_TRANSPORT=cpp_ros2 使用 C++ ROS2 接收器；设为 python 使用同协议 Python 接收器。C++ 节点通过子进程管道向后端传递消息，数据库、鉴权和签名验证仍由 FastAPI 负责。

G1 端一条命令启动（已编译完成）：

```bash
bash ~/wondermeet_mqtt_ws/start.sh
```

也可标准 ROS2 启动：

```bash
source ~/unitree_ros2/setup.sh
source ~/wondermeet_mqtt_ws/install/setup.bash
ros2 launch wondermeet_g1_mqtt g1_mqtt.launch.py
# 或 ros2 run wondermeet_g1_mqtt g1_mqtt_node --ros-args -p mqtt_host:=192.168.1.128
```

参数见包内 `config/g1.yaml`：设备编号、Broker 地址 / 端口、话题、发布周期、LowState / BMS 超时。修改 YAML 后重新构建；或复制配置后用 `bash start.sh config:=/绝对路径/g1.yaml`。`UNITREE_ROS_SETUP` 可指定本机的宇树 ROS2 环境脚本。

每秒发送一条到 `wondermeet/robot/G1-001/state`（QoS 1、不保留消息）。LowState 超时或 tick 停止更新时暂停发布；BMS 超时则电量为 null。后端忽略重复 / 倒序状态，超时按既有规则转为 stale / offline。电量来自 BMS soc，温度为电机温度最大值，mode_machine 保留原始代码，健康与故障映射未验证，因此健康保持 unknown。仅订阅两个状态话题，不发布机器人控制消息。

旧 bridge/g1_mqtt_publisher.py 和 bridge/mqtt_consumer.py 仅保留历史参考，使用旧的未签名协议，不要与新节点同时运行。

签名协议（UTF-8）：外层 `{"payload":"原始 JSON 字符串","signature":"小写十六进制 HMAC-SHA256"}`；内层沿用 `wondermeet.g1.v1` / `brand` / `model` / `device_number` / `state`，可选 `source_ip`（发送端自身局域网 IP）。MQTT 报文不携带发送方地址，因此设备卡片上的「上报 IP」来自该字段：平台单独存一列，前端优先显示它，登记的 IP 保持不变（它仍是 HTTP 轮询目标，也参与 `real_endpoint` 唯一约束）。字段缺失或不是可信局域网地址时，前端回退显示登记 IP。高擎桥接节点已支持，宇树 C++ 节点暂未上报。

## 本地启动

需要 Node.js 20.19+ / 22.12+（建议使用当前已配置的 Node 26）以及 Python 3.10+。已构建的前端位于 `frontend/dist`，首次运行只需启动后端。

```bash
cd /home/yixiao/wondermeet
bash start.sh
```

电脑访问 `http://localhost:8000`，接口文档 `http://localhost:8000/docs`。

如果 WonderMeet 已在指定端口运行，再执行 `bash start.sh` 会提示现有访问地址并正常退出，不会重复创建进程。若端口被其他程序占用，可使用 `PORT=8001 bash start.sh`；此时访问 `http://localhost:8001`。

移动整个项目目录前，请先在原服务终端按 Ctrl+C 停止服务，移动后再从新目录执行 `bash start.sh`。运行中的 Python 进程会保留启动时的绝对资源路径，目录移动后必须重启。启动脚本会同时检查接口与首页，避免只因接口正常就误判网页可用。

手机连接同一个 Wi-Fi，访问 `http://电脑的局域网IP:8000`。当前开发电脑检测到的地址为 `192.168.1.128`，网络变化后需要重新确认；还需电脑防火墙允许 8000 端口、Wi-Fi 未启用客户端隔离。浏览器打开同一服务时，「连接设置」的后端地址保持留空。

启动脚本只在缺少 `frontend/dist` 时构建；修改前端后运行 `cd frontend && npm run build`，然后重启服务。已打开的页面会在 15 秒内自动切换到新构建：`index.html` 以 `Cache-Control: no-store` 返回，前端每 15 秒比对 `/api/v1/health` 的 `frontend_build`（即 dist 里引用的 bundle 名），不一致就 `location.reload()`。

开发时可用两个终端：

```bash
# 项目目录，后端
.venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload

# frontend/，Vite 自动代理 /api 到 8000
npm run dev
```

### Windows 本机启动

`start.sh` 依赖 bash 和 Linux 版 `.venv`，Windows 上改用等价的 `start.ps1`（把项目拷到 Windows 时，`frontend/dist` 可直接复用，无需重新构建前端）。

```powershell
cd C:\path\to\wondermeet
.\start.ps1                # 或双击 start.cmd
```

- 首次运行自动用系统 Python 3.10+ 创建 `.venv-win`（Linux 的 `.venv` 在 Windows 上不可用，故单独建目录）并安装 `backend/requirements.txt`。没有 Python 时先安装并勾选 Add python.exe to PATH，或用 `$env:WONDERMEET_PYTHON` 指定解释器。
- 若被执行策略拦截，用 `powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1`。
- 默认关闭 MQTT：`.env` 里的 `WONDERMEET_MQTT_TRANSPORT=cpp_ros2` 依赖 Linux 编译的 ROS2 接收节点，Windows 无法启动。需要连 Broker 时用 `.\start.ps1 -Mqtt`（Python 传输，仍需本机/局域网可达的 Mosquitto）。
- `-Port 8001` 换端口；`-Rebuild` 强制 `npm ci` + `npm run build` 重建前端（`node_modules` 是跨平台安装的，从 Linux 拷来的目录必须先 `npm ci`）。
- 手机访问需在 Windows 防火墙放行该端口：`New-NetFirewallRule -DisplayName WonderMeet -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow`（管理员 PowerShell）。
- 测试：`.\.venv-win\Scripts\python.exe -m pytest backend\tests -q`。

#### Windows 停止

```powershell
.\stop.ps1               # 停掉本目录启动的所有后端，Mosquitto 服务保留（开机自启，机器人还在用）
.\stop.ps1 -Port 8001    # 只停用 --port 8001 启动的那个实例
.\stop.ps1 -DryRun       # 只预览会结束哪些进程，不动手
.\stop.ps1 -StopBroker   # 连 1883 的 Broker 一起停；停 Mosquitto 服务需要管理员 shell
```

或双击 `stop.cmd`。脚本按「命令行含 `backend.app.main` + `uvicorn` 且引用本目录 `.venv-win`」识别进程，不会误杀其他 Python。注意 Windows 的 `.venv-win\Scripts\python.exe` 只是个启动器，真正监听端口的是它派生的子进程（基础解释器），所以脚本会先杀子进程再由父进程收尾，避免“显示停了但端口还被占”。端口若被别的程序占用会明确报出来而不动手。停完会提示用哪个命令重新启动（`.env` 配了 MQTT 就提示 `.\start.ps1 -Mqtt`）。

#### Windows 上的 MQTT Broker

发送端日志里的 `MQTT connection refused (rc)` / `MQTT disconnected; retrying` 是**连不上 Broker**，与后端验签无关；先确认 192.168.1.128:1883 真有进程在监听（`Get-NetTCPConnection -LocalPort 1883 -State Listen`）。

推荐安装 Mosquitto（之后作为系统服务随 Windows 自启）：

```powershell
winget install EclipseFoundation.Mosquitto
# 注意：2.x 安装包自带的 mosquitto.conf 只有注释，等价于「只听 127.0.0.1、不允许匿名」，
# 局域网里的机器人连过来仍然是 connection refused / not authorized。
```

装完后**用管理员 PowerShell**跑一次项目里的配置脚本（改成 `0.0.0.0:1883` + 允许匿名 + 重启服务 + 放行防火墙，可重复执行）：

```powershell
cd C:\Users\23660\Desktop\wondermeet
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-mosquitto.ps1
```

脚本会备份原 `mosquitto.conf`（`mosquitto.conf.bak-wondermeet`）、停掉占用 `0.0.0.0:1883` 的临时 Broker，并校验服务确实监听在 `0.0.0.0:1883`。

完全不想提权时，可以用已安装的 Mosquitto 自带配置启动一个前台实例（Windows 允许多个进程分别绑定 `0.0.0.0` 与 `127.0.0.1` 的同一端口）：

```powershell
& "C:\Program Files\mosquitto\mosquitto.exe" -c scripts\mosquitto.conf -v   # 保持窗口不要关
```

或改用随项目的 amqtt 开发用 Broker：

```powershell
.\.venv-win\Scripts\python.exe -m pip install amqtt        # 仅需一次
.\.venv-win\Scripts\amqtt.exe -c scripts\mqtt_broker.yaml  # 保持这个窗口不要关
.\start.ps1 -Mqtt                                          # 另一个窗口
```

不带机器人也能验证整条链路（用 `.env` 的共享密钥签一帧 G1 数据发到同一主题）：

```powershell
.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py --count 3
.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py --host 127.0.0.1 --number G1-001
```

`GET /api/v1/health` 的 `mqtt` 字段给出 `connected` / `subscribed` / `accepted` / `rejected`；被拒时后端日志现在会打印具体原因，例如 `Rejected MQTT telemetry (ValueError: Invalid signature)`、`... (ValueError: Register the real G1 before ingesting telemetry)` 或 `... (ValueError: MQTT topic identity mismatch)`。

## 连接真实 G1：IP 之外还需要采集服务

**下面是保留的 SDK2 → HTTP 旧适配方式；当前推荐使用已接入实体 G1 的 C++ ROS2 → MQTT。** 不能仅凭 IP 能 ping 通，就把机器人显示为在线或无故障。

G1 官方 SDK2 使用 DDS；本项目不假定原生机器人提供 HTTP `/v1/state`。随项目提供的 `bridge/g1_bridge.py` 在能够读取指定 G1 DDS 的开发计算机或机载计算机运行，将状态转换为平台协议。

```text
G1 的 rt/lowstate
      ↓ SDK2 / DDS（按实际网卡、域与网络环境配置）
G1 只读采集服务 :8091/v1/state
      ↓ 场馆 Wi-Fi / HTTP
WonderMeet 后端 :8000 → 网页
```

1. 按宇树官方文档安装 SDK2 Python 及其 CycloneDDS 依赖。
2. 确认开发计算机能够读到唯一一台 G1 的 `rt/lowstate`，不要运行会切换运动模式或发送控制命令的示例。
3. 在该计算机运行（网卡名必须按实际情况修改）：

```bash
python3 bridge/g1_bridge.py --interface eth0 --domain 0 --number G1-001 --port 8091
```

4. 在网页添加设备，填 `G1-001`、采集服务主机 IP 和端口 `8091`。如果采集服务在机器人机载计算机上运行，填对应主机的 IP；不是任意一个原生机器人 IP。
5. 收到有效新鲜数据后才显示在线。未收到 DDS 数据时，采集服务返回 503；接错编号、旧数据、协议不符均不会刷新在线时间。

**多机注意**：SDK 的示例话题不是按本平台的 IP/编号天然隔离。多台 G1 处于同一 DDS 网络时，不能把收到的任意一台数据贴到指定编号。需要按官方支持方式实现网卡 / 域 / 网络隔离，或每台部署独立的机载采集服务。不同采集主机使用相同端口没有问题。

### 当前 G1 映射范围

仅订阅 `unitree_hg.msg.dds_.LowState_` / `rt/lowstate`，利用 tick 判断是否有新数据；温度取可用电机温度的最大值。

电池、工作模式、完整故障码未作未经验证的推断，字段保持 `null` / `unknown`。因此当前实体接入不能承诺“整机无故障”；需要现场确认型号、固件及相关诊断话题，再扩展映射。采集器中没有 `ChannelPublisher`、模式切换、低层控制或运动指令。

### 采集服务协议

```http
GET http://采集主机IP:8091/v1/state
```

```json
{
  "schema": "wondermeet.g1.v1",
  "brand": "unitree",
  "model": "G1",
  "device_number": "G1-001",
  "state": {
    "observed_at": "2026-11-16T10:00:00+08:00",
    "battery_percent": null,
    "health_status": "unknown",
    "operating_state": "unknown",
    "temperature": null,
    "faults": [],
    "diagnostic_scope": "填写已验证的诊断覆盖范围"
  }
}
```

上面时间仅是协议示例；实际必须使用当前采集时间、包含时区，电脑与采集主机需校时。后端拒绝比当前早 30 秒以上、或未来 15 秒以上的消息。显示状态按接收时间和采集时间两者中较旧者计算：5 秒内在线，5–15 秒数据超时，超过 15 秒离线。未收到过状态显示待接入，支持的 G1 查询失败后显示离线。健康状态在数据超时 / 离线时变为未知。

## API 入口

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | `/api/v1/health` | 服务健康 |
| GET | `/api/v1/brands` | 品牌列表 |
| GET / POST | `/api/v1/robots` | 查询 / 添加设备 |
| GET / PATCH / DELETE | `/api/v1/robots/{id}` | 详情 / 改名称或型号（`{"name": "新名称", "model": "Mini Pi"}`，两者至少一项，不动编号、IP 等登记信息） / 删除（连同采集历史，释放编号与 IP + 端口） |
| POST | `/api/v1/robots/{id}/refresh` | 立即查询采集服务 |
| GET | `/api/v1/robots/{id}/telemetry?limit=30` | 采集历史 |
| POST | `/api/v1/robots/{id}/telemetry` | 推送状态，需 `X-Bridge-Token` |
| GET | `/api/v1/schedules/catalog?brand=booster` | 定时任务可选型号、机器人和动作/状态白名单 |
| GET / POST | `/api/v1/schedules` | 定时任务列表 / 新建 |
| GET / PUT / DELETE | `/api/v1/schedules/{id}` | 定时任务详情 / 替换 / 删除 |
| POST | `/api/v1/schedules/{id}/start` | 打开开关并执行定时任务 |
| POST | `/api/v1/schedules/{id}/stop` | 关闭开关、停止并停用定时任务 |
| POST / DELETE | `/api/v1/demo` | 载入 / 清除演示 |
| GET / POST | `/api/v1/cameras` | 监控点位 |
| DELETE | `/api/v1/cameras/{id}` | 删除监控点位 |

HTTP 推送接口为其他适配器保留，令牌使用 `WONDERMEET_BRIDGE_TOKEN` 环境变量，未配置时在 SQLite settings 中生成。旧 HTTP bridge 使用轮询；新 MQTT 接入直接写入同一快照服务，使用同一个共享密钥验签。

## 后续移植手机 App

已采用移动端布局、安全区间距、触摸控件与前后端 API 分离，并附 `frontend/capacitor.config.ts`。这是打包入口，不是已经生成的 APK / IPA。确认应用标识后，后续安装 `@capacitor/android` / `@capacitor/ios`，运行 `npx cap add android` / `npx cap add ios` 并同步 dist，再用 Android Studio / Xcode 签名构建。

应用商店版本还需完成正式身份认证、HTTPS、原生局域网权限、隐私声明、签名和审核。iOS 构建需要 macOS / Xcode。不要把本地数据库或开发用 HTTP 直接当成正式服务。原生包装访问独立后端时，需要配置后端地址、明确 CORS 来源及平台网络权限。

## 测试与配置

```bash
.venv/bin/python -m pytest backend/tests -q
cd frontend && npm run build
```

本地数据库默认保存在 `backend/data/wondermeet.db`。环境配置示例见 `.env.example`，`start.sh` 自动加载 `.env`；直接启动 uvicorn 时需自行 export。完整重装前端可用 `npm ci`，Python 环境的本次精确依赖见 `backend/requirements.lock.txt`。

当前是可信局域网开发原型，Web CRUD 没有正式鉴权。不要直接暴露到公网。

## 宇树官方源码参考

- SDK2 Python：https://github.com/unitreerobotics/unitree_sdk2_python
- G1 低层示例（只参考状态订阅，勿照搬运动控制）：https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/g1/low_level/g1_low_level_example.py
- G1 LowState 消息结构：https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/idl/unitree_hg/msg/dds_/_LowState_.py
