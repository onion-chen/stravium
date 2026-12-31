/** 空间量测与分析工具箱：公共类型定义 */

export type MapToolEngineMode = '2d' | '3d'

export type MapToolId =
  | 'distance'
  | 'area'
  | 'triangle'
  | 'coord'
  | 'los'
  | 'profile'
  | 'shadow'
  | 'flood'

export type DistanceUnit = 'auto' | 'm' | 'km'
export type AreaUnit = 'auto' | 'm2' | 'km2' | 'mu' | 'ha'
export type DistanceMode = 'straight' | 'ground'

export interface LosOptions {
  /** 观察点离地高度（米） */
  observerHeight: number
  /** 沿线地形/表面采样点数 */
  sampleCount: number
}

export interface ShadowOptions {
  /** 日期字符串 YYYY-MM-DD */
  date: string
  /** 当天分钟数（360 = 06:00，1080 = 18:00） */
  minutes: number
  /** 是否正在自动播放 */
  playing: boolean
}

export interface FloodOptions {
  /** 最低水位（米） */
  minHeight: number
  /** 最高水位（米） */
  maxHeight: number
  /** 当前水位（米） */
  currentHeight: number
  /** 上涨速度（米/秒） */
  speed: number
  /** 是否正在自动播放 */
  playing: boolean
}

export interface ProfileSamplePoint {
  distance: number
  elevation: number
  lng: number
  lat: number
}

export interface ProfileResultData {
  id: string
  title: string
  totalDistance: number
  minElevation: number
  maxElevation: number
  elevationGain: number
  elevationLoss: number
  samples: ProfileSamplePoint[]
}

export interface FloodReadyData {
  id: string
  minHeight: number
  maxHeight: number
  totalArea: number
}

export interface MapToolResultDetail {
  label: string
  value: string
}

export interface MapToolResultItem {
  id: string
  tool: MapToolId
  title: string
  summary: string
  details: MapToolResultDetail[]
  copyText: string
  visible: boolean
  createdAt: number
  profileData?: ProfileResultData
  floodMeta?: {
    minHeight: number
    maxHeight: number
    totalArea: number
  }
}
