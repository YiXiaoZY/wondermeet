import {api} from './api'


export type G1Direction='forward'|'backward'|'left'|'right'|'turn_left'|'turn_right'
export type G1State='damp'|'stand_up'|'start'|'squat_up'|'zero_torque'
export type G1Capabilities={
  supported:boolean
  move:boolean
  rotate:boolean
  states:G1State[]
  state_labels:Record<G1State,string>
  stop:boolean
  speed:'default'
  ack_timeout_seconds:number
}
export type G1PublicSession={operator:string;expires_at:string;remaining_seconds:number}
export type G1ControlStatus={
  robot_id:string
  supported:boolean
  configured:boolean
  enabled:boolean
  channel_connected:boolean
  ack_channel:{enabled:boolean;connected:boolean;subscribed:boolean;accepted:number;rejected:number}
  online:boolean
  reason:string|null
  capabilities:G1Capabilities|null
  session:G1PublicSession|null
}
export type G1ControlSession=G1PublicSession&{
  session_id:string
  robot_id:string
  lease_seconds:number
  capabilities?:G1Capabilities
}
export type G1CommandResult={
  accepted:boolean
  action:'move'|'state'|'stop'
  sequence:number
  session_id:string
  expires_at:string
  ack_timeout_seconds:number
}
export type G1Ack={
  session_id:string
  sequence:number
  action:'move'|'state'|'stop'
  status:'succeeded'|'failed'|'rejected'|'stopped'
  code:string
  message:string
  processed_at:string
  received_at:string
  return_code?:number|null
  state?:string
  directions?:string[]
  details?:Record<string,unknown>
}
export type G1AckResult={pending:boolean;ack:G1Ack|null}

const base=(robotId:string)=>`/g1/robots/${robotId}/control`

export const g1ControlApi={
  status:(robotId:string)=>api<G1ControlStatus>(base(robotId)),
  takeover:(robotId:string,operator:string)=>api<G1ControlSession>(`${base(robotId)}/takeover`,{
    method:'POST',body:JSON.stringify({operator}),
  }),
  heartbeat:(robotId:string,sessionId:string)=>api<G1ControlSession>(`${base(robotId)}/heartbeat`,{
    method:'POST',body:JSON.stringify({session_id:sessionId}),
  }),
  command:(robotId:string,payload:Record<string,unknown>)=>api<G1CommandResult>(`${base(robotId)}/commands`,{
    method:'POST',body:JSON.stringify(payload),
  }),
  stop:(robotId:string,sessionId?:string)=>api<G1CommandResult>(`${base(robotId)}/stop`,{
    method:'POST',body:JSON.stringify(sessionId?{session_id:sessionId}:{}),
  }),
  release:(robotId:string,sessionId:string)=>api<void>(`${base(robotId)}/release`,{
    method:'POST',body:JSON.stringify({session_id:sessionId}),
  }),
  ack:(robotId:string,sessionId:string,sequence:number)=>api<G1AckResult>(
    `${base(robotId)}/acks/${sequence}?session_id=${encodeURIComponent(sessionId)}`,
  ),
}
