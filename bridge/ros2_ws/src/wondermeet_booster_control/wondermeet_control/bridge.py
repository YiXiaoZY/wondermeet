from __future__ import annotations

import heapq
import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

import paho.mqtt.client as mqtt

from .config import Config
from .protocol import Command, ProtocolError, build_ack, parse_envelope, validate_command, wrap
from .robot import BODY_LION_PREPARE, Robot, RobotError

LOG = logging.getLogger("wondermeet.bridge")


class ControlBridge:
    def __init__(
        self,
        cfg: Config,
        robot: Robot,
        token: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg = cfg
        self.robot = robot
        self.token = token
        self.clock = clock
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.active_session: Optional[str] = None
        self.retired_sessions: set[str] = set()
        self._lock = threading.RLock()
        self._move_timer: Optional[threading.Timer] = None
        self._lion_keepalive_event = threading.Event()
        self._lion_keepalive_thread: Optional[threading.Thread] = None
        self._connected = threading.Event()
        # Scheduled group commands are executed at their shared execute_at.
        self._schedule_cv = threading.Condition(self._lock)
        self._schedule_heap: list[tuple[float, float, int, Command, Dict[str, Any]]] = []
        self._schedule_counter = 0
        self._scheduler_thread: Optional[threading.Thread] = None
        self._scheduler_running = False
        self._last_control_timeline = float("-inf")
        self._client = mqtt.Client(
            client_id=f"{cfg.mqtt.client_id_prefix}-{cfg.device_number}-{uuid.uuid4().hex[:6]}",
            clean_session=True,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    # ---------- lifecycle ----------
    def start(self) -> None:
        self._client.connect(self.cfg.mqtt.host, self.cfg.mqtt.port, self.cfg.mqtt.keepalive)
        self._client.loop_start()
        if not self._connected.wait(5.0):
            raise RuntimeError(f"MQTT connect timeout ({self.cfg.mqtt.host}:{self.cfg.mqtt.port})")
        with self._schedule_cv:
            self._start_scheduler_locked()
        LOG.info("bridge started: control=%s ack=%s", self.cfg.topics.control, self.cfg.topics.ack)

    def stop(self) -> None:
        self._stop_scheduler()
        self._lion_keepalive_event.set()
        self._cancel_watchdog()
        try:
            self._client.disconnect()
        finally:
            self._client.loop_stop()

    # ---------- scheduled execution ----------
    def _start_scheduler_locked(self) -> None:
        if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
            self._scheduler_running = True
            return
        self._scheduler_running = True
        thread = threading.Thread(
            target=self._scheduler_loop, daemon=True, name="control-scheduler"
        )
        self._scheduler_thread = thread
        thread.start()

    def _stop_scheduler(self) -> None:
        with self._schedule_cv:
            self._scheduler_running = False
            self._schedule_heap.clear()
            self._schedule_cv.notify_all()
            thread = self._scheduler_thread
            self._scheduler_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _timeline(self, cmd: Command) -> float:
        if cmd.issued_at is not None:
            return cmd.issued_at
        if cmd.execute_at is not None:
            return cmd.execute_at
        return self.clock()

    def _drop_older_scheduled_locked(self, timeline: float) -> None:
        if not self._schedule_heap:
            return
        kept = [entry for entry in self._schedule_heap if entry[1] >= timeline]
        if len(kept) != len(self._schedule_heap):
            self._schedule_heap[:] = kept
            heapq.heapify(self._schedule_heap)

    def run_forever(self) -> None:
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            LOG.info("interrupted")

    # ---------- mqtt ----------
    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Dict[str, Any], rc: int) -> None:
        if rc == 0:
            client.subscribe(self.cfg.topics.control, qos=self.cfg.mqtt.qos)
            self._connected.set()
            LOG.info("MQTT connected to %s:%s", self.cfg.mqtt.host, self.cfg.mqtt.port)
        else:
            LOG.error("MQTT connect failed: rc=%s", rc)

    def _on_disconnect(self, client: mqtt.Client, userdata: Any, rc: int) -> None:
        self._connected.clear()
        if rc != 0:
            LOG.warning("MQTT disconnected: rc=%s", rc)

    def _publish_ack(self, ack: Dict[str, Any]) -> None:
        self._client.publish(self.cfg.topics.ack, wrap(ack, self.token), qos=self.cfg.mqtt.qos)

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            raw = msg.payload.decode("utf-8")
        except UnicodeDecodeError:
            self._publish_ack(self._ack(None, None, None, "rejected", "bad_encoding", "payload is not UTF-8"))
            return

        try:
            payload, _ = parse_envelope(raw, self.token)
        except ProtocolError as exc:
            LOG.warning("rejected envelope: %s", exc.message)
            self._publish_ack(self._ack(None, None, None, "rejected", exc.code, exc.message))
            return

        sid = None
        seq = None
        action = None
        raw_command = payload.get("command")
        if isinstance(raw_command, dict):
            sid = raw_command.get("session_id")
            seq = raw_command.get("sequence")
            action = raw_command.get("action")
        if isinstance(raw_command, dict) and raw_command.get("execute_at") is not None:
            self._handle_scheduled(payload, sid, seq, action)
        else:
            # Legacy single-robot commands (and old platform versions) have no
            # execute_at and keep executing immediately.
            self._handle_immediate(payload, sid, seq, action)

    def _handle_immediate(
        self,
        payload: Dict[str, Any],
        sid: Optional[str],
        seq: Optional[int],
        action: Optional[str],
    ) -> None:
        ack_args = None
        with self._schedule_cv:
            now = self.clock()
            try:
                cmd, active = validate_command(
                    payload,
                    self.cfg,
                    self.sessions,
                    self.active_session,
                    self.retired_sessions,
                    now=now,
                    commit=True,
                )
            except ProtocolError as exc:
                LOG.warning("rejected command %s/%s: %s", sid, seq, exc.message)
                ack_args = (sid, seq, action, "rejected", exc.code, exc.message)
            else:
                if active != self.active_session:
                    LOG.info("control session switched: %s -> %s", self.active_session, active)
                self.active_session = active
                # An immediate command supersedes every pending scheduled one.
                self._schedule_heap.clear()
                timeline = self._timeline(cmd)
                if timeline > self._last_control_timeline:
                    self._last_control_timeline = timeline
                result, code, message = self._run_locked(cmd)
                ack_args = (cmd.session_id, cmd.sequence, cmd.action, result, code, message)
        self._publish_ack(self._ack(*ack_args))

    def _handle_scheduled(
        self,
        payload: Dict[str, Any],
        sid: Optional[str],
        seq: Optional[int],
        action: Optional[str],
    ) -> None:
        rejection = None
        with self._schedule_cv:
            now = self.clock()
            try:
                cmd, _ = validate_command(
                    payload,
                    self.cfg,
                    self.sessions,
                    self.active_session,
                    self.retired_sessions,
                    now=now,
                    commit=False,
                )
                timeline = self._timeline(cmd)
                if timeline < self._last_control_timeline:
                    raise ProtocolError(
                        "stale_schedule", "command is older than the last executed command", sid, seq
                    )
                self._schedule_counter += 1
                heapq.heappush(
                    self._schedule_heap,
                    (float(cmd.execute_at), timeline, self._schedule_counter, cmd, payload),
                )
                self._start_scheduler_locked()
                self._schedule_cv.notify_all()
            except ProtocolError as exc:
                LOG.warning("rejected scheduled command %s/%s: %s", sid, seq, exc.message)
                rejection = (sid, seq, action, "rejected", exc.code, exc.message)
            else:
                LOG.info(
                    "scheduled %s seq=%s sid=%s execute_at=%.3f early_ms=%.1f",
                    cmd.action,
                    cmd.sequence,
                    cmd.session_id,
                    cmd.execute_at,
                    (cmd.execute_at - now) * 1000.0,
                )
        if rejection is not None:
            self._publish_ack(self._ack(*rejection))

    def _scheduler_loop(self) -> None:
        while True:
            ack_args = None
            with self._schedule_cv:
                while True:
                    if not self._scheduler_running:
                        return
                    if not self._schedule_heap:
                        self._schedule_cv.wait()
                        continue
                    due, timeline, _, cmd, payload = self._schedule_heap[0]
                    now = self.clock()
                    if due > now:
                        self._schedule_cv.wait(timeout=min(due - now, 1.0))
                        continue
                    heapq.heappop(self._schedule_heap)
                    break

                now = self.clock()
                if timeline < self._last_control_timeline:
                    LOG.warning(
                        "rejected scheduled command %s/%s: stale_schedule (superseded before execution)",
                        cmd.session_id,
                        cmd.sequence,
                    )
                    ack_args = (
                        cmd.session_id, cmd.sequence, cmd.action,
                        "rejected", "stale_schedule", "command was superseded before execution",
                    )
                else:
                    try:
                        validated, active = validate_command(
                            payload,
                            self.cfg,
                            self.sessions,
                            self.active_session,
                            self.retired_sessions,
                            now=now,
                            commit=True,
                        )
                    except ProtocolError as exc:
                        LOG.warning(
                            "rejected scheduled command %s/%s: %s",
                            cmd.session_id, cmd.sequence, exc.message,
                        )
                        ack_args = (
                            cmd.session_id, cmd.sequence, cmd.action,
                            "rejected", exc.code, exc.message,
                        )
                    else:
                        if active != self.active_session:
                            LOG.info("control session switched: %s -> %s", self.active_session, active)
                        self.active_session = active
                        if timeline > self._last_control_timeline:
                            self._last_control_timeline = timeline
                        self._drop_older_scheduled_locked(timeline)
                        late_ms = max(0.0, (now - due) * 1000.0)
                        result, code, message = self._run_locked(
                            validated,
                            f" scheduled=1 execute_at={due:.6f} late_ms={late_ms:.1f}",
                        )
                        ack_args = (
                            validated.session_id, validated.sequence, validated.action,
                            result, code, message,
                        )
            if ack_args is not None:
                self._publish_ack(self._ack(*ack_args))

    def _run_locked(self, cmd: Command, log_extra: str = "") -> tuple[str, str, str]:
        result, code, message = "ok", "ok", ""
        try:
            with self._lock:
                self._execute(cmd)
            LOG.info("executed %s seq=%s sid=%s%s", cmd.action, cmd.sequence, cmd.session_id, log_extra)
            if cmd.action == "action" and str(cmd.action_id).startswith("lion-show-"):
                self._start_lion_watcher(str(cmd.action_id))
            elif cmd.action == "action" and cmd.action_id == "lion-walk":
                self._start_lion_keepalive()
        except RobotError as exc:
            result, code, message = "rejected", exc.code, exc.message
            LOG.warning("robot rejected %s: %s (%s)", cmd.action, exc.message, exc.code)
        except Exception as exc:  # noqa: BLE001 - ack must always be sent
            result, code, message = "error", "internal_error", str(exc)
            LOG.exception("execution failed for %s", cmd.action)
        return result, code, message

    def _ack(
        self,
        sid: Optional[str],
        seq: Optional[int],
        ctype: Optional[str],
        result: str,
        code: str,
        message: str,
    ) -> Dict[str, Any]:
        return build_ack(
            device_number=self.cfg.device_number,
            session_id=sid,
            sequence=seq,
            command_type=ctype,
            result=result,
            code=code,
            message=message,
            robot_state=self._safe_state(),
        )

    def _safe_state(self) -> Dict[str, Any]:
        try:
            return self.robot.status()
        except Exception:  # noqa: BLE001 - state is best-effort
            return {}

    # ---------- execution ----------
    def _execute(self, cmd: Any) -> None:
        if cmd.action == "move":
            self.robot.move_direction(cmd.direction)
            self._arm_watchdog()
        elif cmd.action == "stop":
            self._cancel_watchdog()
            self.robot.stop()
        elif cmd.action == "state":
            self._cancel_watchdog()
            self.robot.state(cmd.state)
        elif cmd.action == "action":
            self._cancel_watchdog()
            self.robot.action(cmd.action_id)
        elif cmd.action == "head":
            self._cancel_watchdog()
            self.robot.head(cmd.pitch)
        else:  # validate_command already rejects this
            raise RobotError("unknown_command", f"unsupported action {cmd.action!r}")

    # ---------- lion show watcher ----------
    def _start_lion_watcher(self, action_id: str) -> None:
        thread = threading.Thread(target=self._watch_lion_show, args=(action_id,), daemon=True)
        thread.start()

    def _watch_lion_show(self, action_id: str) -> None:
        """表演播完后重新挂回舞狮行走。

        LionDanceStart 是一次性表演；motion 播完退出 TrajTrack 后 body 可能
        回到 HumanlikeGait（手臂仍固定）或 AMPGait（已松手），GetStatus 的
        body 不一定是 13，无法靠 body 变化判断结束。实测表演 1 时长约
        31.3s，这里从 31.3s 起每 0.1s 直接尝试重挂舞狮行走；不先走
        prepare（prepare 会先松手，用户要求手臂全程不放下）。用户中途
        stop/切模式时 phase 会变，watcher 立即退出，不抢操作员。
        """
        from wondermeet_control.robot import LION_SHOW_SECONDS

        duration = LION_SHOW_SECONDS.get(action_id, 32.0)
        deadline = time.time() + duration
        while time.time() < deadline:
            time.sleep(0.5)
            with self._lock:
                if self.robot.lion_phase != "show":
                    return
                try:
                    st = self.robot.status()
                except Exception:  # noqa: BLE001 - status is best-effort
                    return
                if st["mode_id"] != 2:
                    return
        with self._lock:
            if self.robot.lion_phase != "show":
                return
            try:
                result = self.robot.resume_lion_walk()
                LOG.info("lion watcher resumed after show: %s", result)
                self._start_lion_keepalive()
            except Exception as exc:  # noqa: BLE001 - keep the bridge alive
                LOG.warning("lion watcher resume failed: %s", exc)

    # ---------- lion walk keepalive ----------
    def _start_lion_keepalive(self) -> None:
        if self._lion_keepalive_thread is not None and self._lion_keepalive_thread.is_alive():
            return
        self._lion_keepalive_event.clear()
        thread = threading.Thread(
            target=self._watch_lion_keepalive, daemon=True, name="lion-keepalive"
        )
        self._lion_keepalive_thread = thread
        thread.start()

    def _watch_lion_keepalive(self) -> None:
        """每 2.5s 刷新一次 LionDanceMove(True)。

        motion 里固定手臂的 task 约 6s 失效，失效即退出 HumanlikeGait、手臂
        放下。这里只在 phase=move 且仍在 kWalking 时刷新，比 6s 提前，且
        stop/切模式/进表演后 phase 变化会自然退出。
        """
        while not self._lion_keepalive_event.wait(2.5):
            with self._lock:
                if self.robot.lion_phase != "move":
                    return
                try:
                    if not self.robot.refresh_lion_move():
                        return
                except Exception as exc:  # noqa: BLE001 - 刷新失败不阻塞控制
                    LOG.warning("lion keepalive failed: %s", exc)
                    return

    # ---------- deadman ----------
    def _arm_watchdog(self) -> None:
        with self._lock:
            self._cancel_watchdog_locked()
            self._move_timer = threading.Timer(self.cfg.limits.move_watchdog_ms / 1000.0, self._watchdog_fire)
            self._move_timer.daemon = True
            self._move_timer.start()

    def _watchdog_fire(self) -> None:
        with self._lock:
            self._move_timer = None
        LOG.warning("move watchdog fired: forcing zero velocity")
        try:
            self.robot.stop()
        except Exception as exc:  # noqa: BLE001
            LOG.error("watchdog stop failed: %s", exc)

    def _cancel_watchdog(self) -> None:
        with self._lock:
            self._cancel_watchdog_locked()

    def _cancel_watchdog_locked(self) -> None:
        if self._move_timer is not None:
            self._move_timer.cancel()
            self._move_timer = None
