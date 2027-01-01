<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {ArrowUpRight,ArrowLeft,ArrowRight,Plus,Search,WifiOff,ChevronRight,ChevronDown,LayoutGrid,Cctv,UserRound,Settings2,LogOut,Bell,RefreshCw,Activity,ShieldCheck,BatteryMedium,MapPin,Box,Radio,Thermometer,Clock3,CheckCheck,Info,Trash2,LoaderCircle,Network,FlaskConical,TriangleAlert,PlugZap,Pencil,Gamepad2,Users,CalendarClock,Music} from 'lucide-vue-next'
import VenueCameraPlayer from './components/VenueCameraPlayer.vue'
import {api,apiBase} from './api'
import type {Brand,Robot,Camera,CameraGateway,NvrStatus,NvrChannel,ScheduleSeed} from './api'
import unitreePhoto from './assets/robots/unitree.webp'
import hightorquePhoto from './assets/robots/hightorque.webp'
import futureDynamicsPhoto from './assets/robots/future-dynamics.webp'
import boosterPhoto from './assets/robots/booster.webp'
import engineaiPhoto from './assets/robots/engineai.webp'
import agibotPhoto from './assets/robots/agibot.webp'
import agibotHeroPhoto from './assets/robots/agibot-hero.webp'
import Modal from './components/Modal.vue'
import G1Control from './components/G1Control.vue'
import RobotControl from './components/RobotControl.vue'
import GroupControl from './components/GroupControl.vue'
import SchedulePanel from './components/SchedulePanel.vue'
import BandControl from './components/BandControl.vue'
import {bandActive,bandConnected} from './band/show'

const brandPhotos:Record<string,{src:string;alt:string}>={
  unitree:{src:unitreePhoto,alt:'宇树 G1 机器人'},
  hightorque:{src:hightorquePhoto,alt:'高擎 Hi 机器人'},
  future_dynamics:{src:futureDynamicsPhoto,alt:'未来动力机器人'},
  booster:{src:boosterPhoto,alt:'Booster K1 机器人'},
  engineai:{src:engineaiPhoto,alt:'众擎 PM01 机器人'},
  agibot:{src:agibotPhoto,alt:'智元 灵犀 X2 机器人'},
}

type Tab='robots'|'cameras'|'band'|'profile'
const tab=ref<Tab>('robots'),brandId=ref(''),brands=ref<Brand[]>([]),robots=ref<Robot[]>([]),cameras=ref<Camera[]>([])
const loading=ref(true),refreshing=ref(false),backendOnline=ref(false),error=ref(''),search=ref(''),filter=ref('all'),lastSync=ref('')
const modal=ref<'robot'|'camera'|'settings'|'history'|null>(null),detailId=ref(''),controlId=ref(''),groupOpen=ref(false),scheduleOpen=ref(false),scheduleSeed=ref<ScheduleSeed|null>(null),submitting=ref(false),formError=ref('')
const toast=ref(''),toastTimer=ref<ReturnType<typeof setTimeout>>(),confirmDelete=ref(false)
const demoLoading=ref(false),showLogin=ref(localStorage.getItem('wm-logged-out')==='1'),loginName=ref(localStorage.getItem('wm-user')||'场馆工作人员')
const userName=ref(localStorage.getItem('wm-user')||'场馆工作人员'),historyRows=ref<{received_at:string;battery_percent:number|null;health_status:string;operating_state:string}[]>([])
const historyLoading=ref(false),historyError=ref(''),settingsBase=ref(apiBase()),settingsError=ref(''),settingsSaving=ref(false)
const showProfileEdit=ref(false),profileDraft=ref('')
const form=ref({brand:'unitree',model:'G1',number:'',name:'',ip:'',port:8091,zone:'主展厅',source:'real' as 'real'|'demo'})
const cameraForm=ref({name:'',ip:'',zone:'主展厅'})
const cameraViewer=ref<Camera|null>(null),cameraGateway=ref<CameraGateway>({state:'unconfigured',reason:''})
const nvr=ref<NvrStatus|null>(null)
let nvrFetchedAt=0
const nvrByIp=computed<Record<string,NvrChannel>>(()=>Object.fromEntries((nvr.value?.channels??[]).map(c=>[c.ip,c])))
function hasSnapshot(camera:Camera){return !!nvr.value&&nvr.value.state!=='unconfigured'&&!!nvrByIp.value[camera.ip]}
const nvrLabel=computed(()=>{const n=nvr.value;if(!n)return '';if(n.state!=='online')return '录像机异常';const on=n.channels.filter(c=>c.online!==false).length;return `录像机 ${on}/${n.channels.length} 路在线 · ${n.reason||'硬盘正常'}`})
const nvrTitle=computed(()=>{const n=nvr.value;if(!n)return '';const dev=n.device?`${n.device.model} ${n.device.firmware}`:'';const disks=n.disks.map(d=>`盘${d.id} ${d.status} ${d.capacity_gb??'?'}GB（剩余 ${d.free_gb??'?'}GB，满盘后循环覆盖）`).join('\n');return [dev,disks,n.state!=='online'?n.reason:''].filter(Boolean).join('\n')})
function loadNvr(){if(tab.value!=='cameras'||Date.now()-nvrFetchedAt<10000)return;nvrFetchedAt=Date.now();void api<NvrStatus>('/cameras/nvr').then(n=>{nvr.value=n}).catch(()=>undefined)}
const cameraGatewayLabel=computed(()=>cameraGateway.value.state==='running'?'视频网关在线':cameraGateway.value.state==='starting'?'视频网关启动中':cameraGateway.value.state==='error'?'视频网关异常':'视频流待接入')
const selectedBrand=computed(()=>brands.value.find(b=>b.id===brandId.value))
const selectedRobot=computed(()=>robots.value.find(r=>r.id===detailId.value))
const controlRobot=computed(()=>robots.value.find(r=>r.id===controlId.value))
const isG1ControlTarget=(robot:Robot|undefined)=>!!robot&&robot.source==='real'&&robot.brand==='unitree'&&(robot.model??'').trim().toLowerCase()==='g1'&&robot.number==='G1-001'
const controlEntryText=(robot:Robot)=>isG1ControlTarget(robot)
  ?(robot.control_enabled?'宇树 G1 独立控制：组合移动、六种状态与机器人 ACK 回执。':'宇树控制通道尚未启用，进入后可查看原因。')
  :(robot.control_enabled?'WASD 前后左右、Q/E 左右转，默认速度；高擎支持站立 / 解锁 / 锁定 / 蹲下。':'控制通道尚未启用，进入后可查看原因。')
const onlineCount=computed(()=>robots.value.filter(r=>r.connection_status==='online').length)
const alertCount=computed(()=>robots.value.filter(r=>['warning','fault'].includes(r.health_status)).length)
const pendingCount=computed(()=>robots.value.filter(r=>['pending','offline','stale'].includes(r.connection_status)).length)
const demoCount=computed(()=>robots.value.filter(r=>r.source==='demo').length)
const listedRobots=computed(()=>robots.value.filter(r=>(!brandId.value||r.brand===brandId.value)&&(filter.value==='all'||(filter.value==='alerts'?['warning','fault'].includes(r.health_status):filter.value==='disconnected'?['pending','offline','stale'].includes(r.connection_status):r.connection_status===filter.value))&&[r.name,r.number,r.ip,r.reported_ip||'',r.model,r.zone].some(v=>v.toLowerCase().includes(search.value.toLowerCase()))))
const visibleBrands=computed(()=>brands.value.filter(b=>[b.name,b.english,...b.models].join(' ').toLowerCase().includes(search.value.toLowerCase())))
const listAll=ref(false)
const isList=computed(()=>listAll.value||brandId.value!==''||filter.value!=='all')
const brandName=(id:string)=>brands.value.find(b=>b.id===id)?.name||id
const countBrand=(id:string)=>robots.value.filter(r=>r.brand===id).length
const onlineBrand=(id:string)=>robots.value.filter(r=>r.brand===id&&r.connection_status==='online').length
// 群控入口跟后端 capabilities.py 的 GROUP_BRANDS 名单对齐（高擎、Booster K1）；
// 是否真正可下发仍由 /control/group 的 enabled 决定。
const GROUP_BRANDS=['hightorque','booster']
const groupBrand=(id:string)=>GROUP_BRANDS.includes(id)
const connectionText=(s:string)=>(({online:'在线',offline:'离线',pending:'待接入',stale:'数据超时'} as Record<string,string>)[s]||s)
const healthText=(s:string)=>(({normal:'已接入项正常',warning:'需要关注',fault:'存在故障',unknown:'健康未知'} as Record<string,string>)[s]||s)
const shortTime=(s:string|null)=>s?new Date(s).toLocaleTimeString('zh-CN',{hour12:false}):'尚无数据'
const longTime=(s:string|null)=>s?new Date(s).toLocaleString('zh-CN',{hour12:false}):'尚未采集'
// 未来动力 Vlai X1 只上报左右臂 leader/follower 关节角（弧度）与夹爪，没有电池/温度。
const RAD2DEG=180/Math.PI
const deg=(v:number)=>Math.round(v*RAD2DEG*10)/10
const batteryPercent=(value:number|null|undefined)=>value==null||!Number.isFinite(value)?'--':value.toFixed(1)
const armGroups=(r:Robot)=>{const arms=r.arms;if(!arms)return[];const out:{side:string;role:string;joints:number[];gripper:number|null;fresh:boolean|null}[]=[];for(const side of ['left','right'] as const){for(const role of ['leader','follower'] as const){const g=arms[side]?.[role];if(g)out.push({side:side==='left'?'左臂':'右臂',role:role==='leader'?'主臂':'从臂',joints:g.joints,gripper:g.gripper,fresh:g.fresh})}}return out}
const armJointCount=(r:Robot)=>armGroups(r).reduce((n,g)=>n+g.joints.length,0)
const batteryPacks=(r:Robot)=>[r.battery_1,r.battery_2].map((p,i)=>({label:`电池${i+1}`,percent:p?.charge_percent??null})).filter(p=>p.percent!=null)
function notify(message:string){toast.value=message;clearTimeout(toastTimer.value);toastTimer.value=setTimeout(()=>toast.value='',3500)}
function navigate(next:Tab,brand=''){listAll.value=false;window.location.hash=next==='robots'?(brand?`/brands/${brand}`:'/robots'):`/${next}`;tab.value=next;brandId.value=brand;search.value='';filter.value='all';detailId.value='';controlId.value='';groupOpen.value=false;scheduleOpen.value=false;scheduleSeed.value=null}
function openSchedules(seed:ScheduleSeed|null=null){groupOpen.value=false;controlId.value='';scheduleSeed.value=seed;scheduleOpen.value=true}
function scheduleFromGroup(seed:ScheduleSeed){groupOpen.value=false;openSchedules(seed)}
function scheduleFromRobot(robotId:string){controlId.value='';openSchedules({robotIds:[robotId]})}
function closeSchedules(){scheduleOpen.value=false;scheduleSeed.value=null}
function syncHash(){const p=window.location.hash.replace(/^#[/]/,'').split('/');const next:Tab=p[0]==='cameras'||p[0]==='band'||p[0]==='profile'?p[0]:'robots';const nextBrand=p[0]==='brands'?(p[1]||''):'';if(tab.value!==next||brandId.value!==nextBrand){search.value='';filter.value='all';listAll.value=false}tab.value=next;brandId.value=nextBrand}
let loadSequence=0
async function load(){const seq=++loadSequence;try{const [b,r,c]=await Promise.all([api<Brand[]>('/brands'),api<Robot[]>('/robots'),api<Camera[]>('/cameras')]);if(seq!==loadSequence)return;brands.value=b;robots.value=r;cameras.value=c;backendOnline.value=true;void api<CameraGateway>('/cameras/gateway').then(g=>{if(seq===loadSequence)cameraGateway.value=g}).catch(()=>undefined);loadNvr();error.value='';lastSync.value=new Date().toLocaleTimeString('zh-CN',{hour12:false})}catch(e){if(seq!==loadSequence)return;backendOnline.value=false;error.value=e instanceof Error?e.message:'无法连接本地服务'}finally{if(seq===loadSequence)loading.value=false}void checkBuild()}
async function refreshAll(){refreshing.value=true;await load();refreshing.value=false;notify(backendOnline.value?'设备列表已更新':'本地服务连接失败，请检查后端')}
function openAdd(){form.value={brand:brandId.value||'unitree',model:(brands.value.find(b=>b.id===(brandId.value||'unitree'))?.models[0]||''),number:'',name:'',ip:'',port:8091,zone:'主展厅',source:'real'};formError.value='';modal.value='robot'}
function closeModal(){if(submitting.value)return;modal.value=null;formError.value=''}
async function addRobot(){submitting.value=true;formError.value='';try{const robot=await api<Robot>('/robots',{method:'POST',body:JSON.stringify({...form.value,port:Number(form.value.port)})});modal.value=null;await load();detailId.value=robot.id;notify('设备已添加，正在尝试读取状态');void refreshRobot(robot.id,false)}catch(e){formError.value=(e as Error).message}finally{submitting.value=false}}
async function refreshRobot(id:string,showToast=true){if(refreshing.value)return;refreshing.value=true;try{const r=await api<Robot>(`/robots/${id}/refresh`,{method:'POST'});const index=robots.value.findIndex(x=>x.id===id);if(index>=0)robots.value[index]=r;if(showToast)notify(r.connection_status==='online'?'已收到有效状态':r.last_error||'尚未收到机器人状态')}catch(e){notify((e as Error).message)}finally{refreshing.value=false}}
async function deleteRobot(){const id=detailId.value;if(!id)return;submitting.value=true;try{await api(`/robots/${id}`,{method:'DELETE'});detailId.value='';confirmDelete.value=false;renameOpen.value=false;await load();notify('已移除设备')}catch(e){notify((e as Error).message)}finally{submitting.value=false}}
const renameOpen=ref(false),renameValue=ref(''),renameError=ref(''),renameSaving=ref(false)
const modelOpen=ref(false),modelValue=ref(''),modelError=ref(''),modelSaving=ref(false)
function startEditModel(){modelValue.value=selectedRobot.value?.model||'';modelError.value='';modelOpen.value=true}
async function saveModel(){if(modelSaving.value)return;const id=detailId.value,model=modelValue.value.trim();if(!id)return;if(!model){modelError.value='请输入设备型号';return}modelSaving.value=true;modelError.value='';try{const updated=await api<Robot>(`/robots/${id}`,{method:'PATCH',body:JSON.stringify({model})});const index=robots.value.findIndex(x=>x.id===id);if(index>=0)robots.value[index]=updated;modelOpen.value=false;notify('设备型号已更新')}catch(e){modelError.value=(e as Error).message}finally{modelSaving.value=false}}
function startRename(){renameValue.value=selectedRobot.value?.name||'';renameError.value='';renameOpen.value=true}
async function renameRobot(){if(renameSaving.value)return;const id=detailId.value,name=renameValue.value.trim();if(!id)return;if(!name){renameError.value='请输入设备名称';return}renameSaving.value=true;renameError.value='';try{const updated=await api<Robot>(`/robots/${id}`,{method:'PATCH',body:JSON.stringify({name})});const index=robots.value.findIndex(x=>x.id===id);if(index>=0)robots.value[index]=updated;renameOpen.value=false;notify('设备名称已更新')}catch(e){renameError.value=(e as Error).message}finally{renameSaving.value=false}}
async function seedDemo(){demoLoading.value=true;try{await api('/demo',{method:'POST'});await load();notify('已载入 4 台演示设备，数据均为模拟')}catch(e){notify((e as Error).message)}finally{demoLoading.value=false}}
async function clearDemo(){demoLoading.value=true;try{await api('/demo',{method:'DELETE'});await load();notify('演示设备已清除，真实设备保留')}catch(e){notify((e as Error).message)}finally{demoLoading.value=false}}
async function addCamera(){submitting.value=true;formError.value='';try{await api('/cameras',{method:'POST',body:JSON.stringify(cameraForm.value)});modal.value=null;await load();notify('监控点位已保存')}catch(e){formError.value=(e as Error).message}finally{submitting.value=false}}
async function removeCamera(id:string){try{await api(`/cameras/${id}`,{method:'DELETE'});await load();notify('已移除监控点位')}catch(e){notify((e as Error).message)}}
async function showHistory(){historyLoading.value=true;historyError.value='';historyRows.value=[];modal.value='history';try{historyRows.value=await api(`/robots/${detailId.value}/telemetry?limit=30`)}catch(e){historyError.value=(e as Error).message}finally{historyLoading.value=false}}
function openSettings(){settingsBase.value=apiBase();settingsError.value='';modal.value='settings'}
async function saveSettings(){settingsSaving.value=true;settingsError.value='';const old=apiBase();try{let value=settingsBase.value.trim().replace(/[/]$/,'');if(value){const url=new URL(value);if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash||url.pathname!=='/')throw new Error('请输入服务地址，如 http://192.168.1.10:8000');value=url.origin}localStorage.setItem('wm-api-base',value);try{await api('/health')}catch{localStorage.setItem('wm-api-base',old);throw new Error('无法连接该服务，原地址已保留。请确认服务已启动并允许跨域。')}await load();modal.value=null;notify('服务地址已保存并连接')}catch(e){settingsError.value=(e as Error).message}finally{settingsSaving.value=false}}
function login(){const name=loginName.value.trim();if(!name){notify('请输入工作人员名称');return}userName.value=name;localStorage.setItem('wm-user',name);localStorage.removeItem('wm-logged-out');showLogin.value=false;navigate('robots')}
function logout(){if(bandActive.value){notify('乐队还在运行，请先到「乐队控制」停止');return}localStorage.setItem('wm-logged-out','1');showLogin.value=true}
function saveProfile(){if(!profileDraft.value.trim())return;userName.value=profileDraft.value.trim().slice(0,32);localStorage.setItem('wm-user',userName.value);showProfileEdit.value=false;notify('工作人员名称已保存')}
const buildId=(document.querySelector('script[type="module"]')?.getAttribute('src')||'').split('?')[0].split('/').pop()||''
let buildCheckedAt=0
async function checkBuild(){
  // 乐队的 USB 连接只存在于当前页面，自动刷新会中断演出。
  if(bandConnected.value||!buildId||document.hidden||Date.now()-buildCheckedAt<15000)return
  buildCheckedAt=Date.now()
  try{
    const health=await api<{frontend_build?:string|null}>('/health')
    if(health.frontend_build&&health.frontend_build!==buildId)location.reload()
  }catch{}
}
let poll:ReturnType<typeof setInterval>
onMounted(()=>{syncHash();void load();window.addEventListener('hashchange',syncHash);poll=setInterval(()=>{if(!document.hidden&&!submitting.value)void load()},1000)})
onUnmounted(()=>{clearInterval(poll);clearTimeout(toastTimer.value);window.removeEventListener('hashchange',syncHash)})
</script>

<template>
  <div v-if="showLogin" class="login-page">
    <div class="login-orb orb-one"></div><div class="login-orb orb-two"></div>
    <div class="login-story"><div class="wordmark"><img src="/favicon.svg" alt=""/>WonderMeet</div><div class="login-story-copy"><h1>机器人与场馆，<br/>一站管理。</h1><img class="login-robot-photo" :src="agibotHeroPhoto" alt="智元 灵犀 X2 机器人"/></div></div>
    <section class="login-panel"><div class="mobile-login-logo wordmark"><img src="/favicon.svg" alt=""/>WonderMeet</div><h2>欢迎来到 WonderMeet</h2><p class="muted">工作人员入口</p><form @submit.prevent="login"><label class="form-label">工作人员名称</label><div class="input-icon"><UserRound :size="19"/><input v-model="loginName" placeholder="请输入工作人员名称" maxlength="32" required/></div><div class="local-note"><FlaskConical :size="18"/><p>本地测试模式 · 名称仅保存在当前浏览器</p></div><button class="button primary login-button" type="submit">进入工作台<ArrowRight :size="18"/></button></form><button class="text-button" @click="openSettings"><Settings2 :size="15"/>连接设置</button></section>
  </div>
  <div v-else class="app-shell">
    <header class="topbar"><div class="topbar-inner"><button class="wordmark logo-button" @click="navigate('robots')" aria-label="WonderMeet 首页"><img src="/favicon.svg" alt=""/>WonderMeet</button><div class="topbar-right"><span class="environment-label"><span class="status-dot" :class="{'is-offline':!backendOnline}"></span>{{backendOnline?'服务已连接':'服务未连接'}}</span><span class="topbar-divider"></span><button class="icon-button notification-button" aria-label="查看告警设备" @click="navigate('robots');filter='alerts'"><Bell :size="20"/><i v-if="alertCount"></i></button><button class="user-button" aria-label="打开我的工作台" @click="navigate('profile')"><span class="avatar avatar-small"><UserRound :size="19"/></span><span class="desktop-only">{{userName}}</span><ChevronDown :size="14" class="desktop-only"/></button></div></div></header>
    <main class="main-content">
      <div v-if="!backendOnline&&!loading" class="connection-banner" role="alert"><WifiOff :size="18"/><div><strong>暂时无法连接本地服务</strong><span>设备数据可能已过期。请检查后端或配置服务地址。</span></div><button @click="openSettings">配置地址<ChevronRight :size="15"/></button></div>
      <template v-if="tab==='robots'">
        <div class="page-heading"><div><div v-if="brandId" class="breadcrumb"><button @click="navigate('robots')">机器人</button><ChevronRight :size="13"/><span>{{selectedBrand?.name||brandId}}</span></div><h1>{{brandId?`${selectedBrand?.name||'品牌'}`:filter==='alerts'?'设备告警':filter==='online'?'在线设备':filter==='disconnected'?'待连接设备':filter==='pending'?'待接入设备':'机器人'}}<span v-if="brandId" class="heading-count">{{countBrand(brandId)}} 台设备</span></h1></div><div class="heading-actions"><button class="button secondary" @click="openSchedules(brandId?{brand:brandId}:null)"><CalendarClock :size="18"/>定时任务</button><button v-if="groupBrand(brandId)&&isList" class="button secondary group-entry-button" :disabled="!onlineBrand(brandId)" @click="groupOpen=true"><Users :size="18"/>群控<span class="group-count">{{onlineBrand(brandId)}}</span></button><button class="button primary" @click="openAdd"><Plus :size="18"/>添加设备</button></div></div>
        <template v-if="!isList">
          
          <section class="stats-grid" aria-label="设备概况"><button class="stat-card" @click="listAll=true;filter='all'"><span class="stat-icon blue"><Box :size="21"/></span><div><span class="stat-label">全部设备</span><strong>{{robots.length}}<small>台</small></strong></div><span class="stat-note">{{brands.length}} 个品牌</span></button><button class="stat-card" @click="filter='online'"><span class="stat-icon mint"><Radio :size="21"/></span><div><span class="stat-label">在线设备</span><strong>{{onlineCount}}<small>台</small></strong></div><span class="stat-note positive"><span class="status-dot"></span>实时同步</span></button><button class="stat-card" @click="filter='alerts'"><span class="stat-icon amber"><ShieldCheck :size="21"/></span><div><span class="stat-label">需要关注</span><strong>{{alertCount}}<small>台</small></strong></div><span class="stat-note">告警 / 故障</span></button><button class="stat-card" @click="filter='disconnected'"><span class="stat-icon slate"><PlugZap :size="21"/></span><div><span class="stat-label">待连接设备</span><strong>{{pendingCount}}<small>台</small></strong></div><span class="stat-note">等待有效状态</span></button></section>
        </template>
        <section class="devices-section"><div class="section-toolbar"><div class="section-title"><button v-if="isList" class="icon-button back-button" aria-label="返回全部品牌" @click="navigate('robots')"><ArrowLeft :size="19"/></button><h2>{{isList?'设备列表':'机器人品牌'}}</h2><span class="section-count">{{isList?listedRobots.length:brands.length}}</span></div><div class="toolbar-controls"><label class="search-box"><Search :size="17"/><input v-model="search" :placeholder="isList?'搜索编号、名称或 IP':'搜索机器人品牌'" aria-label="搜索"/></label><button class="icon-button refresh-button" aria-label="刷新设备" :disabled="refreshing" @click="refreshAll"><RefreshCw :size="18" :class="{spinning:refreshing}"/></button></div></div>
          <div v-if="isList" class="filter-tabs"><button v-for="item in [{id:'all',label:'全部设备'},{id:'online',label:'在线'},{id:'alerts',label:'需要关注'},{id:'pending',label:'待接入'},{id:'disconnected',label:'待连接'},{id:'offline',label:'离线'}]" :key="item.id" :class="{active:filter===item.id}" @click="filter=item.id">{{item.label}}</button></div>
          <div v-if="loading" class="loading-state"><LoaderCircle class="spinning" :size="27"/><p>正在连接你的工作台…</p></div>
          <div v-else-if="!isList" class="brand-grid"><button v-for="brand in visibleBrands" :key="brand.id" class="brand-card" :class="brand.color" @click="navigate('robots',brand.id)"><div class="brand-visual" :class="'portrait-'+brand.id"><span v-if="brand.english" class="brand-word">{{brand.english}}</span><img v-if="brandPhotos[brand.id]" class="brand-photo" :src="brandPhotos[brand.id]?.src" :alt="brandPhotos[brand.id]?.alt" decoding="async"/><Box v-else class="brand-photo-placeholder" :size="64" stroke-width="1"/></div><div class="brand-body"><div class="brand-title"><h3>{{brand.name}}</h3><ArrowUpRight :size="19"/></div><div class="brand-footer"><span>{{countBrand(brand.id)}} 台设备<span class="footer-separator">/</span><span :class="{'positive':onlineBrand(brand.id)>0}">{{onlineBrand(brand.id)}} 台在线</span></span><span class="small-dot" :class="{connected:onlineBrand(brand.id)>0}"></span></div></div></button><div v-if="!visibleBrands.length" class="empty-search"><Search :size="28"/><p>没有找到匹配的品牌</p><button class="text-button" @click="search=''">清空搜索</button></div></div>
          <div v-else-if="listedRobots.length" class="robot-grid"><button v-for="robot in listedRobots" :key="robot.id" class="device-card" :class="{ 'alarm-mode': robot.health_status==='fault' }" @click="detailId=robot.id;confirmDelete=false;renameOpen=false;renameError='';modelOpen=false;modelError=''" ><div class="device-card-top"><span class="device-avatar"><Box :size="25"/></span><span v-if="robot.health_status==='fault'" class="alarm-mode-badge"><TriangleAlert :size="12"/>告警模式</span><span class="status-badge" :class="backendOnline?robot.connection_status:'stale'"><span class="status-dot"></span>{{backendOnline?connectionText(robot.connection_status):'数据未同步'}}</span></div><div class="device-name-line"><h3>{{robot.name}}</h3><span v-if="robot.source==='demo'" class="demo-badge">演示</span></div><p class="device-subtitle">{{brandName(robot.brand)}} · {{robot.model}} <span>/</span> {{robot.number}}</p><div class="device-meta"><span><Network :size="14"/>{{robot.reported_ip||robot.ip}}</span><span><MapPin :size="14"/>{{robot.zone}}</span></div><div class="device-card-bottom"><span class="health-text" :class="backendOnline?robot.health_status:'unknown'"><ShieldCheck :size="15"/>{{backendOnline?healthText(robot.health_status):'健康未知'}}</span><span v-if="robot.brand==='future_dynamics'" class="battery-value"><Activity :size="18"/>双臂 {{armJointCount(robot)}} 轴</span><span v-else-if="robot.battery_percent!==null" class="battery-value" :class="{low:robot.battery_percent<30}"><BatteryMedium :size="18"/>{{batteryPercent(robot.battery_percent)}}%</span><span v-else class="muted small">等待状态<ChevronRight :size="13"/></span></div></button></div>
          <div v-else class="empty-state"><span class="empty-icon"><Box :size="31"/></span><h3>{{search||filter!=='all'?'没有匹配的设备':'还没有连接机器人'}}</h3><p>{{search||filter!=='all'?'试试更换筛选条件，或查看其他品牌。':'输入机器人 IP 和设备编号，建立你的第一个连接。'}}</p><button class="button primary" @click="openAdd"><Plus :size="17"/>添加设备</button></div>
        </section>
        <p v-if="demoCount" class="demo-summary"><FlaskConical :size="14"/>含 {{demoCount}} 台演示设备<button @click="clearDemo" :disabled="demoLoading">清除演示</button></p>
      </template>
      <template v-else-if="tab==='cameras'">
        <div class="page-heading"><div><h1>场馆监控</h1></div><button class="button primary" @click="cameraForm={name:'',ip:'',zone:'主展厅'};formError='';modal='camera'"><Plus :size="18"/>添加监控</button></div><div class="section-toolbar"><div class="section-title"><h2>全部监控点位</h2><span class="section-count">{{cameras.length}}</span></div><div class="camera-badges"><span v-if="nvr&&nvr.state!=='unconfigured'" class="status-badge" :class="nvr.state==='online'&&!nvr.reason?'online':'pending'" :title="nvrTitle">{{nvrLabel}}</span><span class="status-badge" :class="cameraGateway.state==='running'?'online':'pending'" :title="cameraGateway.reason">{{cameraGatewayLabel}}</span></div></div><div v-if="cameras.length" class="camera-grid"><article v-for="camera in cameras" :key="camera.id" class="camera-card"><div v-if="camera.status==='ready'||hasSnapshot(camera)" class="camera-placeholder camera-live" role="button" tabindex="0" :aria-label="`查看${camera.name}高清画面`" @click="cameraViewer=camera" @keydown.enter="cameraViewer=camera"><VenueCameraPlayer :camera-id="camera.id" :label="camera.name" :snapshot="hasSnapshot(camera)"/><span class="camera-label">{{camera.zone}}</span></div><div v-else class="camera-placeholder"><span class="camera-label">{{camera.zone}}</span><Cctv :size="42" stroke-width="1.25"/><p>{{camera.status_reason||'点位已登记 · 视频暂未接入'}}</p><span class="viewfinder top-left"></span><span class="viewfinder bottom-right"></span></div><div class="camera-card-body"><div><h3>{{camera.name}}</h3><p>{{camera.ip}}<span class="footer-separator">·</span>{{camera.zone}}<template v-if="nvrByIp[camera.ip]"><span class="footer-separator">·</span><span :class="nvrByIp[camera.ip].online===false?'nvr-offline':'nvr-online'">录像机 D{{nvrByIp[camera.ip].id}}{{nvrByIp[camera.ip].online===false?' 离线':nvrByIp[camera.ip].online?' 在线':''}}</span></template></p></div><button class="icon-button" :aria-label="`移除${camera.name}`" @click="removeCamera(camera.id)"><Trash2 :size="17"/></button></div></article></div><div v-else class="empty-state camera-empty"><span class="empty-icon"><Cctv :size="32"/></span><h3>暂无监控点位</h3><p>添加监控后在这里查看。</p><button class="button secondary" @click="cameraForm={name:'',ip:'',zone:'主展厅'};formError='';modal='camera'"><Plus :size="17"/>登记监控点位</button></div>
      </template>
      <BandControl v-else-if="tab==='band'"/>
      <template v-else>
        <div class="page-heading"><div><h1>我的</h1></div></div><div class="profile-layout"><section class="profile-main"><div class="profile-header"><div class="avatar avatar-large"><UserRound :size="40" stroke-width="1.5"/><span class="avatar-dot"></span></div><div><div class="profile-name"><h2>{{userName}}</h2><button class="icon-button" aria-label="编辑名称" @click="profileDraft=userName;showProfileEdit=true"><Settings2 :size="17"/></button></div><span class="staff-badge"><ShieldCheck :size="12"/>场馆工作人员</span></div></div><div class="profile-stat-grid"><button class="profile-stat warm" @click="navigate('robots');listAll=true"><Box :size="25"/><strong>{{robots.length}}<small>台</small></strong><span>我的设备<ArrowUpRight :size="16"/></span></button><button class="profile-stat cool" @click="navigate('cameras')"><Cctv :size="25"/><strong>{{cameras.length}}<small>个</small></strong><span>监控点位<ArrowUpRight :size="16"/></span></button></div><div class="profile-menu"><button @click="openSettings"><span class="menu-icon mint"><Network :size="21"/></span><span>连接与服务设置</span><ChevronRight :size="18"/></button><button @click="navigate('robots');filter='alerts'"><span class="menu-icon blue"><Bell :size="21"/></span><span>设备告警</span><span v-if="alertCount" class="alert-count">{{alertCount}}</span><ChevronRight :size="18"/></button></div><button class="logout-button" @click="logout"><LogOut :size="17"/>退出登录</button></section></div>
      </template>
    </main>
    <nav class="bottom-nav" aria-label="主导航"><div class="bottom-nav-inner"><button :class="{active:tab==='robots'}" @click="navigate('robots')"><LayoutGrid :size="21"/><span>机器人</span></button><button :class="{active:tab==='cameras'}" @click="navigate('cameras')"><Cctv :size="22"/><span>场馆监控</span></button><button :class="{active:tab==='band'}" @click="navigate('band')"><Music :size="21"/><span>乐队控制</span><i v-if="bandActive" class="nav-live" role="img" aria-label="乐队运行中"></i></button><button :class="{active:tab==='profile'}" @click="navigate('profile')"><UserRound :size="21"/><span>我的</span></button></div></nav>
  </div>

  <Modal v-if="modal==='robot'" title="添加机器人" @close="closeModal"><form class="device-form" @submit.prevent="addRobot"><div class="form-row"><label>机器人品牌<select v-model="form.brand" @change="form.model=brands.find(b=>b.id===form.brand)?.models[0]||''"><option v-for="brand in brands" :value="brand.id" :key="brand.id">{{brand.name}}{{brand.english?' · '+brand.english:''}}</option></select></label><label>设备型号 <span class="required">*</span><input v-model="form.model" list="brand-model-options" placeholder="请输入实际设备型号" maxlength="40" required/><datalist id="brand-model-options"><option v-for="model in brands.find(b=>b.id===form.brand)?.models" :key="model" :value="model"/></datalist></label></div><label>设备编号 <span class="required">*</span><input v-model="form.number" placeholder="例如 G1-001，字母 / 数字 / - / _" pattern="[A-Za-z0-9_-]+" maxlength="32" required/></label><label>设备名称 <span class="required">*</span><input v-model="form.name" placeholder="例如：迎宾区小宇" maxlength="60" required/></label><div class="form-row ip-row"><label>机器人 / 采集服务 IP <span class="required">*</span><input v-model="form.ip" placeholder="192.168.1.120" inputmode="decimal" required/></label><label>服务端口<input v-model="form.port" type="number" min="1" max="65535" required/></label></div><label>所在区域<input v-model="form.zone" placeholder="主展厅" maxlength="40" required/></label><div class="form-info"><Info :size="18"/><p v-if="form.brand==='unitree'&&form.model==='G1'">G1 支持 ROS2 → MQTT 上传，按设备编号匹配。服务端口 8091 仅用于旧 HTTP 采集方式。</p><p v-else>状态接口待接入，可先登记设备。</p></div><p v-if="formError" class="form-error" role="alert">{{formError}}</p><div class="form-actions"><button type="button" class="button secondary" @click="closeModal">取消</button><button class="button primary" :disabled="submitting"><LoaderCircle v-if="submitting" class="spinning" :size="17"/><Plus v-else :size="17"/>{{submitting?'正在添加':'添加并连接'}}</button></div></form></Modal>
  <Modal
    v-if="selectedRobot&&!modal&&!controlId&&!groupOpen"
    :title="selectedRobot.name"
    :subtitle="`${brandName(selectedRobot.brand)} · ${selectedRobot.model} · ${selectedRobot.number}`"
    class="robot-detail"
    wide
    @close="detailId='';confirmDelete=false"
  >
    <div v-if="selectedRobot.source==='demo'" class="demo-notice"><FlaskConical :size="17"/>当前设备为演示数据，不代表真实机器人。</div>
    <div v-if="selectedRobot.health_status==='fault'" class="alarm-mode-banner">
      <TriangleAlert :size="20"/>
      <div><strong>告警模式</strong><span>检测到 {{selectedRobot.faults.length}} 项硬件异常，请立即查看故障部位。</span></div>
    </div>
    <div class="detail-layout">
      <div class="detail-overview">
        <div class="detail-status-line">
          <span class="status-badge" :class="backendOnline?selectedRobot.connection_status:'stale'"><span class="status-dot"></span>{{backendOnline?connectionText(selectedRobot.connection_status):'数据未同步'}}</span>
          <span class="health-text" :class="backendOnline?selectedRobot.health_status:'unknown'"><ShieldCheck :size="16"/>{{backendOnline?healthText(selectedRobot.health_status):'健康未知'}}</span>
          <button class="text-button" :disabled="refreshing" @click="refreshRobot(selectedRobot.id)"><RefreshCw :size="15" :class="{spinning:refreshing}"/>刷新状态</button>
        </div>
        <div class="detail-readings">
          <div v-if="selectedRobot.brand==='future_dynamics'" class="arm-panel">
            <div v-if="!armGroups(selectedRobot).length" class="arm-empty">还没有收到臂部关节数据，桥上报后会在这里显示。</div>
            <template v-else>
              <div v-for="group in armGroups(selectedRobot)" :key="group.side+group.role" class="arm-block">
                <div class="arm-head">
                  <strong>{{group.side}} · {{group.role}}</strong>
                  <span v-if="group.fresh" class="arm-fresh">实时</span>
                  <span v-else class="arm-stale">未更新</span>
                </div>
                <div class="arm-joints">
                  <span v-for="(value,index) in group.joints" :key="index" class="joint-chip">J{{index+1}}<b>{{deg(value)}}°</b></span>
                  <span class="joint-chip gripper">夹爪<b>{{group.gripper==null?'--':group.gripper.toFixed(2)}}</b></span>
                </div>
              </div>
              <p class="arm-note">关节角单位为度（由弧度换算），夹爪为原始开合量。</p>
            </template>
          </div>
          <div v-else class="detail-metrics" :class="{ 'metrics-packs': batteryPacks(selectedRobot).length > 1 }">
            <template v-if="batteryPacks(selectedRobot).length > 1">
              <div v-for="pack in batteryPacks(selectedRobot)" :key="pack.label">
                <BatteryMedium :size="21"/>
                <span>{{pack.label}}</span>
                <strong>{{batteryPercent(pack.percent)}}<small>%</small></strong>
              </div>
            </template>
            <div v-else>
              <BatteryMedium :size="21"/>
              <span>电池电量</span>
              <strong>{{batteryPercent(selectedRobot.battery_percent)}}<small>%</small></strong>
            </div>
            <div>
              <Activity :size="21"/>
              <span>工作状态</span>
              <strong class="metric-text">{{selectedRobot.operating_state==='unknown'?'未知':selectedRobot.operating_state}}</strong>
            </div>
            <div>
              <Thermometer :size="21"/>
              <span>{{selectedRobot.temperature_source==='motor_max'?'电机最高温度':'温度'}}</span>
              <strong>{{selectedRobot.temperature??'--'}}<small>°C</small></strong>
            </div>
          </div>
          <p v-if="selectedRobot.connection_status!=='online'||!backendOnline" class="small muted stale-note">当前显示最后一次采集数据。</p>
          <p v-if="selectedRobot.source==='real'&&selectedRobot.brand==='unitree'&&selectedRobot.model==='G1'" class="small muted stale-note">工作状态来自运控状态机；静态 / 动态表示模式切换条件，不直接代表是否行走。</p>
        </div>
        <div class="detail-diagnostics">
          <div class="section-title">
            <h3>诊断与告警</h3>
            <span class="section-count">{{selectedRobot.faults.length}}</span>
          </div>
          <div v-for="fault in selectedRobot.faults" :key="fault.code" class="fault-row">
            <TriangleAlert :size="18"/>
            <div><strong>{{fault.message}}</strong><code>{{fault.code}}</code></div>
          </div>
          <div v-if="!selectedRobot.faults.length" class="diagnostic-empty">
            <ShieldCheck :size="21"/>
            <span>{{selectedRobot.health_status==='normal'?'已接入的诊断项未见异常':'诊断数据未知'}}</span>
          </div>
          <p v-if="selectedRobot.selftest_raw" class="diagnostic-raw"><strong>自测原始结果：</strong>{{selectedRobot.selftest_raw}}</p>
          <p v-if="selectedRobot.battery_alarm_raw" class="diagnostic-raw"><strong>电池告警原始结果：</strong>{{selectedRobot.battery_alarm_raw}}</p>
          <p v-if="selectedRobot.mainboard_state_raw?.length" class="diagnostic-raw"><strong>主板状态原始值：</strong>{{selectedRobot.mainboard_state_raw.join(', ')}}</p>
          <details class="diagnostic-details">
            <summary>诊断范围</summary>
            <p>{{selectedRobot.diagnostic_scope||'等待诊断数据'}}</p>
          </details>
        </div>
      </div>
      <div class="detail-device">
        <div class="rename-row">
          <template v-if="!renameOpen">
            <span class="rename-label">设备名称</span>
            <strong class="rename-value">{{selectedRobot.name}}</strong>
            <button class="text-button" @click="startRename"><Pencil :size="14"/>修改</button>
          </template>
          <form v-else class="rename-form" @submit.prevent="renameRobot">
            <input v-model="renameValue" maxlength="60" placeholder="例如：迎宾区小宇" aria-label="设备名称"/>
            <button class="button primary small-button" :disabled="renameSaving">{{renameSaving?'保存中…':'保存'}}</button>
            <button type="button" class="button secondary small-button" @click="renameOpen=false;renameError=''">取消</button>
          </form>
        </div>
        <p v-if="renameError" class="form-error" role="alert">{{renameError}}</p>
        <div class="rename-row">
          <template v-if="!modelOpen">
            <span class="rename-label">设备型号</span>
            <strong class="rename-value">{{selectedRobot.model}}</strong>
            <button class="text-button" @click="startEditModel"><Pencil :size="14"/>修改</button>
          </template>
          <form v-else class="rename-form" @submit.prevent="saveModel">
            <input v-model="modelValue" list="detail-model-options" maxlength="40" placeholder="例如：Mini Pi" aria-label="设备型号"/>
            <datalist id="detail-model-options">
              <option v-for="option in brands.find(b=>b.id===selectedRobot?.brand)?.models" :key="option" :value="option">{{option}}</option>
            </datalist>
            <button class="button primary small-button" :disabled="modelSaving">{{modelSaving?'保存中…':'保存'}}</button>
            <button type="button" class="button secondary small-button" @click="modelOpen=false;modelError=''">取消</button>
          </form>
        </div>
        <p v-if="modelError" class="form-error" role="alert">{{modelError}}</p>
        <dl class="detail-info">
          <div v-if="selectedRobot.reported_ip"><dt>上报 IP</dt><dd>{{selectedRobot.reported_ip}}</dd></div>
          <div v-if="selectedRobot.mode_machine!=null">
            <dt>机型配置</dt>
            <dd>{{({4:'23 自由度',5:'29 自由度',6:'27 自由度（29 自由度锁腰）'} as Record<number,string>)[selectedRobot.mode_machine]||'未知配置'}} · {{selectedRobot.mode_machine}}</dd>
          </div>
          <div v-if="selectedRobot.fsm_id!=null">
            <dt>运控原始码</dt>
            <dd>fsm_id={{selectedRobot.fsm_id}} · fsm_mode={{selectedRobot.fsm_mode??'未知'}}</dd>
          </div>
          <div><dt>所在区域</dt><dd>{{selectedRobot.zone}}</dd></div>
          <div><dt>最近采集时间</dt><dd>{{longTime(selectedRobot.observed_at)}}</dd></div>
          <div><dt>最近查询时间</dt><dd>{{longTime(selectedRobot.last_attempt)}}</dd></div>
        </dl>
        <div v-if="selectedRobot.last_error" class="form-info warning">
          <TriangleAlert :size="18"/>
          <p>{{selectedRobot.last_error}}</p>
        </div>
      </div>
    </div>
    <div class="detail-actions">
      <div v-if="selectedRobot.control_supported" class="control-entry">
        <div class="control-entry-copy">
          <span class="control-entry-icon"><Gamepad2 :size="21"/></span>
          <div><strong>接管机器人控制</strong><span>{{controlEntryText(selectedRobot)}}</span></div>
        </div>
        <button class="button primary" @click="controlId=selectedRobot.id"><Gamepad2 :size="17"/>进入控制台<ChevronRight :size="17"/></button>
      </div>
      <div class="detail-footer">
        <button class="text-button danger" @click="confirmDelete=!confirmDelete"><Trash2 :size="15"/>移除设备</button>
        <button class="button secondary" @click="showHistory"><Clock3 :size="16"/>状态历史</button>
      </div>
    </div>
    <div v-if="confirmDelete" class="delete-confirm">
      <p>确认移除 {{selectedRobot.number}}？本地状态历史也将删除。</p>
      <div>
        <button class="button secondary small-button" @click="confirmDelete=false">保留</button>
        <button class="button danger-button small-button" :disabled="submitting" @click="deleteRobot">确认移除</button>
      </div>
    </div>
  </Modal>
  <Modal v-if="cameraViewer" :title="cameraViewer.name" :subtitle="`${cameraViewer.ip} · ${cameraViewer.zone} · 高清主码流`" wide @close="cameraViewer=null"><div class="camera-viewer"><VenueCameraPlayer :camera-id="cameraViewer.id" quality="hd" :label="cameraViewer.name" :snapshot="hasSnapshot(cameraViewer)"/></div></Modal>
  <Modal v-if="modal==='camera'" title="添加监控点位" @close="closeModal"><form class="device-form" @submit.prevent="addCamera"><label>监控名称<input v-model="cameraForm.name" placeholder="例如：主展厅入口" maxlength="60" required/></label><label>监控 IP<input v-model="cameraForm.ip" placeholder="192.168.1.201" inputmode="decimal" required/></label><label>所在区域<input v-model="cameraForm.zone" maxlength="40" required/></label><div class="form-info"><Info :size="17"/><p>保存后由视频网关按 .env 中的摄像头账号拉流。</p></div><p v-if="formError" class="form-error">{{formError}}</p><div class="form-actions"><button type="button" class="button secondary" @click="closeModal">取消</button><button class="button primary" :disabled="submitting">{{submitting?'正在保存':'保存点位'}}</button></div></form></Modal>
  <Modal v-if="modal==='settings'" title="连接与服务设置" @close="modal=null"><form class="device-form" @submit.prevent="saveSettings"><label>后端服务地址<input v-model="settingsBase" placeholder="留空表示使用当前站点" type="url"/></label><div class="form-info"><Network :size="18"/><p>使用当前站点时留空，独立服务填写完整地址。</p></div><div class="settings-summary"><span>当前服务</span><code>{{apiBase()||'同源 /api/v1'}}</code><span>同步频率</span><b>3 秒 / 次</b><span>运行模式</span><b>本地测试 · 仅查询状态</b></div><details class="demo-settings"><summary>演示设备</summary><div><button type="button" class="button secondary" :disabled="demoLoading||!backendOnline" @click="seedDemo">载入演示</button><button type="button" class="text-button" :disabled="demoLoading||!demoCount" @click="clearDemo">清除演示</button></div></details><p v-if="settingsError" class="form-error">{{settingsError}}</p><div class="form-actions"><button type="button" class="button secondary" @click="modal=null">取消</button><button class="button primary" :disabled="settingsSaving">{{settingsSaving?'连接中…':'测试并保存'}}</button></div></form></Modal>
  <Modal v-if="modal==='history'" title="状态历史" subtitle="最近 30 条记录" wide @close="modal=null"><div v-if="historyLoading" class="loading-state"><LoaderCircle :size="23" class="spinning"/></div><p v-else-if="historyError" class="form-error">{{historyError}}</p><div v-else-if="!historyRows.length" class="empty-state compact"><Clock3 :size="30"/><h3>还没有状态记录</h3><p>收到有效采集数据后，会自动保存在这里。</p></div><div v-else class="history-scroll"><table class="history-table"><thead><tr><th>接收时间</th><th>电量</th><th>健康状态</th><th>工作状态</th></tr></thead><tbody><tr v-for="(row,i) in historyRows" :key="i"><td>{{shortTime(row.received_at)}}</td><td>{{batteryPercent(row.battery_percent)}}%</td><td>{{healthText(row.health_status)}}</td><td>{{row.operating_state==='unknown'?'未知':row.operating_state}}</td></tr></tbody></table></div></Modal>
  <G1Control v-if="isG1ControlTarget(controlRobot)" :key="`g1-${controlRobot!.id}`" :robot="controlRobot!" @close="controlId=''" />
  <RobotControl v-else-if="controlRobot" :key="controlRobot.id" :robot="controlRobot" @close="controlId=''" @schedule="scheduleFromRobot" />
  <GroupControl v-if="groupOpen" :robots="robots" :brand="brandId" :brand-name="brandName(brandId)" @close="groupOpen=false" @schedule="scheduleFromGroup" />
  <SchedulePanel v-if="scheduleOpen" :seed="scheduleSeed" @close="closeSchedules" />
  <Modal v-if="showProfileEdit" title="编辑工作人员名称" @close="showProfileEdit=false"><form class="device-form" @submit.prevent="saveProfile"><label>显示名称<input v-model="profileDraft" maxlength="32" required/></label><div class="form-actions"><button class="button primary">保存名称</button></div></form></Modal>
  <Transition name="toast"><div v-if="toast" class="toast-message" role="status"><CheckCheck :size="18"/>{{toast}}</div></Transition>
</template>

<style scoped>
.detail-layout {
  display: grid;
  gap: 16px;
}
.detail-overview, .detail-device {
  min-width: 0;
}
.detail-status-line {
  flex-wrap: wrap;
}
.detail-metrics, .arm-panel {
  margin: 14px 0 10px;
}
.detail-metrics > div {
  min-width: 0;
  gap: 6px;
  padding: 12px;
}
.detail-metrics .metric-text, .diagnostic-raw, .fault-row > div {
  overflow-wrap: anywhere;
}
.stale-note {
  margin: 6px 0;
}
.detail-info {
  gap: 10px;
  margin: 14px 0 0;
}
.detail-info dt {
  flex-shrink: 0;
}
.detail-device .form-info {
  margin-top: 12px;
}
.detail-diagnostics {
  margin-top: 14px;
  padding-top: 12px;
}
.diagnostic-empty, .fault-row {
  margin-top: 8px;
  padding: 9px 12px;
}
.fault-row code {
  margin-top: 2px;
}
.detail-actions {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid #eef2f4;
}
.detail-actions .control-entry {
  margin: 0 0 10px;
}
.detail-footer {
  gap: 12px;
  margin: 0;
  padding: 0;
  border: 0;
}
@media (min-width: 840px) {
  .detail-layout {
    grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
    gap: 24px;
  }
  .detail-overview {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    align-content: start;
    column-gap: 16px;
  }
  .detail-overview > .detail-status-line,
  .detail-readings:has(.arm-panel) {
    grid-column: 1 / -1;
  }
  .detail-diagnostics {
    max-height: min(270px, 40dvh);
    overflow-y: auto;
    padding-right: 6px;
  }
  .detail-readings .detail-metrics {
    grid-template-columns: minmax(0, 1fr);
    gap: 7px;
  }
  .detail-metrics > div {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    padding: 8px 10px;
  }
  .detail-metrics strong {
    font-size: 20px;
  }
  .detail-metrics strong.metric-text {
    max-width: 11ch;
    font-size: 15px;
    line-height: 1.25;
    text-align: right;
  }
  .detail-device {
    border-left: 1px solid #eef2f4;
    padding-left: 24px;
  }
  .arm-panel {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .arm-block {
    padding: 9px 10px;
  }
  .arm-head {
    margin-bottom: 6px;
  }
  .joint-chip {
    padding: 3px 5px;
  }
  .arm-empty, .arm-note {
    grid-column: 1 / -1;
  }
}
@media (min-width: 1000px) {
  .detail-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 18px;
  }
  .detail-actions .control-entry {
    flex: 1;
    flex-wrap: nowrap;
    margin: 0;
    padding: 9px 12px;
  }
  .detail-footer {
    flex: none;
  }
}
.control-entry{display:flex;align-items:center;justify-content:space-between;gap:14px;margin:18px 0 2px;padding:14px 15px;border:1px solid #cfe9e3;border-radius:15px;background:linear-gradient(135deg,#f1fbf8,#f4f9ff);flex-wrap:wrap}
.control-entry-copy{display:flex;align-items:center;gap:11px;min-width:0}
.control-entry-icon{display:grid;place-items:center;width:40px;height:40px;border-radius:12px;background:#e2f7f1;color:#12856f;flex:none}
.control-entry-copy>div{display:flex;flex-direction:column;gap:2px;min-width:0}
.control-entry-copy strong{font-size:13px;color:var(--ink)}
.control-entry-copy>div>span{font-size:11px;color:var(--muted);line-height:1.5}
.control-entry .button{flex:none}
@media(max-width:640px){.control-entry{align-items:stretch}.control-entry .button{justify-content:center}}
.nav-live{position:absolute;top:9px;right:8px;width:7px;height:7px;border-radius:50%;background:#e0a13a}
.bottom-nav-inner{gap:clamp(0px,3vw,36px)}
.group-entry-button{gap:6px}
.group-count{display:inline-grid;place-items:center;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:#ddf5ee;color:#12856f;font-size:10px;line-height:1}
</style>
