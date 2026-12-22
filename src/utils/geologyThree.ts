/**
 * v1.10 地质模型 Three.js 工作台纯函数辅助：
 * - manifest / boreholes URL 解析（serviceUrl 优先，保留 ?v= 缓存版本）
 * - 地层统计值归一化（兼容数组数值与 { min, max, mean } 两种产物格式）
 * - 钻孔分层柱段计算（glTF Y-up：+X East, +Y Up, -Z North）
 * - 规则命中说明、包围盒读取等可测试逻辑
 *
 * 本文件不依赖 WebGL / DOM，可在 SSR 或单测环境中直接引用。
 */
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import type { BboxTuple } from '@/types/domain'
import type {
  GeologyBorehole,
  GeologyDisplayMode,
  GeologyFillMode,
  GeologyLayerOverride,
  GeologyManifest,
  GeologyManifestStratum,
  GeologyRule,
} from '@/types/geology'
import type { GeologyContextSource } from '@/utils/geologyRenderContext'
import { isRecord } from '@/utils/geology'

export const GEOLOGY_FILL_MODE_LABELS: Record<GeologyFillMode, string> = {
  solid: '纯色',
  texture: '成品贴图',
  tinted_texture: '底色 + 花纹',
}

export const GEOLOGY_DISPLAY_MODE_LABELS: Record<GeologyDisplayMode, string> = {
  scheme: '跟随方案',
  solid: '强制纯色',
}

export function geologyFillModeLabel(mode: GeologyFillMode): string {
  return GEOLOGY_FILL_MODE_LABELS[mode] ?? GEOLOGY_FILL_MODE_LABELS.solid
}

function finiteNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function firstNumber(source: Record<string, unknown>, keys: string[]): number | null {
  for (const key of keys) {
    const parsed = finiteNumber(source[key])
    if (parsed !== null) return parsed
  }
  return null
}

function firstValue(source: Record<string, unknown>, keys: string[]): unknown {
  for (const key of keys) {
    if (source[key] !== undefined && source[key] !== null) return source[key]
  }
  return undefined
}

function normalizeStyleVersion(value: unknown): number {
  const parsed = finiteNumber(value)
  if (parsed === null || parsed <= 0) return 1
  return Math.max(1, Math.trunc(parsed))
}

/* -------------------------------------------------------------------------- */
/* URL 解析                                                                    */
/* -------------------------------------------------------------------------- */

/**
 * 解析地质图层 manifest 地址：
 * - 优先 `layer.serviceUrl`（支持绝对地址与 `{styleVersion}` 占位符）；
 * - 缺失时回退 `/geology/{layerId}/manifest.json?v={styleVersion}`。
 * `?v=` 会被同步为当前 styleVersion，避免样式刷新后命中旧缓存。
 */
export function resolveGeologyManifestUrl(
  layer: Pick<WorkbenchLayerItem, 'id' | 'serviceUrl' | 'styleVersion'>,
): string {
  const version = normalizeStyleVersion(layer.styleVersion)
  const raw = typeof layer.serviceUrl === 'string' ? layer.serviceUrl.trim() : ''
  if (!raw) {
    const id = layer.id === null || layer.id === undefined ? '' : String(layer.id).trim()
    return `/geology/${encodeURIComponent(id)}/manifest.json?v=${version}`
  }
  if (raw.includes('{styleVersion}')) {
    return raw.replace(/\{styleVersion\}/g, String(version))
  }
  if (/[?&]v=/.test(raw)) {
    return raw.replace(/([?&]v=)[^&#]*/g, `$1${version}`)
  }
  return `${raw}${raw.includes('?') ? '&' : '?'}v=${version}`
}

/**
 * 由 manifest 地址推导同目录的 boreholes.json，保留查询串（`?v=styleVersion`）。
 * 例：`/geology/12/manifest.json?v=3` → `/geology/12/boreholes.json?v=3`。
 */
export function resolveGeologyBoreholesUrl(manifestUrl: string): string {
  const raw = (manifestUrl ?? '').trim()
  if (!raw) return ''
  const hashIndex = raw.indexOf('#')
  const withoutHash = hashIndex >= 0 ? raw.slice(0, hashIndex) : raw
  const queryIndex = withoutHash.indexOf('?')
  const path = queryIndex >= 0 ? withoutHash.slice(0, queryIndex) : withoutHash
  const query = queryIndex >= 0 ? withoutHash.slice(queryIndex) : ''
  const directory = path.replace(/[^/]*$/, '')
  return `${directory}boreholes.json${query}`
}

/* -------------------------------------------------------------------------- */
/* 地层统计                                                                    */
/* -------------------------------------------------------------------------- */

export interface GeologyRangeStat {
  min: number | null
  max: number | null
  mean: number | null
}

export interface GeologyStratumStats {
  thickness: GeologyRangeStat
  topElevation: GeologyRangeStat
  bottomElevation: GeologyRangeStat
  holeCount: number | null
  vertexCount: number | null
  triangleCount: number | null
}

function emptyStat(): GeologyRangeStat {
  return { min: null, max: null, mean: null }
}

function mergeStat(base: GeologyRangeStat, extra: GeologyRangeStat): GeologyRangeStat {
  const mean = base.mean ?? extra.mean
  const min = base.min ?? extra.min
  const max = base.max ?? extra.max
  return {
    min,
    max,
    mean: mean ?? (min !== null && max !== null ? (min + max) / 2 : null),
  }
}

function statFromValue(value: unknown): GeologyRangeStat {
  if (isRecord(value)) {
    let min = firstNumber(value, ['min', 'minimum', 'minValue', 'min_value'])
    let max = firstNumber(value, ['max', 'maximum', 'maxValue', 'max_value'])
    const mean = firstNumber(value, ['mean', 'average', 'avg', 'value'])
    const rangeRaw = firstValue(value, ['range', 'elevationRange', 'elevation_range'])
    if (Array.isArray(rangeRaw) && rangeRaw.length >= 2) {
      if (min === null && max === null) {
        min = finiteNumber(rangeRaw[0])
        max = finiteNumber(rangeRaw[1])
      }
    }
    if (min !== null && max !== null && min > max) {
      const swap = min
      min = max
      max = swap
    }
    return {
      min,
      max,
      mean: mean ?? (min !== null && max !== null ? (min + max) / 2 : null),
    }
  }
  const numeric = finiteNumber(value)
  if (numeric !== null) return { min: numeric, max: numeric, mean: numeric }
  return emptyStat()
}

function rangeStatFromValue(value: unknown): GeologyRangeStat {
  if (Array.isArray(value) && value.length >= 2) {
    const a = finiteNumber(value[0])
    const b = finiteNumber(value[1])
    if (a !== null && b !== null) {
      const min = Math.min(a, b)
      const max = Math.max(a, b)
      return { min, max, mean: (min + max) / 2 }
    }
  }
  if (isRecord(value)) return statFromValue(value)
  return emptyStat()
}

/**
 * 读取单层厚度与顶底高程统计。处理器实际产物为
 * `{ thickness: {min,max,mean}, topElevation: {min,max,mean}, ... }`，
 * 而旧契约/夹具可能直接给数值；这里两种都兼容。
 */
export function geologyStratumStats(stratum: GeologyManifestStratum): GeologyStratumStats {
  const raw = isRecord(stratum.raw) ? stratum.raw : {}

  // 厚度：thickness 对象 > averageThickness / minThickness / maxThickness > 归一化数值
  let thickness = statFromValue(firstValue(raw, ['thickness', 'thicknessStats', 'thickness_stats']))
  thickness = mergeStat(thickness, {
    min: firstNumber(raw, ['minThickness', 'min_thickness']),
    max: firstNumber(raw, ['maxThickness', 'max_thickness']),
    mean: firstNumber(raw, ['averageThickness', 'average_thickness', 'avgThickness', 'avg_thickness']),
  })
  if (stratum.averageThickness !== null) {
    thickness = mergeStat(thickness, {
      min: null,
      max: null,
      mean: stratum.averageThickness,
    })
  }

  // 顶板高程
  let top = statFromValue(firstValue(raw, ['topElevation', 'top_elevation']))
  top = mergeStat(top, rangeStatFromValue(firstValue(raw, ['topElevationRange', 'top_elevation_range'])))
  if (stratum.topElevation !== null) {
    top = mergeStat(top, { min: null, max: null, mean: stratum.topElevation })
  }

  // 底板高程
  let bottom = statFromValue(firstValue(raw, ['bottomElevation', 'bottom_elevation']))
  bottom = mergeStat(
    bottom,
    rangeStatFromValue(firstValue(raw, ['bottomElevationRange', 'bottom_elevation_range'])),
  )
  if (stratum.bottomElevation !== null) {
    bottom = mergeStat(bottom, { min: null, max: null, mean: stratum.bottomElevation })
  }

  // 若只有厚度均值，没有顶底高程，则用顶底高程范围兜底（如果有）
  return {
    thickness,
    topElevation: top,
    bottomElevation: bottom,
    holeCount:
      firstNumber(raw, ['holeCount', 'hole_count', 'boreholeCount', 'borehole_count', 'occurrenceCount']) ??
      stratum.holeCount,
    vertexCount: firstNumber(raw, ['vertexCount', 'vertex_count']),
    triangleCount: firstNumber(raw, ['triangleCount', 'triangle_count']),
  }
}

/** 数值展示：最多保留 digits 位小数且不补零；缺失显示破折号。 */
export function formatGeologyMeasure(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const rounded = Number(value.toFixed(Math.max(0, Math.min(6, digits))))
  if (!Number.isFinite(rounded)) return '—'
  return String(Object.is(rounded, -0) ? 0 : rounded)
}

export function formatGeologyCoordinates(
  lng: number | null | undefined,
  lat: number | null | undefined,
  digits = 6,
): string {
  if (lng === null || lng === undefined || lat === null || lat === undefined) return '—'
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return '—'
  return `${lng.toFixed(digits)}, ${lat.toFixed(digits)}`
}

/* -------------------------------------------------------------------------- */
/* 规则说明                                                                    */
/* -------------------------------------------------------------------------- */

/**
 * 生成“为何是当前样式”的说明：命中规则的依据、是否被图层级覆盖、未命中时的兜底说明。
 */
export function describeGeologyRuleMatch(
  stratum: {
    stratumCode?: string | null
    stratumName?: string | null
    lithologyCode?: string | null
  },
  rule: GeologyRule | null,
  override: GeologyLayerOverride | null,
): string {
  const parts: string[] = []
  if (override) {
    const bits: string[] = []
    if (override.fillMode) bits.push(`填充=${GEOLOGY_FILL_MODE_LABELS[override.fillMode]}`)
    if (override.color) bits.push('颜色')
    if (override.textureId !== null && override.textureId !== undefined) bits.push('贴图')
    if (override.uvScale !== null && override.uvScale !== undefined) bits.push('UV 缩放')
    if (override.opacity !== null && override.opacity !== undefined) bits.push('透明度')
    if (override.visible !== null && override.visible !== undefined) bits.push('显隐')
    parts.push(bits.length > 0 ? `图层级覆盖（${bits.join('、')}）` : '图层级覆盖')
  }

  if (!rule) {
    parts.push('未命中方案规则 · 使用兜底调色板')
    return parts.join(' · ')
  }

  const code = (stratum.stratumCode ?? '').trim()
  const lithology = (stratum.lithologyCode ?? '').trim()
  if (rule.stratumCode && rule.stratumCode.trim() === code) {
    parts.push(`命中方案规则：地层编码 ${rule.stratumCode}`)
  } else if (rule.lithologyCode && rule.lithologyCode.trim() === lithology) {
    parts.push(`命中方案规则：岩性编码 ${rule.lithologyCode}`)
  } else {
    parts.push('命中方案规则：名称 / 关键词匹配')
  }
  return parts.join(' · ')
}

/* -------------------------------------------------------------------------- */
/* 钻孔柱段计算                                                                */
/* -------------------------------------------------------------------------- */

export interface GeologyBoreholeSegment {
  holeIndex: number
  layerIndex: number
  stratumCode: string
  /** 本地坐标（未乘 zScale）下的顶 / 底 / 中心 Y。 */
  topY: number
  bottomY: number
  centerY: number
  length: number
}

/**
 * 将每个钻孔的每条分层换算为一段垂直圆柱：
 * 孔口本地 Y 为 `hole.local.y`，向下为负；分层深度相对孔口。
 */
export function buildGeologyBoreholeSegments(
  boreholes: GeologyBorehole[],
): GeologyBoreholeSegment[] {
  const segments: GeologyBoreholeSegment[] = []
  boreholes.forEach((hole, holeIndex) => {
    const collarY = Number.isFinite(hole.local?.y) ? hole.local.y : 0
    hole.strata.forEach((layer, layerIndex) => {
      const rawTop = Number.isFinite(layer.topDepth) ? layer.topDepth : 0
      let rawBottom = Number.isFinite(layer.bottomDepth) ? layer.bottomDepth : rawTop
      if (rawBottom < rawTop) rawBottom = rawTop
      let length = rawBottom - rawTop
      if (!(length > 0.0001)) {
        const fallback = Number.isFinite(layer.thickness) ? layer.thickness : 0
        if (fallback > 0.0001) length = fallback
      }
      if (!(length > 0.0001)) return
      const topY = collarY - rawTop
      const bottomY = topY - length
      segments.push({
        holeIndex,
        layerIndex,
        stratumCode: layer.stratumCode || `S${layer.layerSeq}`,
        topY,
        bottomY,
        centerY: (topY + bottomY) / 2,
        length,
      })
    })
  })
  return segments
}

export function findRowOrderByStratumCode(
  rows: Array<{ code: string }>,
  stratumCode: string | null | undefined,
): number {
  const code = (stratumCode ?? '').trim()
  if (!code) return -1
  const exact = rows.findIndex((row) => row.code.trim() === code)
  if (exact >= 0) return exact
  const lower = code.toLowerCase()
  return rows.findIndex((row) => row.code.trim().toLowerCase() === lower)
}

/* -------------------------------------------------------------------------- */
/* Local ENU / glTF 包围盒                                                     */
/* -------------------------------------------------------------------------- */

export interface GeologyBounds3 {
  min: [number, number, number]
  max: [number, number, number]
}

function parseBoundsObject(raw: unknown, enuToGltf = false): GeologyBounds3 | null {
  if (!isRecord(raw)) return null
  const minArr = raw.min
  const maxArr = raw.max
  if (
    Array.isArray(minArr) &&
    Array.isArray(maxArr) &&
    minArr.length >= 3 &&
    maxArr.length >= 3
  ) {
    const a = [finiteNumber(minArr[0]), finiteNumber(minArr[1]), finiteNumber(minArr[2])]
    const b = [finiteNumber(maxArr[0]), finiteNumber(maxArr[1]), finiteNumber(maxArr[2])]
    if (a.every((v) => v !== null) && b.every((v) => v !== null)) {
      const [ax, ay, az] = a as [number, number, number]
      const [bx, by, bz] = b as [number, number, number]
      if (enuToGltf) {
        // ENU: [east, north, up] → glTF: [east, up, -north]
        return {
          min: [Math.min(ax, bx), Math.min(az, bz), -Math.max(ay, by)],
          max: [Math.max(ax, bx), Math.max(az, bz), -Math.min(ay, by)],
        }
      }
      return {
        min: [Math.min(ax, bx), Math.min(ay, by), Math.min(az, bz)],
        max: [Math.max(ax, bx), Math.max(ay, by), Math.max(az, bz)],
      }
    }
  }

  // 字段式包围盒：x=East / y=Up / z=North(ENU) 或 z(glTF)
  const minX = firstNumber(raw, ['minX', 'min_x', 'minEast', 'min_east'])
  const maxX = firstNumber(raw, ['maxX', 'max_x', 'maxEast', 'max_east'])
  const minY = firstNumber(raw, ['minY', 'min_y', 'minUp', 'min_up'])
  const maxY = firstNumber(raw, ['maxY', 'max_y', 'maxUp', 'max_up'])
  const minZ = firstNumber(raw, ['minZ', 'min_z', 'minNorth', 'min_north'])
  const maxZ = firstNumber(raw, ['maxZ', 'max_z', 'maxNorth', 'max_north'])
  if (
    minX !== null &&
    maxX !== null &&
    minY !== null &&
    maxY !== null &&
    minZ !== null &&
    maxZ !== null
  ) {
    if (enuToGltf) {
      return {
        min: [Math.min(minX, maxX), Math.min(minY, maxY), -Math.max(minZ, maxZ)],
        max: [Math.max(minX, maxX), Math.max(minY, maxY), -Math.min(minZ, maxZ)],
      }
    }
    return {
      min: [Math.min(minX, maxX), Math.min(minY, maxY), Math.min(minZ, maxZ)],
      max: [Math.max(minX, maxX), Math.max(minY, maxY), Math.max(minZ, maxZ)],
    }
  }
  return null
}

/**
 * 读取 manifest 的 Local ENU / glTF 包围盒，用于相机初适配、网格尺寸与钻孔半径。
 * 优先使用处理器产出的 `gltfBbox` / `localBbox`，其次 `bboxEnu`（glTF 坐标约定），
 * 最后兼容 `enuBbox`（[east, north, up] → 转换为 glTF）。
 */
export function geologyManifestBounds(
  manifest: GeologyManifest | null | undefined,
): GeologyBounds3 | null {
  if (!manifest) return null
  const raw = isRecord(manifest.raw) ? manifest.raw : {}

  for (const key of ['gltfBbox', 'gltf_bbox', 'localBbox', 'local_bbox']) {
    const parsed = parseBoundsObject(raw[key], false)
    if (parsed) return parsed
  }
  for (const key of ['bboxEnu', 'bbox_enu']) {
    const parsed = parseBoundsObject(raw[key], false)
    if (parsed) return parsed
  }
  for (const key of ['enuBbox', 'enu_bbox', 'localEnuBbox', 'local_enu_bbox']) {
    const parsed = parseBoundsObject(raw[key], true)
    if (parsed) return parsed
  }
  if (manifest.bboxEnu) {
    const parsed = parseBoundsObject(manifest.bboxEnu, false)
    if (parsed) return parsed
  }
  return null
}

/** 钻孔柱自适应半径：extent/80，夹紧到 [0.4, 2] 米。 */
export function geologyBoreholeRadius(extent: number): number {
  const safeExtent = Number.isFinite(extent) && extent > 0 ? extent : 0
  return Math.max(0.4, Math.min(2, safeExtent / 80))
}

/** 读取处理器可能附带的 warnings（字符串或 { message } 对象），仅用于调试/提示兜底。 */
export function extractGeologyWarnings(raw: Record<string, unknown> | null | undefined): string[] {
  if (!raw) return []
  const list = raw.warnings
  if (!Array.isArray(list)) return []
  const result: string[] = []
  for (const item of list) {
    if (typeof item === 'string' && item.trim()) {
      result.push(item.trim())
    } else if (isRecord(item)) {
      const message = firstValue(item, ['message', 'msg', 'detail', 'text'])
      if (typeof message === 'string' && message.trim()) result.push(message.trim())
    }
  }
  return result
}

/* -------------------------------------------------------------------------- */
/* 对外状态类型（getState / ready 事件）                                        */
/* -------------------------------------------------------------------------- */

export interface GeologyStratumPickInfo {
  kind: 'stratum'
  rowIndex: number
  index: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  color: string
  fillMode: GeologyFillMode
  fillModeLabel: string
  matched: boolean
  degraded: boolean
  degradedReason: string
  ruleSummary: string
  averageThickness: number | null
  topElevation: number | null
  bottomElevation: number | null
  stats: GeologyStratumStats
}

export interface GeologyHoleStratumBrief {
  layerSeq: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  topDepth: number
  bottomDepth: number
  thickness: number
  topElevation: number | null
  bottomElevation: number | null
  description: string
  geologicAge: string
  genesis: string
  color: string
}

export interface GeologyBoreholePickInfo {
  kind: 'borehole'
  rowIndex: number | null
  holeIndex: number
  layerIndex: number
  holeId: string
  holeName: string
  holeType: string
  elevation: number | null
  totalDepth: number | null
  lng: number | null
  lat: number | null
  layerSeq: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  topDepth: number
  bottomDepth: number
  thickness: number
  topElevation: number | null
  bottomElevation: number | null
  description: string
  geologicAge: string
  genesis: string
  color: string
  strata: GeologyHoleStratumBrief[]
}

export type GeologyPickInfo = GeologyStratumPickInfo | GeologyBoreholePickInfo

export type GeologyTextureLoadState = 'idle' | 'loading' | 'ready' | 'failed' | 'none'

export interface GeologyStratumState {
  order: number
  index: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  glbUrl: string
  color: string
  /** 方案 / 覆盖项请求的填充模式（尚未考虑贴图失败降级）。 */
  requestedFillMode: GeologyFillMode
  /** 当前实际生效的填充模式；贴图缺失或加载失败时降级为 solid。 */
  fillMode: GeologyFillMode
  fillModeLabel: string
  textureId: number | null
  textureState: GeologyTextureLoadState
  uvScale: number
  roughness: number
  opacity: number
  visible: boolean
  matched: boolean
  degraded: boolean
  degradedReason: string
  ruleSummary: string
  loaded: boolean
  failed: boolean
  loadError: string
  stats: GeologyStratumStats
}

export interface GeologyDegradedState {
  order: number
  index: number
  stratumCode: string
  stratumName: string
  reason: string
}

export interface GeologyFailedState {
  order: number
  index: number
  stratumCode: string
  stratumName: string
  reason: string
}

export type GeologyBoreholesLoadState = 'idle' | 'loading' | 'ready' | 'empty' | 'failed'

export interface GeologyWorkbenchState {
  ready: boolean
  loading: boolean
  error: string
  errorCode: string
  mode: GeologyDisplayMode
  zScale: number
  explode: number
  boreholesVisible: boolean
  layer: string
  layerId: number | string | null
  layerName: string
  layerCount: number
  manifestUrl: string
  boreholesUrl: string
  strataCount: number
  loadedStrata: number
  failedStrata: number
  boreholeCount: number
  boreholeSegments: number
  boreholesState: GeologyBoreholesLoadState
  boreholesError: string
  pick: GeologyPickInfo | null
  schemeSource: GeologyContextSource | ''
  schemeSourceLabel: string
  schemeName: string
  schemeNote: string
  usingFallback: boolean
  warnings: string[]
  degradedStrata: GeologyDegradedState[]
  degradedCount: number
  failedStrataDetails: GeologyFailedState[]
  strata: GeologyStratumState[]
  autoRotate: boolean
  gridVisible: boolean
  axesVisible: boolean
  theme: 'light' | 'dark'
  camera: {
    position: [number, number, number]
    target: [number, number, number]
    near: number
    far: number
    fov: number
    aspect: number
  } | null
  bounds: {
    min: [number, number, number]
    max: [number, number, number]
    center: [number, number, number]
    size: [number, number, number]
  } | null
  canvas: { width: number; height: number; pixelRatio: number } | null
  focusBbox: BboxTuple | null
  glbRequests: number
  /** 与顶层字段等价的嵌套视图，便于按领域读取（getState().geology.strata 等）。 */
  geology: {
    mode: GeologyDisplayMode
    zScale: number
    explode: number
    boreholesVisible: boolean
    strataCount: number
    loadedStrata: number
    failedStrata: number
    boreholeCount: number
    strata: GeologyStratumState[]
    degradedStrata: GeologyDegradedState[]
    warnings: string[]
    manifestUrl: string
    boreholesUrl: string
  }
}

/** 计算全站方案来源展示文案。 */
export function geologySchemeSourceLabel(source: GeologyContextSource | ''): string {
  switch (source) {
    case 'layer':
      return '图层样式'
    case 'admin':
      return '管理端图层样式'
    case 'manifest':
      return '清单内联样式'
    case 'api':
      return '方案库'
    case 'fallback':
      return '内置兜底方案'
    default:
      return '—'
  }
}
