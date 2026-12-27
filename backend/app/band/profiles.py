"""各乐队的设备地址、曲目和发送方式。

两支乐队共用同一种 USB 无线模块和同一套演出流程，差异只写在这里；
地址和发送方式来自各自的原控制页，改动前先和现场设备核对。
"""

from dataclasses import dataclass

from .songs import AGIBOT_SONGS, UNITREE_SONGS, BandSong


@dataclass(frozen=True)
class BandProfile:
    id: str
    name: str
    songs: tuple[BandSong, ...]
    drum: str
    piano: str
    guitar: str
    guitar_robot: str
    singer: str
    finish_addresses: tuple[str, ...]  # 结束演出时逐个停止的地址
    broadcast_stop: bool  # True：停止时发广播 FFFF；False：按 finish_addresses 逐个停止
    steady_entry: bool  # True：进奏按绝对时间轴对齐；False：沿用逐步等待的节拍（见 service.py）
    prepare_note: str
    seat_song: str | None = None  # 准备时先让架子鼓执行的坐姿曲目


UNITREE = BandProfile(
    id='unitree', name='宇树乐队', songs=UNITREE_SONGS,
    drum='0001', piano='0002', guitar='0003', guitar_robot='0004', singer='0005',
    finish_addresses=('0001', '0002', '0003', '0004', '0005', '0006'),
    broadcast_stop=True, steady_entry=False,
    prepare_note='继续后将执行准备动作。',
)
# 智元灵犀乐队不用广播，也没有 0006。
AGIBOT = BandProfile(
    id='agibot', name='智元乐队', songs=AGIBOT_SONGS,
    drum='0011', piano='0022', guitar='0003', guitar_robot='0044', singer='0055',
    finish_addresses=('0011', '0022', '0003', '0044', '0055'),
    broadcast_stop=False, steady_entry=True, seat_song='000',
    prepare_note='继续后架子鼓先执行 000 标准坐姿，再让吉他机器人和钢琴准备。',
)
# 页面上可以切换的乐队；首次启动时控制 DEFAULT_BAND，之后记住上次的选择。
PROFILES = {profile.id: profile for profile in (UNITREE, AGIBOT)}
DEFAULT_BAND = AGIBOT
