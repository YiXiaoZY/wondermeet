<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import type {Component} from 'vue'
import {ArrowDown,ArrowLeft,ArrowRight,ArrowUp,CircleStop,Gamepad2,Keyboard,LoaderCircle,Lock,Move3d,OctagonX,PersonStanding,RotateCcw,RotateCw,ShieldAlert,ShieldCheck,Unlock,Video} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {api,apiBase} from '../api'
import type {ControlCommandResult,ControlSession,ControlStatus,Robot} from '../api'

type Direction='forward'|'backward'|'left'|'right'|'turn_left'|'turn_right'
type RobotState='stand'|'unlock'|'lock'|'crouch'

const props=defineProps<{robot:Robot}>()
const emit=defineEmits<{(e:'close'):void}>()

const status=ref<ControlStatus|null>(null),session=ref<ControlSession|null>(null)
const statusLoading=ref(true),busy=ref(false),sendingState=ref(false),error=ref(''),hint=ref('')
const activeDirection=ref<Direction|null>(null),remaining=ref(0)

let expiresAt=0,moveTimer:ReturnType<typeof setInterval>|undefined,heartbeatTimer:ReturnType<typeof setInterval>|undefined,leaseTimer:ReturnType<typeof setInterval>|undefined
let moveInFlight=false,stopQueued=false,stopInFlight=false,lastSentDirection:Direction|null=null

const capabilities=computed(()=>status.value?.capabilities??null)
const states=computed(()=>status.value?.capabilities?.states||[])
const actions=computed(()=>status.value?.capabilities?.actions??[])
// Actions are grouped by the robot mode they need: K1 can only get up while
// damped/prepared, everything else expects walking mode.
const prepareActions=computed(()=>actions.value.filter(item=>item.mode==='prepare'))
const walkingActions=computed(()=>actions.value.filter(item=>item.mode!=='prepare'))
const sendingAction=ref(false)
function actionLabel(id:string){
  return actions.value.find(item=>item.id===id)?.label??id
}
const otherSession=computed(()=>status.value?.session&&!session.value?status.value.session:null)
const canTakeover=computed(()=>!!status.value?.enabled&&!!status.value?.online&&!status.value?.session)
const headline=computed(()=>{
  if(session.value)return status.value?.enabled?'接管中':'控制通道已断开'
  if(otherSession.value)return '已被接管'
  if(!status.value?.enabled)return '暂不可用'
  return status.value.online?'可以接管':'机器人离线'
})
const detail=computed(()=>session.value?`${session.value.operator} · 松开按键即停止`:otherSession.value?`${otherSession.value.operator} · 剩余 ${otherSession.value.remaining_seconds} 秒`:status.value?.reason||'控制通道已就绪')
const stateClass=computed(()=>session.value?(status.value?.enabled?'is-live':'is-blocked'):status.value?.enabled?(status.value.online?'is-ready':'is-blocked'):'is-blocked')
const moveBusy=computed(()=>!session.value||!status.value?.enabled)

const directionLabels:Record<Direction,string>={forward:'前进',backward:'后退',left:'左移',right:'右移',turn_left:'左转',turn_right:'右转'}
const stateLabels:Record<RobotState,string>={stand:'站立',unlock:'解锁',lock:'锁定',crouch:'蹲下'}
// 图标跟着状态走：后端决定有哪些状态和顺序，这里只负责画。
const stateIcons:Record<string,Component>={stand:PersonStanding,unlock:Unlock,lock:Lock,crouch:ArrowDown}
const keyMap:Record<string,Direction>={w:'forward',s:'backward',a:'left',d:'right',q:'turn_left',e:'turn_right'}

function operatorName(){return (localStorage.getItem('wm-user')||'本机操作员').trim().slice(0,32)}
function errorText(value:unknown){return value instanceof Error?value.message:'控制指令发送失败'}
// The backend owns the wording per brand (K1 calls the same three keys 准备 /
// 行走模式 / 阻尼), so the fallback table only covers brands that omit it.
function stateLabel(state:string){return capabilities.value?.state_labels?.[state]??stateLabels[state as RobotState]??state}
// 遥控器按键提示由后端下发（K1：L2 + Start 准备 / R2 + A 行走 / L2 + Back 阻尼），
// 没有提供就不显示，前端不写死任何品牌的按键。
function stateKey(state:string){return capabilities.value?.state_keys?.[state]??''}
const stateHint=computed(()=>{const labels=states.value.map(state=>stateLabel(state));return labels.length?labels.join(' / '):'该设备没有可用的状态按键'})
const walkingLabel=computed(()=>states.value.includes('unlock')?stateLabel('unlock'):'')
const moveHint=computed(()=>{
  if(!session.value)return '接管后可操作'
  if(activeDirection.value)return `正在执行：${directionLabels[activeDirection.value]}`
  return walkingLabel.value?`按住 W/A/S/D 移动 · 移动前需先切到「${walkingLabel.value}」`:'按住 W/A/S/D 或点击方向键'
})

async function reloadStatus(){
  statusLoading.value=true
  try{status.value=await api<ControlStatus>(`/robots/${props.robot.id}/control`)}
  catch(e){error.value=errorText(e)}
  finally{statusLoading.value=false}
}

function startLease(lease:{expires_at:string;lease_seconds?:number}){
  const parsed=Date.parse(lease.expires_at)
  expiresAt=Number.isFinite(parsed)?parsed:Date.now()+(lease.lease_seconds||15)*1000
  remaining.value=Math.max(0,Math.ceil((expiresAt-Date.now())/1000))
  clearInterval(leaseTimer)
  leaseTimer=setInterval(()=>{
    remaining.value=Math.max(0,Math.ceil((expiresAt-Date.now())/1000))
    if(remaining.value<=0&&session.value){
      cleanupTimers()
      session.value=null
      error.value='接管已过期，请重新接管'
      void reloadStatus()
    }
  },1000)
  clearInterval(heartbeatTimer)
  heartbeatTimer=setInterval(()=>{void heartbeat()},5000)
}

async function heartbeat(){
  const current=session.value
  if(!current)return
  try{
    const result=await api<ControlSession>(`/robots/${props.robot.id}/control/heartbeat`,{method:'POST',body:JSON.stringify({session_id:current.session_id})})
    session.value={...current,...result}
    startLease(result)
  }catch(e){
    stopMovement()
    cleanupTimers()
    session.value=null
    error.value=`接管已结束：${errorText(e)}`
    void reloadStatus()
  }
}

async function takeover(){
  if(busy.value||!canTakeover.value)return
  busy.value=true;error.value='';hint.value=''
  try{
    const result=await api<ControlSession>(`/robots/${props.robot.id}/control/takeover`,{method:'POST',body:JSON.stringify({operator:operatorName()})})
    session.value=result
    if(status.value)status.value={...status.value,session:{operator:result.operator,expires_at:result.expires_at,remaining_seconds:result.remaining_seconds}}
    startLease(result)
    hint.value='接管成功：按住 W/A/S/D 移动，Q/E 转向'
  }catch(e){
    error.value=errorText(e)
    await reloadStatus()
  }finally{busy.value=false}
}

async function sendCommand(action:'move'|'stop'|'state'|'action',payload:{direction?:Direction;state?:RobotState;action_id?:string}={}){
  const current=session.value
  if(!current)throw new Error('接管会话已结束')
  return api<ControlCommandResult>(`/robots/${props.robot.id}/control/commands`,{method:'POST',body:JSON.stringify({session_id:current.session_id,action,...payload})})
}

function failCommand(value:unknown){
  const message=errorText(value)
  error.value=message
  stopMovement()
  if(/接管|会话|过期/.test(message)){
    cleanupTimers()
    session.value=null
    void reloadStatus()
  }
}

async function sendMove(direction:Direction){
  if(!session.value||moveInFlight)return
  moveInFlight=true
  try{
    await sendCommand('move',{direction})
    lastSentDirection=direction
  }catch(e){failCommand(e)}
  finally{
    moveInFlight=false
    if(stopQueued){stopQueued=false;void requestStop()}
    else if(activeDirection.value&&activeDirection.value!==lastSentDirection)void sendMove(activeDirection.value)
  }
}

async function requestStop(){
  if(!session.value||stopInFlight)return
  stopInFlight=true
  try{
    await sendCommand('stop')
    lastSentDirection=null
  }catch(e){failCommand(e)}
  finally{stopInFlight=false}
}

function stopMovement(){
  activeDirection.value=null
  lastSentDirection=null
  if(moveTimer){clearInterval(moveTimer);moveTimer=undefined}
}

function cleanupTimers(){
  stopMovement()
  if(heartbeatTimer){clearInterval(heartbeatTimer);heartbeatTimer=undefined}
  if(leaseTimer){clearInterval(leaseTimer);leaseTimer=undefined}
}

function press(direction:Direction){
  if(!session.value||!status.value?.enabled||activeDirection.value===direction)return
  activeDirection.value=direction
  void sendMove(direction)
  if(moveTimer)clearInterval(moveTimer)
  moveTimer=setInterval(()=>{
    if(activeDirection.value===direction&&session.value)void sendMove(direction)
  },300)
}

function releaseDirection(direction:Direction){
  if(activeDirection.value!==direction)return
  stopMovement()
  if(moveInFlight)stopQueued=true
  else void requestStop()
}

// 状态列表来自后端能力（string[]），这里不做品牌判断，原样下发。
async function sendState(state:string){
  if(!session.value||sendingState.value||!status.value?.enabled)return
  sendingState.value=true;error.value=''
  stopMovement()
  try{
    await requestStop()
    await sendCommand('state',{state:state as RobotState})
    hint.value=`已发送：${stateLabel(state)}`
  }catch(e){failCommand(e)}
  finally{sendingState.value=false}
}

async function sendAction(actionId:string){
  if(!session.value||sendingAction.value||!status.value?.enabled)return
  sendingAction.value=true
  error.value=''
  stopMovement()

  try{
    await requestStop()            // 动作前先停住，避免动作和移动叠加
    await sendCommand('action',{action_id:actionId})
    hint.value=`已发送动作：${actionLabel(actionId)}`
  }catch(e){
    failCommand(e)
  }finally{
    sendingAction.value=false
  }
}

async function emergencyStop(){
  if(busy.value)return
  busy.value=true;error.value=''
  stopMovement()
  try{
    const current=session.value
    await api(`/robots/${props.robot.id}/control/stop`,{method:'POST',body:JSON.stringify(current?{session_id:current.session_id}:{})})
    hint.value='已发送急停指令'
  }catch(e){error.value=errorText(e)}
  finally{busy.value=false}
}

async function releaseAndClose(){
  if(busy.value)return
  busy.value=true
  const current=session.value
  stopMovement()
  try{
    if(current){
      try{await sendCommand('stop')}catch{}
      await api(`/robots/${props.robot.id}/control/release`,{method:'POST',body:JSON.stringify({session_id:current.session_id})})
    }
  }catch{}
  finally{
    cleanupTimers()
    session.value=null
    busy.value=false
    emit('close')
  }
}

function requestClose(){void releaseAndClose()}

function onKeyDown(event:KeyboardEvent){
  if(!session.value||event.repeat||event.ctrlKey||event.metaKey||event.altKey)return
  const target=event.target as HTMLElement|null
  if(target&&(target.tagName==='INPUT'||target.tagName==='TEXTAREA'||target.tagName==='SELECT'||target.isContentEditable))return
  const direction=keyMap[event.key.toLowerCase()]
  if(!direction)return
  event.preventDefault()
  press(direction)
}

function onKeyUp(event:KeyboardEvent){
  const direction=keyMap[event.key.toLowerCase()]
  if(direction)releaseDirection(direction)
}

function onVisibility(){
  if(document.hidden){
    stopMovement()
    void requestStop()
  }
}

function bestEffortStopAndRelease(){
  const current=session.value
  if(!current)return
  const base=`${apiBase()}/api/v1/robots/${props.robot.id}/control`
  const body=(value:unknown)=>JSON.stringify(value)
  try{
    void fetch(`${base}/stop`,{method:'POST',headers:{'Content-Type':'application/json'},body:body({session_id:current.session_id}),keepalive:true})
    void fetch(`${base}/release`,{method:'POST',headers:{'Content-Type':'application/json'},body:body({session_id:current.session_id}),keepalive:true})
  }catch{}
}

type CameraStatus={available:boolean;last_frame_at:string|null;fps:number;width:number|null;height:number|null;sequence:number}
const camera=ref<CameraStatus|null>(null),cameraError=ref('')
let cameraTimer:ReturnType<typeof setInterval>|undefined
const cameraStreamUrl=computed(()=>`${apiBase()}/api/v1/robots/${encodeURIComponent(props.robot.number)}/camera/stream`)
async function reloadCamera(){
  try{
    camera.value=await api<CameraStatus>(`/robots/${encodeURIComponent(props.robot.number)}/camera`)
    cameraError.value=''
  }catch{
    camera.value=null
  }
}
function onCameraError(){
  camera.value=null
  cameraError.value='画面中断，正在重连…'
}

onMounted(()=>{
  void reloadStatus()
  void reloadCamera()
  cameraTimer=setInterval(()=>{void reloadCamera()},5000)
  window.addEventListener('keydown',onKeyDown)
  window.addEventListener('keyup',onKeyUp)
  window.addEventListener('beforeunload',bestEffortStopAndRelease)
  document.addEventListener('visibilitychange',onVisibility)
})

onUnmounted(()=>{
  cleanupTimers()
  if(cameraTimer){clearInterval(cameraTimer);cameraTimer=undefined}
  window.removeEventListener('keydown',onKeyDown)
  window.removeEventListener('keyup',onKeyUp)
  window.removeEventListener('beforeunload',bestEffortStopAndRelease)
  document.removeEventListener('visibilitychange',onVisibility)
  bestEffortStopAndRelease()
})
</script>

<template>
  <Modal :title="`接管控制 · ${robot.name}`" :subtitle="`${robot.model} · ${robot.number}`" wide @close="requestClose">
    <div class="control-panel">
      <div class="control-head">
        <div class="control-state" :class="stateClass">
          <span class="status-dot"></span>
          <strong>{{headline}}</strong>
          <span>{{detail}}</span>
        </div>
        <span v-if="session" class="lease-count">接管剩余 <b>{{remaining}}</b> 秒</span>
      </div>

      <div v-if="statusLoading" class="control-loading"><LoaderCircle class="spinning" :size="22"/>正在读取控制通道…</div>
      <template v-else>
        <div v-if="!status?.enabled&&!session" class="control-alert" role="alert">
          <ShieldAlert :size="20"/>
          <div><strong>暂时不能接管</strong><span>{{status?.reason||'控制通道未就绪'}}</span></div>
          <button class="button secondary" :disabled="statusLoading" @click="reloadStatus">重试</button>
        </div>
        <div v-else-if="session&&!status?.enabled" class="control-alert warning" role="alert">
          <ShieldAlert :size="20"/>
          <div><strong>控制通道已断开</strong><span>移动指令已停止，请检查 MQTT 连接后重试。</span></div>
          <button class="button secondary" :disabled="statusLoading" @click="reloadStatus">重试</button>
        </div>
        <div v-else-if="otherSession" class="control-alert warning" role="alert">
          <ShieldAlert :size="20"/>
          <div><strong>机器人已被 {{otherSession.operator}} 接管</strong><span>请等待对方结束接管，或使用急停。</span></div>
        </div>

        <div v-if="!session" class="takeover-bar">
          <div><strong>开始接管</strong><span>接管后才能操作。所有移动指令只在按住时生效，松开即停。</span></div>
          <button class="button primary" :disabled="!canTakeover||busy" @click="takeover">
            <LoaderCircle v-if="busy" class="spinning" :size="17"/><Gamepad2 v-else :size="17"/>
            {{busy?'正在接管':'开始接管'}}
          </button>
        </div>

        <div class="control-grid">
          <section class="control-card">
            <header><Move3d :size="20"/><div><h3>移动</h3><span>默认速度 · 松开即停</span></div></header>
            <div class="dpad">
              <button class="pad up" :class="{'is-active':activeDirection==='forward'}" :disabled="moveBusy" aria-label="前进" @pointerdown.prevent="press('forward')" @pointerup="releaseDirection('forward')" @pointerleave="releaseDirection('forward')" @pointercancel="releaseDirection('forward')"><ArrowUp :size="24"/><span>W 前进</span></button>
              <button class="pad left" :class="{'is-active':activeDirection==='left'}" :disabled="moveBusy" aria-label="左移" @pointerdown.prevent="press('left')" @pointerup="releaseDirection('left')" @pointerleave="releaseDirection('left')" @pointercancel="releaseDirection('left')"><ArrowLeft :size="24"/><span>A 左移</span></button>
              <button class="pad down" :class="{'is-active':activeDirection==='backward'}" :disabled="moveBusy" aria-label="后退" @pointerdown.prevent="press('backward')" @pointerup="releaseDirection('backward')" @pointerleave="releaseDirection('backward')" @pointercancel="releaseDirection('backward')"><ArrowDown :size="24"/><span>S 后退</span></button>
              <button class="pad right" :class="{'is-active':activeDirection==='right'}" :disabled="moveBusy" aria-label="右移" @pointerdown.prevent="press('right')" @pointerup="releaseDirection('right')" @pointerleave="releaseDirection('right')" @pointercancel="releaseDirection('right')"><ArrowRight :size="24"/><span>D 右移</span></button>
            </div>
            <div class="rotate-row">
              <button class="rotate-button" :class="{'is-active':activeDirection==='turn_left'}" :disabled="moveBusy" @pointerdown.prevent="press('turn_left')" @pointerup="releaseDirection('turn_left')" @pointerleave="releaseDirection('turn_left')" @pointercancel="releaseDirection('turn_left')"><RotateCcw :size="20"/><span>Q 左转</span></button>
              <button class="rotate-button" :class="{'is-active':activeDirection==='turn_right'}" :disabled="moveBusy" @pointerdown.prevent="press('turn_right')" @pointerup="releaseDirection('turn_right')" @pointerleave="releaseDirection('turn_right')" @pointercancel="releaseDirection('turn_right')"><RotateCw :size="20"/><span>E 右转</span></button>
            </div>
            <p class="movement-note"><Keyboard :size="15"/>{{moveHint}}</p>
          </section>

          <section class="control-card">
            <header><ShieldCheck :size="20"/><div><h3>状态与安全</h3><span>{{stateHint}}</span></div></header>
            <div v-if="states.length" class="state-grid">
              <button v-for="state in states" :key="state" class="state-button" :disabled="!session||sendingState||!status?.enabled" @click="sendState(state)"><component :is="stateIcons[state]??ArrowDown" :size="21"/><span class="state-label">{{stateLabel(state)}}<small v-if="stateKey(state)" class="state-key">{{stateKey(state)}}</small></span></button>
            </div>
            <p v-else class="control-muted">该设备没有可用的状态按键。</p>
            <div class="safety-row">
              <button class="button danger-button stop-button" :disabled="busy" @click="emergencyStop"><OctagonX :size="18"/>急停</button>
              <button v-if="session" class="button secondary" :disabled="busy" @click="releaseAndClose"><CircleStop :size="17"/>结束接管</button>
            </div>
            <p class="safety-note"><ShieldCheck :size="15"/>急停始终可用，不需要接管会话。</p>
          </section>

          <section class="control-card camera-card">
            <header><Video :size="20"/><div><h3>前视画面</h3><span>{{camera?.available?`实时 ${camera.fps} fps · ${camera.width}×${camera.height}`:'等待机器人推流'}}</span></div></header>
            <div class="camera-frame">
              <img v-if="camera?.available" :src="cameraStreamUrl" alt="机器人前视画面" @error="onCameraError"/>
              <div v-else class="camera-placeholder"><Video :size="28"/><span>{{cameraError||'摄像头画面未开启'}}</span></div>
            </div>
            <p class="camera-note"><ShieldCheck :size="15"/>画面仅用于操作确认，不录像。</p>
          </section>

          <section v-if="actions.length" class="control-card action-card">
            <header>
              <Gamepad2 :size="20"/>
              <div>
                <h3>动作</h3>
                <span>机器人侧执行 · 随机器人的手柄组合键也可触发</span>
              </div>
            </header>

            <div v-if="prepareActions.length" class="action-group">
              <p class="action-group-title">准备 / 阻尼模式下</p>
              <div class="action-grid">
                <button
                  v-for="item in prepareActions"
                  :key="item.id"
                  class="action-button"
                  :disabled="!session||sendingAction||!status?.enabled"
                  :aria-label="`执行动作：${item.label}`"
                  @click="sendAction(item.id)"
                >
                  <Gamepad2 :size="18"/><span>{{item.label}}</span>
                </button>
              </div>
            </div>

            <div v-if="walkingActions.length" class="action-group">
              <p class="action-group-title">行走模式下</p>
              <div class="action-grid">
                <button
                  v-for="item in walkingActions"
                  :key="item.id"
                  class="action-button"
                  :disabled="!session||sendingAction||!status?.enabled"
                  :aria-label="`执行动作：${item.label}`"
                  @click="sendAction(item.id)"
                >
                  <Gamepad2 :size="18"/><span>{{item.label}}</span>
                </button>
              </div>
            </div>

            <p class="movement-note">
              <Gamepad2 :size="15"/>
              动作不会替机器人切模式：先按上面的状态键进入对应模式，再点动作。
            </p>
          </section>
        </div>

        <p v-if="error" class="form-error" role="alert">{{error}}</p>
        <p v-else-if="hint" class="control-hint">{{hint}}</p>
      </template>
    </div>
  </Modal>
</template>

<style scoped>
.control-panel{display:flex;flex-direction:column;gap:16px}
.control-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.control-state{display:flex;align-items:center;gap:9px;min-height:34px;padding:7px 12px;border-radius:12px;background:#f5f9fa;border:1px solid var(--border);font-size:13px;color:var(--muted)}
.control-state strong{color:var(--ink);font-size:13px}
.control-state .status-dot{width:9px;height:9px;border-radius:50%;background:#aebcc5;flex:none}
.control-state.is-live{background:#eafaf5;border-color:#bceadd}
.control-state.is-live .status-dot{background:var(--mint)}
.control-state.is-ready{background:#eef7ff;border-color:#cfe7fb}
.control-state.is-ready .status-dot{background:var(--blue)}
.control-state.is-blocked{background:#fff8ee;border-color:#f3dfbd}
.control-state.is-blocked .status-dot{background:#d9a441}
.lease-count{font-size:13px;color:var(--muted);white-space:nowrap}
.lease-count b{color:var(--ink);font-size:17px;margin:0 2px}
.control-loading{display:flex;align-items:center;justify-content:center;gap:8px;padding:26px;color:var(--muted)}
.control-alert{display:flex;align-items:flex-start;gap:11px;padding:13px 14px;border-radius:13px;background:#fff8ee;border:1px solid #f3dfbd;color:#8a5b13}
.control-alert.warning{background:#fff4f1;border-color:#f5d2c9;color:#a14332}
.control-alert>div{display:flex;flex-direction:column;gap:2px;flex:1;min-width:0}
.control-alert strong{font-size:13px}
.control-alert span{font-size:12px;line-height:1.5}
.takeover-bar{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:15px 16px;border-radius:15px;background:linear-gradient(135deg,#f0fbf8,#f4f9ff);border:1px solid #d6eee8}
.takeover-bar>div{display:flex;flex-direction:column;gap:3px}
.takeover-bar strong{font-size:14px}
.takeover-bar span{font-size:12px;color:var(--muted);line-height:1.5}
.control-grid{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:14px}
.control-card{border:1px solid var(--border);border-radius:17px;padding:16px;background:#fff;display:flex;flex-direction:column;min-width:0}
.control-card header{display:flex;align-items:flex-start;gap:9px;color:var(--mint)}
.control-card header>div{display:flex;flex-direction:column;gap:1px}
.control-card h3{margin:0;font-size:15px;color:var(--ink)}
.control-card header span{font-size:11px;color:var(--muted)}
.dpad{display:grid;grid-template-columns:repeat(3,62px);grid-template-rows:repeat(3,62px);gap:9px;justify-content:center;margin:16px 0 12px}
.pad{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px;border:1px solid var(--border);border-radius:15px;background:#f7fafb;color:var(--ink);cursor:pointer;touch-action:none;user-select:none;transition:background .12s,transform .12s,border-color .12s}
.pad span{font-size:10px;color:var(--muted);font-weight:600}
.pad.up{grid-area:1/2}.pad.left{grid-area:2/1}.pad.down{grid-area:3/2}.pad.right{grid-area:2/3}
.pad:hover:not(:disabled){background:#eef8f6;border-color:#bfe7de}
.pad.is-active{background:var(--mint);border-color:var(--mint);color:#fff;transform:scale(.97)}
.pad.is-active span{color:#e8fffa}
.pad:disabled,.rotate-button:disabled,.state-button:disabled{opacity:.45;cursor:not-allowed}
.rotate-row{display:grid;grid-template-columns:1fr 1fr;gap:9px}
.rotate-button{display:flex;align-items:center;justify-content:center;gap:7px;padding:10px;border:1px solid var(--border);border-radius:12px;background:#f7fafb;color:var(--ink);font-size:12px;cursor:pointer;touch-action:none;user-select:none}
.rotate-button.is-active{background:var(--blue);border-color:var(--blue);color:#fff}
.movement-note{display:flex;align-items:center;gap:6px;margin:12px 0 0;color:var(--muted);font-size:11px;line-height:1.5}
.state-grid{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin:16px 0 12px}
.state-button{display:flex;align-items:center;justify-content:center;gap:7px;padding:12px 8px;border:1px solid var(--border);border-radius:12px;background:#f7fafb;color:var(--ink);font-size:13px;cursor:pointer}
.state-button:hover:not(:disabled){background:#eef8f6;border-color:#bfe7de}
.state-label{display:flex;flex-direction:column;align-items:flex-start;line-height:1.2}
.state-key{color:var(--muted);font-size:10px;font-weight:400}
.state-button:disabled .state-key{opacity:.8}
.control-muted{color:var(--muted);font-size:12px;margin:16px 0}
.safety-row{display:flex;gap:9px;margin-top:auto;padding-top:8px}
.stop-button{flex:1;justify-content:center}
.safety-row .button.secondary{flex:1;justify-content:center}
.safety-note{display:flex;align-items:center;gap:5px;margin:10px 0 0;color:var(--muted);font-size:11px}
.control-hint{margin:0;padding:9px 12px;border-radius:11px;background:#f2fbf8;color:#187a67;font-size:12px}
.action-card{grid-column:1/-1}
.action-group{margin-top:16px}
.action-group-title{margin:0 0 8px;font-size:11px;font-weight:600;color:var(--muted);letter-spacing:.02em}
.action-grid{
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(140px,1fr));
  gap:9px;
  margin:0;
}
.action-button{
  display:flex;
  align-items:center;
  justify-content:center;
  gap:7px;
  padding:12px 10px;
  border:1px solid var(--border);
  border-radius:12px;
  background:#f7fafb;
  color:var(--ink);
  font-size:13px;
  cursor:pointer;
}
.action-button:hover:not(:disabled){
  background:#eef8f6;
  border-color:#bfe7de;
}
.action-button:disabled{
  opacity:.45;
  cursor:not-allowed;
}
.pad:disabled,.rotate-button:disabled,.state-button:disabled,.action-button:disabled{
  opacity:.45;
  cursor:not-allowed;
}
.camera-card{grid-column:1/-1}
.camera-frame{position:relative;margin-top:12px;border-radius:12px;overflow:hidden;background:#0f1a1e;aspect-ratio:544/448;display:flex;align-items:center;justify-content:center}
.camera-frame img{width:100%;height:100%;object-fit:contain;display:block}
.camera-placeholder{display:flex;flex-direction:column;align-items:center;gap:8px;color:#8fb0b9;font-size:12px;text-align:center;padding:0 20px}
.camera-note{display:flex;align-items:center;gap:6px;margin:9px 0 0;font-size:10px;color:var(--muted)}
@media (max-width:720px){
  .control-grid{grid-template-columns:1fr}
  .dpad{grid-template-columns:repeat(3,56px);grid-template-rows:repeat(3,56px)}
  .takeover-bar{flex-direction:column;align-items:stretch}
  .takeover-bar .button{justify-content:center}
}
</style>