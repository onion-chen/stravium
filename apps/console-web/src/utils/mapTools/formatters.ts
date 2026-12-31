import type { AreaUnit, DistanceUnit, MapToolId } from '@/types/mapTools'

const EARTH_RADIUS_METERS = 6371008.8

let toolIdSeq = 0

/** 生成当前会话内唯一的结果 ID */
export function createToolResultId(prefix: string): string {
  toolIdSeq += 1
  return `${prefix}-${Date.now().toString(36)}-${toolIdSeq}`
}

/** 格式化工具名称（大白话） */
export const MAP_TOOL_LABELS: Record<MapToolId, string> = {
  distance: '测距',
  area: '测面',
  triangle: '三角测量',
  coord: '坐标拾取',
  los: '通视分析',
  profile: '地形剖面',
  shadow: '日照阴影',
  flood: '淹没模拟',
}

/** 格式化距离读数 */
export function formatDistance(meters: number, unit: DistanceUnit = 'auto'): string {
  if (!Number.isFinite(meters) || meters < 0) return '—'
  if (unit === 'km' || (unit === 'auto' && meters >= 1000)) {
    return `${(meters / 1000).toFixed(meters >= 10000 ? 2 : 3)} km`
  }
  return `${meters.toFixed(meters >= 100 ? 1 : 2)} m`
}

/** 格式化面积读数 */
export function formatArea(sqMeters: number, unit: AreaUnit = 'auto'): string {
  if (!Number.isFinite(sqMeters) || sqMeters < 0) return '—'
  if (unit === 'km2' || (unit === 'auto' && sqMeters >= 1_000_000)) {
    return `${(sqMeters / 1_000_000).toFixed(sqMeters >= 10_000_000 ? 2 : 4)} km²`
  }
  if (unit === 'mu') {
    return `${(sqMeters / 666.6666667).toFixed(2)} 亩`
  }
  if (unit === 'ha') {
    return `${(sqMeters / 10_000).toFixed(3)} 公顷`
  }
  return `${sqMeters.toFixed(sqMeters >= 1000 ? 1 : 2)} m²`
}

/** 格式化高程/高差读数 */
export function formatElevation(meters: number, signed = false): string {
  if (!Number.isFinite(meters)) return '—'
  const sign = signed && meters > 0 ? '+' : ''
  return `${sign}${meters.toFixed(2)} m`
}

/** 格式化角度读数 */
export function formatAngle(deg: number, signed = false): string {
  if (!Number.isFinite(deg)) return '—'
  const sign = signed && deg > 0 ? '+' : ''
  return `${sign}${deg.toFixed(1)}°`
}

/** 格式化 WGS84 经纬度 */
export function formatLonLat(lng: number, lat: number): string {
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return '—'
  return `${lng.toFixed(6)}°, ${lat.toFixed(6)}°`
}

/** 格式化当天分钟数为 HH:mm */
export function formatMinutesToTime(minutes: number): string {
  const clamped = Math.max(0, Math.min(1439, Math.round(minutes)))
  const hh = Math.floor(clamped / 60)
  const mm = clamped % 60
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
}

/** 获取今天的 YYYY-MM-DD 本地日期 */
export function todayDateString(): string {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

/** Haversine 球面距离（米） */
export function haversineDistance(
  lng1: number,
  lat1: number,
  lng2: number,
  lat2: number,
): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180
  const dLat = toRad(lat2 - lat1)
  const dLng = toRad(lng2 - lng1)
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) * Math.sin(dLng / 2)
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)))
  return EARTH_RADIUS_METERS * c
}

/** 球面多边形近似面积（平方米，Chamberlain-Duquette 球面积分公式） */
export function computeSphericalPolygonArea(coords: Array<[number, number]>): number {
  if (coords.length < 3) return 0
  const toRad = (deg: number) => (deg * Math.PI) / 180
  let total = 0
  const n = coords.length
  for (let i = 0; i < n; i += 1) {
    const [lng1, lat1] = coords[i]
    const [lng2, lat2] = coords[(i + 1) % n]
    total += toRad(lng2 - lng1) * (2 + Math.sin(toRad(lat1)) + Math.sin(toRad(lat2)))
  }
  return Math.abs((total * EARTH_RADIUS_METERS * EARTH_RADIUS_METERS) / 2)
}

/** 计算二维多边形射线法点内判定 */
export function isPointInPolygon(
  lng: number,
  lat: number,
  ring: Array<[number, number]>,
): boolean {
  let inside = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0]
    const yi = ring[i][1]
    const xj = ring[j][0]
    const yj = ring[j][1]
    const intersect =
      yi > lat !== yj > lat && lng < ((xj - xi) * (lat - yi)) / (yj - yi + 1e-12) + xi
    if (intersect) inside = !inside
  }
  return inside
}
