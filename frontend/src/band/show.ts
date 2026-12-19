// 乐队演出流程：连接 → 准备 → 演奏 / 停止 → 结束。
// 状态放在模块级，切换到其他页面时串口连接和正在进行的演奏都不会中断。
// 无线模块只发不收，所有状态只代表「指令已发出」，不代表设备已经执行。
import {computed,reactive,ref} from 'vue'
import {closeLink,onLinkLost,openLink,sleep,writePacket} from './link'
import type {LinkMode} from './link'
import {BANDS} from './bands'
import type {BandId} from './bands'
import {DEFAULT_SONG_SECONDS,SINGER_FALLBACK,SINGER_LOAD_MS} from './songs'

export type RestingFlow='idle'|'prepare_failed'|'ready'|'stop_failed'|'finish_failed'|'finished'
export type BandFlow=RestingFlow|'disconnected'|'preparing'|'playing'|'stopping'|'finishing'
type BandAction='connect'|'disconnect'|'prepare'|'play'|'stop'|'finish'

const BROADCAST='FFFF'
// 以下间隔来自现场实测：跨地址少于 300 ms、吉他机器人重发少于 150 ms 时 WSN-31 会丢包。
const CROSS_ADDRESS_GAP=300
const SEND_COUNT=3
const SEND_GAP=60
const GUITAR_ROBOT_GAP=150
const STEP_DELAY=1000
// 播放列表：歌曲放完后等 1 秒发停止，停止后再等 5 秒播下一首。
const SONG_END_DELAY=1000
const NEXT_SONG_DELAY=5000
const WATCH_INTERVAL=200
// 时长必须长过进奏阶段：进奏点之后还要约 2 秒才发完全部指令。
const MIN_SONG_SECONDS=15
const ENTRY_MARGIN_SECONDS=5

const BAUD_KEY='wm-band-baud'
const BAND_KEY='wm-band-id'
export const RESTING_FLOWS:readonly RestingFlow[]=['idle','prepare_failed','ready','stop_failed','finish_failed','finished']
export const FLOW_LABELS:Record<BandFlow,string>={disconnected:'未连接',idle:'未准备',preparing:'准备中',prepare_failed:'准备失败，请重试',ready:'准备就绪',playing:'演奏中',stopping:'停止中',stop_failed:'需要停止',finishing:'结束处理中',finish_failed:'结束失败，请重试',finished:'已结束'}
const TRANSITIONS:Record<BandFlow,readonly BandFlow[]>={
  disconnected:RESTING_FLOWS,
  idle:['preparing'],
  preparing:['ready','prepare_failed'],
  prepare_failed:['preparing'],
  ready:['playing','stopping','finishing'],
  playing:['stopping'],
  stopping:['ready','stop_failed'],
  stop_failed:['stopping'],
  finishing:['finished','finish_failed'],
  finish_failed:['finishing'],
  finished:['preparing'],
}
const ALLOWED:Record<BandAction,readonly BandFlow[]>={
  connect:['disconnected'],
  disconnect:['idle','prepare_failed','finish_failed','finished'],
  prepare:['idle','prepare_failed','finished'],
  play:['ready'],
  stop:['playing','stop_failed'],
  finish:['ready','finish_failed'],
}
const isResting=(value:unknown):value is RestingFlow=>RESTING_FLOWS.includes(value as RestingFlow)

const savedBand=localStorage.getItem(BAND_KEY)
const initialProfile=BANDS.find(item=>item.id===savedBand)??BANDS[0]
function loadRecovery(key:string):RestingFlow{const saved=localStorage.getItem(key);return isResting(saved)?saved:'idle'}
const savedBaud=Number(localStorage.getItem(BAUD_KEY))
export const band=reactive({
  id:initialProfile.id as BandId,
  flow:'disconnected' as BandFlow,
  // 断线或刷新后要恢复到的状态：演奏中断开就必须先停止，准备中断开就要重新准备。
  recovery:loadRecovery(initialProfile.flowKey),
  mode:null as LinkMode|null,
  linking:false,
  baud:savedBaud>0?savedBaud:9600,
  songId:initialProfile.songs[0].id,
  error:'',
  startedAt:0, // 本首开始时间，仅在「演奏中」有效
  nextAt:0, // 自动播放下一首的时刻，0 表示没有在等待
})
export const bandProfile=computed(()=>BANDS.find(item=>item.id===band.id)??BANDS[0])
const findSong=(id:string)=>bandProfile.value.songs.find(item=>item.id===id)
export const bandLog=ref<{id:number;time:string;text:string;bad:boolean}[]>([])
export const bandQueue=ref<{key:number;songId:string}[]>([])
function loadDurations(key:string):Record<string,number>{
  try{return Object.fromEntries(Object.entries(JSON.parse(localStorage.getItem(key)||'{}')).filter((row):row is [string,number]=>typeof row[1]==='number'&&row[1]>=MIN_SONG_SECONDS))}
  catch{return {}}
}
const durations=ref(loadDurations(initialProfile.durationKey))
export const bandConnected=computed(()=>band.mode!==null)
// 这些状态下设备可能还在动，不允许退出登录，导航上也会提示。
export const bandActive=computed(()=>band.nextAt>0||['preparing','playing','stopping','stop_failed','finishing'].includes(band.flow))

let runToken=0
let logId=0
let queueKey=0

// 任何新操作都会让之前的流程和下一首倒计时失效。
function newRun(){band.nextAt=0;return ++runToken}

function log(text:string,bad=false){
  bandLog.value.push({id:++logId,time:new Date().toLocaleTimeString('zh-CN',{hour12:false}),text,bad})
  if(bandLog.value.length>300)bandLog.value.splice(0,bandLog.value.length-300)
}
function fail(error:unknown){band.error=error instanceof Error?error.message:String(error);log(`错误：${band.error}`,true)}
function recoveryFor(flow:BandFlow):RestingFlow{
  if(flow==='preparing')return 'prepare_failed'
  if(flow==='playing'||flow==='stopping')return 'stop_failed'
  if(flow==='finishing')return 'finish_failed'
  return isResting(flow)?flow:'idle'
}
function saveRecovery(flow:RestingFlow){band.recovery=flow;localStorage.setItem(bandProfile.value.flowKey,flow)}
function moveTo(next:BandFlow){
  if(!TRANSITIONS[band.flow].includes(next))throw new Error(`非法状态转换：${band.flow} → ${next}`)
  band.flow=next
  saveRecovery(recoveryFor(next))
  log(`流程状态：${FLOW_LABELS[next]}`)
}
export function canBand(action:BandAction){
  if(action==='stop'&&band.nextAt>0)return true
  return !band.linking&&(action==='connect'?!bandConnected.value:bandConnected.value)&&ALLOWED[action].includes(band.flow)
}

// 两支乐队的设备地址不同，只允许在未连接时切换；流程状态和歌曲时长各存各的。
export const canSwitchBand=computed(()=>band.flow==='disconnected'&&!band.linking)
export function switchBand(id:BandId){
  if(!canSwitchBand.value||id===band.id)return
  newRun()
  band.id=id
  const profile=bandProfile.value
  band.recovery=loadRecovery(profile.flowKey)
  band.songId=profile.songs[0].id
  band.error=''
  bandQueue.value=[]
  durations.value=loadDurations(profile.durationKey)
  localStorage.setItem(BAND_KEY,id)
  log(`已切换到${profile.name}`)
}

const send=(address:string,command:string)=>writePacket(address,`${command}\n`)
// 重发途中流程被停止时立刻放弃剩余的包，避免停止之后又补发一条节奏指令。
async function sendRepeated(current:()=>boolean,address:string,command:string,gap=SEND_GAP){
  for(let attempt=0;attempt<SEND_COUNT;attempt+=1){
    if(attempt){await sleep(gap);if(!current())throw new Error('流程已取消')}
    await send(address,command)
  }
}

// 逐个地址停止，流程中途被取代时返回 false。
async function stopEach(current:()=>boolean){
  for(const [index,address] of bandProfile.value.finishAddresses.entries()){
    if(index)await sleep(CROSS_ADDRESS_GAP)
    if(!current())return false
    await sendRepeated(current,address,'stop',GUITAR_ROBOT_GAP)
    log(`设备 ${address}：停止演奏`)
  }
  return true
}

export async function connectBand(){
  if(!canBand('connect'))return
  band.error=''
  const baud=Math.trunc(Number(band.baud))
  if(!(baud>=1200&&baud<=115200)){fail(new Error('波特率应在 1200 到 115200 之间'));return}
  band.linking=true
  try{
    band.mode=await openLink(baud,()=>log('Web Serial 连接失败，改用 WebUSB'))
    localStorage.setItem(BAUD_KEY,String(baud))
    log(`${bandProfile.value.name}：${band.mode==='webusb'?'USB':'串口'}已连接：${baud}，8N1`)
    moveTo(band.recovery)
  }catch(error){
    if((error as Error)?.name==='NotFoundError')log('未选择设备')
    else fail(error)
  }finally{band.linking=false}
}
function markDisconnected(reason:string){
  if(band.flow==='disconnected')return
  newRun()
  saveRecovery(recoveryFor(band.flow))
  band.mode=null
  band.flow='disconnected'
  log(reason)
}
export async function disconnectBand(){
  if(!canBand('disconnect'))return
  band.error=''
  band.linking=true
  try{await closeLink();markDisconnected('通信连接已断开')}
  catch(error){fail(error)}
  finally{band.linking=false}
}

// 只改网页上的流程状态，不向任何设备发指令。
export function restoreBandFlow(next:RestingFlow){
  if(!bandConnected.value||band.linking||!isResting(band.flow))return
  newRun()
  band.flow=next
  saveRecovery(next)
  log(`手动校正流程状态：${FLOW_LABELS[next]}（未发送设备指令）`)
}

// 执行一段流程，正常走完返回 true；被停止、断线等更新的操作取代后，旧流程的结果和错误都不再生效。
async function runFlow(start:BandFlow,done:BandFlow|null,failed:BandFlow|null,job:(current:()=>boolean)=>Promise<void>){
  band.error=''
  const token=newRun()
  const current=()=>token===runToken&&bandConnected.value
  moveTo(start)
  try{
    await job(current)
    if(!current())return false
    if(done)moveTo(done)
    return true
  }catch(error){
    if(!current())return false
    fail(error)
    if(failed)moveTo(failed)
    return false
  }
}

export async function prepareBand(){
  if(!canBand('prepare'))return
  await runFlow('preparing','ready','prepare_failed',async current=>{
    const {drum,piano,guitarRobot,seatSong}=bandProfile.value
    if(seatSong){
      await send(drum,seatSong)
      log(`架子鼓：${seatSong} ${findSong(seatSong)?.name??''}`)
      await sleep(CROSS_ADDRESS_GAP)
      if(!current())return
    }
    await send(guitarRobot,'ARMS_OFF')
    log('吉他机器人：ARMS_OFF')
    await sleep(STEP_DELAY)
    if(!current())return
    await send(piano,'PREPARE')
    log('钢琴机器人：PREPARE')
  })
}

export async function playBand(){
  if(!canBand('play'))return
  const song=findSong(band.songId)
  if(!song){fail(new Error(`歌曲 ${band.songId} 缺少配置`));return}
  const {drum,piano,guitar,guitarRobot,singer,steadyEntry}=bandProfile.value
  // 鼓在 T=0 发送，其余设备至少晚一个跨地址间隔，否则会丢包。
  const entryAt=Math.max(song.delay,CROSS_ADDRESS_GAP)
  const singerSong=song.singerSong??song.id
  const singerLead=SINGER_LOAD_MS[singerSong]??SINGER_LOAD_MS[SINGER_FALLBACK]
  const singerAt=Math.max(entryAt-singerLead,CROSS_ADDRESS_GAP)
  const seconds=(ms:number)=>(ms/1000).toFixed(1)
  // 演奏没有完成回执，只能按歌曲时长判断放完。
  // 发送出错时也停在「演奏中」等待人工停止，不会自动切歌。
  const ended=await runFlow('playing',null,null,async current=>{
    band.startedAt=Date.now()
    const origin=performance.now()
    await send(drum,song.id)
    if(!current())return
    log(`架子鼓：歌曲 ${song.id}（${song.drumOnly?'只发架子鼓':`其余设备 ${seconds(entryAt)} 秒进`}）`)
    if(!song.drumOnly){
      // steadyEntry 扣掉之前各步的发送耗时，让钢琴准点进奏。
      // 宇树各曲 delay 则沿用原控制页「逐步等待 + 每步后静默 300 ms」的节拍，
      // 改成绝对时间轴会让钢琴和吉他整体提前约 0.3 秒，需要重新校准曲目表。
      await sleep(steadyEntry?origin+singerAt-performance.now():singerAt)
      if(!current())return
      await send(singer,`sing:${singerSong}`)
      log(`歌手：sing:${singerSong}（${seconds(singerAt)} 秒发出，提前载入动作）`)
      await sleep(CROSS_ADDRESS_GAP)
      await sleep(steadyEntry?origin+entryAt-performance.now():entryAt-singerAt)
      if(!current())return
      await sendRepeated(current,piano,`BPM ${Number(song.bpm)}`)
      log(`钢琴机器人：${song.bpm} BPM`)
      await sleep(CROSS_ADDRESS_GAP)
      if(!current())return
      await sendRepeated(current,guitarRobot,song.bpm,GUITAR_ROBOT_GAP)
      log(`吉他机器人：${song.bpm} BPM`)
      await sleep(steadyEntry?CROSS_ADDRESS_GAP:CROSS_ADDRESS_GAP*2)
      if(!current())return
      await sendRepeated(current,guitar,song.bpm)
      log(`吉他设备：${song.bpm} BPM`)
    }
    while(Date.now()-band.startedAt<songDuration(song.id)*1000){
      await sleep(WATCH_INTERVAL)
      if(!current())return
    }
    log(`歌曲 ${song.id} 已到设定时长`)
    await sleep(SONG_END_DELAY)
  })
  if(ended)await stopBand(true)
}

const minSongSeconds=(id:string)=>Math.max(MIN_SONG_SECONDS,Math.ceil((findSong(id)?.delay??0)/1000)+ENTRY_MARGIN_SECONDS)
export const songDuration=(id:string)=>durations.value[id]??findSong(id)?.duration??DEFAULT_SONG_SECONDS
export const hasCustomDuration=(id:string)=>id in durations.value
// seconds 为 null 时恢复默认；返回错误说明，成功返回空字符串。
export function setSongDuration(id:string,seconds:number|null){
  const target=seconds??findSong(id)?.duration??DEFAULT_SONG_SECONDS
  const min=minSongSeconds(id)
  if(!(target>=min&&target<=3600))return `这首歌的时长应在 ${min} 秒到 60 分钟之间`
  if(band.flow==='playing'&&band.songId===id&&target*1000<Date.now()-band.startedAt-WATCH_INTERVAL*5)return '当前已经播放超过这个时长'
  if(seconds===null)delete durations.value[id]
  else durations.value[id]=seconds
  localStorage.setItem(bandProfile.value.durationKey,JSON.stringify(durations.value))
  return ''
}
// 操作员确认歌曲刚放完：记下时长，随后由演奏流程自动停止并接着播放列表。
export function markSongEnded(){
  if(band.flow!=='playing')return ''
  return setSongDuration(band.songId,Math.round((Date.now()-band.startedAt)/1000))
}

export function queueSong(songId:string,position:'next'|'last'){
  const item={key:++queueKey,songId}
  if(position==='next')bandQueue.value.unshift(item)
  else bandQueue.value.push(item)
  log(`播放列表：${songId} ${position==='next'?'下一首播放':'加到末尾'}`)
}
export function unqueueSong(key:number){
  bandQueue.value=bandQueue.value.filter(item=>item.key!==key)
  if(!bandQueue.value.length)cancelNextSong()
}
export function clearQueue(){bandQueue.value=[];cancelNextSong()}
export function cancelNextSong(){
  if(!band.nextAt)return
  newRun()
  log('已取消自动播放下一首')
}
async function playNextSong(){
  if(band.flow!=='ready'||!bandQueue.value.length)return
  const token=newRun()
  band.nextAt=Date.now()+NEXT_SONG_DELAY
  log(`${NEXT_SONG_DELAY/1000} 秒后播放下一首`)
  await sleep(NEXT_SONG_DELAY)
  if(token!==runToken)return
  band.nextAt=0
  const next=bandQueue.value.shift()
  if(!next)return
  band.songId=next.songId
  void playBand()
}

// 人工停止（默认）不会接着播，播放列表保留；playNext 为 true 时停止后自动播下一首。
export async function stopBand(playNext=false){
  if(!canBand('stop'))return
  const stopped=await runFlow('stopping','ready','stop_failed',async current=>{
    if(!bandProfile.value.broadcastStop){await stopEach(current);return}
    await sendRepeated(current,BROADCAST,'stop')
    log('所有设备：停止演奏')
  })
  if(stopped&&playNext)await playNextSong()
}

export async function finishBand(){
  if(!canBand('finish'))return
  await runFlow('finishing','finished','finish_failed',async current=>{
    const {piano,guitarRobot}=bandProfile.value
    if(!await stopEach(current))return
    await sleep(STEP_DELAY)
    if(!current())return
    await send(piano,'RETURN')
    log('钢琴机器人：RETURN')
    await sleep(STEP_DELAY)
    if(!current())return
    await send(guitarRobot,'ARMS_ON')
    log('吉他机器人：ARMS_ON')
  })
}

onLinkLost(label=>{
  markDisconnected(`${label}意外断开`)
  band.error=`${label}意外断开，请重新连接并确认机器人状态`
})
window.addEventListener('beforeunload',event=>{
  if(!['disconnected','idle','finished'].includes(band.flow)){event.preventDefault();event.returnValue=''}
})
