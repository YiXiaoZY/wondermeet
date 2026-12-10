<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {ArrowDown,ArrowLeft,ArrowRight,ArrowUp,CheckCircle2,CircleStop,Gamepad2,Gauge,Keyboard,LoaderCircle,Move3d,OctagonX,PersonStanding,Power,RotateCcw,RotateCw,ShieldAlert,ShieldCheck,TriangleAlert,XCircle,ZapOff} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {api,apiBase} from '../api'
import type {Robot} from '../api'
import {g1ControlApi} from '../g1-control-api'
import type {G1Ack,G1CommandResult,G1ControlSession,G1ControlStatus,G1Direction,G1State} from '../g1-control-api'

const props=defineProps<{robot:Robot}>()
const emit=defineEmits<{(event:'close'):void}>()

const status=ref<G1ControlStatus|null>(null),session=ref<G1ControlSession|null>(null)
const loading=ref(true),busy=ref(false),sendingState=ref(false),error=ref(''),hint=ref('')
const remaining=ref(0),pressed=ref<Set<G1Direction>>(new Set())
const confirmState=ref<G1State|null>(null),commandFeedback=ref<{kind:'idle'|'pending'|'success'|'failed'|'timeout';title:string;detail:string;returnCode:number|null}>({kind:'idle',title:'尚未发送控制指令',detail:'机器人执行结果会显示在这里。',returnCode:null})

let expiresAt=0
let heartbeatTimer:ReturnType<typeof setInterval>|undefined,leaseTimer:ReturnType<typeof setInterval>|undefined,moveTimer:ReturnType<typeof setInterval>|undefined
let moveInFlight=false,queuedMove=false,stopInFlight=false,ackGeneration=0
let lastMoveSignature=''

const directions=computed(()=>Array.from(pressed.value).sort())
const otherSession=computed(()=>status.value?.session&&!session.value?status.value.session:null)
const canTakeover=computed(()=>!!status.value?.enabled&&!!status.value?.online&&!status.value?.session)
const moveDisabled=computed(()=>!session.value||!status.value?.enabled)
const stateLabels:Record<G1State,string>={damp:'阻尼',stand_up:'锁定站立',start:'运控',squat_up:'蹲起',zero_torque:'零力矩'}
const directionLabels:Record<G1Direction,string>={forward:'前进',backward:'后退',left:'左移',right:'右移',turn_left:'左转',turn_right:'右转'}
const stateDescriptions:Record<G1State,string>={
  damp:'进入阻尼模式，机器人关节将呈阻尼状态。',
  stand_up:'调用宇树 StandUp，使机器人进入锁定站立。',
  start:'直接进入 FSM 501 运控状态。',
  squat_up:'调用宇树 SetFsmId(706)，在平衡下蹲与蹲起之间切换。',
  zero_torque:'进入零力矩模式，机器人将失去主动支撑。',
}
const expectedFsm:Record<G1State,number[]>={
  damp:[1],stand_up:[4],start:[501],squat_up:[706],zero_torque:[0],
}
const highRiskStates=new Set<G1State>(['damp','zero_torque'])
const keyMap:Record<string,G1Direction>={w:'forward',s:'backward',a:'left',d:'right',q:'turn_left',e:'turn_right'}
const stateIcons={damp:Gauge,stand_up:PersonStanding,start:Power,squat_up:ArrowDown,zero_torque:ZapOff}
const headline=computed(()=>session.value?(status.value?.enabled?'G1-001 接管中':'控制通道断开'):otherSession.value?'已被接管':status.value?.enabled?'可以接管':'暂不可用')
const detail=computed(()=>session.value?`${session.value.operator} · 松开按键立即停止`:otherSession.value?`${otherSession.value.operator} 正在控制`:status.value?.reason||'宇树独立控制通道已就绪')
const stateClass=computed(()=>session.value?(status.value?.enabled?'live':'blocked'):status.value?.enabled?'ready':'blocked')
const activeText=computed(()=>directions.value.length?directions.value.map(item=>directionLabels[item]).join(' + '):'未移动')

function operatorName(){return(localStorage.getItem('wm-user')||'本机操作员').trim().slice(0,32)}
function errorText(value:unknown){return value instanceof Error?value.message:'宇树控制请求失败'}
function setPressed(values:G1Direction[]){pressed.value=new Set(values)}

async function reloadStatus(){
  loading.value=true
  try{status.value=await g1ControlApi.status(props.robot.id);error.value=''}
  catch(value){error.value=errorText(value)}
  finally{loading.value=false}
}

function startLease(value:{expires_at:string;lease_seconds?:number}){
  const parsed=Date.parse(value.expires_at)
  expiresAt=Number.isFinite(parsed)?parsed:Date.now()+(value.lease_seconds||15)*1000
  remaining.value=Math.max(0,Math.ceil((expiresAt-Date.now())/1000))
  clearInterval(leaseTimer)
  leaseTimer=setInterval(()=>{
    remaining.value=Math.max(0,Math.ceil((expiresAt-Date.now())/1000))
    if(remaining.value<=0&&session.value){
      cleanupTimers();session.value=null;error.value='接管已过期，请重新接管';void reloadStatus()
    }
  },1000)
  clearInterval(heartbeatTimer)
  heartbeatTimer=setInterval(()=>void heartbeat(),5000)
}

async function heartbeat(){
  const current=session.value
  if(!current)return
  try{
    const value=await g1ControlApi.heartbeat(props.robot.id,current.session_id)
    session.value={...current,...value};startLease(value)
  }catch(value){
    stopMovementLocal();cleanupTimers();session.value=null;error.value=`接管已结束：${errorText(value)}`;void reloadStatus()
  }
}

async function takeover(){
  if(busy.value||!canTakeover.value)return
  busy.value=true;error.value='';hint.value=''
  try{
    const value=await g1ControlApi.takeover(props.robot.id,operatorName())
    session.value=value
    if(status.value)status.value={...status.value,session:{operator:value.operator,expires_at:value.expires_at,remaining_seconds:value.remaining_seconds}}
    startLease(value);hint.value='接管成功。控制桥是否运行将在首条指令 ACK 中确认。'
  }catch(value){error.value=errorText(value);await reloadStatus()}
  finally{busy.value=false}
}

async function waitForAck(result:G1CommandResult,label:string){
  const generation=++ackGeneration
  commandFeedback.value={kind:'pending',title:'等待机器人响应',detail:`${label}已发送，等待 G1 控制桥 ACK…`,returnCode:null}
  const deadline=Date.now()+3000
  while(generation===ackGeneration&&Date.now()<deadline){
    await new Promise(resolve=>setTimeout(resolve,200))
    try{
      const response=await g1ControlApi.ack(props.robot.id,result.session_id,result.sequence)
      if(response.ack){showAck(response.ack,label);return response.ack}
    }catch(value){
      commandFeedback.value={kind:'failed',title:'ACK 查询失败',detail:errorText(value),returnCode:null};return null
    }
  }
  if(generation===ackGeneration)commandFeedback.value={kind:'timeout',title:'机器人响应超时',detail:`3 秒内未收到 ${label} 的执行回执，请确认控制桥正在运行。`,returnCode:null}
  return null
}

function showAck(ack:G1Ack,label:string){
  const success=ack.status==='succeeded'||ack.status==='stopped'
  commandFeedback.value={kind:success?'success':'failed',title:success?`${label}SDK 调用成功`:`${label}执行失败`,detail:`${ack.message}（${ack.code}）`,returnCode:ack.return_code??null}
}

async function verifyStateTransition(state:G1State,label:string,ack:G1Ack){
  if(ack.status!=='succeeded'||ack.return_code!==0)return
  commandFeedback.value={kind:'pending',title:`${label}SDK 调用成功`,detail:'正在确认机器人状态机是否实际切换…',returnCode:ack.return_code??null}
  const deadline=Date.now()+5000
  let latest:number|null=null
  while(Date.now()<deadline){
    try{
      const robot=await api<Robot>(`/robots/${props.robot.id}`)
      latest=robot.fsm_id??null
      if(latest!=null&&expectedFsm[state].includes(latest)){
        commandFeedback.value={kind:'success',title:`${label}状态切换成功`,detail:`机器人已进入 fsm_id=${latest}。`,returnCode:ack.return_code??null}
        return
      }
    }catch{}
    await new Promise(resolve=>setTimeout(resolve,250))
  }
  commandFeedback.value={kind:'timeout',title:`${label}状态未切换`,detail:`SDK 返回成功，但机器人状态机仍为 fsm_id=${latest??'未知'}；需要核对固件状态转换路径。`,returnCode:ack.return_code??null}
}

async function sendMove(){
  const current=session.value
  if(!current||moveInFlight||!directions.value.length)return
  moveInFlight=true
  const snapshot=[...directions.value]
  const signature=snapshot.join(',')
  const changed=signature!==lastMoveSignature
  try{
    const result=await g1ControlApi.command(props.robot.id,{session_id:current.session_id,action:'move',directions:snapshot,speed:'default'})
    lastMoveSignature=signature
    // The bridge intentionally ACKs only a new velocity, not 4 Hz watchdog refreshes.
    if(changed)void waitForAck(result,`移动：${snapshot.map(item=>directionLabels[item]).join(' + ')}`)
  }catch(value){failCommand(value)}
  finally{
    moveInFlight=false
    if(queuedMove){queuedMove=false;if(directions.value.length)void sendMove();else void requestStop(true)}
  }
}

async function requestStop(showFeedback=false){
  const current=session.value
  if(!current||stopInFlight)return
  stopInFlight=true
  try{
    const result=await g1ControlApi.stop(props.robot.id,current.session_id)
    lastMoveSignature=''
    if(showFeedback)void waitForAck(result,'停止移动')
  }catch(value){failCommand(value)}
  finally{stopInFlight=false}
}

function press(direction:G1Direction){
  if(moveDisabled.value||pressed.value.has(direction))return
  const next=new Set(pressed.value);next.add(direction);pressed.value=next
  if(moveInFlight)queuedMove=true;else void sendMove()
  if(!moveTimer)moveTimer=setInterval(()=>{if(directions.value.length&&!moveInFlight)void sendMove()},250)
}

function releaseDirection(direction:G1Direction){
  if(!pressed.value.has(direction))return
  const next=new Set(pressed.value);next.delete(direction);pressed.value=next
  if(moveInFlight)queuedMove=true
  else if(next.size)void sendMove()
  else void requestStop(true)
  if(!next.size&&moveTimer){clearInterval(moveTimer);moveTimer=undefined}
}

function stopMovementLocal(){
  setPressed([])
  lastMoveSignature=''
  if(moveTimer){clearInterval(moveTimer);moveTimer=undefined}
  queuedMove=false
}

function askState(state:G1State){if(session.value&&!sendingState.value&&status.value?.enabled)confirmState.value=state}

async function sendConfirmedState(){
  const state=confirmState.value,current=session.value
  if(!state||!current)return
  confirmState.value=null;sendingState.value=true;error.value='';stopMovementLocal()
  try{
    await requestStop(false)
    const result=await g1ControlApi.command(props.robot.id,{session_id:current.session_id,action:'state',state})
    const ack=await waitForAck(result,stateLabels[state])
    if(ack)await verifyStateTransition(state,stateLabels[state],ack)
  }catch(value){failCommand(value)}
  finally{sendingState.value=false}
}

async function stopButton(){
  if(busy.value)return
  busy.value=true;error.value='';stopMovementLocal()
  try{
    const result=await g1ControlApi.stop(props.robot.id,session.value?.session_id)
    await waitForAck(result,'停止移动')
  }catch(value){error.value=errorText(value)}
  finally{busy.value=false}
}

function failCommand(value:unknown){
  const message=errorText(value);error.value=message;stopMovementLocal()
  if(/接管|会话|过期/.test(message)){cleanupTimers();session.value=null;void reloadStatus()}
}

function cleanupTimers(){
  stopMovementLocal();ackGeneration++
  if(heartbeatTimer){clearInterval(heartbeatTimer);heartbeatTimer=undefined}
  if(leaseTimer){clearInterval(leaseTimer);leaseTimer=undefined}
}

async function releaseAndClose(){
  if(busy.value)return
  busy.value=true;const current=session.value;stopMovementLocal()
  try{if(current){try{await g1ControlApi.stop(props.robot.id,current.session_id)}catch{}await g1ControlApi.release(props.robot.id,current.session_id)}}catch{}
  finally{cleanupTimers();session.value=null;busy.value=false;emit('close')}
}

function requestClose(){void releaseAndClose()}
function isEditable(target:EventTarget|null){const item=target as HTMLElement|null;return!!item&&(item.tagName==='INPUT'||item.tagName==='TEXTAREA'||item.tagName==='SELECT'||item.isContentEditable)}
function onKeyDown(event:KeyboardEvent){
  if(!session.value||event.ctrlKey||event.metaKey||event.altKey||isEditable(event.target))return
  const direction=keyMap[event.key.toLowerCase()];if(!direction)return
  event.preventDefault();if(!event.repeat)press(direction)
}
function onKeyUp(event:KeyboardEvent){const direction=keyMap[event.key.toLowerCase()];if(direction){event.preventDefault();releaseDirection(direction)}}
function onVisibility(){if(document.hidden){stopMovementLocal();void requestStop(false)}}
function bestEffortStopAndRelease(){
  const current=session.value;if(!current)return
  const root=`${apiBase()}/api/v1/g1/robots/${props.robot.id}/control`,headers={'Content-Type':'application/json'}
  try{
    void fetch(`${root}/stop`,{method:'POST',headers,body:JSON.stringify({session_id:current.session_id}),keepalive:true})
    void fetch(`${root}/release`,{method:'POST',headers,body:JSON.stringify({session_id:current.session_id}),keepalive:true})
  }catch{}
}

onMounted(()=>{
  void reloadStatus();window.addEventListener('keydown',onKeyDown);window.addEventListener('keyup',onKeyUp)
  window.addEventListener('beforeunload',bestEffortStopAndRelease);document.addEventListener('visibilitychange',onVisibility)
})
onUnmounted(()=>{
  cleanupTimers();window.removeEventListener('keydown',onKeyDown);window.removeEventListener('keyup',onKeyUp)
  window.removeEventListener('beforeunload',bestEffortStopAndRelease);document.removeEventListener('visibilitychange',onVisibility);bestEffortStopAndRelease()
})
</script>

<template>
  <Modal :title="`宇树 G1 控制 · ${robot.name}`" :subtitle="`${robot.model} · ${robot.number} · 独立控制通道`" class="control-modal" fullscreen @close="requestClose">
    <div class="g1-panel">
      <div class="control-head">
        <div class="control-state" :class="stateClass"><span class="status-dot"></span><strong>{{headline}}</strong><span>{{detail}}</span></div>
      </div>

      <div v-if="loading" class="loading"><LoaderCircle class="spinning" :size="22"/>正在读取宇树控制通道…</div>
      <template v-else>
        <div v-if="!status?.enabled&&!session" class="alert" role="alert"><ShieldAlert :size="20"/><div><strong>暂时不能接管</strong><span>{{status?.reason||'控制通道未就绪'}}</span></div><button class="button secondary" @click="reloadStatus">重试</button></div>
        <div v-else-if="otherSession" class="alert warning"><ShieldAlert :size="20"/><div><strong>机器人已被 {{otherSession.operator}} 接管</strong><span>请等待当前接管会话结束。</span></div></div>

        <div v-if="!session" class="takeover"><div><strong>开始独占接管</strong><span>接管租约带心跳；退出、断网或页面隐藏时自动停止移动。</span></div><button class="button primary" :disabled="!canTakeover||busy" @click="takeover"><LoaderCircle v-if="busy" class="spinning" :size="17"/><Gamepad2 v-else :size="17"/>{{busy?'正在接管':'开始接管'}}</button></div>

        <div class="control-grid">
          <section class="card">
            <header><Move3d :size="20"/><div><h3>移动与转向</h3><span>支持组合键 · 默认速度 · 松开即停</span></div></header>
            <div class="dpad">
              <button class="pad up" :class="{active:pressed.has('forward')}" :disabled="moveDisabled" @pointerdown.prevent="press('forward')" @pointerup="releaseDirection('forward')" @pointerleave="releaseDirection('forward')" @pointercancel="releaseDirection('forward')"><ArrowUp :size="24"/><span>W 前进</span></button>
              <button class="pad left" :class="{active:pressed.has('left')}" :disabled="moveDisabled" @pointerdown.prevent="press('left')" @pointerup="releaseDirection('left')" @pointerleave="releaseDirection('left')" @pointercancel="releaseDirection('left')"><ArrowLeft :size="24"/><span>A 左移</span></button>
              <button class="pad down" :class="{active:pressed.has('backward')}" :disabled="moveDisabled" @pointerdown.prevent="press('backward')" @pointerup="releaseDirection('backward')" @pointerleave="releaseDirection('backward')" @pointercancel="releaseDirection('backward')"><ArrowDown :size="24"/><span>S 后退</span></button>
              <button class="pad right" :class="{active:pressed.has('right')}" :disabled="moveDisabled" @pointerdown.prevent="press('right')" @pointerup="releaseDirection('right')" @pointerleave="releaseDirection('right')" @pointercancel="releaseDirection('right')"><ArrowRight :size="24"/><span>D 右移</span></button>
            </div>
            <div class="rotate-row"><button class="rotate" :class="{active:pressed.has('turn_left')}" :disabled="moveDisabled" @pointerdown.prevent="press('turn_left')" @pointerup="releaseDirection('turn_left')" @pointerleave="releaseDirection('turn_left')" @pointercancel="releaseDirection('turn_left')"><RotateCcw :size="20"/>Q 左转</button><button class="rotate" :class="{active:pressed.has('turn_right')}" :disabled="moveDisabled" @pointerdown.prevent="press('turn_right')" @pointerup="releaseDirection('turn_right')" @pointerleave="releaseDirection('turn_right')" @pointercancel="releaseDirection('turn_right')"><RotateCw :size="20"/>E 右转</button></div>
            <p class="note"><Keyboard :size="15"/>当前：{{activeText}}</p>
          </section>

          <section class="card">
            <header><ShieldCheck :size="20"/><div><h3>状态与安全</h3><span>所有状态切换均需二次确认</span></div></header>
            <div class="state-grid"><button v-for="state in status?.capabilities?.states||[]" :key="state" class="state-button" :class="{'high-risk':highRiskStates.has(state)}" :disabled="!session||sendingState||!status?.enabled" @click="askState(state)"><component :is="stateIcons[state]" :size="20"/><span>{{stateLabels[state]}}<small v-if="highRiskStates.has(state)">高风险</small></span></button></div>
            <div class="safety-row"><button class="button danger-button stop-button" :disabled="busy" @click="stopButton"><OctagonX :size="18"/>停止移动</button><button v-if="session" class="button secondary" :disabled="busy" @click="releaseAndClose"><CircleStop :size="17"/>结束接管</button></div>
            <p class="note"><ShieldCheck :size="15"/>“停止移动”只调用 StopMove，不等同于硬件急停。</p>
          </section>
        </div>

        <section class="feedback" :class="commandFeedback.kind" aria-live="polite">
          <LoaderCircle v-if="commandFeedback.kind==='pending'" class="spinning" :size="20"/><CheckCircle2 v-else-if="commandFeedback.kind==='success'" :size="20"/><XCircle v-else-if="commandFeedback.kind==='failed'" :size="20"/><TriangleAlert v-else-if="commandFeedback.kind==='timeout'" :size="20"/><ShieldCheck v-else :size="20"/>
          <div><strong>{{commandFeedback.title}}</strong><span>{{commandFeedback.detail}}</span><code v-if="commandFeedback.returnCode!=null">SDK return_code={{commandFeedback.returnCode}}</code></div>
        </section>
        <p v-if="error" class="form-error" role="alert">{{error}}</p><p v-else-if="hint" class="hint">{{hint}}</p>
      </template>

      <div v-if="confirmState" class="confirm-backdrop" @click.self="confirmState=null">
        <section class="confirm-card" :class="{'high-risk':highRiskStates.has(confirmState)}" role="dialog" aria-modal="true">
          <TriangleAlert v-if="highRiskStates.has(confirmState)" :size="27"/><ShieldCheck v-else :size="27"/>
          <h3>确认执行“{{stateLabels[confirmState]}}”</h3><p>{{stateDescriptions[confirmState]}}</p>
          <strong v-if="highRiskStates.has(confirmState)" class="risk-copy">这是高风险状态，请确认机器人已吊装且周围无人。</strong>
          <div><button class="button secondary" @click="confirmState=null">取消</button><button class="button" :class="highRiskStates.has(confirmState)?'danger-button':'primary'" @click="sendConfirmedState">确认执行</button></div>
        </section>
      </div>
    </div>
  </Modal>
</template>

<style scoped src="./g1-control.css"></style>
