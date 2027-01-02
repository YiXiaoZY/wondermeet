"""Timed action sequences for single robots and group control.

The scheduler is deliberately small: one daemon thread wakes up a few times per
second, launches one short-lived worker per due task and then leaves the worker
alone. Workers publish through :class:`ControlService`, so every scheduled
command uses the same whitelist, signing and robot-side control bridge as a
manual command. The scheduler never talks to MQTT directly.

Safety rules:

* single mode holds one takeover lease per robot and refreshes it while waiting;
* group mode uses the same all-or-nothing pre-check as the group console;
* stopping a task publishes ``stop`` and disables the row;
* a completed task also publishes ``stop`` — the sequence may end in "walk" and
  must not leave the robot moving after the operator looks away.

Concurrency rule: the switch in SQLite and ``runtimes`` change together under
``self.lock``. A finished runtime stays registered and blocks the scheduler until
an explicit start or edit removes it, so one switch-on can never run twice, even
if persisting the result fails.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from ..brands import canonical_brand, model_key, catalog as brand_catalog
from ..common import now
from ..control.capabilities import capabilities_for, group_supported
from ..control.models import CommandRequest, GroupCommandRequest
from ..control.service import ControlError, ControlService
from ..robots.store import RobotNotFound, RobotStore
from .models import ScheduleCreate
from .store import ScheduleStore


logger = logging.getLogger(__name__)

POLL_INTERVAL = 0.25
STEP_POLL = 0.2
MAX_LOGS = 200


class ScheduleError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class _Stopped(Exception):
    """Internal signal: the stop button (or backend shutdown) was pressed."""


@dataclass
class ScheduleRuntime:
    schedule_id: str
    started_at: float
    total_cycles: int
    status: str = 'running'
    cycle: int = 0
    step_index: int = -1
    current_step: dict | None = None
    stopping: bool = False
    error: str | None = None
    message: str | None = None
    finished_at: float | None = None
    cycle_started_at: float | None = None
    finished: bool = False
    persisted: bool = True
    commanded: bool = False
    stop_event: threading.Event = field(default_factory=threading.Event)
    logs: deque = field(default_factory=lambda: deque(maxlen=MAX_LOGS))
    thread: threading.Thread | None = None


class ScheduleService:
    def __init__(
        self,
        robots: RobotStore,
        control: ControlService,
        settings,
        view: Callable[[dict], dict],
        *,
        store: ScheduleStore | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.robots = robots
        self.control = control
        self.settings = settings
        self.view = view
        self.clock = clock
        self.store = store or ScheduleStore(robots.database)
        self.lock = threading.RLock()
        self.runtimes: dict[str, ScheduleRuntime] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------

    def initialize(self):
        self.store.initialize()

    def start_scheduler(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name='wondermeet-schedule-scheduler', daemon=True
        )
        self._thread.start()

    def stop_scheduler(self):
        self._stop.set()
        with self.lock:
            runtimes = list(self.runtimes.values())
        for runtime in runtimes:
            runtime.stopping = True
            runtime.stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2)
        for runtime in runtimes:
            if runtime.thread is not None:
                runtime.thread.join(timeout=2)
        self._thread = None

    def _loop(self):
        while not self._stop.wait(POLL_INTERVAL):
            try:
                self._tick()
            except Exception:  # keep the scheduler alive; one bad row must not stop all
                logger.exception('Scheduled task tick failed')

    def _tick(self):
        self._retry_persist()
        if not self._channel_ready():
            # A task switched on while the broker is down stays pending; it does
            # not burn an attempt. The switch remains on until the broker returns.
            return
        for row in self.store.enabled():
            self._launch(row['id'])

    def _channel_ready(self) -> bool:
        return bool(self.control.available and self.control.channel_connected)

    def _active(self, schedule_id: str) -> bool:
        with self.lock:
            runtime = self.runtimes.get(schedule_id)
            return runtime is not None and not runtime.finished

    # -- public operations -------------------------------------------------

    def catalog(self) -> dict:
        """Everything the DIY editor may offer: brands, models, actions, robots."""
        brands = []
        for item in brand_catalog():
            brand_id = item['id']
            models = []
            for model_name in item.get('models', []):
                capabilities = capabilities_for(brand_id, model_name)
                if not capabilities or not capabilities['supported']:
                    continue
                models.append({
                    'model': model_name,
                    'states': list(capabilities['states']),
                    'state_labels': dict(capabilities.get('state_labels', {})),
                    'state_keys': dict(capabilities.get('state_keys', {})),
                    'actions': [dict(action) for action in capabilities.get('actions', [])],
                    'robots': self._catalog_robots(brand_id, model_name),
                })
            if models:
                brands.append({
                    'id': brand_id,
                    'name': item.get('name') or brand_id,
                    'english': item.get('english') or '',
                    'group_supported': group_supported(brand_id),
                    'models': models,
                })
        return {
            'brands': brands,
            'control_enabled': bool(self.control.configured),
            'channel_ready': bool(self.control.available and self.control.channel_connected),
            'server_time': now(),
        }

    def _catalog_robots(self, brand_id: str, model_name: str) -> list[dict]:
        key = model_key(model_name)
        result = []
        for raw in self.robots.list(brand_id):
            robot = dict(raw)
            if model_key(robot['model']) != key:
                continue
            rendered = self.view(robot)
            online = rendered.get('connection_status') == 'online'
            capabilities = capabilities_for(robot['brand'], robot['model'])
            supported = bool(capabilities and capabilities['supported'])
            schedulable = robot['source'] == 'real' and supported
            if robot['source'] != 'real':
                reason = '演示设备不支持定时任务'
            elif not supported:
                reason = '该型号暂不支持控制'
            elif not online:
                reason = '设备离线，到点执行前需恢复在线'
            else:
                reason = None
            result.append({
                'id': robot['id'],
                'name': robot['name'],
                'number': robot['number'],
                'zone': robot['zone'],
                'model': robot['model'],
                'online': online,
                'schedulable': schedulable,
                'selectable': schedulable and online,
                'reason': reason,
            })
        return result

    def list(self) -> list[dict]:
        return [self._view(row) for row in self.store.all()]

    def get(self, schedule_id: str) -> dict:
        return self._view(self._require(schedule_id), detail=True)

    def create(self, data: ScheduleCreate) -> dict:
        record = self._normalize(data)
        record.update(
            id=secrets.token_hex(8),
            created_at=now(),
            updated_at=now(),
            last_run_at=None,
            last_status=None,
            last_message=None,
        )
        row = self.store.create(record)
        return self._view(row, detail=True)

    def update(self, schedule_id: str, data: ScheduleCreate) -> dict:
        with self.lock:
            existing = self._require(schedule_id)
            if self._active(schedule_id):
                raise ScheduleError(409, '任务正在运行，请先停止再编辑')
            record = self._normalize(data)
            record.update(
                id=schedule_id,
                created_at=existing['created_at'],
                updated_at=now(),
            )
            self.store.replace(schedule_id, record)
            self.runtimes.pop(schedule_id, None)
        return self._view(self._require(schedule_id), detail=True)

    def start_now(self, schedule_id: str) -> dict:
        with self.lock:
            self._require(schedule_id)
            if self._active(schedule_id):
                raise ScheduleError(409, '任务已经在运行')
            # The switch is the intent; if the control channel is down, leave the
            # task enabled and let the scheduler launch it once the channel is back.
            self.store.set_enabled(schedule_id, True, updated_at=now())
            self.runtimes.pop(schedule_id, None)
            if self._channel_ready():
                self._launch(schedule_id)
        return self._view(self._require(schedule_id), detail=True)

    def stop(self, schedule_id: str, operator: str | None = None) -> dict:
        self._require(schedule_id)
        # Signal a live worker before taking the lock: a slow database write
        # elsewhere must not delay stopping a real robot.
        runtime = self.runtimes.get(schedule_id)
        if runtime is not None:
            runtime.stop_event.set()
        with self.lock:
            row = self._require(schedule_id)
            runtime = self.runtimes.get(schedule_id)
            if runtime is None:
                self.store.disable(
                    schedule_id, last_status='stopped', last_message='已停用，尚未执行',
                    updated_at=now(),
                )
            elif not runtime.finished:
                runtime.stopping = True
                runtime.stop_event.set()
                self._log(runtime, 'info', f'{operator or "操作员"} 请求停止任务')
                # The worker persists the final status when its current command
                # returns.
                self.store.set_enabled(schedule_id, False, updated_at=now())
            elif row['enabled']:
                # The run is over but its result could not be persisted.
                self.store.set_enabled(schedule_id, False, updated_at=now())
        return self._view(self._require(schedule_id), detail=True)

    def delete(self, schedule_id: str):
        self._require(schedule_id)
        deadline = time.monotonic() + 4
        while True:
            # Check and delete in one step, otherwise a run started in between
            # would lose its row and could no longer be stopped. The lock is
            # released while waiting because the worker needs it to finish.
            with self.lock:
                runtime = self.runtimes.get(schedule_id)
                if runtime is None or runtime.finished:
                    self.store.delete(schedule_id)
                    self.runtimes.pop(schedule_id, None)
                    return
                runtime.stopping = True
                runtime.stop_event.set()
            if time.monotonic() >= deadline:
                raise ScheduleError(409, '任务正在停止，请稍后再删除')
            time.sleep(0.05)

    # -- validation --------------------------------------------------------

    def _require(self, schedule_id: str) -> dict:
        row = self.store.get(schedule_id)
        if row is None:
            raise ScheduleError(404, '定时任务不存在')
        return row

    def _normalize(self, data: ScheduleCreate) -> dict:
        if not self.control.available:
            raise ScheduleError(503, '控制功能未开启，无法创建定时任务')
        brand = canonical_brand(data.brand)
        capabilities = capabilities_for(brand, data.model)
        if not capabilities or not capabilities['supported']:
            raise ScheduleError(409, '该品牌或型号暂不支持控制')
        if data.mode == 'single' and len(data.robot_ids) != 1:
            raise ScheduleError(422, '单机任务只能选择一台机器人')
        if data.mode == 'group' and not group_supported(brand):
            raise ScheduleError(409, '该品牌暂不支持群控定时任务')

        for robot_id in data.robot_ids:
            try:
                robot = self.robots.get(robot_id)
            except RobotNotFound as exc:
                raise ScheduleError(404, f'设备不存在：{robot_id}') from exc
            if canonical_brand(robot['brand']) != brand:
                raise ScheduleError(409, f"{robot['name']} 不属于所选品牌")
            if model_key(robot['model']) != model_key(data.model):
                raise ScheduleError(409, f"{robot['name']} 型号与任务不一致")
            if robot['source'] != 'real':
                raise ScheduleError(409, f"{robot['name']} 是演示设备，不支持定时任务")
            if not capabilities_for(robot['brand'], robot['model']):
                raise ScheduleError(409, f"{robot['name']} 暂不支持控制")

        states = set(capabilities['states'])
        actions = {item['id'] for item in capabilities.get('actions', [])}
        for step in data.steps:
            if step.type == 'state' and step.state not in states:
                raise ScheduleError(409, f'不支持的状态：{step.state}')
            if step.type == 'action' and step.action_id not in actions:
                raise ScheduleError(409, f'不支持的动作：{step.action_id}')

        return {
            'name': data.name,
            'mode': data.mode,
            'brand': brand,
            'model': data.model,
            'robot_ids': _dump(data.robot_ids),
            'steps': _dump([step.model_dump() for step in data.steps]),
            # Kept for the existing SQLite schema; the switch, not a clock,
            # decides when a task runs.
            'start_at': now(),
            'repeat_count': int(data.repeat_count),
            'loop_delay_seconds': float(data.loop_delay_seconds),
            'enabled': 1 if data.enabled else 0,
            'operator': data.operator,
        }

    # -- execution ---------------------------------------------------------

    def _launch(self, schedule_id: str) -> ScheduleRuntime | None:
        with self.lock:
            existing = self.runtimes.get(schedule_id)
            if existing is not None:
                # Running, or finished and not explicitly started again.
                return existing
            # Read the switch under the lock: a caller's row may predate a stop.
            current = self.store.get(schedule_id)
            if current is None or not current['enabled']:
                return None
            runtime = ScheduleRuntime(
                schedule_id=schedule_id,
                started_at=self.clock(),
                total_cycles=int(current['repeat_count']),
            )
            thread = threading.Thread(
                target=self._execute, args=(current, runtime),
                name=f'wondermeet-schedule-{schedule_id}', daemon=True,
            )
            runtime.thread = thread
            self.runtimes[schedule_id] = runtime
            self._log(runtime, 'info', '任务开始')
            thread.start()
            return runtime

    def _execute(self, row: dict, runtime: ScheduleRuntime):
        status = 'done'
        message = '全部轮次执行完成'
        session_id = None
        robot_ids = list(row['robot_ids'])
        capabilities = capabilities_for(row['brand'], row['model']) or {}
        try:
            if row['mode'] == 'single':
                session = self.control.takeover(
                    robot_ids[0], operator=f"定时任务·{row['name']}"
                )
                session_id = session['session_id']
                self._log(runtime, 'info', '已取得单机接管会话')
            else:
                self._log(runtime, 'info', f'群控任务，共 {len(robot_ids)} 台机器人')

            repeat = int(row['repeat_count'])
            total = repeat if repeat > 0 else 0
            cycle = 0
            while not self._stop_requested(runtime):
                cycle += 1
                runtime.cycle = cycle
                runtime.cycle_started_at = self.clock()
                self._log(
                    runtime, 'info',
                    f'第 {cycle}/{total} 轮开始' if total else f'第 {cycle} 轮开始',
                )
                for index, step in enumerate(row['steps']):
                    if self._stop_requested(runtime):
                        raise _Stopped
                    runtime.step_index = index
                    runtime.current_step = self._step_view(step, capabilities)
                    self._log(runtime, 'info', self._step_label(step, capabilities))
                    self._run_step(row, step, runtime, session_id)
                    wait_after = float(step.get('wait_after') or 0)
                    if wait_after and not self._sleep(
                        runtime, wait_after, session_id, robot_ids[0]
                    ):
                        raise _Stopped
                if total and cycle >= total:
                    break
                delay = float(row['loop_delay_seconds'] or 0)
                if delay and not self._sleep(runtime, delay, session_id, robot_ids[0]):
                    raise _Stopped
            if self._stop_requested(runtime):
                raise _Stopped
        except _Stopped:
            status = 'stopped'
            message = '任务已停止'
        except ControlError as exc:
            status = 'failed'
            message = exc.detail
        except Exception as exc:  # never let a worker die silently
            logger.exception('Scheduled task %s failed unexpectedly', row['id'])
            status = 'failed'
            message = f'执行异常：{exc}'
        finally:
            self._cleanup(row, robot_ids, session_id, runtime)
            self._finish(runtime, status, message)

    def _run_step(self, row: dict, step: dict, runtime: ScheduleRuntime,
                  session_id: str | None):
        kind = step.get('type')
        if kind == 'wait':
            if not self._sleep(
                runtime, float(step['seconds']), session_id, row['robot_ids'][0]
            ):
                raise _Stopped
            return
        if kind == 'state':
            command = {'type': 'state', 'state': step['state']}
        elif kind == 'action':
            command = {'type': 'action', 'action_id': step['action_id']}
        else:
            raise ScheduleError(422, '未知的步骤类型')

        if session_id is not None:
            params = {
                'session_id': session_id,
                'action': kind,
            }
            if kind == 'state':
                params['state'] = step['state']
            else:
                params['action_id'] = step['action_id']
            self.control.command(row['robot_ids'][0], CommandRequest(**params))
            runtime.commanded = True
            return

        result = self.control.group_command(GroupCommandRequest(
            brand=row['brand'],
            model=row['model'],
            robot_ids=row['robot_ids'],
            operator=f"定时任务·{row['name']}"[:32],
            command=command,
        ))
        if result['accepted']:
            runtime.commanded = True
        if result['rejected']:
            reasons = '；'.join(
                f"{item['robot_id']}：{item['reason']}" for item in result['rejected']
            )
            raise ControlError(502, f'部分机器人下发失败：{reasons}')

    def _cleanup(self, row: dict, robot_ids: list[str], session_id: str | None,
                 runtime: ScheduleRuntime):
        can_move = bool(capabilities_for(row['brand'], row['model']).get('move'))
        if session_id is not None:
            try:
                self.control.release(robot_ids[0], session_id)
                return
            except Exception as exc:
                detail = getattr(exc, 'detail', str(exc))
                self._log(runtime, 'warning', f'释放接管失败：{detail}')
                if not can_move:
                    self._log(runtime, 'warning', '该机型不执行松手/结束自动阻尼，请人工确认姿态')
                    return
                try:
                    self.control.stop(robot_ids[0])
                except Exception as stop_exc:
                    logger.warning(
                        'Schedule %s could not stop %s: %s',
                        row['id'], robot_ids[0],
                        getattr(stop_exc, 'detail', stop_exc),
                    )
                return
        if not runtime.commanded:
            # Never publish a stop for a task that failed before it controlled
            # anything: another operator may still hold the robot.
            return
        if not can_move:
            # PM01 has no move capability: state commands are postures, not
            # velocity commands. A schedule ending must not silently damp a
            # standing robot; only an explicit stop may switch it to passive.
            return
        for robot_id in robot_ids:
            try:
                self.control.stop(robot_id)
            except Exception as exc:
                logger.warning(
                    'Schedule %s could not stop %s: %s',
                    row['id'], robot_id, getattr(exc, 'detail', exc),
                )

    def _finish(self, runtime: ScheduleRuntime, status: str, message: str):
        # Turn the switch off before reporting the run as finished. Nobody may
        # see "enabled and not running" for a run that has just completed.
        persisted = False
        try:
            self._persist_result(runtime, status, message)
            persisted = True
        except Exception:
            logger.exception('Failed to persist schedule %s result', runtime.schedule_id)
        with self.lock:
            self._log(
                runtime,
                'success' if status == 'done' else 'error' if status == 'failed' else 'info',
                message,
            )
            runtime.status = status
            runtime.finished_at = self.clock()
            runtime.stopping = False
            runtime.error = message if status == 'failed' else None
            runtime.message = message
            runtime.persisted = persisted
            runtime.finished = True

    def _persist_result(self, runtime: ScheduleRuntime, status: str, message: str):
        self.store.mark_run(
            runtime.schedule_id,
            last_run_at=_iso(runtime.started_at),
            last_status=status,
            last_message=message[:300],
            enabled=False,
        )

    def _retry_persist(self):
        """Retry failed results, so a restart does not find the switch still on."""
        with self.lock:
            for runtime in self.runtimes.values():
                if not runtime.finished or runtime.persisted:
                    continue
                try:
                    self._persist_result(runtime, runtime.status, runtime.message or '')
                    runtime.persisted = True
                except Exception:  # already logged with a traceback by _finish
                    logger.debug('Schedule %s result still not persisted',
                                 runtime.schedule_id)

    def _sleep(self, runtime: ScheduleRuntime, seconds: float,
               session_id: str | None, robot_id: str | None = None) -> bool:
        if seconds <= 0:
            return True
        deadline = time.monotonic() + seconds
        lease = max(1.0, min(5.0, self.control.lease_seconds / 3))
        heartbeat_at = time.monotonic() + lease
        while True:
            if self._stop_requested(runtime):
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            if runtime.stop_event.wait(min(remaining, STEP_POLL)):
                return False
            if session_id is not None and robot_id is not None and time.monotonic() >= heartbeat_at:
                self.control.heartbeat(robot_id, session_id)
                heartbeat_at = time.monotonic() + lease

    def _stop_requested(self, runtime: ScheduleRuntime) -> bool:
        return self._stop.is_set() or runtime.stop_event.is_set()

    # -- presentation ------------------------------------------------------

    def _view(self, row: dict, *, detail: bool = False) -> dict:
        capabilities = capabilities_for(row['brand'], row['model']) or {}
        steps = [self._step_view(step, capabilities) for step in row['steps']]
        robots = []
        for robot_id in row['robot_ids']:
            try:
                robot = self.robots.get(robot_id)
            except RobotNotFound:
                robots.append({
                    'id': robot_id, 'name': '设备已删除', 'number': robot_id,
                    'zone': None, 'model': row['model'], 'online': False,
                })
            else:
                rendered = self.view(robot)
                robots.append({
                    'id': robot['id'],
                    'name': robot['name'],
                    'number': robot['number'],
                    'zone': robot['zone'],
                    'model': robot['model'],
                    'online': rendered.get('connection_status') == 'online',
                })

        with self.lock:
            runtime = self.runtimes.get(row['id'])
            # One consistent snapshot; the worker may finish while we render.
            finished = runtime is not None and runtime.finished
            if runtime is not None:
                status = 'stopping' if runtime.stopping and not finished else runtime.status
            elif not row['enabled']:
                status = row['last_status'] or 'disabled'
            else:
                # Switched on but waiting for the scheduler/control channel.
                status = 'pending'
        estimated_cycle = self._estimate_cycle(row['steps'], row['loop_delay_seconds'])

        payload = {
            'id': row['id'],
            'name': row['name'],
            'mode': row['mode'],
            'brand': row['brand'],
            'model': row['model'],
            'robot_ids': list(row['robot_ids']),
            'robots': robots,
            'steps': steps,
            'repeat_count': int(row['repeat_count']),
            'loop_delay_seconds': float(row['loop_delay_seconds']),
            'enabled': bool(row['enabled']),
            'operator': row['operator'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'status': status,
            'last_run_at': row['last_run_at'],
            'last_status': row['last_status'],
            'last_message': row['last_message'],
            'estimated_cycle_seconds': estimated_cycle,
            'runtime': None,
            'logs': [],
        }
        if finished:
            payload['enabled'] = False
            payload['last_status'] = runtime.status
            payload['last_message'] = runtime.message
        if runtime is not None:
            now = self.clock()
            cycle_started = runtime.cycle_started_at
            cycle_elapsed = max(0.0, now - cycle_started) if cycle_started else 0.0
            payload['runtime'] = {
                'status': status,
                'cycle': runtime.cycle,
                'step_index': runtime.step_index,
                'step_count': len(steps),
                'current_step': runtime.current_step,
                'started_at': _iso(runtime.started_at),
                'finished_at': _iso(runtime.finished_at) if runtime.finished_at else None,
                'stopping': runtime.stopping,
                'error': runtime.error,
                'total_cycles': int(row['repeat_count']),
                'infinite': int(row['repeat_count']) == 0,
                'cycle_seconds': round(estimated_cycle, 3),
                'cycle_started_at': _iso(cycle_started) if cycle_started else None,
                'cycle_elapsed_seconds': round(cycle_elapsed, 1),
                'cycle_remaining_seconds': round(max(0.0, estimated_cycle - cycle_elapsed), 1),
                'total_elapsed_seconds': round(max(0.0, now - runtime.started_at), 1),
            }
        if detail and runtime is not None:
            payload['logs'] = [dict(entry) for entry in runtime.logs]
        return payload

    def _step_view(self, step: dict, capabilities: dict | None = None) -> dict:
        capabilities = capabilities or {}
        kind = step.get('type')
        if kind == 'wait':
            return {
                'type': 'wait',
                'seconds': float(step['seconds']),
                'label': f"等待 {_human_seconds(float(step['seconds']))}",
            }
        if kind == 'state':
            return {
                'type': 'state',
                'state': step['state'],
                'wait_after': float(step.get('wait_after') or 0),
                'label': dict(capabilities.get('state_labels', {})).get(
                    step['state'], step['state']
                ),
            }
        action = next(
            (item for item in capabilities.get('actions', [])
             if item['id'] == step['action_id']),
            {},
        )
        return {
            'type': 'action',
            'action_id': step['action_id'],
            'wait_after': float(step.get('wait_after') or 0),
            'label': action.get('label') or step['action_id'],
            'mode': action.get('mode'),
            'group': action.get('group'),
        }

    def _step_label(self, step: dict, capabilities: dict) -> str:
        return self._step_view(step, capabilities)['label']

    @staticmethod
    def _estimate_cycle(steps: list[dict], loop_delay: float) -> float:
        total = float(loop_delay or 0)
        for step in steps:
            if step.get('type') == 'wait':
                total += float(step['seconds'])
            else:
                total += float(step.get('wait_after') or 0)
        return total

    def _log(self, runtime: ScheduleRuntime, level: str, message: str):
        runtime.logs.append({
            'at': _iso(self.clock()),
            'level': level,
            'message': message,
            'cycle': runtime.cycle,
            'step': runtime.step_index,
        })


# The capability maps are immutable per brand+model, but the helper methods above
# need the current row's capabilities. Keep the active map on the runtime path
# with a small thread-local-free approach: schedule execution is serialized per
# task, and views pass the map through `_step_view` where it matters.
def _dump(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _human_seconds(seconds: float) -> str:
    if seconds >= 60:
        minutes = int(seconds // 60)
        rest = seconds - minutes * 60
        return f'{minutes} 分钟' if not rest else f'{minutes} 分 {rest:g} 秒'
    return f'{seconds:g} 秒'
