# 高擎机器人接口对接说明

核对日期：2026-11-20。本文基于项目现有代码整理，适用高擎 Mini Hi。接口已实现不代表完成实机验收；固件码表、字段单位和现场话题仍需核实。

## 1. 对接架构

高擎 ROS1 Noetic 话题 → Python 节点 fsm_mqtt_bridge → MQTT Broker → 平台接收器 → FastAPI 验签与校验 → SQLite → 网页。

- 品牌：hightorque；型号：Mini Hi / Mini Pi（`_`、`+`、空格等后缀写法视为同族；注意大小写）；协议：wondermeet.hightorque.v1。平台里可随时在设备详情中修改型号，不影响桥接。
- 节点只订阅机器人状态，不发布运动指令、不切换模式、不提供故障复位。平台接管控制会向 `<topic_prefix>/<device_number>/control` 发布签名消息；本节点不订阅该话题，也不要往本节点里加控制逻辑。需要控制时另建控制桥，并保持本节点只读。控制桥的报文格式、验签、TTL/看门狗和验收用例见 [接管控制通道接口文档](../../docs/robot-control-channel.md)。
- 平台可使用 Python 或现有 C++ ROS2 MQTT 接收器。Python 接收模式无需在平台安装 ROS2，机器人侧仍是 ROS1。
- 本包没有 HTTP GET /v1/state 服务。后端旧 HTTP 轮询仍固定按宇树 G1 校验，不能用于高擎。
- IP、路径和编号为默认值或示例，需按现场修改。

## 2. ROS1 订阅接口

| 默认话题 | ROS 类型 | 使用字段 | 上传用途 |
| --- | --- | --- | --- |
| /fsm_state | std_msgs/Int32 | data | operating_state；控制上报新鲜度 |
| /battery_level | std_msgs/UInt8 | data | battery_percent，要求 0–100 |
| /battery_current | std_msgs/Float32 | data | battery_current |
| /battery_voltage | std_msgs/Float32 | data | battery_voltage |
| /battery_temperature | std_msgs/Float32 | data | battery_temperature，参与最高温计算 |
| /battery_bms_temperature | std_msgs/Float32 | data | battery_bms_temperature，参与最高温计算 |
| /bms_error | std_msgs/Int8 | data | bms_error_raw，非 0 生成故障 |
| /error_joint_states | sensor_msgs/JointState | name[] | 每个名称生成关节故障，不解析位置、速度或力矩 |
| /diagnostics | diagnostic_msgs/DiagnosticArray | status[].level/name/message | level > 0 生成预警，不上传完整原始数组 |

所有话题名称可通过 YAML 修改。电流、电压、温度均原值直传，没有比例或单位换算；需现场确认 A、V、°C、正负方向和无效值约定。

### FSM 映射

工作状态格式：fsm:<数值>:<名称>。未知码保留数值并标记 UNKNOWN。下表为代码内置映射，需与实际固件确认；ERROR、PROTECTION_SHUTDOWN 当前只改变文本，不自动生成故障。

| 数值 | 名称 | 数值 | 名称 |
| --- | --- | --- | --- |
| 0 | INIT | 1 | ERROR |
| 2 | CANDIDATE_DEFAULT | 3 | CANDIDATE_CUSTOM |
| 4 | CANDIDATE_REMOTE | 5 | EXEC_DEFAULT |
| 6 | EXEC_CUSTOM | 7 | EXEC_REMOTE |
| 8 | PROTECTION_SHUTDOWN | 9 | CANDIDATE_CALIBRATION |
| 10 | EXEC_CALIBRATING | 11 | EXEC_CALIBRATION_SUCCESSFULLY |
| 12 | EXEC_CALIBRATION_FAILED | 13 | CANDIDATE_TEACHING |
| 14 | EXEC_TEACHING | 15 | CANDIDATE_DEVELOP |
| 16 | EXEC_DEVELOP | — | — |

### 上报时序与来源新鲜度

- FSM 回调立即尝试发布；相同状态距离上次成功入队不足 min_publish_interval 时跳过。状态变化不受该限制。
- 另外每 publish_period 发送心跳，默认 1 秒不是最大上报频率。
- 未收到 FSM 不发包；距最近一次 FSM 回调超过 fsm_timeout 则暂停心跳。重复的相同 FSM 值也会刷新时间，没有检测上游内部数据冻结。
- 电池和诊断仅缓存最近值，不单独触发发布，也没有独立超时。未收到的数值为 null、列表初始为空；旧值持续复用，直到新消息覆盖或重启。
- observed_at 是组包时系统 UTC 时间，不是原始 ROS header 时间。

## 3. MQTT 协议

| 项目 | 约定 |
| --- | --- |
| 发送话题 | <topic_prefix>/<device_number>/state，默认 wondermeet/robot/HT-001/state |
| 平台订阅 | <topic_prefix>/+/state |
| QoS / retain | 1 / false |
| Client ID | 默认 `<device_number>-telemetry-<hostname>-<pid>`，可用 `~client_id` 覆盖；同一 id 的第二条连接会把上一条挤下线，日志表现为 `MQTT disconnected, return code 1` 加 `MQTT publish failed with code 4` |
| keepalive / 重连 | 30 秒 / 1–30 秒退避 |
| 编码 / 大小 | UTF-8 JSON；平台拒绝超过 65536 字节的完整消息 |
| 签名 | HMAC-SHA256，64 位小写十六进制 |
| 来源地址 | 可选字段 source_ip；MQTT 报文本身不带发送方 IP，平台若要显示真实地址只能由发送端上报 |

### 3.1 内层 payload 示例

日期仅为结构示例，实际发送必须生成当前时间。source_ip 可选，缺省时平台显示登记的 IP。

~~~json
{
  "schema": "wondermeet.hightorque.v1",
  "brand": "hightorque",
  "model": "Mini Hi",
  "device_number": "HT-001",
  "source_ip": "192.168.1.119",
  "state": {
    "observed_at": "2026-11-20T02:00:00.123456Z",
    "battery_percent": 81,
    "temperature": 34.5,
    "temperature_source": "battery_or_bms_max",
    "operating_state": "fsm:5:EXEC_DEFAULT",
    "health_status": "unknown",
    "faults": [],
    "battery_current": 1.2,
    "battery_voltage": 24.1,
    "battery_temperature": 33.0,
    "battery_bms_temperature": 34.5,
    "bms_error_raw": 0,
    "diagnostic_scope": "ROS1 /fsm_state、battery、bms_error、error_joint_states、diagnostics；高擎原始字段按话题上传。"
  }
}
~~~

### 3.2 state 字段与告警

| 字段 | 类型 / 平台限制 | 含义 |
| --- | --- | --- |
| observed_at | 必填，带时区 ISO8601 | 节点输出 UTC、微秒和 Z 后缀 |
| battery_percent | number / null，0–100 | 电量原值 |
| temperature | number / null，-50–200 | 两路电池 / BMS 温度可用值的最大值，都没有则 null |
| temperature_source | 固定 battery_or_bms_max | 不是电机温度或整机温度 |
| operating_state | string，最多 80 字符 | fsm:<code>:<name> |
| health_status | normal / warning / fault / unknown | 有 fault 则 fault；仅有预警则 warning；无告警仍为 unknown，不主动输出 normal |
| faults | array，最多 100 项 | 见下表 |
| battery_current / battery_voltage | number / null | 原值直传 |
| battery_temperature / battery_bms_temperature | number / null | 原值直传，无单独范围限制 |
| bms_error_raw | integer / null，-128–127 | Int8 原值 |
| diagnostic_scope | string，最多 300 字符 | 固定描述订阅范围，不代表来源全部新鲜 |

| 条件 | code | severity | 其他字段 |
| --- | --- | --- | --- |
| BMS 错误非 0 | HT_BMS_ERROR | fault | source 为话题名；raw_value 为原始错误码 |
| 每个错误关节 name | HT_ERROR_JOINT_<name> | fault | source 为话题名 |
| diagnostics level > 0 | HT_DIAGNOSTIC_<处理后的name> | warning | source 为话题名；message 为 name：message |

诊断 name 中非 ASCII 字母、数字、下划线的连续字符替换为下划线。当前 level=1、2、3 全部映射 warning。Fault 的 code 最多 80、message 最多 300、source 最多 120 字符；可选 raw_value 为 0–4294967295。

### 3.3 外层 envelope 与签名

外层包含 payload（内层 JSON 字符串）与 signature（签名字符串），payload 不能直接传 JSON 对象。节点计算顺序：

~~~python
body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
signature = hmac.new(
    secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256
).hexdigest()
envelope = json.dumps(
    {"payload": body, "signature": signature},
    ensure_ascii=False, separators=(",", ":")
)
# 发布 envelope.encode("utf-8")，qos=1、retain=False
~~~

接收端对 payload 字符串原始 UTF-8 字节验签。签名后不得改变该字符串的空格、转义或字段顺序。第三方可选择不同 JSON 序列化格式，只需签名对象与实际发送字符串完全一致。

### 3.4 平台校验与在线判定

- 检查完整消息大小、envelope、签名、支持的 schema / brand / model、topic 与 device_number、state 和时间，再按编号查找真实设备。
- 必须先注册 source=real 的设备。注册与上报的品牌 / 型号应一致；当前代码只分别判断属于支持组合，未进一步比较二者是否相等，不能跨品牌复用编号。
- observed_at 允许过去最多 30 秒、未来最多 15 秒，超出拒收。两端需校时。
- MQTT observed_at 等于或早于现有快照时忽略，不入历史、不刷新在线时间。
- 时效取接收时间与采集时间中较旧者：≤5 秒 online，>5 且 ≤15 秒 stale，>15 秒 offline；未收到为 pending。非 online 健康显示 unknown。
- 每台最多保留 1000 条遥测；历史查询默认 60 条，limit 范围 1–1000。

## 4. 配置参数

文件：src/robot_mqtt_bridge/config/hightorque.yaml。顶层键必须为 fsm_mqtt_bridge，与 launch 节点名一致。

| YAML 参数 | 随包默认值 | 说明 |
| --- | --- | --- |
| device_number | HT-001 | 与平台注册一致；1–32 位 ASCII 字母、数字、下划线或连字符 |
| schema | wondermeet.hightorque.v1 | 协议标识 |
| brand / model | hightorque / Mini Hi | 身份标识 |
| mqtt_host / mqtt_port | 192.168.1.128 / 1883 | Broker；端口范围 1–65535 |
| topic_prefix | wondermeet/robot | 非空，不以 / 结尾，不含 + 或 # |
| fsm_topic | /fsm_state | FSM |
| battery_level_topic | /battery_level | 电量 |
| battery_current_topic | /battery_current | 电流 |
| battery_voltage_topic | /battery_voltage | 电压 |
| battery_temperature_topic | /battery_temperature | 电池温度 |
| battery_bms_temperature_topic | /battery_bms_temperature | BMS 温度 |
| bms_error_topic | /bms_error | BMS 错误 |
| error_joint_states_topic | /error_joint_states | 关节错误 |
| diagnostics_topic | /diagnostics | 诊断 |
| publish_period | 1.0 | 心跳秒数，0.1–3.0 |
| fsm_timeout | 3.0 | FSM 超时秒数，必须 >0 |
| min_publish_interval | 0.2 | 相同 FSM 回调最小发布间隔秒数，必须 ≥0 |
| source_ip | 空字符串 | 可选；上报给平台的自身 IPv4。空值按「到 Broker 的出口地址」自动探测，多网卡/NAT 场景可写死。WONDERMEET_SOURCE_IP 环境变量可覆盖 |
| client_id | 空字符串 | 可选；空值自动生成 `<device_number>-telemetry-<hostname>-<pid>`。两条连接用同一 id 会互相挤下线，多实例调试时可写死不同值 |
| token_file | 空字符串 | 空值使用 ~/.config/wondermeet/bridge_token |

优先级及密钥：

- host / port / prefix 优先 ROS 参数，缺省才读 WONDERMEET_MQTT_HOST、WONDERMEET_MQTT_PORT、WONDERMEET_MQTT_TOPIC_PREFIX。随包 YAML 已设置，单独 export 不覆盖 YAML。
- YAML 指定 Mini Hi；脚本自身 model 默认 HT-UNKNOWN，绕过 launch 启动需自行设置。
- 机器人密钥：WONDERMEET_BRIDGE_TOKEN 环境变量 → token_file → 默认文件。文件只读首行并移除换行，校验至少 32 字符；环境变量分支未做同样校验，部署仍应统一使用至少 32 字符的随机密钥。
- 平台高擎 MQTT 密钥：WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN → WONDERMEET_BRIDGE_TOKEN → 数据库 settings 自动生成值。机器人端仍用公共变量名或文件读取同一密钥。
- 机器人支持 MQTT_USERNAME / MQTT_PASSWORD；MQTT_TLS=1/true/yes 使用系统默认 CA 开启 TLS。当前平台接收器未配置对应 Broker 认证 / TLS 接口，启用前需补齐接收侧与 Broker 配置。
- 默认无 Broker 登录认证、无 TLS。HMAC 不加密数据，也不等于 Broker 登录口令。

## 5. 部署与启动

### 平台端

准备可达的 Broker，在项目 .env 配置以下变量。start.sh 自动加载，直接运行 uvicorn 时需自行 export。实际密钥不能提交到源码。

~~~dotenv
WONDERMEET_MQTT_HOST=192.168.1.128
WONDERMEET_MQTT_PORT=1883
WONDERMEET_MQTT_TOPIC_PREFIX=wondermeet/robot
WONDERMEET_MQTT_TRANSPORT=python
# 自行填写随机密钥，并安全配置到机器人：
# WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN=...
~~~

也可使用两端一致的公共 WONDERMEET_BRIDGE_TOKEN。已有宇树接入时勿随意更换公共密钥，可为高擎单独配置。

~~~bash
# WonderMeet 项目根目录
bash start.sh
~~~

已有 C++ 接收器可保留 WONDERMEET_MQTT_TRANSPORT=cpp_ros2，同样接收高擎消息，但需先完成 bridge/ros2_ws 构建。接收器随 FastAPI 启停，无需另开高擎消费者。

### 机器人端

前提：已有 ROS Noetic，机器人 ROS master / 话题可访问，网络可连接 Broker。复制工作空间后执行：

~~~bash
sudo apt install python3-paho-mqtt ros-noetic-rospy ros-noetic-std-msgs ros-noetic-sensor-msgs ros-noetic-diagnostic-msgs
source /opt/ros/noetic/setup.bash
cd ~/wondermeet/bridge/ros1_ws  # 按实际部署路径修改
catkin_make
source devel/setup.bash
mkdir -p ~/.config/wondermeet
chmod 700 ~/.config/wondermeet
# 通过安全渠道将平台高擎验签密钥写入 bridge_token 文件后执行：
chmod 600 ~/.config/wondermeet/bridge_token
roslaunch robot_mqtt_bridge fsm_mqtt.launch
~~~

ROS master 在其他主机时需按现场配置 ROS_MASTER_URI 及 ROS_IP / ROS_HOSTNAME，先确认话题可读。自定义 YAML：

~~~bash
cp src/robot_mqtt_bridge/config/hightorque.yaml ~/hightorque.yaml
# 编辑编号、Broker、话题和时序参数
roslaunch robot_mqtt_bridge fsm_mqtt.launch config:=$HOME/hightorque.yaml
~~~

launch 设置异常退出后 5 秒重启，不包括开机自启。多机必须使用不同编号，并隔离各自 ROS 数据来源，仅改 MQTT 编号不能实现 ROS 数据隔离。

升级已有部署（平台侧的「上报 IP」功能需要这一版节点）：

~~~bash
# 覆盖 src/robot_mqtt_bridge/scripts/robot_mqtt_bridge.py（launch 实际执行的节点）
# 与 config/hightorque.yaml；纯 Python 节点，无需重新 catkin_make，重启节点即生效
rosnode kill /fsm_mqtt_bridge
roslaunch robot_mqtt_bridge fsm_mqtt.launch
~~~

节点启动日志会打印 `Reporting source_ip=<ip>`；若打印 `source_ip detection failed`，说明探测失败，此时消息不带该字段，平台继续显示登记 IP（可用 `source_ip` 参数写死）。

## 6. 平台 HTTP API

默认平台 http://localhost:8000，交互式文档 /docs。以下 curl 在平台本机执行。

| 方法 | 路径 | 功能 |
| --- | --- | --- |
| GET | /api/v1/health | MQTT enabled / connected / subscribed / accepted / rejected |
| GET | /api/v1/brands | 高擎标识 hightorque，支持 Mini Hi / Mini Pi |
| POST | /api/v1/robots | 注册设备，返回 201 和平台 id |
| GET | /api/v1/robots?brand=hightorque | 高擎列表 |
| GET | /api/v1/robots/{id} | 快照、连接状态和最后错误 |
| GET | /api/v1/robots/{id}/telemetry?limit=30 | 遥测历史，入库倒序 |
| POST | /api/v1/robots/{id}/refresh | MQTT 模式仅返回已有快照，不命令机器人采样 |
| POST | /api/v1/robots/{id}/telemetry | 备用 HTTP 推送，见下文 |
| DELETE | /api/v1/robots/{id} | 删除设备及历史，返回 204 |

注册示例（IP 替换为实际机器人地址）：

~~~bash
curl -sS -X POST http://localhost:8000/api/v1/robots -H 'Content-Type: application/json' -d '{"number":"HT-001","name":"高擎一号","brand":"hightorque","model":"Mini Hi","ip":"192.168.1.120","port":8091,"zone":"主展厅","source":"real"}'
curl -sS http://localhost:8000/api/v1/health
curl -sS 'http://localhost:8000/api/v1/robots?brand=hightorque'
~~~

编号全局唯一，真实设备 IP + port 不可重复。注册要求合法局域网 IPv4 和 1–65535 端口。设备记录的 8091 是默认采集端口，MQTT 不使用它连接机器人；Broker 端口单独配置为 1883，消息按编号关联设备。

备用 HTTP 推送：

- 请求体直接为第 3.1 节 state 对象，不含 schema / brand / model / device_number 或 HMAC envelope。
- X-Bridge-Token 请求头使用平台公共 WONDERMEET_BRIDGE_TOKEN（缺省则数据库生成值），不读取高擎专用密钥。错误令牌返回 401，演示设备 409，字段不合法 422。
- HTTP 推送未使用 MQTT 的 only_newer 防重复 / 防倒序，不宜与同设备 MQTT 混用。

## 7. 联调检查与故障排查

机器人侧只读查询，等待不到消息可 Ctrl+C 退出；不要向真实机器人注入状态或控制测试值。

~~~bash
rostopic type /fsm_state
rostopic hz /fsm_state
rostopic echo -n 1 /fsm_state
rostopic type /battery_level
rostopic echo -n 1 /battery_level
rostopic type /bms_error
rostopic echo -n 1 /diagnostics
rosparam get /fsm_mqtt_bridge
~~~

密钥放在环境变量或文件，不应放入 rosparam。平台验收：

1. 注册真实 Mini Hi，核对编号、品牌和型号。
2. health 中 MQTT enabled / connected / subscribed 为 true，accepted 随新消息增长；计数为全局值，多机需另看指定设备历史。
3. 设备显示当前 observed_at、FSM、电量和温度；缺失来源保持 null / unknown。
4. 没有故障时仍显示健康 unknown，空 faults 不代表整机无故障。
5. 隔离环境验证错误签名、过期包、重复包和告警映射；停止桥接上报后确认 stale / offline。

| 现象 | 优先检查 |
| --- | --- |
| MQTT 未启用 | .env 是否加载，WONDERMEET_MQTT_HOST 是否非空 |
| 未连接 / 订阅 | Broker 地址端口、监听、防火墙、网络、接收器模式 |
| No fresh FSM state | FSM 更新、Int32 类型、ROS master、命名空间、fsm_timeout |
| rejected 增长 | 密钥、schema / 型号、topic / 编号、时钟、字段范围和消息大小；日志一般只含异常类型 |
| 已连接但 pending | 是否注册真实设备，编号匹配，是否有该设备新包通过校验 |
| accepted / rejected 均不增长 | 可能无消息，也可能是重复 / 倒序包，检查 observed_at |
| 电池 / 诊断长期不变 | ROS 来源是否仍更新；目前没有独立超时 |
| 刷新无新数据 | MQTT 刷新不主动采样，关闭 MQTT 也不能启用高擎 HTTP 轮询 |
| `MQTT disconnected, return code 1` 加 `MQTT publish failed with code 4` 循环出现 | 两个发布端用了同一个 Client ID（broker 只保留一条会话，后连的把先连的踢下线，被踢方在重连窗口 publish 报 NO_CONN）。确认是否重复运行了节点或另一台机器在发同编号数据，只保留一个实例；新版默认 Client ID 已带主机名与 pid |

## 8. 当前限制与待确认项

- BMS 为 Int8 可出现负值，但生成故障的 raw_value 只允许非负值，负错误码会导致整包拒收。需核对原厂码表并修正映射后覆盖此场景。
- 电量 >100、聚合温度越界、告警超 100 项、关节名或诊断文本过长，节点没有先裁剪，会导致整包校验失败。
- 电池 / 诊断无独立新鲜度，旧故障可持续保留；没有告警事件生命周期、确认 / 恢复接口或完整诊断覆盖判断。
- FSM 名称、BMS 码表、错误关节 name 含义、电池单位 / 比例 / 无效值，需要结合实际型号、软件与固件确认。
- Web CRUD 无正式账号鉴权，默认 MQTT 未加密，适用可信测试局域网。

## 9. 源码索引

| 文件 | 职责 |
| --- | --- |
| [scripts/robot_mqtt_bridge.py](src/robot_mqtt_bridge/scripts/robot_mqtt_bridge.py) | **launch 实际执行的节点**：ROS 订阅、映射、签名、发布和 source_ip 上报 |
| [src/fsm_mqtt_node.py](src/robot_mqtt_bridge/src/fsm_mqtt_node.py) | 同协议的旧副本（未被 catkin_install_python 安装，不改也生效）；改协议时两处需保持一致 |
| [hightorque.yaml](src/robot_mqtt_bridge/config/hightorque.yaml) | 默认配置 |
| [fsm_mqtt.launch](src/robot_mqtt_bridge/launch/fsm_mqtt.launch) | 参数加载、启动和重启 |
| [package.xml](src/robot_mqtt_bridge/package.xml) | 依赖声明 |
| [main.py](../../backend/app/main.py) | 平台校验、验签和 API |
| [mqtt_ingest.py](../../backend/app/mqtt_ingest.py) | 接收器与进程管理 |
| [test_api.py](../../backend/tests/test_api.py) | 现有 API 与 MQTT 协议测试 |
| [项目 README](../../README.zh-CN.md) | 平台启动和整体结构 |
