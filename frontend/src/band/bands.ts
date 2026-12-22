// 各乐队的设备地址、曲目和发送方式。两支乐队共用同一种 USB 无线模块和同一套演出流程，
// 差异只写在这里；地址和发送方式来自各自的原控制页，改动前先和现场设备核对。
import {AGIBOT_SONGS} from './agibot-songs'
import {BAND_SONGS} from './songs'
import type {BandSong} from './songs'

type BandId='unitree'|'agibot'
export type BandProfile={
  name:string
  songs:readonly BandSong[]
  drum:string
  piano:string
  guitar:string
  guitarRobot:string
  singer:string
  finishAddresses:readonly string[] // 结束演出时逐个停止的地址
  broadcastStop:boolean // true：停止时发广播 FFFF；false：按 finishAddresses 逐个停止
  seatSong?:string // 准备时先让架子鼓执行的坐姿曲目
  steadyEntry:boolean // true：进奏按绝对时间轴对齐；false：沿用逐步等待的节拍（见 show.ts）
  prepareNote:string
  flowKey:string
  durationKey:string
}

const UNITREE:BandProfile={
  name:'宇树乐队',songs:BAND_SONGS,
  drum:'0001',piano:'0002',guitar:'0003',guitarRobot:'0004',singer:'0005',
  finishAddresses:['0001','0002','0003','0004','0005','0006'],
  broadcastStop:true,steadyEntry:false,
  prepareNote:'继续后将执行准备动作。',
  flowKey:'wm-band-flow',durationKey:'wm-band-durations',
}
// 智元灵犀乐队不用广播，也没有 0006。
const AGIBOT:BandProfile={
  name:'智元乐队',songs:AGIBOT_SONGS,
  drum:'0011',piano:'0022',guitar:'0003',guitarRobot:'0044',singer:'0055',
  finishAddresses:['0011','0022','0003','0044','0055'],
  broadcastStop:false,seatSong:'000',steadyEntry:true,
  prepareNote:'继续后架子鼓先执行 000 标准坐姿，再让吉他机器人和钢琴准备。',
  flowKey:'wm-band-agibot-flow',durationKey:'wm-band-agibot-durations',
}
const BANDS={unitree:UNITREE,agibot:AGIBOT}
// 页面只控制这一支乐队，没有切换入口；给宇树乐队的电脑构建时改成 'unitree'。
const ACTIVE_BAND:BandId='agibot'
export const BAND:BandProfile=BANDS[ACTIVE_BAND]
