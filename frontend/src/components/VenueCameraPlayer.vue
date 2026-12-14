<script setup lang="ts">
// WebRTC viewer for one venue camera. Signaling goes through the WonderMeet
// backend (POST /cameras/{id}/webrtc); media comes straight from go2rtc.
// Every tile connects as soon as it is mounted and stays live; it reconnects
// on its own after a drop. Fullscreen switches to the HD main stream and falls
// back to the sub stream if the browser cannot play it (e.g. H.265).
// With snapshot=true the tile also polls JPEG snapshots from the NVR and shows
// them until (and whenever) live video is not playing, so a browser that
// cannot decode H.265 still sees a refreshing picture. Failed live attempts
// back off up to a minute instead of hammering the gateway.
import {ref,computed,watch,onMounted,onUnmounted} from 'vue'
import {LoaderCircle,VideoOff,Maximize,Minimize} from 'lucide-vue-next'
import {api,apiBase} from '../api'

const props=withDefaults(defineProps<{cameraId:string;quality?:'sub'|'hd';enabled?:boolean;label?:string;snapshot?:boolean}>(),{quality:'sub',enabled:true,label:'',snapshot:false})
const root=ref<HTMLDivElement>()
const video=ref<HTMLVideoElement>()
const state=ref<'connecting'|'playing'|'error'>('connecting')
const message=ref('')
const fullscreen=ref(false)
const hdFailed=ref(false)
const quality=computed<'sub'|'hd'>(()=>fullscreen.value&&!hdFailed.value?'hd':props.quality)
let pc:RTCPeerConnection|null=null
let retryTimer:number|undefined
let watchdog:number|undefined
let generation=0
let failures=0
const RETRY_MS=3000
const RETRY_MAX_MS=60000
const HD_TIMEOUT_MS=8000
const unsupportedCodec=ref(false)

// ------------------------------------------------------------- snapshots ----
const snapUrl=ref('')
const snapFailed=ref(false)
let snapTimer:number|undefined
let snapLoading=false
const snapInterval=computed(()=>props.quality==='hd'||fullscreen.value?2000:5000)
const showSnap=computed(()=>props.snapshot&&state.value!=='playing'&&!!snapUrl.value)
function stopSnapshots(){window.clearTimeout(snapTimer);snapTimer=undefined}
function scheduleSnapshot(delay:number){
  stopSnapshots()
  if(!props.snapshot||!props.enabled||state.value==='playing') return
  snapTimer=window.setTimeout(loadSnapshot,delay)
}
function loadSnapshot(){
  if(snapLoading) return
  if(document.hidden){scheduleSnapshot(snapInterval.value);return}
  snapLoading=true
  const url=`${apiBase()}/api/v1/cameras/${props.cameraId}/snapshot?t=${Date.now()}`
  const img=new Image()
  const done=(ok:boolean)=>{
    snapLoading=false
    if(ok){snapUrl.value=url;snapFailed.value=false}else snapFailed.value=true
    scheduleSnapshot(ok?snapInterval.value:Math.max(snapInterval.value,10000))
  }
  img.onload=()=>done(true)
  img.onerror=()=>done(false)
  img.src=url
}

function teardown(){
  window.clearTimeout(retryTimer);retryTimer=undefined
  window.clearTimeout(watchdog);watchdog=undefined
  if(pc){pc.ontrack=null;pc.onconnectionstatechange=null;pc.close();pc=null}
}

function fail(text:string){
  // HD in fullscreen did not work: drop back to the sub stream right away.
  if(quality.value==='hd'&&props.quality!=='hd'){hdFailed.value=true;void connect();return}
  teardown();state.value='error';message.value=text
  unsupportedCodec.value=/codecs not matched|H265|H\.265/i.test(text)
  failures++
  // A codec the browser lacks will not fix itself soon: retry rarely.
  const delay=unsupportedCodec.value?RETRY_MAX_MS:Math.min(RETRY_MAX_MS,RETRY_MS*2**Math.min(failures-1,5))
  if(props.enabled) retryTimer=window.setTimeout(()=>void connect(),delay)
  if(!snapTimer&&!snapLoading) scheduleSnapshot(0)
}

function iceGatheringDone(conn:RTCPeerConnection){
  if(conn.iceGatheringState==='complete') return Promise.resolve()
  return new Promise<void>(resolve=>{
    const done=()=>{conn.removeEventListener('icegatheringstatechange',check);window.clearTimeout(timer);resolve()}
    const check=()=>{if(conn.iceGatheringState==='complete') done()}
    const timer=window.setTimeout(done,1500)
    conn.addEventListener('icegatheringstatechange',check)
  })
}

async function connect(){
  teardown()
  const mine=++generation
  if(!props.enabled) return
  if(state.value!=='playing') state.value='connecting'
  message.value=''
  const wanted=quality.value
  const conn=new RTCPeerConnection({iceServers:[]})
  pc=conn
  conn.addTransceiver('video',{direction:'recvonly'})
  conn.ontrack=event=>{
    if(mine!==generation||!video.value) return
    video.value.srcObject=event.streams[0]??new MediaStream([event.track])
    void video.value.play().catch(()=>undefined)
  }
  conn.onconnectionstatechange=()=>{
    if(mine!==generation) return
    if(conn.connectionState==='failed'||conn.connectionState==='disconnected') fail('画面中断，正在重连')
  }
  // A codec the browser cannot decode connects but never yields a frame.
  let frameSeen=false
  watchdog=window.setTimeout(()=>{if(mine===generation&&!frameSeen) fail('画面加载超时，正在重连')},HD_TIMEOUT_MS)
  const onFrame=()=>{if(mine!==generation) return;frameSeen=true;state.value='playing';failures=0;unsupportedCodec.value=false;stopSnapshots();window.clearTimeout(watchdog)}
  video.value?.addEventListener('loadeddata',onFrame,{once:true})
  video.value?.addEventListener('resize',onFrame,{once:true})
  try{
    await conn.setLocalDescription(await conn.createOffer())
    await iceGatheringDone(conn)
    if(mine!==generation) return
    const answer=await api<{type:'answer';sdp:string}>(`/cameras/${props.cameraId}/webrtc`,{method:'POST',body:JSON.stringify({type:'offer',sdp:conn.localDescription?.sdp??'',quality:wanted})})
    if(mine!==generation) return
    await conn.setRemoteDescription(answer)
  }catch(e){
    if(mine===generation) fail(e instanceof Error?e.message:'无法连接视频')
  }
}

// ------------------------------------------------------------ fullscreen ----
type WebkitVideo=HTMLVideoElement&{webkitEnterFullscreen?:()=>void}
function currentFullscreen(){return document.fullscreenElement??(document as Document&{webkitFullscreenElement?:Element}).webkitFullscreenElement??null}
async function toggleFullscreen(){
  if(currentFullscreen()===root.value){await document.exitFullscreen?.().catch(()=>undefined);return}
  const el=root.value as (HTMLDivElement&{webkitRequestFullscreen?:()=>void})|undefined
  if(el?.requestFullscreen){await el.requestFullscreen().catch(()=>undefined)}
  else if(el?.webkitRequestFullscreen){el.webkitRequestFullscreen()}
  else (video.value as WebkitVideo|undefined)?.webkitEnterFullscreen?.() // iPhone Safari
}
function onFullscreenChange(){
  const now=currentFullscreen()===root.value
  if(now===fullscreen.value) return
  fullscreen.value=now
  if(!now) hdFailed.value=false
}

onMounted(()=>{
  document.addEventListener('fullscreenchange',onFullscreenChange)
  document.addEventListener('webkitfullscreenchange',onFullscreenChange)
  void connect()
  scheduleSnapshot(0)
})
onUnmounted(()=>{
  generation++
  document.removeEventListener('fullscreenchange',onFullscreenChange)
  document.removeEventListener('webkitfullscreenchange',onFullscreenChange)
  teardown()
  stopSnapshots()
})
watch(()=>[props.cameraId,props.enabled,quality.value],()=>{failures=0;void connect()})
watch(()=>[props.cameraId,props.snapshot,props.enabled],()=>{snapUrl.value='';scheduleSnapshot(0)})
</script>

<template>
  <div ref="root" class="venue-player" :class="{fullscreen}">
    <video ref="video" muted autoplay playsinline :class="{hidden:state!=='playing'}"></video>
    <img v-if="showSnap" :src="snapUrl" class="venue-player-snap" alt="" draggable="false"/>
    <span v-if="showSnap" class="venue-player-tag" :title="message">{{unsupportedCodec?'浏览器不支持 H.265 · ':''}}抓图 · {{snapInterval/1000}} 秒刷新{{snapFailed?' · 刷新失败':''}}</span>
    <div v-else-if="state!=='playing'" class="venue-player-overlay">
      <LoaderCircle v-if="state==='connecting'" class="spin" :size="26"/>
      <VideoOff v-else :size="26"/>
      <p>{{state==='error'?message:'正在连接画面'}}</p>
    </div>
    <span v-if="fullscreen&&label" class="venue-player-title">{{label}}<small>{{quality==='hd'?'高清':'流畅'}}</small></span>
    <button type="button" class="venue-player-fs" :aria-label="fullscreen?'退出全屏':'全屏查看'" @click.stop="toggleFullscreen" @keydown.enter.stop>
      <Minimize v-if="fullscreen" :size="16"/><Maximize v-else :size="16"/>
    </button>
  </div>
</template>

<style scoped>
.venue-player{position:absolute;inset:0;background:#0f1a1f;display:flex;align-items:center;justify-content:center}
.venue-player.fullscreen{position:fixed;width:100vw;height:100vh}
.venue-player video{width:100%;height:100%;object-fit:contain;background:#0f1a1f}
.venue-player video.hidden{visibility:hidden}
.venue-player-snap{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#0f1a1f}
.venue-player-tag{position:absolute;left:10px;bottom:12px;z-index:1;font-size:10px;padding:3px 7px;border-radius:4px;background:#0009;color:#e8f0f2;max-width:calc(100% - 60px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.venue-player-overlay{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;color:#9fb4bc;text-align:center;padding:0 16px}
.venue-player-overlay p{font-size:11px;line-height:1.6}
.venue-player-fs{position:absolute;right:10px;bottom:10px;z-index:2;width:30px;height:30px;border:0;border-radius:7px;background:#ffffffd9;color:#3d5560;display:flex;align-items:center;justify-content:center;cursor:pointer}
.venue-player-fs:hover{background:#fff}
.venue-player.fullscreen .venue-player-fs{right:20px;bottom:20px;width:40px;height:40px}
.venue-player-title{position:absolute;left:20px;top:16px;z-index:2;color:#fff;font-size:14px;text-shadow:0 1px 3px #000a;display:flex;gap:8px;align-items:center}
.venue-player-title small{font-size:11px;padding:2px 6px;border-radius:4px;background:#ffffff33}
.spin{animation:venue-spin 1s linear infinite}
@keyframes venue-spin{to{transform:rotate(360deg)}}
</style>
