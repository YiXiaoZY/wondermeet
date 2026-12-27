# WonderMeet · Venue Robot Workbench

English | [简体中文](README.zh-CN.md)

A first-phase local project built from the supplied mobile reference design: light background, blue-green palette, rounded brand cards and three bottom tabs (Robots / Venue monitoring / Me). It works in both desktop and mobile browsers.

The web interface is in Chinese, so this document gives the Chinese labels in parentheses where they help you find a button. The linked detail documents are also in Chinese.

## What is implemented

- Brand entries: Unitree, Hightorque, Future Dynamics, Booster, EngineAI and AgiBot. Brand cards are preset entry points. The Unitree G1, Hightorque Mini Hi/Pi, Booster K1, AgiBot X2, Future Dynamics Vlai X1 and EngineAI ZQ are connected over MQTT. Telemetry and control bridge code for the EngineAI PM01 is in this repository but has not been tested on a real robot yet; other brands are unverified. Robot illustrations are conceptual, not product photos. Models can be typed in freely; preset models are only input hints, and the exact Future Dynamics model is still to be confirmed on site.
- Per-brand device lists, search, online / alert filters, device details and recent telemetry records.
- Add a device: brand, model, number, name, LAN IPv4, collector port and area. Numbers are globally unique, and the IP + port of real devices cannot be duplicated; one IP can be used with different collector ports.
- Delete a device: open the device details, tap "Remove device" (移除设备) at the bottom and confirm. This also clears the device's telemetry history and frees its number and IP + port. Incremental auto-vacuum is enabled, so freed pages are returned to the file system, and the same number can be added again immediately.
- Edit a device: in the device details, tap "Edit" (修改) next to the device name or model. Names are limited to 60 characters and models to 40 (Hightorque offers Mini Hi / Mini Hi_Plus / Mini Pi / Mini Pi+, or type your own). Registration data such as number, IP and port stays fixed, and edits do not affect collection.
- Takeover console: tap "Enter console" (进入控制台) in the device details. W/A/S/D moves forward / left / backward / right and Q/E turns left / right. Movement always uses the robot's default speed and stops when the key is released. Hightorque robots also have four state buttons (stand / unlock / lock / crouch), action buttons (currently the example "Dance 1", 跳舞1; the Mini Pi has no action library, so the buttons are hidden for that model) and an emergency stop. Actions can also be triggered from the robot's gamepad with `LT + RT + D-pad up`, but gamepad detection has to be implemented on the robot side. The EngineAI PM01 only has three state buttons, "zero torque (LB+Start) / damping (LB+RB) / ready stand (LB+A)", with no movement, actions or scheduled tasks. Releasing control, lease expiry and the end of a scheduled task do not switch it to damping automatically; only an explicit emergency stop in the console sends `stop`. The platform-side interface is connected and on by default; set `WONDERMEET_CONTROL_ENABLED=0` in `.env` to turn it off. On the robot side, only the EngineAI PM01 has a control bridge so far (not yet tested on a real robot); other brands do not have one yet.
- Scheduled tasks: arrange the states and actions supported by the console into a timeline and run it with a switch, for a single robot or a group. The action library comes from a backend allowlist. You can drag to reorder, and set a wait after each step, the number of rounds and the interval between rounds. Turning the switch on runs the task immediately; turning it off stops the task and releases control. The switch turns off by itself when the task finishes or fails, so no task is left hanging. See [Scheduled tasks (action choreography)](docs/scheduled-tasks.md).
- Read-only G1 collector protocol with automatic background polling (every 3 seconds). The API validates protocol, brand, model, number and collection time.
- Devices and telemetry records are stored in SQLite. The latest snapshot is updated as soon as telemetry arrives; excess history is trimmed in batches within 15 seconds to the most recent 1000 records, and the interface shows the latest 30.
- Demo data is loaded only when you tap "Try the demo" (体验演示). All demo devices are labeled "Demo" (演示) and can be cleared separately without affecting real devices. The database is empty by default.
- Venue monitoring: add, delete and persist camera points. With go2rtc configured, cards play the live camera feed directly (WebRTC sub-stream), and tapping a card opens the HD main stream. Without it, only a placeholder and the reason are shown; no false online status is displayed.
- "Me" page: staff name, local connection settings, connection help, data notes, and leaving / entering the local workbench. The staff name is stored only in the current browser and is not real account authentication.

## Technical structure

```text
frontend/       Vue 3 + TypeScript + Vite + SVG/Lucide, responsive interface
backend/app/    FastAPI + SQLite, local persistence and query API
backend/tests/  API validation, collection protocol, freshness and isolation tests
bridge/ros2_ws/ Standalone ROS2 → MQTT packages (wondermeet_g1_mqtt: G1 + platform receiver; wondermeet_booster_mqtt: Booster K1; wondermeet_engineai_mqtt: EngineAI PM01 read-only telemetry + separate control bridge, Python)
bridge/         Retained SDK2 → HTTP adapter
start.sh        Single-port startup; the backend also serves the built frontend
```

This phase uses SQLite, so it runs on a personal computer without installing a database. It can be migrated to PostgreSQL as the number of devices grows. MQTT is an optional status upload path; when it is disabled, the original HTTP collector still works. The frontend talks to the backend through `/api/v1` and never accesses the robots' DDS network directly.

Brand and model integrations live in the corresponding files under `backend/app/brands/`, telemetry protocol and transport in `backend/app/telemetry/`, device registration and data writes in `backend/app/robots/`, and scheduled task editing and execution in `backend/app/schedules/`. When running several development instances in parallel, give each its own `WONDERMEET_DATA_DIR` and HTTP port. If they share an MQTT broker, configure a separate topic prefix for the test bridge and its instance. Tests can also inject their own configuration with `create_app(Settings(...))`. For more development notes, see [CLAUDE.md](CLAUDE.md).

### Hightorque Mini Hi integration

Hightorque uses a ROS1 / Noetic → signed MQTT telemetry path. Topics, field mapping, the signing protocol, deployment steps, the platform API and current limitations are described in the [Hightorque robot interface guide](bridge/ros1_ws/README.md). Hightorque does not support the old HTTP `/v1/state` polling; enable MQTT and register a real `hightorque / Mini Hi` (or `Mini Pi`) device. The Mini Hi and Mini Pi belong to the same protocol family and share `wondermeet.hightorque.v1` and the same bridge key.

### Takeover control (platform side)

The console is only the platform half. So far only the EngineAI PM01 has a separate control bridge (code and offline tests done, not yet tested on a real robot). The Hightorque ROS1 bridge and the Unitree / Booster / AgiBot / Future Dynamics bridges remain read-only and have no robot-side control bridge, so pressing a button publishes a control message but the real robot does not move. Before going live, a control bridge must be written, and the service names, parameters and emergency stop behavior must be checked one by one on the real robot.

The implementation document for the robot side is the [takeover control channel interface document](docs/robot-control-channel.md), covering the HTTP API, MQTT messages / signature verification, TTL / watchdog, action semantics, safety rules and acceptance test cases. The robot-side requirements for this phase's "Dance 1 + gamepad combo" are in [robot-side action requirements](docs/robot-side-action-requirements.md).

- Entry: real device details → "Enter console" (进入控制台). The entry appears only for brands with a control adapter registered in `backend/app/control/capabilities.py`: currently the Hightorque Mini Hi/Pi, Booster K1 and EngineAI PM01 (the PM01 has only three state buttons, no movement / actions).
- Switch: on by default; set `WONDERMEET_CONTROL_ENABLED=0` in `.env` to turn it off. The lease lasts 15 seconds by default and can be changed with `WONDERMEET_CONTROL_LEASE_SECONDS` (5–120).
- HTTP: `GET /api/v1/robots/{id}/control`, `POST .../control/takeover`, `.../heartbeat`, `.../commands`, `.../stop`, `.../release`. Only one takeover session per robot is allowed at a time; a second takeover returns 409, and 503 is returned when control is disabled.
- Group control: Hightorque / Booster K1 brand page → "Group control" (群控). Select one or more online real devices of the same model and run a state on all of them (Hightorque: stand / unlock / lock / crouch; K1: damping / prepare / walk / soccer / lion dance mode), an allowlisted action, or turn left / right. Turning is sent while the button is held and stops on release, with no second confirmation; forward / backward / left / right movement stays in the single-robot console. The endpoints are `GET /api/v1/control/group?brand=<brand>` and `POST /api/v1/control/group/commands`, and the enabled brands are listed in `GROUP_BRANDS` in `backend/app/control/capabilities.py`. Commands are published only after every robot passes the same-model / online / real-device pre-check; a robot already taken over individually causes the whole batch to be rejected. Group control does not create a lease. It uses a one-time `session_id` with a `group-` prefix, and the MQTT messages are the same as for a single robot. The result only means "sent by the platform", not that the robot has executed it. K1 actions require the robot to be in the matching mode (for the four lion dance steps, prepare first, then walk / perform). For the robot-side approach, see the [2026-12-04 group turning plan](docs/2026-12-04.md) and the [K1 control plan](docs/booster-k1-control-plan.md).
- Commands: `move` supports `forward/backward/left/right/turn_left/turn_right`, `state` supports `stand/unlock/lock/crouch`, and the speed field is always `default`. The EngineAI PM01 only supports the `state` values `idle/lock/stand` (zero torque / damping / ready stand) and does not accept `move` or `action`; `stop` maps to `passive` (damping) and is sent only on an explicit emergency stop. See the [EngineAI PM01 integration notes](docs/engineai-pm01-bridge.md).
- MQTT: the platform publishes QoS 1 messages to `wondermeet/robot/<device_number>/control`. The outer layer is still the `{payload, signature}` HMAC-SHA256 envelope; the inner layer has `schema=wondermeet.control.v1`, and `command` contains `session_id/sequence/action/direction|state|action_id/speed/issued_at/expires_at`. `move` expires after 800 ms, `state` after 30 seconds, `stop` after 5 seconds and a one-time `action` after 10 seconds. `action_id` only comes from the capability allowlist.
- Safety: a session only authorizes commands; it does not keep the robot moving. Releasing the key, hiding or closing the page, or losing the network all stop the robot. `stop` does not require a valid session and is always accepted by the platform. Control messages use the same brand key as telemetry, but a separate topic and a separate MQTT client. **The EngineAI PM01 is an exception**: its state changes are posture commands, so releasing control, lease expiry, closing the page, a scheduled task ending / failing, and the control bridge disconnecting or exiting never send `stop` or switch to passive automatically. This avoids suddenly losing support while standing; only an explicit `stop` sends the damping command. Both the platform and the control bridge must follow this exception.
- Control bridge requirements: subscribe only to `.../control`, verify the signature, then drop expired commands according to `expires_at`. `move` must have a watchdog that stops the robot after 800 ms without a new command, and `stop` has the highest priority. Do not put this logic into the read-only telemetry node.

### Scheduled tasks (platform side)

Scheduled tasks add timing on top of the console's capabilities. "Scheduled tasks" (定时任务) at the top right of the robot page opens the editor; you can also open it from the group control dialog or the single-robot console with the current brand / model / robot already selected. The action library comes from the backend's `GET /api/v1/schedules/catalog` and contains only the states and actions allowlisted in `backend/app/control/capabilities.py`. You can drag to reorder, add a wait after each step, and set the repeat count and the interval between rounds. A switch controls the task: on runs it immediately, off stops it immediately and releases the lease. Saving a sequence does not start it. While running, it shows the time left in the round, elapsed / estimated time and a progress bar; infinite loops reset at the end of each round.

- Single-robot mode uses one robot. It holds a control lease with heartbeats while running, and releases the lease and sends a final `stop` when the task ends, fails or is stopped manually. **The EngineAI PM01 is an exception**: ending / failing / stopping manually only releases the lease and does not send `stop`.
- Group mode requires the same brand and model, up to 32 robots. After the whole batch passes the pre-check, commands are published robot by robot; when the task ends or fails, `stop` is sent to every robot that has received a command.
- `repeat_count=0` loops until the switch is turned off. A normal task turns its switch off when finished; turn it on again to rerun. If the switch is turned on while the control channel is disconnected, the task stays `pending` with the switch on and starts automatically when the channel recovers.
- API: `GET /api/v1/schedules/catalog`, `GET/POST /api/v1/schedules`, `GET/PUT/DELETE /api/v1/schedules/{id}`, `POST /api/v1/schedules/{id}/start|stop`. For the data model, a K1 lion dance example and safety limits, see [Scheduled tasks (action choreography)](docs/scheduled-tasks.md).

### Booster K1 integration

The Booster K1 (ROS 2 Humble, onboard Ubuntu 22.04 aarch64) uses the same signed MQTT path. The sender is the standalone package `bridge/ros2_ws/src/wondermeet_booster_mqtt` (C++, modeled on the G1 package). On the robot it lives in `~/wondermeet_mqtt_ws` and publishes at 1 Hz:

- Subscribes to: `/device_gateway` (heartbeat, joint temperatures and joint / IMU / battery status codes), `/battery_state` (level / voltage / current), `/robot_states` (operating mode) and `/fall_down` (fall state). For the full mapping, see the [package README](bridge/ros2_ws/src/wondermeet_booster_mqtt/README.md).
- Topic: `wondermeet/robot/<device_number>/state`, `K1-001` by default (`config/k1.yaml`). The platform checks the topic against `device_number`.
- Message: `schema=wondermeet.booster.v1`, `brand=booster`, `model=K1`, with `source_ip`.
- Key: the Booster-specific `WONDERMEET_BOOSTER_BRIDGE_TOKEN` (different from Unitree and Hightorque; falls back to the generic `WONDERMEET_BRIDGE_TOKEN` if unset). On the robot it is in `~/.config/wondermeet/booster_bridge_token` (600).
- On the robot: build with `bash ~/wondermeet_mqtt_ws/build_booster.sh` and start with `bash ~/wondermeet_mqtt_ws/start_booster.sh`. For autostart, see `bridge/ros2_ws/deploy/wondermeet-booster-mqtt.service`.
- Compatibility aliases: early Booster bridges sent `k1-001` as `schema` and `K1` as `device_number`; the mapping is in `backend/app/brands/booster.py`. The new package sends standard values, so the mapping can be removed once all old bridges are offline.
- Self-check: `mqtt.accepted` in `GET /api/v1/health` keeps increasing and `rejected` does not; the device details show `Booster K1 ROS2 → MQTT`.

### AgiBot Lingxi X2 / A3 integration

The AgiBot Lingxi X2 (ROS 2 Humble, onboard Ubuntu 22.04) also uses the signed MQTT path. The sender is the C++ package on the robot itself, `/home/agi/aimdk/src/robot_mqtt_bridge` (not in this repository), publishing at 1 Hz:

- Subscribes to: `/aima/hal/pmu/state` (level / voltage / current / battery temperature), `/aima/sm/system_state` (operating state) and `/aima/hds/diag_code_list` (diagnostic codes). It is read-only and publishes no control topics.
- Topic: `wondermeet/robot/<device_number>/state`, `X2-001` by default (`config/x2.yaml`).
- Message: `schema=wondermeet.agibot.x2.v1`, `brand=agibot`, `model=X2`. The model family accepts three spellings, `X2 / 灵犀 X2 / 灵犀 X2 Ultra`, all mapped to the same schema.
- Key: the AgiBot-specific `WONDERMEET_AGIBOT_BRIDGE_TOKEN` (falls back to the generic `WONDERMEET_BRIDGE_TOKEN` if unset). On the robot it is in `~/.config/wondermeet/bridge_token` (600).
- Separate keys: to use different keys within one brand, set a variable per "brand + model"; it takes priority over the brand key: `WONDERMEET_AGIBOT_X2_BRIDGE_TOKEN` (Lingxi X2), `WONDERMEET_AGIBOT_A3_BRIDGE_TOKEN` (A3). Variable names are generated by `token_variable()`: brand_model in upper case, with non-alphanumeric characters replaced by underscores.
- A3 (192.168.1.136, whose onboard bridge uses the "灵犀 A3" template): the model family is `wondermeet.agibot.a3.v1`. The bridge actually sends `zhiyuan` as the brand and `wondermeet.zhiyuan.a3.v1` as the schema; the platform accepts these through `aliases=('zhiyuan',)` and `schema_aliases` in `backend/app/brands/agibot.py`, so still register the brand as "智元 / agibot".
- A3 messages have a different shape from the X2: `state` only contains `battery_1`, `battery_2` (each with `connected / charge_percent / temperature_c`), `robot_state` (such as "待机", standby), `has_fault` and `active_fault_count`, with no top-level battery level or temperature. The platform converts them to common fields: the lower of the two batteries as the level, the higher temperature as the temperature, `temperature_source=battery_or_bms_max`, and `robot_state` as the operating state. `has_fault=true` records an `A3_ACTIVE_FAULT` fault, and the health status in the interface becomes "Fault present" (存在故障). The raw readings of both batteries are in `battery_1` / `battery_2` in the device details API. The details dialog shows these dual-battery devices as two cells, "Battery 1 / Battery 2"; single-battery devices still show one "Battery level" cell.
- Old key compatibility: the bridge process reads the token at startup, so restart the bridge after changing the file. If an old configuration still uses the Hightorque key, `legacy_token_variables` in `backend/app/brands/agibot.py` lets AgiBot telemetry be verified with `WONDERMEET_HIGHTORQUE_BRIDGE_TOKEN`. Remove this once the robot has switched to the AgiBot key.
- Temperature source: the X2 bridge reports `temperature_source=battery_temperature` (the battery temperature itself). The platform's `Snapshot` accepts `motor_max`, `battery_or_bms_max` and `battery_temperature`; the old value `battery` from the new Hightorque Mini Pi bridge is normalized to `battery_temperature` before storage.
- Dependency: the host needs the paho runtime libraries. On this robot they are in `/opt/robot_mqtt_bridge_vendor/lib` (`libpaho-mqtt3a/3c/pp3`), and the systemd unit sets `LD_LIBRARY_PATH`.
- Manual start: `bash ~/start_x2_bridge.sh` (runs in the foreground, Ctrl-C to stop; the script first checks for an existing instance). The robot also has `/etc/systemd/system/x2-mqtt-bridge.service` (`User=agi`, `disable`d, so it does not start on boot); run `sudo systemctl start x2-mqtt-bridge` when needed.
- Common pitfalls: the launch file reads `share/robot_mqtt_bridge/config/x2.yaml` **in install**, so after editing `src/.../config/x2.yaml` you must `cp` it to install and restart. Only one `robot_mqtt_bridge_node` may run per robot; duplicate instances share the same `client_id` and keep kicking each other offline, and an old instance may still send messages with an old key (rejected by signature verification).
- Self-check: `mqtt.accepted` in `GET /api/v1/health` keeps increasing and `rejected` does not; the device details show `智元机器人 ROS2 → MQTT`.

### Future Dynamics Vlai X1 integration

The Future Dynamics Vlai X1 bridge is a Python package on the robot (`vlai@192.168.1.140`, Ubuntu 22.04) that publishes signed telemetry at 1 Hz:

- Topic: `wondermeet/robot/Vlai-001/state`. The systemd unit on the bridge is `wondermeet-vlai-mqtt.service` (runs as root, reads `/opt/ros/humble` and `/home/vlai/x_air/publish/modules/install`). It only connects to `192.168.1.128:1883` as a client, so no port needs to be opened on the robot.
- Message: `brand="Vlai"`, `model="X1"`, `schema="wondermeet.vlai.v1"`. The platform brand id is `future_dynamics`; aliases and the model family are defined in `backend/app/brands/future_dynamics.py`.
- Key: `WONDERMEET_FUTURE_DYNAMICS_BRIDGE_TOKEN` (brand level), or `WONDERMEET_FUTURE_DYNAMICS_X1_BRIDGE_TOKEN` as a model-specific key.
- `state` currently contains `online`, `mqtt_connected`, `service{unit,state,active}` and `leader/follower.joints[7] + gripper` for the left and right arms, with **no battery / temperature fields**. The platform's `Snapshot.arms` (`ArmsSnapshot → ArmPair → ArmReading`) takes these four groups of readings as they are. For the `future_dynamics` brand, the details dialog shows J1–J7 joint angles (converted from radians to degrees, 1 decimal place) and the gripper opening for "left / right arm × leader / follower arm" instead of battery level and temperature; the list card shows "双臂 28 轴" (dual arm, 28 axes). To add battery / temperature from the bridge, first add fields such as `battery_percent`/`temperature` to the payload.
- Self-check: `ping 192.168.1.128` (<10 ms from the robot), `python3 -c "import socket;s=socket.create_connection(('192.168.1.128',1883),3)"`, `systemctl status wondermeet-vlai-mqtt`. On the platform, `accepted` increases, `Vlai-001` goes online, the adapter shows "未来动力 Vlai ROS2 → MQTT", and all four arm groups in the details have data.

### EngineAI ZQ integration

The onboard bridge of the EngineAI ZQ (ROS 2) was adapted from the Hightorque Mini Pi template. It publishes signed telemetry to `wondermeet/robot/ZQ-001/state` at 1 Hz. Some old values remain in the messages; the protocol is defined in `backend/app/brands/engineai.py`:

- Message: `schema="zq-001"` (the bridge's old value; the platform protocol name is `wondermeet.engineai.v1`; both are accepted, mapped in `schema_aliases`), `brand="engineai"`, `model="ZQ"`, with `source_ip`.
- `state`: `operating_state`, `current_motion_task`, `available_transition_motions`, `battery_percent`, `temperature`, `health_status`, `faults`, `diagnostic_scope`. The current bridge is not connected to a battery topic yet, so battery level / temperature are reported as `null` and shown as unknown.
- Key: the platform only accepts the dedicated `WONDERMEET_ENGINEAI_BRIDGE_TOKEN` (its value is only in `.env`; the model-specific `WONDERMEET_ENGINEAI_ZQ_BRIDGE_TOKEN` can override it) and no longer accepts the old token from the Hightorque template. The token file on the robot (mode 600) must contain the same value; restart the ZQ bridge after changing it. `.env` is loaded only when the backend starts, so restart the backend after changing it.
- Models connected so far are the `ZQ` and `PM01` (the PM01 has three-state capability; its bridge code is complete but not yet tested on a real robot). `SE01` and `T800` appear in the brand catalog but show "Brand interface not connected yet" (品牌接口待接入) after registration; they will be enabled once their bridge fields have been checked.
- Read-only: the platform only subscribes to the state topic and never publishes control / motion topics to the ZQ.
- Self-check: `mqtt.accepted` in `GET /api/v1/health` keeps increasing and `rejected` does not; `ZQ-001` goes online, and the device details show "众擎 ZQ ROS2 → MQTT".

### EngineAI PM01 integration (three states)

The EngineAI PM01 reuses the `wondermeet.engineai.v1` protocol family. The standalone package `bridge/ros2_ws/src/wondermeet_engineai_mqtt` in this repository provides a **read-only telemetry node** and a **separate control node**. The platform capability, frontend state buttons and robot-side bridge code are complete and pass offline tests, but have **not been verified on a real robot**. Do not deploy the control node or send state commands to the robot without explicit consent.

- State mapping (platform state key → `target_motion_name` in ROS2 `/motion/set_motion_state`):

| Remote control buttons | Platform state key | ROS2 state | Meaning and caution |
|---|---|---|---|
| LB+Start | `idle` | `idle` | Zero torque; joints are disabled and the robot may lose support |
| LB+RB | `lock` | `passive` | Damping (global soft emergency stop); the robot may fall |
| LB+A | `stand` | `pd_stand` | Ready stand / stiff limbs; must be allowed by the current state machine's `available_transition_motions` (for example, from `idle` usually only `passive` is allowed first) |

- The platform shows three state buttons, "zero torque / damping / ready stand". In `capabilities.py`, `move`, `rotate`, actions and group control are disabled for the PM01, and the frontend hides the movement card and the scheduled tasks entry.
- Robot side: the telemetry node only subscribes to `/motion/motion_state` and publishes signed telemetry to `wondermeet/robot/<device_number>/state` at 1 Hz. The control node runs as a separate process, subscribes to `.../control` and accepts only `state` and `stop`. It verifies the signature, checks the device number / model / expiry time / session and sequence number, and checks the live state allowlist before executing. `stop` maps to `passive`, always has priority and needs no session. The node never disables a state automatically, nor does it switch to passive damping when it disconnects or exits; a person must handle that with an explicit emergency stop or the physical remote control.
- Key: in the platform's `.env`, use `WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN` (preferred) or `WONDERMEET_ENGINEAI_BRIDGE_TOKEN`; on the robot, store it in `~/.config/wondermeet/engineai_bridge_token` (mode 600). The configuration file (device number, broker address) is maintained by the user.
- For build and run commands, safety prerequisites and the integration checklist, see the [EngineAI PM01 integration notes](docs/engineai-pm01-bridge.md) and the [bridge package README](bridge/ros2_ws/src/wondermeet_engineai_mqtt/README.md).

### Venue monitoring video (场馆监控视频, go2rtc + WebRTC)

Venue cameras do not use the robot frame-pushing channel. Instead, the backend starts a local **go2rtc** video gateway, which pulls RTSP from the cameras and sends H.264 to the browser over WebRTC without transcoding.

1. Download go2rtc for Windows (`go2rtc_win64.zip`, from GitHub AlexxIT/go2rtc Releases) and put `go2rtc.exe` at `tools\go2rtc\go2rtc.exe` (the directory is already in `.gitignore`).
2. Put the camera account in `.env`: `WONDERMEET_CAMERA_USER=admin`, `WONDERMEET_CAMERA_PASSWORD=...`. Dahua paths are used by default (sub-stream `subtype=1`, main stream `subtype=0`); for Hikvision and other brands, change `WONDERMEET_CAMERA_SUB_PATH` / `WONDERMEET_CAMERA_MAIN_PATH`.
3. After you run `.\start.ps1`, the backend generates `backend/data/go2rtc.yaml` and starts go2rtc. Adding or deleting camera points reloads it automatically. `.\stop.ps1` also stops go2rtc.
4. To watch from phones or other devices, Windows Firewall must allow the WebRTC port `8555` (TCP and UDP; change it with `WONDERMEET_WEBRTC_PORT`). When the system prompt appears on the first go2rtc run, choose "Allow on private networks".

Security design:

- The generated `go2rtc.yaml` only contains references such as `${WM_CAM_PASS}`. The password is passed to go2rtc only through the child process environment and is never written to disk.
- The go2rtc management API only listens on `127.0.0.1:1984`, with a random password generated at every start (`local_auth`), so web pages cannot rewrite its configuration. go2rtc's own RTSP relay service (8554) is disabled.
- The browser only sends an SDP offer to `POST /api/v1/cameras/{id}/webrtc` (`quality=sub|hd`), and the backend forwards it. The frontend never receives the RTSP address or password.
- Video is not written to disk or recorded; recording is still handled by the on-site NVR.

Notes:

- Only H.264 is widely supported by browser WebRTC. If a feed is black while its status is normal, change the encoding of that stream to H.264 on the camera's web page (Dahua sub-streams usually default to H.264, while main streams may be H.265).
- When you open the "Venue monitoring" (场馆监控) page, all cards connect immediately and keep playing live (sub-stream). They reconnect automatically after a drop (starting at 3 seconds and doubling up to 1 minute; if the browser does not support H.265, it retries once a minute) and disconnect only when you leave the page. Sixteen sub-streams at about 704×576 are fine on a LAN, but watch your data usage on mobile networks.
- The button at the bottom right of a card opens full screen, which switches to the HD main stream automatically and falls back to the sub-stream within 8 seconds if the browser cannot decode it (such as H.265). Tapping the card itself opens the HD dialog, which can also go full screen.
- API: `GET /api/v1/cameras` (`status`: `ready` / `starting` / `error` / `unconfigured`, with `status_reason`), `GET /api/v1/cameras/gateway`, `POST /api/v1/cameras/{id}/webrtc`. The same IP cannot be registered twice (409).

Video recorder (Hikvision NVR, read-only):

- Put `WONDERMEET_NVR_HOST=192.168.1.118` and `WONDERMEET_NVR_PASSWORD=...` in `.env` (the account defaults to `admin`). The backend only reads through ISAPI (Digest authentication) and never changes any recorder settings.
- The monitoring page shows the number of online recorder channels and the disk status (hover over the badge for the model, firmware and each disk). Each card is matched to a recorder channel by IP and shows, for example, "Recorder D15 online / offline".
- When live video cannot be played (for example, Chrome does not support H.265), the card automatically shows recorder snapshots instead: every 5 seconds on cards, and every 2 seconds in the HD dialog and full screen. It switches back to video once live playback recovers.
- Recorder status is cached for 10 seconds. Snapshots of the same channel are cached for 2 seconds with concurrent requests merged, and at most 4 requests reach the recorder at once. After a wrong password (401), access pauses for 5 minutes so that the recorder does not lock the account.
- API: `GET /api/v1/cameras/nvr`, `GET /api/v1/cameras/{id}/snapshot` (`image/jpeg`; 503 if the recorder is not configured, 404 if the IP is not on the recorder).
- Scripts for troubleshooting the recorder: `scripts\probe_hik_nvr.py --scan` (find devices, no password needed), `--ip 192.168.1.118` (read-only probe).

### Band control (乐队控制, USB wireless module)

"Band control" (乐队控制) in the bottom navigation runs Unitree and AgiBot (Lingxi) band performances: connect → prepare → choose and play a song → stop → finish. The USB wireless module (CH340 / WSN-31, 9600 8N1 by default) is plugged into **the computer running WonderMeet**, and the backend sends commands directly to the band devices without going through MQTT.

- Phones, tablets and other computers on the same LAN can do everything from `http://<system computer IP>:8000`, with no HTTPS and no browser restriction. All devices that open the page see the same state. Anyone who can open the site can control the band, so use it only on a trusted LAN.
- The performance runs in the backend: locking the phone, losing the network or closing the page does not affect playing, automatic stop or the playlist. The system computer must not shut down or sleep.
- When you tap "Connect device" (连接设备), the backend finds the CH340 serial port automatically. If several CH340 devices are plugged in, set the port in `.env` with `WONDERMEET_BAND_PORT=COM3`. If the port is reported as in use, close the old control page or serial tool that is using it on the system computer.
- Use the switch at the top right of the page to choose the Unitree or AgiBot band. Every open page switches together, and the choice survives a backend restart (the first start uses AgiBot, see `DEFAULT_BAND` in `profiles.py`). Switching sends no device commands and keeps the USB connection, but clears the playlist; each band keeps its own flow state and song durations. You cannot switch while a song is playing, while the next song is counting down, or when the last performance was not stopped.
- Both bands use address `0003` for the guitar device. If both are powered on the same channel, guitar commands for one band also reach the other, and the Unitree broadcast stop also stops AgiBot devices.
- The two bands stop differently: Unitree broadcasts `FFFF`, which reaches every device on the same channel; AgiBot does not broadcast and stops its 5 addresses one by one, which takes about 3 seconds.
- The wireless module only sends and never receives, so the page status only means that a command has been sent. Playing stops automatically when the song duration is reached, or at any time with "Stop playing" (停止演奏).
- Playlist: tap the plus sign to the right of a song (or right-click the song on a computer) and choose "Play next" (下一首播放) or "Add to end of list" (加到列表末尾). Stop is sent 1 second after the current song ends, and the next song starts 5 seconds later. After a manual stop, the next song does not start, and the list is kept.
- Devices do not report playback progress, so the end of a song is judged by its duration, 5 minutes for every song by default (`DEFAULT_SONG_SECONDS`). You can enter the duration of a song on the page, or tap "Just finished, record duration" (刚放完，记录时长) right after it ends. It is saved in `band-<乐队>.json` (one file per band) in the backend data directory and shared by all devices.
- If the module is unplugged or the backend restarts, tap "Connect device" again. The page recovers from the last state (if it disconnected while playing, you must stop first); the playlist is not kept.
- API: `GET /api/v1/band` (status and log), `GET /api/v1/band/catalog` (songs), `POST /api/v1/band/commands`. With `WONDERMEET_CONTROL_ENABLED=0`, band control cannot connect either.
- Song numbers, BPM, entry times and singer actions are in `backend/app/band/songs.py`, the device addresses of both bands in `profiles.py`, and the send interval in `service.py`. Restart the backend after changing them.

### Robot video (camera push)

The "front view" (前视画面) in the takeover console does not use venue cameras. A separate frame-pushing bridge on the robot sends JPEG frames to the platform. The platform keeps only the latest frame of each device in memory, so opening several browsers still uses only one stream of bandwidth from the robot. For protocol details, see `docs/robot-camera-channel.md`.

- Push: `POST /api/v1/robots/{device_number}/camera/frames` with `Content-Type: image/jpeg` and the headers `X-Bridge-Token` (the same bridge token as telemetry) and `X-Device-Number`. Each frame is limited to 1 MiB and each robot to 30 fps; success returns `202`.
- Read: `GET .../camera` (status), `.../camera/snapshot` (single frame, 204 if there is none), `.../camera/stream` (MJPEG). The console checks the camera status every 20 seconds. More than 5 s without a new frame counts as a lost stream; the frontend then shows a placeholder and rechecks every 20 seconds. MJPEG runs at 20 fps by default and can be changed with `WONDERMEET_STREAM_FPS` (1–30; non-numeric values fall back to 20); restart the backend after changing it.
- Robot side (K1): `booster@192.168.1.127:/home/booster/wondermeet_camera`, subscribes to `/boostercamera/head/rgb` (NV12 544×448), 8 fps, JPEG q70, about 37 KB per frame. Start it with `bash run.sh`; test offline with `bash run.sh --dry-run --max-frames 3 --save-first /tmp/k1.jpg`.
- Video is not written to disk or recorded. The bridge only sends HTTP and does not subscribe to control topics, so the control path and emergency stop are unaffected.
- Self-check: after the platform is updated, `GET /api/v1/robots/K1-002/camera` returns `available:true` and `width/height`, and the "front view" in the takeover panel shows an image.

### MQTT / C++ ROS2 integration (currently recommended)

Path: C++ ROS2 sender node on the G1 → Mosquitto at 192.168.1.128:1883 → local C++ ROS2 receiver node → FastAPI signature verification / SQLite / frontend. The backend manages the start, exit and crash restart of the C++ receiver, so there is no separate consumer to start. Mosquitto is started by an enabled system service; it is not part of the Python / C++ backend processes.

A random shared key has been generated in this machine's `.env` (mode 600, ignored by Git), and `bash start.sh` loads it automatically. The key has been synced to `~/.config/wondermeet/bridge_token` on the G1 (mode 600). It is never written to source code, YAML, launch arguments or MQTT messages. Nodes sign with HMAC-SHA256, and the backend verifies the signature, device number, collection time and state fields. Mosquitto currently uses anonymous listening on a trusted LAN. HMAC verifies the origin and integrity of messages; it does not encrypt telemetry and is not a broker login password.

On the computer, just run:

```bash
cd /home/yixiao/wondermeet
bash start.sh
```

Open the frontend at `http://192.168.1.128:8000`. The `mqtt` field of `GET /api/v1/health` shows connection, subscription and accepted / rejected counts. When `WONDERMEET_MQTT_HOST` is set, the old HTTP polling of the real G1 is skipped automatically while demo devices keep refreshing; clear the variable to return to HTTP mode. A real Unitree G1 must be registered in the device list with the same number as the node's `device_number`. MQTT matches by number; port 8091 in the device table is only used by the old HTTP adapter and is not the MQTT broker port.

The standalone ROS2 package `wondermeet_g1_mqtt` is in `bridge/ros2_ws/src/` and has been synced to `/home/unitree/wondermeet_mqtt_ws/src/` on the G1. Both use the same source, which contains g1_mqtt_node (robot sender) and mqtt_receiver_node (local receiver). It depends on `rclcpp`, `unitree_hg`, `libmosquitto-dev`, `nlohmann-json3-dev` and `libssl-dev`. First build:

```bash
sudo apt install libmosquitto-dev nlohmann-json3-dev libssl-dev
source ~/unitree_ros2/setup.sh
cd ~/wondermeet_mqtt_ws
bash build.sh
```

The same package has been built locally; rebuild it with `bash bridge/ros2_ws/build.sh`. Local dependencies are in the ignored .deps/ directory, while the G1 uses system dependencies. WONDERMEET_MQTT_TRANSPORT=cpp_ros2 uses the C++ ROS2 receiver; setting it to python uses a Python receiver with the same protocol. The C++ node passes messages to the backend through a subprocess pipe; FastAPI still handles the database, authorization and signature verification.

Start on the G1 with one command (already built):

```bash
bash ~/wondermeet_mqtt_ws/start.sh
```

Or use the standard ROS2 launch:

```bash
source ~/unitree_ros2/setup.sh
source ~/wondermeet_mqtt_ws/install/setup.bash
ros2 launch wondermeet_g1_mqtt g1_mqtt.launch.py
# or: ros2 run wondermeet_g1_mqtt g1_mqtt_node --ros-args -p mqtt_host:=192.168.1.128
```

Parameters are in the package's `config/g1.yaml`: device number, broker address / port, topic, publish interval and LowState / BMS timeouts. Rebuild after changing the YAML, or copy the configuration and run `bash start.sh config:=/absolute/path/g1.yaml`. `UNITREE_ROS_SETUP` can point to the Unitree ROS2 environment script on your machine.

One message per second is sent to `wondermeet/robot/G1-001/state` (QoS 1, not retained). Publishing pauses when LowState times out or its tick stops updating; if the BMS times out, the battery level is null. The backend ignores duplicate / out-of-order states, and timeouts change the status to stale / offline under the existing rules. The battery level comes from BMS soc, the temperature is the highest motor temperature, and mode_machine keeps the raw code. Health and fault mapping are unverified, so health stays unknown. The node only subscribes to two state topics and publishes no robot control messages.

The old bridge/g1_mqtt_publisher.py and bridge/mqtt_consumer.py are kept only for reference. They use the old unsigned protocol; do not run them together with the new nodes.

Signing protocol (UTF-8): the outer layer is `{"payload":"raw JSON string","signature":"lowercase hexadecimal HMAC-SHA256"}`. The inner layer keeps `wondermeet.g1.v1` / `brand` / `model` / `device_number` / `state`, with an optional `source_ip` (the sender's own LAN IP). MQTT messages do not carry the sender's address, so the "Reported IP" (上报 IP) on the device card comes from this field. The platform stores it in a separate column and the frontend shows it first; the registered IP stays unchanged (it is still the HTTP polling target and part of the `real_endpoint` unique constraint). If the field is missing or is not a trusted LAN address, the frontend falls back to the registered IP. The Hightorque bridge node supports this field; the Unitree C++ node does not report it yet.

## Run locally

Requires Node.js 20.19+ / 22.12+ (the currently configured Node 26 is recommended) and Python 3.10+. The built frontend is in `frontend/dist`, so only the backend needs to be started for the first run.

```bash
cd /home/yixiao/wondermeet
bash start.sh
```

Open `http://localhost:8000` on the computer; the API documentation is at `http://localhost:8000/docs`.

If WonderMeet is already running on the chosen port, running `bash start.sh` again shows the existing address and exits normally without creating another process. If another program is using the port, run `PORT=8001 bash start.sh` and open `http://localhost:8001`.

Before moving the project directory, stop the service with Ctrl+C in its terminal, then run `bash start.sh` from the new directory. A running Python process keeps the absolute resource paths from when it started, so it must be restarted after a move. The startup script checks both the API and the home page, so a working API alone is not mistaken for a working web page.

On a phone connected to the same Wi-Fi, open `http://<computer's LAN IP>:8000`. The address detected on the current development computer is `192.168.1.128`; check it again if the network changes. The computer's firewall must allow port 8000, and client isolation must be off on the Wi-Fi. When the browser opens the same service, leave the backend address in "Connection settings" (连接设置) empty.

The startup script only builds the frontend when `frontend/dist` is missing. After changing the frontend, run `cd frontend && npm run build` and restart the service. Open pages switch to the new build within 15 seconds: `index.html` is returned with `Cache-Control: no-store`, and every 15 seconds the frontend compares the `frontend_build` in `/api/v1/health` (the bundle name referenced in dist) and calls `location.reload()` if they differ.

For development, use two terminals:

```bash
# Project directory: backend
.venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload

# frontend/: Vite proxies /api to 8000 automatically
npm run dev
```

### Run on Windows

`start.sh` needs bash and a Linux `.venv`. On Windows, use the equivalent `start.ps1` (when copying the project to Windows, `frontend/dist` can be reused without rebuilding).

```powershell
cd C:\path\to\wondermeet
.\start.ps1                # or double-click start.cmd
```

- The first run creates `.venv-win` with the system's Python 3.10+ (the Linux `.venv` does not work on Windows, so a separate directory is used) and installs `backend/requirements.txt`. If Python is missing, install it with "Add python.exe to PATH" checked, or set the interpreter with `$env:WONDERMEET_PYTHON`.
- If the execution policy blocks it, use `powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1`.
- MQTT is off by default: `WONDERMEET_MQTT_TRANSPORT=cpp_ros2` in `.env` depends on a ROS2 receiver built for Linux, which cannot start on Windows. To connect to a broker, use `.\start.ps1 -Mqtt` (Python transport; a Mosquitto reachable locally or on the LAN is still required).
- `-Port 8001` changes the port. `-Rebuild` forces `npm ci` + `npm run build` to rebuild the frontend (`node_modules` is platform-specific, so a directory copied from Linux needs `npm ci` first).
- For phone access, allow the port in Windows Firewall: `New-NetFirewallRule -DisplayName WonderMeet -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow` (administrator PowerShell).
- Tests: `.\.venv-win\Scripts\python.exe -m pytest backend\tests -q`.

#### Stop on Windows

```powershell
.\stop.ps1               # stop all backends started from this directory; the Mosquitto service keeps running (it starts on boot and robots still use it)
.\stop.ps1 -Port 8001    # stop only the instance started with --port 8001
.\stop.ps1 -DryRun       # preview which processes would be stopped, without stopping them
.\stop.ps1 -StopBroker   # also stop the broker on 1883; stopping the Mosquitto service needs an administrator shell
```

Or double-click `stop.cmd`. The script identifies processes whose command line contains `backend.app.main` + `uvicorn` and refers to this directory's `.venv-win`, so other Python processes are not killed. On Windows, `.venv-win\Scripts\python.exe` is only a launcher; the process that actually listens on the port is its child (the base interpreter). The script therefore stops the child first and then the parent, so the port is not left occupied after it reports success. If another program is using the port, the script says so and leaves it alone. When it finishes, it shows the command for starting again (`.\start.ps1 -Mqtt` if MQTT is configured in `.env`).

#### MQTT broker on Windows

`MQTT connection refused (rc)` / `MQTT disconnected; retrying` in the sender's log means it **cannot reach the broker**, which has nothing to do with backend signature verification. First check that a process is really listening on 192.168.1.128:1883 (`Get-NetTCPConnection -LocalPort 1883 -State Listen`).

Installing Mosquitto is recommended (it then starts with Windows as a system service):

```powershell
winget install EclipseFoundation.Mosquitto
# Note: the mosquitto.conf shipped with 2.x contains only comments, which means
# "listen on 127.0.0.1 only, no anonymous access". Robots on the LAN will still get
# connection refused / not authorized.
```

After installing, run the project's setup script once in an **administrator PowerShell** (it switches to `0.0.0.0:1883` + anonymous access, restarts the service and opens the firewall; it can be run repeatedly):

```powershell
cd C:\Users\23660\Desktop\wondermeet
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-mosquitto.ps1
```

The script backs up the original `mosquitto.conf` (`mosquitto.conf.bak-wondermeet`), stops any temporary broker occupying `0.0.0.0:1883`, and verifies that the service is really listening on `0.0.0.0:1883`.

To avoid administrator rights entirely, start a foreground instance of the installed Mosquitto with the project's configuration (Windows allows different processes to bind the same port on `0.0.0.0` and `127.0.0.1`):

```powershell
& "C:\Program Files\mosquitto\mosquitto.exe" -c scripts\mosquitto.conf -v   # keep this window open
```

Or use the amqtt development broker configured in the project:

```powershell
.\.venv-win\Scripts\python.exe -m pip install amqtt        # only once
.\.venv-win\Scripts\amqtt.exe -c scripts\mqtt_broker.yaml  # keep this window open
.\start.ps1 -Mqtt                                          # in another window
```

You can verify the whole path without a robot (this signs a G1 frame with the shared key in `.env` and publishes it to the same topic):

```powershell
.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py --count 3
.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py --host 127.0.0.1 --number G1-001
```

The `mqtt` field of `GET /api/v1/health` shows `connected` / `subscribed` / `accepted` / `rejected`. When a message is rejected, the backend log now prints the exact reason, such as `Rejected MQTT telemetry (ValueError: Invalid signature)`, `... (ValueError: Register the real G1 before ingesting telemetry)` or `... (ValueError: MQTT topic identity mismatch)`.

## Connecting a real G1: an IP is not enough, a collector is also required

**This section describes the retained SDK2 → HTTP adapter. The recommended method is now C++ ROS2 → MQTT, which is already connected to a physical G1.** A robot must not be shown as online or fault-free just because its IP responds to ping.

The official G1 SDK2 uses DDS; this project does not assume that the stock robot provides an HTTP `/v1/state`. The included `bridge/g1_bridge.py` runs on a development or onboard computer that can read the target G1's DDS, and converts its state to the platform protocol.

```text
G1 rt/lowstate
      ↓ SDK2 / DDS (configured for the actual interface, domain and network)
G1 read-only collector :8091/v1/state
      ↓ venue Wi-Fi / HTTP
WonderMeet backend :8000 → web page
```

1. Install SDK2 Python and its CycloneDDS dependency following Unitree's official documentation.
2. Confirm that the development computer can read `rt/lowstate` from exactly one G1. Do not run examples that switch motion modes or send control commands.
3. On that computer, run the following (change the interface name to match your system):

```bash
python3 bridge/g1_bridge.py --interface eth0 --domain 0 --number G1-001 --port 8091
```

4. Add the device on the web page with `G1-001`, the IP of the collector host and port `8091`. If the collector runs on the robot's onboard computer, enter that host's IP; it is not the IP of just any stock robot.
5. The device is shown as online only after valid, fresh data arrives. Without DDS data the collector returns 503. A wrong number, old data or a protocol mismatch never refreshes the online time.

**Multiple robots**: the SDK's example topics are not naturally isolated by this platform's IP / number. When several G1s share a DDS network, data from an arbitrary robot must not be assigned to a given number. Isolate them by interface / domain / network in an officially supported way, or deploy a separate onboard collector on each robot. Different collector hosts can use the same port.

### Current G1 mapping scope

Only `unitree_hg.msg.dds_.LowState_` / `rt/lowstate` is subscribed to. The tick is used to detect new data, and the temperature is the highest available motor temperature.

Battery, operating mode and full fault codes are not inferred without verification; those fields stay `null` / `unknown`. The current integration therefore cannot promise that "the whole robot is fault-free". The model, firmware and related diagnostic topics must be confirmed on site before the mapping is extended. The collector contains no `ChannelPublisher`, mode switching, low-level control or motion commands.

### Collector protocol

```http
GET http://<collector host IP>:8091/v1/state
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
    "diagnostic_scope": "describe the verified diagnostic coverage"
  }
}
```

The time above is only a protocol example. Use the actual collection time with a time zone, and keep the clocks of the computer and the collector host in sync. The backend rejects messages more than 30 seconds old or more than 15 seconds in the future. The displayed status uses the older of the receive time and the collection time: online within 5 seconds, data timeout from 5 to 15 seconds, and offline after 15 seconds. A device that has never reported shows as waiting for connection, and a supported G1 shows as offline when a query fails. Health becomes unknown when data times out or the device is offline.

## API endpoints

| Method | Path | Function |
|---|---|---|
| GET | `/api/v1/health` | Service health |
| GET | `/api/v1/brands` | Brand list |
| GET / POST | `/api/v1/robots` | List / add devices |
| GET / PATCH / DELETE | `/api/v1/robots/{id}` | Details / change name or model (`{"name": "New name", "model": "Mini Pi"}`, at least one of the two; number, IP and other registration data are unchanged) / delete (including telemetry history; frees the number and IP + port) |
| POST | `/api/v1/robots/{id}/refresh` | Query the collector immediately |
| GET | `/api/v1/robots/{id}/telemetry?limit=30` | Telemetry history |
| POST | `/api/v1/robots/{id}/telemetry` | Push a state; requires `X-Bridge-Token` |
| GET | `/api/v1/schedules/catalog?brand=booster` | Models, robots and the action / state allowlist available to scheduled tasks |
| GET / POST | `/api/v1/schedules` | List / create scheduled tasks |
| GET / PUT / DELETE | `/api/v1/schedules/{id}` | Scheduled task details / replace / delete |
| POST | `/api/v1/schedules/{id}/start` | Turn the switch on and run the task |
| POST | `/api/v1/schedules/{id}/stop` | Turn the switch off, stop and disable the task |
| POST / DELETE | `/api/v1/demo` | Load / clear the demo |
| GET / POST | `/api/v1/cameras` | Camera points |
| DELETE | `/api/v1/cameras/{id}` | Delete a camera point |

The HTTP push endpoint is kept for other adapters. Its token comes from the `WONDERMEET_BRIDGE_TOKEN` environment variable; if unset, one is generated in the SQLite settings. The old HTTP bridge uses polling; the new MQTT integration writes directly to the same snapshot service and is verified with the same shared key.

## Porting to a mobile app later

The project already uses a mobile layout, safe-area spacing, touch controls and separate frontend / backend APIs, and includes `frontend/capacitor.config.ts`. This is a packaging entry point, not a finished APK / IPA. Once the app identifier is decided, install `@capacitor/android` / `@capacitor/ios`, run `npx cap add android` / `npx cap add ios`, sync dist, and then sign and build with Android Studio / Xcode.

An app store version also needs real authentication, HTTPS, native LAN permissions, a privacy statement, signing and review. iOS builds require macOS / Xcode. Do not use the local database or the development HTTP server as a production service. When a native wrapper accesses a separate backend, configure the backend address, explicit CORS origins and the platform's network permissions.

## Tests and configuration

```bash
.venv/bin/python -m pytest backend/tests -q
cd frontend && npm run build
```

The local database is stored in `backend/data/wondermeet.db` by default. See `.env.example` for configuration examples. `start.sh` loads `.env` automatically; export the variables yourself when starting uvicorn directly. Use `npm ci` for a full frontend reinstall; the exact Python dependencies are in `backend/requirements.lock.txt`.

This is a development prototype for a trusted LAN, and the web CRUD has no real authentication. Do not expose it directly to the public internet.

## Official Unitree source references

- SDK2 Python: https://github.com/unitreerobotics/unitree_sdk2_python
- G1 low-level example (refer to the state subscription only; do not copy the motion control): https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/g1/low_level/g1_low_level_example.py
- G1 LowState message structure: https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/idl/unitree_hg/msg/dds_/_LowState_.py
