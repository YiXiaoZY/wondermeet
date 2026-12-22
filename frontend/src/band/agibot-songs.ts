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
  // 无人声版：架子鼓放无人声伴奏，歌手做原曲（singerSong）的动作。
  // 进奏点按鼓机音频实际开播时间定：007、008 为 2026-12-21 实测，009–012 是估算值，待现场校准。
  {id:'007',name:'祝福你（无人声版）',bpm:'75.5',delay:21500,singerSong:'001'},
  {id:'008',name:'爱情鸟（无人声版）',bpm:'108',delay:24500,singerSong:'002'},
  {id:'009',name:'光辉岁月（无人声版）',bpm:'74',delay:30500,singerSong:'003'},
  {id:'010',name:'卡拉永远OK（无人声版）',bpm:'102',delay:28800,singerSong:'004'},
  {id:'011',name:'海阔天空（无人声版）',bpm:'77',delay:32000,singerSong:'005'},
  {id:'012',name:'爱情买卖（无人声版）',bpm:'95',delay:25300,singerSong:'006'},
]
