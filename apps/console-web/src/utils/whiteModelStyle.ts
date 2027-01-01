import type { GisWhiteModelStyleConfig, WhiteModelColorMode, WhiteModelHeightStop } from '@/types/domain'
import { COLOR_RAMPS, isHexColor, normalizeHexColor, sampleColorRamp } from '@/utils/gisStyle'

const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

export const WHITE_MODEL_DEFAULT_SOLID_COLOR = '#E2E8F0'
export const WHITE_MODEL_DEFAULT_FALLBACK_COLOR = '#CBD5E1'
export const WHITE_MODEL_DEFAULT_RAMP = 'viridis'
export const WHITE_MODEL_MIN_STOPS = 2

export interface WhiteModelMetaHints {
  heightField: string | null
  heightScale: number
  color: string
  minHeight: number
  maxHeight: number
  hasRange: boolean
}

function toFiniteNumber(value: unknown): number | null {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null
  }
  if (typeof value === 'string' && value.trim()) {
    const num = Number(value.trim())
    return Number.isFinite(num) ? num : null
  }
  return null
}

function roundHeight(value: number): number {
  return Math.round(value * 10) / 10
}

/** 从白模数据集元数据中提取默认高度字段、倍率、底色与高度范围。 */
export function extractWhiteModelMetaHints(
  metaJson?: Record<string, unknown> | null,
): WhiteModelMetaHints {
  const meta = metaJson && typeof metaJson === 'object' ? metaJson : {}
  const rawField = typeof meta.heightField === 'string' ? meta.heightField.trim() : ''
  const heightField = rawField && FIELD_RE.test(rawField) ? rawField : null
  const rawScale = toFiniteNumber(meta.heightScale)
  const heightScale = rawScale !== null && rawScale > 0 ? rawScale : 1
  const color = normalizeHexColor(meta.color, WHITE_MODEL_DEFAULT_SOLID_COLOR)

  const minRaw = toFiniteNumber(meta.heightMin ?? meta.minHeight)
  const maxRaw = toFiniteNumber(meta.heightMax ?? meta.maxHeight)
  if (minRaw !== null && maxRaw !== null && maxRaw > minRaw) {
    return {
      heightField,
      heightScale,
      color,
      minHeight: roundHeight(minRaw),
      maxHeight: roundHeight(maxRaw),
      hasRange: true,
    }
  }
  if (minRaw !== null && maxRaw !== null && maxRaw === minRaw) {
    return {
      heightField,
      heightScale,
      color,
      minHeight: roundHeight(minRaw),
      maxHeight: roundHeight(minRaw + 100),
      hasRange: true,
    }
  }
  return {
    heightField,
    heightScale,
    color,
    minHeight: 0,
    maxHeight: 100,
    hasRange: false,
  }
}

/** 按指定高度范围均分生成严格递增的高度阈值列表。 */
export function distributeWhiteModelStopHeights(
  count: number,
  minHeight: number,
  maxHeight: number,
): number[] {
  const safeCount = Math.max(WHITE_MODEL_MIN_STOPS, Math.floor(count))
  const start = Number.isFinite(minHeight) ? minHeight : 0
  const end = Number.isFinite(maxHeight) && maxHeight > start ? maxHeight : start + 100
  const step = (end - start) / (safeCount - 1)
  const values: number[] = []
  for (let i = 0; i < safeCount; i++) {
    let v = roundHeight(start + step * i)
    if (i > 0 && v <= values[i - 1]) {
      v = roundHeight(values[i - 1] + 0.1)
    }
    values.push(v)
  }
  return values
}

/** 根据色带 ID（支持反转）批量更新高度分段颜色。 */
export function applyRampToWhiteModelStops(
  stops: WhiteModelHeightStop[],
  rampId: string,
  reverse = false,
): WhiteModelHeightStop[] {
  const count = Math.max(WHITE_MODEL_MIN_STOPS, stops.length)
  const rawColors = sampleColorRamp(rampId, count)
  const colors = reverse ? [...rawColors].reverse() : rawColors
  return stops.map((stop, index) => ({
    height: stop.height,
    color: colors[index] || colors[colors.length - 1] || WHITE_MODEL_DEFAULT_SOLID_COLOR,
  }))
}

/** 生成白模默认样式配置（默认单色，同时预置基于高度范围的 5 档色带断点）。 */
export function createDefaultWhiteModelStyle(
  metaJson?: Record<string, unknown> | null,
): GisWhiteModelStyleConfig {
  const hints = extractWhiteModelMetaHints(metaJson)
  const heights = distributeWhiteModelStopHeights(5, hints.minHeight, hints.maxHeight)
  const colors = sampleColorRamp(WHITE_MODEL_DEFAULT_RAMP, heights.length)
  const stops: WhiteModelHeightStop[] = heights.map((height, index) => ({
    height,
    color: colors[index] || '#3B82F6',
  }))
  return {
    colorMode: 'solid',
    solidColor: hints.color,
    heightField: hints.heightField,
    heightScale: hints.heightScale,
    colorRamp: WHITE_MODEL_DEFAULT_RAMP,
    reverseRamp: false,
    stops,
    defaultColor: WHITE_MODEL_DEFAULT_FALLBACK_COLOR,
    opacity: 1,
  }
}

/** 克隆白模样式配置，避免直接共享数组引用。 */
export function cloneWhiteModelStyle(style: GisWhiteModelStyleConfig): GisWhiteModelStyleConfig {
  return {
    colorMode: style.colorMode,
    solidColor: style.solidColor,
    heightField: style.heightField,
    heightScale: style.heightScale,
    colorRamp: style.colorRamp,
    reverseRamp: Boolean(style.reverseRamp),
    stops: style.stops.map((stop) => ({ height: stop.height, color: stop.color })),
    defaultColor: style.defaultColor,
    opacity: style.opacity,
  }
}

/** 安全解析图层 styleJson 为白模样式配置；非白模样式结构返回 null。 */
export function parseWhiteModelStyleJson(
  styleJson: unknown,
): GisWhiteModelStyleConfig | null {
  if (!styleJson) return null
  let parsed: unknown = styleJson
  if (typeof styleJson === 'string') {
    const trimmed = styleJson.trim()
    if (!trimmed) return null
    try {
      parsed = JSON.parse(trimmed)
    } catch {
      return null
    }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
  const record = parsed as Record<string, unknown>
  const modeRaw = typeof record.colorMode === 'string' ? record.colorMode.trim().toLowerCase() : ''
  if (modeRaw !== 'solid' && modeRaw !== 'height_ramp') return null
  const colorMode: WhiteModelColorMode = modeRaw

  const solidColor = normalizeHexColor(record.solidColor, WHITE_MODEL_DEFAULT_SOLID_COLOR)
  const defaultColor = normalizeHexColor(record.defaultColor, WHITE_MODEL_DEFAULT_FALLBACK_COLOR)
  const heightFieldRaw = typeof record.heightField === 'string' ? record.heightField.trim() : ''
  const heightField = heightFieldRaw && FIELD_RE.test(heightFieldRaw) ? heightFieldRaw : null
  const heightScaleRaw = toFiniteNumber(record.heightScale)
  const heightScale = heightScaleRaw !== null && heightScaleRaw > 0 ? heightScaleRaw : 1
  const opacityRaw = toFiniteNumber(record.opacity)
  const opacity = opacityRaw !== null ? Math.min(1, Math.max(0.05, opacityRaw)) : 1
  const colorRamp =
    typeof record.colorRamp === 'string' && COLOR_RAMPS[record.colorRamp.trim()]
      ? record.colorRamp.trim()
      : WHITE_MODEL_DEFAULT_RAMP
  const reverseRamp = Boolean(record.reverseRamp)

  const stops: WhiteModelHeightStop[] = []
  if (Array.isArray(record.stops)) {
    for (const item of record.stops) {
      if (!item || typeof item !== 'object') continue
      const row = item as Record<string, unknown>
      const height = toFiniteNumber(row.height)
      if (height === null) continue
      const color = normalizeHexColor(row.color, '#3B82F6')
      stops.push({ height, color })
    }
  }

  return {
    colorMode,
    solidColor,
    heightField,
    heightScale,
    colorRamp,
    reverseRamp,
    stops,
    defaultColor,
    opacity,
  }
}

/** 校验白模样式配置，返回用户可读的大白话错误提示；合法返回 null。 */
export function validateWhiteModelStyle(style: GisWhiteModelStyleConfig): string | null {
  if (style.colorMode !== 'solid' && style.colorMode !== 'height_ramp') {
    return '请选择有效的着色方式'
  }
  if (!isHexColor(style.solidColor)) {
    return '单色颜色格式不正确，请选择有效的颜色'
  }
  if (!isHexColor(style.defaultColor)) {
    return '缺失高度兜底颜色格式不正确，请选择有效的颜色'
  }
  const scale = Number(style.heightScale)
  if (!Number.isFinite(scale) || scale <= 0) {
    return '高度倍率必须是大于 0 的数字'
  }
  const opacity = Number(style.opacity)
  if (!Number.isFinite(opacity) || opacity < 0.05 || opacity > 1) {
    return '不透明度必须在 5% 到 100% 之间'
  }
  if (style.colorMode === 'height_ramp') {
    const field = (style.heightField ?? '').trim()
    if (!field || !FIELD_RE.test(field)) {
      return '请先选择或填写有效的高度属性字段'
    }
    if (!Array.isArray(style.stops) || style.stops.length < WHITE_MODEL_MIN_STOPS) {
      return '按高度色带着色时至少需要 2 个高度分段'
    }
    for (let i = 0; i < style.stops.length; i++) {
      const stop = style.stops[i]
      if (!Number.isFinite(stop.height)) {
        return `第 ${i + 1} 个高度分段的数值不正确，请填写数字`
      }
      if (i > 0 && stop.height <= style.stops[i - 1].height) {
        return `第 ${i + 1} 个高度分段必须大于上一档（需从小到大排列）`
      }
      if (!isHexColor(stop.color)) {
        return `第 ${i + 1} 个高度分段的颜色格式不正确`
      }
    }
  }
  return null
}

/** 生成与当前白模色带断点一致的 CSS 线性渐变字符串。 */
export function buildWhiteModelGradientCss(style: GisWhiteModelStyleConfig): string {
  if (!style.stops.length) {
    const colors = sampleColorRamp(style.colorRamp || WHITE_MODEL_DEFAULT_RAMP, 5)
    const ordered = style.reverseRamp ? [...colors].reverse() : colors
    return `linear-gradient(to right, ${ordered.join(', ')})`
  }
  if (style.stops.length === 1) {
    return `linear-gradient(to right, ${style.stops[0].color}, ${style.stops[0].color})`
  }
  const min = style.stops[0].height
  const max = style.stops[style.stops.length - 1].height
  const span = max - min
  const parts = style.stops.map((stop, index) => {
    const pct = span > 0 ? ((stop.height - min) / span) * 100 : (index / (style.stops.length - 1)) * 100
    return `${normalizeHexColor(stop.color, '#3B82F6')} ${pct.toFixed(1)}%`
  })
  return `linear-gradient(to right, ${parts.join(', ')})`
}

export interface Cesium3DTileStyleSpec {
  defines?: Record<string, string>
  color: string | { conditions: Array<[string, string]> }
}

/** 将白模样式配置编译为 Cesium.Cesium3DTileStyle 可直接使用的样式对象。 */
export function buildCesium3DTileStyleOptions(
  style: GisWhiteModelStyleConfig | null,
): Cesium3DTileStyleSpec | null {
  if (!style) return null
  const opacity = Number.isFinite(style.opacity)
    ? Math.min(1, Math.max(0.05, Number(style.opacity)))
    : 1
  const alphaText = Number(opacity.toFixed(3)).toString()

  if (style.colorMode === 'solid') {
    const color = normalizeHexColor(style.solidColor, WHITE_MODEL_DEFAULT_SOLID_COLOR)
    return {
      color: `color('${color}', ${alphaText})`,
    }
  }

  const field = (style.heightField ?? '').trim()
  if (!field || !FIELD_RE.test(field)) return null
  const validStops = style.stops
    .filter((stop) => Number.isFinite(stop.height) && isHexColor(stop.color))
    .map((stop) => ({
      height: Number(stop.height),
      color: normalizeHexColor(stop.color, '#3B82F6'),
    }))
    .sort((a, b) => a.height - b.height)
  if (validStops.length < WHITE_MODEL_MIN_STOPS) return null

  const scale = Number.isFinite(style.heightScale) && Number(style.heightScale) > 0
    ? Number(style.heightScale)
    : 1
  const defaultColor = normalizeHexColor(style.defaultColor, WHITE_MODEL_DEFAULT_FALLBACK_COLOR)
  const fieldExpr = `\${feature['${field}']}`
  const conditions: Array<[string, string]> = [
    [
      `${fieldExpr} === null || ${fieldExpr} === undefined || isNaN(\${__h})`,
      `color('${defaultColor}', ${alphaText})`,
    ],
  ]
  for (let i = validStops.length - 1; i >= 0; i--) {
    const stop = validStops[i]
    conditions.push([`\${__h} >= ${stop.height}`, `color('${stop.color}', ${alphaText})`])
  }
  conditions.push(['true', `color('${validStops[0].color}', ${alphaText})`])

  return {
    defines: {
      __h: `Number(${fieldExpr}) * ${scale}`,
    },
    color: { conditions },
  }
}

/** 获取用于在三维画布左下角展示的简化高度图例数据。 */
export interface WhiteModelLegendData {
  layerName: string
  fieldName: string
  minLabel: string
  maxLabel: string
  gradientCss: string
}

export function buildWhiteModelLegend(
  layerName: string,
  styleJson: unknown,
): WhiteModelLegendData | null {
  const style = parseWhiteModelStyleJson(styleJson)
  if (!style || style.colorMode !== 'height_ramp' || style.stops.length < WHITE_MODEL_MIN_STOPS) {
    return null
  }
  const sorted = [...style.stops].sort((a, b) => a.height - b.height)
  const minVal = sorted[0].height
  const maxVal = sorted[sorted.length - 1].height
  const fmt = (n: number) => (Number.isInteger(n) ? `${n} m` : `${n.toFixed(1)} m`)
  return {
    layerName,
    fieldName: style.heightField || '高度',
    minLabel: fmt(minVal),
    maxLabel: fmt(maxVal),
    gradientCss: buildWhiteModelGradientCss({ ...style, stops: sorted }),
  }
}
