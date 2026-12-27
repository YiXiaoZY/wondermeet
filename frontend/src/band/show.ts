// 乐队控制的网页端：只显示后端的演出状态、把操作发给后端。
// USB 无线模块插在系统电脑上，由 backend/app/band 发指令，所以手机等任何设备都能操控，
// 多台设备看到的是同一份状态，关掉网页不影响演出。
import {computed,reactive,ref} from 'vue'
import {api} from '../api'

export type RestingFlow='idle'|'prepare_failed'|'ready'|'stop_failed'|'finish_failed'|'finished'
export type BandFlow=RestingFlow|'disconnected'|'preparing'|'playing'|'stopping'|'finishing'
type BandAction='connect'|'disconnect'|'prepare'|'select'|'play'|'stop'|'finish'|'restore'|'switch'
type BandCommand=BandAction|'skip'|'set_duration'|'song_ended'|'queue_next'|'queue_last'|'unqueue'|'clear_queue'|'cancel_next'
export type BandSong={id:string;name:string;bpm:string;delay:number;drum_only:boolean;duration:number}
type BandLog={id:number;time:string;text:string;bad:boolean}
type BandCatalog={id:string;name:string;prepare_note:string;bands:{id:string;name:string}[];songs:BandSong[]}
type BandStatus={band:string;enabled:boolean;flow:BandFlow;recovery:RestingFlow;connected:boolean;linking:boolean;port:string;baud:number;song_id:string;error:string;elapsed:number;next_in:number|null;queue:{key:number;song_id:string}[];durations:Record<string,number>;can:BandAction[];log:BandLog[]}

export const RESTING_FLOWS:readonly RestingFlow[]=['idle','prepare_failed','ready','stop_failed','finish_failed','finished']
export const FLOW_LABELS:Record<BandFlow,string>={disconnected:'未连接',idle:'未准备',preparing:'准备中',prepare_failed:'准备失败，请重试',ready:'准备就绪',playing:'演奏中',stopping:'停止中',stop_failed:'需要停止',finishing:'结束处理中',finish_failed:'结束失败，请重试',finished:'已结束'}
const LOG_LIMIT=300
const POLL_MS=1000

export const catalog=reactive<BandCatalog>({id:'',name:'乐队',prepare_note:'',bands:[],songs:[]})
export const band=reactive<Omit<BandStatus,'band'|'log'|'elapsed'|'next_in'>&{startedAt:number;nextAt:number}>({
  enabled:true,flow:'disconnected',recovery:'idle',connected:false,linking:false,port:'',baud:9600,song_id:'',error:'',queue:[],durations:{},can:[],
  startedAt:0, // 按本机时钟换算的本首开始时间，仅在「演奏中」有效
  nextAt:0, // 自动播放下一首的时刻，0 表示没有在等待
})
export const bandLog=ref<BandLog[]>([])
export const bandReady=ref(false) // 已拿到过后端状态
export const bandOffline=ref('') // 和系统电脑的网络中断时的说明
export const bandNotice=ref('') // 本机最近一次操作被拒绝的原因
export const bandSending=ref(false)
export const bandActive=computed(()=>band.nextAt>0||['preparing','playing','stopping','stop_failed','finishing'].includes(band.flow))
// 停止随时可以点：不等其他操作返回，网络刚中断时也允许重试。
export const canBand=(action:BandAction)=>band.can.includes(action)&&(action==='stop'||(!bandOffline.value&&!bandSending.value))
export const songDuration=(id:string)=>band.durations[id]??catalog.songs.find(item=>item.id===id)?.duration??0
export const hasCustomDuration=(id:string)=>id in band.durations

let requestSeq=0
let appliedSeq=0
const path=(rest='')=>`/band${rest}?after=${bandLog.value.at(-1)?.id??0}`
// 网络往返会让换算出的时刻轻微抖动，差距很小时沿用旧值，进度条才平滑。
const steady=(previous:number,next:number)=>Math.abs(previous-next)<400?previous:next
// 乐队可能被别的设备切换，曲目表要和状态一起换，否则编号会对到另一支乐队的歌。
async function apply(seq:number,status:BandStatus){
  const next=status.band===catalog.id?null:await api<BandCatalog>(`/band/catalog?band=${status.band}`,{signal:AbortSignal.timeout(5000)})
  if(seq<appliedSeq)return // 较早发出的请求后返回，丢弃
  if(next)Object.assign(catalog,next)
  appliedSeq=seq
  const {band:_,log,elapsed,next_in,...rest}=status,now=Date.now()
  Object.assign(band,rest)
  band.startedAt=rest.flow==='playing'?steady(band.startedAt,now-elapsed*1000):0
  band.nextAt=next_in===null?0:steady(band.nextAt,now+next_in*1000)
  const last=bandLog.value.at(-1)?.id??0
  const fresh=log.filter(row=>row.id>last)
  if(fresh.length)bandLog.value=[...bandLog.value,...fresh].slice(-LOG_LIMIT)
  bandReady.value=true
  bandOffline.value=''
}

let refreshing=false
export async function refreshBand(){
  if(refreshing)return
  refreshing=true
  const seq=++requestSeq
  try{
    await apply(seq,await api<BandStatus>(path(),{signal:AbortSignal.timeout(5000)}))
  }catch{bandOffline.value='暂时连不上系统电脑，正在重试。已经开始的演出不受影响，页面上的状态可能不是最新的。'}
  finally{refreshing=false}
}

// 返回错误说明，成功返回空字符串。
export async function sendBand(action:BandCommand,extra:Record<string,unknown>={}){
  bandNotice.value=''
  bandSending.value=true
  const seq=++requestSeq
  try{
    await apply(seq,await api<BandStatus>(path('/commands'),{method:'POST',body:JSON.stringify({action,band:catalog.id,...extra})}))
    return ''
  }catch(error){
    void refreshBand()
    // 请求本身没有完成时 fetch 抛 TypeError 或超时异常，其余是后端给出的原因。
    return error instanceof TypeError||error instanceof DOMException?'操作没有发到系统电脑，请检查网络后重试':(error as Error).message
  }finally{bandSending.value=false}
}
// 失败原因显示在页面顶部。
export async function runBand(action:BandCommand,extra:Record<string,unknown>={}){bandNotice.value=await sendBand(action,extra)}

// 乐队页面打开时每秒刷新；返回停止函数。
export function watchBand(){
  const tick=()=>{if(!document.hidden)void refreshBand()}
  tick()
  const timer=setInterval(tick,POLL_MS)
  document.addEventListener('visibilitychange',tick)
  return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',tick)}
}
