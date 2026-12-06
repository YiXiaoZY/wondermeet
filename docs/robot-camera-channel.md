# 机器人相机通道（平台 ↔ 机器人）

平台控制台里的「前视画面」不经过 `cameras.py` 的场馆摄像头，而是由机器人侧
**独立推帧桥**把 JPEG 帧 POST 到后端，后端只在内存保留每台设备最新一帧。

## 机器人 → 平台

```
POST /api/v1/robots/{device_number}/camera/frames
Content-Type: image/jpeg
X-Bridge-Token: <机器人 bridge token>
X-Device-Number: <device_number>
```

- 设备必须已登记，`{device_number}` 与 `X-Device-Number` 一致。
- token 与遥测/控制共用 `.env` 中该品牌/型号的 bridge token。
- 单帧 ≤ 1 MiB；后端按设备限制 30 fps；成功返回 `202` 和 `sequence`。
- 后端不做持久化，只保留最新帧；超过 5 s 没有新帧即视为 stale。

## 前端读取

```
GET /api/v1/robots/{device_number}/camera          # 状态（available/fps/尺寸/sequence）
GET /api/v1/robots/{device_number}/camera/snapshot # 单帧 JPEG，无帧 204
GET /api/v1/robots/{device_number}/camera/stream   # multipart/x-mixed-replace MJPEG
```

MJPEG 默认按 20 fps 推给浏览器（实际帧率还受机器人推帧速度限制），可用 `WONDERMEET_STREAM_FPS` 调整，取值夹在 1–30（`MAX_FPS`），非数字退回 20；改完重启后端。

前端 `RobotControl.vue` 在接管面板里用 `<img :src=".../stream">` 显示，每 5 s 刷新一次状态；
摄像头不可用时显示占位文案，不影响接管/移动/急停。

## 机器人侧（K1）

`/home/booster/wondermeet_camera`：

- 订阅 `/boostercamera/head/rgb`（`sensor_msgs/Image`，`nv12`，544×448，约 20 fps）；
- 按 8 fps 限频，NV12→BGR→JPEG q70（约 37 KB/帧，约 300 KB/s）；
- `run.sh` source ROS 2 Humble 与 `BoosterRos2Interface`，设置 K1 的 FastDDS profile；
- token 只从 `WONDERMEET_BOOSTER_BRIDGE_TOKEN` 或 600 权限文件读取，不写日志。

部署顺序：先部署带 `backend/app/video.py` 的平台后端（并 `npm run build` 前端），
再在机器人上启动推帧桥；平台未部署时桥会收到 404，不影响控制链路。
