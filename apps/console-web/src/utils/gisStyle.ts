import type {
  AssetCategory,
  FillPattern,
  GisCategorizedItem,
  GisGraduatedBreak,
  GisRasterColorizer,
  GisStyleConfig,
  GisStyleRule,
  GisSymbolOverride,
  LineDashStyle,
  PointMarkerShape,
  RasterColorizerMode,
  RuleFilterOperator,
  StyleRenderMode,
} from '@/types/domain'

/** 数据集几何类型分组（用于默认展开对应的符号设置）。 */
export type StyleGeometryKind = 'point' | 'line' | 'polygon'

export const STYLE_RENDER_MODE_OPTIONS: Array<{ label: string; value: StyleRenderMode }> = [
  { label: '单一符号', value: 'single' },
  { label: '分类渲染', value: 'categorized' },
  { label: '分级渲染', value: 'graduated' },
  { label: '规则渲染', value: 'rule_based' },
]

export const FILL_PATTERN_OPTIONS: Array<{ label: string; value: FillPattern }> = [
  { label: '纯色填充', value: 'solid' },
  { label: '正斜线', value: 'hatch_45' },
  { label: '反斜线', value: 'hatch_135' },
  { label: '交叉网格', value: 'crosshatch' },
  { label: '横线', value: 'horizontal' },
  { label: '竖线', value: 'vertical' },
  { label: '点阵', value: 'dots' },
]

export const RULE_FILTER_OPERATOR_OPTIONS: Array<{ label: string; value: RuleFilterOperator }> = [
  { label: '等于', value: 'eq' },
  { label: '不等于', value: 'ne' },
  { label: '大于', value: 'gt' },
  { label: '大于等于', value: 'gte' },
  { label: '小于', value: 'lt' },
  { label: '小于等于', value: 'lte' },
  { label: '包含于', value: 'in' },
]

export const RASTER_COLORIZER_MODE_OPTIONS: Array<{ label: string; value: RasterColorizerMode }> = [
  { label: '线性渐变', value: 'linear' },
  { label: '离散分级', value: 'discrete' },
  { label: '精确匹配', value: 'exact' },
]

export const POINT_SHAPE_OPTIONS: Array<{ label: string; value: PointMarkerShape }> = [
  { label: '圆形', value: 'circle' },
  { label: '方形', value: 'square' },
  { label: '菱形', value: 'diamond' },
  { label: '三角形', value: 'triangle' },
  { label: '五角星', value: 'star' },
  { label: '十字', value: 'cross' },
]

export const LINE_DASH_OPTIONS: Array<{ label: string; value: LineDashStyle }> = [
  { label: '实线', value: 'solid' },
  { label: '虚线', value: 'dash' },
  { label: '点线', value: 'dot' },
  { label: '点划线', value: 'dash_dot' },
  { label: '长虚线', value: 'long_dash' },
]

export const LINE_CAP_OPTIONS = [
  { label: '圆头', value: 'round' },
  { label: '平头', value: 'butt' },
  { label: '方头', value: 'square' },
] as const

export const LINE_JOIN_OPTIONS = [
  { label: '圆角', value: 'round' },
  { label: '尖角', value: 'miter' },
  { label: '斜角', value: 'bevel' },
] as const

export const LABEL_PLACEMENT_OPTIONS = [
  { label: '点旁', value: 'point' },
  { label: '沿线', value: 'line' },
  { label: '面中心', value: 'interior' },
] as const

export const RASTER_SCALING_OPTIONS = [
  { label: '最近邻', value: 'near' },
  { label: '双线性', value: 'bilinear' },
  { label: '兰索斯', value: 'lanczos' },
] as const

export const GRADUATED_METHOD_OPTIONS = [
  { label: '等间距', value: 'equal_interval' },
  { label: '分位数', value: 'quantile' },
] as const

export const COLOR_RAMP_OPTIONS = [
  { label: '蓝渐变', value: 'blue' },
  { label: '绿黄红', value: 'green_yellow_red' },
  { label: 'Viridis', value: 'viridis' },
  { label: '暖色', value: 'warm' },
  { label: '海洋蓝', value: 'ocean' },
  { label: '日落晚霞', value: 'sunset' },
  { label: '紫橙', value: 'plasma' },
  { label: '热力', value: 'inferno' },
  { label: '红蓝', value: 'red_blue' },
  { label: '黄绿蓝', value: 'yellow_green_blue' },
  { label: '灰度', value: 'gray' },
  { label: '洋红', value: 'magenta' },
] as const

export const CATEGORY_PALETTE = [
  '#3B82F6',
  '#10B981',
  '#F59E0B',
  '#EF4444',
  '#8B5CF6',
  '#06B6D4',
  '#EC4899',
  '#84CC16',
  '#F97316',
  '#6366F1',
  '#14B8A6',
  '#EAB308',
] as const

export const COLOR_RAMPS: Record<string, string[]> = {
  blue: ['#EFF6FF', '#93C5FD', '#3B82F6', '#1E3A8A'],
  green_yellow_red: ['#16A34A', '#84CC16', '#FDE047', '#F97316', '#DC2626'],
  viridis: ['#440154', '#3B528B', '#21918C', '#5EC962', '#FDE725'],
  warm: ['#FFF7ED', '#FED7AA', '#FB923C', '#EA580C', '#9A3412'],
  ocean: ['#ECFEFF', '#67E8F9', '#0EA5E9', '#2563EB', '#1E3A8A'],
  sunset: ['#FEF3C7', '#FDBA74', '#F97316', '#DB2777', '#6D28D9'],
  plasma: ['#0D0887', '#7E03A8', '#CC4778', '#F89540', '#F0F921'],
  inferno: ['#000004', '#420A68', '#932667', '#DD513A', '#FCA50A', '#FCFD6C'],
  red_blue: ['#B2182B', '#EF8A62', '#F7F7F7', '#67A9CF', '#2166AC'],
  yellow_green_blue: ['#FFFFCC', '#C7E9B4', '#7FCDBB', '#41B6C4', '#2C7FB8', '#253494'],
  gray: ['#F8FAFC', '#CBD5E1', '#64748B', '#1E293B'],
  magenta: ['#FDF4FF', '#F5D0FE', '#E879F9', '#A21CAF', '#581C87'],
}

export const DASH_PATTERNS: Record<LineDashStyle, number[]> = {
  solid: [],
  dash: [10, 6],
  dot: [2, 5],
  dash_dot: [10, 5, 2, 5],
  long_dash: [16, 7],
}

const HEX_COLOR_RE = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/

export function isHexColor(value: unknown): value is string {
  return typeof value === 'string' && HEX_COLOR_RE.test(value.trim())
}

/** 读取合法颜色；3 位 hex 自动展开为 6 位，非法时回退。 */
export function normalizeHexColor(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback
  const text = value.trim()
  if (!HEX_COLOR_RE.test(text)) return fallback
  if (text.length === 4) {
    return `#${text[1]}${text[1]}${text[2]}${text[2]}${text[3]}${text[3]}`.toUpperCase()
  }
  return text.toUpperCase()
}

export function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === 'number' ? value : typeof value === 'string' && value.trim() ? Number(value) : NaN
  if (!Number.isFinite(num)) return fallback
  return Math.min(max, Math.max(min, num))
}

function optionalNumberClamped(value: unknown, min: number, max: number): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(num)) return null
  return Math.min(max, Math.max(min, num))
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === 'number' ? value : typeof value === 'string' && value.trim() ? Number(value) : NaN
  if (!Number.isFinite(num)) return fallback
  return Math.min(max, Math.max(min, Math.round(num)))
}

export function hexToRgba(color: string, opacity = 1): string {
  const hex = normalizeHexColor(color, '#000000')
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  const a = Math.min(1, Math.max(0, Number.isFinite(opacity) ? opacity : 1))
  return `rgba(${r}, ${g}, ${b}, ${Number(a.toFixed(3))})`
}

export function darkenHexColor(color: string, ratio = 0.75): string {
  const hex = normalizeHexColor(color, '#000000')
  const each = (start: number) =>
    Math.max(0, Math.round(parseInt(hex.slice(start, start + 2), 16) * ratio))
      .toString(16)
      .padStart(2, '0')
  return `#${each(1)}${each(3)}${each(5)}`.toUpperCase()
}

/** 在色带控制点之间线性插值，采样 count 个颜色。 */
export function sampleColorRamp(rampId: string, count: number): string[] {
  const stops = COLOR_RAMPS[rampId] || COLOR_RAMPS.blue
  const n = Math.max(1, Math.round(count))
  if (n === 1) return [stops[Math.floor(stops.length / 2)] || '#3B82F6']
  if (stops.length === 1) return Array.from({ length: n }, () => stops[0])
  const result: string[] = []
  for (let i = 0; i < n; i += 1) {
    const t = i / (n - 1)
    const pos = t * (stops.length - 1)
    const lo = Math.floor(pos)
    const hi = Math.min(stops.length - 1, lo + 1)
    const local = pos - lo
    const a = stops[lo]
    const b = stops[hi]
    const channel = (offset: number) => {
      const va = parseInt(a.slice(offset, offset + 2), 16)
      const vb = parseInt(b.slice(offset, offset + 2), 16)
      return Math.round(va + (vb - va) * local)
        .toString(16)
        .padStart(2, '0')
    }
    result.push(`#${channel(1)}${channel(3)}${channel(5)}`.toUpperCase())
  }
  return result
}

export interface ResolvedPointStyle {
  shape: PointMarkerShape
  size: number
  fillColor: string
  fillOpacity: number
  strokeColor: string
  strokeWidth: number
  strokeOpacity: number
  allowOverlap: boolean
  rotation: number
  rotationField: string
}

export interface ResolvedLineStyle {
  color: string
  width: number
  opacity: number
  dashStyle: LineDashStyle
  lineCap: 'round' | 'butt' | 'square'
  lineJoin: 'round' | 'miter' | 'bevel'
  casingEnabled: boolean
  casingColor: string
  casingWidth: number
}

export interface ResolvedPolygonStyle {
  fillColor: string
  fillOpacity: number
  strokeColor: string
  strokeWidth: number
  strokeOpacity: number
  strokeDashStyle: LineDashStyle
  fillPattern: FillPattern
  patternColor: string
  patternSpacing: number
  patternStrokeWidth: number
}

export interface ResolvedLabelStyle {
  enabled: boolean
  field: string
  color: string
  opacity: number
  size: number
  haloColor: string
  haloRadius: number
  placement: 'point' | 'line' | 'interior'
  offsetX: number
  offsetY: number
  allowOverlap: boolean
  minDistance: number
  minZoom: number | null
  maxZoom: number | null
  template: string
  wrapWidth: number
  characterSpacing: number
  repeatDistance: number
  rotation: number
}

export interface ResolvedCategorizedItem {
  value: string | number | boolean
  label: string
  symbol: GisSymbolOverride
}

export interface ResolvedCategorizedStyle {
  field: string
  items: ResolvedCategorizedItem[]
  showOther: boolean
  otherLabel: string
  otherSymbol: GisSymbolOverride
}

export interface ResolvedGraduatedBreak {
  min: number | null
  max: number | null
  label: string
  symbol: GisSymbolOverride
}

export interface ResolvedGraduatedStyle {
  field: string
  method: 'equal_interval' | 'quantile' | 'manual'
  colorRamp: string
  breaks: ResolvedGraduatedBreak[]
  showOther: boolean
  otherLabel: string
  otherSymbol: GisSymbolOverride
}

export interface ResolvedStyleRule {
  name: string
  enabled: boolean
  filterField: string
  filterOperator: RuleFilterOperator
  filterValue: string | number | boolean | Array<string | number | boolean>
  minZoom: number | null
  maxZoom: number | null
  symbol: GisSymbolOverride
}

export interface ResolvedRuleBasedStyle {
  rules: ResolvedStyleRule[]
  showOther: boolean
  otherLabel: string
  otherSymbol: GisSymbolOverride
}

export interface ResolvedRasterColorStop {
  value: number
  color: string
  opacity: number
  label: string
}

export interface ResolvedRasterColorizer {
  mode: RasterColorizerMode
  defaultColor: string
  defaultOpacity: number
  stops: ResolvedRasterColorStop[]
}

export interface ResolvedRasterStyle {
  opacity: number
  scaling: 'near' | 'bilinear' | 'lanczos'
  colorizer: ResolvedRasterColorizer | null
}

export interface ResolvedGisStyleConfig {
  renderMode: StyleRenderMode
  point: ResolvedPointStyle
  line: ResolvedLineStyle
  polygon: ResolvedPolygonStyle
  label: ResolvedLabelStyle
  categorized: ResolvedCategorizedStyle
  graduated: ResolvedGraduatedStyle
  ruleBased: ResolvedRuleBasedStyle
  raster: ResolvedRasterStyle
}

export function createDefaultStyleConfig(): ResolvedGisStyleConfig {
  return {
    renderMode: 'single',
    point: {
      shape: 'circle',
      size: 8,
      fillColor: '#3B82F6',
      fillOpacity: 0.9,
      strokeColor: '#FFFFFF',
      strokeWidth: 1.5,
      strokeOpacity: 1,
      allowOverlap: true,
      rotation: 0,
      rotationField: '',
    },
    line: {
      color: '#1D4ED8',
      width: 2,
      opacity: 1,
      dashStyle: 'solid',
      lineCap: 'round',
      lineJoin: 'round',
      casingEnabled: false,
      casingColor: '#FFFFFF',
      casingWidth: 1.5,
    },
    polygon: {
      fillColor: '#3B82F6',
      fillOpacity: 0.45,
      strokeColor: '#1D4ED8',
      strokeWidth: 1.2,
      strokeOpacity: 1,
      strokeDashStyle: 'solid',
      fillPattern: 'solid',
      patternColor: '',
      patternSpacing: 10,
      patternStrokeWidth: 1.2,
    },
    label: {
      enabled: false,
      field: '',
      color: '#0F172A',
      opacity: 1,
      size: 12,
      haloColor: '#FFFFFF',
      haloRadius: 1.5,
      placement: 'point',
      offsetX: 0,
      offsetY: 0,
      allowOverlap: false,
      minDistance: 10,
      minZoom: null,
      maxZoom: null,
      template: '',
      wrapWidth: 0,
      characterSpacing: 0,
      repeatDistance: 0,
      rotation: 0,
    },
    categorized: {
      field: '',
      items: [],
      showOther: true,
      otherLabel: '其他',
      otherSymbol: {},
    },
    graduated: {
      field: '',
      method: 'equal_interval',
      colorRamp: 'blue',
      breaks: [],
      showOther: false,
      otherLabel: '其他',
      otherSymbol: {},
    },
    ruleBased: {
      rules: [],
      showOther: false,
      otherLabel: '其他',
      otherSymbol: {},
    },
    raster: {
      opacity: 1,
      scaling: 'bilinear',
      colorizer: null,
    },
  }
}

function pickEnum<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value) ? (value as T) : fallback
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

const FILL_PATTERNS = [
  'solid',
  'hatch_45',
  'hatch_135',
  'crosshatch',
  'horizontal',
  'vertical',
  'dots',
] as const

const RULE_OPERATORS = ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in'] as const
const RASTER_COLORIZER_MODES = ['linear', 'discrete', 'exact'] as const

const STYLE_PAYLOAD_KEYS = [
  'fillColor',
  'fillOpacity',
  'strokeColor',
  'strokeWidth',
  'labelField',
  'labelColor',
  'renderMode',
  'point',
  'line',
  'polygon',
  'label',
  'categorized',
  'graduated',
  'ruleBased',
  'raster',
]

/** 判断解析后的样式对象是否包含可识别的样式字段（兼容旧版 6 字段与新版分组）。 */
export function hasGisStylePayload(raw: unknown): boolean {
  if (!isRecord(raw)) return false
  return STYLE_PAYLOAD_KEYS.some((key) => raw[key] !== undefined && raw[key] !== null)
}

function normalizeSymbol(raw: unknown): GisSymbolOverride {
  if (!isRecord(raw)) return {}
  const sym: GisSymbolOverride = {}
  const fill = normalizeHexColor(raw.fillColor, '')
  if (fill) sym.fillColor = fill
  if (typeof raw.fillOpacity === 'number' && Number.isFinite(raw.fillOpacity)) {
    sym.fillOpacity = Math.min(1, Math.max(0, raw.fillOpacity))
  }
  const stroke = normalizeHexColor(raw.strokeColor, '')
  if (stroke) sym.strokeColor = stroke
  if (typeof raw.strokeWidth === 'number' && Number.isFinite(raw.strokeWidth)) {
    sym.strokeWidth = Math.min(10, Math.max(0, raw.strokeWidth))
  }
  if (typeof raw.strokeOpacity === 'number' && Number.isFinite(raw.strokeOpacity)) {
    sym.strokeOpacity = Math.min(1, Math.max(0, raw.strokeOpacity))
  }
  if (typeof raw.dashStyle === 'string') {
    sym.dashStyle = pickEnum(
      raw.dashStyle,
      ['solid', 'dash', 'dot', 'dash_dot', 'long_dash'] as const,
      'solid',
    )
  }
  if (typeof raw.pointSize === 'number' && Number.isFinite(raw.pointSize)) {
    sym.pointSize = Math.min(64, Math.max(2, raw.pointSize))
  }
  if (typeof raw.pointShape === 'string') {
    sym.pointShape = pickEnum(
      raw.pointShape,
      ['circle', 'square', 'diamond', 'triangle', 'star', 'cross'] as const,
      'circle',
    )
  }
  if (typeof raw.rotation === 'number' && Number.isFinite(raw.rotation)) {
    sym.rotation = clampNumber(raw.rotation, -360, 360, 0)
  }
  if (typeof raw.fillPattern === 'string') {
    sym.fillPattern = pickEnum(raw.fillPattern, FILL_PATTERNS, 'solid')
  }
  const patColor = normalizeHexColor(raw.patternColor, '')
  if (patColor) sym.patternColor = patColor
  return sym
}

/** 将后端 styleJson / 旧版扁平字段归一为完整可编辑样式配置。 */
export function resolveGisStyleConfig(raw: unknown): ResolvedGisStyleConfig {
  const defaults = createDefaultStyleConfig()
  if (!isRecord(raw)) return defaults
  const src = raw

  const legacyFill = normalizeHexColor(src.fillColor, '')
  const legacyStroke = normalizeHexColor(src.strokeColor, '')
  const legacyLabelColor = normalizeHexColor(src.labelColor, '')
  const legacyFillOpacity =
    typeof src.fillOpacity === 'number' && Number.isFinite(src.fillOpacity)
      ? Math.min(1, Math.max(0, src.fillOpacity))
      : null
  const legacyStrokeWidth =
    typeof src.strokeWidth === 'number' && Number.isFinite(src.strokeWidth)
      ? Math.min(20, Math.max(0, src.strokeWidth))
      : null
  const legacyLabelField = typeof src.labelField === 'string' ? src.labelField.trim() : ''

  const pointRaw = isRecord(src.point) ? src.point : {}
  const lineRaw = isRecord(src.line) ? src.line : {}
  const polygonRaw = isRecord(src.polygon) ? src.polygon : {}
  const labelRaw = isRecord(src.label) ? src.label : {}
  const catRaw = isRecord(src.categorized) ? src.categorized : {}
  const gradRaw = isRecord(src.graduated) ? src.graduated : {}
  const ruleRaw = isRecord(src.ruleBased) ? src.ruleBased : {}
  const rasterRaw = isRecord(src.raster) ? src.raster : {}

  const point: ResolvedPointStyle = {
    shape: pickEnum(
      pointRaw.shape,
      ['circle', 'square', 'diamond', 'triangle', 'star', 'cross'] as const,
      defaults.point.shape,
    ),
    size: clampNumber(pointRaw.size, 2, 64, defaults.point.size),
    fillColor: normalizeHexColor(pointRaw.fillColor, legacyFill || defaults.point.fillColor),
    fillOpacity:
      typeof pointRaw.fillOpacity === 'number'
        ? clampNumber(pointRaw.fillOpacity, 0, 1, defaults.point.fillOpacity)
        : legacyFillOpacity ?? defaults.point.fillOpacity,
    strokeColor: normalizeHexColor(pointRaw.strokeColor, legacyStroke || defaults.point.strokeColor),
    strokeWidth:
      typeof pointRaw.strokeWidth === 'number'
        ? clampNumber(pointRaw.strokeWidth, 0, 10, defaults.point.strokeWidth)
        : legacyStrokeWidth ?? defaults.point.strokeWidth,
    strokeOpacity: clampNumber(pointRaw.strokeOpacity, 0, 1, defaults.point.strokeOpacity),
    allowOverlap: typeof pointRaw.allowOverlap === 'boolean' ? pointRaw.allowOverlap : true,
    rotation: clampNumber(pointRaw.rotation, -360, 360, defaults.point.rotation),
    rotationField: typeof pointRaw.rotationField === 'string' ? pointRaw.rotationField.trim() : '',
  }

  const line: ResolvedLineStyle = {
    color: normalizeHexColor(lineRaw.color, legacyStroke || defaults.line.color),
    width:
      typeof lineRaw.width === 'number'
        ? clampNumber(lineRaw.width, 0, 20, defaults.line.width)
        : legacyStrokeWidth ?? defaults.line.width,
    opacity: clampNumber(lineRaw.opacity, 0, 1, defaults.line.opacity),
    dashStyle: pickEnum(
      lineRaw.dashStyle,
      ['solid', 'dash', 'dot', 'dash_dot', 'long_dash'] as const,
      defaults.line.dashStyle,
    ),
    lineCap: pickEnum(lineRaw.lineCap, ['round', 'butt', 'square'] as const, defaults.line.lineCap),
    lineJoin: pickEnum(lineRaw.lineJoin, ['round', 'miter', 'bevel'] as const, defaults.line.lineJoin),
    casingEnabled: typeof lineRaw.casingEnabled === 'boolean' ? lineRaw.casingEnabled : false,
    casingColor: normalizeHexColor(lineRaw.casingColor, defaults.line.casingColor),
    casingWidth: clampNumber(lineRaw.casingWidth, 0, 10, defaults.line.casingWidth),
  }

  const polygon: ResolvedPolygonStyle = {
    fillColor: normalizeHexColor(polygonRaw.fillColor, legacyFill || defaults.polygon.fillColor),
    fillOpacity:
      typeof polygonRaw.fillOpacity === 'number'
        ? clampNumber(polygonRaw.fillOpacity, 0, 1, defaults.polygon.fillOpacity)
        : legacyFillOpacity ?? defaults.polygon.fillOpacity,
    strokeColor: normalizeHexColor(polygonRaw.strokeColor, legacyStroke || defaults.polygon.strokeColor),
    strokeWidth:
      typeof polygonRaw.strokeWidth === 'number'
        ? clampNumber(polygonRaw.strokeWidth, 0, 20, defaults.polygon.strokeWidth)
        : legacyStrokeWidth ?? defaults.polygon.strokeWidth,
    strokeOpacity: clampNumber(polygonRaw.strokeOpacity, 0, 1, defaults.polygon.strokeOpacity),
    strokeDashStyle: pickEnum(
      polygonRaw.strokeDashStyle,
      ['solid', 'dash', 'dot', 'dash_dot', 'long_dash'] as const,
      defaults.polygon.strokeDashStyle,
    ),
    fillPattern: pickEnum(polygonRaw.fillPattern, FILL_PATTERNS, defaults.polygon.fillPattern),
    patternColor: normalizeHexColor(polygonRaw.patternColor, ''),
    patternSpacing: clampNumber(polygonRaw.patternSpacing, 4, 32, defaults.polygon.patternSpacing),
    patternStrokeWidth: clampNumber(
      polygonRaw.patternStrokeWidth,
      0.5,
      6,
      defaults.polygon.patternStrokeWidth,
    ),
  }

  const labelFieldFromRaw = typeof labelRaw.field === 'string' ? labelRaw.field.trim() : ''
  const labelEnabledFromRaw =
    typeof labelRaw.enabled === 'boolean' ? labelRaw.enabled : Boolean(legacyLabelField)
  const label: ResolvedLabelStyle = {
    enabled: labelEnabledFromRaw,
    field: labelFieldFromRaw || legacyLabelField,
    color: normalizeHexColor(labelRaw.color, legacyLabelColor || defaults.label.color),
    opacity: clampNumber(labelRaw.opacity, 0, 1, defaults.label.opacity),
    size: clampNumber(labelRaw.size, 8, 48, defaults.label.size),
    haloColor: normalizeHexColor(labelRaw.haloColor, defaults.label.haloColor),
    haloRadius: clampNumber(labelRaw.haloRadius, 0, 8, defaults.label.haloRadius),
    placement: pickEnum(
      labelRaw.placement,
      ['point', 'line', 'interior'] as const,
      defaults.label.placement,
    ),
    offsetX: clampNumber(labelRaw.offsetX, -50, 50, defaults.label.offsetX),
    offsetY: clampNumber(labelRaw.offsetY, -50, 50, defaults.label.offsetY),
    allowOverlap:
      typeof labelRaw.allowOverlap === 'boolean' ? labelRaw.allowOverlap : defaults.label.allowOverlap,
    minDistance: clampNumber(labelRaw.minDistance, 0, 200, defaults.label.minDistance),
    minZoom:
      optionalNumberClamped(labelRaw.minZoom, 0, 22) === null
        ? null
        : Math.round(optionalNumberClamped(labelRaw.minZoom, 0, 22) as number),
    maxZoom:
      optionalNumberClamped(labelRaw.maxZoom, 0, 22) === null
        ? null
        : Math.round(optionalNumberClamped(labelRaw.maxZoom, 0, 22) as number),
    template: typeof labelRaw.template === 'string' ? labelRaw.template : '',
    wrapWidth: clampNumber(labelRaw.wrapWidth, 0, 400, defaults.label.wrapWidth),
    characterSpacing: clampNumber(labelRaw.characterSpacing, 0, 20, defaults.label.characterSpacing),
    repeatDistance: clampNumber(labelRaw.repeatDistance, 0, 1000, defaults.label.repeatDistance),
    rotation: clampNumber(labelRaw.rotation, -360, 360, defaults.label.rotation),
  }

  const rawCatItems = Array.isArray(catRaw.items) ? catRaw.items.slice(0, 100) : []
  const categorized: ResolvedCategorizedStyle = {
    field: typeof catRaw.field === 'string' ? catRaw.field.trim() : '',
    items: rawCatItems
      .filter(isRecord)
      .map((item, index): ResolvedCategorizedItem => {
        const rawValue = item.value
        const value: string | number | boolean =
          typeof rawValue === 'number' || typeof rawValue === 'boolean' || typeof rawValue === 'string'
            ? rawValue
            : String(rawValue ?? index)
        return {
          value,
          label: typeof item.label === 'string' && item.label.trim() ? item.label.trim() : String(value),
          symbol: normalizeSymbol(item.symbol),
        }
      }),
    showOther: typeof catRaw.showOther === 'boolean' ? catRaw.showOther : true,
    otherLabel:
      typeof catRaw.otherLabel === 'string' && catRaw.otherLabel.trim()
        ? catRaw.otherLabel.trim()
        : '其他',
    otherSymbol: normalizeSymbol(catRaw.otherSymbol),
  }

  const rawBreaks = Array.isArray(gradRaw.breaks) ? gradRaw.breaks.slice(0, 32) : []
  const graduated: ResolvedGraduatedStyle = {
    field: typeof gradRaw.field === 'string' ? gradRaw.field.trim() : '',
    method: pickEnum(
      gradRaw.method,
      ['equal_interval', 'quantile', 'manual'] as const,
      'equal_interval',
    ),
    colorRamp:
      typeof gradRaw.colorRamp === 'string' && gradRaw.colorRamp.trim()
        ? gradRaw.colorRamp.trim()
        : 'blue',
    breaks: rawBreaks.filter(isRecord).map((item): ResolvedGraduatedBreak => {
      const min = typeof item.min === 'number' && Number.isFinite(item.min) ? item.min : null
      const max = typeof item.max === 'number' && Number.isFinite(item.max) ? item.max : null
      const label =
        typeof item.label === 'string' && item.label.trim()
          ? item.label.trim()
          : min !== null && max !== null
            ? `${min} ~ ${max}`
            : ''
      return { min, max, label, symbol: normalizeSymbol(item.symbol) }
    }),
    showOther: typeof gradRaw.showOther === 'boolean' ? gradRaw.showOther : false,
    otherLabel:
      typeof gradRaw.otherLabel === 'string' && gradRaw.otherLabel.trim()
        ? gradRaw.otherLabel.trim()
        : '其他',
    otherSymbol: normalizeSymbol(gradRaw.otherSymbol),
  }

  const rawRules = Array.isArray(ruleRaw.rules) ? ruleRaw.rules.slice(0, 64) : []
  const ruleBased: ResolvedRuleBasedStyle = {
    rules: rawRules.filter(isRecord).map((item, index): ResolvedStyleRule => {
      const op = pickEnum(item.filterOperator, RULE_OPERATORS, 'eq')
      let filterValue: ResolvedStyleRule['filterValue'] = ''
      if (op === 'in') {
        filterValue = Array.isArray(item.filterValue)
          ? item.filterValue
              .slice(0, 50)
              .filter(
                (v): v is string | number | boolean =>
                  typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean',
              )
          : typeof item.filterValue === 'string' && item.filterValue.trim()
            ? item.filterValue
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean)
                .slice(0, 50)
            : []
      } else if (
        typeof item.filterValue === 'string' ||
        typeof item.filterValue === 'number' ||
        typeof item.filterValue === 'boolean'
      ) {
        filterValue = item.filterValue
      }
      const minZoom = optionalNumberClamped(item.minZoom, 0, 22)
      const maxZoom = optionalNumberClamped(item.maxZoom, 0, 22)
      return {
        name:
          typeof item.name === 'string' && item.name.trim()
            ? item.name.trim()
            : `规则 ${index + 1}`,
        enabled: typeof item.enabled === 'boolean' ? item.enabled : true,
        filterField: typeof item.filterField === 'string' ? item.filterField.trim() : '',
        filterOperator: op,
        filterValue,
        minZoom: minZoom === null ? null : Math.round(minZoom),
        maxZoom: maxZoom === null ? null : Math.round(maxZoom),
        symbol: normalizeSymbol(item.symbol),
      }
    }),
    showOther: typeof ruleRaw.showOther === 'boolean' ? ruleRaw.showOther : false,
    otherLabel:
      typeof ruleRaw.otherLabel === 'string' && ruleRaw.otherLabel.trim()
        ? ruleRaw.otherLabel.trim()
        : '其他',
    otherSymbol: normalizeSymbol(ruleRaw.otherSymbol),
  }

  let colorizer: ResolvedRasterColorizer | null = null
  if (isRecord(rasterRaw.colorizer)) {
    const cz = rasterRaw.colorizer
    const rawStops = Array.isArray(cz.stops) ? cz.stops.slice(0, 64) : []
    const stops: ResolvedRasterColorStop[] = rawStops
      .filter(isRecord)
      .map((stop) => {
        const val = typeof stop.value === 'number' ? stop.value : Number(stop.value)
        return {
          value: Number.isFinite(val) ? val : 0,
          color: normalizeHexColor(stop.color, '#3B82F6'),
          opacity: clampNumber(stop.opacity, 0, 1, 1),
          label: typeof stop.label === 'string' ? stop.label.trim() : '',
        }
      })
    colorizer = {
      mode: pickEnum(cz.mode, RASTER_COLORIZER_MODES, 'linear'),
      defaultColor: normalizeHexColor(cz.defaultColor, '#000000'),
      defaultOpacity: clampNumber(cz.defaultOpacity, 0, 1, 0),
      stops,
    }
  }

  const raster: ResolvedRasterStyle = {
    opacity:
      typeof rasterRaw.opacity === 'number'
        ? clampNumber(rasterRaw.opacity, 0, 1, defaults.raster.opacity)
        : legacyFillOpacity ?? defaults.raster.opacity,
    scaling: pickEnum(
      rasterRaw.scaling,
      ['near', 'bilinear', 'lanczos'] as const,
      defaults.raster.scaling,
    ),
    colorizer,
  }

  const renderMode = pickEnum(
    src.renderMode,
    ['single', 'categorized', 'graduated', 'rule_based'] as const,
    defaults.renderMode,
  )

  return {
    renderMode,
    point,
    line,
    polygon,
    label,
    categorized,
    graduated,
    ruleBased,
    raster,
  }
}

function cleanSymbol(symbol: GisSymbolOverride | undefined): GisSymbolOverride | undefined {
  if (!symbol) return undefined
  const out: GisSymbolOverride = {}
  if (isHexColor(symbol.fillColor)) out.fillColor = normalizeHexColor(symbol.fillColor, '#3B82F6')
  if (typeof symbol.fillOpacity === 'number' && Number.isFinite(symbol.fillOpacity)) {
    out.fillOpacity = clampNumber(symbol.fillOpacity, 0, 1, 1)
  }
  if (isHexColor(symbol.strokeColor)) out.strokeColor = normalizeHexColor(symbol.strokeColor, '#1D4ED8')
  if (typeof symbol.strokeWidth === 'number' && Number.isFinite(symbol.strokeWidth)) {
    out.strokeWidth = clampNumber(symbol.strokeWidth, 0, 10, 1)
  }
  if (typeof symbol.strokeOpacity === 'number' && Number.isFinite(symbol.strokeOpacity)) {
    out.strokeOpacity = clampNumber(symbol.strokeOpacity, 0, 1, 1)
  }
  if (symbol.dashStyle) out.dashStyle = symbol.dashStyle
  if (typeof symbol.pointSize === 'number' && Number.isFinite(symbol.pointSize)) {
    out.pointSize = clampNumber(symbol.pointSize, 2, 64, 8)
  }
  if (symbol.pointShape) out.pointShape = symbol.pointShape
  if (typeof symbol.rotation === 'number' && Number.isFinite(symbol.rotation)) {
    out.rotation = clampNumber(symbol.rotation, -360, 360, 0)
  }
  if (symbol.fillPattern) out.fillPattern = symbol.fillPattern
  if (isHexColor(symbol.patternColor)) {
    out.patternColor = normalizeHexColor(symbol.patternColor, '#1D4ED8')
  }
  return Object.keys(out).length > 0 ? out : undefined
}

/** 生成提交给控制面的受控样式对象（结构化分组 + 兼容旧版的顶层扁平字段）。 */
export function toGisStylePayload(style: ResolvedGisStyleConfig): GisStyleConfig {
  const labelField = style.label.enabled ? style.label.field.trim() : ''
  const items: GisCategorizedItem[] = style.categorized.items.map((item) => {
    const symbol = cleanSymbol(item.symbol)
    return {
      value: item.value,
      label: item.label.trim() || String(item.value),
      ...(symbol ? { symbol } : {}),
    }
  })
  const breaks: GisGraduatedBreak[] = style.graduated.breaks.map((item) => {
    const symbol = cleanSymbol(item.symbol)
    return {
      min: item.min,
      max: item.max,
      label: item.label.trim() || undefined,
      ...(symbol ? { symbol } : {}),
    }
  })
  const rules: GisStyleRule[] = style.ruleBased.rules.map((rule) => {
    const symbol = cleanSymbol(rule.symbol)
    return {
      name: rule.name.trim() || undefined,
      enabled: rule.enabled,
      ...(rule.filterField.trim()
        ? {
            filterField: rule.filterField.trim(),
            filterOperator: rule.filterOperator,
            filterValue: rule.filterValue,
          }
        : {}),
      ...(rule.minZoom === null ? {} : { minZoom: Math.round(rule.minZoom) }),
      ...(rule.maxZoom === null ? {} : { maxZoom: Math.round(rule.maxZoom) }),
      ...(symbol ? { symbol } : {}),
    }
  })
  const otherCatSymbol = cleanSymbol(style.categorized.otherSymbol)
  const otherGradSymbol = cleanSymbol(style.graduated.otherSymbol)
  const otherRuleSymbol = cleanSymbol(style.ruleBased.otherSymbol)
  const { minZoom: labelMinZoom, maxZoom: labelMaxZoom, ...labelRest } = style.label
  const colorizer: GisRasterColorizer | undefined =
    style.raster.colorizer && style.raster.colorizer.stops.length > 0
      ? {
          mode: style.raster.colorizer.mode,
          defaultColor: normalizeHexColor(style.raster.colorizer.defaultColor, '#000000'),
          defaultOpacity: clampNumber(style.raster.colorizer.defaultOpacity, 0, 1, 0),
          stops: style.raster.colorizer.stops.map((stop) => ({
            value: stop.value,
            color: normalizeHexColor(stop.color, '#3B82F6'),
            opacity: clampNumber(stop.opacity, 0, 1, 1),
            ...(stop.label.trim() ? { label: stop.label.trim() } : {}),
          })),
        }
      : undefined
  return {
    fillColor: style.polygon.fillColor,
    fillOpacity: style.polygon.fillOpacity,
    strokeColor: style.polygon.strokeColor,
    strokeWidth: style.polygon.strokeWidth,
    labelField: labelField || undefined,
    labelColor: style.label.color,
    renderMode: style.renderMode,
    point: {
      ...style.point,
      rotationField: style.point.rotationField.trim() || undefined,
    },
    line: { ...style.line },
    polygon: {
      ...style.polygon,
      patternColor: style.polygon.patternColor.trim()
        ? normalizeHexColor(style.polygon.patternColor, style.polygon.strokeColor)
        : undefined,
    },
    label: {
      ...labelRest,
      field: style.label.field.trim(),
      template: style.label.template.trim() || undefined,
      ...(labelMinZoom === null ? {} : { minZoom: Math.round(labelMinZoom) }),
      ...(labelMaxZoom === null ? {} : { maxZoom: Math.round(labelMaxZoom) }),
    },
    categorized: {
      field: style.categorized.field.trim(),
      items,
      showOther: style.categorized.showOther,
      otherLabel: style.categorized.otherLabel.trim() || '其他',
      ...(otherCatSymbol ? { otherSymbol: otherCatSymbol } : {}),
    },
    graduated: {
      field: style.graduated.field.trim(),
      method: style.graduated.method,
      colorRamp: style.graduated.colorRamp,
      breaks,
      showOther: style.graduated.showOther,
      otherLabel: style.graduated.otherLabel.trim() || '其他',
      ...(otherGradSymbol ? { otherSymbol: otherGradSymbol } : {}),
    },
    ruleBased: {
      rules,
      showOther: style.ruleBased.showOther,
      otherLabel: style.ruleBased.otherLabel.trim() || '其他',
      ...(otherRuleSymbol ? { otherSymbol: otherRuleSymbol } : {}),
    },
    raster: {
      opacity: style.raster.opacity,
      scaling: style.raster.scaling,
      ...(colorizer ? { colorizer } : {}),
    },
  }
}

const GEOMETRY_KEYS = [
  'geometryType',
  'geometry_type',
  'geomType',
  'geom_type',
  'geometry',
  'geometryTypes',
  'geometry_types',
  'layerGeometryType',
  'layer_geometry_type',
  'type',
]

function geometryKindFromText(value: unknown): StyleGeometryKind | null {
  const text = typeof value === 'string' ? value.toLowerCase().replace(/[_\-\s]/g, '') : ''
  if (!text) return null
  if (text.includes('polygon')) return 'polygon'
  if (text.includes('line') || text.includes('curve') || text.includes('arc')) return 'line'
  if (text.includes('point')) return 'point'
  return null
}

function searchGeometryType(value: unknown, depth = 0): StyleGeometryKind | null {
  if (depth > 4 || value === null || value === undefined) return null
  const direct = geometryKindFromText(value)
  if (direct) return direct
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = searchGeometryType(item, depth + 1)
      if (found) return found
    }
    return null
  }
  if (!isRecord(value)) return null
  for (const key of GEOMETRY_KEYS) {
    if (key in value) {
      const found = searchGeometryType(value[key], depth + 1)
      if (found) return found
    }
  }
  for (const [key, child] of Object.entries(value)) {
    const normalizedKey = key.toLowerCase().replace(/[_\-\s]/g, '')
    if (GEOMETRY_KEYS.some((item) => item.toLowerCase().replace(/[_\-\s]/g, '') === normalizedKey)) {
      const found = searchGeometryType(child, depth + 1)
      if (found) return found
    }
    if (child && typeof child === 'object' && depth < 3) {
      const found = searchGeometryType(child, depth + 1)
      if (found) return found
    }
  }
  return null
}

/** 从数据集 metaJson 推断点 / 线 / 面几何类型（无法判断返回 null）。 */
export function detectGeometryType(
  metaJson: unknown,
  category?: AssetCategory | string | null,
): StyleGeometryKind | null {
  if (category && category !== 'vector') return null
  if (typeof metaJson === 'string') {
    try {
      return searchGeometryType(JSON.parse(metaJson))
    } catch {
      return null
    }
  }
  return searchGeometryType(metaJson)
}

export interface MetaFieldInfo {
  name: string
  type: string
}

const NUMERIC_FIELD_TYPE_RE =
  /^(int[248]|float[48]|int|integer|bigint|smallint|tinyint|serial|bigserial|smallserial|numeric|decimal|number|real|float|double|long|short)(\b|$)/

/** 判断字段类型是否为数值类型（PostgreSQL / SQL 类型名）。 */
export function isNumericFieldType(type: string | null | undefined): boolean {
  const text = (type || '').trim().toLowerCase()
  if (!text) return false
  return NUMERIC_FIELD_TYPE_RE.test(text)
}

function fieldInfosFromCandidate(candidate: unknown): MetaFieldInfo[] {
  const out: MetaFieldInfo[] = []
  if (Array.isArray(candidate)) {
    for (const item of candidate) {
      if (typeof item === 'string' && item.trim()) {
        out.push({ name: item.trim(), type: '' })
        continue
      }
      if (!isRecord(item)) continue
      const nameRaw = item.name ?? item.field ?? item.column ?? item.key
      const name = typeof nameRaw === 'string' ? nameRaw.trim() : ''
      if (!name) continue
      const typeRaw =
        item.type ?? item.dataType ?? item.data_type ?? item.sqlType ?? item.columnType ?? item.column_type
      let type = ''
      if (typeof typeRaw === 'string') type = typeRaw.trim()
      else if (isRecord(typeRaw) && typeof typeRaw.name === 'string') type = typeRaw.name.trim()
      out.push({ name, type })
    }
    return out
  }
  if (isRecord(candidate)) {
    for (const [rawName, rawType] of Object.entries(candidate)) {
      const name = rawName.trim()
      if (!name) continue
      let type = ''
      if (typeof rawType === 'string') type = rawType.trim()
      else if (isRecord(rawType)) {
        const nested = rawType.type ?? rawType.dataType ?? rawType.typeName
        if (typeof nested === 'string') type = nested.trim()
      }
      out.push({ name, type })
    }
  }
  return out
}

/** 解析数据集 metaJson 中的字段名与类型（兼容 fields/columns/properties/schema/layer.fields）。 */
export function extractMetaFieldInfos(metaJson: unknown): MetaFieldInfo[] {
  let obj: unknown = metaJson
  if (typeof metaJson === 'string') {
    try {
      obj = JSON.parse(metaJson)
    } catch {
      return []
    }
  }
  if (!isRecord(obj)) return []
  const candidates: unknown[] = [
    obj.fields,
    obj.columns,
    obj.properties,
    obj.schema,
    isRecord(obj.layer) ? obj.layer.fields : undefined,
  ]
  const map = new Map<string, MetaFieldInfo>()
  for (const candidate of candidates) {
    for (const info of fieldInfosFromCandidate(candidate)) {
      if (!map.has(info.name)) map.set(info.name, info)
    }
  }
  return Array.from(map.values())
}

export interface StylePreset {
  id: string
  name: string
  description: string
  focusGroup: StyleGeometryKind | 'label' | 'polygon'
  apply: (style: ResolvedGisStyleConfig) => void
}

export const STYLE_PRESETS: StylePreset[] = [
  {
    id: 'light_admin',
    name: '浅色行政区',
    description: '浅蓝填充配细边界，适合行政区划面',
    focusGroup: 'polygon',
    apply: (style) => {
      style.renderMode = 'single'
      style.polygon = {
        fillColor: '#DBEAFE',
        fillOpacity: 0.35,
        strokeColor: '#2563EB',
        strokeWidth: 1.2,
        strokeOpacity: 0.95,
        strokeDashStyle: 'solid',
        fillPattern: 'solid',
        patternColor: '',
        patternSpacing: 10,
        patternStrokeWidth: 1.2,
      }
    },
  },
  {
    id: 'road_casing',
    name: '道路双线描边',
    description: '暖色主线叠加白色外轮廓，层次更清晰',
    focusGroup: 'line',
    apply: (style) => {
      style.renderMode = 'single'
      style.line = {
        color: '#F59E0B',
        width: 4,
        opacity: 1,
        dashStyle: 'solid',
        lineCap: 'round',
        lineJoin: 'round',
        casingEnabled: true,
        casingColor: '#FFFFFF',
        casingWidth: 2,
      }
    },
  },
  {
    id: 'water_blue',
    name: '水系蓝线',
    description: '蓝色线配圆头端点，适合河流与水系',
    focusGroup: 'line',
    apply: (style) => {
      style.renderMode = 'single'
      style.line = {
        color: '#0EA5E9',
        width: 3,
        opacity: 0.95,
        dashStyle: 'solid',
        lineCap: 'round',
        lineJoin: 'round',
        casingEnabled: false,
        casingColor: '#FFFFFF',
        casingWidth: 1.5,
      }
    },
  },
  {
    id: 'eye_catching_poi',
    name: '醒目兴趣点',
    description: '红色圆点配白色描边，突出重要位置',
    focusGroup: 'point',
    apply: (style) => {
      style.renderMode = 'single'
      style.point = {
        shape: 'circle',
        size: 12,
        fillColor: '#EF4444',
        fillOpacity: 1,
        strokeColor: '#FFFFFF',
        strokeWidth: 2,
        strokeOpacity: 1,
        allowOverlap: true,
        rotation: 0,
        rotationField: '',
      }
    },
  },
  {
    id: 'high_contrast_label',
    name: '高对比标注',
    description: '深色文字配白色光晕，避免标注看不清',
    focusGroup: 'label',
    apply: (style) => {
      style.label.enabled = true
      style.label.color = '#111827'
      style.label.opacity = 1
      style.label.size = 14
      style.label.haloColor = '#FFFFFF'
      style.label.haloRadius = 2.5
      style.label.allowOverlap = false
      style.label.minDistance = 16
    },
  },
]

/** 应用风格预设（原地修改样式对象）。 */
export function applyStylePreset(style: ResolvedGisStyleConfig, presetId: string): StylePreset | null {
  const preset = STYLE_PRESETS.find((item) => item.id === presetId)
  if (!preset) return null
  preset.apply(style)
  return preset
}

/** 按几何类型生成分类/分级图例的默认符号覆盖。 */
export function makeSymbolForColor(
  geometry: StyleGeometryKind | null,
  color: string,
): GisSymbolOverride {
  const normalized = normalizeHexColor(color, '#3B82F6')
  if (geometry === 'line') return { strokeColor: normalized }
  return { fillColor: normalized }
}

/** 读取分类/分级图例的当前主色。 */
export function symbolMainColor(
  symbol: GisSymbolOverride | undefined,
  geometry: StyleGeometryKind | null,
  style: ResolvedGisStyleConfig,
): string {
  if (geometry === 'line') {
    return symbol?.strokeColor || symbol?.fillColor || style.line.color
  }
  if (geometry === 'polygon') {
    return symbol?.fillColor || symbol?.strokeColor || style.polygon.fillColor
  }
  if (geometry === 'point') {
    return symbol?.fillColor || symbol?.strokeColor || style.point.fillColor
  }
  return (
    symbol?.fillColor ||
    symbol?.strokeColor ||
    style.polygon.fillColor ||
    style.point.fillColor
  )
}

/** 更新分类/分级图例的主色（按几何类型写入相应字段）。 */
export function setSymbolMainColor(
  symbol: GisSymbolOverride,
  geometry: StyleGeometryKind | null,
  color: string,
): void {
  const normalized = normalizeHexColor(color, '#3B82F6')
  if (geometry === 'line') {
    symbol.strokeColor = normalized
    if (symbol.fillColor) symbol.fillColor = normalized
    return
  }
  symbol.fillColor = normalized
  if (geometry !== 'point') {
    symbol.strokeColor = normalized
  }
}

/** 分类图例与要素字段值匹配（按字符串比较，兼容数字/布尔）。 */
export function matchCategorizedSymbol(
  value: unknown,
  items: Array<{ value: string | number | boolean; symbol?: GisSymbolOverride }>,
): GisSymbolOverride | undefined {
  if (value === undefined || value === null) return undefined
  const text = String(value)
  const hit = items.find((item) => String(item.value) === text)
  return hit?.symbol
}

/** 判断数值是否落在分级区间内（左闭右开，末段包含右端点）。 */
export function matchGraduatedBreak(
  value: unknown,
  breaks: Array<{ min: number | null; max: number | null; symbol?: GisSymbolOverride }>,
  isLast: boolean,
): GisSymbolOverride | undefined {
  const num = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(num)) return undefined
  for (let i = 0; i < breaks.length; i += 1) {
    const br = breaks[i]
    if (!br) continue
    const minOk = br.min === null || br.min === undefined || num >= br.min
    const maxOk =
      br.max === null || br.max === undefined
        ? true
        : i === breaks.length - 1 || isLast
          ? num <= br.max
          : num < br.max
    if (minOk && maxOk) return br.symbol
  }
  return undefined
}

export function matchRuleBasedSymbol(
  getFieldValue: (field: string) => unknown,
  zoom: number | null | undefined,
  ruleBased: ResolvedRuleBasedStyle,
): GisSymbolOverride | undefined {
  for (const rule of ruleBased.rules) {
    if (!rule.enabled) continue
    if (zoom !== null && zoom !== undefined && Number.isFinite(zoom)) {
      if (rule.minZoom !== null && zoom < rule.minZoom) continue
      if (rule.maxZoom !== null && zoom > rule.maxZoom) continue
    }
    const field = rule.filterField.trim()
    if (!field) return rule.symbol
    const actual = getFieldValue(field)
    const target = rule.filterValue
    let matched = false
    switch (rule.filterOperator) {
      case 'eq':
        matched = actual !== undefined && actual !== null && String(actual) === String(target)
        break
      case 'ne':
        matched = actual === undefined || actual === null || String(actual) !== String(target)
        break
      case 'gt': {
        const a = Number(actual)
        const b = Number(target)
        matched = Number.isFinite(a) && Number.isFinite(b) && a > b
        break
      }
      case 'gte': {
        const a = Number(actual)
        const b = Number(target)
        matched = Number.isFinite(a) && Number.isFinite(b) && a >= b
        break
      }
      case 'lt': {
        const a = Number(actual)
        const b = Number(target)
        matched = Number.isFinite(a) && Number.isFinite(b) && a < b
        break
      }
      case 'lte': {
        const a = Number(actual)
        const b = Number(target)
        matched = Number.isFinite(a) && Number.isFinite(b) && a <= b
        break
      }
      case 'in': {
        const list = Array.isArray(target) ? target : [target]
        matched =
          actual !== undefined &&
          actual !== null &&
          list.some((item) => String(item) === String(actual))
        break
      }
      default:
        matched = false
    }
    if (matched) return rule.symbol
  }
  return ruleBased.showOther ? ruleBased.otherSymbol : undefined
}

const TEMPLATE_PLACEHOLDER_RE = /\{([^}]+)\}/g

/** 使用要素属性值填充标注拼接模板（如 `{name} ({code})`）。 */
export function formatLabelTemplate(
  template: string,
  getFieldValue: (field: string) => unknown,
): string {
  return template.replace(TEMPLATE_PLACEHOLDER_RE, (_match, rawField: string) => {
    const field = String(rawField).trim()
    if (!field) return ''
    const val = getFieldValue(field)
    if (val === undefined || val === null) return ''
    return String(val)
  })
}

export function defaultLabelPlacement(geometry: StyleGeometryKind | null): 'point' | 'line' | 'interior' {
  if (geometry === 'line') return 'line'
  if (geometry === 'polygon') return 'interior'
  return 'point'
}

const STYLE_FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/
const FIELD_NAME_HINT = '字段名只能以字母或下划线开头，且只包含字母、数字和下划线，最多 64 个字符'

/** 校验样式配置，返回面向用户的自然语言错误（无错误返回 null）。 */
export function validateGisStyle(style: ResolvedGisStyleConfig, rasterOnly: boolean): string | null {
  const checkColor = (value: string, label: string) => {
    if (!isHexColor(value)) return `${label}格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
    return null
  }
  if (rasterOnly) {
    if (!Number.isFinite(style.raster.opacity) || style.raster.opacity < 0 || style.raster.opacity > 1) {
      return '影像不透明度需在 0 到 1 之间'
    }
    if (style.raster.colorizer) {
      const cz = style.raster.colorizer
      if (cz.defaultColor && !isHexColor(cz.defaultColor)) {
        return '无数据默认颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色'
      }
      if (!Array.isArray(cz.stops) || cz.stops.length < 2 || cz.stops.length > 64) {
        return '伪彩色色带需要 2 到 64 个颜色断点'
      }
      for (let i = 0; i < cz.stops.length; i += 1) {
        const stop = cz.stops[i]
        if (!Number.isFinite(stop.value)) {
          return `第 ${i + 1} 个色带断点的数值不正确，请填写数字`
        }
        if (i > 0 && stop.value <= cz.stops[i - 1].value) {
          return `第 ${i + 1} 个色带断点的数值必须大于上一个（需严格递增）`
        }
        if (!isHexColor(stop.color)) {
          return `第 ${i + 1} 个色带断点的颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
        }
      }
    }
    return null
  }

  const pointColorErr =
    checkColor(style.point.fillColor, '点填充颜色') ||
    checkColor(style.point.strokeColor, '点描边颜色')
  if (pointColorErr) return pointColorErr
  const lineColorErr =
    checkColor(style.line.color, '线颜色') ||
    checkColor(style.line.casingColor, '道路外轮廓颜色')
  if (lineColorErr) return lineColorErr
  const polygonColorErr =
    checkColor(style.polygon.fillColor, '面填充颜色') ||
    checkColor(style.polygon.strokeColor, '面边界颜色')
  if (polygonColorErr) return polygonColorErr
  if (style.polygon.patternColor && !isHexColor(style.polygon.patternColor)) {
    return '面填充图案颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色'
  }
  const labelColorErr =
    checkColor(style.label.color, '文字颜色') ||
    checkColor(style.label.haloColor, '文字光晕颜色')
  if (labelColorErr) return labelColorErr

  if (style.label.enabled) {
    const field = style.label.field.trim()
    const template = style.label.template.trim()
    if (!field && !template) return '启用文字标注后，请选择标注字段或填写拼接模板'
    if (field) {
      if (field.length > 64) return '标注字段名称不能超过 64 个字符'
      if (!STYLE_FIELD_RE.test(field)) return `标注${FIELD_NAME_HINT}`
    }
    if (template) {
      if (template.length > 120) return '标注拼接模板不能超过 120 个字符'
      const matches = [...template.matchAll(/\{([^}]*)\}/g)]
      for (const m of matches) {
        const placeholderField = (m[1] || '').trim()
        if (!STYLE_FIELD_RE.test(placeholderField)) {
          return `标注模板中的占位符 {${placeholderField}} 格式不正确，${FIELD_NAME_HINT}`
        }
      }
    }
    if (style.label.minZoom !== null && style.label.maxZoom !== null && style.label.minZoom > style.label.maxZoom) {
      return '标注的最小显示层级不能大于最大显示层级'
    }
  }

  if (style.renderMode === 'categorized') {
    const field = style.categorized.field.trim()
    if (!field) return '请选择分类字段，再点击「生成图例」'
    if (!STYLE_FIELD_RE.test(field)) return `分类${FIELD_NAME_HINT}`
    if (style.categorized.items.length === 0) return '请先点击「生成图例」生成分类图例'
    for (let i = 0; i < style.categorized.items.length; i += 1) {
      const item = style.categorized.items[i]
      const color = symbolMainColor(item.symbol, null, style)
      if (!isHexColor(color)) return `第 ${i + 1} 行图例颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
      if (item.symbol?.strokeColor && !isHexColor(item.symbol.strokeColor)) {
        return `第 ${i + 1} 行图例描边颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
      }
      if (String(item.value).length > 200) {
        return `第 ${i + 1} 行取值太长了，请控制在 200 个字符以内`
      }
    }
    if (style.categorized.otherSymbol.fillColor && !isHexColor(style.categorized.otherSymbol.fillColor)) {
      return '「其他」图例颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色'
    }
  }

  if (style.renderMode === 'graduated') {
    const field = style.graduated.field.trim()
    if (!field) return '请选择数值字段，再点击「生成区间」'
    if (!STYLE_FIELD_RE.test(field)) return `分级${FIELD_NAME_HINT}`
    if (style.graduated.breaks.length === 0) return '请先点击「生成区间」生成分级区间'
    for (let i = 0; i < style.graduated.breaks.length; i += 1) {
      const br = style.graduated.breaks[i]
      if (br.min === null && br.max === null) {
        return `第 ${i + 1} 个区间至少需要填写最小值或最大值`
      }
      if (br.min !== null && br.max !== null && br.min > br.max) {
        return `第 ${i + 1} 个区间的最小值不能大于最大值`
      }
      const color = symbolMainColor(br.symbol, null, style)
      if (!isHexColor(color)) return `第 ${i + 1} 个区间颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
    }
    if (style.graduated.otherSymbol.fillColor && !isHexColor(style.graduated.otherSymbol.fillColor)) {
      return '「其他」图例颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色'
    }
  }

  if (style.renderMode === 'rule_based') {
    const rules = style.ruleBased.rules
    if (rules.length > 64) return '规则数量不能超过 64 条'
    const enabledRules = rules.filter((r) => r.enabled)
    if (enabledRules.length === 0) return '规则渲染至少需要 1 条已启用的规则'
    for (let i = 0; i < rules.length; i += 1) {
      const rule = rules[i]
      const field = rule.filterField.trim()
      if (field && !STYLE_FIELD_RE.test(field)) {
        return `第 ${i + 1} 条规则的${FIELD_NAME_HINT}`
      }
      if (field && rule.filterOperator === 'in') {
        const list = Array.isArray(rule.filterValue) ? rule.filterValue : []
        if (list.length === 0 || list.length > 50) {
          return `第 ${i + 1} 条规则使用「包含于」条件时，请填写 1 到 50 个取值`
        }
      }
      if (rule.minZoom !== null && rule.maxZoom !== null && rule.minZoom > rule.maxZoom) {
        return `第 ${i + 1} 条规则的最小缩放层级不能大于最大缩放层级`
      }
      if (rule.symbol?.fillColor && !isHexColor(rule.symbol.fillColor)) {
        return `第 ${i + 1} 条规则的填充颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
      }
      if (rule.symbol?.strokeColor && !isHexColor(rule.symbol.strokeColor)) {
        return `第 ${i + 1} 条规则的描边颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色`
      }
    }
    if (style.ruleBased.otherSymbol.fillColor && !isHexColor(style.ruleBased.otherSymbol.fillColor)) {
      return '「其他」规则颜色格式不正确，请填写 #RRGGBB 格式的十六进制颜色'
    }
  }

  return null
}
