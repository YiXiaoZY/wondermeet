<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref} from 'vue'
import {ArrowRightToLine,BluetoothOff,LoaderCircle,Music2,Pause,Play,Repeat,Repeat1,Search,Shuffle,SkipBack,SkipForward,Square,Trash2,TriangleAlert,Upload,Volume1,Volume2} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {api,apiBase} from '../api'

type Kind='music'|'effect'
type Mode='order'|'loop'|'one'|'shuffle'
type Track={name:string;size:number;duration:number|null}
type PlayerState={device:string;device_connected:boolean;status:'playing'|'paused'|'stopped';track:string|null;position:number;duration:number;volume:number|null;mode:Mode;message:string;tracks:Track[];effect:string|null;effects:Track[]}
type MusicView={configured:boolean;online:boolean;last_seen_at:string|null;state:PlayerState|null}

const AUDIO=['.mp3','.wav','.flac','.m4a','.wma','.aac'],MAX_MB=200
const MODES:{id:Mode;label:string;icon:typeof Repeat}[]=[
  {id:'loop',label:'列表循环',icon:Repeat},{id:'one',label:'单曲循环',icon:Repeat1},
  {id:'shuffle',label:'随机播放',icon:Shuffle},{id:'order',label:'顺序播放，放完停止',icon:ArrowRightToLine},
]
const view=ref<MusicView|null>(null),loadError=ref(''),actionError=ref(''),busy=ref(''),query=ref('')
const removing=ref<{track:Track;kind:Kind}|null>(null),picker=ref<HTMLInputElement>(),uploadKind=ref<Kind>('music')
const upload=ref<{name:string;percent:number;index:number;total:number}|null>(null)
// 拖动滑块期间显示本地值，松手后才以播放端状态为准。
const seekDraft=ref<number|null>(null),volumeDraft=ref<number|null>(null)
const receivedAt=ref(0),clock=ref(0)

const state=computed(()=>view.value?.state??null)
const online=computed(()=>!loadError.value&&!!view.value?.online)
const ready=computed(()=>online.value&&!!state.value?.device_connected)
const playing=computed(()=>online.value&&state.value?.status==='playing')
const tracks=computed(()=>state.value?.tracks??[])
const effects=computed(()=>state.value?.effects??[])
const shown=computed(()=>{const key=query.value.trim().toLowerCase();return tracks.value.filter(item=>item.name.toLowerCase().includes(key))})
const mode=computed(()=>MODES.find(item=>item.id===state.value?.mode)??MODES[0])
const length=computed(()=>state.value?.duration??0)
const position=computed(()=>{
  if(seekDraft.value!==null)return seekDraft.value
  const base=state.value?.position??0
  const now=playing.value?base+Math.max(0,clock.value-receivedAt.value)/1000:base
  return length.value?Math.min(now,length.value):now
})
// Windows 把蓝牙功放显示成“耳机 (SH-7600)”，界面只留设备名。
const output=computed(()=>/\(([^()]+)\)$/.exec(state.value?.device??'')?.[1]??state.value?.device??'')
const volume=computed(()=>volumeDraft.value??state.value?.volume??0)
const connection=computed(()=>{
  if(loadError.value)return {tone:'bad',text:'平台连接中断'}
  if(!view.value)return {tone:'offline',text:'正在连接'}
  if(!view.value.configured)return {tone:'offline',text:'尚未配置'}
  if(!online.value)return {tone:'offline',text:'功放电脑未连接'}
  return ready.value?{tone:'online',text:'功放已连接'}:{tone:'stale',text:'功放蓝牙未连接'}
})
const notice=computed(()=>{
  if(actionError.value)return actionError.value
  if(loadError.value)return loadError.value
  if(!view.value)return ''
  if(!view.value.configured)return '平台还没有配置播放端密钥，请联系管理员。'
  if(!online.value)return '请确认功放电脑已开机并登录 Windows，连接后会自动恢复。'
  return state.value?.message||(ready.value?'':'请打开功放并切到蓝牙输入，在功放电脑上连接 '+(output.value||'功放')+'。')
})

const title=(name:string)=>name.replace(/\.[^.]+$/,'')
const time=(value:number|null|undefined)=>{if(value==null||!Number.isFinite(value))return '--:--';const s=Math.floor(value);return `${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`}
const megabytes=(bytes:number)=>`${(bytes/1048576).toFixed(1)} MB`

let sequence=0
function accept(next:MusicView){view.value=next;receivedAt.value=clock.value=Date.now();loadError.value=''}
async function refresh(){
  const current=++sequence
  try{const next=await api<MusicView>('/music');if(current===sequence)accept(next)}
  catch(e){if(current===sequence)loadError.value=(e as Error).message||'无法连接平台'}
}
async function request(key:string,run:()=>Promise<MusicView>){
  busy.value=key;actionError.value=''
  try{const next=await run();sequence++;accept(next);return true}
  catch(e){actionError.value=(e as Error).message;void refresh();return false}
  finally{if(busy.value===key)busy.value=''}
}
const send=(action:string,body:object={})=>request(action,()=>api<MusicView>('/music/command',{method:'POST',body:JSON.stringify({action,...body})}))
function toggle(){void send(playing.value?'pause':'play')}
function pick(track:Track){
  if(state.value?.track===track.name&&state.value.status!=='stopped')toggle()
  else void send('play',{track:track.name})
}
function playEffect(track:Track){void send(state.value?.effect===track.name?'effect_stop':'effect',state.value?.effect===track.name?{}:{track:track.name})}
function choose(kind:Kind){uploadKind.value=kind;picker.value?.click()}
function nextMode(){const index=MODES.indexOf(mode.value);void send('mode',{mode:MODES[(index+1)%MODES.length].id})}
async function seek(){if(seekDraft.value===null)return;await send('seek',{position:seekDraft.value});seekDraft.value=null}
async function setVolume(){
  if(volumeDraft.value===null)return
  const value=volumeDraft.value
  await send('volume',{volume:value})
  if(volumeDraft.value===value)volumeDraft.value=null
}
async function remove(){
  const item=removing.value
  if(item&&await request('delete',()=>api<MusicView>(`/music/tracks/${encodeURIComponent(item.track.name)}?kind=${item.kind}`,{method:'DELETE'})))removing.value=null
}
function put(file:File,kind:Kind,report:(percent:number)=>void){
  return new Promise<MusicView>((resolve,reject)=>{
    const xhr=new XMLHttpRequest()
    xhr.open('POST',`${apiBase()}/api/v1/music/tracks?kind=${kind}&name=${encodeURIComponent(file.name)}`)
    xhr.setRequestHeader('Content-Type','application/octet-stream')
    xhr.upload.onprogress=event=>{if(event.lengthComputable)report(Math.round(event.loaded/event.total*100))}
    xhr.onerror=()=>reject(new Error('上传中断，请检查网络后重试'))
    xhr.onload=()=>{
      let data:{detail?:unknown}={}
      try{data=JSON.parse(xhr.responseText)}catch{}
      if(xhr.status===201)resolve(data as unknown as MusicView)
      else reject(new Error(typeof data.detail==='string'?data.detail:'上传失败，请稍后重试'))
    }
    xhr.send(file)
  })
}
async function uploadFiles(event:Event){
  const input=event.target as HTMLInputElement,files=[...(input.files??[])],kind=uploadKind.value,failed:string[]=[]
  input.value='';actionError.value=''
  for(const [index,file] of files.entries()){
    upload.value={name:file.name,percent:0,index:index+1,total:files.length}
    try{
      if(!AUDIO.some(ext=>file.name.toLowerCase().endsWith(ext)))throw new Error('不支持的文件格式')
      if(file.size>MAX_MB*1048576)throw new Error(`超过 ${MAX_MB} MB`)
      const next=await put(file,kind,percent=>{if(upload.value)upload.value.percent=percent})
      sequence++;accept(next)
    }catch(e){failed.push(`${file.name}：${(e as Error).message}`)}
  }
  upload.value=null
  if(failed.length)actionError.value=`有 ${failed.length} 个文件没有上传成功。${failed.join('；')}`
}

let poll:ReturnType<typeof setInterval>,tick:ReturnType<typeof setInterval>
onMounted(async()=>{
  await refresh();await nextTick()
  poll=setInterval(()=>{if(!document.hidden&&!busy.value)void refresh()},1000)
  tick=setInterval(()=>{clock.value=Date.now()},250)
})
onUnmounted(()=>{clearInterval(poll);clearInterval(tick)})
</script>

<template>
  <div class="music-page">
    <div class="page-heading"><h1>功放音乐</h1><span class="status-badge connection" :class="connection.tone"><span class="status-dot"></span>{{connection.text}}</span></div>

    <section class="player" aria-label="播放器">
      <div class="now">
        <span class="cover" :class="{live:playing}"><Music2 :size="30" stroke-width="1.6"/></span>
        <div class="now-text"><h2>{{state?.track?title(state.track):'还没有播放歌曲'}}</h2><p>{{playing?'正在播放':state?.status==='paused'?'已暂停':'已停止'}}<template v-if="state?.device"> · {{output}}</template></p></div>
      </div>
      <div class="progress">
        <span>{{time(position)}}</span>
        <input type="range" min="0" :max="Math.max(1,Math.floor(length))" step="1" :value="Math.floor(position)" :disabled="!online||!state?.track||!length" :style="{'--fill':length?position/length*100+'%':'0%'}" aria-label="播放进度" :aria-valuetext="`${time(position)}，共 ${time(length)}`" @input="seekDraft=Number(($event.target as HTMLInputElement).value)" @change="seek"/>
        <span>{{time(length)}}</span>
      </div>
      <div class="controls">
        <button class="mode" :disabled="!online" :aria-label="`播放模式：${mode.label}，点击切换`" :title="mode.label" @click="nextMode"><component :is="mode.icon" :size="20"/><span>{{mode.label.split('，')[0]}}</span></button>
        <div class="transport">
          <button class="round" aria-label="上一首" :disabled="!ready||!tracks.length||!!busy" @click="send('previous')"><SkipBack :size="22"/></button>
          <button class="round main" :aria-label="playing?'暂停':'播放'" :disabled="!ready||!tracks.length||!!busy" @click="toggle"><LoaderCircle v-if="busy==='play'||busy==='pause'" :size="26" class="spinning"/><Pause v-else-if="playing" :size="26"/><Play v-else :size="26" class="play-icon"/></button>
          <button class="round" aria-label="下一首" :disabled="!ready||!tracks.length||!!busy" @click="send('next')"><SkipForward :size="22"/></button>
        </div>
        <label class="volume"><component :is="volume>50?Volume2:Volume1" :size="20"/><input type="range" min="0" max="100" step="1" :value="volume" :disabled="!ready" :style="{'--fill':volume+'%'}" aria-label="功放音量" @input="volumeDraft=Number(($event.target as HTMLInputElement).value)" @change="setVolume"/><output>{{ready?volume+'%':'--'}}</output></label>
      </div>
      <p v-if="notice" class="notice" :class="{bad:!!actionError||!!loadError}" role="status"><TriangleAlert v-if="actionError||loadError" :size="17"/><BluetoothOff v-else :size="17"/><span>{{notice}}</span></p>
    </section>

    <input ref="picker" type="file" multiple hidden :accept="AUDIO.join(',')" @change="uploadFiles"/>
    <div v-if="upload" class="uploading" role="status"><LoaderCircle :size="17" class="spinning"/><span class="upload-name">{{upload.name}}</span><span>{{upload.percent<100?upload.percent+'%':'正在传到功放电脑'}}<template v-if="upload.total>1">（{{upload.index}}/{{upload.total}}）</template></span></div>

    <section class="effects" aria-labelledby="effects-title">
      <div class="section-toolbar">
        <div class="section-title"><h2 id="effects-title">音效</h2><span class="section-count">{{effects.length}}</span><span class="hint">和音乐同时播放，不参与循环</span></div>
        <div class="list-tools"><button class="button secondary" :disabled="!online||!!upload" @click="choose('effect')"><Upload :size="17"/>上传音效</button></div>
      </div>
      <ul v-if="effects.length" class="effect-grid">
        <li v-for="item in effects" :key="item.name" :class="{live:item.name===state?.effect}">
          <button class="effect" :disabled="!ready||!!busy" :aria-label="`${item.name===state?.effect?'停止':'播放'}音效 ${title(item.name)}`" @click="playEffect(item)"><Square v-if="item.name===state?.effect" :size="17"/><Play v-else :size="17"/><span class="name">{{title(item.name)}}</span><span class="length">{{time(item.duration)}}</span></button>
          <button class="icon-button" :disabled="!online||!!busy" :aria-label="`删除音效 ${title(item.name)}`" @click="actionError='';removing={track:item,kind:'effect'}"><Trash2 :size="17"/></button>
        </li>
      </ul>
      <p v-else class="no-effects">{{online?'还没有音效，可以上传掌声、欢呼等短音频。':'功放电脑连接后，这里会显示音效。'}}</p>
    </section>

    <div class="section-toolbar">
      <div class="section-title"><h2>音乐</h2><span class="section-count">{{tracks.length}}</span></div>
      <div class="list-tools">
        <label v-if="tracks.length" class="search-box"><Search :size="17"/><input v-model="query" placeholder="搜索歌曲" aria-label="搜索歌曲"/></label>
        <button class="button primary" :disabled="!online||!!upload" @click="choose('music')"><Upload :size="17"/>上传歌曲</button>
      </div>
    </div>

    <ol v-if="shown.length" class="tracks">
      <li v-for="(track,index) in shown" :key="track.name" :class="{current:track.name===state?.track}">
        <button class="track" :disabled="!ready||!!busy" :aria-label="`${track.name===state?.track&&playing?'暂停':'播放'} ${title(track.name)}`" @click="pick(track)">
          <span class="index"><Pause v-if="track.name===state?.track&&playing" :size="17"/><Play v-else-if="track.name===state?.track" :size="17"/><template v-else>{{index+1}}</template></span>
          <span class="name">{{title(track.name)}}</span><span class="size">{{megabytes(track.size)}}</span><span class="length">{{time(track.duration)}}</span>
        </button>
        <button class="icon-button" :disabled="!online||!!busy" :aria-label="`删除 ${title(track.name)}`" @click="actionError='';removing={track,kind:'music'}"><Trash2 :size="17"/></button>
      </li>
    </ol>
    <div v-else class="empty-state"><Music2 :size="30" stroke-width="1.5"/><h3>{{query.trim()?'没有找到这首歌':'还没有歌曲'}}</h3><p>{{query.trim()?'换个关键词试试。':online?'上传歌曲，或直接把文件放进功放电脑的音乐文件夹。':'功放电脑连接后，这里会显示它的歌曲。'}}</p></div>

    <Modal v-if="removing" :title="removing.kind==='effect'?'删除音效':'删除歌曲'" @close="removing=null">
      <p class="confirm-text">确定删除「{{title(removing.track.name)}}」吗？文件会移到功放电脑的回收站。<template v-if="removing.kind==='music'&&removing.track.name===state?.track&&playing">这首歌正在播放，删除后会停止。</template></p>
      <p v-if="actionError" class="notice bad" role="alert"><TriangleAlert :size="17"/><span>{{actionError}}</span></p>
      <div class="confirm-actions"><button class="button secondary" @click="removing=null">取消</button><button class="button delete" :disabled="busy==='delete'" @click="remove"><Trash2 :size="16"/>删除</button></div>
    </Modal>
  </div>
</template>

<style scoped>
.music-page{max-width:920px;margin:0 auto}
.page-heading{display:flex;align-items:center;justify-content:space-between;gap:12px}
.connection{font-size:13px;padding:7px 11px;border-radius:8px}
.connection.online{color:#14795f}.connection.stale{color:#8a6412}.connection.offline{color:#5f707c}.connection.bad{color:#ad3524;background:#fff0eb}
.player{background:#fff;border:1px solid var(--border);border-radius:16px;padding:26px 28px;margin-bottom:32px}
.now{display:flex;align-items:center;gap:18px;min-width:0}
.cover{width:68px;height:68px;flex-shrink:0;border-radius:14px;display:grid;place-items:center;background:#eaf3fb;color:#4f7fa8}
.cover.live{background:#2387e8;color:#fff}
.now-text{min-width:0}
.now-text h2{font-size:21px;font-weight:600;line-height:1.35;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.now-text p{font-size:13px;color:#667985;margin-top:4px}
.progress{display:flex;align-items:center;gap:13px;margin:22px 0 14px;font-size:13px;color:#667985;font-variant-numeric:tabular-nums}
.progress span{min-width:36px}.progress span:last-child{text-align:right}
input[type=range]{appearance:none;flex:1;min-width:0;width:100%;height:28px;margin:0;background:transparent;cursor:pointer;--fill:0%}
input[type=range]::-webkit-slider-runnable-track{height:6px;border-radius:3px;background:linear-gradient(90deg,#2387e8 var(--fill),#dfe8ee var(--fill))}
input[type=range]::-moz-range-track{height:6px;border-radius:3px;background:linear-gradient(90deg,#2387e8 var(--fill),#dfe8ee var(--fill))}
input[type=range]::-webkit-slider-thumb{appearance:none;width:18px;height:18px;margin-top:-6px;border-radius:50%;background:#fff;border:2px solid #2387e8}
input[type=range]::-moz-range-thumb{width:14px;height:14px;border-radius:50%;background:#fff;border:2px solid #2387e8}
input[type=range]:focus-visible{outline:3px solid #7adbc8;outline-offset:2px;border-radius:6px;box-shadow:none}
input[type=range]:disabled{cursor:default;opacity:.45}
.controls{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:16px}
.mode{justify-self:start;display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:0 10px;margin-left:-10px;border-radius:10px;font-size:13px;color:#4b616d}
.mode:hover:not(:disabled){background:#f0f5f8}
.transport{display:flex;align-items:center;gap:12px}
.round{width:48px;height:48px;border-radius:50%;display:grid;place-items:center;color:#32505e}
.round:hover:not(:disabled){background:#eef4f8}
.round.main{width:64px;height:64px;background:#2387e8;color:#fff}
.round.main:hover:not(:disabled){background:#1a78d3}
.round:disabled,.mode:disabled{cursor:default;opacity:.45}
.play-icon{margin-left:3px}
.volume{display:flex;align-items:center;gap:10px;justify-self:end;width:100%;max-width:220px;color:#4b616d;font-size:13px}
.volume output{min-width:38px;text-align:right;font-variant-numeric:tabular-nums}
.notice{display:flex;align-items:flex-start;gap:9px;margin-top:18px;padding:11px 13px;border-radius:10px;background:#fff8e8;color:#765712;font-size:13px;line-height:1.55;overflow-wrap:anywhere}
.notice svg{flex-shrink:0;margin-top:2px}.notice.bad{background:#fff0eb;color:#9c3222}
.section-title{display:flex;align-items:center;gap:9px}.section-title h2{font-size:17px}
.section-count{font-size:12px;color:#5f707c}
.list-tools{display:flex;align-items:center;gap:10px}
.list-tools .button{font-size:13px}
.uploading{display:flex;align-items:center;gap:10px;padding:12px 15px;margin-bottom:12px;border-radius:10px;background:#eaf3fb;color:#2b5f8c;font-size:13px}
.upload-name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.effects{margin-bottom:32px}
.hint{font-size:13px;color:#667985}
.no-effects{font-size:13px;color:#667985;padding:16px 18px;background:#fff;border:1px solid var(--border);border-radius:12px}
.effect-grid{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.effect-grid li{display:flex;align-items:center;min-width:0;padding-right:6px;background:#fff;border:1px solid var(--border);border-radius:12px;overflow:hidden}
.effect-grid li.live{background:#2387e8;border-color:#2387e8;color:#fff}
.effect{flex:1;min-width:0;min-height:56px;display:flex;align-items:center;gap:11px;padding:0 6px 0 16px;text-align:left;font-size:14px}
.effect:disabled{cursor:default;opacity:.7}.effect:focus-visible{outline-offset:-3px}
.effect svg{flex-shrink:0}.effect-grid li:not(.live) .effect svg{color:#2387e8}
.effect-grid li:not(.live):hover{border-color:#a9cdee}
.effect-grid .icon-button{width:40px;height:44px;color:#748690}.live .length,.live .icon-button{color:#fff!important}
.tracks{list-style:none;margin:0;padding:0;background:#fff;border:1px solid var(--border);border-radius:14px;overflow:hidden}
.tracks li{display:flex;align-items:center;padding-right:10px;border-top:1px solid #f0f4f6}
.tracks li:first-child{border-top:0}
.tracks li.current{background:#f0f7fe}
.track{flex:1;min-width:0;display:flex;align-items:center;gap:14px;min-height:54px;padding:0 12px 0 18px;text-align:left;font-size:14px}
.track:hover:not(:disabled){background:#f6fafc}.current .track:hover:not(:disabled){background:#e6f1fc}
.track:disabled{cursor:default;opacity:.7}
.track:focus-visible{outline-offset:-3px}
.index{width:24px;color:#667985;font-variant-numeric:tabular-nums}
.name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.current .name,.current .index{color:#1569bd;font-weight:600}
.size,.length{color:#667985;font-size:13px;font-variant-numeric:tabular-nums}.length{min-width:42px;text-align:right}
.tracks .icon-button{width:44px;height:44px;color:#748690}.tracks .icon-button:hover:not(:disabled){color:#b23c2b;background:#fff0eb}
.empty-state{min-height:220px;color:#667985}.empty-state p{font-size:13px}
.confirm-text{font-size:14px;line-height:1.7;overflow-wrap:anywhere}
.confirm-actions{display:flex;justify-content:flex-end;gap:10px;margin-top:22px}
.button.delete{background:#c2412d;color:#fff}
.spinning{animation:music-spin 1s linear infinite}
@keyframes music-spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.spinning{animation:none}}
@media (max-width:680px){
  .player{padding:20px 18px}
  .controls{grid-template-columns:1fr;justify-items:center;gap:12px}
  .transport{order:-1}.volume{max-width:none;justify-self:stretch}.mode{justify-self:center;margin:0}
  .section-toolbar{flex-direction:column;align-items:stretch}.list-tools{justify-content:space-between}.list-tools .search-box{flex:1;min-width:0}
  .size{display:none}.track{padding-left:14px;gap:10px}
}
</style>
