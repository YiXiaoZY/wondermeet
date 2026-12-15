"""Session, sequence and motion-state checks for the PM01 control bridge.

This module contains no ROS, MQTT or wall-clock dependencies.  The node feeds
it the latest ``/motion/motion_state`` reading and parsed control commands; the
returned ``Decision`` says whether, and what, to publish to
``/motion/set_motion_state``.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable

from .protocol import (
    STATE_TARGETS,
    STOP_TARGET,
    ControlCommand,
)


@dataclass(frozen=True)
class Decision:
    accepted: bool
    target: str | None = None
    reason: str = ''
    is_stop: bool = False


class ControlLogic:
    """Stateful PM01 policy shared by the node and the unit tests.

    Rules:
    * ``stop`` is always accepted after protocol verification and maps to
      ``passive``.  It also advances the active session's sequence so a late
      ``state`` cannot be applied after it.
    * A signed ``state`` from a new session replaces the active session and
      resets the sequence window; older sessions are ignored afterwards.
    * Duplicate/older sequence numbers in the same session are ignored.
    * A state request must be recent, fresh and allowed by the robot's actual
      ``available_transition_motions`` list when it differs from the current
      task.  Requests equal to the current task are accepted as no-ops.
    """
    def __init__(
        self,
        *,
        state_timeout: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        if state_timeout <= 0:
            raise ValueError('state_timeout 必须大于 0')
        self._state_timeout = float(state_timeout)
        self._clock = clock
        self._lock = threading.Lock()
        self._motion_task: str | None = None
        self._available: tuple[str, ...] = ()
        self._state_at: float | None = None
        self._session_id: str | None = None
        self._last_sequence = -1
        self._last_issued_at: datetime | None = None

    def update_motion_state(
        self,
        current_motion_task: str,
        available_transition_motions: Iterable[str],
    ) -> None:
        """Record the latest robot state (expected at roughly 5 Hz)."""
        task = str(current_motion_task)
        available = tuple(str(item) for item in available_transition_motions)
        with self._lock:
            self._motion_task = task
            self._available = available
            self._state_at = self._clock()

    def handle(self, command: ControlCommand) -> Decision:
        """Decide whether ``command`` may be published to ROS."""
        with self._lock:
            return self._handle_locked(command)

    def _handle_locked(self, command: ControlCommand) -> Decision:
        if command.is_stop:
            if command.session_id == self._session_id:
                if command.sequence > self._last_sequence:
                    self._last_sequence = command.sequence
                if (
                    command.issued_at is not None
                    and (
                        self._last_issued_at is None
                        or command.issued_at > self._last_issued_at
                    )
                ):
                    self._last_issued_at = command.issued_at
            return Decision(
                accepted=True,
                target=STOP_TARGET,
                reason='stop 报文：切换到 passive（阻尼）',
                is_stop=True,
            )

        if command.session_id != self._session_id:
            if (
                self._session_id is not None
                and self._last_issued_at is not None
                and command.issued_at is not None
                and command.issued_at < self._last_issued_at
            ):
                return Decision(False, None, '旧会话的 state 指令已忽略')
            self._session_id = command.session_id
            self._last_sequence = -1

        if command.sequence <= self._last_sequence:
            return Decision(False, None, '同一会话内重复或过期的 sequence 已忽略')

        # Consume this sequence even if the motion-state check below rejects
        # the request, so a late replay cannot pass after a newer command.
        self._last_sequence = command.sequence
        if (
            command.issued_at is not None
            and (
                self._last_issued_at is None
                or command.issued_at > self._last_issued_at
            )
        ):
            self._last_issued_at = command.issued_at

        if self._state_at is None or self._motion_task is None:
            return Decision(False, None, '尚未收到 /motion/motion_state，已拒绝')

        age = self._clock() - self._state_at
        if age > self._state_timeout:
            return Decision(False, None, '机器人状态反馈已过期，已拒绝')

        target = STATE_TARGETS.get(command.state or '')
        if target is None:
            return Decision(False, None, f'未知平台状态 {command.state!r}')

        if target == self._motion_task:
            # Do not re-enter a state the robot is already in.  This also
            # makes pressing the same remote-equivalent button twice a no-op.
            return Decision(True, None, f'机器人已处于 {target}，无需重复发布')

        available = ', '.join(self._available) or '（无）'
        if target not in self._available:
            return Decision(
                False,
                None,
                f'当前 {self._motion_task} 不允许切换到 {target}；可用：{available}',
            )

        return Decision(
            accepted=True,
            target=target,
            reason=f'{command.state} → {target}',
        )
