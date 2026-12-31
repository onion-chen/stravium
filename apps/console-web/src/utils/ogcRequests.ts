import type { BboxTuple, ServiceType } from '@/types/domain'
import { buildOgcEndpointBase, buildWmsEndpointBase } from '@/utils/format'
import {
  formatServiceVersionLabel,
  normalizeServiceVersion,
} from '@/utils/gisMeta'

export interface OgcFeatureQueryTarget {
  slug: string
  serviceType: ServiceType
  serviceVersion?: string | null
  serviceUrl?: string | null
  wmsUrl?: string | null
  wfsUrl?: string | null
}

export interface MapBoundsLike {
  west: number
  south: number
  east: number
  north: number
}

export interface BuiltOgcQueryRequest {
  url: string
  version: string
  protocolLabel: string
  params: URLSearchParams
  requestLabel: string
}

export const WFS_QUERY_COUNT = 20
export const WFS_PREVIEW_COUNT = 100
export const MIN_FEATURE_INFO_DIMENSION = 16
export const MAX_FEATURE_INFO_DIMENSION = 2048
export const EMPTY_FEATURE_MESSAGE = '当前位置无要素数据'
/** OpenLayers ImageWMS 原生 GetFeatureInfo 固定画布尺寸与中心像素（50/50）。 */
export const FEATURE_INFO_CANVAS_SIZE = 101
export const FEATURE_INFO_CENTER_PIXEL = 50
/** 以点击点为中心的小查询窗口半宽（度），避免整屏 BBOX 越界与宽屏超限。 */
export const FEATURE_INFO_WINDOW_DELTA_DEGREES = 0.01

/** 将任意经度环绕归一化到 [-180, 180)，供多世界平铺点击与鼠标坐标显示使用。 */
export function wrapLongitude(longitude: number): number {
  if (!Number.isFinite(longitude)) return 0
  return longitude - 360 * Math.floor((longitude + 180) / 360)
}

export function clampLatitude(latitude: number): number {
  if (!Number.isFinite(latitude)) return 0
  return Math.max(-90, Math.min(90, latitude))
}

export interface FeatureInfoWindow {
  /** 归一化并夹紧后的查询中心 [lng, lat]（EPSG:4326 坐标顺序） */
  center: [number, number]
  /** 小查询窗口 BBOX [west, south, east, north]（EPSG:4326） */
  extent: BboxTuple
  /** 供 ImageWMS.getFeatureInfoUrl 使用的分辨率（度/像素） */
  resolution: number
  delta: number
}

/**
 * 围绕归一化后的点击点构造固定小查询窗口（默认 ±0.01°）：
 * - 经度先环绕到 [-180,180] 再夹紧，纬度夹紧 [-90,90]，窗口整体不越界；
 * - 101×101 画布 → 分辨率 = 2δ / 101；中心像素固定为 (50, 50)。
 */
export function buildFeatureInfoWindow(
  longitude: number,
  latitude: number,
  delta = FEATURE_INFO_WINDOW_DELTA_DEGREES,
): FeatureInfoWindow {
  const safeDelta = Number.isFinite(delta) && delta > 0 ? Math.min(delta, 90) : FEATURE_INFO_WINDOW_DELTA_DEGREES
  const wrappedLng = wrapLongitude(longitude)
  const centerLng = Math.max(-180 + safeDelta, Math.min(180 - safeDelta, wrappedLng))
  const centerLat = Math.max(-90 + safeDelta, Math.min(90 - safeDelta, clampLatitude(latitude)))
  return {
    center: [centerLng, centerLat],
    extent: [
      centerLng - safeDelta,
      centerLat - safeDelta,
      centerLng + safeDelta,
      centerLat + safeDelta,
    ],
    resolution: (2 * safeDelta) / FEATURE_INFO_CANVAS_SIZE,
    delta: safeDelta,
  }
}

export interface FeatureInfoViewport {
  width: number
  height: number
  x: number
  y: number
  scale: number
}

/**
 * 将 GetFeatureInfo 的绘制尺寸与像素坐标按同一比例等比缩放并夹紧到 [16, 2048]。
 * 宽屏/高分屏下原始画布尺寸可能超过网关/出图面 2048 上限，缩放后仍保持点击位置
 * 对应同一地理点；返回值保证 0 <= x <= width - 1、0 <= y <= height - 1。
 */
export function normalizeFeatureInfoViewport(
  rawWidth: number,
  rawHeight: number,
  pointX: number,
  pointY: number,
): FeatureInfoViewport {
  const safeRawWidth = Number.isFinite(rawWidth) && rawWidth > 0 ? rawWidth : MIN_FEATURE_INFO_DIMENSION
  const safeRawHeight =
    Number.isFinite(rawHeight) && rawHeight > 0 ? rawHeight : MIN_FEATURE_INFO_DIMENSION
  let scale = 1
  const maxDimension = Math.max(safeRawWidth, safeRawHeight)
  if (maxDimension > MAX_FEATURE_INFO_DIMENSION) {
    scale = MAX_FEATURE_INFO_DIMENSION / maxDimension
  }
  const minDimension = Math.min(safeRawWidth, safeRawHeight)
  if (minDimension * scale < MIN_FEATURE_INFO_DIMENSION) {
    scale = MIN_FEATURE_INFO_DIMENSION / minDimension
  }
  // 常规画布比例下两个方向共用同一 scale；极端长宽比再逐项夹紧兜底
  const width = Math.min(
    MAX_FEATURE_INFO_DIMENSION,
    Math.max(MIN_FEATURE_INFO_DIMENSION, Math.round(safeRawWidth * scale)),
  )
  const height = Math.min(
    MAX_FEATURE_INFO_DIMENSION,
    Math.max(MIN_FEATURE_INFO_DIMENSION, Math.round(safeRawHeight * scale)),
  )
  const safePointX = Number.isFinite(pointX) ? pointX : 0
  const safePointY = Number.isFinite(pointY) ? pointY : 0
  return {
    width,
    height,
    x: clampPixel(safePointX * scale, width),
    y: clampPixel(safePointY * scale, height),
    scale,
  }
}

/** 判断 OGC 要素结果是否为空：features 为空数组或 numberReturned === 0。 */
export function isEmptyFeatureCollection(value: unknown): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const payload = value as { features?: unknown; numberReturned?: unknown }
  const featuresEmpty = Array.isArray(payload.features) && payload.features.length === 0
  return featuresEmpty || payload.numberReturned === 0
}

/** 像素坐标必须夹紧到 [0, size-1]，避免 WMS GetFeatureInfo 因越界报错。 */
export function clampPixel(value: number, size: number): number {
  const max = Math.max(0, Math.floor(size) - 1)
  const rounded = Number.isFinite(value) ? Math.round(value) : 0
  return Math.min(max, Math.max(0, rounded))
}

function formatCoord(value: number): string {
  return Number.isFinite(value) ? String(Number(value.toFixed(6))) : '0'
}

/**
 * WMS GetFeatureInfo 请求：
 * - 1.3.0：CRS=EPSG:4326，BBOX=lat_min,lon_min,lat_max,lon_max（纬度在前），像素参数 I / J；
 * - 1.1.1：SRS=EPSG:4326，BBOX=lon_min,lat_min,lon_max,lat_max（经度在前），像素参数 X / Y。
 */
export function buildWmsFeatureInfoRequest(
  target: OgcFeatureQueryTarget,
  bounds: MapBoundsLike,
  width: number,
  height: number,
  point: { x: number; y: number },
): BuiltOgcQueryRequest {
  const version = normalizeServiceVersion('wms_wmts', target.serviceVersion)
  const endpointBase = buildWmsEndpointBase(
    target.wmsUrl || (target.serviceUrl?.includes('/ogc/wms') ? target.serviceUrl : undefined),
  )
  // 同时兼容 MapWorkbench 预缩放与直接调用原始宽高两种方式；缩放幂等。
  const viewport = normalizeFeatureInfoViewport(width, height, point.x, point.y)
  const safeWidth = viewport.width
  const safeHeight = viewport.height
  const pixelX = viewport.x
  const pixelY = viewport.y
  const params = new URLSearchParams({
    SERVICE: 'WMS',
    REQUEST: 'GetFeatureInfo',
    VERSION: version,
    LAYERS: target.slug,
    QUERY_LAYERS: target.slug,
    WIDTH: String(safeWidth),
    HEIGHT: String(safeHeight),
    INFO_FORMAT: 'application/json',
  })

  if (version === '1.3.0') {
    params.set('CRS', 'EPSG:4326')
    params.set(
      'BBOX',
      [bounds.south, bounds.west, bounds.north, bounds.east].map(formatCoord).join(','),
    )
    params.set('I', String(pixelX))
    params.set('J', String(pixelY))
  } else {
    params.set('SRS', 'EPSG:4326')
    params.set(
      'BBOX',
      [bounds.west, bounds.south, bounds.east, bounds.north].map(formatCoord).join(','),
    )
    params.set('X', String(pixelX))
    params.set('Y', String(pixelY))
  }

  return {
    url: `${endpointBase}?${params.toString()}`,
    version,
    protocolLabel: formatServiceVersionLabel('wms_wmts', version),
    params,
    requestLabel: `${endpointBase}?${params.toString()}`,
  }
}

/**
 * WFS GetFeature 请求：
 * - 2.0.0：TYPENAMES、COUNT、STARTINDEX、BBOX（lon,lat 顺序）；
 * - 1.1.0：TYPENAME、MAXFEATURES、SRSNAME=EPSG:4326、BBOX。
 */
export function buildWfsFeatureRequest(
  target: OgcFeatureQueryTarget,
  bbox: BboxTuple,
  count = WFS_QUERY_COUNT,
  startIndex = 0,
): BuiltOgcQueryRequest {
  const version = normalizeServiceVersion('wfs', target.serviceVersion)
  const endpointBase = buildOgcEndpointBase(
    target.wfsUrl ||
      (target.serviceUrl && /\/ogc\/wfs/i.test(target.serviceUrl) ? target.serviceUrl : undefined),
    '/ogc/wfs',
  )
  const safeCount = Math.max(1, Math.floor(count))
  const safeStart = Math.max(0, Math.floor(startIndex))
  const bboxText = bbox.map(formatCoord).join(',')
  const params = new URLSearchParams({
    SERVICE: 'WFS',
    REQUEST: 'GetFeature',
    VERSION: version,
  })

  if (version === '2.0.0') {
    params.set('TYPENAMES', target.slug)
    params.set('COUNT', String(safeCount))
    params.set('STARTINDEX', String(safeStart))
    params.set('BBOX', bboxText)
  } else {
    params.set('TYPENAME', target.slug)
    params.set('MAXFEATURES', String(safeCount))
    params.set('SRSNAME', 'EPSG:4326')
    params.set('BBOX', bboxText)
  }

  return {
    url: `${endpointBase}?${params.toString()}`,
    version,
    protocolLabel: formatServiceVersionLabel('wfs', version),
    params,
    requestLabel: `${endpointBase}?${params.toString()}`,
  }
}

export interface OgcErrorDetail {
  message: string
  traceId: string | null
}

function pickText(value: unknown): string {
  return typeof value === 'string' && value.trim() ? value.trim() : ''
}

function decodeXmlText(value: string): string {
  return value
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .trim()
}

function extractXmlError(raw: string): OgcErrorDetail | null {
  const exceptionText = raw.match(
    /<(?:[A-Za-z0-9_.-]+:)?ExceptionText\b[^>]*>([\s\S]*?)<\/(?:[A-Za-z0-9_.-]+:)?ExceptionText>/i,
  )
  const serviceException = raw.match(
    /<(?:[A-Za-z0-9_.-]+:)?ServiceException\b[^>]*>([\s\S]*?)<\/(?:[A-Za-z0-9_.-]+:)?ServiceException>/i,
  )
  const message = decodeXmlText(exceptionText?.[1] || serviceException?.[1] || '')
  if (!message) return null
  const traceMatch =
    raw.match(
      /<(?:[A-Za-z0-9_.-]+:)?traceId\b[^>]*>([\s\S]*?)<\/(?:[A-Za-z0-9_.-]+:)?traceId>/i,
    ) || raw.match(/traceId=["']([^"']+)["']/i)
  return { message, traceId: traceMatch ? decodeXmlText(traceMatch[1]) : null }
}

/**
 * 解析 OGC / 控制面错误响应：优先读取 JSON `error.message` / `error.traceId`
 * （兼容顶层 `message` / `traceId`），其次 OGC XML ExceptionReport，最后纯文本兜底。
 */
export function parseOgcErrorText(
  responseText: string,
  headerTraceId?: string | null,
): OgcErrorDetail {
  const raw = (responseText || '').trim()
  const headerTrace = headerTraceId?.trim() || null

  if (raw) {
    try {
      const parsed: unknown = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const top = parsed as Record<string, unknown>
        const nested =
          top.error && typeof top.error === 'object' && !Array.isArray(top.error)
            ? (top.error as Record<string, unknown>)
            : null
        const message =
          pickText(nested?.message) ||
          pickText(top.message) ||
          pickText(top.detail) ||
          pickText(nested?.detail) ||
          pickText(nested?.code) ||
          pickText(top.code)
        const traceId =
          pickText(nested?.traceId) ||
          pickText(top.traceId) ||
          pickText(nested?.trace_id) ||
          pickText(top.trace_id) ||
          headerTrace
        if (message || traceId) {
          return { message: message || '服务返回错误，请稍后重试', traceId: traceId || null }
        }
      }
    } catch {
      // 非 JSON，继续按 XML / 纯文本解析
    }

    const xml = extractXmlError(raw)
    if (xml) return { message: xml.message, traceId: xml.traceId || headerTrace }

    const plain = decodeXmlText(raw)
    if (plain) return { message: plain.slice(0, 500), traceId: headerTrace }
  }

  return { message: '服务返回异常，请稍后重试', traceId: headerTrace }
}

/** 生成对用户可读的非 2xx 查询失败提示：透出后端 error.message 与 traceId。 */
export function formatOgcHttpError(
  httpStatus: number,
  responseText: string,
  headerTraceId?: string | null,
): string {
  const detail = parseOgcErrorText(responseText, headerTraceId)
  const tracePart = detail.traceId ? `（排查编号：${detail.traceId}）` : ''
  return `查询失败（HTTP ${httpStatus}）：${detail.message}${tracePart}`
}

/** 属性表：一行 = 要素的一个属性字段。 */
export interface FeatureInfoPropertyRow {
  key: string
  value: unknown
  /** 表格展示文本（空值显示为 —；嵌套对象/数组显示 JSON 文本）。 */
  displayText: string
  /** 复制到剪贴板的原始文本（空值为空字符串；嵌套值同 displayText）。 */
  copyText: string
  isEmpty: boolean
}

/** 属性表：单条命中要素。 */
export interface FeatureInfoFeatureView {
  index: number
  /** 优先取 GeoJSON feature.id，其次 properties.id/fid/gid 等；不存在时为 null。 */
  featureId: string | null
  properties: FeatureInfoPropertyRow[]
  raw: unknown
}

export interface FeatureInfoTableData {
  features: FeatureInfoFeatureView[]
  returnedCount: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function primitiveIdText(value: unknown): string | null {
  if (typeof value === 'string') return value.trim() ? value : null
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'bigint') return String(value)
  return null
}

function extractFeatureId(candidate: Record<string, unknown>, properties: Record<string, unknown>): string | null {
  const rawId = primitiveIdText(candidate.id)
  if (rawId) return rawId
  for (const key of ['id', 'fid', 'FID', 'gid', 'GID', 'objectid', 'OBJECTID', 'ogc_fid']) {
    const text = primitiveIdText(properties[key])
    if (text) return text
  }
  return null
}

/** 将任意属性值转换为可展示、可复制的文本；null/undefined/空白字符串标记为空值。 */
export function formatFeatureInfoValue(value: unknown): {
  displayText: string
  copyText: string
  isEmpty: boolean
} {
  if (value === null || value === undefined) {
    return { displayText: '—', copyText: '', isEmpty: true }
  }
  if (typeof value === 'string') {
    const isEmpty = value.trim().length === 0
    return { displayText: isEmpty ? '—' : value, copyText: value, isEmpty }
  }
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') {
    const text = String(value)
    return { displayText: text, copyText: text, isEmpty: false }
  }
  try {
    const text = JSON.stringify(value)
    if (text !== undefined) return { displayText: text, copyText: text, isEmpty: false }
  } catch {
    // 循环引用等非常规 JSON 值回退为 String
  }
  const fallback = String(value)
  return { displayText: fallback, copyText: fallback, isEmpty: false }
}

function normalizeFeatureCandidate(candidate: unknown, index: number): FeatureInfoFeatureView | null {
  if (!isRecord(candidate)) return null
  const hasPropertiesObject = isRecord(candidate.properties)
  const isFeatureLike =
    candidate.type === 'Feature' || hasPropertiesObject || Object.prototype.hasOwnProperty.call(candidate, 'geometry')
  let rawProperties: Record<string, unknown>
  if (hasPropertiesObject) {
    rawProperties = candidate.properties as Record<string, unknown>
  } else if (isFeatureLike) {
    rawProperties = {}
  } else {
    rawProperties = candidate
  }
  const keys = Object.keys(rawProperties)
  // 既不是 Feature 形状、又没有任何键的裸对象（如响应为 {}）视为无数据；
  // 真正的 Feature（含 geometry/properties/type）即使没有属性也保留，以展示 ID 与空属性提示。
  if (!isFeatureLike && keys.length === 0) return null
  const featureId = extractFeatureId(candidate, rawProperties)
  const properties: FeatureInfoPropertyRow[] = keys.map((key) => {
    const formatted = formatFeatureInfoValue(rawProperties[key])
    return {
      key,
      value: rawProperties[key],
      displayText: formatted.displayText,
      copyText: formatted.copyText,
      isEmpty: formatted.isEmpty,
    }
  })
  return { index, featureId, properties, raw: candidate }
}

/**
 * 将 GeoJSON FeatureCollection / 单 Feature / Feature 数组 / 属性对象统一归一化为属性表行数据。
 * - 支持 WMS GetFeatureInfo（application/json）与 WFS GetFeature（GeoJSON）返回的多要素；
 * - 要素属性保持服务端字段顺序；无属性 Feature 保留为空属性要素（仍可切换并查看 ID）。
 */
export function parseFeatureInfoTable(payload: unknown): FeatureInfoTableData {
  const rawCandidates: unknown[] = []
  let plainObjectAsAttributes = false
  if (Array.isArray(payload)) {
    rawCandidates.push(...payload)
  } else if (isRecord(payload)) {
    if (Array.isArray(payload.features)) {
      rawCandidates.push(...payload.features)
    } else if (
      payload.type === 'Feature' ||
      isRecord(payload.properties) ||
      Object.prototype.hasOwnProperty.call(payload, 'geometry')
    ) {
      rawCandidates.push(payload)
    } else if (payload.type !== 'FeatureCollection' && Object.keys(payload).length > 0) {
      // 非标准 GeoJSON 的 WMS JSON 响应：把顶层对象当作单条要素的属性集合
      rawCandidates.push(payload)
      plainObjectAsAttributes = true
    }
  }
  const features: FeatureInfoFeatureView[] = []
  for (const candidate of rawCandidates) {
    const normalized = normalizeFeatureCandidate(candidate, features.length)
    if (normalized) features.push(normalized)
  }
  if (plainObjectAsAttributes && features.length === 0) {
    const synthetic = normalizeFeatureCandidate({ properties: rawCandidates[0] }, 0)
    if (synthetic) features.push(synthetic)
  }
  return { features, returnedCount: features.length }
}

/** 横向标准属性表：合并全部命中要素的字段名作为表头列（按首次出现顺序，去重）。 */
export function collectFeatureInfoColumns(features: FeatureInfoFeatureView[]): string[] {
  const columns: string[] = []
  const seen = new Set<string>()
  for (const feature of features) {
    for (const property of feature.properties) {
      if (!seen.has(property.key)) {
        seen.add(property.key)
        columns.push(property.key)
      }
    }
  }
  return columns
}

function cleanTsvCell(text: string): string {
  return text.replace(/\r\n|\r|\n/g, '\\n').replace(/\t/g, ' ')
}

/**
 * 横向标准属性表整表复制文本（TSV）：
 * - 表头：`要素 ID` + 当前展示的属性列；
 * - 每条要素一行，缺失/空值单元格复制为空串；首列为要素 ID（缺失时回退 `#序号`）。
 */
export function formatFeatureInfoGridTsv(
  features: FeatureInfoFeatureView[],
  columns: string[],
): string {
  const lines: string[] = [['要素 ID', ...columns].map(cleanTsvCell).join('\t')]
  for (let index = 0; index < features.length; index++) {
    const feature = features[index]
    const cells = columns.map((column) => {
      const property = feature.properties.find((item) => item.key === column)
      return cleanTsvCell(property ? property.copyText : '')
    })
    lines.push([feature.featureId ?? `#${index + 1}`, ...cells].map(cleanTsvCell).join('\t'))
  }
  return lines.join('\n')
}

/** 将当前要素（可按隐藏空值过滤后的属性行）格式化为可复制的 TSV 文本。 */
export function formatFeatureTableTsv(
  _feature: FeatureInfoFeatureView,
  properties: FeatureInfoPropertyRow[],
): string {
  const clean = (text: string): string => text.replace(/\r\n|\r|\n/g, '\\n').replace(/\t/g, ' ')
  const lines = ['字段名\t属性值']
  for (const property of properties) {
    lines.push(`${clean(property.key)}\t${clean(property.copyText)}`)
  }
  return lines.join('\n')
}
