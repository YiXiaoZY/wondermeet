"""乐队演出流程：连接 → 准备 → 演奏 / 停止 → 结束。

流程在后端线程里执行，手机锁屏、断网或关掉网页都不会打断演出和自动停止。
无线模块只发不收，所有状态只代表「指令已发出」，不代表设备已经执行。
"""

import json
import logging
import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from .link import LinkError, LinkLost
from .profiles import PROFILES, BandProfile
from .songs import DEFAULT_SONG_SECONDS, SINGER_FALLBACK, SINGER_LOAD_MS


logger = logging.getLogger(__name__)

BROADCAST = 'FFFF'
# 以下间隔（毫秒）来自现场实测：跨地址少于 300 ms、吉他机器人重发少于 150 ms 时 WSN-31 会丢包。
CROSS_ADDRESS_GAP = 300
SEND_COUNT = 3
SEND_GAP = 60
GUITAR_ROBOT_GAP = 150
STEP_DELAY = 1000
# 播放列表：歌曲放完后等 1 秒发停止，停止后再等 5 秒播下一首。
SONG_END_DELAY = 1000
NEXT_SONG_DELAY = 5000
WATCH_INTERVAL = 200
# 时长必须长过进奏阶段：进奏点之后还要约 2 秒才发完全部指令。
MIN_SONG_SECONDS = 15
MAX_SONG_SECONDS = 3600
ENTRY_MARGIN_SECONDS = 5
LINK_CHECK_SECONDS = 1
LOG_LIMIT = 300
QUEUE_LIMIT = 200

FLOW_LABELS = {
    'disconnected': '未连接', 'idle': '未准备', 'preparing': '准备中', 'prepare_failed': '准备失败，请重试',
    'ready': '准备就绪', 'playing': '演奏中', 'stopping': '停止中', 'stop_failed': '需要停止',
    'finishing': '结束处理中', 'finish_failed': '结束失败，请重试', 'finished': '已结束',
}
RESTING_FLOWS = ('idle', 'prepare_failed', 'ready', 'stop_failed', 'finish_failed', 'finished')
ALLOWED = {
    'connect': ('disconnected',),
    'disconnect': ('idle', 'prepare_failed', 'finish_failed', 'finished'),
    'prepare': ('idle', 'prepare_failed', 'finished'),
    'play': ('ready',),
    'stop': ('playing', 'stop_failed'),
    'finish': ('ready', 'finish_failed'),
    'restore': RESTING_FLOWS,
    'select': ('disconnected', 'idle', 'ready', 'finished', 'prepare_failed'),
    'switch': ('disconnected', 'idle', 'prepare_failed', 'ready', 'finish_failed', 'finished'),
}
# 断线或重启后要恢复到的状态：演奏中断开就必须先停止，准备中断开就要重新准备。
RECOVERY = {'preparing': 'prepare_failed', 'playing': 'stop_failed', 'stopping': 'stop_failed',
            'finishing': 'finish_failed'}


class BandError(Exception):
    def __init__(self, detail: str, status_code: int = 409):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class Cancelled(Exception):
    """流程被停止、断线等更新的操作取代。"""


class Run:
    def __init__(self):
        self.cancelled = threading.Event()


class BandService:
    def __init__(self, profile: BandProfile, link, data_dir: Path, enabled: bool = True):
        self.data_dir = Path(data_dir)
        self.link = link
        self.enabled = enabled
        self._lock = threading.RLock()  # 保护状态；等待和发送时不持有
        self._io = threading.Lock()  # 保证停止之后不会再漏发旧流程的包
        self._run = Run()
        self._closing = threading.Event()
        self.flow = 'disconnected'
        self.linking = False
        self.baud = 9600
        self.error = ''
        self.started_at = 0.0
        self.next_at = 0.0
        self._use(profile)
        self.log: list[dict] = []
        # 从时间戳开始编号，后端重启后网页仍能接上新日志。
        self._ids = int(time.time() * 1000)

    # ------------------------------------------------------------ 时钟 ----
    # 测试里用虚拟时钟替换以下三个方法。
    def _now(self) -> float:
        return time.perf_counter()

    def _wait(self, run: Run, ms: float):
        if run.cancelled.wait(max(0.0, ms) / 1000):
            raise Cancelled

    def _spawn(self, work):
        threading.Thread(target=work, name='band-flow', daemon=True).start()

    # ------------------------------------------------------------ 存储 ----
    def _use(self, profile: BandProfile):
        self.profile = profile
        self.path = self.data_dir / f'band-{profile.id}.json'
        self.songs = {song.id: song for song in profile.songs}
        self.song_id = profile.songs[0].id
        self.recovery = 'idle'
        self.queue: list[dict] = []
        self.durations: dict[str, int] = {}

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    def initialize(self):
        chosen = self._read(self.data_dir / 'band.json').get('active')
        if isinstance(chosen, str) and chosen in PROFILES:
            self._use(PROFILES[chosen])
        self._load()

    def _load(self):
        saved = self._read(self.path)
        if saved.get('recovery') in RESTING_FLOWS:
            self.recovery = saved['recovery']
        # 已连接时沿用当前波特率，切换乐队不重开串口。
        if (self.flow == 'disconnected' and isinstance(saved.get('baud'), int)
                and 1200 <= saved['baud'] <= 115200):
            self.baud = saved['baud']
        durations = saved.get('durations')
        if isinstance(durations, dict):
            self.durations = {
                key: value for key, value in durations.items()
                if key in self.songs and isinstance(value, int)
                and self._min_seconds(key) <= value <= MAX_SONG_SECONDS
            }

    def _save(self):
        self._write(self.path, {'recovery': self.recovery, 'baud': self.baud,
                                'durations': self.durations})

    @staticmethod
    def _write(path: Path, body: dict):
        temporary = path.with_suffix('.tmp')
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(body), encoding='utf-8')
            os.replace(temporary, path)
        except OSError as exc:
            logger.warning('Band state could not be saved (%s)', type(exc).__name__)

    def shutdown(self):
        """后端退出：不发任何指令，只记下需要恢复的状态并释放串口。"""
        self._closing.set()
        with self._lock:
            if self.flow != 'disconnected':
                self._mark_disconnected('系统服务已停止')

    # ------------------------------------------------------------ 状态 ----
    def _write_log(self, text: str, bad: bool = False):
        with self._lock:
            self._ids += 1
            self.log.append({'id': self._ids, 'time': datetime.now().strftime('%H:%M:%S'),
                             'text': text, 'bad': bad})
            del self.log[:-LOG_LIMIT]

    def _fail(self, error):
        self.error = str(error)
        self._write_log(f'错误：{self.error}', True)

    def _new_run(self) -> Run:
        """任何新操作都会让之前的流程和下一首倒计时失效。"""
        self._run.cancelled.set()
        self.next_at = 0.0
        self._run = Run()
        return self._run

    def _set_flow(self, flow: str):
        self.flow = flow
        self.recovery = RECOVERY.get(flow, flow)
        self._save()

    def _move(self, flow: str):
        self._set_flow(flow)
        self._write_log(f'流程状态：{FLOW_LABELS[flow]}')

    def _can(self, action: str) -> bool:
        if action == 'stop' and self.next_at:
            return True
        # 上一支乐队可能还在演奏或等着自动播放时，不能切走。
        if action == 'switch' and (self.next_at or self.recovery == 'stop_failed'):
            return False
        return not self.linking and self.flow in ALLOWED[action]

    def _require(self, action: str):
        if not self._can(action):
            if self.linking:
                raise BandError('正在连接设备，请稍候')
            raise BandError(f'当前状态是「{FLOW_LABELS[self.flow]}」，不能执行这个操作')

    def _song(self, song_id: str | None):
        song = self.songs.get(song_id or '')
        if song is None:
            raise BandError('没有这首歌', 404)
        return song

    def _min_seconds(self, song_id: str) -> int:
        return max(MIN_SONG_SECONDS,
                   math.ceil(self.songs[song_id].delay / 1000) + ENTRY_MARGIN_SECONDS)

    def _duration(self, song_id: str) -> int:
        return (self.durations.get(song_id) or self.songs[song_id].duration
                or DEFAULT_SONG_SECONDS)

    def catalog(self, band: str | None = None) -> dict:
        profile = self._profile(band) if band else self.profile
        return {
            'id': profile.id, 'name': profile.name, 'prepare_note': profile.prepare_note,
            'bands': [{'id': item.id, 'name': item.name} for item in PROFILES.values()],
            'songs': [
                {'id': song.id, 'name': song.name, 'bpm': song.bpm, 'delay': song.delay,
                 'drum_only': song.drum_only, 'duration': song.duration or DEFAULT_SONG_SECONDS}
                for song in profile.songs
            ],
        }

    def status(self, after: int = 0) -> dict:
        with self._lock:
            now = self._now()
            return {
                'band': self.profile.id, 'enabled': self.enabled, 'flow': self.flow, 'recovery': self.recovery,
                'connected': self.flow != 'disconnected', 'linking': self.linking,
                'port': self.link.port if self.flow != 'disconnected' else '', 'baud': self.baud,
                'song_id': self.song_id, 'error': self.error,
                'elapsed': max(0.0, now - self.started_at) if self.flow == 'playing' else 0,
                'next_in': max(0.0, self.next_at - now) if self.next_at else None,
                'queue': [dict(item) for item in self.queue], 'durations': dict(self.durations),
                'can': [action for action in ALLOWED if self._can(action)],
                'log': [row for row in self.log if row['id'] > after],
            }

    # -------------------------------------------------------- 切换乐队 ----
    @staticmethod
    def _profile(band: str | None) -> BandProfile:
        if band not in PROFILES:
            raise BandError('没有这支乐队', 404)
        return PROFILES[band]

    def require_band(self, band: str | None):
        if band != self.profile.id:
            raise BandError(f'系统当前控制的是{self.profile.name}，这个操作没有执行，请确认页面后重试')

    def switch(self, band: str | None):
        """只换控制对象，不向任何设备发指令，也不断开 USB；两队各自记住自己的流程状态。"""
        with self._lock:
            profile = self._profile(band)
            if profile is self.profile:
                return
            if self.next_at:
                raise BandError('正在等待播放下一首，请先取消再切换乐队')
            if self.flow == 'disconnected' and self.recovery == 'stop_failed':
                raise BandError(f'{self.profile.name}上次演奏没有停止，请重新连接并停止后再切换')
            self._require('switch')
            self._new_run()
            self._save()
            self.error = ''
            self._use(profile)
            self._load()
            if self.flow != 'disconnected':
                self.flow = self.recovery
            self._write(self.data_dir / 'band.json', {'active': profile.id})
            self._write_log(f'已切换到{profile.name}（未发送设备指令），流程状态：{FLOW_LABELS[self.recovery]}')

    # ------------------------------------------------------------ 发送 ----
    def _send(self, run: Run, address: str, command: str):
        with self._io:
            if run.cancelled.is_set():
                raise Cancelled
            self.link.write(address, f'{command}\n')

    def _send_repeated(self, run: Run, address: str, command: str, gap: int = SEND_GAP):
        for attempt in range(SEND_COUNT):
            if attempt:
                self._wait(run, gap)
            self._send(run, address, command)

    def _stop_each(self, run: Run):
        for index, address in enumerate(self.profile.finish_addresses):
            if index:
                self._wait(run, CROSS_ADDRESS_GAP)
            self._send_repeated(run, address, 'stop', GUITAR_ROBOT_GAP)
            self._write_log(f'设备 {address}：停止演奏')

    def _start(self, start: str, done: str | None, failed: str | None, job, after=None):
        """开始一段流程；被取代后，旧流程的结果和错误都不再生效。调用时已持有状态锁。"""
        self.error = ''
        run = self._new_run()
        self._move(start)

        def work():
            try:
                job(run)
            except Cancelled:
                return
            except LinkLost as exc:
                self._lost(run, str(exc))
                return
            except Exception as exc:
                if not isinstance(exc, LinkError):
                    logger.exception('Band flow %s failed', start)
                with self._lock:
                    if not run.cancelled.is_set():
                        self._fail(exc)
                        if failed:
                            self._move(failed)
                return
            with self._lock:
                if run.cancelled.is_set():
                    return
                if done:
                    self._move(done)
                if after:
                    after()

        self._spawn(work)

    # ------------------------------------------------------------ 连接 ----
    def connect(self, baud: int | None = None):
        with self._lock:
            if not self.enabled:
                raise BandError('控制功能已在 .env 中关闭')
            self._require('connect')
            self.error = ''
            self.linking = True
            if baud is not None:
                self.baud = baud
        try:
            self.link.open(self.baud)
        except Exception as exc:
            with self._lock:
                self.linking = False
                self._fail(exc)
            if not isinstance(exc, LinkError):
                logger.exception('Band link could not be opened')
            return
        with self._lock:
            self.linking = False
            if self._closing.is_set():
                self.link.close()
                return
            self._write_log(f'{self.profile.name}：{self.link.port} 已连接，{self.baud} 8N1')
            self._new_run()
            self._move(self.recovery)
        threading.Thread(target=self._watch_link, name='band-link', daemon=True).start()

    def _watch_link(self):
        while not self._closing.wait(LINK_CHECK_SECONDS):
            if self.flow == 'disconnected':
                return
            with self._io:
                alive = self.link.alive()
            if not alive:
                self._lost(None, 'USB 无线模块意外断开')
                return

    def _lost(self, run: Run | None, reason: str):
        with self._lock:
            if self.flow == 'disconnected' or (run is not None and run.cancelled.is_set()):
                return
            self._mark_disconnected(reason)
            self.error = f'{reason}，请重新连接并确认机器人状态'

    def _mark_disconnected(self, reason: str):
        self._new_run()
        self.recovery = RECOVERY.get(self.flow, self.flow)
        self.flow = 'disconnected'
        self._save()
        self._write_log(reason)
        with self._io:
            self.link.close()

    def disconnect(self):
        with self._lock:
            self._require('disconnect')
            self.error = ''
            self._mark_disconnected('通信连接已断开')

    def restore(self, flow: str | None):
        """只改流程状态，不向任何设备发指令。"""
        with self._lock:
            self._require('restore')
            if flow not in RESTING_FLOWS:
                raise BandError('不能改成这个状态', 422)
            self._new_run()
            self._set_flow(flow)
            self._write_log(f'手动校正流程状态：{FLOW_LABELS[flow]}（未发送设备指令）')

    # ------------------------------------------------------------ 演出 ----
    def prepare(self):
        with self._lock:
            self._require('prepare')
            self._start('preparing', 'ready', 'prepare_failed', self._prepare_job)

    def _prepare_job(self, run: Run):
        band = self.profile
        if band.seat_song:
            self._send(run, band.drum, band.seat_song)
            self._write_log(f'架子鼓：{band.seat_song} {self.songs[band.seat_song].name}')
            self._wait(run, CROSS_ADDRESS_GAP)
        self._send(run, band.guitar_robot, 'ARMS_OFF')
        self._write_log('吉他机器人：ARMS_OFF')
        self._wait(run, STEP_DELAY)
        self._send(run, band.piano, 'PREPARE')
        self._write_log('钢琴机器人：PREPARE')

    def select(self, song_id: str | None):
        with self._lock:
            song = self._song(song_id)
            self._require('select')
            self.song_id = song.id

    def play(self, song_id: str | None = None):
        with self._lock:
            song = self._song(song_id or self.song_id)
            self._require('play')
            self.song_id = song.id
            self.started_at = self._now()
            # 演奏没有完成回执，只能按歌曲时长判断放完。
            # 发送出错时也停在「演奏中」等待人工停止，不会自动切歌。
            self._start('playing', None, None, lambda run: self._play_job(run, song),
                        after=lambda: self.stop(play_next=True))

    def _play_job(self, run: Run, song):
        band = self.profile
        # 鼓在 T=0 发送，其余设备至少晚一个跨地址间隔，否则会丢包。
        entry_at = max(song.delay, CROSS_ADDRESS_GAP)
        singer_song = song.singer_song or song.id
        singer_lead = SINGER_LOAD_MS.get(singer_song, SINGER_LOAD_MS[SINGER_FALLBACK])
        singer_at = max(entry_at - singer_lead, CROSS_ADDRESS_GAP)
        origin = self._now()

        def until(at):
            return at - (self._now() - origin) * 1000

        self._send(run, band.drum, song.id)
        self._write_log(f'架子鼓：歌曲 {song.id}（'
                        + ('只发架子鼓' if song.drum_only else f'其余设备 {entry_at / 1000:.1f} 秒进') + '）')
        if not song.drum_only:
            # steady_entry 扣掉之前各步的发送耗时，让钢琴准点进奏。
            # 宇树各曲 delay 则沿用原控制页「逐步等待 + 每步后静默 300 ms」的节拍，
            # 改成绝对时间轴会让钢琴和吉他整体提前约 0.3 秒，需要重新校准曲目表。
            self._wait(run, until(singer_at) if band.steady_entry else singer_at)
            self._send(run, band.singer, f'sing:{singer_song}')
            self._write_log(f'歌手：sing:{singer_song}（{singer_at / 1000:.1f} 秒发出，提前载入动作）')
            self._wait(run, CROSS_ADDRESS_GAP)
            self._wait(run, until(entry_at) if band.steady_entry else entry_at - singer_at)
            self._send_repeated(run, band.piano, f'BPM {float(song.bpm):g}')
            self._write_log(f'钢琴机器人：{song.bpm} BPM')
            self._wait(run, CROSS_ADDRESS_GAP)
            self._send_repeated(run, band.guitar_robot, song.bpm, GUITAR_ROBOT_GAP)
            self._write_log(f'吉他机器人：{song.bpm} BPM')
            self._wait(run, CROSS_ADDRESS_GAP if band.steady_entry else CROSS_ADDRESS_GAP * 2)
            self._send_repeated(run, band.guitar, song.bpm)
            self._write_log(f'吉他设备：{song.bpm} BPM')
        while self._now() - self.started_at < self._duration(song.id):
            self._wait(run, WATCH_INTERVAL)
        self._write_log(f'歌曲 {song.id} 已到设定时长')
        self._wait(run, SONG_END_DELAY)

    def stop(self, play_next: bool = False):
        """人工停止不会接着播，播放列表保留；play_next 为 True 时停止后自动播下一首。"""
        with self._lock:
            self._require('stop')
            self._start('stopping', 'ready', 'stop_failed', self._stop_job,
                        after=self._queue_next if play_next else None)

    def _stop_job(self, run: Run):
        if self.profile.broadcast_stop:
            self._send_repeated(run, BROADCAST, 'stop')
            self._write_log('所有设备：停止演奏')
        else:
            self._stop_each(run)

    def _queue_next(self):
        if not self.queue:
            return
        run = self._new_run()
        self.next_at = self._now() + NEXT_SONG_DELAY / 1000
        self._write_log(f'{NEXT_SONG_DELAY // 1000} 秒后播放下一首')

        def work():
            try:
                self._wait(run, NEXT_SONG_DELAY)
            except Cancelled:
                return
            with self._lock:
                if run.cancelled.is_set():
                    return
                self.next_at = 0.0
                if self.queue and self.flow == 'ready':
                    self.play(self.queue.pop(0)['song_id'])

        self._spawn(work)

    def finish(self):
        with self._lock:
            self._require('finish')
            self._start('finishing', 'finished', 'finish_failed', self._finish_job)

    def _finish_job(self, run: Run):
        self._stop_each(run)
        self._wait(run, STEP_DELAY)
        self._send(run, self.profile.piano, 'RETURN')
        self._write_log('钢琴机器人：RETURN')
        self._wait(run, STEP_DELAY)
        self._send(run, self.profile.guitar_robot, 'ARMS_ON')
        self._write_log('吉他机器人：ARMS_ON')

    # -------------------------------------------------- 时长与播放列表 ----
    def set_duration(self, song_id: str | None, seconds: int | None):
        """seconds 为 None 时恢复默认。"""
        with self._lock:
            song = self._song(song_id)
            target = seconds if seconds is not None else song.duration or DEFAULT_SONG_SECONDS
            low = self._min_seconds(song.id)
            if not low <= target <= MAX_SONG_SECONDS:
                raise BandError(f'这首歌的时长应在 {low} 秒到 60 分钟之间', 422)
            if (self.flow == 'playing' and self.song_id == song.id
                    and target < self._now() - self.started_at - 1):
                raise BandError('当前已经播放超过这个时长')
            if seconds is None:
                self.durations.pop(song.id, None)
            else:
                self.durations[song.id] = seconds
            self._save()

    def song_ended(self):
        """操作员确认歌曲刚放完：记下时长，随后由演奏流程自动停止并接着播放列表。"""
        with self._lock:
            if self.flow != 'playing':
                raise BandError('当前没有在演奏')
            self.set_duration(self.song_id, round(self._now() - self.started_at))

    def enqueue(self, song_id: str | None, first: bool):
        with self._lock:
            song = self._song(song_id)
            if len(self.queue) >= QUEUE_LIMIT:
                raise BandError('播放列表已满')
            self._ids += 1
            item = {'key': self._ids, 'song_id': song.id}
            if first:
                self.queue.insert(0, item)
            else:
                self.queue.append(item)
            self._write_log(f'播放列表：{song.id} {"下一首播放" if first else "加到末尾"}')

    def dequeue(self, key: int | None):
        """key 为 None 时清空。"""
        with self._lock:
            self.queue = [item for item in self.queue if key is not None and item['key'] != key]
            if not self.queue:
                self.cancel_next()

    def cancel_next(self):
        with self._lock:
            if self.next_at:
                self._new_run()
                self._write_log('已取消自动播放下一首')
