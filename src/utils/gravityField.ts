/**
 * 重力数据 v1.0 纯函数工具集。
 *
 * 契约要点：
 * - manifest.json：grid(width×height)、bbox、valueRange、epochs[]、timeVarying、quantity、unit；
 * - 帧文件：小端 Float32Array，长度 = width × height，**北到南行优先**（row 0 为 bbox 北界）；
 * - 帧 URL 由 manifest URL 推导：/gravity/demo/manifest.json?v=2 → /gravity/demo/frames/0000.f32?v=2。
 *
 * 本文件保持零业务依赖（不 import @/ 别名模块），既可在浏览器中使用，也可直接被 tsx 做纯函数测试。
 */

export type GravityColormap = 'RdBu' | 'Turbo' | 'Viridis'

export const GRAVITY_COLORMAPS: readonly GravityColormap[] = ['RdBu', 'Turbo', 'Viridis']

export type GravityBboxTuple = [number, number, number, number]

export const GRAVITY_WORLD_BBOX: GravityBboxTuple = [-180, -90, 180, 90]
export const GRAVITY_STATIC_LABEL = '静态场'
export const GRAVITY_UNIT_FALLBACK = '—'

export type GravityErrorCode =
  | 'MANIFEST'
  | 'MANIFEST_HTTP'
  | 'FRAME'
  | 'FRAME_HTTP'
  | 'FRAME_SIZE'
  | 'EMPTY'
  | 'CANVAS'
  | 'UNKNOWN'

export class GravityFieldError extends Error {
  readonly code: GravityErrorCode

  constructor(message: string, code: GravityErrorCode = 'UNKNOWN') {
    super(message)
    this.name = 'GravityFieldError'
    this.code = code
  }
}

export interface GravityGrid {
  width: number
  height: number
  bbox: GravityBboxTuple
}

export interface GravityEpoch {
  /** 历元序号（来自 manifest.index，缺省为数组下标）；用于文件缺省命名与测试钩子 */
  index: number
  /** 展示标签：优先 label/name，其次格式化后的 time/timestamp/epoch，最后兜底 */
  label: string
  /** 原始时间（字符串原样保留；数字时间戳经 UTC 格式化）；无则为 null */
  time: string | null
  /** 规范化后的帧文件路径（如 frames/0000.f32，或保留绝对 URL） */
  file: string
  /** 是否为缺省生成的占位历元（静态场 / 无 epochs 时） */
  synthetic?: boolean
}

export interface GravityTimeRange {
  start: string
  end: string
}

export interface GravityManifest {
  schemaVersion: string
  fieldType: string
  /** 物理量：优先 quantity，缺失时回退 fieldType */
  quantity: string
  /** 单位：缺失时为 '—' */
  unit: string
  timeVarying: boolean
  grid: GravityGrid
  /** 规范化后的 bbox：[west, south, east, north]（west<east、south<north） */
  bbox: GravityBboxTuple
  /** manifest 是否显式给出 bbox（false 表示使用世界默认 bbox） */
  bboxSource: 'manifest' | 'default'
  /** manifest 中显式值域（校验后），缺失或无效时为 null（由首帧计算） */
  valueRange: [number, number] | null
  minValue: number | null
  maxValue: number | null
  epochs: GravityEpoch[]
  /** 时间范围（多历元或 manifest 显式给出时）；单历元静态场为 null */
  timeRange: GravityTimeRange | null
  /** manifest 总标题（name/title） */
  name: string | null
  /** 传入的 manifest URL（若提供） */
  manifestUrl?: string
}

export type GravityColormapStops = ReadonlyArray<readonly [number, readonly [number, number, number]]>

const COLORMAP_STOPS: Record<GravityColormap, GravityColormapStops> = {
  // 发散色带：低值深蓝 → 中值近白 → 高值深红（负异常为蓝、正异常为红）
  RdBu: [
    [0, [33, 102, 172]],
    [0.125, [67, 147, 195]],
    [0.25, [103, 169, 207]],
    [0.375, [171, 207, 228]],
    [0.5, [247, 247, 247]],
    [0.625, [251, 195, 170]],
    [0.75, [239, 138, 98]],
    [0.875, [214, 96, 77]],
    [1, [178, 24, 43]],
  ],
  // Google Turbo：蓝 → 青 → 绿 → 黄 → 红
  Turbo: [
    [0, [48, 18, 59]],
    [0.071, [65, 69, 171]],
    [0.143, [70, 117, 237]],
    [0.214, [57, 162, 252]],
    [0.286, [27, 207, 212]],
    [0.357, [36, 236, 166]],
    [0.429, [97, 252, 108]],
    [0.5, [164, 252, 59]],
    [0.571, [209, 232, 52]],
    [0.643, [243, 198, 58]],
    [0.714, [254, 155, 45]],
    [0.786, [243, 99, 21]],
    [0.857, [217, 56, 6]],
    [0.929, [177, 25, 1]],
    [1, [122, 4, 3]],
  ],
  // Viridis：紫 → 蓝 → 绿 → 黄
  Viridis: [
    [0, [68, 1, 84]],
    [0.111, [72, 40, 120]],
    [0.222, [62, 73, 137]],
    [0.333, [49, 104, 142]],
    [0.444, [38, 130, 142]],
    [0.556, [31, 158, 137]],
    [0.667, [53, 183, 121]],
    [0.778, [110, 206, 88]],
    [0.889, [181, 222, 43]],
    [1, [253, 231, 37]],
  ],
}

export const GRAVITY_COLORMAP_LABELS: Record<GravityColormap, string> = {
  RdBu: 'RdBu 红蓝',
  Turbo: 'Turbo 彩虹',
  Viridis: 'Viridis 紫绿',
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  if (value <= 0) return 0
  if (value >= 1) return 1
  return value
}

function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(max, Math.max(min, value))
}

/** 宽容归一化色带名：大小写不敏感，未知值回退 RdBu。 */
export function normalizeGravityColormap(value: unknown): GravityColormap {
  const text = String(value ?? '').trim().toLowerCase()
  if (text === 'turbo') return 'Turbo'
  if (text === 'viridis') return 'Viridis'
  return 'RdBu'
}

/**
 * 256 级 LUT 等价的分段线性插值：返回 [r, g, b]（0–255 整数）。
 * t 会被夹紧到 [0, 1]；非有限 t 按 0 处理。端点严格等于色带端点色，中间平滑过渡。
 */
export function sampleColormap(name: GravityColormap | string, t: number): [number, number, number] {
  const colormap = normalizeGravityColormap(name)
  const stops = COLORMAP_STOPS[colormap]
  const x = clamp01(t)
  for (let i = 0; i < stops.length - 1; i += 1) {
    const [t0, rgb0] = stops[i]
    const [t1, rgb1] = stops[i + 1]
    if (x <= t1 || i === stops.length - 2) {
      const span = t1 - t0
      const local = span <= 0 ? 0 : clamp01((x - t0) / span)
      return [
        Math.round(rgb0[0] + (rgb1[0] - rgb0[0]) * local),
        Math.round(rgb0[1] + (rgb1[1] - rgb0[1]) * local),
        Math.round(rgb0[2] + (rgb1[2] - rgb0[2]) * local),
      ]
    }
  }
  const last = stops[stops.length - 1][1]
  return [last[0], last[1], last[2]]
}

/** 生成与当前色带一致的图例渐变 CSS（to right，共 17 个采样点，含 0% / 100%）。 */
export function buildGravityLegendGradient(name: GravityColormap | string): string {
  const colormap = normalizeGravityColormap(name)
  const stops: string[] = []
  const count = 16
  for (let i = 0; i <= count; i += 1) {
    const t = i / count
    const [r, g, b] = sampleColormap(colormap, t)
    stops.push(`rgb(${r}, ${g}, ${b}) ${Math.round(t * 10000) / 100}%`)
  }
  return `linear-gradient(to right, ${stops.join(', ')})`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function pickFirst(record: Record<string, unknown>, keys: readonly string[]): unknown {
  for (const key of keys) {
    const value = record[key]
    if (value !== undefined && value !== null && value !== '') return value
  }
  return undefined
}

function toFiniteNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

function toPositiveInt(value: unknown): number | null {
  const num = toFiniteNumber(value)
  if (num === null || !Number.isInteger(num) || num <= 0) return null
  return num
}

function toStringValue(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return ''
}

function parseBoolean(value: unknown): boolean | null {
  if (typeof value === 'boolean') return value
  if (typeof value === 'number') {
    if (value === 1) return true
    if (value === 0) return false
    return null
  }
  if (typeof value === 'string') {
    const text = value.trim().toLowerCase()
    if (['true', '1', 'yes', 'y', 'on', '是'].includes(text)) return true
    if (['false', '0', 'no', 'n', 'off', '否'].includes(text)) return false
  }
  return null
}

const ISO_LIKE_RE =
  /^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/

function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

function formatUtcDateTime(date: Date): string {
  const datePart = `${date.getUTCFullYear()}-${pad2(date.getUTCMonth() + 1)}-${pad2(date.getUTCDate())}`
  const timePart = `${pad2(date.getUTCHours())}:${pad2(date.getUTCMinutes())}`
  const seconds = date.getUTCSeconds()
  return seconds ? `${datePart} ${timePart}:${pad2(seconds)}` : `${datePart} ${timePart}`
}

/**
 * 把 epoch.time / timeRange 中的时间值格式化为可读文本（UTC）：
 * - 数字：按秒/毫秒时间戳解析；无效数字原样返回；
 * - ISO 日期/时间字符串：格式化为 YYYY-MM-DD HH:mm[:ss]（UTC）；
 * - 其它字符串：原样返回（如 "2020-01"）。
 */
export function formatGravityEpochTime(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return String(value)
    const ms = Math.abs(value) < 1e11 ? value * 1000 : value
    const date = new Date(ms)
    return Number.isNaN(date.getTime()) ? String(value) : formatUtcDateTime(date)
  }
  const text = String(value).trim()
  if (!text) return ''
  if (ISO_LIKE_RE.test(text)) {
    const withTime = text.includes('T') || text.includes(' ') ? text.replace(' ', 'T') : `${text}T00:00:00Z`
    const zoned = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(withTime) ? withTime : `${withTime}Z`
    const date = new Date(zoned)
    if (!Number.isNaN(date.getTime())) return formatUtcDateTime(date)
  }
  return text
}

function rawTimeToText(value: unknown): string | null {
  if (value === null || value === undefined) return null
  if (typeof value === 'number' && Number.isFinite(value)) return formatGravityEpochTime(value)
  const text = String(value).trim()
  return text || null
}

/** 解析 bbox：支持 [w,s,e,n]、{west,south,east,north} 及常见别名；自动纠正反序，退化值返回 null。 */
export function normalizeGravityBbox(value: unknown): GravityBboxTuple | null {
  let west: number | null = null
  let south: number | null = null
  let east: number | null = null
  let north: number | null = null
  if (Array.isArray(value)) {
    if (value.length < 4) return null
    west = toFiniteNumber(value[0])
    south = toFiniteNumber(value[1])
    east = toFiniteNumber(value[2])
    north = toFiniteNumber(value[3])
  } else if (isRecord(value)) {
    west = toFiniteNumber(pickFirst(value, ['west', 'westLon', 'west_lon', 'minLon', 'min_lon', 'xmin', 'left', 'lonMin', 'lon_min']))
    south = toFiniteNumber(pickFirst(value, ['south', 'minLat', 'min_lat', 'ymin', 'bottom', 'latMin', 'lat_min']))
    east = toFiniteNumber(pickFirst(value, ['east', 'eastLon', 'east_lon', 'maxLon', 'max_lon', 'xmax', 'right', 'lonMax', 'lon_max']))
    north = toFiniteNumber(pickFirst(value, ['north', 'maxLat', 'max_lat', 'ymax', 'top', 'latMax', 'lat_max']))
  }
  if (west === null || south === null || east === null || north === null) return null
  if (![west, south, east, north].every((n) => Number.isFinite(n))) return null
  const minLon = Math.min(west, east)
  const maxLon = Math.max(west, east)
  const minLat = Math.min(south, north)
  const maxLat = Math.max(south, north)
  if (maxLon <= minLon || maxLat <= minLat) return null
  return [minLon, minLat, maxLon, maxLat]
}

function normalizeRangeValue(minRaw: unknown, maxRaw: unknown): [number, number] | null {
  let min = toFiniteNumber(minRaw)
  let max = toFiniteNumber(maxRaw)
  if (min === null || max === null) return null
  if (min > max) [min, max] = [max, min]
  if (min === max) return null
  return [min, max]
}

/** 从 manifest 原始字段中提取 valueRange（[min,max] / {min,max} / minValue,maxValue 等）。 */
function extractValueRange(raw: Record<string, unknown>): [number, number] | null {
  const candidates = [raw.valueRange, raw.value_range, raw.range, raw.rangeValue]
  for (const candidate of candidates) {
    if (Array.isArray(candidate) && candidate.length >= 2) {
      const range = normalizeRangeValue(candidate[0], candidate[1])
      if (range) return range
    } else if (isRecord(candidate)) {
      const range = normalizeRangeValue(
        pickFirst(candidate, ['min', 'minimum', 'lower', 'from', 'minValue', 'min_value']),
        pickFirst(candidate, ['max', 'maximum', 'upper', 'to', 'maxValue', 'max_value']),
      )
      if (range) return range
    }
  }
  const topMin = pickFirst(raw, ['minValue', 'min_value', 'valueMin', 'value_min'])
  const topMax = pickFirst(raw, ['maxValue', 'max_value', 'valueMax', 'value_max'])
  if (topMin !== undefined || topMax !== undefined) {
    return normalizeRangeValue(topMin, topMax)
  }
  return null
}

function normalizeTimeRangeValue(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'number' && Number.isFinite(value)) return formatGravityEpochTime(value)
  return String(value).trim()
}

function extractTimeRange(raw: Record<string, unknown>, epochs: GravityEpoch[]): GravityTimeRange | null {
  const explicit = raw.timeRange ?? raw.time_range ?? raw.time_range_utc
  let start = ''
  let end = ''
  if (Array.isArray(explicit) && explicit.length >= 2) {
    start = normalizeTimeRangeValue(explicit[0])
    end = normalizeTimeRangeValue(explicit[1])
  } else if (isRecord(explicit)) {
    start = normalizeTimeRangeValue(pickFirst(explicit, ['start', 'from', 'begin', 'beginTime', 'begin_time', 'min']))
    end = normalizeTimeRangeValue(pickFirst(explicit, ['end', 'to', 'finish', 'endTime', 'end_time', 'max']))
  } else {
    const rawStart = pickFirst(raw, ['startTime', 'start_time', 'timeStart', 'time_start'])
    const rawEnd = pickFirst(raw, ['endTime', 'end_time', 'timeEnd', 'time_end'])
    start = normalizeTimeRangeValue(rawStart)
    end = normalizeTimeRangeValue(rawEnd)
  }
  if (start || end) return { start: start || end, end: end || start }
  if (epochs.length > 1) {
    const first = epochs[0]
    const last = epochs[epochs.length - 1]
    const firstLabel = first.label || formatGravityEpochTime(first.time) || `历元 ${first.index}`
    const lastLabel = last.label || formatGravityEpochTime(last.time) || `历元 ${last.index}`
    return { start: firstLabel, end: lastLabel }
  }
  return null
}

/**
 * 规范化帧文件路径：
 * - 绝对 URL 原样保留；
 * - "0000.f32" → "frames/0000.f32"；
 * - "./frames/0000.f32" → "frames/0000.f32"；
 * - 根相对 "/gravity/..." 保留；
 * - 其它相对路径（如 frames/0000.f32、data/0000.f32）规范化斜杠后保留。
 */
export function normalizeGravityFrameFile(file: string, index: number): string {
  let text = String(file ?? '').trim().replace(/\\/g, '/')
  if (!text) return defaultGravityFrameFile(index)
  if (/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(text) || /^(?:data|blob):/i.test(text)) return text
  // 保留 file 自带查询串/哈希，只整理路径部分
  let suffix = ''
  const hashIdx = text.indexOf('#')
  if (hashIdx >= 0) {
    suffix = text.slice(hashIdx) + suffix
    text = text.slice(0, hashIdx)
  }
  const queryIdx = text.indexOf('?')
  if (queryIdx >= 0) {
    suffix = text.slice(queryIdx) + suffix
    text = text.slice(0, queryIdx)
  }
  text = text.replace(/^\.\//, '').replace(/\/{2,}/g, '/')
  let normalized: string
  if (text.startsWith('/')) {
    normalized = text
  } else if (!text.includes('/')) {
    normalized = `frames/${text}`
  } else {
    normalized = text
  }
  return normalized + suffix
}

export function defaultGravityFrameFile(index: number): string {
  const safeIndex = Number.isFinite(index) && index >= 0 ? Math.floor(index) : 0
  return `frames/${String(safeIndex).padStart(4, '0')}.f32`
}

function looksLikeFrameFile(text: string): boolean {
  return /\.f32(?:[?#]|$)/i.test(text.trim())
}

function normalizeEpochEntry(entry: unknown, fallbackIndex: number): GravityEpoch {
  if (isRecord(entry)) {
    const rawIndex = toPositiveInt(entry.index) ?? toFiniteNumber(entry.index)
    const index =
      rawIndex !== null && Number.isInteger(rawIndex) && rawIndex >= 0 ? rawIndex : fallbackIndex
    const rawFileCandidates = [
      entry.file,
      entry.frame,
      entry.frameFile,
      entry.frame_file,
      entry.path,
      entry.src,
      entry.url,
    ]
    const rawFile = rawFileCandidates.find((item) => typeof item === 'string' && item.trim())
    const file =
      typeof rawFile === 'string'
        ? normalizeGravityFrameFile(rawFile, index)
        : defaultGravityFrameFile(index)
    // time / timestamp / datetime 视为时间；epoch 可能是数值序号，仅在字符串时作为时间参与格式化
    const rawTimePrimary = pickFirst(entry, ['time', 'timestamp', 'datetime', 'date'])
    const rawEpochField = entry.epoch
    const timeSource =
      rawTimePrimary !== undefined
        ? rawTimePrimary
        : typeof rawEpochField === 'string'
          ? rawEpochField
          : undefined
    const time = rawTimeToText(timeSource)
    const rawLabel = entry.label ?? entry.name ?? entry.title ?? entry.displayName
    let label = ''
    if (typeof rawLabel === 'string' || typeof rawLabel === 'number') {
      label = String(rawLabel).trim()
    }
    if (!label && rawTimePrimary !== undefined && rawTimePrimary !== null) {
      label = formatGravityEpochTime(rawTimePrimary)
    }
    if (!label && rawEpochField !== undefined && rawEpochField !== null) {
      // 对象里可能只有 epoch 字段表示 label/序号；再兜底为数组下标
      if (typeof rawEpochField === 'string' || typeof rawEpochField === 'number') {
        label = String(rawEpochField).trim()
      }
    }
    if (!label) label = `历元 ${index + 1}`
    return { index, label, time, file }
  }
  if (typeof entry === 'string') {
    const text = entry.trim()
    if (looksLikeFrameFile(text)) {
      const file = normalizeGravityFrameFile(text, fallbackIndex)
      const base = text.split(/[\\/]/).pop()?.replace(/\.f32.*$/i, '') || `历元 ${fallbackIndex + 1}`
      return { index: fallbackIndex, label: base, time: null, file }
    }
    return {
      index: fallbackIndex,
      label: text || `历元 ${fallbackIndex + 1}`,
      time: ISO_LIKE_RE.test(text) ? text : null,
      file: defaultGravityFrameFile(fallbackIndex),
    }
  }
  if (typeof entry === 'number' && Number.isFinite(entry)) {
    return {
      index: fallbackIndex,
      label: String(entry),
      time: null,
      file: defaultGravityFrameFile(fallbackIndex),
    }
  }
  return {
    index: fallbackIndex,
    label: `历元 ${fallbackIndex + 1}`,
    time: null,
    file: defaultGravityFrameFile(fallbackIndex),
  }
}

function resolveStaticFrameFile(raw: Record<string, unknown>, grid: Record<string, unknown>): string | null {
  const candidate =
    pickFirst(raw, ['frame', 'frameFile', 'frame_file', 'staticFrame', 'static_frame', 'file']) ??
    pickFirst(grid, ['frame', 'frameFile', 'frame_file'])
  if (typeof candidate === 'string' && candidate.trim()) {
    return normalizeGravityFrameFile(candidate, 0)
  }
  return null
}

function resolveRawGrid(raw: Record<string, unknown>): Record<string, unknown> {
  return isRecord(raw.grid) ? raw.grid : raw
}

function resolveGridDims(grid: Record<string, unknown>, raw: Record<string, unknown>): { width: number; height: number } {
  const width =
    toPositiveInt(pickFirst(grid, ['width', 'cols', 'nx', 'columns', 'ncols', 'nCols', 'n_columns'])) ??
    toPositiveInt(pickFirst(raw, ['width', 'cols', 'nx', 'columns', 'ncols', 'nCols']))
  const height =
    toPositiveInt(pickFirst(grid, ['height', 'rows', 'ny', 'nrows', 'nRows', 'n_rows'])) ??
    toPositiveInt(pickFirst(raw, ['height', 'rows', 'ny', 'nrows', 'nRows']))
  return { width: width ?? 0, height: height ?? 0 }
}

export interface ParseGravityManifestOptions {
  manifestUrl?: string
}

/**
 * 宽容归一化解析 manifest.json。所有可能的字段别名/缺省都在此收口；
 * 网格尺寸缺失或非法时抛出 GravityFieldError（code=MANIFEST）。
 */
export function parseGravityManifest(
  raw: unknown,
  options: ParseGravityManifestOptions = {},
): GravityManifest {
  if (!isRecord(raw)) {
    throw new GravityFieldError('manifest.json 内容格式无效：顶层应为 JSON 对象', 'MANIFEST')
  }
  const gridRaw = resolveRawGrid(raw)
  const { width, height } = resolveGridDims(gridRaw, raw)
  if (!width || !height) {
    throw new GravityFieldError(
      'manifest.json 缺少有效的网格尺寸（需提供 grid.width/height、cols/rows、nx/ny 或 columns/rows）',
      'MANIFEST',
    )
  }

  const rawBbox =
    pickFirst(gridRaw, ['bbox', 'bounds', 'extent', 'box']) ??
    pickFirst(raw, ['bbox', 'bounds', 'extent', 'box'])
  const parsedBbox = normalizeGravityBbox(rawBbox)
  const bbox = parsedBbox ?? [...GRAVITY_WORLD_BBOX] as GravityBboxTuple

  // epochs：支持 epochs 数组（元素可为字符串/数字/对象），也兼容 frames 数组与数字 epochs 计数
  let rawEpochs: unknown[] | null = null
  if (Array.isArray(raw.epochs)) rawEpochs = raw.epochs
  else if (Array.isArray(raw.frames)) rawEpochs = raw.frames
  else if (Array.isArray(raw.timeSteps)) rawEpochs = raw.timeSteps
  else if (Array.isArray(raw.time_steps)) rawEpochs = raw.time_steps
  else if (typeof raw.epochs === 'number' && Number.isInteger(raw.epochs) && raw.epochs > 0) {
    rawEpochs = Array.from({ length: raw.epochs }, (_, i) => i)
  }

  let epochs: GravityEpoch[]
  if (rawEpochs && rawEpochs.length > 0) {
    epochs = rawEpochs.map((entry, i) => normalizeEpochEntry(entry, i))
  } else {
    const staticFile = resolveStaticFrameFile(raw, gridRaw)
    epochs = [
      {
        index: 0,
        label: GRAVITY_STATIC_LABEL,
        time: null,
        file: staticFile ?? defaultGravityFrameFile(0),
        synthetic: true,
      },
    ]
  }

  const explicitTimeVarying = parseBoolean(
    pickFirst(raw, ['timeVarying', 'time_varying', 'temporal', 'isTimeVarying', 'is_time_varying']),
  )
  const timeVarying = explicitTimeVarying ?? epochs.length > 1

  const valueRange = extractValueRange(raw)

  const rawFieldType = pickFirst(raw, ['fieldType', 'field_type', 'type'])
  const fieldType = toStringValue(rawFieldType) || 'gravity'
  let quantityRaw: unknown = pickFirst(raw, ['quantity', 'fieldName', 'field_name', 'quantityName', 'quantity_name'])
  let unitRaw: unknown = pickFirst(raw, ['unit', 'units', 'unitLabel', 'unit_label'])
  if (isRecord(quantityRaw)) {
    if (unitRaw === undefined) unitRaw = quantityRaw.unit ?? quantityRaw.units
    quantityRaw = pickFirst(quantityRaw, ['name', 'label', 'value', 'text'])
  }
  if (isRecord(unitRaw)) {
    unitRaw = pickFirst(unitRaw, ['symbol', 'name', 'label', 'value'])
  }
  const quantity = toStringValue(quantityRaw) || fieldType
  const unit = toStringValue(unitRaw) || GRAVITY_UNIT_FALLBACK

  const schemaVersion =
    toStringValue(pickFirst(raw, ['schemaVersion', 'schema_version', 'version'])) || '1.0'
  const name = toStringValue(pickFirst(raw, ['name', 'title'])) || null
  const timeRange = extractTimeRange(raw, epochs)

  const manifest: GravityManifest = {
    schemaVersion,
    fieldType,
    quantity,
    unit,
    timeVarying,
    grid: { width, height, bbox },
    bbox,
    bboxSource: parsedBbox ? 'manifest' : 'default',
    valueRange,
    minValue: valueRange ? valueRange[0] : null,
    maxValue: valueRange ? valueRange[1] : null,
    epochs,
    timeRange,
    name,
  }
  if (options.manifestUrl) manifest.manifestUrl = options.manifestUrl
  return manifest
}

/**
 * 构造 manifest URL：
 * - serviceUrl 为空：使用 /gravity/{slug}/manifest.json?v={styleVersion}；
 * - serviceUrl 自带 ?v=（或其它 v 参数）：保留原值；
 * - serviceUrl 缺少 v：追加 v={styleVersion}（styleVersion 无效时取 1）。
 */
export function buildGravityManifestUrl(
  serviceUrl?: string | null,
  styleVersion?: number | null,
  slug?: string | null,
): string {
  const numericVersion = Number(styleVersion)
  const version = Number.isFinite(numericVersion) && numericVersion > 0 ? numericVersion : 1
  let raw = String(serviceUrl ?? '').trim()
  if (!raw) {
    const safeSlug = String(slug ?? '').trim() || 'demo'
    return `/gravity/${encodeURIComponent(safeSlug)}/manifest.json?v=${version}`
  }
  // serviceUrl 指向目录或服务根时，补齐 manifest.json
  const hashIdx = raw.indexOf('#')
  const hash = hashIdx >= 0 ? raw.slice(hashIdx) : ''
  let withoutHash = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw
  if (!/manifest\.json(?:[?#]|$)/i.test(withoutHash)) {
    const qIdx = withoutHash.indexOf('?')
    let path = qIdx >= 0 ? withoutHash.slice(0, qIdx) : withoutHash
    const query = qIdx >= 0 ? withoutHash.slice(qIdx) : ''
    if (path.endsWith('/')) path += 'manifest.json'
    else if (!/\.json$/i.test(path)) path += '/manifest.json'
    withoutHash = path + query
  }
  const qIdx = withoutHash.indexOf('?')
  const path = qIdx >= 0 ? withoutHash.slice(0, qIdx) : withoutHash
  const query = qIdx >= 0 ? withoutHash.slice(qIdx + 1) : ''
  const params = query.split('&').filter(Boolean)
  const hasV = params.some((part) => {
    const key = part.split('=')[0]
    try {
      return decodeURIComponent(key) === 'v'
    } catch {
      return key === 'v'
    }
  })
  if (!hasV) params.push(`v=${version}`)
  return `${path}${params.length ? `?${params.join('&')}` : ''}${hash}`
}

function normalizeUrlPath(path: string): string {
  const absolute = path.startsWith('/')
  const parts = path.split('/')
  const out: string[] = []
  for (const part of parts) {
    if (!part || part === '.') continue
    if (part === '..') {
      if (out.length > 0 && out[out.length - 1] !== '..') out.pop()
      else if (!absolute) out.push('..')
      continue
    }
    out.push(part)
  }
  const joined = out.join('/')
  if (absolute) return `/${joined}`
  return joined
}

function mergeQueryStrings(manifestQuery: string, frameQuery: string): string {
  const frameParts = frameQuery ? frameQuery.split('&').filter(Boolean) : []
  const frameKeys = new Set(frameParts.map((part) => part.split('=')[0]))
  const manifestParts = manifestQuery
    ? manifestQuery.split('&').filter((part) => part && !frameKeys.has(part.split('=')[0]))
    : []
  return [...manifestParts, ...frameParts].join('&')
}

/**
 * 由 manifest URL 与（规范化后的）帧文件路径推导帧 URL：
 * - 保留 manifest 的查询串（如 ?v=2 / ?v=2&token=x）；帧自带查询串优先生效并避免重复 key；
 * - 支持相对 manifest、根相对 manifest、绝对 manifest 与绝对帧 URL；
 * - "/manifest.json"（无目录）→ "/frames/0000.f32"；"gravity/demo/manifest.json" → "gravity/demo/frames/0000.f32"。
 */
export function resolveFrameUrl(manifestUrl: string, frameFile: string): string {
  const manifest = String(manifestUrl ?? '').trim()
  let file = String(frameFile ?? '').trim().replace(/\\/g, '/')
  if (!file) return ''
  if (/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(file) || /^(?:data|blob):/i.test(file)) return file

  let fileHash = ''
  const fHashIdx = file.indexOf('#')
  if (fHashIdx >= 0) {
    fileHash = file.slice(fHashIdx)
    file = file.slice(0, fHashIdx)
  }
  let fileQuery = ''
  const fQueryIdx = file.indexOf('?')
  if (fQueryIdx >= 0) {
    fileQuery = file.slice(fQueryIdx + 1)
    file = file.slice(0, fQueryIdx)
  }

  let manifestBase = manifest
  let manifestHash = ''
  const mHashIdx = manifestBase.indexOf('#')
  if (mHashIdx >= 0) {
    manifestHash = manifestBase.slice(mHashIdx).slice(1)
    manifestBase = manifestBase.slice(0, mHashIdx)
  }
  let manifestQuery = ''
  const mQueryIdx = manifestBase.indexOf('?')
  if (mQueryIdx >= 0) {
    manifestQuery = manifestBase.slice(mQueryIdx + 1)
    manifestBase = manifestBase.slice(0, mQueryIdx)
  }

  let resolved: string
  const schemeMatch = /^([a-z][a-z0-9+.-]*:)\/\/([^/]*)(\/.*)?$/i.exec(manifestBase)
  if (schemeMatch) {
    const scheme = schemeMatch[1]
    const authority = schemeMatch[2]
    const pathname = schemeMatch[3] || '/'
    if (file.startsWith('/')) {
      resolved = `${scheme}//${authority}${normalizeUrlPath(file)}`
    } else {
      const dir = pathname.replace(/[^/]*$/, '') || '/'
      resolved = `${scheme}//${authority}${normalizeUrlPath(dir + file)}`
    }
  } else if (manifestBase.startsWith('//')) {
    const rest = manifestBase.slice(2)
    const slashIdx = rest.indexOf('/')
    const authority = slashIdx >= 0 ? rest.slice(0, slashIdx) : rest
    const pathname = slashIdx >= 0 ? rest.slice(slashIdx) : '/'
    if (file.startsWith('/')) {
      resolved = `//${authority}${normalizeUrlPath(file)}`
    } else {
      const dir = pathname.replace(/[^/]*$/, '') || '/'
      resolved = `//${authority}${normalizeUrlPath(dir + file)}`
    }
  } else if (file.startsWith('/')) {
    resolved = normalizeUrlPath(file)
  } else if (manifestBase.startsWith('/')) {
    const dir = manifestBase.replace(/[^/]*$/, '')
    resolved = normalizeUrlPath(dir + file)
  } else {
    const dir = manifestBase.includes('/') ? manifestBase.replace(/[^/]*$/, '') : ''
    resolved = normalizeUrlPath(dir + file)
  }

  const query = mergeQueryStrings(manifestQuery, fileQuery)
  const hashValue = fileHash ? fileHash.slice(1) : manifestHash
  return `${resolved}${query ? `?${query}` : ''}${hashValue ? `#${hashValue}` : ''}`
}

/**
 * 解析小端 Float32 帧数据。
 * @param input ArrayBuffer 或任意 ArrayBufferView（支持带 byteOffset 的视图）
 * @param widthOrGrid 宽度，或 {width,height} 网格
 * @param height 高度（widthOrGrid 为数字时必填）
 * @throws GravityFieldError code=FRAME_SIZE 当字节长度 !== width*height*4
 */
export function parseGravityFrame(
  input: ArrayBuffer | ArrayBufferView,
  widthOrGrid: number | { width: number; height: number },
  height?: number,
): Float32Array {
  let width: number
  let rows: number | undefined
  if (typeof widthOrGrid === 'object' && widthOrGrid !== null) {
    width = Number(widthOrGrid.width)
    rows = Number(widthOrGrid.height)
  } else {
    width = Number(widthOrGrid)
    rows = height
  }
  if (!Number.isInteger(width) || width <= 0 || rows === undefined || !Number.isInteger(rows) || rows <= 0) {
    throw new GravityFieldError('帧解析失败：网格尺寸无效（需为正整数 width × height）', 'FRAME_SIZE')
  }
  let view: DataView
  if (input instanceof ArrayBuffer) {
    view = new DataView(input)
  } else if (ArrayBuffer.isView(input)) {
    view = new DataView(input.buffer, input.byteOffset, input.byteLength)
  } else {
    throw new GravityFieldError('帧解析失败：输入不是二进制缓冲区', 'FRAME')
  }
  const count = width * rows
  const expectedBytes = count * 4
  if (view.byteLength !== expectedBytes) {
    throw new GravityFieldError(
      `帧数据长度不匹配：期望 ${expectedBytes} 字节（${width}×${rows} × 4），实际 ${view.byteLength} 字节`,
      'FRAME_SIZE',
    )
  }
  const values = new Float32Array(count)
  for (let i = 0; i < count; i += 1) {
    const value = view.getFloat32(i * 4, true)
    // 非有限值统一归为 NaN，后续按无数据处理（透明 / 不着色）
    values[i] = Number.isFinite(value) ? value : Number.NaN
  }
  return values
}

export interface GravityGridLike {
  width: number
  height: number
  bbox?: GravityBboxTuple | number[] | null
}

function gridBbox(grid: GravityGridLike): GravityBboxTuple {
  return normalizeGravityBbox(grid.bbox) ?? [...GRAVITY_WORLD_BBOX] as GravityBboxTuple
}

/**
 * 按经纬度在重力网格上做双线性采样（像素中心约定，与栅格贴图一致）：
 * - u = (lon - west) / (east - west)，v = (north - lat) / (north - south)；
 * - 网格坐标 gx = u * width - 0.5、gy = v * height - 0.5，格子中心恰好取到该格值；
 * - bbox 外/非法坐标/非有限值 → null；周边存在 NaN 时按有限角点权重重归一化。
 */
export function sampleGravityValue(
  frame: ArrayLike<number>,
  grid: GravityGridLike,
  lon: number,
  lat: number,
): number | null {
  if (!grid || !Number.isFinite(grid.width) || !Number.isFinite(grid.height)) return null
  const width = Math.floor(grid.width)
  const height = Math.floor(grid.height)
  if (width <= 0 || height <= 0) return null
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null
  if (!frame || frame.length < width * height) return null
  const [west, south, east, north] = gridBbox(grid)
  if (lon < west || lon > east || lat < south || lat > north) return null
  const u = (lon - west) / (east - west)
  const v = (north - lat) / (north - south)
  const fx = clamp01(u) * width - 0.5
  const fy = clamp01(v) * height - 0.5
  const x0 = Math.floor(fx)
  const y0 = Math.floor(fy)
  const tx = fx - x0
  const ty = fy - y0
  const ix0 = Math.min(width - 1, Math.max(0, x0))
  const ix1 = Math.min(width - 1, Math.max(0, x0 + 1))
  const iy0 = Math.min(height - 1, Math.max(0, y0))
  const iy1 = Math.min(height - 1, Math.max(0, y0 + 1))
  const corners: Array<[number, number, number]> = [
    [ix0, iy0, (1 - tx) * (1 - ty)],
    [ix1, iy0, tx * (1 - ty)],
    [ix0, iy1, (1 - tx) * ty],
    [ix1, iy1, tx * ty],
  ]
  let weighted = 0
  let weightSum = 0
  for (const [col, row, weight] of corners) {
    if (weight <= 0) continue
    const value = frame[row * width + col]
    if (typeof value !== 'number' || !Number.isFinite(value)) continue
    weighted += value * weight
    weightSum += weight
  }
  if (weightSum <= 1e-12) return null
  return weighted / weightSum
}

/** 计算一帧中有限值的最小/最大值；全为 NaN/Infinity 时返回 null。常量帧返回 [v, v]。 */
export function computeGravityFrameRange(frame: ArrayLike<number>): [number, number] | null {
  if (!frame || frame.length === 0) return null
  let min = Number.POSITIVE_INFINITY
  let max = Number.NEGATIVE_INFINITY
  for (let i = 0; i < frame.length; i += 1) {
    const value = frame[i]
    if (typeof value !== 'number' || !Number.isFinite(value)) continue
    if (value < min) min = value
    if (value > max) max = value
  }
  if (!Number.isFinite(min) || !Number.isFinite(max) || min > max) return null
  return [min, max]
}

/** 校验值域（用于 UI 输入）：仅当两端有限且严格 min<max 时返回 [min,max]，否则 null（不自动交换）。 */
export function normalizeGravityRange(range: unknown): [number, number] | null {
  if (!Array.isArray(range) || range.length < 2) return null
  const min = toFiniteNumber(range[0])
  const max = toFiniteNumber(range[1])
  if (min === null || max === null || min >= max) return null
  return [min, max]
}

/**
 * 解析实际生效值域：优先使用合法的 preferred；否则用帧 min/max。
 * 常量帧（min === max）会扩展 ±max(0.5, |v|*1%) 以避免除零；空帧返回 null。
 */
export function resolveGravityRange(
  frame: ArrayLike<number>,
  preferred?: [number, number] | null,
): [number, number] | null {
  const explicit = normalizeGravityRange(preferred)
  if (explicit) return explicit
  const computed = computeGravityFrameRange(frame)
  if (!computed) return null
  if (computed[0] === computed[1]) {
    const pad = Math.max(0.5, Math.abs(computed[0]) * 0.01)
    return [computed[0] - pad, computed[1] + pad]
  }
  return computed
}

/** 合理小数位格式化（去掉无意义尾零）：用于点查、图例与面板展示。 */
export function formatGravityValue(value: number, digits?: number): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  let decimals = digits
  if (decimals === undefined) {
    const abs = Math.abs(value)
    if (abs === 0) decimals = 0
    else if (abs >= 1000) decimals = 1
    else if (abs >= 100) decimals = 2
    else if (abs >= 1) decimals = 4
    else decimals = Math.min(7, 4 + Math.max(0, Math.ceil(-Math.log10(abs))))
  }
  const fixed = value.toFixed(Math.max(0, Math.min(10, decimals)))
  if (decimals > 0) {
    const trimmed = fixed.replace(/\.?0+$/, '')
    return trimmed === '' || trimmed === '-' ? '0' : trimmed
  }
  return fixed
}

export interface GravityRasterOptions {
  colormap: GravityColormap | string
  /** 用户拉伸值域；缺省/非法时按帧 min/max 计算 */
  range?: [number, number] | null
  /** 可选：把透明度烘焙进 alpha（默认 1；Cesium 2D 材质由材质 alpha 控制，不依赖此项） */
  opacity?: number
  /** 超大网格时限制输出画布最长边（默认 2048；小网格不缩放） */
  maxDimension?: number
}

export interface GravityRaster {
  width: number
  height: number
  /** RGBA，行优先；row 0 为北（bbox 北界在画布顶部） */
  data: Uint8ClampedArray
  sourceWidth: number
  sourceHeight: number
  range: [number, number]
  downsampled: boolean
}

/**
 * 纯函数版栅格生成：返回 RGBA 像素（校验像素颜色/方向无需 DOM）。
 * 有限值 → 色带颜色、alpha=255*opacity；NaN/Infinity → 透明（alpha=0）。
 */
export function buildGravityRaster(
  frame: ArrayLike<number>,
  width: number,
  height: number,
  options: GravityRasterOptions,
): GravityRaster {
  if (!Number.isInteger(width) || width <= 0 || !Number.isInteger(height) || height <= 0) {
    throw new GravityFieldError('生成重力场图像失败：网格尺寸无效', 'FRAME_SIZE')
  }
  if (!frame || frame.length < width * height) {
    throw new GravityFieldError(
      `生成重力场图像失败：帧数据长度不足（期望 ${width * height} 个值，实际 ${frame ? frame.length : 0} 个）`,
      'FRAME_SIZE',
    )
  }
  const colormap = normalizeGravityColormap(options.colormap)
  const range = resolveGravityRange(frame, options.range)
  const activeRange: [number, number] = range ?? [0, 1]
  const alpha = Math.round(clamp01(options.opacity ?? 1) * 255)

  const maxDim = Math.max(1, Math.floor(options.maxDimension ?? 2048))
  let outW = width
  let outH = height
  if (Math.max(width, height) > maxDim) {
    const scale = maxDim / Math.max(width, height)
    outW = Math.max(1, Math.floor(width * scale))
    outH = Math.max(1, Math.floor(height * scale))
  }
  const downsampled = outW !== width || outH !== height
  const data = new Uint8ClampedArray(outW * outH * 4)
  const span = activeRange[1] - activeRange[0]
  for (let y = 0; y < outH; y += 1) {
    const sourceY = downsampled ? Math.min(height - 1, Math.floor(((y + 0.5) * height) / outH)) : y
    for (let x = 0; x < outW; x += 1) {
      const sourceX = downsampled ? Math.min(width - 1, Math.floor(((x + 0.5) * width) / outW)) : x
      const value = frame[sourceY * width + sourceX]
      const offset = (y * outW + x) * 4
      if (typeof value !== 'number' || !Number.isFinite(value)) {
        // 透明像素：RGB 置 0，避免线性过滤时把黑边带入
        data[offset] = 0
        data[offset + 1] = 0
        data[offset + 2] = 0
        data[offset + 3] = 0
        continue
      }
      const t = range ? clamp01((value - activeRange[0]) / span) : 0.5
      const [r, g, b] = sampleColormap(colormap, t)
      data[offset] = r
      data[offset + 1] = g
      data[offset + 2] = b
      data[offset + 3] = alpha
    }
  }
  return {
    width: outW,
    height: outH,
    data,
    sourceWidth: width,
    sourceHeight: height,
    range: activeRange,
    downsampled,
  }
}

/**
 * 用 Float32 帧生成 Canvas（row 0 在顶部 = 北；透明背景；方向与 Cesium 矩形贴图一致）。
 * 需 DOM 环境；Node 纯逻辑测试请使用 buildGravityRaster 或在浏览器 evaluate 中调用本函数。
 */
export function buildGravityCanvas(
  frame: ArrayLike<number>,
  width: number,
  height: number,
  options: GravityRasterOptions,
): HTMLCanvasElement {
  const raster = buildGravityRaster(frame, width, height, options)
  if (typeof document === 'undefined') {
    throw new GravityFieldError('当前环境不支持 Canvas，无法生成重力场图像', 'CANVAS')
  }
  const canvas = document.createElement('canvas')
  canvas.width = raster.width
  canvas.height = raster.height
  const context = canvas.getContext('2d')
  if (!context) {
    throw new GravityFieldError('无法获取 Canvas 2D 上下文', 'CANVAS')
  }
  const imageData = context.createImageData(raster.width, raster.height)
  imageData.data.set(raster.data)
  context.putImageData(imageData, 0, 0)
  return canvas
}

export interface GravityReliefOptions {
  colormap: GravityColormap | string
  range?: [number, number] | null
  /** 3D 单元上限，默认 1500；超出时按块平均降采样 */
  maxCells?: number
}

export interface GravityReliefCell {
  row: number
  col: number
  west: number
  south: number
  east: number
  north: number
  /** 单元平均值（块平均后的值） */
  value: number
  /** 按当前值域归一化到 [0,1] */
  normalized: number
  rgb: [number, number, number]
}

export interface GravityReliefBuild {
  cells: GravityReliefCell[]
  /** 原始网格尺寸 */
  sourceWidth: number
  sourceHeight: number
  /** 实际参与 3D 生成的网格尺寸（可能降采样） */
  sampleWidth: number
  sampleHeight: number
  downsampled: boolean
  range: [number, number] | null
}

function clampReliefMaxCells(value: unknown): number {
  const num = Number(value)
  if (!Number.isFinite(num)) return 1500
  return Math.max(1, Math.min(20000, Math.floor(num)))
}

/**
 * 生成 3D 起伏单元（纯函数）：
 * - 原始单元数 ≤ maxCells 时直通；否则按长宽比降采样并做块平均（≤ maxCells）；
 * - 非有限值 → 不生成单元（全 NaN 块跳过）；颜色与 2D 共用 sampleColormap；
 * - 返回的 bbox 精确覆盖原始 bbox（北到南行优先）。
 */
export function buildGravityReliefCells(
  frame: ArrayLike<number>,
  grid: GravityGridLike,
  options: GravityReliefOptions,
): GravityReliefBuild {
  const sourceWidth = Math.max(0, Math.floor(Number(grid?.width) || 0))
  const sourceHeight = Math.max(0, Math.floor(Number(grid?.height) || 0))
  const invalid: GravityReliefBuild = {
    cells: [],
    sourceWidth,
    sourceHeight,
    sampleWidth: 0,
    sampleHeight: 0,
    downsampled: false,
    range: null,
  }
  if (sourceWidth <= 0 || sourceHeight <= 0) return invalid
  if (!frame || frame.length < sourceWidth * sourceHeight) return invalid
  const range = resolveGravityRange(frame, options.range)
  if (!range) return { ...invalid, range: null }
  const colormap = normalizeGravityColormap(options.colormap)
  const [west, south, east, north] = gridBbox(grid)
  const lngSpan = east - west
  const latSpan = north - south
  const maxCells = clampReliefMaxCells(options.maxCells)
  const total = sourceWidth * sourceHeight
  let sampleWidth = sourceWidth
  let sampleHeight = sourceHeight
  let downsampled = false
  if (total > maxCells) {
    downsampled = true
    const scale = Math.sqrt(maxCells / total)
    sampleWidth = Math.max(1, Math.floor(sourceWidth * scale))
    sampleHeight = Math.max(1, Math.floor(sourceHeight * scale))
    while (sampleWidth * sampleHeight > maxCells) {
      if (sampleWidth >= sampleHeight && sampleWidth > 1) sampleWidth -= 1
      else if (sampleHeight > 1) sampleHeight -= 1
      else break
    }
  }
  const span = range[1] - range[0]
  const cells: GravityReliefCell[] = []
  for (let row = 0; row < sampleHeight; row += 1) {
    const sy0 = downsampled ? Math.floor((row * sourceHeight) / sampleHeight) : row
    const sy1 = downsampled ? Math.max(sy0 + 1, Math.floor(((row + 1) * sourceHeight) / sampleHeight)) : row + 1
    const cellNorth = north - (row / sampleHeight) * latSpan
    const cellSouth = north - ((row + 1) / sampleHeight) * latSpan
    for (let col = 0; col < sampleWidth; col += 1) {
      const sx0 = downsampled ? Math.floor((col * sourceWidth) / sampleWidth) : col
      const sx1 = downsampled ? Math.max(sx0 + 1, Math.floor(((col + 1) * sourceWidth) / sampleWidth)) : col + 1
      let sum = 0
      let count = 0
      for (let sy = sy0; sy < Math.min(sourceHeight, sy1); sy += 1) {
        for (let sx = sx0; sx < Math.min(sourceWidth, sx1); sx += 1) {
          const value = frame[sy * sourceWidth + sx]
          if (typeof value !== 'number' || !Number.isFinite(value)) continue
          sum += value
          count += 1
        }
      }
      if (count === 0) continue
      const value = sum / count
      const normalized = clamp01((value - range[0]) / span)
      const rgb = sampleColormap(colormap, normalized)
      cells.push({
        row,
        col,
        west: west + (col / sampleWidth) * lngSpan,
        east: west + ((col + 1) / sampleWidth) * lngSpan,
        north: cellNorth,
        south: cellSouth,
        value,
        normalized,
        rgb,
      })
    }
  }
  return {
    cells,
    sourceWidth,
    sourceHeight,
    sampleWidth,
    sampleHeight,
    downsampled,
    range,
  }
}
