# WonderMeet: one console for humanoid robots from different brands

English | [简体中文](README.zh-CN.md)

Humanoid robots in a venue come from different vendors, each with its own interfaces and controls. WonderMeet brings them into one web page to **check status, control robots remotely, choreograph actions and watch live cameras**, on a computer or a phone. The web interface is in Chinese.

![Home page: fleet overview and brand entries](docs/images/home.png)

![Device details: battery, temperature, operating state and alerts](docs/images/detail.png)

<sub>The screenshots use the built-in demo data, not the state of real robots.</sub>

## Features

- **Unified telemetry**: states from every brand are converted to one format, showing connection, battery, temperature and alerts
- **Remote control**: single-robot takeover, group control for robots of the same model, and emergency stop; only one person can take over a robot at a time
- **Choreography**: arrange state changes and actions on a timeline that can loop and be stopped at any time
- **Live video**: venue cameras over WebRTC and robot cameras over MJPEG, with optional Hikvision recorder status and snapshots

## Architecture

```mermaid
flowchart LR
    UI["Vue 3 web app"] <-->|HTTP| API["FastAPI + SQLite"]
    API -->|signed commands| MQ["MQTT broker"]
    MQ -->|signed telemetry| API
    TB["Telemetry bridge (read-only)"] --> MQ
    MQ --> CB["Control bridge"]
    R["Robot: ROS 1 / ROS 2 / SDK"] --> TB
    CB --> R
    CAM["Venue cameras"] -->|RTSP| GW["go2rtc"] -->|WebRTC| UI
```

Telemetry and control use separate topics and separate processes. A telemetry bridge never sends control commands.

## Control safety

Networks lag and drop, and these commands move real robots. The protocol between the platform and the control bridges therefore covers:

| Risk | Handling |
| --- | --- |
| Forged or altered commands | Every message carries an HMAC-SHA256 signature and is dropped if verification fails |
| Late or replayed commands | Commands carry a session, an increasing sequence number and an expiry time; move commands expire after 0.8 s |
| A robot walking on after the network drops | A watchdog in the control bridge stops movement when no new command arrives in time |
| Several people controlling one robot | Single-robot control uses a lease with heartbeats; a second takeover is rejected |
| Unknown actions | Only states and actions on the backend allowlist can be sent |

The EngineAI PM01 is an exception. Switching it to damping suddenly could make it lose support, so it is not stopped automatically on disconnect or release; it only responds to an explicit emergency stop.

See the [control channel document](docs/robot-control-channel.md) (in Chinese) for the full protocol.

## Robot support

| Robot | Telemetry | Robot-side control bridge |
| --- | --- | --- |
| Unitree G1 | Connected | Code in [g1_ws](https://github.com/YiXiaoZY/g1_ws) |
| Hightorque Mini Hi / Mini Pi | Connected | Code in [Mini_pi_plus_ws](https://github.com/YiXiaoZY/Mini_pi_plus_ws) |
| Booster K1 | Connected | Code in [this repository](bridge/ros2_ws/src/wondermeet_booster_control/README.md) and [booster_robot_ws](https://github.com/YiXiaoZY/booster_robot_ws) |
| EngineAI PM01 | Connected | [This repository](docs/engineai-pm01-bridge.md), state changes only; zero torque, damping and stand verified on a real robot, three gaits pending |
| EngineAI ZQ, AgiBot X2, Future Dynamics X1 | Connected | Not in this repository |

## Quick start

Requires Python 3.10+ and Node.js 20.19+ / 22.12+. No robot is needed: open the page and click "体验演示" (Try the demo).

**Windows**

```powershell
.\start.ps1
```

The first run creates the Python environment, installs dependencies and builds the frontend.

**Linux**

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
bash start.sh
```

Then open `http://localhost:8000`. The API documentation is at `http://localhost:8000/docs`.

To connect real robots, MQTT or cameras, see the [usage and integration guide](docs/user-guide.md).

## Tests

```bash
.venv/bin/python -m pytest backend/tests -q
cd frontend && npm run build
```

Backend tests use simulated MQTT and HTTP connections, so no robot is needed.

## Project structure

```text
frontend/           Vue 3 + TypeScript web app
backend/app/        FastAPI backend
  ├── brands/       models, protocols and state mapping per brand
  ├── telemetry/    telemetry ingestion and signature checks
  ├── control/      takeover, group control and action allowlist
  └── schedules/    choreography
bridge/             robot-side ROS 1 / ROS 2 bridges
docs/               protocol, integration and usage documents
scripts/            on-site diagnostic tools
```

## Current limits

- Built for a trusted LAN. The web page has no login, so **do not expose it to the internet**
- MQTT messages are signed but not encrypted
- "Sent" in the interface does not mean that the robot has finished the action

## Acknowledgements

The platform-side control channel for the Unitree G1 was contributed by [haoming111](https://github.com/haoming111) in [PR 1](https://github.com/YiXiaoZY/wondermeet/pull/1).
