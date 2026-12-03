# G1 工作状态、诊断与告警实施方案

核对日期：2026-11-17。对象：G1-001（192.168.1.119），平台 192.168.1.128。

## 1. 官方依据与本次修正

以下网页是字段及接口依据，不是需要在实机执行的操作指令。

| 官方资料 | 本次核对的信息 |
| --- | --- |
| [G1 开发说明](https://support.unitree.com/home/zh/G1_developer/about_G1) | 机型、关节索引与配置 |
| [底层服务接口](https://support.unitree.com/home/zh/G1_developer/basic_services_interface)（页面更新 2025-10-21） | LowState.mode_machine 是 G1 机型；4=23DoF，5=29DoF，6=27DoF（29DoF 锁腰）；MotorState 包含 motorstate、两路电机温度、电压等 |
| [高层运动服务接口](https://support.unitree.com/home/zh/G1_developer/sport_services_interface)（页面更新 2026-11-04） | SportModeState 的 fsm_id、fsm_mode、task_id、task_time；固件 1.5.1 起支持状态话题；29DoF 的部分新版 ai_sport 将走跑模式 801 改为 802 |
| [常见错误及释义](https://support.unitree.com/home/zh/G1_developer/common_istakes_and_definitions)（页面更新 2024-10-25） | 设备总状态、电机状态的错误位表 |
| [设备状态服务接口](https://support.unitree.com/home/zh/G1_developer/robot_state_client_interface)（页面更新 2025-11-19） | 部分功能尚未开放；5201/5202 是服务开关 RPC 错误，不是硬件健康码；不能把该接口当作已开放的完整诊断 API |

截图中的 mode_machine:5 应解释为 **29 自由度机型**。它不能说明机器人在站立、行走或待机。

本次工作状态采用 /sportmodestate 的 unitree_hg/msg/SportModeState，只被动订阅：

| fsm_id | 页面名称 |
| --- | --- |
| 0 / 1 | 零力矩 / 阻尼 |
| 2 / 3 / 4 | 位控下蹲 / 位控落座 / 锁定站立 |
| 706 / 702 | 平衡下蹲、蹲起 / 躺起 |
| 1000 / 1001 | 用户控制模式 / 自适应起身 |
| 500 / 501 | 常规运控 / 常规运控（三自由度腰） |
| 801 / 802 | 走跑运控（具体编号与软件版本相关） |

fsm_mode=0 表示静态、允许切换到其他模式；1 表示动态、不允许切换到大部分模式。**不是行走速度的直接判断**。例如“走跑运控 · 静态”表示处于走跑控制器且可切换，不保证正在行走。未知码原样展示；3 秒没有新运控消息则显示“运控数据超时”，不拿机型码代替工作状态。

温度名称改为“电机最高温度”，取本机 29 个关节的两路温度最高值，不代表电池温度或整机温度。LowState 的 35 个槽位含预留项；其他机型须明确安装关节索引后再配置，不能直接把前 23 项当成 23DoF 全部关节。

## 2. 实机勘察及当前接入边界

2026-11-17 通过只读 ROS2 查询确认存在以下话题。存在发布者不等于已经收到有效样本。

| 话题 | 图中发现的类型 | 当前状态 / 下一步 |
| --- | --- | --- |
| /lf/lowstate | unitree_hg/msg/LowState | 已采集电机温度和 tick；下一步带上 motor_state[i].motorstate |
| /lf/bmsstate | unitree_hg/msg/BmsState | 已采集 SOC；bmsstate[5] 的分组含义、量纲和有效值仍需核对版本 |
| /sportmodestate | unitree_hg/msg/SportModeState | 本次新增采集运控状态；旧 ROS2 包缺该类型，已在本项目 overlay 补充官方四字段定义 |
| /lf/sportmodestate | 同时出现 unitree_go 与 unitree_hg 两种类型 | 不选作默认；避免同名多类型订阅混淆 |
| /selftest | std_msgs/msg/String | 等待捕获有效原始样本、核对设备总错误字段来源与结构；本次限时读取未收到样本 |
| /lf/battery_alarm | std_msgs/msg/String | 等待有效原始样本及固件对应协议；本次限时读取未收到样本 |
| /lf/mainboardstate | unitree_hg/msg/MainBoardState | state[6] 不能直接当作设备总错误；先拿官方/厂商版本说明验证 |
| /servicestate /servicestateactivate | std_msgs/msg/String | 服务可用性候选数据源；不把缺失导航等可选服务当硬件故障 |

当前页面保持“健康未知”，因为硬件诊断尚未接入。空 faults 只说明没有上报告警，不能证明整机健康。

实机联调结果：新增消息包在本机和机器人均编译成功；已有 Unitree 消息定义逐项比对无差异。新采集进程已通过 MQTT 上传 fsm_id=0、fsm_mode=0，页面显示“零力矩 · 静态”，机型配置独立显示“29 自由度 · 5”。前端构建及后端测试通过。

## 6. 实机自测接入结果（2026-11-17）

通过 `unitree@192.168.1.119` 只读登录并核对 ROS2：

- `/selftest` 存在，类型为 `std_msgs/msg/String`，有发布者，但在连续等待窗口内没有有效消息。
- `/lf/battery_alarm` 存在，类型为 `std_msgs/msg/String`，有发布者，但在连续等待窗口内没有有效消息。
- `/lf/mainboardstate` 存在，类型为 `unitree_hg/msg/MainBoardState`，读取到 `state=[32,0,0,0,0,0]`、主板温度首项49；官网没有把该 `state[0]` 明确映射为设备总错误位，因此暂只上传原始值，不把32判成故障。

采集器已持续只读订阅上述三个话题并上传 `selftest_raw`、`battery_alarm_raw`、`mainboard_state_raw`。只有收到非空且不是 `0/OK/正常/无故障` 的自测文本才产生自测预警；电池告警文本产生故障级别。没有消息表示“未收到该诊断源”，不会伪造正常状态。

## 3. 规则如何落地

### A. 官方电机故障位：第一批硬件诊断

数据源：LowState.motor_state[i].motorstate。保留完整 uint32，用按位与分别解码；不能对整个值做等值匹配。举例 0x201=0x1|0x200，应同时报告过流和绕组过热。关节索引按照实际安装配置，29DoF 使用官方 0–28 索引；不扫描预留槽位。

| 位掩码 | 官方含义 |
| --- | --- |
| 0x1 | 过流 |
| 0x2 / 0x4 / 0x8 | 瞬态过压 / 持续过压 / 瞬态欠压 |
| 0x10 / 0x20 / 0x40 | 芯片过热 / MOS过热或过冷 / MOS温度异常 |
| 0x80 / 0x100 / 0x200 | 壳体过热或过冷 / 壳体温度异常 / 绕组过热 |
| 0x400 / 0x800 / 0x1000 | 转子编码器1错误 / 转子编码器2错误 / 输出编码器错误 |
| 0x2000 / 0x4000 / 0x8000 | 标定或BOOT数据错误 / 异常复位 / 电机锁定、主控认证错误 |
| 0x10000 / 0x20000 | 芯片验证错误 / 标定模式警告 |
| 0x40000 / 0x80000 | 通信校验错误 / 驱动版本过低 |
| 0x40000000 / 0x80000000 | 电机端判断PC连接超时 / PC端判断电机断联超时 |

原始位表采用官方定义；页面 severity 是平台策略，需要在规则中标注 policy_version。建议保护、断联、编码器故障立即记 fault；标定警告记 warning；其余按现场审核配置。未知位单独展示“未识别错误位 0x...”，保留 raw，不可静默丢弃。

### B. 官方设备总错误：第二批，先确认承载字段

官方已定义如：0x2 下层反馈超时、0x4 IMU反馈超时、0x8 电机反馈超时、0x10 电池反馈超时、0x100 电机状态错误、0x1000 软急停、0x80000 主板判断电池欠压保护、0x100000 主板判断电机欠压保护。

**阻塞点不是缺错误码表，而是当前版本究竟从哪个实机消息字段取得设备总错误字。** 先捕获 /selftest、/multiplestate 等有效样本，与原厂 App 的自然出现的同一事件对照；向宇树确认固件版本对应协议。未核实前不能把 MainBoardState.state[0] 或任意整数套进错误表。官网个别错误描述有复合文字，完整字典以当前官网逐项核对，不自行纠正文案后假装是原厂定义。

### C. 电池和趋势预警：与官方保护分开

SOC 已有；电池电流、电芯电压、温度、bmsstate[5] 需要确认单位、比例、分组、无效值和报警位。不解析含义不明的 String 成功就当健康；无消息也不等同“无报警”。

低电量可配置平台预警：建议 warning≤20%、critical≤10%，分别恢复到≥25%、≥15%；这些是**待现场确认的管理阈值，不是宇树官方保护阈值**，默认不启用。温度预警先使用官方保护位；趋势阈值须按外表/绕组/电池分别取得型号阈值后启用，不统一编造 60°C/80°C。

### D. 通信和数据质量：平台自己的诊断

当前连接逻辑：5秒未收新数据“数据超时”，15秒“离线”；LowState 的 tick 冻结3秒暂停机器人上报，BMS超过10秒电量为空，运控超过3秒运控状态未知/超时。以上都是平台采集策略。

后端应另外派生 SOURCE_LOWSTATE_TIMEOUT、SOURCE_BMS_TIMEOUT、SOURCE_MOTION_TIMEOUT、MQTT_DISCONNECTED、CLOCK_SKEW 等事件，记录来源年龄和最后成功时间。机器人断网后无法自己发布告警，因此离线必须由后端时钟判定。离线不能清除之前已发生的硬件故障，只将当前可判断性标为未知。

## 4. 代码与数据协议设计

保持同一个 C++ ROS2 包，机器人端负责只读采集；后端负责持久化、规则和事件生命周期，前端负责显示。MQTT 子进程仍随后端启动。

1. C++ 增加 diagnostics 原始结构：device_error_raw（可空）、motors[{index,error_raw,temperature_raw[2]}]、battery_raw、sources[{topic,last_received_at,age_ms,available}]、firmware_version、mapping_version。完整数据走现有 HMAC 签名，保持 1Hz、QoS1、不保留消息。
2. 后端先验证签名、身份、时间和范围，再统一解码。以 robot_id + subsystem + component + code 作为事件键；同一事件重复采样只更新 last_seen，不重复新增。
3. 增加 SQLite alarm_events 表：first_seen、last_seen、resolved_at、acknowledged_at、raw_value、severity、source、policy_version、message、operator_action。必要时增加状态转换表；事件保存独立于现有仅1000条的遥测历史，建议默认90天可配置。
4. API：GET /robots/{id}/diagnostics（覆盖范围与原始码），GET /robots/{id}/alarms?status=active|resolved，POST /alarms/{id}/ack。确认告警只记已读，不清故障；不实现自动复位/运动控制。
5. 前端显示“部位 + 异常 + 首次/最近发生 + 官方码/平台规则 + 建议处理 + 是否已恢复”，fault红、warning黄、数据不足灰。告警条数按活动事件，不按 MQTT 消息计数。

健康汇总：有有效故障=>fault；仅有预警=>warning；无异常且**必需诊断来源均新鲜、字典匹配**=>normal（文案“已接入项正常”）；缺失、超时或未知位=>unknown/覆盖不完整。通信状态、健康状态、运控状态互相独立。

去抖建议：官方保护/急停等关键位立即激活；趋势 warning 连续3个1Hz样本触发；消除需5个连续正常样本及阈值回差。通信失联期间不累计“正常恢复”样本。发生中的故障即使被确认也继续显示。

## 5. 分阶段验收

- **本次已做**：移除适配器行；纠正机型/运控字段；中文运控名称与独立超时；显示机型配置；温度标注；接入 `MotorState.motorstate` 官方电机故障位；故障设备进入前端“告警模式”；保留未覆盖诊断时的健康未知。
- **第一阶段剩余**：增加后端来源超时事件和独立告警持久化；先用脱离真实设备注册表的测试夹具验证，不向实机注入故障。
- **第二阶段**：取得有效 /selftest、电池告警样本及版本协议，接设备总错误和BMS；与原厂App同时间对照核验。
- **第三阶段**：经现场确认后启用低电量、温升趋势规则，增加告警历史、确认与恢复界面。

验收必须覆盖：组合位、最高位0x80000000的无符号解码、未知位、预留电机排除、错误包/旧包/HMAC失败、BMS过期但其他状态仍新鲜、运控失联但LowState正常、离线不自动恢复故障、重复包只产生一个事件、历史状态不按当前时间重算采样时的运控含义。所有实机操作仅订阅/查询；不得为了测试主动制造欠压、过温、急停或切换控制模式。
