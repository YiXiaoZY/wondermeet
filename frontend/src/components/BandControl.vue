<script setup lang="ts">
import {computed,nextTick,onMounted,ref,watch} from 'vue'
import {CircleStop,Flag,Info,ListMusic,LoaderCircle,Music,Play,Plug,Radio,ScrollText,Search,TriangleAlert,Unplug,Wand2} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {BAND_SONGS} from '../band/songs'
import {isAndroid,linkSupported} from '../band/link'
import {FLOW_LABELS,RESTING_FLOWS,band,bandConnected,bandLog,canBand,connectBand,disconnectBand,finishBand,playBand,prepareBand,restoreBandFlow,stopBand} from '../band/show'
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

const song=computed(()=>BAND_SONGS.find(item=>item.id===band.songId)??BAND_SONGS[0])
const songs=computed(()=>{const key=query.value.trim().toLowerCase();return BAND_SONGS.filter(item=>`${item.id} ${item.name}`.toLowerCase().includes(key))})
const songLocked=computed(()=>['preparing','playing','stopping','stop_failed','finishing','finish_failed'].includes(band.flow))
const flowTone=computed(()=>band.flow==='ready'||band.flow==='finished'?'online':band.flow.endsWith('_failed')?'bad':band.flow==='idle'||band.flow==='disconnected'?'offline':'stale')
const recoveryNote=computed(()=>bandConnected.value?'':RECOVERY_NOTES[band.recovery])
const canRestore=computed(()=>bandConnected.value&&!band.linking&&RESTING_FLOWS.includes(band.flow as RestingFlow))
const unsupported=computed(()=>{
  if(linkSupported)return ''
  if(window.isSecureContext)return '当前浏览器不支持 USB 串口，请使用电脑版 Chrome / Edge，或安卓版 Chrome。'
  return isAndroid
    ?'浏览器只在 HTTPS 页面开放 USB，当前地址无法连接。请改用 HTTPS 地址，或在插着无线模块的电脑上操作。'
    :`浏览器只在本机地址或 HTTPS 页面开放 USB。WonderMeet 装在插着无线模块的这台电脑上时，请改用 http://localhost:${location.port||'80'} 打开。`
})

function askPrepare(){confirm.value={title:'确认准备',message:'请确认机器人周围无人，且吉他机器人双臂已被安全扶稳。继续后将执行准备动作。',action:'开始准备',run:prepareBand}}
function askFinish(){confirm.value={title:'确认结束',message:'将停止全部设备，并让机器人回收归位。确认结束本次演出？',action:'确认结束',danger:true,run:finishBand}}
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
    <div><h1>乐队控制</h1></div>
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
          <dl><div><dt>编号</dt><dd>{{song.id}}</dd></div><div><dt>BPM</dt><dd>{{song.bpm}}</dd></div><div><dt>进奏</dt><dd>{{song.delay/1000}} 秒</dd></div></dl>
        </div>
        <div class="flow-actions">
          <button class="button secondary" :disabled="!canBand('prepare')" @click="askPrepare"><Wand2 :size="18"/>准备</button>
          <button class="button primary" :disabled="!canBand('play')" @click="playBand"><Play :size="18"/>开始演奏</button>
          <button class="button danger-button" :disabled="!canBand('stop')" @click="stopBand"><CircleStop :size="18"/>停止演奏</button>
          <button class="button secondary" :disabled="!canBand('finish')" @click="askFinish"><Flag :size="18"/>结束演出</button>
        </div>
        <div class="form-info" :class="{warning:recoveryNote}"><Info :size="17"/><p>{{recoveryNote||'状态只表示指令已发出，设备不会回传结果。歌曲放完后请点「停止演奏」。'}}</p></div>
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
        <button v-for="item in songs" :key="item.id" class="song-item" :class="{active:item.id===band.songId}" :aria-pressed="item.id===band.songId" :disabled="songLocked" @click="band.songId=item.id"><span>{{item.id}}</span><strong>{{item.name}}</strong><small>{{item.bpm}} BPM</small></button>
        <div v-if="!songs.length" class="empty-search"><Search :size="28"/><p>没有找到匹配的歌曲</p><button class="text-button" @click="query=''">清空搜索</button></div>
      </div>
    </section>
  </div>

  <Modal v-if="confirm" :title="confirm.title" @close="confirm=null">
    <p class="confirm-copy">{{confirm.message}}</p>
    <div class="form-actions"><button class="button secondary" @click="confirm=null">取消</button><button class="button" :class="confirm.danger?'danger-button':'primary'" @click="accept">{{confirm.action}}</button></div>
  </Modal>
</template>

<style scoped>
.band-notice{margin-bottom:18px}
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
.button:disabled,.song-item:disabled{cursor:not-allowed}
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
.song-item:not(:disabled):hover{border-color:#b9ded5}
.song-item.active{border-color:#75cbb8;background:#e8f8f2;color:#12856f;opacity:1}
.song-item:focus-visible{outline-offset:-2px}
.confirm-copy{margin-bottom:22px;font-size:13px;line-height:1.9;color:#607781}
@media(max-width:1000px){.song-list{grid-template-columns:1fr}}
@media(max-width:800px){.band-layout{grid-template-columns:minmax(0,1fr)}.band-column{display:contents}.band-card{order:3}.flow-card{order:1}.song-card{order:2}.song-list{grid-template-columns:1fr 1fr;max-height:340px}}
@media(max-width:540px){.band-layout{gap:14px}.band-card{padding:16px 14px}.song-list{grid-template-columns:1fr}.search-box input{font-size:12px}}
</style>
