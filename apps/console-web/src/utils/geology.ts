import type { BboxTuple } from '@/types/domain'
import type {
  GeologyBorehole,
  GeologyBoreholeStratum,
  GeologyBoreholesData,
  GeologyDisplayMode,
  GeologyEnuBbox,
  GeologyFillMode,
  GeologyLayerOverride,
  GeologyManifest,
  GeologyManifestStratum,
  GeologyOrigin,
  GeologyResolvedStratumStyle,
  GeologyRule,
  GeologyScheme,
  GeologySchemePayload,
  GeologyStratumSummary,
  GeologyStyleConfig,
  GeologyTexture,
  GeologyTextureType,
  GeologyValidateResult,
  GeologyValidationIssue,
} from '@/types/geology'

type UnknownRecord = Record<string, unknown>

export const GEOLOGY_FILL_MODES: GeologyFillMode[] = ['solid', 'texture', 'tinted_texture']
export const GEOLOGY_TEXTURE_TYPES: GeologyTextureType[] = ['color_texture', 'pattern_mask']
export const GEOLOGY_INTERPOLATIONS = ['kriging', 'rbf', 'idw'] as const
export const GEOLOGY_TEMPLATE_FORMATS = ['zip', 'xlsx', 'csv'] as const

/** 地质模型兜底调色板：高区分度、与内置 19 种岩性纯色错开，用于方案未命中的新地层。 */
export const GEOLOGY_FALLBACK_PALETTE = [
  '#E85D75',
  '#F59E0B',
  '#10B981',
  '#3B82F6',
  '#8B5CF6',
  '#EC4899',
  '#14B8A6',
  '#F97316',
  '#84CC16',
  '#06B6D4',
  '#A855F7',
  '#EF4444',
  '#22C55E',
  '#0EA5E9',
  '#D946EF',
  '#EAB308',
  '#64748B',
  '#F472B6',
]

/**
 * 与 V8 内置「标准地质纯色方案」一致的 19 条岩性规则。
 * 仅用于公开匿名浏览（无法读取管理端方案接口）或方案加载失败时的兜底；
 * 有权限或图层 styleJson / manifest 内联方案时，优先使用服务端下发的真实规则。
 */
export const BUILTIN_FALLBACK_RULES: GeologyRule[] = [
  ['fill', ['填土', '素填土', '杂填土', '回填土'], '#C8A97E', 0.9],
  ['clay', ['粘土', '黏土', '重粉质粘土'], '#B88652', 0.85],
  ['silty_clay', ['粉质粘土', '粉质黏土', '亚粘土'], '#C99E67', 0.85],
  ['silt', ['粉土', '亚砂土'], '#D6B97A', 0.85],
  ['fine_sand', ['细砂', '粉细砂', '粉砂'], '#E6CA7A', 0.88],
  ['medium_sand', ['中砂', '中粗砂', '粗砂'], '#DFB958', 0.88],
  ['gravel', ['卵石', '砾石', '圆砾', '角砾', '碎石'], '#A89B8C', 0.92],
  ['loess', ['黄土', '湿陷性黄土'], '#DEC26A', 0.88],
  ['peat', ['泥炭', '淤泥', '淤泥质土', '腐殖土'], '#5C5346', 0.82],
  ['mudstone', ['泥岩', '泥质粉砂岩', '粉砂质泥岩'], '#8A7E72', 0.85],
  ['shale', ['页岩', '碳质页岩'], '#6D7782', 0.8],
  ['sandstone', ['砂岩', '细砂岩', '中砂岩', '粗砂岩'], '#C68D55', 0.86],
  ['conglomerate', ['砾岩', '砂砾岩'], '#A3734E', 0.9],
  ['limestone', ['灰岩', '石灰岩', '泥灰岩'], '#7BA2BE', 0.78],
  ['dolomite', ['白云岩', '白云质灰岩'], '#8BA9B5', 0.78],
  ['granite', ['花岗岩', '花岗闪长岩'], '#C27B74', 0.75],
  ['basalt', ['玄武岩', '辉绿岩', '安山岩'], '#4A5568', 0.76],
  ['gneiss', ['片麻岩', '片岩', '变质岩'], '#9E82A1', 0.8],
  ['coal', ['煤', '煤层', '无烟煤', '烟煤', '褐煤'], '#2D3748', 0.72],
].map(([lithologyCode, keywords, color, roughness]) => ({
  stratumCode: null,
  lithologyCode: String(lithologyCode),
  matchKeywords: keywords as string[],
  fillMode: 'solid' as const,
  color: String(color),
  textureId: null,
  uvScale: 1,
  opacity: 1,
  roughness: Number(roughness),
}))

export const DEFAULT_GEOLOGY_STYLE: GeologyStyleConfig = {
  schemeId: null,
  displayMode: 'scheme',
  verticalExaggeration: 1,
  layerOverrides: {},
}

const HEX_COLOR_RE = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/

export function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function text(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return fallback
}

function textOrNull(value: unknown): string | null {
  const result = text(value)
  return result || null
}

function finiteNumber(value: unknown, fallback: number): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return fallback
}

function finiteNumberOrNull(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function firstDefined(source: UnknownRecord, keys: string[]): unknown {
  for (const key of keys) {
    if (source[key] !== undefined && source[key] !== null) return source[key]
  }
  return undefined
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

export function isHexColor(value: unknown): value is string {
  return typeof value === 'string' && HEX_COLOR_RE.test(value.trim())
}

export function normalizeHexColor(value: unknown, fallback = '#C8A97E'): string {
  if (typeof value !== 'string') return fallback
  const trimmed = value.trim()
  if (!HEX_COLOR_RE.test(trimmed)) return fallback
  if (trimmed.length === 4) {
    return `#${trimmed[1]}${trimmed[1]}${trimmed[2]}${trimmed[2]}${trimmed[3]}${trimmed[3]}`.toUpperCase()
  }
  return trimmed.toUpperCase()
}

function normalizeFillMode(value: unknown): GeologyFillMode {
  return value === 'texture' || value === 'tinted_texture' || value === 'solid'
    ? value
    : 'solid'
}

function normalizeTextureType(value: unknown): GeologyTextureType {
  return value === 'color_texture' ? 'color_texture' : 'pattern_mask'
}

function normalizeDisplayMode(value: unknown): GeologyDisplayMode {
  return value === 'solid' ? 'solid' : 'scheme'
}

/* -------------------------------------------------------------------------- */
/* 管理端：贴图 / 方案 / 样式                                                   */
/* -------------------------------------------------------------------------- */

export function normalizeGeologyTexture(raw: unknown): GeologyTexture {
  const source = isRecord(raw) ? raw : {}
  const id = finiteNumber(firstDefined(source, ['id', 'textureId']), 0)
  const objectKey = textOrNull(firstDefined(source, ['objectKey', 'object_key', 'key']))
  const previewUrl = textOrNull(
    firstDefined(source, ['previewUrl', 'preview_url', 'url', 'textureUrl', 'texture_url']),
  )
  return {
    id,
    tenantId: finiteNumberOrNull(firstDefined(source, ['tenantId', 'tenant_id'])),
    code: text(firstDefined(source, ['code', 'textureCode']), `texture-${id}`),
    name: text(firstDefined(source, ['name', 'textureName']), `贴图 #${id}`),
    lithologyCode: text(firstDefined(source, ['lithologyCode', 'lithology_code', 'lithology'])),
    isBuiltin: Boolean(firstDefined(source, ['isBuiltin', 'is_builtin', 'builtin'])),
    textureType: normalizeTextureType(firstDefined(source, ['textureType', 'texture_type'])),
    objectKey,
    previewUrl,
    svgPattern: textOrNull(firstDefined(source, ['svgPattern', 'svg_pattern'])),
    defaultUvScale: Math.max(
      0.001,
      finiteNumber(firstDefined(source, ['defaultUvScale', 'default_uv_scale']), 1),
    ),
    createdAt: textOrNull(firstDefined(source, ['createdAt', 'created_at'])),
  }
}

export function normalizeGeologyRule(raw: unknown): GeologyRule {
  const source = isRecord(raw) ? raw : {}
  const keywordsRaw = firstDefined(source, ['matchKeywords', 'match_keywords', 'keywords'])
  let matchKeywords: string[] = []
  if (Array.isArray(keywordsRaw)) {
    matchKeywords = keywordsRaw.map((item) => text(item)).filter(Boolean)
  } else if (typeof keywordsRaw === 'string') {
    matchKeywords = keywordsRaw
      .split(/[,，;；\n]/)
      .map((item) => item.trim())
      .filter(Boolean)
  }
  return {
    stratumCode: textOrNull(firstDefined(source, ['stratumCode', 'stratum_code'])),
    lithologyCode: textOrNull(firstDefined(source, ['lithologyCode', 'lithology_code'])),
    matchKeywords,
    fillMode: normalizeFillMode(firstDefined(source, ['fillMode', 'fill_mode'])),
    color: normalizeHexColor(firstDefined(source, ['color', 'fillColor']), '#C8A97E'),
    textureId: finiteNumberOrNull(firstDefined(source, ['textureId', 'texture_id'])),
    uvScale: Math.max(0.001, finiteNumber(firstDefined(source, ['uvScale', 'uv_scale']), 1)),
    opacity: clamp(finiteNumber(firstDefined(source, ['opacity']), 1), 0, 1),
    roughness: clamp(finiteNumber(firstDefined(source, ['roughness']), 0.85), 0, 1),
  }
}

export function normalizeGeologyRules(raw: unknown): GeologyRule[] {
  let list: unknown = raw
  if (typeof raw === 'string') {
    try {
      list = JSON.parse(raw)
    } catch {
      list = []
    }
  }
  if (isRecord(list)) {
    list = firstDefined(list, ['rules', 'rulesJson', 'rules_json', 'list']) ?? []
  }
  if (!Array.isArray(list)) return []
  return list.filter((item) => isRecord(item)).map((item) => normalizeGeologyRule(item))
}

export function normalizeGeologyScheme(raw: unknown): GeologyScheme {
  const source = isRecord(raw) ? raw : {}
  const id = finiteNumber(firstDefined(source, ['id', 'schemeId']), 0)
  const rawRules = firstDefined(source, ['rules', 'rulesJson', 'rules_json'])
  return {
    id,
    tenantId: finiteNumberOrNull(firstDefined(source, ['tenantId', 'tenant_id'])),
    name: text(firstDefined(source, ['name', 'schemeName']), `方案 #${id}`),
    description: text(firstDefined(source, ['description', 'desc'])),
    isBuiltin: Boolean(firstDefined(source, ['isBuiltin', 'is_builtin', 'builtin'])),
    isDefault: Boolean(firstDefined(source, ['isDefault', 'is_default', 'default'])),
    rules: normalizeGeologyRules(rawRules),
    createdAt: textOrNull(firstDefined(source, ['createdAt', 'created_at'])),
    updatedAt: textOrNull(firstDefined(source, ['updatedAt', 'updated_at'])),
  }
}

export function normalizeGeologySchemePayload(scheme: GeologyScheme): GeologySchemePayload {
  return {
    name: scheme.name.trim(),
    description: scheme.description.trim(),
    isDefault: Boolean(scheme.isDefault),
    rules: scheme.rules.map((rule) => ({
      stratumCode: rule.stratumCode?.trim() || null,
      lithologyCode: rule.lithologyCode?.trim() || null,
      matchKeywords: rule.matchKeywords.map((item) => item.trim()).filter(Boolean),
      fillMode: normalizeFillMode(rule.fillMode),
      color: normalizeHexColor(rule.color),
      textureId: rule.textureId ?? null,
      uvScale: Math.max(0.001, finiteNumber(rule.uvScale, 1)),
      opacity: clamp(finiteNumber(rule.opacity, 1), 0, 1),
      roughness: clamp(finiteNumber(rule.roughness, 0.85), 0, 1),
    })),
  }
}

export function normalizeGeologyLayerOverride(raw: unknown): GeologyLayerOverride {
  const source = isRecord(raw) ? raw : {}
  const fillModeRaw = firstDefined(source, ['fillMode', 'fill_mode'])
  return {
    fillMode:
      fillModeRaw === 'solid' || fillModeRaw === 'texture' || fillModeRaw === 'tinted_texture'
        ? fillModeRaw
        : null,
    color: isHexColor(firstDefined(source, ['color', 'fillColor']))
      ? normalizeHexColor(firstDefined(source, ['color', 'fillColor']))
      : null,
    textureId: finiteNumberOrNull(firstDefined(source, ['textureId', 'texture_id'])),
    uvScale:
      firstDefined(source, ['uvScale', 'uv_scale']) === undefined
        ? null
        : Math.max(0.001, finiteNumber(firstDefined(source, ['uvScale', 'uv_scale']), 1)),
    opacity:
      firstDefined(source, ['opacity']) === undefined
        ? null
        : clamp(finiteNumber(firstDefined(source, ['opacity']), 1), 0, 1),
    visible:
      typeof firstDefined(source, ['visible']) === 'boolean'
        ? Boolean(firstDefined(source, ['visible']))
        : null,
  }
}

/** 宽容解析 `styleJson`（字符串或对象）→ 归一化地质样式。 */
export function normalizeGeologyStyle(raw: unknown): GeologyStyleConfig {
  let source: unknown = raw
  if (typeof raw === 'string') {
    try {
      source = JSON.parse(raw)
    } catch {
      source = null
    }
  }
  if (!isRecord(source)) return { ...DEFAULT_GEOLOGY_STYLE, layerOverrides: {} }
  const overridesRaw = firstDefined(source, ['layerOverrides', 'layer_overrides', 'overrides'])
  const overrides: Record<string, GeologyLayerOverride> = {}
  if (isRecord(overridesRaw)) {
    for (const [key, value] of Object.entries(overridesRaw)) {
      if (!key.trim() || !isRecord(value)) continue
      overrides[key.trim()] = normalizeGeologyLayerOverride(value)
    }
  }
  return {
    schemeId: finiteNumberOrNull(firstDefined(source, ['schemeId', 'scheme_id'])),
    displayMode: normalizeDisplayMode(firstDefined(source, ['displayMode', 'display_mode'])),
    verticalExaggeration: Math.max(
      0.1,
      finiteNumber(firstDefined(source, ['verticalExaggeration', 'vertical_exaggeration']), 1),
    ),
    layerOverrides: overrides,
  }
}

/* -------------------------------------------------------------------------- */
/* 质检响应                                                                     */
/* -------------------------------------------------------------------------- */

function normalizeIssue(raw: unknown): GeologyValidationIssue | null {
  if (typeof raw === 'string' && raw.trim()) {
    return { code: '', table: '', row: null, holeId: '', field: '', message: raw.trim() }
  }
  if (!isRecord(raw)) return null
  const message = text(
    firstDefined(raw, ['message', 'msg', 'error', 'description', 'detail']),
  )
  if (!message) return null
  return {
    code: text(firstDefined(raw, ['code', 'errorCode'])),
    table: text(firstDefined(raw, ['table', 'sheet'])),
    row: finiteNumberOrNull(firstDefined(raw, ['row', 'rowNumber', 'line'])),
    holeId: text(firstDefined(raw, ['holeId', 'hole_id'])),
    field: text(firstDefined(raw, ['field', 'column'])),
    message,
  }
}

function normalizeIssueList(raw: unknown): GeologyValidationIssue[] {
  if (!Array.isArray(raw)) return []
  return raw.map(normalizeIssue).filter((item): item is GeologyValidationIssue => Boolean(item))
}

function normalizeStratumSummary(raw: unknown): GeologyStratumSummary | null {
  if (!isRecord(raw)) return null
  const stratumCode = text(firstDefined(raw, ['stratumCode', 'stratum_code', 'code']))
  const stratumName = text(firstDefined(raw, ['stratumName', 'stratum_name', 'name']))
  if (!stratumCode && !stratumName) return null
  return {
    stratumCode: stratumCode || stratumName,
    stratumName: stratumName || stratumCode,
    lithologyCode: textOrNull(firstDefined(raw, ['lithologyCode', 'lithology_code'])),
    occurrenceCount: finiteNumber(firstDefined(raw, ['occurrenceCount', 'occurrence_count']), 0),
    boreholeCount: finiteNumber(firstDefined(raw, ['boreholeCount', 'borehole_count']), 0),
    avgThickness: finiteNumber(firstDefined(raw, ['avgThickness', 'avg_thickness']), 0),
    minTopDepth: finiteNumber(firstDefined(raw, ['minTopDepth', 'min_top_depth']), 0),
    maxBottomDepth: finiteNumber(firstDefined(raw, ['maxBottomDepth', 'max_bottom_depth']), 0),
  }
}

/** 宽容解析 `POST /api/v1/admin/geology/validate` 响应。 */
export function normalizeGeologyValidateResult(raw: unknown): GeologyValidateResult {
  const source = isRecord(raw) ? raw : {}
  const errors = normalizeIssueList(
    firstDefined(source, ['errors', 'errorList', 'error_list', 'issues']),
  )
  const warnings = normalizeIssueList(
    firstDefined(source, ['warnings', 'warningList', 'warning_list']),
  )
  // 兼容个别后端把 error/warning 混在 issues 中的情况
  if (errors.length === 0 && Array.isArray(source.issues)) {
    for (const issue of source.issues) {
      if (!isRecord(issue)) continue
      const level = text(firstDefined(issue, ['level', 'severity', 'type'])).toLowerCase()
      if (level === 'warning' || level === 'warn') {
        const normalized = normalizeIssue(issue)
        if (normalized) warnings.push(normalized)
      }
    }
  }
  const strataRaw = firstDefined(source, ['strataSummary', 'strata_summary', 'strata', 'layers'])
  const strataSummary = Array.isArray(strataRaw)
    ? strataRaw
        .map(normalizeStratumSummary)
        .filter((item): item is GeologyStratumSummary => Boolean(item))
    : []
  const validRaw = firstDefined(source, ['valid', 'passed', 'ok'])
  const valid = typeof validRaw === 'boolean' ? validRaw && errors.length === 0 : errors.length === 0
  const rawStrata = Array.isArray(strataRaw) ? strataRaw.filter(isRecord) : []
  // 部分实现仅在 strataSummary 中返回 occurrenceCount / avgThickness；此处原样保留即可。
  void rawStrata
  return {
    valid,
    srid: finiteNumberOrNull(firstDefined(source, ['srid'])),
    crsName: text(firstDefined(source, ['crsName', 'crs_name'])),
    sourceFormat: text(firstDefined(source, ['sourceFormat', 'source_format'])),
    boreholeCount: finiteNumber(
      firstDefined(source, ['boreholeCount', 'borehole_count', 'holeCount', 'hole_count']),
      0,
    ),
    strataRowCount: finiteNumber(
      firstDefined(source, ['strataRowCount', 'strata_row_count', 'layerCount']),
      0,
    ),
    stratumCount: finiteNumber(
      firstDefined(source, ['stratumCount', 'stratum_count', 'layerTypeCount']),
      strataSummary.length,
    ),
    minX: finiteNumberOrNull(firstDefined(source, ['minX', 'min_x'])),
    minY: finiteNumberOrNull(firstDefined(source, ['minY', 'min_y'])),
    maxX: finiteNumberOrNull(firstDefined(source, ['maxX', 'max_x'])),
    maxY: finiteNumberOrNull(firstDefined(source, ['maxY', 'max_y'])),
    minElevation: finiteNumberOrNull(firstDefined(source, ['minElevation', 'min_elevation'])),
    maxElevation: finiteNumberOrNull(firstDefined(source, ['maxElevation', 'max_elevation'])),
    maxDepth: finiteNumberOrNull(firstDefined(source, ['maxDepth', 'max_depth'])),
    errors,
    warnings,
    strataSummary,
    raw,
  }
}

/* -------------------------------------------------------------------------- */
/* 产物 manifest / boreholes 归一化                                             */
/* -------------------------------------------------------------------------- */

function normalizeOrigin(raw: unknown): { origin: GeologyOrigin; valid: boolean } {
  if (Array.isArray(raw) && raw.length >= 3) {
    const lng = finiteNumber(raw[0], NaN)
    const lat = finiteNumber(raw[1], NaN)
    const alt = finiteNumber(raw[2], 0)
    if (Number.isFinite(lng) && Number.isFinite(lat)) {
      return { origin: { lng, lat, alt }, valid: true }
    }
  }
  if (isRecord(raw)) {
    const lng = finiteNumberOrNull(
      firstDefined(raw, ['lng', 'lon', 'longitude', 'x', 'east']),
    )
    const lat = finiteNumberOrNull(
      firstDefined(raw, ['lat', 'latitude', 'y', 'north']),
    )
    const alt = finiteNumberOrNull(
      firstDefined(raw, ['alt', 'elevation', 'height', 'z', 'up']),
    )
    if (lng !== null && lat !== null) {
      return { origin: { lng, lat, alt: alt ?? 0 }, valid: true }
    }
  }
  return { origin: { lng: 0, lat: 0, alt: 0 }, valid: false }
}

function normalizeBboxWgs84(raw: unknown): BboxTuple | null {
  if (Array.isArray(raw) && raw.length >= 4) {
    const values = raw.slice(0, 4).map((item) => finiteNumberOrNull(item))
    if (values.every((value): value is number => value !== null)) {
      const [a, b, c, d] = values
      return [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)]
    }
  }
  if (isRecord(raw)) {
    const west = finiteNumberOrNull(
      firstDefined(raw, ['west', 'minLng', 'min_lng', 'minLongitude', 'left']),
    )
    const south = finiteNumberOrNull(
      firstDefined(raw, ['south', 'minLat', 'min_lat', 'minLatitude', 'bottom']),
    )
    const east = finiteNumberOrNull(
      firstDefined(raw, ['east', 'maxLng', 'max_lng', 'maxLongitude', 'right']),
    )
    const north = finiteNumberOrNull(
      firstDefined(raw, ['north', 'maxLat', 'max_lat', 'maxLatitude', 'top']),
    )
    if (west !== null && south !== null && east !== null && north !== null) {
      return [Math.min(west, east), Math.min(south, north), Math.max(west, east), Math.max(south, north)]
    }
  }
  return null
}

function normalizeBboxEnu(raw: unknown): GeologyEnuBbox | null {
  if (Array.isArray(raw) && raw.length >= 6) {
    const values = raw.slice(0, 6).map((item) => finiteNumberOrNull(item))
    if (values.every((value): value is number => value !== null)) {
      // 约定 [minX, minY, minZ, maxX, maxY, maxZ]；若明显首尾反序则自动纠正
      let [minX, minY, minZ, maxX, maxY, maxZ] = values
      if (minX > maxX) [minX, maxX] = [maxX, minX]
      if (minY > maxY) [minY, maxY] = [maxY, minY]
      if (minZ > maxZ) [minZ, maxZ] = [maxZ, minZ]
      return { minX, maxX, minY, maxY, minZ, maxZ }
    }
  }
  if (isRecord(raw)) {
    const nested = firstDefined(raw, ['enu', 'local', 'localEnu', 'local_enu'])
    if (nested && nested !== raw) {
      const parsed = normalizeBboxEnu(nested)
      if (parsed) return parsed
    }
    const minX = finiteNumberOrNull(firstDefined(raw, ['minX', 'min_x', 'minEast', 'min_east']))
    const maxX = finiteNumberOrNull(firstDefined(raw, ['maxX', 'max_x', 'maxEast', 'max_east']))
    const minY = finiteNumberOrNull(firstDefined(raw, ['minY', 'min_y', 'minUp', 'min_up']))
    const maxY = finiteNumberOrNull(firstDefined(raw, ['maxY', 'max_y', 'maxUp', 'max_up']))
    const minZ = finiteNumberOrNull(firstDefined(raw, ['minZ', 'min_z', 'minNorth', 'min_north']))
    const maxZ = finiteNumberOrNull(firstDefined(raw, ['maxZ', 'max_z', 'maxNorth', 'max_north']))
    if (
      minX !== null &&
      maxX !== null &&
      minY !== null &&
      maxY !== null &&
      minZ !== null &&
      maxZ !== null
    ) {
      return {
        minX: Math.min(minX, maxX),
        maxX: Math.max(minX, maxX),
        minY: Math.min(minY, maxY),
        maxY: Math.max(minY, maxY),
        minZ: Math.min(minZ, maxZ),
        maxZ: Math.max(minZ, maxZ),
      }
    }
  }
  return null
}

/** 解析相对产物路径（GLB / JSON）为绝对 URL。 */
export function resolveGeologyAssetUrl(baseUrl: string, relativePath: string): string {
  const rel = (relativePath || '').trim()
  if (!rel) return ''
  if (/^(https?:)?\/\//i.test(rel) || /^data:/i.test(rel) || /^blob:/i.test(rel)) return rel
  try {
    const origin = typeof window !== 'undefined' ? window.location.origin : 'http://localhost'
    const base = new URL(baseUrl || '/', origin)
    return new URL(rel, base).toString()
  } catch {
    return rel
  }
}

export function geologyManifestBase(manifestUrl: string): string {
  const clean = (manifestUrl || '').trim()
  if (!clean) return ''
  return clean.split('?')[0].replace(/\/manifest\.json\/?$/i, '/')
}

export function normalizeGeologyManifest(
  raw: unknown,
  manifestUrl = '',
): GeologyManifest {
  const source = isRecord(raw) ? raw : {}
  const originCandidate = firstDefined(source, [
    'origin',
    'geoOrigin',
    'geo_origin',
    'anchor',
    'geographicOrigin',
  ])
  let { origin, valid: originValid } = normalizeOrigin(originCandidate)
  if (!originValid) {
    const fallback = normalizeOrigin({
      lng: firstDefined(source, ['originLng', 'origin_lng', 'lng', 'longitude']),
      lat: firstDefined(source, ['originLat', 'origin_lat', 'lat', 'latitude']),
      alt: firstDefined(source, ['originAlt', 'origin_alt', 'alt', 'elevation']),
    })
    if (fallback.valid) {
      origin = fallback.origin
      originValid = true
    }
  }

  const bboxRaw = firstDefined(source, ['bbox', 'bounds', 'extent'])
  let bboxWgs84 =
    normalizeBboxWgs84(
      firstDefined(source, ['bboxWgs84', 'bbox_wgs84', 'wgs84Bbox', 'wgs84_bbox']),
    ) ?? null
  if (!bboxWgs84 && isRecord(bboxRaw)) {
    bboxWgs84 =
      normalizeBboxWgs84(
        firstDefined(bboxRaw, ['wgs84', 'geographic', 'lngLat', 'lonLat', 'geo']),
      ) ?? null
  }
  if (!bboxWgs84) bboxWgs84 = normalizeBboxWgs84(bboxRaw)

  let bboxEnu =
    normalizeBboxEnu(
      firstDefined(source, [
        'bboxEnu',
        'bbox_enu',
        'enuBbox',
        'enu_bbox',
        'localBbox',
        'local_bbox',
        'localEnuBbox',
      ]),
    ) ?? null
  if (!bboxEnu && isRecord(bboxRaw)) {
    bboxEnu =
      normalizeBboxEnu(
        firstDefined(bboxRaw, ['enu', 'local', 'localEnu', 'local_enu', 'model']),
      ) ?? null
  }
  if (!bboxEnu) bboxEnu = normalizeBboxEnu(source.extent)

  let elevationRange: [number, number] | null = null
  const rangeRaw = firstDefined(source, [
    'elevationRange',
    'elevation_range',
    'elevation',
    'heightRange',
    'height_range',
  ])
  if (Array.isArray(rangeRaw) && rangeRaw.length >= 2) {
    const min = finiteNumberOrNull(rangeRaw[0])
    const max = finiteNumberOrNull(rangeRaw[1])
    if (min !== null && max !== null) elevationRange = [Math.min(min, max), Math.max(min, max)]
  } else if (isRecord(rangeRaw)) {
    const min = finiteNumberOrNull(firstDefined(rangeRaw, ['min', 'minimum', 'bottom']))
    const max = finiteNumberOrNull(firstDefined(rangeRaw, ['max', 'maximum', 'top']))
    if (min !== null && max !== null) elevationRange = [Math.min(min, max), Math.max(min, max)]
  }
  if (!elevationRange) {
    const min = finiteNumberOrNull(firstDefined(source, ['minElevation', 'min_elevation']))
    const max = finiteNumberOrNull(firstDefined(source, ['maxElevation', 'max_elevation']))
    if (min !== null && max !== null) elevationRange = [Math.min(min, max), Math.max(min, max)]
  }

  const strataRaw = firstDefined(source, ['strata', 'layers', 'strataList', 'strata_list'])
  const base = geologyManifestBase(manifestUrl)
  const manifestQuery = manifestUrl.includes('?')
    ? manifestUrl.slice(manifestUrl.indexOf('?'))
    : ''
  const strata: GeologyManifestStratum[] = []
  if (Array.isArray(strataRaw)) {
    strataRaw.forEach((item, arrayIndex) => {
      if (!isRecord(item)) return
      const index = finiteNumber(firstDefined(item, ['index', 'seq', 'order', 'layerIndex']), arrayIndex)
      const stratumCode = text(
        firstDefined(item, ['stratumCode', 'stratum_code', 'code', 'layerCode']),
        `S${index + 1}`,
      )
      const stratumName = text(
        firstDefined(item, ['stratumName', 'stratum_name', 'name', 'lithologyName']),
        stratumCode,
      )
      const lithologyCode = textOrNull(
        firstDefined(item, ['lithologyCode', 'lithology_code', 'lithology']),
      )
      let glbPath = text(
        firstDefined(item, ['glbPath', 'glb_path', 'path', 'url', 'glb', 'file', 'assetPath']),
      )
      if (!glbPath) glbPath = `strata/${index}_${stratumCode}.glb`
      // 处理器可能写入桶内相对 Key（geology/{datasetId}/strata/...）；分发路由已按图层 ID 定位，
      // 这里剥离桶前缀，避免拼成 /geology/{layerId}/geology/{datasetId}/... 的错误地址。
      glbPath = glbPath
        .replace(/^\/+/, '')
        .replace(/^geology\/[^/]+\//i, '')
        .replace(/^geology\//i, '')
      let glbUrl = /^(https?:)?\/\//i.test(glbPath)
        ? glbPath
        : base
          ? resolveGeologyAssetUrl(base, glbPath)
          : glbPath
      if (glbUrl && manifestQuery && !glbUrl.includes('?')) glbUrl += manifestQuery
      strata.push({
        index,
        stratumCode,
        stratumName,
        lithologyCode,
        glbPath,
        glbUrl,
        averageThickness: finiteNumberOrNull(
          firstDefined(item, ['averageThickness', 'average_thickness', 'avgThickness', 'thickness']),
        ),
        topElevation: finiteNumberOrNull(
          firstDefined(item, ['topElevation', 'top_elevation', 'elevationTop', 'maxElevation']),
        ),
        bottomElevation: finiteNumberOrNull(
          firstDefined(item, ['bottomElevation', 'bottom_elevation', 'elevationBottom', 'minElevation']),
        ),
        holeCount: finiteNumberOrNull(
          firstDefined(item, ['holeCount', 'hole_count', 'boreholeCount', 'occurrenceCount']),
        ),
        raw: item,
      })
    })
  }
  strata.sort((a, b) => a.index - b.index)

  let params: Record<string, unknown> = {}
  const paramsRaw = firstDefined(source, ['params', 'paramsJson', 'params_json', 'modelingParams'])
  if (isRecord(paramsRaw)) params = { ...paramsRaw }
  else if (typeof paramsRaw === 'string') {
    try {
      const parsed = JSON.parse(paramsRaw)
      if (isRecord(parsed)) params = parsed
    } catch {
      // ignore
    }
  }
  const gridRaw = firstDefined(source, ['grid', 'gridInfo', 'grid_info', 'gridMeta'])
  return {
    schemaVersion: text(firstDefined(source, ['schemaVersion', 'schema_version', 'version']), '1.0'),
    name: text(firstDefined(source, ['name', 'datasetName', 'dataset_name', 'title'])),
    origin,
    originValid,
    bboxWgs84,
    bboxEnu,
    elevationRange,
    strata,
    params,
    grid: isRecord(gridRaw) ? gridRaw : null,
    raw: source,
  }
}

function normalizeLocalPoint(source: UnknownRecord): { x: number; y: number; z: number } | null {
  const localRaw = firstDefined(source, ['local', 'localEnu', 'local_enu', 'model', 'gltf'])
  if (isRecord(localRaw)) {
    const x = finiteNumberOrNull(firstDefined(localRaw, ['x', 'east']))
    const y = finiteNumberOrNull(firstDefined(localRaw, ['y', 'up', 'elevation']))
    const z = finiteNumberOrNull(firstDefined(localRaw, ['z', 'north']))
    if (x !== null && y !== null && z !== null) {
      const isEnu = localRaw.up !== undefined || localRaw.east !== undefined || localRaw.north !== undefined
      return isEnu ? { x, y: z, z: -y } : { x, y, z }
    }
  }
  const enuRaw = firstDefined(source, ['enu', 'enuLocal', 'enu_local'])
  if (isRecord(enuRaw)) {
    const east = finiteNumberOrNull(firstDefined(enuRaw, ['east', 'x']))
    const north = finiteNumberOrNull(firstDefined(enuRaw, ['north', 'y']))
    const up = finiteNumberOrNull(firstDefined(enuRaw, ['up', 'z', 'elevation']))
    if (east !== null && north !== null && up !== null) {
      return { x: east, y: up, z: -north }
    }
  }
  const localX = finiteNumberOrNull(firstDefined(source, ['localX', 'local_x', 'modelX', 'model_x']))
  const localY = finiteNumberOrNull(firstDefined(source, ['localY', 'local_y', 'modelY', 'model_y']))
  const localZ = finiteNumberOrNull(firstDefined(source, ['localZ', 'local_z', 'modelZ', 'model_z']))
  if (localX !== null && localY !== null && localZ !== null) {
    return { x: localX, y: localY, z: localZ }
  }
  const east = finiteNumberOrNull(firstDefined(source, ['east', 'enuX', 'enu_x', 'offsetX']))
  const north = finiteNumberOrNull(firstDefined(source, ['north', 'enuY', 'enu_y', 'offsetY']))
  const up = finiteNumberOrNull(firstDefined(source, ['up', 'enuZ', 'enu_z', 'offsetZ']))
  if (east !== null && north !== null && up !== null) {
    return { x: east, y: up, z: -north }
  }
  return null
}

function normalizeBoreholeStratum(
  raw: unknown,
  collarElevation: number | null,
  fallbackSeq: number,
): GeologyBoreholeStratum | null {
  if (!isRecord(raw)) return null
  const topDepth = finiteNumberOrNull(
    firstDefined(raw, ['topDepth', 'top_depth', 'fromDepth', 'from', 'top']),
  )
  const bottomDepth = finiteNumberOrNull(
    firstDefined(raw, ['bottomDepth', 'bottom_depth', 'toDepth', 'to', 'bottom']),
  )
  const stratumCode = text(
    firstDefined(raw, ['stratumCode', 'stratum_code', 'code', 'layerCode']),
    `S${fallbackSeq}`,
  )
  const stratumName = text(
    firstDefined(raw, ['stratumName', 'stratum_name', 'name', 'lithologyName']),
    stratumCode,
  )
  if (topDepth === null && bottomDepth === null && !text(firstDefined(raw, ['stratumCode', 'stratum_code']))) {
    return null
  }
  const safeTop = topDepth ?? 0
  const safeBottom = bottomDepth ?? safeTop
  const thickness = Math.max(0, finiteNumberOrNull(firstDefined(raw, ['thickness'])) ?? safeBottom - safeTop)
  const explicitTopElevation = finiteNumberOrNull(
    firstDefined(raw, ['topElevation', 'top_elevation', 'elevationTop']),
  )
  const explicitBottomElevation = finiteNumberOrNull(
    firstDefined(raw, ['bottomElevation', 'bottom_elevation', 'elevationBottom']),
  )
  return {
    layerSeq: finiteNumber(
      firstDefined(raw, ['layerSeq', 'layer_seq', 'seq', 'order', 'layerIndex']),
      fallbackSeq,
    ),
    stratumCode,
    stratumName,
    lithologyCode: textOrNull(
      firstDefined(raw, ['lithologyCode', 'lithology_code', 'lithology']),
    ),
    topDepth: safeTop,
    bottomDepth: safeBottom,
    thickness,
    topElevation:
      explicitTopElevation ??
      (collarElevation !== null ? collarElevation - safeTop : null),
    bottomElevation:
      explicitBottomElevation ??
      (collarElevation !== null ? collarElevation - safeBottom : null),
    geologicAge: text(firstDefined(raw, ['geologicAge', 'geologic_age', 'age'])),
    genesis: text(firstDefined(raw, ['genesis'])),
    description: text(firstDefined(raw, ['description', 'desc'])),
    raw,
  }
}

function normalizeBorehole(raw: unknown, origin: GeologyOrigin | null): GeologyBorehole | null {
  if (!isRecord(raw)) return null
  const holeId = text(firstDefined(raw, ['holeId', 'hole_id', 'id', 'code']))
  if (!holeId) return null
  const wgs84Raw = firstDefined(raw, ['wgs84', 'geo', 'geographic'])
  const wgs84 = isRecord(wgs84Raw) ? wgs84Raw : {}
  const lng = finiteNumberOrNull(
    firstDefined(raw, ['lng', 'lon', 'longitude']) ?? firstDefined(wgs84, ['lng', 'lon', 'longitude']),
  )
  const lat = finiteNumberOrNull(
    firstDefined(raw, ['lat', 'latitude']) ?? firstDefined(wgs84, ['lat', 'latitude']),
  )
  const elevation = finiteNumberOrNull(
    firstDefined(raw, ['elevation', 'collarElevation', 'collar_elevation', 'alt', 'z'])
      ?? firstDefined(wgs84, ['alt', 'elevation', 'height']),
  )
  let local = normalizeLocalPoint(raw)
  if (!local && origin && lng !== null && lat !== null) {
    const earthRadius = 6378137
    const latRad = (origin.lat * Math.PI) / 180
    const dx = ((lng - origin.lng) * Math.PI) / 180 * earthRadius * Math.cos(latRad)
    const dz = -(((lat - origin.lat) * Math.PI) / 180 * earthRadius)
    local = { x: dx, y: (elevation ?? origin.alt) - origin.alt, z: dz }
  }
  if (!local) local = { x: 0, y: 0, z: 0 }
  const strataRaw = firstDefined(raw, ['strata', 'layers', 'intervals', 'strataList', 'strata_list'])
  const strata: GeologyBoreholeStratum[] = []
  if (Array.isArray(strataRaw)) {
    strataRaw.forEach((item, index) => {
      const normalized = normalizeBoreholeStratum(item, elevation, index + 1)
      if (normalized) strata.push(normalized)
    })
  }
  strata.sort((a, b) => a.layerSeq - b.layerSeq || a.topDepth - b.topDepth)
  const surveyRaw = firstDefined(raw, ['survey'])
  return {
    holeId,
    holeName: text(firstDefined(raw, ['holeName', 'hole_name', 'name']), holeId),
    holeType: text(firstDefined(raw, ['holeType', 'hole_type', 'type']), 'geotechnical'),
    lng,
    lat,
    elevation,
    totalDepth: finiteNumberOrNull(
      firstDefined(raw, ['totalDepth', 'total_depth', 'depth']),
    ),
    local,
    strata,
    survey: Array.isArray(surveyRaw) ? surveyRaw : [],
    raw,
  }
}

/** 宽容解析 `boreholes.json`（数组或 `{boreholes: [...]}` / `{holes: [...]}`）。 */
export function normalizeGeologyBoreholes(
  raw: unknown,
  manifest?: GeologyManifest | null,
): GeologyBoreholesData {
  let source: unknown = raw
  if (isRecord(source)) {
    const list = firstDefined(source, ['boreholes', 'holes', 'list', 'items'])
    if (Array.isArray(list)) source = list
  }
  const originFromManifest = manifest?.originValid ? manifest.origin : null
  let origin = originFromManifest
  if (isRecord(raw)) {
    const parsed = normalizeOrigin(firstDefined(raw, ['origin', 'geoOrigin', 'anchor']))
    if (parsed.valid) origin = parsed.origin
  }
  const list = Array.isArray(source) ? source : []
  const boreholes = list
    .map((item) => normalizeBorehole(item, origin))
    .filter((item): item is GeologyBorehole => Boolean(item))
  return { origin, boreholes, raw }
}

/* -------------------------------------------------------------------------- */
/* 方案匹配与三层兜底                                                           */
/* -------------------------------------------------------------------------- */

export function fallbackColorForStratum(
  stratum: { stratumCode?: string | null; stratumName?: string | null; index?: number },
  index = 0,
): string {
  const palette = GEOLOGY_FALLBACK_PALETTE
  const seedText = `${stratum.stratumCode ?? ''}|${stratum.stratumName ?? ''}`
  let hash = 0
  for (let i = 0; i < seedText.length; i += 1) {
    hash = (hash * 31 + seedText.charCodeAt(i)) >>> 0
  }
  const safeIndex = Number.isFinite(stratum.index) ? Math.abs(Number(stratum.index)) : index
  return palette[(hash + safeIndex) % palette.length] ?? palette[0]
}

/**
 * 按契约优先级匹配规则：stratumCode 精确 → lithologyCode 精确 → matchKeywords 包含。
 * 每个阶段都在全部规则中按顺序查找，返回第一条命中。
 */
export function matchGeologyRule(
  rules: GeologyRule[],
  stratum: { stratumCode?: string | null; stratumName?: string | null; lithologyCode?: string | null },
): GeologyRule | null {
  if (!Array.isArray(rules) || rules.length === 0) return null
  const code = (stratum.stratumCode ?? '').trim()
  const lithology = (stratum.lithologyCode ?? '').trim()
  const haystack = `${stratum.stratumCode ?? ''} ${stratum.stratumName ?? ''}`.toLowerCase()
  if (code) {
    const exact = rules.find((rule) => rule.stratumCode && rule.stratumCode.trim() === code)
    if (exact) return exact
  }
  if (lithology) {
    const byLithology = rules.find(
      (rule) => rule.lithologyCode && rule.lithologyCode.trim() === lithology,
    )
    if (byLithology) return byLithology
  }
  if (haystack.trim()) {
    const byKeyword = rules.find((rule) =>
      (rule.matchKeywords ?? []).some((keyword) => {
        const kw = keyword.trim().toLowerCase()
        return Boolean(kw) && haystack.includes(kw)
      }),
    )
    if (byKeyword) return byKeyword
  }
  return null
}

/**
 * 解析单层最终样式（三层兜底：未配置贴图 → 纯色；贴图缺失/失败 → 纯色；未命中规则 → 兜底调色板）。
 * 不访问网络；贴图 URL/加载失败由渲染层在加载阶段捕获后调用 `markStratumTextureDegraded`。
 */
export function resolveGeologyStratumStyle(
  stratum: {
    stratumCode?: string | null
    stratumName?: string | null
    lithologyCode?: string | null
    index?: number
  },
  rules: GeologyRule[],
  texturesById: Map<number, GeologyTexture>,
  displayMode: GeologyDisplayMode,
  layerOverrides: Record<string, GeologyLayerOverride>,
  fallbackIndex = 0,
): GeologyResolvedStratumStyle {
  const code = (stratum.stratumCode ?? '').trim()
  const override =
    (code ? layerOverrides[code] : undefined) ??
    (stratum.index !== undefined ? layerOverrides[String(stratum.index)] : undefined) ??
    null
  const rule = matchGeologyRule(rules, stratum)
  const fallbackColor = fallbackColorForStratum(stratum, fallbackIndex)
  const ruleColor = rule?.color && isHexColor(rule.color) ? normalizeHexColor(rule.color) : null
  const overrideColor =
    override?.color && isHexColor(override.color) ? normalizeHexColor(override.color) : null
  const color = overrideColor ?? ruleColor ?? fallbackColor

  let fillMode: GeologyFillMode = override?.fillMode ?? rule?.fillMode ?? 'solid'
  if (displayMode === 'solid') fillMode = 'solid'

  let textureId: number | null = null
  if (fillMode !== 'solid') {
    textureId = override?.textureId ?? rule?.textureId ?? null
  }
  const texture = textureId !== null ? texturesById.get(textureId) ?? null : null
  const uvScale = Math.max(
    0.001,
    override?.uvScale ??
      (rule?.uvScale && rule.uvScale > 0 ? rule.uvScale : undefined) ??
      texture?.defaultUvScale ??
      1,
  )
  const opacity = clamp(override?.opacity ?? rule?.opacity ?? 1, 0, 1)
  const roughness = clamp(rule?.roughness ?? 0.85, 0, 1)
  const visible = override?.visible !== false

  let degraded = false
  let degradedReason = ''
  if (fillMode !== 'solid') {
    if (!textureId) {
      degraded = true
      degradedReason = '规则未配置 textureId，已降级为纯色'
    } else if (!texture) {
      degraded = true
      degradedReason = '贴图素材缺失，已降级为纯色'
    } else if (!texture.previewUrl && !texture.objectKey && !texture.svgPattern) {
      degraded = true
      degradedReason = '贴图文件缺失，已降级为纯色'
    }
  }

  return {
    color,
    fillMode,
    textureId,
    texture,
    uvScale,
    opacity,
    roughness,
    visible,
    matched: Boolean(rule),
    degraded,
    degradedReason,
    rule,
    override,
  }
}

export function makeGeologyTextureMap(textures: GeologyTexture[]): Map<number, GeologyTexture> {
  const map = new Map<number, GeologyTexture>()
  for (const texture of textures) {
    if (Number.isFinite(texture.id)) map.set(texture.id, texture)
  }
  return map
}

export function geologySchemeToRules(raw: unknown): GeologyRule[] {
  if (Array.isArray(raw)) return normalizeGeologyRules(raw)
  if (isRecord(raw)) {
    const rules = firstDefined(raw, ['rules', 'rulesJson', 'rules_json'])
    if (rules !== undefined) return normalizeGeologyRules(rules)
  }
  return []
}

/**
 * 从 manifest 中尝试提取内联方案规则（处理器/分发面可能附带 `scheme` / `style` / `rules`）。
 * 这是公开匿名浏览时获取自定义方案的最后兜底之一。
 */
export function extractInlineRules(manifest: GeologyManifest | null | undefined): GeologyRule[] {
  if (!manifest?.raw) return []
  const raw = manifest.raw
  const candidates = [
    raw.rules,
    raw.schemeRules,
    raw.scheme_rules,
    isRecord(raw.scheme) ? raw.scheme.rules : undefined,
    isRecord(raw.style) ? raw.style.rules : undefined,
    isRecord(raw.scheme) ? raw.scheme.rulesJson : undefined,
    isRecord(raw.style) ? raw.style.rulesJson : undefined,
  ]
  for (const candidate of candidates) {
    const rules = geologySchemeToRules(candidate)
    if (rules.length > 0) return rules
  }
  return []
}

/** 从 manifest 中尝试提取内联图层样式（schemeId / displayMode / verticalExaggeration / overrides）。 */
export function extractInlineStyle(manifest: GeologyManifest | null | undefined): GeologyStyleConfig | null {
  if (!manifest?.raw) return null
  const raw = manifest.raw
  const candidates = [raw.style, raw.styleConfig, raw.style_config, raw.geologyStyle]
  for (const candidate of candidates) {
    if (candidate === undefined || candidate === null) continue
    if (typeof candidate === 'string' || isRecord(candidate)) {
      return normalizeGeologyStyle(candidate)
    }
  }
  return null
}

/** 计算 boreholes 的 Local ENU 包围盒（manifest 缺省时的相机适配 / 爆炸参考）。 */
export function computeBoreholeEnuBbox(
  boreholes: GeologyBorehole[],
): GeologyEnuBbox | null {
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  let minZ = Infinity
  let maxZ = -Infinity
  for (const hole of boreholes) {
    const x = hole.local.x
    const z = hole.local.z
    minX = Math.min(minX, x)
    maxX = Math.max(maxX, x)
    minZ = Math.min(minZ, z)
    maxZ = Math.max(maxZ, z)
    if (Number.isFinite(hole.local.y)) {
      minY = Math.min(minY, hole.local.y)
      maxY = Math.max(maxY, hole.local.y)
    }
    for (const layer of hole.strata) {
      if (layer.topElevation !== null && hole.elevation !== null) {
        // 仅在存在明确高程时纳入；无 origin 时数值仍可作为相对高度
        const yTop = hole.local.y + (layer.topElevation - hole.elevation)
        const yBottom = hole.local.y + (layer.bottomElevation ?? layer.topElevation - layer.thickness) - hole.elevation
        minY = Math.min(minY, yTop, yBottom)
        maxY = Math.max(maxY, yTop, yBottom)
      } else if (hole.totalDepth !== null && hole.totalDepth > 0) {
        minY = Math.min(minY, hole.local.y - hole.totalDepth)
      }
    }
  }
  if (![minX, maxX, minY, maxY, minZ, maxZ].every((value) => Number.isFinite(value))) return null
  return { minX, maxX, minY, maxY, minZ, maxZ }
}

/** 合并 manifest / boreholes 的 ENU 包围盒。 */
export function resolveGeologyEnuBbox(
  manifest: GeologyManifest | null | undefined,
  boreholes: GeologyBorehole[],
): GeologyEnuBbox | null {
  if (manifest?.bboxEnu) return manifest.bboxEnu
  const computed = computeBoreholeEnuBbox(boreholes)
  if (computed) return computed
  return null
}

/** 取包围盒的水平中心、高度中心与半径（用于 Three / Cesium 相机适配）。 */
export function geologyEnuCenterAndRadius(bbox: GeologyEnuBbox | null): {
  center: [number, number, number]
  radius: number
} {
  if (!bbox) return { center: [0, 0, 0], radius: 100 }
  const center: [number, number, number] = [
    (bbox.minX + bbox.maxX) / 2,
    (bbox.minY + bbox.maxY) / 2,
    (bbox.minZ + bbox.maxZ) / 2,
  ]
  const dx = bbox.maxX - bbox.minX
  const dy = bbox.maxY - bbox.minY
  const dz = bbox.maxZ - bbox.minZ
  const radius = Math.max(10, Math.sqrt(dx * dx + dy * dy + dz * dz) / 2)
  return { center, radius }
}

export function geologyStratumDisplayColor(
  style: GeologyResolvedStratumStyle | null | undefined,
  fallback = '#94A3B8',
): string {
  return style?.color || fallback
}

/** 为 `style_json` 的覆盖对象构造安全的空值；用于 LayerEditor 回填。 */
export function cloneGeologyStyle(style: GeologyStyleConfig): GeologyStyleConfig {
  return {
    schemeId: style.schemeId,
    displayMode: style.displayMode,
    verticalExaggeration: style.verticalExaggeration,
    layerOverrides: Object.fromEntries(
      Object.entries(style.layerOverrides).map(([key, value]) => [key, { ...value }]),
    ),
  }
}
