// 智元灵犀乐队曲目表，编号对应架子鼓（0011）的曲目号，字段含义见 songs.ts。
import type {BandSong} from './songs'

export const AGIBOT_SONGS:readonly BandSong[]=[
  {id:'000',name:'标准坐姿',bpm:'',delay:0,drumOnly:true},
  {id:'001',name:'祝福你',bpm:'75.5',delay:35000},
  {id:'002',name:'爱情鸟',bpm:'108',delay:35000},
  {id:'003',name:'光辉岁月',bpm:'74',delay:35000},
  {id:'004',name:'卡拉永远OK',bpm:'102',delay:35000},
  {id:'005',name:'海阔天空',bpm:'77',delay:35000},
  {id:'006',name:'爱情买卖',bpm:'95',delay:35000},
]
