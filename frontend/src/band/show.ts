// 乐队演出流程：连接 → 准备 → 演奏 / 停止 → 结束。
// 状态放在模块级，切换到其他页面时串口连接和正在进行的演奏都不会中断。
// 无线模块只发不收，所有状态只代表「指令已发出」，不代表设备已经执行。
import {computed,reactive,ref} from 'vue'
import {closeLink,onLinkLost,openLink,sleep,writePacket} from './link'
import type {LinkMode} from './link'
import {BAND_SONGS,SINGER_FALLBACK,SINGER_LOAD_MS} from './songs'

export type RestingFlow='idle'|'prepare_failed'|'ready'|'stop_failed'|'finish_failed'|'finished'
export type BandFlow=RestingFlow|'disconnected'|'preparing'|'playing'|'stopping'|'finishing'
type BandAction='connect'|'disconnect'|'prepare'|'play'|'stop'|'finish'

const DRUM='0001',PIANO='0002',GUITAR='0003',GUITAR_ROBOT='0004',SINGER='0005',ACTION_006='0006',BROADCAST='FFFF'
const ALL_DEVICES=[DRUM,PIANO,GUITAR,GUITAR_ROBOT,SINGER,ACTION_006]
// 以下间隔来自现场实测：跨地址少于 300 ms、吉他机器人重发少于 150 ms 时 WSN-31 会丢包。
const CROSS_ADDRESS_GAP=300
const SEND_COUNT=3
const SEND_GAP=60
const GUITAR_ROBOT_GAP=150
const STEP_DELAY=1000

const BAUD_KEY='wm-band-baud'
const FLOW_KEY='wm-band-flow'
export const RESTING_FLOWS:readonly RestingFlow[]=['idle','prepare_failed','ready','stop_failed','finish_failed','finished']
export const FLOW_LABELS:Record<BandFlow,string>={disconnected:'未连接',idle:'未准备',preparing:'准备中',prepare_failed:'准备失败，请重试',ready:'准备就绪',playing:'演奏中',stopping:'停止中',stop_failed:'需要停止',finishing:'结束处理中',finish_failed:'结束失败，请重试',finished:'已结束'}
const TRANSITIONS:Record<BandFlow,readonly BandFlow[]>={
  disconnected:RESTING_FLOWS,
  idle:['preparing'],
  preparing:['ready','prepare_failed'],
  prepare_failed:['preparing'],
  ready:['playing','finishing'],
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

const savedFlow=localStorage.getItem(FLOW_KEY)
const savedBaud=Number(localStorage.getItem(BAUD_KEY))
export const band=reactive({
  flow:'disconnected' as BandFlow,
  // 断线或刷新后要恢复到的状态：演奏中断开就必须先停止，准备中断开就要重新准备。
  recovery:(isResting(savedFlow)?savedFlow:'idle') as RestingFlow,
  mode:null as LinkMode|null,
  linking:false,
  baud:savedBaud>0?savedBaud:9600,
  songId:BAND_SONGS[0].id,
  error:'',
})
export const bandLog=ref<{id:number;time:string;text:string;bad:boolean}[]>([])
export const bandConnected=computed(()=>band.mode!==null)
// 这些状态下设备可能还在动，不允许退出登录，导航上也会提示。
export const bandActive=computed(()=>['preparing','playing','stopping','stop_failed','finishing'].includes(band.flow))

let runToken=0
let logId=0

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
function saveRecovery(flow:RestingFlow){band.recovery=flow;localStorage.setItem(FLOW_KEY,flow)}
function moveTo(next:BandFlow){
  if(!TRANSITIONS[band.flow].includes(next))throw new Error(`非法状态转换：${band.flow} → ${next}`)
  band.flow=next
  saveRecovery(recoveryFor(next))
  log(`流程状态：${FLOW_LABELS[next]}`)
}
export function canBand(action:BandAction){
  return !band.linking&&(action==='connect'?!bandConnected.value:bandConnected.value)&&ALLOWED[action].includes(band.flow)
}

const send=(address:string,command:string)=>writePacket(address,`${command}\n`)
// 重发途中流程被停止时立刻放弃剩余的包，避免停止之后又补发一条节奏指令。
async function sendRepeated(current:()=>boolean,address:string,command:string,gap=SEND_GAP){
  for(let attempt=0;attempt<SEND_COUNT;attempt+=1){
    if(attempt){await sleep(gap);if(!current())throw new Error('流程已取消')}
    await send(address,command)
  }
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
    log(`${band.mode==='webusb'?'USB':'串口'}已连接：${baud}，8N1`)
    moveTo(band.recovery)
  }catch(error){
    if((error as Error)?.name==='NotFoundError')log('未选择设备')
    else fail(error)
  }finally{band.linking=false}
}
function markDisconnected(reason:string){
  if(band.flow==='disconnected')return
  runToken+=1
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
  runToken+=1
  band.flow=next
  saveRecovery(next)
  log(`手动校正流程状态：${FLOW_LABELS[next]}（未发送设备指令）`)
}

// 执行一段流程；被停止、断线等更新的操作取代后，旧流程的结果和错误都不再生效。
async function runFlow(start:BandFlow,done:BandFlow|null,failed:BandFlow|null,job:(current:()=>boolean)=>Promise<void>){
  band.error=''
  const token=++runToken
  const current=()=>token===runToken&&bandConnected.value
  moveTo(start)
  try{
    await job(current)
    if(current()&&done)moveTo(done)
  }catch(error){
    if(!current())return
    fail(error)
    if(failed)moveTo(failed)
  }
}

export async function prepareBand(){
  if(!canBand('prepare'))return
  await runFlow('preparing','ready','prepare_failed',async current=>{
    await send(GUITAR_ROBOT,'ARMS_OFF')
    log('吉他机器人：ARMS_OFF')
    await sleep(STEP_DELAY)
    if(!current())return
    await send(PIANO,'PREPARE')
    log('钢琴机器人：PREPARE')
  })
}

export async function playBand(){
  if(!canBand('play'))return
  const song=BAND_SONGS.find(item=>item.id===band.songId)
  if(!song){fail(new Error(`歌曲 ${band.songId} 缺少配置`));return}
  // 鼓在 T=0 发送，其余设备至少晚一个跨地址间隔，否则会丢包。
  const entryAt=Math.max(song.delay,CROSS_ADDRESS_GAP)
  const singerSong=song.singerSong??song.id
  const singerLead=SINGER_LOAD_MS[singerSong]??SINGER_LOAD_MS[SINGER_FALLBACK]
  const singerAt=Math.max(entryAt-singerLead,CROSS_ADDRESS_GAP)
  const seconds=(ms:number)=>(ms/1000).toFixed(1)
  // 演奏没有完成回执，发完后保持「演奏中」，由操作员点停止；出错时同样停在这里等待停止。
  await runFlow('playing',null,null,async current=>{
    await send(DRUM,song.id)
    if(!current())return
    log(`架子鼓：歌曲 ${song.id}（其余设备 ${seconds(entryAt)} 秒进）`)
    // 各曲 delay 沿用原控制页「逐步等待 + 每步后静默 300 ms」的节拍，
    // 改成绝对时间轴会让钢琴和吉他整体提前约 0.3 秒，需要重新校准曲目表。
    await sleep(singerAt)
    if(!current())return
    await send(SINGER,`sing:${singerSong}`)
    log(`歌手：sing:${singerSong}（${seconds(singerAt)} 秒发出，提前载入动作）`)
    await sleep(CROSS_ADDRESS_GAP)
    await sleep(entryAt-singerAt)
    if(!current())return
    await sendRepeated(current,PIANO,`BPM ${Number(song.bpm)}`)
    log(`钢琴机器人：${song.bpm} BPM`)
    await sleep(CROSS_ADDRESS_GAP)
    if(!current())return
    await sendRepeated(current,GUITAR_ROBOT,song.bpm,GUITAR_ROBOT_GAP)
    log(`吉他机器人：${song.bpm} BPM`)
    await sleep(CROSS_ADDRESS_GAP*2)
    if(!current())return
    await sendRepeated(current,GUITAR,song.bpm)
    log(`吉他设备：${song.bpm} BPM`)
  })
}

export async function stopBand(){
  if(!canBand('stop'))return
  await runFlow('stopping','ready','stop_failed',async current=>{
    await sendRepeated(current,BROADCAST,'stop')
    log('所有设备：停止演奏')
  })
}

export async function finishBand(){
  if(!canBand('finish'))return
  await runFlow('finishing','finished','finish_failed',async current=>{
    for(const [index,address] of ALL_DEVICES.entries()){
      if(index)await sleep(CROSS_ADDRESS_GAP)
      if(!current())return
      await sendRepeated(current,address,'stop',GUITAR_ROBOT_GAP)
      log(`设备 ${address}：停止演奏`)
    }
    await sleep(STEP_DELAY)
    if(!current())return
    await send(PIANO,'RETURN')
    log('钢琴机器人：RETURN')
    await sleep(STEP_DELAY)
    if(!current())return
    await send(GUITAR_ROBOT,'ARMS_ON')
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
