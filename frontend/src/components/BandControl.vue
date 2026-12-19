<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref,watch} from 'vue'
import {Check,CircleStop,Flag,Info,ListEnd,ListMusic,ListStart,ListVideo,LoaderCircle,Music,Play,Plug,Radio,ScrollText,Search,SkipForward,Trash2,TriangleAlert,Unplug,Wand2,X} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {BANDS} from '../band/bands'
import {isAndroid,linkSupported} from '../band/link'
import {FLOW_LABELS,RESTING_FLOWS,band,bandConnected,bandLog,bandProfile,bandQueue,canBand,canSwitchBand,cancelNextSong,clearQueue,connectBand,disconnectBand,finishBand,hasCustomDuration,markSongEnded,playBand,prepareBand,queueSong,restoreBandFlow,setSongDuration,songDuration,stopBand,switchBand,unqueueSong} from '../band/show'
import type {RestingFlow} from '../band/show'

// 乐队控制不经过后端：浏览器通过 USB 无线模块直接给乐队设备发指令。
type Confirm={title:string;message:string;action:string;danger?:boolean;run:()=>void}
const RECOVERY_NOTES:Record<RestingFlow,string>={
  idle:'',
  prepare_failed:'上次准备没有完成，重连后请重新准备。',
  ready:'上次已准备就绪，重连后会恢复该状态，请先确认设备没有重启。',
  stop_failed:'上次演奏没有停止，重连后请先点「停止演奏」。',
  finish_failed:'上次结束没有完成，重连后请重新结束。',
  finished:'',
}
const confirm=ref<Confirm|null>(null)
const query=ref('')
const logBox=ref<HTMLElement>()

const song=computed(()=>bandProfile.value.songs.find(item=>item.id===band.songId)??bandProfile.value.songs[0])
const songs=computed(()=>{const key=query.value.trim().toLowerCase();return bandProfile.value.songs.filter(item=>`${item.id} ${item.name}`.toLowerCase().includes(key))})
const songLocked=computed(()=>['preparing','playing','stopping','stop_failed','finishing','finish_failed'].includes(band.flow))
const flowTone=computed(()=>band.flow==='ready'||band.flow==='finished'?'online':band.flow.endsWith('_failed')?'bad':band.flow==='idle'||band.flow==='disconnected'?'offline':'stale')
// 播放进度与播放列表
const nowMs=ref(Date.now())
const clock=setInterval(()=>{nowMs.value=Date.now()},250)
const songName=(id:string)=>bandProfile.value.songs.find(item=>item.id===id)?.name??id
const formatTime=(seconds:number)=>`${Math.floor(seconds/60)}:${String(Math.floor(seconds%60)).padStart(2,'0')}`
const elapsed=computed(()=>band.flow==='playing'?Math.max(0,(nowMs.value-band.startedAt)/1000):0)
const duration=computed(()=>songDuration(band.songId))
const played=computed(()=>Math.min(elapsed.value,duration.value))
const nextIn=computed(()=>band.nextAt?Math.max(1,Math.ceil((band.nextAt-nowMs.value)/1000)):0)
const durationDraft=ref(''),durationError=ref('')
function syncDuration(){durationDraft.value=formatTime(duration.value);durationError.value=''}
watch([()=>band.id,()=>band.songId,duration],syncDuration,{immediate:true})
function saveDuration(){
  const text=durationDraft.value.trim().replace('：',':')
  if(!text){durationError.value=setSongDuration(band.songId,null);if(!durationError.value)syncDuration();return}
  const match=/^(?:(\d{1,2}):)?(\d{1,4})$/.exec(text)
  if(!match||(match[1]&&Number(match[2])>59)){durationError.value='请按 分:秒 填写，例如 3:45';return}
  durationError.value=setSongDuration(band.songId,Number(match[1]??0)*60+Number(match[2]))
  if(!durationError.value)syncDuration()
}
function songEnded(){durationError.value=markSongEnded()}

// 歌曲右键菜单（手机长按触发同一事件）
const menu=ref<{songId:string;x:number;y:number}|null>(null)
const menuBox=ref<HTMLElement>()
function openMenu(songId:string,event:MouseEvent){
  menu.value={songId,x:Math.max(8,Math.min(event.clientX,innerWidth-190)),y:Math.max(8,Math.min(event.clientY,innerHeight-130))}
  void nextTick(()=>menuBox.value?.querySelector('button')?.focus())
}
function closeMenu(){menu.value=null}
function addFromMenu(position:'next'|'last'){if(menu.value)queueSong(menu.value.songId,position);closeMenu()}
function onPointerDown(event:Event){if(menu.value&&!menuBox.value?.contains(event.target as Node))closeMenu()}
// 日志更新时会自动滚动，不能因此关掉菜单。
function onScroll(event:Event){if(event.target!==logBox.value)closeMenu()}
function onKeydown(event:KeyboardEvent){if(event.key==='Escape')closeMenu()}
onMounted(()=>{document.addEventListener('pointerdown',onPointerDown);document.addEventListener('keydown',onKeydown);window.addEventListener('scroll',onScroll,true);window.addEventListener('resize',closeMenu)})
onUnmounted(()=>{clearInterval(clock);document.removeEventListener('pointerdown',onPointerDown);document.removeEventListener('keydown',onKeydown);window.removeEventListener('scroll',onScroll,true);window.removeEventListener('resize',closeMenu)})

const recoveryNote=computed(()=>bandConnected.value?'':RECOVERY_NOTES[band.recovery])
const canRestore=computed(()=>bandConnected.value&&!band.linking&&RESTING_FLOWS.includes(band.flow as RestingFlow))
const unsupported=computed(()=>{
  if(linkSupported)return ''
  if(window.isSecureContext)return '当前浏览器不支持 USB 串口，请使用电脑版 Chrome / Edge，或安卓版 Chrome。'
  return isAndroid
    ?'浏览器只在 HTTPS 页面开放 USB，当前地址无法连接。请改用 HTTPS 地址，或在插着无线模块的电脑上操作。'
    :`浏览器只在本机地址或 HTTPS 页面开放 USB。WonderMeet 装在插着无线模块的这台电脑上时，请改用 http://localhost:${location.port||'80'} 打开。`
})

function askPrepare(){confirm.value={title:'确认准备',message:'请确认机器人周围无人，且吉他机器人双臂已被安全扶稳。'+bandProfile.value.prepareNote,action:'开始准备',run:prepareBand}}
function askFinish(){cancelNextSong();confirm.value={title:'确认结束',message:'将停止'+bandProfile.value.name+'的全部设备，并让机器人回收归位。确认结束本次演出？',action:'确认结束',danger:true,run:finishBand}}
function onRestore(event:Event){
  const select=event.target as HTMLSelectElement,next=select.value as RestingFlow
  select.value=band.flow
  if(next===band.flow)return
  if(next==='ready')confirm.value={title:'确认校正状态',message:'只把页面状态改为「准备就绪」，不会向机器人发送任何指令。请确认所有设备确实已经准备完成。',action:'改为准备就绪',run:()=>restoreBandFlow(next)}
  else restoreBandFlow(next)
}
function accept(){const job=confirm.value;confirm.value=null;job?.run()}
function scrollLog(){void nextTick(()=>{if(logBox.value)logBox.value.scrollTop=logBox.value.scrollHeight})}
watch(()=>bandLog.value.at(-1)?.id,scrollLog)
onMounted(scrollLog)
</script>

<template>
  <div class="page-heading">
    <div class="band-title"><h1>乐队控制</h1><div class="band-switch" role="group" aria-label="选择乐队"><button v-for="item in BANDS" :key="item.id" :class="{active:item.id===band.id}" :aria-pressed="item.id===band.id" :disabled="!canSwitchBand&&item.id!==band.id" :title="canSwitchBand||item.id===band.id?'':'断开连接后才能切换乐队'" @click="switchBand(item.id)">{{item.name}}</button></div></div>
    <div class="heading-actions">
      <button v-if="!bandConnected" class="button primary" :disabled="!canBand('connect')||!linkSupported" @click="connectBand"><LoaderCircle v-if="band.linking" class="spinning" :size="18"/><Plug v-else :size="18"/>{{band.linking?'正在连接':'连接设备'}}</button>
      <button v-else class="button secondary" :disabled="!canBand('disconnect')" :title="canBand('disconnect')?'':'请先结束演出再断开'" @click="disconnectBand"><Unplug :size="18"/>断开连接</button>
    </div>
  </div>

  <div v-if="unsupported" class="form-info warning band-notice"><TriangleAlert :size="18"/><p>{{unsupported}}</p></div>
  <p v-if="band.error" class="form-error band-notice" role="alert">{{band.error}}</p>

  <div class="band-layout">
    <div class="band-column">
      <section class="band-card flow-card" aria-labelledby="band-flow-title">
        <div class="band-card-head">
          <div class="section-title"><Radio :size="18"/><h2 id="band-flow-title">演出流程</h2></div>
          <span class="status-badge" :class="flowTone" role="status"><span class="status-dot"></span>{{FLOW_LABELS[band.flow]}}</span>
        </div>
        <div class="now-song">
          <span class="stat-icon mint"><Music :size="21"/></span>
          <div class="now-name"><small>{{band.flow==='playing'?'正在演奏':'当前歌曲'}}</small><strong>{{song.name}}</strong></div>
          <dl><div><dt>编号</dt><dd>{{song.id}}</dd></div><div v-if="song.drumOnly"><dt>设备</dt><dd>仅架子鼓</dd></div><template v-else><div><dt>BPM</dt><dd>{{song.bpm}}</dd></div><div><dt>进奏</dt><dd>{{song.delay/1000}} 秒</dd></div></template></dl>
          <div class="song-progress" :class="{live:band.flow==='playing'}">
            <div class="progress-track" role="progressbar" aria-label="播放进度" aria-valuemin="0" :aria-valuemax="duration" :aria-valuenow="Math.floor(played)" :aria-valuetext="`已播放 ${formatTime(played)}，共 ${formatTime(duration)}`"><i :style="{transform:`scaleX(${played/duration})`}"></i></div>
            <div class="progress-time"><span>{{formatTime(played)}}</span><span v-if="band.flow==='playing'">剩余 {{formatTime(Math.ceil(duration-played))}}</span><span>{{formatTime(duration)}}</span></div>
          </div>
        </div>
        <div class="song-time">
          <div class="time-row"><label>歌曲时长<input v-model="durationDraft" placeholder="分:秒" maxlength="6" :aria-invalid="!!durationError" @change="saveDuration"/></label><button v-if="band.flow==='playing'&&!hasCustomDuration(band.songId)" class="button secondary" @click="songEnded"><Check :size="16"/>刚放完，记录时长</button><small v-else-if="!hasCustomDuration(band.songId)">默认时长</small></div>
          <p v-if="durationError" class="form-error" role="alert">{{durationError}}</p>
        </div>
        <div class="flow-actions">
          <button class="button secondary" :disabled="!canBand('prepare')" @click="askPrepare"><Wand2 :size="18"/>准备</button>
          <button class="button primary" :disabled="!canBand('play')" @click="playBand"><Play :size="18"/>开始演奏</button>
          <button class="button danger-button" :disabled="!canBand('stop')" @click="stopBand()"><CircleStop :size="18"/>停止演奏</button>
          <button class="button secondary" :disabled="!canBand('finish')" @click="askFinish"><Flag :size="18"/>结束演出</button>
        </div>
        <div class="form-info" :class="{warning:recoveryNote}"><Info :size="17"/><p>{{recoveryNote||'状态只表示指令已发出，设备不会回传结果。到歌曲时长后会自动停止，也可以随时点「停止演奏」。'}}</p></div>
      </section>

      <section class="band-card queue-card" aria-labelledby="band-queue-title">
        <div class="band-card-head">
          <div class="section-title"><ListVideo :size="18"/><h2 id="band-queue-title">播放列表</h2><span class="section-count">{{bandQueue.length}}</span></div>
          <div v-if="bandQueue.length" class="queue-tools"><button v-if="band.flow==='playing'" class="text-button" @click="stopBand(true)"><SkipForward :size="15"/>切到下一首</button><button class="text-button danger" @click="clearQueue"><Trash2 :size="15"/>清空</button></div>
        </div>
        <div v-if="nextIn" class="next-notice" role="status"><span>{{nextIn}} 秒后播放「{{songName(bandQueue[0]?.songId??'')}}」</span><button class="text-button" @click="cancelNextSong">取消</button></div>
        <ol v-if="bandQueue.length" class="queue-list"><li v-for="(item,index) in bandQueue" :key="item.key"><span>{{index+1}}</span><strong>{{songName(item.songId)}}</strong><small>{{formatTime(songDuration(item.songId))}}</small><button class="icon-button" :aria-label="`移除${songName(item.songId)}`" @click="unqueueSong(item.key)"><X :size="16"/></button></li></ol>
        <p v-else class="queue-empty">右键点击歌曲（手机长按）即可加入。</p>
      </section>

      <section class="band-card" aria-labelledby="band-link-title">
        <div class="band-card-head">
          <div class="section-title"><Plug :size="18"/><h2 id="band-link-title">USB 连接</h2></div>
          <span class="status-badge" :class="bandConnected?'online':'offline'"><span class="status-dot"></span>{{bandConnected?(band.mode==='webusb'?'已连接 · WebUSB':'已连接 · 串口'):'未连接'}}</span>
        </div>
        <div class="device-form link-form">
          <label>波特率<input v-model.number="band.baud" type="number" inputmode="numeric" min="1200" max="115200" :disabled="bandConnected||band.linking"/></label>
          <label>校正流程状态<select :value="canRestore?band.flow:''" :disabled="!canRestore" @change="onRestore"><option v-if="!canRestore" value="">{{bandConnected?'执行中不可修改':'连接后可修改'}}</option><option v-for="item in RESTING_FLOWS" :key="item" :value="item">{{FLOW_LABELS[item]}}</option></select></label>
        </div>
      </section>

      <section class="band-card" aria-labelledby="band-log-title">
        <div class="band-card-head"><div class="section-title"><ScrollText :size="18"/><h2 id="band-log-title">运行日志</h2></div></div>
        <div ref="logBox" class="band-log" role="log" tabindex="0" aria-labelledby="band-log-title">
          <p v-if="!bandLog.length" class="muted">连接设备后，发出的指令会显示在这里。</p>
          <p v-for="row in bandLog" :key="row.id" :class="{bad:row.bad}"><time>{{row.time}}</time><span>{{row.text}}</span></p>
        </div>
      </section>
    </div>

    <section class="band-card song-card" aria-labelledby="band-song-title">
      <div class="band-card-head">
        <div class="section-title"><ListMusic :size="18"/><h2 id="band-song-title">歌曲</h2><span class="section-count">{{songs.length}}</span></div>
        <label class="search-box"><Search :size="17"/><input v-model="query" placeholder="搜索编号或歌名" aria-label="搜索歌曲"/></label>
      </div>
      <div class="song-list">
        <button v-for="item in songs" :key="item.id" class="song-item" :class="{active:item.id===band.songId}" :aria-pressed="item.id===band.songId" :aria-disabled="songLocked" @click="songLocked||(band.songId=item.id)" @contextmenu.prevent="openMenu(item.id,$event)"><span>{{item.id}}</span><strong>{{item.name}}</strong><small>{{item.drumOnly?'仅架子鼓':`${item.bpm} BPM`}}</small></button>
        <div v-if="!songs.length" class="empty-search"><Search :size="28"/><p>没有找到匹配的歌曲</p><button class="text-button" @click="query=''">清空搜索</button></div>
      </div>
    </section>
  </div>

  <div v-if="menu" ref="menuBox" class="song-menu" role="menu" :aria-label="songName(menu.songId)" :style="{left:`${menu.x}px`,top:`${menu.y}px`}" @contextmenu.prevent>
    <p>{{menu.songId}} {{songName(menu.songId)}}</p>
    <button role="menuitem" @click="addFromMenu('next')"><ListStart :size="16"/>下一首播放</button>
    <button role="menuitem" @click="addFromMenu('last')"><ListEnd :size="16"/>加到列表末尾</button>
  </div>

  <Modal v-if="confirm" :title="confirm.title" @close="confirm=null">
    <p class="confirm-copy">{{confirm.message}}</p>
    <div class="form-actions"><button class="button secondary" @click="confirm=null">取消</button><button class="button" :class="confirm.danger?'danger-button':'primary'" @click="accept">{{confirm.action}}</button></div>
  </Modal>
</template>

<style scoped>
.band-notice{margin-bottom:18px}
.band-title{display:flex;align-items:center;flex-wrap:wrap;gap:12px 18px}
.band-switch{display:flex;gap:4px;padding:4px;border:1px solid var(--border);border-radius:11px;background:#fff}
.band-switch button{min-height:34px;padding:0 14px;border-radius:8px;font-size:13px;color:#607781}
.band-switch button:not(:disabled):hover{color:#12856f}
.band-switch button.active{background:#e8f8f2;color:#12856f;font-weight:600}
.band-switch button:disabled{opacity:.45;cursor:not-allowed}
.form-info p{font-size:12px;line-height:1.7}
.band-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;align-items:start}
.band-column{display:grid;gap:18px;min-width:0}
.band-card{min-width:0;padding:20px;border:1px solid var(--border);border-radius:13px;background:#fff;box-shadow:var(--shadow)}
.band-card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:35px;margin-bottom:16px}
.section-title svg{color:#19ae92}
.status-badge{font-size:11px}
.status-badge.bad{color:#c94c58;background:#fff0f0}
.now-song{display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:14px;border:1px solid #e3f0ea;border-radius:11px;background:#f7fcfa}
.now-name{flex:1;min-width:120px}
.now-name small{display:block;font-size:11px;color:var(--muted)}
.now-name strong{display:block;margin-top:2px;font-size:17px;font-weight:600;overflow-wrap:anywhere}
.now-song dl{display:flex;gap:18px;margin:0}
.now-song dt{font-size:11px;color:var(--muted)}
.now-song dd{margin:2px 0 0;font-size:13px;font-weight:600;font-variant-numeric:tabular-nums}
.flow-actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:14px 0}
.flow-actions .button{min-height:50px;font-size:14px}
.song-time{display:grid;gap:8px;margin-top:12px;font-size:12px;color:#607781}
.time-row{display:flex;align-items:center;flex-wrap:wrap;gap:10px;min-height:36px}
.song-progress{flex:1 0 100%}
.progress-track{height:8px;border-radius:4px;overflow:hidden;background:#e0ecea}
.progress-track i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,#19b99c,#278fea);transform-origin:left}
.live .progress-track i{transition:transform .25s linear}
.progress-time{display:flex;justify-content:space-between;margin-top:7px;font-size:12px;color:#607781;font-variant-numeric:tabular-nums}
.time-row label{display:flex;align-items:center;gap:8px}
.time-row input{width:76px;height:36px;padding:0 10px;border:1px solid #e2eaee;border-radius:8px;background:#fbfdfe;color:#536f7b;font-size:13px}
.time-row .button{min-height:36px;padding:6px 12px}
.time-row small{font-size:11px;color:var(--muted)}
.queue-tools{display:flex;gap:16px}
.next-notice{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px;padding:9px 12px;border-radius:9px;background:#fff6e4;color:#94702a;font-size:12px}
.queue-list{display:grid;gap:6px;max-height:230px;margin:0;padding:0;overflow:auto;list-style:none}
.queue-list li{display:flex;align-items:center;gap:10px;padding:4px 6px 4px 12px;border:1px solid #eef2f4;border-radius:9px;background:#fbfdfd;font-size:12px}
.queue-list li>span,.queue-list small{color:#8c9ca8;font-variant-numeric:tabular-nums}
.queue-list strong{flex:1;min-width:0;font-weight:500;overflow-wrap:anywhere}
.queue-list small{font-size:11px}
.queue-empty{font-size:12px;color:var(--muted)}
.song-menu{position:fixed;z-index:40;width:182px;padding:6px;border:1px solid var(--border);border-radius:11px;background:#fff;box-shadow:0 12px 34px #22384426}
.song-menu p{padding:6px 10px;font-size:11px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.song-menu button{display:flex;align-items:center;gap:9px;width:100%;min-height:38px;padding:0 10px;border-radius:8px;font-size:13px;text-align:left}
.song-menu button:hover,.song-menu button:focus-visible{outline:none;background:#e8f8f2;color:#12856f}
.button:disabled,.song-item[aria-disabled=true]{cursor:not-allowed}
.button:disabled{opacity:.45;transform:none;box-shadow:none}
.link-form{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.link-form label{min-width:0}
.band-log{height:190px;overflow:auto;padding:12px 14px;border:1px solid #eef2f4;border-radius:9px;background:#fbfdfd;font-size:12px;line-height:1.8;color:#536f7b}
.band-log p{display:flex;gap:10px;overflow-wrap:anywhere}
.band-log time{flex:none;color:#8c9ca8;font-variant-numeric:tabular-nums}
.band-log .bad{color:#c94c58}
.song-list{display:grid;grid-template-columns:1fr 1fr;align-content:start;gap:8px;max-height:640px;overflow:auto;padding:2px}
.song-item{display:flex;align-items:center;gap:9px;min-width:0;min-height:44px;padding:8px 11px;border:1px solid #eef2f4;border-radius:9px;background:#fbfdfd;text-align:left;font-size:12px;transition:border-color .2s,background .2s}
.song-item>span{color:#8c9ca8;font-variant-numeric:tabular-nums}
.song-item strong{flex:1;min-width:0;font-weight:500;overflow-wrap:anywhere}
.song-item small{flex:none;font-size:10px;color:#8c9ca8}
.song-item[aria-disabled=true]:not(.active){opacity:.6}
.song-item{-webkit-touch-callout:none;user-select:none}
.song-item:not([aria-disabled=true]):hover{border-color:#b9ded5}
.song-item.active{border-color:#75cbb8;background:#e8f8f2;color:#12856f;opacity:1}
.song-item:focus-visible{outline-offset:-2px}
.confirm-copy{margin-bottom:22px;font-size:13px;line-height:1.9;color:#607781}
@media(max-width:1000px){.song-list{grid-template-columns:1fr}}
@media(max-width:800px){.band-layout{grid-template-columns:minmax(0,1fr)}.band-column{display:contents}.band-card{order:3}.flow-card,.queue-card{order:1}.song-card{order:2}.song-list{grid-template-columns:1fr 1fr;max-height:340px}}
@media(max-width:540px){.band-layout{gap:14px}.band-card{padding:16px 14px}.song-list{grid-template-columns:1fr}.search-box input{font-size:12px}}
</style>
