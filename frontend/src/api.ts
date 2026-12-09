export type Brand = {id:string;name:string;english:string;models:string[];color:string;adapter:string|null;description:string;supported_models:string[]}
export type Fault = {code:string;message:string;severity:'warning'|'fault';source?:string|null;raw_value?:number|null}
export type ArmReading = {joints:number[];gripper:number|null;fresh:boolean|null}
export type ArmPair = {leader:ArmReading|null;follower:ArmReading|null}
export type ArmsSnapshot = {left:ArmPair|null;right:ArmPair|null}
export type BatteryPack = {connected?:boolean|null;charge_percent?:number|null;temperature_c?:number|null}

export type Robot = {id:string;number:string;name:string;brand:string;model:string;ip:string;reported_ip:string|null;port:number;zone:string;source:'real'|'demo';connection_status:'online'|'offline'|'pending'|'stale';health_status:'normal'|'warning'|'fault'|'unknown';operating_state:string;battery_percent:number|null;temperature?:number|null;observed_at:string|null;last_received_at:string|null;last_attempt:string|null;last_error:string|null;faults:Fault[];adapter_supported:boolean;adapter:string;diagnostic_scope?:string;mode_machine?:number|null;fsm_id?:number|null;fsm_mode?:number|null;motion_state_status?:'fresh'|'timeout'|'unavailable';temperature_source?:'motor_max'|'battery_or_bms_max'|'battery_temperature'|null;selftest_raw?:string|null;battery_alarm_raw?:string|null;mainboard_state_raw?:number[];arms?:ArmsSnapshot|null;battery_1?:BatteryPack|null;battery_2?:BatteryPack|null;robot_state?:string|null;has_fault?:boolean|null;active_fault_count?:number|null;control_supported?:boolean;control_enabled?:boolean}
export type ControlAction = {id:string;label:string;mode?:'prepare'|'walking'|'soccer';group?:'lion'|string}
export type ControlCapabilities = {supported:boolean;move:boolean;rotate:boolean;states:string[];state_labels?:Record<string,string>;head?:boolean
  state_keys?:Record<string,string>;actions?:ControlAction[];stop:boolean;speed:string}
export type ControlStatus = {robot_id:string;supported:boolean;configured:boolean;enabled:boolean;channel_connected:boolean;online:boolean;reason:string|null;capabilities:ControlCapabilities|null;session:{operator:string;expires_at:string;remaining_seconds:number}|null}
export type ControlSession = {session_id:string;robot_id:string;operator:string;lease_seconds:number;expires_at:string;remaining_seconds:number;capabilities?:ControlCapabilities}
export type ControlCommandResult = {accepted:boolean;action:string;sequence:number;expires_at:string;action_id?:string}
export type GroupRobot = {id:string;name:string;number:string;zone:string;model?:string;online:boolean;selectable:boolean;reason:string|null}
export type GroupModel = {model:string;robots:GroupRobot[];actions?:ControlAction[]}
export type GroupControlStatus = {enabled:boolean;brand:string;reason:string|null;states:string[];state_labels?:Record<string,string>;actions:ControlAction[];moves:string[];models:GroupModel[]}
export type GroupTurnDirection = 'turn_left'|'turn_right'
export type GroupCommand = {type:'state';state:string}|{type:'action';action_id:string}|{type:'move';direction:GroupTurnDirection}|{type:'stop'}
export type GroupCommandResult = {group_id:string;command:GroupCommand;accepted:{robot_id:string;sequence:number}[];rejected:{robot_id:string;reason:string;code?:string}[]}
export type Camera = {id:string;name:string;ip:string;zone:string;status:string}

const initial = localStorage.getItem('wm-api-base') || ''
export function apiBase(){ return (localStorage.getItem('wm-api-base') || '').replace(/[/]$/,'') }
export async function api<T>(path:string, options:RequestInit = {}):Promise<T>{
  const response = await fetch(`${apiBase()}/api/v1${path}`,{...options,headers:{'Content-Type':'application/json',...options.headers},signal:AbortSignal.timeout(15000)})
  if(!response.ok){
    const data = await response.json().catch(()=>({detail:'请求失败'}))
    throw new Error(typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail) ? data.detail.map((x:{msg:string})=>x.msg).join('；') : '请求失败，请稍后重试')
  }
  if(response.status===204) return undefined as T
  return response.json()
}
export const configuredBase = initial
