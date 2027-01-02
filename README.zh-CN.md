# WonderMeet：多品牌人形机器人管理平台

[English](README.md) | 简体中文

场馆里的人形机器人来自不同厂商，接口和控制方式各不相同。WonderMeet 把它们接入同一个网页：**查看状态、远程控制、编排动作、查看现场摄像头**，电脑和手机浏览器都能用。

![首页：设备总览与品牌入口](docs/images/home.png)

![设备详情：电量、温度、工作状态与告警](docs/images/detail.png)

<sub>截图使用内置演示数据，不是真实机器人的状态。</sub>

## 功能

- **统一遥测**：各品牌的状态转换成同一种格式，显示在线情况、电量、温度和告警
- **远程控制**：单机接管、同型号群控、急停；同一台机器人同时只允许一人接管
- **动作编排**：把状态切换和动作排成时间线，可循环、可随时停止
- **现场画面**：场馆摄像头走 WebRTC，机器人相机走 MJPEG，可选接入海康录像机的状态和抓图

## 架构

```mermaid
flowchart LR
    UI["Vue 3 网页"] <-->|HTTP| API["FastAPI + SQLite"]
    API -->|签名控制指令| MQ["MQTT Broker"]
    MQ -->|签名遥测| API
    TB["遥测桥（只读）"] --> MQ
    MQ --> CB["控制桥"]
    R["机器人 ROS 1 / ROS 2 / SDK"] --> TB
    CB --> R
    CAM["场馆摄像头"] -->|RTSP| GW["go2rtc"] -->|WebRTC| UI
```

遥测和控制使用不同的话题、不同的进程：遥测桥不会发出任何控制指令。

## 控制安全

网络会延迟、会断，而指令会让真实的机器人动起来，所以平台和控制桥的协议约定了：

| 风险 | 处理方式 |
| --- | --- |
| 伪造或篡改指令 | 每条消息带 HMAC-SHA256 签名，验签失败即丢弃 |
| 旧指令延迟到达、被重放 | 指令带会话、递增序号和过期时间；移动指令 0.8 秒过期 |
| 断网时机器人继续走 | 控制桥用看门狗停止移动，超时没有新指令就停 |
| 多人同时控制 | 单机控制使用租约和心跳，第二个接管请求会被拒绝 |
| 下发未知动作 | 只能下发后端白名单里的状态和动作 |

众擎 PM01 是例外：突然切到阻尼可能让它失去支撑，所以断线或释放控制时不会自动停机，只响应明确的急停。

完整协议见[控制通道文档](docs/robot-control-channel.md)。

## 机器人接入情况

| 机器人 | 遥测 | 机器人侧控制桥 |
| --- | --- | --- |
| 宇树 G1 | 已接通 | 代码在 [g1_ws](https://github.com/YiXiaoZY/g1_ws) |
| 高擎 Mini Hi / Mini Pi | 已接通 | 代码在 [Mini_pi_plus_ws](https://github.com/YiXiaoZY/Mini_pi_plus_ws) |
| Booster K1 | 已接通 | 代码在[本仓库](bridge/ros2_ws/src/wondermeet_booster_control/README.md)和 [booster_robot_ws](https://github.com/YiXiaoZY/booster_robot_ws) |
| 众擎 PM01 | 已接通 | [本仓库](docs/engineai-pm01-bridge.md)，仅状态切换；零力矩、阻尼、站立已实机验证，三个步态待验证 |
| 众擎 ZQ、智元 X2、未来动力 X1 | 已接通 | 不在本仓库 |

## 快速开始

需要 Python 3.10+ 和 Node.js 20.19+ / 22.12+。没有机器人也能运行：打开页面后点「体验演示」。

**Windows**

```powershell
.\start.ps1
```

首次运行会自动创建 Python 环境、安装依赖并构建前端。

**Linux**

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
bash start.sh
```

然后访问 `http://localhost:8000`，接口文档在 `http://localhost:8000/docs`。

接入真实机器人、MQTT、摄像头的步骤见[使用与接入手册](docs/user-guide.zh-CN.md)。

## 测试

```bash
.venv/bin/python -m pytest backend/tests -q
cd frontend && npm run build
```

后端测试使用模拟的 MQTT 和 HTTP 连接，不需要机器人。

## 项目结构

```text
frontend/           Vue 3 + TypeScript 网页
backend/app/        FastAPI 后端
  ├── brands/       各品牌的型号、协议和状态映射
  ├── telemetry/    遥测接收与验签
  ├── control/      单机接管、群控和动作白名单
  └── schedules/    动作编排
bridge/             机器人侧的 ROS 1 / ROS 2 桥接程序
docs/               协议、接入和使用文档
scripts/            现场诊断工具
```

## 当前限制

- 面向可信局域网，网页没有登录鉴权，**不要直接暴露到公网**
- MQTT 消息有签名但不加密
- 平台显示的“已发送”不等于机器人已执行完成

## 致谢

宇树 G1 的平台侧控制通道由 [haoming111](https://github.com/haoming111) 贡献（[PR 1](https://github.com/YiXiaoZY/wondermeet/pull/1)）。
