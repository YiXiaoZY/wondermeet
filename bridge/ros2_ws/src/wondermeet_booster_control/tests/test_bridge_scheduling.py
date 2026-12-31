import threading
import time
import unittest

from wondermeet_control import protocol
from wondermeet_control.bridge import ControlBridge
from wondermeet_control.config import Config, Limits, MqttConfig, Topics

TOKEN = "unit-test-token-" + "x" * 48


class FakeMessage:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload


class RecordingRobot:
    def __init__(self) -> None:
        self.calls = []
        self.lock = threading.Lock()
        self.lion_phase = None

    def _record(self, action, detail=None):
        with self.lock:
            self.calls.append((action, detail, time.time()))

    def move_direction(self, direction):
        self._record("move", direction)

    def stop(self):
        self._record("stop")
        return {"stopped": True}

    def state(self, state):
        self._record("state", state)

    def action(self, action_id):
        self._record("action", action_id)

    def head(self, pitch):
        self._record("head", pitch)

    def status(self):
        return {}


class SchedulingHarness:
    def __init__(self, expires_skew_s: float = 2.0) -> None:
        cfg = Config(
            device_number="K1-002",
            brand="booster",
            model="K1",
            mqtt=MqttConfig(),
            topics=Topics(control="c", ack="a"),
            token_file="/tmp/none",
            limits=Limits(expires_skew_s=expires_skew_s, move_watchdog_ms=5000),
        )
        self.robot = RecordingRobot()
        self.bridge = ControlBridge(cfg, self.robot, TOKEN)
        self.acks = []
        self.bridge._publish_ack = self.acks.append

    def payload(self, action="move", sid="g1", seq=1, *, issued_at, expires_at, execute_at=None, **extra):
        command = {
            "session_id": sid,
            "sequence": seq,
            "action": action,
            "issued_at": issued_at,
            "expires_at": expires_at,
            "speed": "default",
        }
        if execute_at is not None:
            command["execute_at"] = execute_at
        if action == "move":
            command["direction"] = extra.pop("direction", "forward")
        elif action == "state":
            command["state"] = extra.pop("state", "stand")
        elif action == "action":
            command["action_id"] = extra.pop("action_id", "wave")
        command.update(extra)
        return {
            "schema": protocol.CONTROL_SCHEMA,
            "brand": "booster",
            "model": "K1",
            "device_number": "K1-002",
            "command": command,
        }

    def send(self, payload):
        envelope = protocol.wrap(payload, TOKEN).encode("utf-8")
        self.bridge._on_message(None, None, FakeMessage(envelope))

    def wait_acks(self, count, timeout=1.5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(self.acks) >= count:
                return list(self.acks)
            time.sleep(0.01)
        return list(self.acks)

    def calls_snapshot(self):
        with self.robot.lock:
            return list(self.robot.calls)

    def close(self):
        self.bridge.stop()


class BridgeSchedulingTest(unittest.TestCase):
    def setUp(self):
        self.harness = None

    def make_harness(self, **kwargs):
        self.harness = SchedulingHarness(**kwargs)
        self.addCleanup(self.harness.close)
        return self.harness

    def assert_ack(self, ack, result, code=None, action=None):
        self.assertEqual(ack["result"], result)
        if code is not None:
            self.assertEqual(ack["code"], code)
        if action is not None:
            self.assertEqual(ack["command_type"], action)

    def test_commands_wait_for_execute_at_and_run_in_due_order(self):
        h = self.make_harness()
        base = time.time()
        due1 = base + 0.20
        due2 = base + 0.32
        h.send(h.payload("move", "g1", 1, issued_at=base, execute_at=due1, expires_at=base + 30))
        h.send(h.payload("move", "g1", 2, issued_at=base + 0.01, execute_at=due2, expires_at=base + 30))
        self.assertEqual(h.calls_snapshot(), [])
        acks = h.wait_acks(2)
        self.assertEqual(len(acks), 2)
        for ack in acks:
            self.assert_ack(ack, "ok", "ok", "move")
        calls = h.calls_snapshot()
        self.assertEqual([c[0] for c in calls], ["move", "move"])
        self.assertGreaterEqual(calls[0][2], due1 - 0.005)
        self.assertGreaterEqual(calls[1][2], due2 - 0.005)
        self.assertGreater(calls[1][2] - calls[0][2], 0.05)

    def test_scheduled_duplicate_sequence_is_rejected_at_execution(self):
        h = self.make_harness()
        base = time.time()
        due = base + 0.15
        body = h.payload("move", "g1", 1, issued_at=base, execute_at=due, expires_at=base + 30)
        h.send(body)
        h.send(body)
        acks = h.wait_acks(2)
        self.assertEqual(len(acks), 2)
        self.assertEqual([a["result"] for a in acks], ["ok", "rejected"])
        self.assertEqual(acks[1]["code"], "replay")
        self.assertEqual(len(h.calls_snapshot()), 1)

    def test_newer_scheduled_stop_supersedes_older_pending_move(self):
        h = self.make_harness()
        base = time.time()
        h.send(h.payload("stop", "g2", 0, issued_at=base + 0.05, execute_at=base + 0.12, expires_at=base + 5))
        h.send(h.payload("move", "g1", 1, issued_at=base, execute_at=base + 0.20, expires_at=base + 30))
        acks = h.wait_acks(1)
        self.assertEqual(len(acks), 1)
        self.assert_ack(acks[0], "ok", "ok", "stop")
        time.sleep(0.15)
        self.assertEqual([c[0] for c in h.calls_snapshot()], ["stop"])
        self.assertEqual(len(h.acks), 1)

    def test_scheduled_stop_allowed_from_retired_session(self):
        h = self.make_harness()
        base = time.time()
        immediate = h.payload("move", "single", 1, issued_at=base, expires_at=base + 30)
        h.send(immediate)
        self.assertEqual(len(h.calls_snapshot()), 1)
        h.send(h.payload("stop", "group-old", 0, issued_at=base + 0.05, execute_at=base + 0.12, expires_at=base + 5))
        acks = h.wait_acks(2)
        self.assertEqual(len(acks), 2)
        self.assert_ack(acks[0], "ok", "ok", "move")
        self.assert_ack(acks[1], "ok", "ok", "stop")
        self.assertEqual([c[0] for c in h.calls_snapshot()], ["move", "stop"])

    def test_scheduled_command_older_than_last_executed_is_rejected(self):
        h = self.make_harness()
        base = time.time()
        h.send(h.payload("move", "s2", 1, issued_at=base, expires_at=base + 30))
        h.send(h.payload("move", "s2", 2, issued_at=base - 1, execute_at=base + 0.1, expires_at=base + 30))
        acks = h.wait_acks(2)
        self.assertEqual(len(acks), 2)
        self.assert_ack(acks[0], "ok", "ok", "move")
        self.assert_ack(acks[1], "rejected", "stale_schedule", "move")
        self.assertEqual(len(h.calls_snapshot()), 1)

    def test_expired_scheduled_command_is_rejected_at_execution(self):
        h = self.make_harness(expires_skew_s=0.0)
        base = time.time()
        due = base + 0.12
        h.send(h.payload("move", "g1", 1, issued_at=base, execute_at=due, expires_at=due))
        acks = h.wait_acks(1)
        self.assertEqual(len(acks), 1)
        self.assert_ack(acks[0], "rejected", "expired", "move")
        self.assertEqual(h.calls_snapshot(), [])

    def test_late_scheduled_command_still_fresh_executes_immediately(self):
        h = self.make_harness()
        base = time.time()
        h.send(h.payload("move", "g1", 1, issued_at=base - 1, execute_at=base - 0.05, expires_at=base + 30))
        acks = h.wait_acks(1)
        self.assertEqual(len(acks), 1)
        self.assert_ack(acks[0], "ok", "ok", "move")
        calls = h.calls_snapshot()
        self.assertEqual(len(calls), 1)
        self.assertLess(calls[0][2], base + 0.2)

    def test_immediate_command_clears_pending_scheduled_commands(self):
        h = self.make_harness()
        base = time.time()
        h.send(h.payload("move", "g1", 1, issued_at=base, execute_at=base + 0.18, expires_at=base + 30))
        h.send(h.payload("stop", "single", 0, issued_at=base + 0.02, expires_at=base + 30))
        acks = h.wait_acks(1)
        self.assertEqual(len(acks), 1)
        self.assert_ack(acks[0], "ok", "ok", "stop")
        time.sleep(0.25)
        self.assertEqual([c[0] for c in h.calls_snapshot()], ["stop"])
        self.assertEqual(len(h.acks), 1)


if __name__ == "__main__":
    unittest.main()
