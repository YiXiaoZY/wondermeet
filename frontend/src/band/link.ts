// 乐队无线模块（CH340 / WSN-31）的 USB 串口链路：电脑走 Web Serial，安卓 Chrome 走 WebUSB。
// 只负责连接和发包，不包含演出流程。每包前 2 字节是目标地址，后面是文本指令。
// TypeScript 的 DOM 类型不含这两个接口，这里只声明用到的部分。
type SerialPortLike=EventTarget&{
  readable:ReadableStream<Uint8Array>|null
  writable:WritableStream<Uint8Array>|null
  open(options:{baudRate:number;dataBits:number;stopBits:number;parity:string;flowControl:string}):Promise<void>
  setSignals(signals:{dataTerminalReady:boolean;requestToSend:boolean}):Promise<void>
  close():Promise<void>
}
type UsbTransferResult={status?:string;bytesWritten?:number}
type UsbControlSetup={requestType:'vendor';recipient:'device';request:number;value:number;index:number}
type UsbEndpoint={direction:string;type:string;endpointNumber:number}
type UsbDeviceLike={
  opened:boolean
  configuration:{interfaces:{alternate:{endpoints:UsbEndpoint[]}}[]}|null
  open():Promise<void>
  close():Promise<void>
  selectConfiguration(value:number):Promise<void>
  claimInterface(index:number):Promise<void>
  controlTransferOut(setup:UsbControlSetup):Promise<UsbTransferResult>
  controlTransferIn(setup:UsbControlSetup,length:number):Promise<unknown>
  transferOut(endpoint:number,data:Uint8Array):Promise<UsbTransferResult>
}
type DeviceNavigator=Navigator&{
  serial?:EventTarget&{requestPort():Promise<SerialPortLike>}
  usb?:EventTarget&{requestDevice(options:{filters:{vendorId:number;productId:number}[]}):Promise<UsbDeviceLike>}
}
export type LinkMode='serial'|'webusb'

const nav=navigator as DeviceNavigator
const CH340_FILTERS=[{vendorId:0x1a86,productId:0x7523},{vendorId:0x1a86,productId:0x5523}]
const USB_PACKET_MAX=60
const USB_PACKET_GAP=30
const OPEN_SETTLE_MS=300
const encoder=new TextEncoder()

// 页面最小化或切到后台后，浏览器会把页面定时器放慢到每秒甚至每分钟一次；Worker 里的定时器不受影响。
const timerWorker=typeof Worker==='undefined'?null:new Worker(URL.createObjectURL(new Blob(['onmessage=e=>setTimeout(()=>postMessage(e.data[0]),e.data[1])'],{type:'text/javascript'})))
const timerWaiting=new Map<number,()=>void>()
let timerId=0
timerWorker?.addEventListener('message',event=>{timerWaiting.get(event.data)?.();timerWaiting.delete(event.data)})
export const sleep=(ms:number)=>new Promise<void>(resolve=>{
  if(!timerWorker){setTimeout(resolve,ms);return}
  timerWaiting.set(++timerId,resolve)
  timerWorker.postMessage([timerId,ms])
})
export const isAndroid=/Android/i.test(navigator.userAgent)
export const linkSupported=!!(nav.serial||nav.usb)

let port:SerialPortLike|null=null
let writer:WritableStreamDefaultWriter<Uint8Array>|null=null
let usbDevice:UsbDeviceLike|null=null
let usbEndpoint=0
let mode:LinkMode|null=null

function reset(){port=null;writer=null;usbDevice=null;usbEndpoint=0;mode=null}

function makePacket(address:string,content:Uint8Array){
  const packet=new Uint8Array(2+content.length)
  packet[0]=Number.parseInt(address.slice(0,2),16)
  packet[1]=Number.parseInt(address.slice(2,4),16)
  packet.set(content,2)
  return packet
}

export async function writePacket(address:string,text:string){
  const content=encoder.encode(text)
  if(mode==='serial'&&writer){
    await writer.write(makePacket(address,content))
    return
  }
  if(mode==='webusb'&&usbDevice){
    // 每个 USB 分包都要重新带上目标地址。
    const payloadMax=USB_PACKET_MAX-2
    for(let offset=0;offset<content.length;offset+=payloadMax){
      const packet=makePacket(address,content.subarray(offset,offset+payloadMax))
      const result=await usbDevice.transferOut(usbEndpoint,packet)
      if(result?.status!=='ok')throw new Error(`CH340 USB 写入失败：${result?.status??'无返回'}`)
      if(typeof result.bytesWritten==='number'&&result.bytesWritten!==packet.length)throw new Error(`CH340 USB 写入不完整：${result.bytesWritten}/${packet.length}`)
      await sleep(USB_PACKET_GAP)
    }
    return
  }
  throw new Error('串口未连接')
}

async function openSerial(baud:number):Promise<LinkMode>{
  try{
    port=await nav.serial!.requestPort()
    await port.open({baudRate:baud,dataBits:8,stopBits:1,parity:'none',flowControl:'none'})
    try{await port.setSignals({dataTerminalReady:true,requestToSend:false})}catch{}
    await sleep(OPEN_SETTLE_MS)
    if(!port.writable)throw new Error('串口不可写')
    writer=port.writable.getWriter()
    return mode='serial'
  }catch(error){
    try{writer?.releaseLock()}catch{}
    try{if(port?.readable||port?.writable)await port.close()}catch{}
    reset()
    throw error
  }
}

async function ch340Write(device:UsbDeviceLike,request:number,value:number,index:number){
  const result=await device.controlTransferOut({requestType:'vendor',recipient:'device',request,value,index})
  if(result?.status!=='ok')throw new Error(`CH340 控制传输失败：0x${request.toString(16)}`)
}
function ch340Read(device:UsbDeviceLike,request:number,value:number,index:number,length:number){
  return device.controlTransferIn({requestType:'vendor',recipient:'device',request,value,index},length)
}
async function ch340SetBaud(device:UsbDeviceLike,baud:number){
  let factor=Math.floor(1532620800/baud)
  let divisor=3
  while(factor>0xfff0&&divisor>0){factor>>=3;divisor-=1}
  if(factor>0xfff0)throw new Error(`不支持的波特率：${baud}`)
  factor=0x10000-factor
  divisor|=0x80
  await Promise.all([
    ch340Write(device,0x9a,0x1312,((factor&0xff00)|divisor)&0xffff),
    ch340Write(device,0x9a,0x0f2c,factor&0xff),
  ])
}
async function initializeCH340(device:UsbDeviceLike,baud:number){
  await ch340Read(device,0x5f,0,0,2)
  await ch340Write(device,0xa1,0,0)
  await ch340SetBaud(device,9600)
  await ch340Read(device,0x95,0x2518,0,2)
  await ch340Write(device,0x9a,0x2518,0xc3)
  await ch340Read(device,0x95,0x0706,0,2)
  await ch340Write(device,0xa1,0x501f,0xd90a)
  await ch340SetBaud(device,baud)
  await ch340Write(device,0xa4,(~0x20)&0xffff,0) // DTR 开、RTS 关
}

async function openWebUsb(baud:number):Promise<LinkMode>{
  try{
    const device=usbDevice=await nav.usb!.requestDevice({filters:CH340_FILTERS})
    await device.open()
    if(!device.configuration)await device.selectConfiguration(1)
    const interfaces=device.configuration?.interfaces??[]
    for(let index=0;index<interfaces.length;index+=1)await device.claimInterface(index)
    const endpoint=interfaces.at(-1)?.alternate.endpoints.find(item=>item.direction==='out'&&item.type==='bulk')
    if(!endpoint)throw new Error('找不到 CH340 bulk 输出端点')
    usbEndpoint=endpoint.endpointNumber
    await initializeCH340(device,baud)
    await sleep(OPEN_SETTLE_MS)
    return mode='webusb'
  }catch(error){
    try{if(usbDevice?.opened)await usbDevice.close()}catch{}
    reset()
    throw error
  }
}

export async function openLink(baud:number,onFallback:()=>void):Promise<LinkMode>{
  if(isAndroid&&nav.usb)return openWebUsb(baud)
  if(nav.serial){
    try{return await openSerial(baud)}
    catch(error){
      // NotFoundError 表示用户在选择框点了取消，不再弹第二个框。
      if(!nav.usb||(error as Error)?.name==='NotFoundError')throw error
      onFallback()
    }
  }
  if(nav.usb)return openWebUsb(baud)
  throw new Error('当前浏览器不能使用 USB，请用电脑版 Chrome / Edge 打开')
}

export async function closeLink(){
  if(writer){
    const current=writer
    try{await current.close()}finally{current.releaseLock();writer=null}
  }
  if(port)await port.close()
  if(usbDevice?.opened)await usbDevice.close()
  reset()
}

// 连接建立后设备被拔出时回调；连接过程中的失败由 openLink 自己抛出。
export function onLinkLost(handler:(label:string)=>void){
  nav.serial?.addEventListener('disconnect',event=>{
    if(mode&&port&&(event.target===port||(event as Event&{port?:unknown}).port===port)){reset();handler('串口设备')}
  })
  nav.usb?.addEventListener('disconnect',event=>{
    if(mode&&usbDevice&&(event as Event&{device?:unknown}).device===usbDevice){reset();handler('USB 设备')}
  })
}
