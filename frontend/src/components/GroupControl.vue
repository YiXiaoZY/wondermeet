<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import type {Component} from 'vue'
import {ArrowDown,CalendarClock,Check,Gamepad2,Goal,LoaderCircle,Lock,Move3d,PersonStanding,RotateCcw,RotateCw,ShieldAlert,ShieldCheck,Sparkles,Unlock,Users,X} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {api} from '../api'
import type {GroupCommand,GroupCommandResult,GroupControlStatus,GroupModel,GroupRobot,GroupTurnDirection,Robot,ScheduleSeed} from '../api'

// 品牌页 → 「群控」 把同一品牌下的多台机器人一起驱动。平台只对登记了群控适配器
// 的品牌开放（高擎、Booster K1），App.vue 按同一份名单显示入口。
const props=defineProps<{robots:Robot[];brand:string;brandName:string}>()
const emit=defineEmits<{(e:'close'):void;(e:'schedule',seed:ScheduleSeed):void}>()

const loading=ref(true)
const status=ref<GroupControlStatus|null>(null)
const apiReady=ref(false)
const model=ref('')
const selected=ref<string[]>([])
const phase=ref<'select'|'confirm'|'result'>('select')
const pending=ref<GroupCommand|null>(null)
const confirmChecked=ref(false)
const sending=ref(false)
const error=ref('')
const result=ref<GroupCommandResult|null>(null)
const turning=ref<GroupTurnDirection|null>(null)
let turnTimer:ReturnType<typeof setInterval>|undefined
let turnInFlight=false
let turnStopQueued=false
let stopInFlight=false

// 状态集合与顺序由后端能力下发；这里只保留中文名和图标的兜底（K1 的中文名由后端给）。
const stateLabels:Record<string,string>={stand:'站立',unlock:'解锁',lock:'锁定',crouch:'蹲下',soccer:'足球模式',lion:'舞狮模式'}
const stateIcons:Record<string,Component>={stand:PersonStanding,unlock:Unlock,lock:Lock,crouch:ArrowDown,soccer:Goal,lion:Sparkles}

function localModels():GroupModel[]{
  const grouped=new Map<string,GroupRobot[]>()
  for(const robot of props.robots){
    if(robot.brand!==props.brand)continue
    const name=robot.model||'未知型号'
    const online=robot.connection_status==='online'
    const selectable=online&&robot.source!=='demo'&&robot.control_supported!==false
    const row:GroupRobot={
      id:robot.id,
      name:robot.name,
      number:robot.number,
      zone:robot.zone,
      model:name,
      online,
      selectable,
      reason:selectable?null:robot.source==='demo'?'演示设备':robot.control_supported===false?'该型号暂不支持控制':!online?'设备不在线':null,
    }
    const rows=grouped.get(name)||[]
    rows.push(row)
    grouped.set(name,rows)
  }
  return [...grouped.entries()].map(([name,robots])=>({model:name,robots}))
}

// 后端 /control/group 未接入时的预览：状态与动作留空，前端不硬编码白名单。
const fallback=computed<GroupControlStatus>(()=>({
  enabled:false,
  brand:props.brand,
  reason:'群控接口尚未接入，当前为前端预览',
  states:[],
  state_labels:{},
  actions:[],
  moves:['turn_left','turn_right'],
  models:localModels(),
}))
const data=computed(()=>status.value??fallback.value)
const models=computed(()=>data.value.models)
const activeModel=computed(()=>models.value.find(item=>item.model===model.value)??models.value[0]??null)
const robotsInModel=computed(()=>activeModel.value?.robots??[])
const selectable=computed(()=>robotsInModel.value.filter(item=>item.selectable))
const selectedRobots=computed(()=>robotsInModel.value.filter(item=>selected.value.includes(item.id)))
const allSelected=computed(()=>selectable.value.length>0&&selectable.value.every(item=>selected.value.includes(item.id)))
const states=computed(()=>data.value.states)
const actions=computed(()=>activeModel.value?.actions??data.value.actions)
// 舞狮四步单独成组：先准备，再行走 / 表演，避免和普通动作混在一起误点。
const lionActions=computed(()=>actions.value.filter(item=>item.group==='lion'))
const plainActions=computed(()=>actions.value.filter(item=>item.group!=='lion'))
const turns=computed<GroupTurnDirection[]>(()=>(data.value.moves??[]).filter((item):item is GroupTurnDirection=>item==='turn_left'||item==='turn_right'))
const canChoose=computed(()=>selectedRobots.value.length>0&&!sending.value&&!turning.value)
const canTurn=computed(()=>apiReady.value&&data.value.enabled&&selectedRobots.value.length>0&&!sending.value&&phase.value==='select')
const canDispatch=computed(()=>apiReady.value&&data.value.enabled&&selectedRobots.value.length>0&&!!pending.value&&confirmChecked.value&&!sending.value)
const notice=computed(()=>{
  if(apiReady.value&&data.value.enabled)return {tone:'ready',text:'群控通道已就绪'}
  if(apiReady.value)return {tone:'warn',text:data.value.reason||'群控功能未启用'}
  return {tone:'warn',text:'群控接口尚未接入，当前为前端预览'}
})
const resultTitle=computed(()=>{
  if(!result.value)return ''
  if(result.value.accepted.length&&result.value.rejected.length)return '部分下发'
  return result.value.accepted.length?'已下发':'下发失败'
})

function ensureModel(){
  if(!models.value.some(item=>item.model===model.value)){
    model.value=models.value[0]?.model||''
    selected.value=[]
  }
}

async function load(){
  stopTurn()
  loading.value=true
  error.value=''
  phase.value='select'
  pending.value=null
  confirmChecked.value=false
  result.value=null
  selected.value=[]
  try{
    status.value=await api<GroupControlStatus>(`/control/group?brand=${encodeURIComponent(props.brand)}`)
    apiReady.value=true
  }catch{
    status.value=null
    apiReady.value=false
  }finally{
    loading.value=false
    ensureModel()
  }
}

function selectModel(next:string){
  if(next===model.value||turning.value)return
  model.value=next
  selected.value=[]
  phase.value='select'
  pending.value=null
  confirmChecked.value=false
  result.value=null
  error.value=''
}

function toggle(id:string){
  const robot=robotsInModel.value.find(item=>item.id===id)
  if(!robot?.selectable||sending.value||turning.value)return
  selected.value=selected.value.includes(id)?selected.value.filter(item=>item!==id):[...selected.value,id]
}

function toggleAll(){
  if(!selectable.value.length||sending.value||turning.value)return
  const ids=new Set(selected.value)
  if(allSelected.value){
    for(const robot of selectable.value)ids.delete(robot.id)
  }else{
    for(const robot of selectable.value)ids.add(robot.id)
  }
  selected.value=[...ids]
}

function chooseState(state:string){
  if(!canChoose.value||!states.value.includes(state))return
  pending.value={type:'state',state}
  confirmChecked.value=false
  error.value=''
  phase.value='confirm'
}

function chooseAction(actionId:string){
  if(!canChoose.value)return
  pending.value={type:'action',action_id:actionId}
  confirmChecked.value=false
  error.value=''
  phase.value='confirm'
}

function back(){
  if(sending.value)return
  phase.value='select'
  pending.value=null
  confirmChecked.value=false
  error.value=''
}

function commandText(command:GroupCommand|null){
  if(!command)return ''
  if(command.type==='state')return stateLabel(command.state)
  if(command.type==='move')return command.direction==='turn_left'?'左转':'右转'
  if(command.type==='stop')return '停止转向'
  return actions.value.find(item=>item.id===command.action_id)?.label??command.action_id
}

function robotName(id:string){
  return props.robots.find(item=>item.id===id)?.name??robotsInModel.value.find(item=>item.id===id)?.name??id
}

function operatorName(){
  return (localStorage.getItem('wm-user')||'本机操作员').trim().slice(0,32)
}

// 把当前型号和选中的机器人带到定时任务面板，用户继续编排动作时间线。
function openSchedule(){
  if(sending.value||turning.value||!activeModel.value||!selectedRobots.value.length)return
  emit('schedule',{
    brand:props.brand,
    model:activeModel.value.model,
    robotIds:selectedRobots.value.map(item=>item.id),
  })
}

function modelOnlineCount(item:GroupModel){
  return item.robots.filter(robot=>robot.online).length
}

async function postGroupCommand(command:GroupCommand){
  const currentModel=activeModel.value
  if(!currentModel)throw new Error('请选择机器人型号')
  return api<GroupCommandResult>('/control/group/commands',{
    method:'POST',
    body:JSON.stringify({
      brand:props.brand,
      model:currentModel.model,
      robot_ids:selectedRobots.value.map(item=>item.id),
      operator:operatorName(),
      command,
    }),
  })
}

async function dispatch(){
  const command=pending.value
  if(!canDispatch.value||!command)return
  sending.value=true
  error.value=''
  try{
    result.value=await postGroupCommand(command)
    phase.value='result'
  }catch(e){
    error.value=e instanceof Error?e.message:'群控指令下发失败'
  }finally{
    sending.value=false
  }
}

function stateLabel(state:string){
  return data.value.state_labels?.[state]??stateLabels[state]??state
}
function turnLabel(direction:GroupTurnDirection){
  return direction==='turn_left'?'左转':'右转'
}
function turnIcon(direction:GroupTurnDirection):Component{
  return direction==='turn_left'?RotateCcw:RotateCw
}

function rejectedText(response:GroupCommandResult){
  if(!response.rejected.length)return ''
  const names=response.rejected.slice(0,3).map(item=>robotName(item.robot_id)).join('、')
  return `部分机器人未下发转向：${names}${response.rejected.length>3?' 等':''}`
}

function stopTurn(){
  turning.value=null
  if(turnTimer){clearInterval(turnTimer);turnTimer=undefined}
}

async function sendTurn(direction:GroupTurnDirection){
  if(turnInFlight||!canTurn.value)return
  turnInFlight=true
  try{
    const response=await postGroupCommand({type:'move',direction})
    const rejected=rejectedText(response)
    if(rejected){
      error.value=rejected
      stopTurn()
      turnStopQueued=true
    }
  }catch(e){
    error.value=e instanceof Error?e.message:'群控转向下发失败'
    stopTurn()
    turnStopQueued=true
  }finally{
    turnInFlight=false
    if(turnStopQueued){
      turnStopQueued=false
      if(!turning.value)void sendGroupStop()
    }
  }
}

async function sendGroupStop(){
  if(!apiReady.value||!data.value.enabled||!selectedRobots.value.length||stopInFlight)return
  stopInFlight=true
  try{
    const response=await postGroupCommand({type:'stop'})
    if(response.rejected.length&&!error.value){
      error.value=rejectedText(response).replace('转向','停止')
    }
  }catch(e){
    if(!error.value)error.value=e instanceof Error?e.message:'群控停止指令下发失败'
  }finally{
    stopInFlight=false
  }
}

function pressTurn(direction:GroupTurnDirection){
  if(!canTurn.value||turning.value===direction)return
  turning.value=direction
  error.value=''
  void sendTurn(direction)
  if(turnTimer)clearInterval(turnTimer)
  turnTimer=setInterval(()=>{
    if(turning.value===direction)void sendTurn(direction)
  },300)
}

function releaseTurn(direction:GroupTurnDirection){
  if(turning.value!==direction)return
  stopTurn()
  if(turnInFlight)turnStopQueued=true
  else void sendGroupStop()
}

function keyDirection(event:KeyboardEvent):GroupTurnDirection|null{
  if(event.ctrlKey||event.metaKey||event.altKey)return null
  const key=event.key.toLowerCase()
  if(key==='q')return 'turn_left'
  if(key==='e')return 'turn_right'
  return null
}

function onKeyDown(event:KeyboardEvent){
  if(event.repeat)return
  const target=event.target as HTMLElement|null
  if(target?.closest('input,textarea,select,[contenteditable="true"]'))return
  const direction=keyDirection(event)
  if(!direction)return
  event.preventDefault()
  pressTurn(direction)
}

function onKeyUp(event:KeyboardEvent){
  const direction=keyDirection(event)
  if(!direction)return
  event.preventDefault()
  releaseTurn(direction)
}

function onVisibilityChange(){
  if(document.hidden){
    stopTurn()
    void sendGroupStop()
  }
}

function reset(){
  phase.value='select'
  pending.value=null
  confirmChecked.value=false
  result.value=null
  error.value=''
}

function close(){
  if(sending.value)return
  stopTurn()
  if(turnInFlight)turnStopQueued=true
  else void sendGroupStop()
  emit('close')
}

onMounted(()=>{
  void load()
  window.addEventListener('keydown',onKeyDown)
  window.addEventListener('keyup',onKeyUp)
  document.addEventListener('visibilitychange',onVisibilityChange)
})
onUnmounted(()=>{
  window.removeEventListener('keydown',onKeyDown)
  window.removeEventListener('keyup',onKeyUp)
  document.removeEventListener('visibilitychange',onVisibilityChange)
  if(turning.value){
    stopTurn()
    void sendGroupStop()
  }
})
</script>

<template>
  <Modal :title="`群控 · ${brandName}`" subtitle="统一状态、动作与转向 · 前后左右运动仍在单机控制台" wide @close="close">
    <div class="group-panel">
      <div v-if="!loading" class="group-notice" :class="`is-${notice.tone}`" role="status">
        <ShieldCheck v-if="notice.tone==='ready'" :size="18"/>
        <ShieldAlert v-else :size="18"/>
        <span>{{notice.text}}</span>
        <button v-if="!apiReady" class="text-button" @click="load">重试</button>
      </div>
      <p v-if="error&&phase==='select'" class="form-error" role="alert">{{error}}</p>

      <div v-if="loading" class="group-loading"><LoaderCircle class="spinning" :size="22"/>正在读取群控通道…</div>

      <template v-else-if="phase==='select'">
        <div v-if="models.length" class="group-model-tabs">
          <button v-for="item in models" :key="item.model" class="group-model-tab" :class="{active:item.model===activeModel?.model}" :disabled="!!turning" @click="selectModel(item.model)">
            {{item.model}}<span>{{modelOnlineCount(item)}}</span>
          </button>
        </div>

        <div v-if="!models.length" class="group-empty">
          <Users :size="30"/>
          <strong>还没有{{brandName}}机器人</strong>
          <span>先在{{brandName}}品牌下登记设备，并等待遥测上线。</span>
        </div>

        <template v-else>
          <div class="group-summary">
            <div><strong>{{activeModel?.model}}</strong><span>{{selectable.length}} 台可群控 / {{robotsInModel.length}} 台设备</span></div>
            <button class="text-button" :disabled="!selectable.length||sending" @click="toggleAll">{{allSelected?'取消全选':'全选在线设备'}}</button>
          </div>

          <div class="group-schedule-row">
            <span><CalendarClock :size="16"/>把当前选中的群控动作编排成定时任务</span>
            <button class="text-button" :disabled="!selectedRobots.length||sending||!!turning" @click="openSchedule">去设置<CalendarClock :size="14"/></button>
          </div>

          <div class="group-robot-list">
            <label v-for="robot in robotsInModel" :key="robot.id" class="group-robot" :class="{disabled:!robot.selectable}">
              <input type="checkbox" :checked="selected.includes(robot.id)" :disabled="!robot.selectable||sending||!!turning" @change="toggle(robot.id)"/>
              <span class="group-robot-main">
                <strong>{{robot.name}}</strong>
                <span>{{robot.number}} · {{robot.zone||'未分配区域'}}</span>
              </span>
              <span class="group-robot-state" :class="{online:robot.online}"><span class="status-dot"></span>{{robot.online?'在线':'不在线'}}</span>
              <span v-if="!robot.selectable" class="group-robot-reason">{{robot.reason||'不可选择'}}</span>
            </label>
          </div>

          <div class="group-actions">
            <section v-if="turns.length" class="group-card turn-card">
              <header><RotateCcw :size="20"/><div><h3>统一转向</h3><span>按住转向，松开发送停止</span></div></header>
              <div class="group-turn-grid">
                <button v-for="direction in turns" :key="direction" class="group-turn-button" :class="{'is-active':turning===direction}" :disabled="!canTurn" @pointerdown.prevent="pressTurn(direction)" @pointerup="releaseTurn(direction)" @pointerleave="releaseTurn(direction)" @pointercancel="releaseTurn(direction)">
                  <component :is="turnIcon(direction)" :size="22"/>
                  <span>{{turnLabel(direction)}}</span>
                  <kbd>{{direction==='turn_left'?'Q':'E'}}</kbd>
                </button>
              </div>
              <p v-if="status?.scheduled" class="group-hint"><RotateCcw :size="14"/>按住按钮或 Q/E 下发，松开发送停止；群控指令带统一执行时间，到点同时执行；不需要二次确认。</p>
              <p v-else class="group-hint"><RotateCcw :size="14"/>按住按钮或 Q/E 立即下发，松开发送停止；不需要二次确认。</p>
            </section>

            <section class="group-card">
              <header><ShieldCheck :size="20"/><div><h3>统一状态</h3><span>状态与模式统一切换</span></div></header>
              <div v-if="states.length" class="group-state-grid">
                <button v-for="state in states" :key="state" class="group-state-button" :disabled="!canChoose" @click="chooseState(state)">
                  <component :is="stateIcons[state]??Gamepad2" :size="20"/><span>{{stateLabel(state)}}</span>
                </button>
              </div>
              <p v-else class="group-empty small">暂无可用状态</p>
              <p class="group-hint"><ShieldAlert :size="14"/>状态切换会先停止当前动作；下发后仅表示平台已发送。</p>
            </section>

            <section class="group-card">
              <header><Gamepad2 :size="20"/><div><h3>统一动作</h3><span>来自动作白名单</span></div></header>
              <div v-if="plainActions.length" class="group-action-grid">
                <button v-for="item in plainActions" :key="item.id" class="group-action-button" :disabled="!canChoose" @click="chooseAction(item.id)">
                  <Gamepad2 :size="18"/><span>{{item.label}}</span>
                </button>
              </div>
              <div v-if="lionActions.length" class="group-action-lion">
                <p class="group-action-title"><Sparkles :size="14"/>舞狮模式（先准备，再行走 / 表演）</p>
                <div class="group-action-grid">
                  <button v-for="item in lionActions" :key="item.id" class="group-action-button" :disabled="!canChoose" @click="chooseAction(item.id)">
                    <Sparkles :size="18"/><span>{{item.label}}</span>
                  </button>
                </div>
              </div>
              <p v-if="!actions.length" class="group-empty small">暂无可用动作</p>
              <p class="group-hint"><Gamepad2 :size="14"/>动作需要机器人处于对应模式，不在对应模式时控制桥会拒绝。<span v-if="brand==='booster'">手柄 LT + RT + 十字键上 也能触发同一动作。</span></p>
            </section>
          </div>

          <p class="group-hint movement-hint"><Move3d :size="15"/>群控只提供左转/右转；前后左右运动仍在单台设备控制台。</p>
        </template>
      </template>

      <template v-else-if="phase==='confirm'">
        <div class="group-confirm">
          <span class="group-confirm-icon"><ShieldAlert :size="25"/></span>
          <h3>确认{{pending?.type==='state'?'切换状态':'下发动作'}}</h3>
          <p>
            将向 <strong>{{selectedRobots.length}}</strong> 台 <strong>{{activeModel?.model}}</strong>
            同时{{pending?.type==='state'?'切换为':'下发'}}「<strong>{{commandText(pending)}}</strong>」。
          </p>
          <ul class="group-confirm-list">
            <li v-for="robot in selectedRobots" :key="robot.id">{{robot.name}} · {{robot.number}}</li>
          </ul>
          <div class="group-warning"><ShieldAlert :size="18"/><span>请确认机器人周围 2 米内无人、无障碍。</span></div>
          <label class="group-confirm-check">
            <input v-model="confirmChecked" type="checkbox" :disabled="sending"/>
            <span>我已确认现场安全</span>
          </label>
          <p v-if="!apiReady||!data.enabled" class="form-error">{{data.reason||'群控接口尚未启用'}}</p>
          <p v-if="error" class="form-error" role="alert">{{error}}</p>
          <div class="group-footer">
            <button class="button secondary" :disabled="sending" @click="back">返回修改</button>
            <button class="button primary" :disabled="!canDispatch" @click="dispatch">
              <LoaderCircle v-if="sending" class="spinning" :size="17"/><ShieldCheck v-else :size="17"/>
              {{sending?'正在下发…':'确认下发'}}
            </button>
          </div>
        </div>
      </template>

      <template v-else>
        <div v-if="result" class="group-result">
          <div class="group-result-head">
            <span class="group-result-icon" :class="{failed:!result.accepted.length}"><Check v-if="result.accepted.length" :size="24"/><X v-else :size="24"/></span>
            <div><h3>{{resultTitle}}</h3><p>群控编号 {{result.group_id}} · 「{{commandText(result.command)}}」</p></div>
          </div>
          <div class="group-result-list">
            <div v-for="item in result.accepted" :key="`ok-${item.robot_id}`" class="group-result-row accepted">
              <Check :size="16"/><span>{{robotName(item.robot_id)}}</span><strong>已下发</strong>
            </div>
            <div v-for="item in result.rejected" :key="`no-${item.robot_id}`" class="group-result-row rejected">
              <X :size="16"/><span>{{robotName(item.robot_id)}}</span><strong>{{item.reason}}</strong>
            </div>
          </div>
          <p class="group-hint"><ShieldCheck :size="14"/>「已下发」表示平台已发出 MQTT 指令，不代表机器人已执行完成。</p>
          <div class="group-footer">
            <button class="button secondary" @click="reset">继续群控</button>
            <button class="button primary" @click="close">完成</button>
          </div>
        </div>
      </template>
    </div>
  </Modal>
</template>

<style scoped>
.group-panel{display:flex;flex-direction:column;gap:14px}
.group-notice{display:flex;align-items:center;gap:8px;padding:9px 12px;border:1px solid var(--border);border-radius:11px;background:#f7fafb;color:var(--muted);font-size:12px;line-height:1.5}
.group-notice.is-ready{background:#f2fbf8;border-color:#c9eadf;color:#187a67}
.group-notice.is-warn{background:#fff8ee;border-color:#f3dfbd;color:#8a5b13}
.group-notice .text-button{margin-left:auto;white-space:nowrap}
.group-loading{display:flex;align-items:center;justify-content:center;gap:8px;padding:30px;color:var(--muted);font-size:13px}
.group-model-tabs{display:flex;gap:7px;overflow:auto;padding:1px 0}
.group-model-tab{display:flex;align-items:center;gap:6px;padding:8px 11px;border:1px solid var(--border);border-radius:10px;background:#fff;color:var(--muted);font-size:12px;cursor:pointer;white-space:nowrap}
.group-model-tab span{display:inline-grid;place-items:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:#f0f4f6;color:var(--muted);font-size:10px}
.group-model-tab.active{background:#eafaf5;border-color:#bfe7de;color:#12856f}
.group-model-tab.active span{background:#d2f1e8;color:#12856f}
.group-summary{display:flex;align-items:center;justify-content:space-between;gap:10px}
.group-summary>div{display:flex;flex-direction:column;gap:2px;min-width:0}
.group-summary strong{font-size:14px;color:var(--ink)}
.group-summary span{font-size:11px;color:var(--muted)}
.group-schedule-row{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 11px;border:1px dashed #d6e8e2;border-radius:10px;background:#f8fcfa;color:#6f8a80;font-size:10.5px;flex-wrap:wrap}
.group-schedule-row>span{display:flex;align-items:center;gap:5px;min-width:0}
.group-schedule-row .text-button{flex:none;color:#12856f}
.group-robot-list{display:flex;flex-direction:column;gap:6px;max-height:245px;overflow:auto;padding:2px}
.group-robot{display:flex;align-items:center;gap:9px;padding:9px 10px;border:1px solid var(--border);border-radius:11px;background:#fff;cursor:pointer;min-width:0}
.group-robot:hover{border-color:#c9e5de;background:#fbfefd}
.group-robot.disabled{opacity:.55;cursor:not-allowed;background:#fafcfc}
.group-robot input{width:16px;height:16px;accent-color:var(--mint);flex:none}
.group-robot-main{display:flex;flex-direction:column;gap:1px;min-width:0;flex:1}
.group-robot-main strong{font-size:12px;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.group-robot-main span{font-size:10px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.group-robot-state{display:flex;align-items:center;gap:4px;font-size:10px;color:var(--muted);white-space:nowrap}
.group-robot-state .status-dot{width:7px;height:7px;border-radius:50%;background:#aebcc5}
.group-robot-state.online{color:#12856f}
.group-robot-state.online .status-dot{background:var(--mint)}
.group-robot-reason{max-width:110px;color:#a14332;font-size:10px;line-height:1.4;text-align:right}
.group-actions{display:grid;grid-template-columns:1fr 1fr;gap:11px}
.turn-card{grid-column:1/-1}
.group-turn-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:11px}
.group-turn-button{display:flex;align-items:center;justify-content:center;gap:8px;padding:13px 10px;border:1px solid var(--border);border-radius:12px;background:#f7fafb;color:var(--ink);font-size:13px;font-weight:600;cursor:pointer;touch-action:none;user-select:none}
.group-turn-button:hover:not(:disabled){background:#eef8f6;border-color:#bfe7de}
.group-turn-button.is-active{background:#e2f7f1;border-color:#7fd2c1;color:#0f7d68;box-shadow:inset 0 0 0 1px #7fd2c1}
.group-turn-button:disabled{opacity:.45;cursor:not-allowed}
.group-turn-button kbd{padding:1px 5px;border:1px solid #dbe5e9;border-radius:5px;background:#fff;color:var(--muted);font-family:inherit;font-size:9px;font-weight:500}
.group-model-tab:disabled{opacity:.5;cursor:not-allowed}
.group-card{border:1px solid var(--border);border-radius:15px;padding:13px;background:#fff;min-width:0;display:flex;flex-direction:column}
.group-card header{display:flex;align-items:flex-start;gap:8px;color:var(--mint)}
.group-card header>div{display:flex;flex-direction:column;gap:1px;min-width:0}
.group-card h3{margin:0;font-size:14px;color:var(--ink)}
.group-card header span{font-size:10px;color:var(--muted)}
.group-state-grid{display:grid;grid-template-columns:1fr 1fr;gap:7px;margin-top:11px}
.group-state-button,.group-action-button{display:flex;align-items:center;justify-content:center;gap:6px;padding:10px 7px;border:1px solid var(--border);border-radius:11px;background:#f7fafb;color:var(--ink);font-size:12px;cursor:pointer}
.group-state-button:hover:not(:disabled),.group-action-button:hover:not(:disabled){background:#eef8f6;border-color:#bfe7de}
.group-state-button:disabled,.group-action-button:disabled{opacity:.45;cursor:not-allowed}
.group-action-grid{display:grid;grid-template-columns:1fr;gap:7px;margin-top:11px}
.group-action-button{padding:12px 8px}
.group-action-lion{margin-top:12px;padding:11px;border:1px solid rgba(190,140,30,.28);border-radius:13px;background:rgba(255,248,226,.55)}
.group-action-title{display:flex;align-items:center;gap:5px;margin:0;font-size:11px;font-weight:600;color:#8a6510}
.group-action-lion .group-action-grid{margin-top:9px}
.group-action-lion .group-action-button{border-color:rgba(190,140,30,.28);background:#fffaf0}
.group-hint{display:flex;align-items:flex-start;gap:5px;margin:10px 0 0;color:var(--muted);font-size:10px;line-height:1.5}
.group-hint svg{flex:none;margin-top:1px}
.group-hint.movement-hint{margin:0;font-size:11px}
.group-empty{display:flex;flex-direction:column;align-items:center;gap:5px;padding:28px 14px;border:1px dashed var(--border);border-radius:14px;text-align:center;color:var(--muted)}
.group-empty strong{font-size:13px;color:var(--ink)}
.group-empty span{font-size:11px;line-height:1.5}
.group-empty.small{padding:18px 10px;font-size:11px}
.group-confirm{display:flex;flex-direction:column;gap:10px;padding:2px 0}
.group-confirm-icon{display:grid;place-items:center;width:46px;height:46px;border-radius:14px;background:#fff4f1;color:#a14332}
.group-confirm h3{margin:0;font-size:19px;color:var(--ink)}
.group-confirm p{margin:0;font-size:13px;line-height:1.65;color:var(--ink)}
.group-confirm-list{display:flex;flex-direction:column;gap:4px;margin:0;padding:10px 12px;border:1px solid var(--border);border-radius:11px;background:#f8fbfc;list-style:none;max-height:145px;overflow:auto}
.group-confirm-list li{font-size:11px;color:var(--muted)}
.group-warning{display:flex;align-items:flex-start;gap:7px;padding:10px 12px;border:1px solid #f3dfbd;border-radius:11px;background:#fff8ee;color:#8a5b13;font-size:11px;line-height:1.5}
.group-warning svg{flex:none;margin-top:1px}
.group-confirm-check{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--ink);cursor:pointer}
.group-confirm-check input{width:16px;height:16px;accent-color:var(--mint)}
.group-footer{display:flex;justify-content:flex-end;gap:9px;margin-top:4px}
.group-footer .button{justify-content:center}
.group-result{display:flex;flex-direction:column;gap:11px}
.group-result-head{display:flex;align-items:center;gap:10px}
.group-result-icon{display:grid;place-items:center;width:46px;height:46px;border-radius:14px;background:#eafaf5;color:#12856f;flex:none}
.group-result-icon.failed{background:#fff4f1;color:#a14332}
.group-result-head h3{margin:0;font-size:19px;color:var(--ink)}
.group-result-head p{margin:2px 0 0;font-size:11px;color:var(--muted)}
.group-result-list{display:flex;flex-direction:column;gap:6px;max-height:230px;overflow:auto}
.group-result-row{display:flex;align-items:center;gap:7px;padding:9px 10px;border:1px solid var(--border);border-radius:10px;font-size:12px}
.group-result-row span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.group-result-row strong{font-size:11px;font-weight:600}
.group-result-row.accepted{background:#f7fdfb;border-color:#d4eee7;color:#187a67}
.group-result-row.rejected{background:#fff9f7;border-color:#f3d8d0;color:#a14332}
@media(max-width:720px){
  .group-actions{grid-template-columns:1fr}
  .group-robot-reason{max-width:82px}
}
</style>
