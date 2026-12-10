<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import type {Component} from 'vue'
import {ArrowDown,ArrowUp,CalendarClock,Check,CircleDot,Clock3,Goal,GripVertical,LoaderCircle,Lock,PersonStanding,Plus,Save,Sparkles,Square,Trash2,Timer,Unlock,Users,UserRound,ListOrdered} from 'lucide-vue-next'
import Modal from './Modal.vue'
import {api} from '../api'
import type {Schedule,ScheduleCatalog,ScheduleSeed,ScheduleStatus,ScheduleStep,ScheduleStepInput} from '../api'

// 定时任务面板：左侧是任务清单，右侧是「动作时间线 + 动作库」。
// 动作/状态全部来自后端 /schedules/catalog，前端不写死任何品牌白名单。
const props=defineProps<{seed?:ScheduleSeed|null}>()
const emit=defineEmits<{(e:'close'):void}>()

type DraftStep=ScheduleStepInput
type Draft={id:string;name:string;mode:'single'|'group';brand:string;model:string;robot_ids:string[];steps:DraftStep[];repeat_count:number;loop_delay_seconds:number;enabled:boolean}

const STATUS_LABELS:Record<ScheduleStatus,string>={scheduled:'待执行',pending:'等待启动',running:'运行中',stopping:'停止中',done:'已完成',stopped:'已停止',failed:'失败',disabled:'已关闭'}
const FALLBACK_STATE_LABELS:Record<string,string>={stand:'站立',unlock:'解锁',lock:'锁定',crouch:'蹲下',soccer:'足球模式',lion:'舞狮模式'}
const MODE_LABELS:Record<string,string>={prepare:'准备模式',walking:'行走模式',soccer:'足球模式'}
const stateIcons:Record<string,Component>={stand:PersonStanding,unlock:Unlock,lock:Lock,crouch:ArrowDown,soccer:Goal,lion:Sparkles}

const catalog=ref<ScheduleCatalog|null>(null)
const tasks=ref<Schedule[]>([])
const detail=ref<Schedule|null>(null)
const selectedId=ref('')
const loading=ref(true)
const busy=ref(false)
const error=ref('')
const notice=ref('')
const confirmDelete=ref(false)
const dragging=ref<number|null>(null)
const draggingStep=ref<DraftStep|null>(null)
const draft=ref<Draft>(emptyDraft())
const autoName=ref(true)
let timer:ReturnType<typeof setInterval>|undefined
let clockTimer:ReturnType<typeof setInterval>|undefined

const brands=computed(()=>catalog.value?.brands??[])
const brand=computed(()=>brands.value.find(item=>item.id===draft.value.brand)??null)
const models=computed(()=>brand.value?.models??[])
const model=computed(()=>models.value.find(item=>item.model===draft.value.model)??null)
const robots=computed(()=>model.value?.robots??[])
const schedulableRobots=computed(()=>robots.value.filter(robot=>robot.schedulable))
const selectedRobots=computed(()=>robots.value.filter(robot=>draft.value.robot_ids.includes(robot.id)))
const allSelected=computed(()=>schedulableRobots.value.length>0&&schedulableRobots.value.every(robot=>draft.value.robot_ids.includes(robot.id)))
const stateLabels=computed<Record<string,string>>(()=>({...FALLBACK_STATE_LABELS,...(model.value?.state_labels??{})}))
const actions=computed(()=>model.value?.actions??[])
const lionActions=computed(()=>actions.value.filter(action=>action.group==='lion'))
const plainActions=computed(()=>actions.value.filter(action=>action.group!=='lion'))
const states=computed(()=>model.value?.states??[])
const activeRun=computed(()=>detail.value?.runtime&&!detail.value.runtime.finished_at?detail.value.runtime:null)
const editorLocked=computed(()=>!!activeRun.value)
const taskOn=computed(()=>!!activeRun.value||(detail.value?.id===draft.value.id?detail.value.enabled:draft.value.enabled))
const cycleSeconds=computed(()=>draft.value.steps.reduce((total,step)=>total+(step.type==='wait'?step.seconds:(step.wait_after||0)),0)+Number(draft.value.loop_delay_seconds||0))
const cycleTotal=computed(()=>Math.max(0,Number(activeRun.value?.cycle_seconds??cycleSeconds.value??0)))
// 计时不要只依赖每秒一次的 API 快照：本地时钟按 cycle_started_at 推算，数字和
// 进度条才能连续变化；旧后端的 runtime 没有 cycle_started_at 时退回本轮起点。
const nowMs=ref(Date.now())
const cycleAnchor=ref<{key:string;at:number}|null>(null)
watch(activeRun,run=>{
  if(!run){cycleAnchor.value=null;return}
  const key=`${run.started_at??''}|${run.cycle}`
  if(cycleAnchor.value?.key===key)return
  const source=run.cycle_started_at??(run.cycle===1?run.started_at:null)
  const parsed=source?Date.parse(source):NaN
  cycleAnchor.value={key,at:Number.isFinite(parsed)?parsed:Date.now()}
},{immediate:true})
const cycleElapsed=computed(()=>cycleAnchor.value?Math.max(0,(nowMs.value-cycleAnchor.value.at)/1000):0)
const cycleRemaining=computed(()=>activeRun.value?Math.max(0,cycleTotal.value-cycleElapsed.value):0)
const timeProgress=computed(()=>cycleTotal.value>0?Math.min(100,Math.max(0,(cycleElapsed.value/cycleTotal.value)*100)):0)
const channelNotice=computed(()=>{
  if(!catalog.value)return {tone:'warn',text:'正在读取可调度能力…'}
  if(!catalog.value.control_enabled)return {tone:'warn',text:'控制功能未开启，无法创建或执行定时任务'}
  if(!catalog.value.channel_ready)return {tone:'warn',text:'控制通道未连接，执行前请检查 MQTT 控制桥'}
  return {tone:'ready',text:'控制通道已就绪，打开开关后由平台下发动作'}
})

function emptyDraft():Draft{
  return {id:'',name:'',mode:'single',brand:'',model:'',robot_ids:[],steps:[],repeat_count:1,loop_delay_seconds:120,enabled:false}
}
function operatorName(){return (localStorage.getItem('wm-user')||'本机操作员').trim().slice(0,32)}
function formatDateTime(iso:string|null){if(!iso)return '—';const date=new Date(iso);return Number.isNaN(date.getTime())?'—':date.toLocaleString('zh-CN',{hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}
function formatDuration(seconds:number){const total=Math.max(0,Math.round(seconds));const minutes=Math.floor(total/60);const rest=total%60;return minutes?`${minutes} 分 ${rest} 秒`:`${rest} 秒`}
function formatClock(seconds:number){
  const total=Math.max(0,Math.ceil(Number(seconds)||0))
  const hours=Math.floor(total/3600)
  const minutes=Math.floor((total%3600)/60)
  const rest=total%60
  return hours
    ?`${hours}:${String(minutes).padStart(2,'0')}:${String(rest).padStart(2,'0')}`
    :`${String(minutes).padStart(2,'0')}:${String(rest).padStart(2,'0')}`
}
function statusLabel(status:ScheduleStatus){return STATUS_LABELS[status]??status}
function statusTone(status:ScheduleStatus){return ['running','stopping','pending'].includes(status)?'live':['failed'].includes(status)?'bad':['done'].includes(status)?'done':'idle'}
function stepTitle(step:DraftStep){
  if(step.type==='wait')return '等待'
  if(step.type==='state')return stateLabels.value[step.state]??step.state
  return actions.value.find(action=>action.id===step.action_id)?.label??step.action_id
}
function stepMeta(step:DraftStep){
  if(step.type==='wait')return `暂停 ${formatDuration(step.seconds)}`
  if(step.type==='state')return '切换机器人状态'
  const action=actions.value.find(item=>item.id===step.action_id)
  if(!action)return '机器人动作'
  const parts=[MODE_LABELS[action.mode??'']||'',action.group==='lion'?'舞狮':'',action.id].filter(Boolean)
  return parts.join(' · ')
}
function stepIcon(step:DraftStep):Component{
  if(step.type==='wait')return Timer
  if(step.type==='state')return stateIcons[step.state]??CircleDot
  return Sparkles
}
function actionModeLabel(mode?:string){return MODE_LABELS[mode??'']??''}
// 舞蹈/起身这类自执行动作在机器人端是异步的：平台只确认指令已发出，没有“跳完”
// 回执。这里用白名单里的预计时长作为默认等待，避免下一步把动作打断。
function actionDuration(actionId:string, modelName=draft.value.model){
  let target=models.value.find(item=>item.model===modelName)
  if(!target){
    // fromSchedule 先于 draft.brand 赋值，按当前草稿品牌找不到型号时，回退到
    // catalog 里的全部品牌，避免旧任务的时间线没套上动作建议时长。
    for(const candidate of brands.value){
      target=candidate.models.find(item=>item.model===modelName)
      if(target)break
    }
  }
  return Math.max(0,Number(target?.actions.find(action=>action.id===actionId)?.duration??0))
}
function stepMinWait(step:DraftStep){return step.type==='action'?actionDuration(step.action_id):0}
function actionHint(action:{mode?:string;duration?:number|null}){
  return [actionModeLabel(action.mode),action.duration?`约 ${action.duration}s`:''].filter(Boolean).join(' · ')
}
function withRecommendedWait(step:DraftStep, modelName:string):DraftStep{
  if(step.type!=='action')return step
  const duration=actionDuration(step.action_id,modelName)
  return duration>step.wait_after?{...step,wait_after:duration}:step
}

function copyStep(step:DraftStep):DraftStep{
  return step.type==='wait'?{type:'wait',seconds:step.seconds}:step.type==='state'?{type:'state',state:step.state,wait_after:step.wait_after}:{type:'action',action_id:step.action_id,wait_after:step.wait_after}
}
function toInput(step:ScheduleStep):DraftStep{
  if(step.type==='wait')return {type:'wait',seconds:step.seconds}
  if(step.type==='state')return {type:'state',state:step.state,wait_after:step.wait_after??0}
  return {type:'action',action_id:step.action_id,wait_after:step.wait_after??0}
}

function locateRobot(robotId:string){
  for(const candidate of brands.value){
    for(const candidateModel of candidate.models){
      if(candidateModel.robots.some(robot=>robot.id===robotId))return {brand:candidate,model:candidateModel}
    }
  }
  return null
}
function applySeed(seed?:ScheduleSeed|null){
  if(!seed)return
  if(seed.robotIds?.length){
    const located=locateRobot(seed.robotIds[0])
    if(located){
      draft.value.brand=located.brand.id
      draft.value.model=located.model.model
    }
  }
  if(seed.brand&&brands.value.some(item=>item.id===seed.brand))draft.value.brand=seed.brand
  const selectedBrand=brands.value.find(item=>item.id===draft.value.brand)
  if(seed.model&&selectedBrand?.models.some(item=>item.model===seed.model))draft.value.model=seed.model
  const selectedModel=selectedBrand?.models.find(item=>item.model===draft.value.model)??selectedBrand?.models[0]
  if(seed.robotIds?.length)draft.value.robot_ids=[...new Set(seed.robotIds)]
  if(seed.name)draft.value.name=seed.name
  if(seed.robotIds&&seed.robotIds.length>1&&selectedBrand?.group_supported)draft.value.mode='group'
}
function ensureDefaults(){
  let selectedBrand=brands.value.find(item=>item.id===draft.value.brand)
  if(!selectedBrand){
    // 全局入口没有指定品牌时，优先落到已经登记真实机器人的品牌/型号，
    // 避免 K1 用户打开面板先看到一个空的高擎型号。
    selectedBrand=brands.value.find(item=>item.models.some(model=>model.robots.length))??brands.value[0]
    draft.value.brand=selectedBrand?.id??''
  }
  let selectedModel=selectedBrand?.models.find(item=>item.model===draft.value.model)
  if(!selectedModel){
    selectedModel=selectedBrand?.models.find(item=>item.robots.length)??selectedBrand?.models[0]
    draft.value.model=selectedModel?.model??''
  }
  draft.value.robot_ids=draft.value.robot_ids.filter(id=>selectedModel?.robots.some(robot=>robot.id===id&&robot.schedulable))
  if(draft.value.mode==='group'&&(!selectedBrand?.group_supported||!selectedModel))draft.value.mode='single'
  if(draft.value.mode==='single'&&draft.value.robot_ids.length>1)draft.value.robot_ids=draft.value.robot_ids.slice(0,1)
  if(!draft.value.steps.length&&selectedModel?.states.length)draft.value.steps=[{type:'state',state:selectedModel.states[0],wait_after:2}]
  if(!draft.value.name.trim())draft.value.name=defaultName()
}
function defaultName(){
  const who=draft.value.mode==='group'?`${draft.value.robot_ids.length||''} 台`.trim():selectedRobots.value[0]?.name??''
  return `${brand.value?.name??''} ${who} 定时任务`.replace(/\s+/g,' ').trim()
}

function newTask(seed?:ScheduleSeed|null){
  selectedId.value=''
  detail.value=null
  confirmDelete.value=false
  error.value=''
  notice.value=''
  autoName.value=true
  draft.value=emptyDraft()
  applySeed(seed??props.seed??null)
  ensureDefaults()
}
function fromSchedule(schedule:Schedule):Draft{
  return {
    id:schedule.id,
    name:schedule.name,
    mode:schedule.mode,
    brand:schedule.brand,
    model:schedule.model,
    robot_ids:[...schedule.robot_ids],
    steps:schedule.steps.map(step=>withRecommendedWait(toInput(step),schedule.model)),
    repeat_count:schedule.repeat_count,
    loop_delay_seconds:schedule.loop_delay_seconds,
    enabled:schedule.enabled,
  }
}
async function selectTask(id:string){
  if(busy.value)return
  selectedId.value=id
  error.value=''
  notice.value=''
  confirmDelete.value=false
  autoName.value=false
  try{
    const schedule=await api<Schedule>(`/schedules/${id}`)
    detail.value=schedule
    draft.value=fromSchedule(schedule)
  }catch(e){error.value=errorText(e)}
}
function errorText(value:unknown){return value instanceof Error?value.message:'请求失败，请稍后重试'}

async function loadCatalog(){
  try{catalog.value=await api<ScheduleCatalog>('/schedules/catalog')}
  catch(e){error.value=errorText(e)}
}
async function loadTasks(){
  try{tasks.value=await api<Schedule[]>('/schedules')}
  catch(e){if(!error.value)error.value=errorText(e)}
}
async function refresh(){
  if(busy.value||!catalog.value)return
  try{
    tasks.value=await api<Schedule[]>('/schedules')
    if(selectedId.value){
      const fresh=await api<Schedule>(`/schedules/${selectedId.value}`)
      const previousRun=activeRun.value
      detail.value=fresh
      // A finite task turns itself off when it finishes; keep the switch in sync
      // without overwriting the operator's unsaved steps.
      if(draft.value.id===fresh.id&&!activeRun.value){
        draft.value.enabled=fresh.enabled
        if(previousRun&&previousRun.status!==fresh.status&&['done','failed','stopped'].includes(fresh.status)){
          notice.value=fresh.status==='done'?'任务已完成，开关已自动关闭。':fresh.status==='failed'?'任务执行失败，开关已关闭，请检查运行日志。':'任务已停止，开关已关闭。'
        }
      }
    }
  }catch{}
}
async function retryLoad(){
  error.value=''
  loading.value=true
  await loadCatalog()
  await loadTasks()
  loading.value=false
  if(!draft.value.id)ensureDefaults()
}

function onBrandChange(){
  const selected=brand.value
  const nextModel=selected?.models.find(item=>item.robots.length)??selected?.models[0]
  draft.value.model=nextModel?.model??''
  draft.value.robot_ids=[]
  draft.value.steps=[]
  if(draft.value.mode==='group'&&!selected?.group_supported)draft.value.mode='single'
  if(nextModel?.states.length)draft.value.steps=[{type:'state',state:nextModel.states[0],wait_after:2}]
  if(autoName.value)draft.value.name=defaultName()
}
function onModelChange(){
  draft.value.robot_ids=[]
  if(draft.value.mode==='group'&&!brand.value?.group_supported)draft.value.mode='single'
}
function setMode(mode:'single'|'group'){
  if(mode==='group'&&!brand.value?.group_supported)return
  draft.value.mode=mode
  if(mode==='single'&&draft.value.robot_ids.length>1)draft.value.robot_ids=draft.value.robot_ids.slice(0,1)
}
function toggleRobot(id:string){
  const robot=robots.value.find(item=>item.id===id)
  if(!robot?.schedulable)return
  if(draft.value.mode==='single')draft.value.robot_ids=[id]
  else draft.value.robot_ids=draft.value.robot_ids.includes(id)?draft.value.robot_ids.filter(item=>item!==id):[...draft.value.robot_ids,id]
}
function toggleAll(){
  if(draft.value.mode==='single'){
    draft.value.robot_ids=schedulableRobots.value[0]?[schedulableRobots.value[0].id]:[]
    return
  }
  draft.value.robot_ids=allSelected.value?[]:schedulableRobots.value.map(robot=>robot.id)
}

function addState(state:string){draft.value.steps.push({type:'state',state,wait_after:2})}
function addAction(actionId:string){draft.value.steps.push({type:'action',action_id:actionId,wait_after:actionDuration(actionId)})}
function addWait(seconds=60){draft.value.steps.push({type:'wait',seconds})}
function removeStep(index:number){draft.value.steps.splice(index,1)}
function moveStep(index:number,delta:number){
  const next=index+delta
  if(next<0||next>=draft.value.steps.length)return
  const [step]=draft.value.steps.splice(index,1)
  draft.value.steps.splice(next,0,step)
}
function updateStepNumber(index:number,field:'seconds'|'wait_after',event:Event,min=0,max=3600){
  const value=Number((event.target as HTMLInputElement).value)
  const step=draft.value.steps[index]
  if(!step||!Number.isFinite(value))return
  if(field==='seconds'&&step.type==='wait')step.seconds=Math.min(max,Math.max(min,value))
  if(field==='wait_after'&&step.type!=='wait'){
    // 动作至少等到白名单里的预计时长，避免把正在跳的舞打断；用户只能往上加。
    const floor=step.type==='action'?Math.max(min,actionDuration(step.action_id)):min
    step.wait_after=Math.min(max,Math.max(floor,value))
  }
}

function startPaletteDrag(step:DraftStep,event:DragEvent){
  dragging.value=null
  draggingStep.value=copyStep(step)
  if(event.dataTransfer){event.dataTransfer.effectAllowed='copy';event.dataTransfer.setData('text/plain',step.type)}
}
function startStepDrag(index:number,event:DragEvent){
  dragging.value=index
  draggingStep.value=null
  if(event.dataTransfer){event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',String(index))}
}
function dropAt(index:number){
  const from=dragging.value
  if(from!==null){
    const [step]=draft.value.steps.splice(from,1)
    draft.value.steps.splice(from<index?index-1:index,0,step)
  }else if(draggingStep.value){
    draft.value.steps.splice(index,0,copyStep(draggingStep.value))
  }
  clearDrag()
}
function clearDrag(){dragging.value=null;draggingStep.value=null}

function definition(){
  return {
    name:draft.value.name.trim(),
    mode:draft.value.mode,
    brand:draft.value.brand,
    model:draft.value.model,
    robot_ids:[...draft.value.robot_ids],
    steps:draft.value.steps.map(step=>{
      if(step.type==='wait')return {type:'wait',seconds:step.seconds}
      if(step.type==='state')return {type:'state',state:step.state,wait_after:step.wait_after||0}
      return {type:'action',action_id:step.action_id,wait_after:step.wait_after||0}
    }),
    repeat_count:Number(draft.value.repeat_count),
    loop_delay_seconds:Number(draft.value.loop_delay_seconds||0),
  }
}
function savedDefinition(schedule:Schedule){
  return {
    name:schedule.name,
    mode:schedule.mode,
    brand:schedule.brand,
    model:schedule.model,
    robot_ids:[...schedule.robot_ids],
    steps:schedule.steps.map(toInput),
    repeat_count:Number(schedule.repeat_count),
    loop_delay_seconds:Number(schedule.loop_delay_seconds||0),
  }
}
const dirty=computed(()=>{
  if(!draft.value.id||!detail.value||detail.value.id!==draft.value.id)return true
  return JSON.stringify(definition())!==JSON.stringify(savedDefinition(detail.value))
})

function validate():string{
  if(!catalog.value?.control_enabled)return '控制功能未开启，无法创建定时任务'
  if(!draft.value.name.trim())return '请填写任务名称'
  if(!draft.value.brand||!draft.value.model)return '请选择品牌和型号'
  if(!draft.value.robot_ids.length)return '请至少选择一台机器人'
  if(draft.value.mode==='single'&&draft.value.robot_ids.length!==1)return '单机任务只能选择一台机器人'
  if(draft.value.mode==='group'&&!brand.value?.group_supported)return '该品牌暂不支持群控定时任务'
  if(!draft.value.steps.length)return '请至少添加一个动作或等待步骤'
  if(Number(draft.value.repeat_count)<0)return '重复次数不能小于 0'
  return ''
}
function buildPayload(){
  return {...definition(),operator:operatorName(),enabled:draft.value.enabled}
}
async function save(showNotice=true):Promise<Schedule|null>{
  if(editorLocked.value){error.value='任务正在运行，请先停止再编辑';return null}
  const problem=validate()
  if(problem){error.value=problem;return null}
  busy.value=true
  error.value=''
  notice.value=''
  try{
    const payload=buildPayload()
    const schedule=draft.value.id
      ?await api<Schedule>(`/schedules/${draft.value.id}`,{method:'PUT',body:JSON.stringify(payload)})
      :await api<Schedule>('/schedules',{method:'POST',body:JSON.stringify(payload)})
    detail.value=schedule
    selectedId.value=schedule.id
    draft.value.id=schedule.id
    draft.value.enabled=schedule.enabled
    await loadTasks()
    if(showNotice)notice.value='任务已保存'
    return schedule
  }catch(e){
    error.value=errorText(e)
    return null
  }finally{busy.value=false}
}
async function togglePower(){
  if(busy.value||activeRun.value?.stopping)return
  if(taskOn.value){await stopTask();return}
  // Turning the switch on saves an unsaved draft as "off" first, then flips the
  // switch through /start. This keeps the switch the only thing that starts a run.
  if(dirty.value){
    draft.value.enabled=false
    const saved=await save(false)
    if(!saved)return
  }
  busy.value=true
  error.value=''
  try{
    const started=await api<Schedule>(`/schedules/${draft.value.id}/start`,{method:'POST'})
    detail.value=started
    draft.value.enabled=true
    await loadTasks()
    notice.value=started.status==='pending'?'任务已开启，等待控制通道':'任务已开启'
  }catch(e){error.value=errorText(e)}
  finally{busy.value=false}
}
async function stopTask(){
  if(!detail.value||busy.value)return
  busy.value=true
  error.value=''
  try{
    const stopped=await api<Schedule>(`/schedules/${detail.value.id}/stop`,{method:'POST',body:JSON.stringify({operator:operatorName()})})
    detail.value=stopped
    draft.value.enabled=false
    await loadTasks()
    notice.value=stopped.status==='stopping'?'任务已关闭，正在停止':'任务已关闭'
  }catch(e){error.value=errorText(e)}
  finally{busy.value=false}
}
async function toggleTask(task:Schedule){
  if(busy.value)return
  // 列表里的开关也可能直接启动；先把当前任务未保存的改动（例如旧任务补齐的
  // 动作时长）落盘，否则会绕过编辑器里的时长迁移。
  if(!task.enabled&&detail.value?.id===task.id&&dirty.value){
    const saved=await save(false)
    if(!saved)return
    task=saved
  }
  busy.value=true
  error.value=''
  try{
    const updated=await api<Schedule>(`/schedules/${task.id}/${task.enabled?'stop':'start'}`,{
      method:'POST',
      body:task.enabled?JSON.stringify({operator:operatorName()}):undefined,
    })
    if(detail.value?.id===task.id){detail.value=updated;draft.value.enabled=updated.enabled}
    await loadTasks()
    notice.value=updated.enabled
      ?(updated.status==='pending'?'任务已开启，等待控制通道':'任务已开启')
      :'任务已关闭'
  }catch(e){error.value=errorText(e)}
  finally{busy.value=false}
}
async function deleteTask(){
  if(!detail.value||busy.value)return
  busy.value=true
  error.value=''
  try{
    await api(`/schedules/${detail.value.id}`,{method:'DELETE'})
    confirmDelete.value=false
    await loadTasks()
    newTask()
    notice.value='任务已删除'
  }catch(e){error.value=errorText(e)}
  finally{busy.value=false}
}
function close(){if(busy.value)return;emit('close')}

onMounted(async()=>{
  await loadCatalog()
  await loadTasks()
  loading.value=false
  if(tasks.value.length&&!props.seed)await selectTask(tasks.value[0].id)
  else newTask(props.seed)
  timer=setInterval(()=>void refresh(),1000)
  clockTimer=setInterval(()=>{nowMs.value=Date.now()},250)
})
onUnmounted(()=>{if(timer)clearInterval(timer);if(clockTimer)clearInterval(clockTimer)})
</script>

<template>
  <Modal title="定时任务" subtitle="把动作与状态编排成时间线 · 开关控制运行，支持单机与群控" fullscreen @close="close">
    <div class="schedule-shell">
      <aside class="schedule-sidebar">
        <header class="sidebar-head">
          <div><span class="eyebrow">AUTOMATION</span><h2>任务清单<span class="task-count">{{tasks.length}}</span></h2></div>
          <button class="icon-button" aria-label="新建定时任务" @click="newTask()"><Plus :size="19"/></button>
        </header>
        <button class="new-task-button" :class="{active:!draft.id}" @click="newTask()"><Plus :size="17"/>新建定时任务</button>
        <div class="task-list">
          <div v-for="task in tasks" :key="task.id" class="task-item" :class="{active:task.id===selectedId}" role="button" tabindex="0" @click="selectTask(task.id)" @keydown.enter="selectTask(task.id)">
            <span class="task-top">
              <span class="task-status" :class="`is-${statusTone(task.status)}`"><i></i>{{statusLabel(task.status)}}</span>
              <span class="task-right">
                <span class="task-mode"><Users v-if="task.mode==='group'" :size="13"/><UserRound v-else :size="13"/>{{task.mode==='group'?'群控':'单机'}}</span>
                <button class="task-power" :class="{on:task.enabled}" :disabled="busy" :aria-label="task.enabled?'关闭任务':'开启任务'" :aria-pressed="task.enabled" @click.stop="toggleTask(task)"><span class="power-track"><i></i></span></button>
              </span>
            </span>
            <strong>{{task.name}}</strong>
            <span class="task-meta">{{task.robots.length}} 台机器人 · {{task.steps.length}} 步</span>
            <span class="task-next">{{task.enabled?'已开启':'已关闭'}}{{task.last_run_at?` · 上次 ${formatDateTime(task.last_run_at)}`:''}}</span>
          </div>
          <div v-if="!tasks.length&&!loading" class="task-empty"><CalendarClock :size="26"/><span>还没有定时任务</span><small>在右侧编排第一个动作时间线</small></div>
        </div>
      </aside>

      <section class="schedule-main">
        <header class="editor-head">
          <div class="editor-title">
            <span class="eyebrow">{{draft.id?'EDIT SCHEDULE':'NEW SCHEDULE'}}</span>
            <h2>{{draft.name||'未命名任务'}}</h2>
            <p v-if="draft.id">更新于 {{formatDateTime(detail?.updated_at??null)}} · 预计每轮 {{formatDuration(cycleSeconds)}}</p>
            <p v-else>从左侧动作库拖入动作，或点击快速添加。</p>
          </div>
          <div class="editor-actions">
            <button class="power-switch" :class="{on:taskOn}" :disabled="busy||activeRun?.stopping" :aria-pressed="taskOn" :title="taskOn?'关闭任务并立即停止':'打开开关并立即执行'" @click="togglePower">
              <span class="power-track"><i></i></span>
              <span class="power-label">{{activeRun?(activeRun.stopping?'停止中…':activeRun.status==='pending'?'等待通道':'运行中'):(taskOn?'已开启':'已关闭')}}</span>
            </button>
            <button v-if="draft.id" class="button secondary" :disabled="busy||editorLocked" @click="confirmDelete=true"><Trash2 :size="16"/>删除</button>
            <button class="button primary" :disabled="busy||editorLocked" @click="save()">
              <LoaderCircle v-if="busy" class="spinning" :size="17"/><Save v-else :size="17"/>{{draft.id?'保存修改':'保存任务'}}
            </button>
          </div>
        </header>

        <div v-if="loading" class="schedule-loading"><LoaderCircle class="spinning" :size="24"/>正在读取定时任务…</div>
        <template v-else>
          <div v-if="error" class="schedule-alert is-bad" role="alert"><span>{{error}}</span><button class="text-button" @click="error=''">知道了</button></div>
          <div v-if="notice" class="schedule-alert is-ok" role="status"><Check :size="16"/><span>{{notice}}</span></div>
          <div class="channel-notice" :class="`is-${channelNotice.tone}`"><span class="status-dot" :class="{connected:channelNotice.tone==='ready'}"></span>{{channelNotice.text}}<button v-if="!catalog&&!loading" class="text-button" @click="retryLoad">重试</button></div>

          <div v-if="activeRun" class="run-banner">
            <span class="run-icon"><LoaderCircle class="spinning" :size="20"/></span>
            <div class="run-copy">
              <strong>第 {{activeRun.cycle}}<template v-if="!activeRun.infinite"> / {{activeRun.total_cycles}}</template> 轮 · {{activeRun.current_step?.label||'准备下发'}}</strong>
              <span>{{activeRun.infinite?'持续循环，直到手动停止':`共 ${activeRun.total_cycles} 轮`}} · 步骤 {{activeRun.step_index+1}} / {{activeRun.step_count}}</span>
            </div>
            <div class="run-clock">
              <div class="run-clock-head"><strong>{{formatClock(cycleRemaining)}}</strong><span>本轮剩余</span></div>
              <div class="run-progress time-progress"><i :style="{width:`${timeProgress}%`}"></i></div>
              <span class="run-clock-caption">已用 {{formatClock(cycleElapsed)}} / 预计 {{formatClock(cycleTotal)}}{{activeRun.infinite?' · 结束后重置':''}}</span>
            </div>
            <button class="button secondary small-button" :disabled="busy" @click="stopTask"><Square :size="14"/>停止</button>
          </div>

          <div v-if="editorLocked" class="schedule-alert is-warn"><span>任务正在执行，编辑已锁定；停止后可继续修改。</span></div>

          <div class="editor-scroll">
            <section class="editor-card">
              <header class="card-head"><div><h3>基本信息</h3><span>名称、机器人与执行方式</span></div><CalendarClock :size="19"/></header>
              <div class="field-grid">
                <label class="field"><span>任务名称</span><input v-model="draft.name" maxlength="60" placeholder="例如：K1 舞狮循环" :disabled="editorLocked" @input="autoName=false"/></label>
              </div>
              <div class="mode-row">
                <button class="mode-card" :class="{active:draft.mode==='single'}" :disabled="editorLocked" @click="setMode('single')">
                  <UserRound :size="19"/><span><strong>单机</strong><small>只控制一台机器人</small></span>
                </button>
                <button class="mode-card" :class="{active:draft.mode==='group'}" :disabled="editorLocked||!brand?.group_supported" @click="setMode('group')">
                  <Users :size="19"/><span><strong>群控</strong><small>{{brand?.group_supported?'同型号多台同步执行':'该品牌未开放群控'}}</small></span>
                </button>
              </div>
              <div class="field-grid two">
                <label class="field"><span>品牌</span><select v-model="draft.brand" :disabled="editorLocked" @change="onBrandChange"><option v-for="item in brands" :key="item.id" :value="item.id">{{item.name}}{{item.english?` · ${item.english}`:''}}</option></select></label>
                <label class="field"><span>型号</span><select v-model="draft.model" :disabled="editorLocked||!models.length" @change="onModelChange"><option v-for="item in models" :key="item.model" :value="item.model">{{item.model}}</option></select></label>
              </div>
              <div class="robot-picker">
                <div class="picker-head"><div><h4>{{draft.mode==='group'?'选择群控机器人':'选择控制机器人'}}</h4><span>{{selectedRobots.length}} 台已选 · {{schedulableRobots.length}} 台可调度</span></div><button class="text-button" :disabled="!schedulableRobots.length||editorLocked" @click="toggleAll">{{allSelected?'取消全选':'全选可调度'}}</button></div>
                <div v-if="!robots.length" class="picker-empty"><Users :size="18"/>该型号下还没有登记机器人</div>
                <label v-for="robot in robots" :key="robot.id" class="robot-row" :class="{disabled:!robot.schedulable,checked:draft.robot_ids.includes(robot.id)}">
                  <input type="checkbox" :checked="draft.robot_ids.includes(robot.id)" :disabled="!robot.schedulable||editorLocked" :multiple="draft.mode==='group'" @change="toggleRobot(robot.id)"/>
                  <span class="robot-check"><Check :size="13"/></span>
                  <span class="robot-main"><strong>{{robot.name}}</strong><span>{{robot.number}} · {{robot.zone||'未分配区域'}}</span></span>
                  <span class="robot-online" :class="{online:robot.online}"><i></i>{{robot.online?'在线':'离线'}}</span>
                  <span v-if="robot.reason" class="robot-reason">{{robot.reason}}</span>
                </label>
              </div>
              <div class="field-grid three">
                <label class="field"><span>重复次数</span><input v-model.number="draft.repeat_count" type="number" min="0" max="1000" step="1" :disabled="editorLocked"/><small>0 = 一直循环，直到关闭开关</small></label>
                <label class="field"><span>轮次间隔（秒）</span><input v-model.number="draft.loop_delay_seconds" type="number" min="0" max="3600" step="1" :disabled="editorLocked"/><small>每轮结束后等待再开始下一轮</small></label>
                <label class="field"><span>每轮预计</span><strong class="estimate">{{formatDuration(cycleSeconds)}}</strong><small>含等待步骤与轮次间隔</small></label>
              </div>
            </section>

            <div class="workspace">
              <section class="timeline-card">
                <header class="card-head"><div><h3>动作时间线</h3><span>拖动卡片排序 · 舞蹈/表演按动作时长跳完再继续</span></div><span class="step-count"><ListOrdered :size="15"/>{{draft.steps.length}} 步</span></header>
                <div class="step-list" @dragover.prevent @drop="dropAt(draft.steps.length)">
                  <div v-if="!draft.steps.length" class="step-empty"><GripVertical :size="22"/><strong>把左侧动作拖到这里</strong><span>也可以点击动作快速追加到末尾</span></div>
                  <article v-for="(step,index) in draft.steps" :key="index" class="step-card" :class="`is-${step.type}`" draggable="true" @dragstart="startStepDrag(index,$event)" @dragover.prevent @drop.stop="dropAt(index)">
                    <span class="step-grip" aria-hidden="true"><GripVertical :size="15"/></span>
                    <span class="step-index">{{index+1}}</span>
                    <span class="step-icon"><component :is="stepIcon(step)" :size="18"/></span>
                    <div class="step-copy">
                      <strong>{{stepTitle(step)}}</strong>
                      <span>{{stepMeta(step)}}</span>
                    </div>
                    <label v-if="step.type==='wait'" class="step-wait"><span>等待</span><input type="number" min="0.1" max="3600" step="1" :value="step.seconds" :disabled="editorLocked" @change="updateStepNumber(index,'seconds',$event,0.1)"/><em>秒</em></label>
                    <label v-else class="step-wait"><span>{{step.type==='action'?'动作时长':'后缓冲'}}</span><input type="number" :min="stepMinWait(step)" max="3600" step="0.5" :value="step.wait_after" :disabled="editorLocked" :title="stepMinWait(step)?`建议至少 ${stepMinWait(step)} 秒，避免下一步打断动作`:'这一步执行完后等待多久'" @change="updateStepNumber(index,'wait_after',$event)"/><em>秒</em></label>
                    <div class="step-tools">
                      <button class="icon-button" aria-label="上移" :disabled="index===0||editorLocked" @click="moveStep(index,-1)"><ArrowUp :size="15"/></button>
                      <button class="icon-button" aria-label="下移" :disabled="index===draft.steps.length-1||editorLocked" @click="moveStep(index,1)"><ArrowDown :size="15"/></button>
                      <button class="icon-button danger" aria-label="删除步骤" :disabled="editorLocked" @click="removeStep(index)"><Trash2 :size="15"/></button>
                    </div>
                  </article>
                  <button class="add-wait-button" :disabled="editorLocked" @click="addWait(60)"><Plus :size="15"/>添加等待 1 分钟</button>
                </div>
                <footer class="timeline-foot"><Clock3 :size="15"/><span>一轮 {{formatDuration(cycleSeconds)}} · {{draft.repeat_count===0?'无限循环':`共 ${draft.repeat_count} 轮`}} · 预计总时长 {{draft.repeat_count===0?'持续运行':formatDuration(cycleSeconds*draft.repeat_count)}}</span></footer>
              </section>

              <aside class="palette">
                <header><h3>动作库</h3><span>拖拽或点击添加</span></header>
                <div class="palette-group">
                  <h4>状态切换</h4>
                  <div class="chips">
                    <button v-for="state in states" :key="state" class="chip state-chip" :disabled="editorLocked" draggable="true" @dragstart="startPaletteDrag({type:'state',state,wait_after:2},$event)" @click="addState(state)">
                      <component :is="stateIcons[state]||CircleDot" :size="15"/>{{stateLabels[state]||state}}
                    </button>
                    <em v-if="!states.length" class="palette-empty">该型号没有登记状态</em>
                  </div>
                </div>
                <div v-if="lionActions.length" class="palette-group">
                  <h4>舞狮动作</h4>
                  <div class="chips">
                    <button v-for="action in lionActions" :key="action.id" class="chip lion-chip" :disabled="editorLocked" draggable="true" @dragstart="startPaletteDrag({type:'action',action_id:action.id,wait_after:actionDuration(action.id)},$event)" @click="addAction(action.id)">
                      <Sparkles :size="15"/>{{action.label}}<em v-if="actionHint(action)">{{actionHint(action)}}</em>
                    </button>
                  </div>
                </div>
                <div class="palette-group">
                  <h4>机器人动作</h4>
                  <div class="chips">
                    <button v-for="action in plainActions" :key="action.id" class="chip" :disabled="editorLocked" draggable="true" @dragstart="startPaletteDrag({type:'action',action_id:action.id,wait_after:actionDuration(action.id)},$event)" @click="addAction(action.id)">
                      {{action.label}}<em v-if="actionHint(action)">{{actionHint(action)}}</em>
                    </button>
                    <em v-if="!plainActions.length" class="palette-empty">该型号没有登记动作</em>
                  </div>
                </div>
                <div class="palette-group">
                  <h4>时间</h4>
                  <div class="chips">
                    <button class="chip wait-chip" :disabled="editorLocked" draggable="true" @dragstart="startPaletteDrag({type:'wait',seconds:60},$event)" @click="addWait(60)"><Timer :size="15"/>等待 1 分钟</button>
                    <button class="chip wait-chip" :disabled="editorLocked" draggable="true" @dragstart="startPaletteDrag({type:'wait',seconds:120},$event)" @click="addWait(120)"><Timer :size="15"/>等待 2 分钟</button>
                  </div>
                </div>
              </aside>
            </div>

            <details v-if="detail?.logs?.length" class="log-card">
              <summary><Clock3 :size="16"/>执行日志<span>{{detail.logs.length}} 条</span></summary>
              <div class="log-list">
                <div v-for="(log,index) in detail.logs" :key="index" class="log-row"><time>{{formatDateTime(log.at)}}</time><span>{{log.message}}</span></div>
              </div>
            </details>

            <div v-if="confirmDelete" class="delete-card">
              <div><strong>删除「{{draft.name}}」？</strong><span>任务会从清单中移除，已下发的动作不会被撤回。</span></div>
              <div><button class="button secondary small-button" @click="confirmDelete=false">保留</button><button class="button danger-button small-button" :disabled="busy" @click="deleteTask">确认删除</button></div>
            </div>
          </div>
        </template>
      </section>
    </div>
  </Modal>
</template>

<style scoped>
.schedule-shell{display:grid;grid-template-columns:264px minmax(0,1fr);gap:18px;height:calc(100dvh - 110px);min-height:560px}
.schedule-sidebar{display:flex;flex-direction:column;min-height:0;border:1px solid var(--border);border-radius:18px;background:linear-gradient(165deg,#f8fdfb,#f6f9fd 60%,#fff);padding:14px;overflow:hidden}
.sidebar-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;margin-bottom:12px}
.sidebar-head h2{display:flex;align-items:center;gap:7px;margin-top:3px;font-size:18px;letter-spacing:-.3px}
.task-count{display:inline-grid;place-items:center;min-width:20px;height:20px;padding:0 6px;border-radius:999px;background:#e2f5ef;color:#12856f;font-size:11px;font-weight:600}
.new-task-button{display:flex;align-items:center;justify-content:center;gap:7px;padding:9px 10px;border:1px dashed #b9ded5;border-radius:11px;color:#12856f;font-size:12px;font-weight:600;background:#f2fbf8;transition:.2s}
.new-task-button:hover,.new-task-button.active{background:#e5f8f1;border-color:#75cbb8}
.task-list{display:flex;flex-direction:column;gap:7px;margin-top:10px;overflow-y:auto;padding-right:2px}
.task-item{display:flex;flex-direction:column;gap:4px;padding:10px 11px;border:1px solid transparent;border-radius:12px;text-align:left;background:transparent;cursor:pointer;transition:.18s}
.task-item:hover{background:#fff;border-color:#e4eff0}
.task-item.active{background:#fff;border-color:#a9ded2;box-shadow:0 5px 16px #2f8d7a12}
.task-item:focus-visible{outline:2px solid #8fd9c8;outline-offset:2px}
.task-top{display:flex;align-items:center;justify-content:space-between;gap:6px}
.task-right{display:inline-flex;align-items:center;gap:7px}
.task-status{display:inline-flex;align-items:center;gap:4px;font-size:10px;font-weight:600;color:#7d8f99}
.task-status i{width:6px;height:6px;border-radius:50%;background:#aab8c2}
.task-status.is-live{color:#12856f}.task-status.is-live i{background:#19b99c;box-shadow:0 0 0 3px #19b99c20}
.task-status.is-done{color:#2673b5}.task-status.is-done i{background:#4b9be0}
.task-status.is-bad{color:#c65b68}.task-status.is-bad i{background:#df7b85}
.task-mode{display:inline-flex;align-items:center;gap:3px;font-size:10px;color:#8c9ca8}
.task-power{display:inline-flex;align-items:center;border:0;background:transparent;padding:2px;cursor:pointer}
.task-power:disabled{opacity:.5;cursor:not-allowed}
.task-power .power-track{width:26px;height:15px}
.task-power .power-track i{width:11px;height:11px}
.task-power.on .power-track{background:#19b99c}
.task-power.on .power-track i{transform:translateX(11px)}
.task-item strong{font-size:12.5px;line-height:1.35;color:#2b4048;overflow-wrap:anywhere}
.task-meta,.task-next{font-size:10.5px;color:#94a3ad;line-height:1.4}
.task-next{color:#7c949e}
.task-empty{display:flex;flex-direction:column;align-items:center;gap:5px;padding:28px 10px;color:#9aacb6;text-align:center;font-size:12px}
.task-empty small{font-size:10.5px;color:#b0bcc4}
.schedule-main{display:flex;flex-direction:column;min-width:0;min-height:0}
.editor-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;flex:none;padding:2px 2px 12px}
.editor-title h2{margin:2px 0 2px;font-size:25px;letter-spacing:-.6px;line-height:1.25}
.editor-title p{font-size:11.5px;color:#93a1aa}
.editor-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.power-switch{display:inline-flex;align-items:center;gap:8px;height:38px;padding:0 12px;border:1px solid #d7e4e7;border-radius:11px;background:#f8fbfc;color:#60747e;font-size:12px;font-weight:600;transition:.2s}
.power-switch:hover:not(:disabled){border-color:#b9d7d0;background:#fff}
.power-switch.on{background:#eff9f5;border-color:#b5e3d8;color:#12856f}
.power-switch:disabled{opacity:.6;cursor:not-allowed}
.power-track{position:relative;width:34px;height:20px;flex:none;border-radius:999px;background:#dbe4e9;transition:.2s}
.power-track i{position:absolute;left:2px;top:2px;width:16px;height:16px;border-radius:50%;background:#fff;box-shadow:0 1px 3px #24433c24;transition:.2s}
.power-switch.on .power-track{background:#19b99c}
.power-switch.on .power-track i{transform:translateX(14px)}
.power-label{white-space:nowrap}
.schedule-loading{display:flex;align-items:center;justify-content:center;gap:10px;flex:1;color:#8c9ca8;font-size:13px}
.schedule-alert,.channel-notice{display:flex;align-items:center;gap:8px;margin:0 2px 10px;padding:9px 12px;border-radius:11px;font-size:12px;line-height:1.45}
.schedule-alert.is-bad{background:#fff5f6;border:1px solid #f4d4d9;color:#b64c5a}
.schedule-alert.is-ok{background:#f1fbf7;border:1px solid #ccece3;color:#12856f}
.schedule-alert.is-warn{background:#fffaf0;border:1px solid #f2e3bf;color:#9b7a2c}
.schedule-alert .text-button{margin-left:auto;flex:none}
.channel-notice{background:#f7fafc;border:1px solid #e8eef2;color:#7d909a}
.channel-notice.is-ready{background:#f3fbf8;border-color:#d3eee7;color:#12856f}
.channel-notice .status-dot{background:#aab8c2}
.channel-notice .status-dot.connected{background:#19b99c}
.run-banner{display:flex;align-items:center;gap:12px;margin:0 2px 12px;padding:12px 14px;border:1px solid #c8eadf;border-radius:14px;background:linear-gradient(135deg,#effaf6,#f4f9ff)}
.run-icon{display:grid;place-items:center;width:36px;height:36px;flex:none;border-radius:11px;background:#dcf5ed;color:#12856f}
.run-copy{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}
.run-copy strong{font-size:12.5px;color:#24433c}
.run-copy span{font-size:10.5px;color:#7e9690}
.run-clock{display:flex;flex-direction:column;gap:4px;flex:0 0 218px;min-width:180px}
.run-clock-head{display:flex;align-items:baseline;justify-content:space-between;gap:8px}
.run-clock-head strong{font-size:17px;line-height:1.1;color:#0b7f6b;font-variant-numeric:tabular-nums;letter-spacing:.02em}
.run-clock-head span{font-size:10.5px;color:#7e9690;white-space:nowrap}
.run-clock-caption{font-size:10.5px;color:#8aa09a;white-space:nowrap}
.run-progress{width:100%;height:6px;border-radius:999px;background:#dceee9;overflow:hidden;flex:none}
.run-progress i{display:block;height:100%;background:linear-gradient(90deg,#19b99c,#39a7e8);border-radius:inherit;transition:width .55s linear}
.editor-scroll{flex:1;min-height:0;overflow-y:auto;padding:0 2px 22px;display:flex;flex-direction:column;gap:12px}
.editor-card,.timeline-card,.log-card{border:1px solid var(--border);border-radius:17px;background:#fff;box-shadow:var(--shadow)}
.editor-card{padding:15px 16px}
.card-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:13px}
.card-head h3{font-size:14px}
.card-head span{display:block;margin-top:2px;font-size:10.5px;color:#95a4ad}
.card-head>svg{color:#9db0b8}
.field-grid{display:grid;gap:11px;margin-bottom:12px}
.field-grid.two{grid-template-columns:repeat(2,minmax(0,1fr))}
.field-grid.three{grid-template-columns:repeat(3,minmax(0,1fr))}
.field{display:flex;flex-direction:column;gap:5px;min-width:0}
.field>span{font-size:11px;font-weight:600;color:#5d7480}
.field input,.field select{width:100%;padding:8px 10px;border:1px solid #dde8ed;border-radius:9px;background:#fbfdfe;color:#2a3e47;font-size:12px;outline:none;transition:.18s}
.field input:focus,.field select:focus{border-color:#6fd0bc;background:#fff;box-shadow:0 0 0 3px #1cc3a312}
.field input:disabled,.field select:disabled{background:#f4f7f9;color:#93a3ac}
.field small{font-size:10px;color:#9eacb4;line-height:1.4}
.field .estimate{display:flex;align-items:center;min-height:35px;padding:8px 10px;border:1px dashed #cfe6df;border-radius:9px;background:#f7fcfa;color:#12856f;font-size:15px}
.mode-row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin-bottom:12px}
.mode-card{display:flex;align-items:center;gap:9px;padding:10px 12px;border:1px solid #e0e9ee;border-radius:11px;background:#fbfdfe;text-align:left;color:#70858f;transition:.18s}
.mode-card span{display:flex;flex-direction:column;gap:1px}
.mode-card strong{font-size:12px;color:#3b545e}
.mode-card small{font-size:10px;color:#9aaab2}
.mode-card.active{border-color:#7fd2c1;background:#f0fbf7;color:#12856f;box-shadow:0 0 0 2px #19b99c14}
.mode-card.active strong{color:#0f7b68}
.mode-card:disabled{opacity:.55}
.robot-picker{border:1px solid #e6eef2;border-radius:12px;padding:10px 11px;margin-bottom:12px;background:#fbfdfe}
.picker-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;margin-bottom:7px}
.picker-head h4{font-size:11px;color:#4e6772}
.picker-head span{display:block;font-size:10px;color:#9aaab2;margin-top:1px}
.robot-row{display:flex;align-items:center;gap:7px;padding:6px 5px;border-radius:8px;font-size:11px;color:#546c77;cursor:pointer;position:relative}
.robot-row:hover{background:#f1f8f6}
.robot-row.disabled{cursor:not-allowed;opacity:.58}
.robot-row input{position:absolute;opacity:0;pointer-events:none}
.robot-check{display:grid;place-items:center;width:15px;height:15px;flex:none;border:1px solid #c8d7de;border-radius:5px;background:#fff;color:transparent}
.robot-row.checked .robot-check{background:#19b99c;border-color:#19b99c;color:#fff}
.robot-main{display:flex;flex-direction:column;gap:0;min-width:0;flex:1}
.robot-main strong{font-size:11.5px;color:#334d57;overflow-wrap:anywhere}
.robot-main span{font-size:10px;color:#9aaab2}
.robot-online{display:inline-flex;align-items:center;gap:3px;flex:none;font-size:10px;color:#a1afb7}
.robot-online i{width:5px;height:5px;border-radius:50%;background:#b4c1c8}
.robot-online.online{color:#12856f}.robot-online.online i{background:#19b99c}
.robot-reason{flex:none;max-width:170px;font-size:9.5px;color:#b08a43;text-align:right;line-height:1.35}
.picker-empty{display:flex;align-items:center;gap:7px;padding:12px 6px;font-size:11px;color:#9aaab2}
.workspace{display:grid;grid-template-columns:minmax(0,1fr) 268px;gap:12px;align-items:start}
.timeline-card{display:flex;flex-direction:column;min-height:360px;padding:15px 16px}
.step-count{display:inline-flex!important;align-items:center;gap:4px;margin:0!important;padding:4px 8px;border-radius:999px;background:#f2f7f9;color:#7d949e!important;font-size:10px!important}
.step-list{display:flex;flex-direction:column;gap:7px;flex:1;padding:2px;border-radius:12px;transition:.2s}
.step-empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:5px;min-height:170px;border:1.5px dashed #d7e6e4;border-radius:13px;color:#9eb0b6;text-align:center;font-size:11px;background:#fbfdfd}
.step-empty strong{font-size:12px;color:#7f969f}
.step-empty span{font-size:10px;color:#a9b7be}
.step-card{display:flex;align-items:center;gap:8px;padding:8px 9px;border:1px solid #e7eef1;border-radius:11px;background:#fff;box-shadow:0 2px 8px #2a526508;cursor:grab;transition:.15s}
.step-card:hover{border-color:#c7e3dc;box-shadow:0 4px 14px #2a8a7410}
.step-card.is-wait{background:#f9fbfd;border-style:dashed}
.step-card.is-state{border-left:3px solid #63bfae}
.step-card.is-action{border-left:3px solid #6ba9dc}
.step-card:active{cursor:grabbing}
.step-grip{color:#b6c4ca;flex:none;display:grid;place-items:center}
.step-index{display:grid;place-items:center;width:19px;height:19px;flex:none;border-radius:6px;background:#f0f5f7;color:#80949d;font-size:10px;font-weight:600}
.step-icon{display:grid;place-items:center;width:30px;height:30px;flex:none;border-radius:9px;background:#eef9f5;color:#12856f}
.step-card.is-action .step-icon{background:#eef5fc;color:#2879b6}
.step-card.is-wait .step-icon{background:#f4f6f8;color:#8497a0}
.step-copy{display:flex;flex-direction:column;gap:1px;min-width:0;flex:1}
.step-copy strong{font-size:12px;color:#304a54;overflow-wrap:anywhere}
.step-copy span{font-size:9.5px;color:#9aaab2;line-height:1.35}
.step-wait{display:flex;align-items:center;gap:4px;flex:none;font-size:9.5px;color:#8fa0a9}
.step-wait input{width:48px;padding:4px 5px;border:1px solid #dde8ed;border-radius:6px;background:#fbfdfe;font-size:11px;text-align:right;outline:none}
.step-wait input:focus{border-color:#6fd0bc}
.step-wait em{font-style:normal;color:#a5b2b9}
.step-tools{display:flex;align-items:center;gap:0;flex:none}
.step-tools .icon-button{width:24px;height:24px;border-radius:6px}
.step-tools .icon-button.danger{color:#cf7d86}
.add-wait-button{display:flex;align-items:center;justify-content:center;gap:5px;margin-top:2px;padding:7px;border:1px dashed #d8e5ea;border-radius:9px;color:#7f959f;font-size:10.5px;background:#fbfdfd}
.add-wait-button:hover{color:#12856f;border-color:#a9d8cd;background:#f5fcfa}
.timeline-foot{display:flex;align-items:center;gap:5px;margin-top:10px;padding-top:9px;border-top:1px solid #f0f4f6;font-size:10px;color:#9aaab2}
.palette{border:1px solid var(--border);border-radius:17px;background:#fff;box-shadow:var(--shadow);padding:13px 13px 15px;display:flex;flex-direction:column;gap:12px}
.palette>header h3{font-size:13px}
.palette>header span{display:block;margin-top:1px;font-size:10px;color:#9aaab2}
.palette-group h4{font-size:10px;letter-spacing:.4px;color:#8498a2;margin-bottom:6px}
.chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{display:inline-flex;align-items:center;gap:4px;padding:6px 8px;border:1px solid #dfe9ee;border-radius:8px;background:#fbfdfe;color:#43606b;font-size:10.5px;transition:.16s;text-align:left}
.chip:hover{border-color:#8fd4c7;background:#f0fbf7;color:#0f7b68}
.chip:active{transform:scale(.97)}
.chip em{font-style:normal;padding:1px 4px;border-radius:4px;background:#eef3f6;color:#8ba0aa;font-size:8.5px}
.state-chip{background:#f4fbf8;border-color:#d5ece6}
.lion-chip{background:#fff9f1;border-color:#f0e2c9;color:#9a7436}
.lion-chip:hover{background:#fff4e2;border-color:#e2c79b;color:#8a6225}
.wait-chip{background:#f7fafc;color:#637b86}
.palette-empty{font-size:10px;color:#aab8bf;font-style:normal;padding:4px 2px}
.log-card{padding:11px 14px}
.log-card summary{display:flex;align-items:center;gap:7px;cursor:pointer;font-size:11.5px;color:#536b76;list-style:none}
.log-card summary::-webkit-details-marker{display:none}
.log-card summary span{margin-left:auto;font-size:10px;color:#9aaab2}
.log-list{display:flex;flex-direction:column;gap:4px;max-height:180px;overflow-y:auto;margin-top:9px;padding-top:8px;border-top:1px solid #f0f4f6}
.log-row{display:flex;gap:9px;font-size:10px;line-height:1.5;color:#6e8490}
.log-row time{flex:none;color:#a3b1b8;font-variant-numeric:tabular-nums}
.delete-card{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:12px 14px;border:1px solid #f0d5da;border-radius:13px;background:#fff8f9;flex-wrap:wrap}
.delete-card>div:first-child{display:flex;flex-direction:column;gap:2px}
.delete-card strong{font-size:12px;color:#a94553}
.delete-card span{font-size:10.5px;color:#b87a83}
.delete-card>div:last-child{display:flex;gap:7px}
.danger-text{color:#b64c5a}
.button.danger-button{background:#fff;border:1px solid #eab6be;color:#b64c5a}
.spinning{animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
@media (max-width:1100px){
  .schedule-shell{grid-template-columns:224px minmax(0,1fr)}
  .workspace{grid-template-columns:minmax(0,1fr) 236px}
  .field-grid.three{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media (max-width:860px){
  .schedule-shell{display:flex;flex-direction:column;height:auto;min-height:0}
  .schedule-sidebar{max-height:220px}
  .task-list{flex-direction:row;overflow-x:auto;overflow-y:hidden;padding-bottom:4px}
  .task-item{min-width:190px}
  .schedule-main{min-height:0}
  .editor-scroll{overflow:visible}
  .workspace{grid-template-columns:minmax(0,1fr)}
  .palette{order:-1}
  .editor-actions{width:100%}
  .editor-actions .button{flex:1;justify-content:center}
  .editor-actions .power-switch{flex:1;justify-content:center}
}
@media (max-width:620px){
  .field-grid.two,.field-grid.three,.mode-row{grid-template-columns:minmax(0,1fr)}
  .step-wait span{display:none}
  .run-banner{flex-wrap:wrap}
  .run-clock{flex:1 1 100%;order:3}
  .run-clock-caption{white-space:normal}
  .robot-reason{display:none}
}
</style>
