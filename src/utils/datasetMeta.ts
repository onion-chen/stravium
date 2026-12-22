/**
 * 数据集扩展元数据解析（v1.7 自适应）。
 *
 * - model_3d：
 *   - 单体模型（ingest_three_model）：包围盒 / 顶点数 / 三角面数 / 网格数 / 材质数 / 动画；
 *   - 3D Tiles（package_3dtiles / extrude_3dtiles / convert_model_3d / probe）：
 *     瓦片数 / 文件数 / 模型文件数 / 文件格式 / 几何误差 / 资源版本 / 打包模式 / 总大小 / 瓦片集键；
 *   - 具体展示哪一组由 metaJson 内容（kind / 字段信号）自适应判定，不再依赖已移除的 three_model 类别。
 * - gravity_field：物理量 / 单位 / 网格尺寸 / 是否时变 / 历元数 / 时间范围
 *
 * 上游 processor 的字段命名尚未最终冻结，这里统一做健壮解析：
 * 1. camelCase 与 snake_case 互为别名；
 * 2. 兼容根节点直接给出字段，或字段嵌套在 stats / model / metadata / data 等容器内；
 * 3. 非法 JSON、空值、缺字段、数字字符串、字符串布尔值均不抛异常，统一回退为 null / '—'。
 *
 * 本文件为纯函数工具，不依赖 Vue / 浏览器 API，可被详情组件、Dashboard、Explore 或单测复用。
 */

export interface ThreeModelBbox {
  min: number[]
  max: number[]
  dimension: 2 | 3
}

export interface ThreeModelMeta {
  bbox: ThreeModelBbox | null
  bboxText: string
  vertexCount: number | null
  triangleCount: number | null
  meshCount: number | null
  materialCount: number | null
  animationCount: number | null
  animationNames: string[]
  /** metaJson 中是否解析到任意 three_model 扩展字段 */
  hasAny: boolean
}

export interface GravityFieldMeta {
  quantity: string | null
  unit: string | null
  gridWidth: number | null
  gridHeight: number | null
  gridText: string
  timeVarying: boolean | null
  timeVaryingText: string
  epochs: string[]
  epochCount: number | null
  timeRangeStart: string | null
  timeRangeEnd: string | null
  timeRangeText: string
  /** metaJson 中是否解析到任意 gravity_field 扩展字段 */
  hasAny: boolean
}

type JsonRecord = Record<string, unknown>

/** 允许扩展字段出现在这些嵌套容器内（按优先级从高到低递归查找）。 */
const CONTAINER_KEYS = [
  'stats',
  'model',
  'modelInfo',
  'model_info',
  'threeModel',
  'three_model',
  'model3d',
  'model_3d',
  'tileset',
  'tilesetInfo',
  'tileset_info',
  'packaging',
  'package',
  'gravityField',
  'gravity_field',
  'gravity',
  'field',
  'metadata',
  'meta',
  'data',
  'summary',
  'result',
  'properties',
  'info',
  'details',
  'extract',
  'asset',
  'source',
  'attributes',
]

const MAX_NEST_DEPTH = 4

const BBOX_ALIASES = [
  'bbox',
  'bounds',
  'boundingBox',
  'bounding_box',
  'extent',
  'bounding',
  'modelBounds',
  'model_bounds',
  'aabb',
]

const VERTEX_COUNT_ALIASES = [
  'vertexCount',
  'vertex_count',
  'vertices',
  'vertexCountTotal',
  'vertex_count_total',
  'vertexTotal',
  'vertex_total',
  'numVertices',
  'num_vertices',
  'vertexNum',
  'vertex_num',
]

const TRIANGLE_COUNT_ALIASES = [
  'triangleCount',
  'triangle_count',
  'triangles',
  'triangleTotal',
  'triangle_total',
  'faceCount',
  'face_count',
  'faces',
  'faceTotal',
  'face_total',
  'numTriangles',
  'num_triangles',
  'polygonCount',
  'polygon_count',
]

const MESH_COUNT_ALIASES = [
  'meshCount',
  'mesh_count',
  'meshes',
  'meshTotal',
  'mesh_total',
  'numMeshes',
  'num_meshes',
  'meshNum',
  'mesh_num',
]

const MATERIAL_COUNT_ALIASES = [
  'materialCount',
  'material_count',
  'materials',
  'materialTotal',
  'material_total',
  'numMaterials',
  'num_materials',
]

const ANIMATION_ARRAY_ALIASES = [
  'animations',
  'animationNames',
  'animation_names',
  'animationList',
  'animation_list',
  'clips',
  'animationClips',
  'animation_clips',
]

const ANIMATION_COUNT_ALIASES = [
  'animationCount',
  'animation_count',
  'animationsCount',
  'animations_count',
  'animationTotal',
  'animation_total',
  'numAnimations',
  'num_animations',
  'animationNum',
  'animation_num',
]

const ANIMATION_LABEL_KEYS = [
  'name',
  'title',
  'label',
  'id',
  'clipName',
  'clip_name',
  'animationName',
  'animation_name',
]

const QUANTITY_PRIMARY_ALIASES = [
  'quantity',
  'physicalQuantity',
  'physical_quantity',
  'quantityType',
  'quantity_type',
  'physicalField',
  'physical_field',
]

const QUANTITY_FALLBACK_ALIASES = ['fieldType', 'field_type']

const UNIT_ALIASES = ['unit', 'units', 'unitName', 'unit_name', 'unitLabel', 'unit_label']

const GRID_CONTAINER_ALIASES = ['grid', 'gridInfo', 'grid_info', 'gridSize', 'grid_size']

/** 网格对象内部字段（normalizedLookup 会忽略大小写与下划线，因此无需重复 snake_case）。 */
const GRID_WIDTH_ALIASES = [
  'width',
  'nx',
  'cols',
  'ncols',
  'nLon',
  'lonCount',
  'xSize',
  'sizeX',
  'dimX',
  'gridWidth',
]

const GRID_HEIGHT_ALIASES = [
  'height',
  'ny',
  'rows',
  'nrows',
  'nLat',
  'latCount',
  'ySize',
  'sizeY',
  'dimY',
  'gridHeight',
]

const GRID_WIDTH_FALLBACK_ALIASES = [
  'gridWidth',
  'grid_width',
  'gridNx',
  'grid_nx',
  'width',
  'nx',
  'cols',
  'ncols',
  'nCols',
  'n_cols',
  'nLon',
  'n_lon',
  'nlon',
  'lonCount',
  'lon_count',
  'xSize',
  'x_size',
  'sizeX',
  'size_x',
]

const GRID_HEIGHT_FALLBACK_ALIASES = [
  'gridHeight',
  'grid_height',
  'gridNy',
  'grid_ny',
  'height',
  'ny',
  'rows',
  'nrows',
  'nRows',
  'n_rows',
  'nLat',
  'n_lat',
  'nlat',
  'latCount',
  'lat_count',
  'ySize',
  'y_size',
  'sizeY',
  'size_y',
]

const TIME_VARYING_ALIASES = [
  'timeVarying',
  'time_varying',
  'isTimeVarying',
  'is_time_varying',
  'timeDependent',
  'time_dependent',
  'isTemporal',
  'is_temporal',
]

const EPOCH_ARRAY_ALIASES = [
  'epochs',
  'epochList',
  'epoch_list',
  'timeSteps',
  'time_steps',
  'timestamps',
  'times',
  'epochTimes',
  'epoch_times',
]

const EPOCH_COUNT_ALIASES = [
  'epochCount',
  'epoch_count',
  'epochsCount',
  'epochs_count',
  'numEpochs',
  'num_epochs',
  'nEpochs',
  'n_epochs',
  'epochTotal',
  'epoch_total',
  'timeStepCount',
  'time_step_count',
  'timeCount',
  'time_count',
]

const TIME_RANGE_ALIASES = [
  'timeRange',
  'time_range',
  'temporalRange',
  'temporal_range',
  'timeExtent',
  'time_extent',
  'timeBounds',
  'time_bounds',
  'timeSpan',
  'time_span',
]

const TIME_RANGE_START_KEYS = [
  'start',
  'startTime',
  'start_time',
  'timeStart',
  'time_start',
  'from',
  'begin',
  'min',
  'first',
  'earliest',
  'lower',
]

const TIME_RANGE_END_KEYS = [
  'end',
  'endTime',
  'end_time',
  'timeEnd',
  'time_end',
  'to',
  'finish',
  'max',
  'last',
  'latest',
  'upper',
]

const START_TIME_ALIASES = [
  'startTime',
  'start_time',
  'timeStart',
  'time_start',
  'startTimestamp',
  'start_timestamp',
  'fromTime',
  'from_time',
  'beginTime',
  'begin_time',
]

const END_TIME_ALIASES = [
  'endTime',
  'end_time',
  'timeEnd',
  'time_end',
  'endTimestamp',
  'end_timestamp',
  'toTime',
  'to_time',
  'finishTime',
  'finish_time',
]

const TIME_LABEL_KEYS = [
  'label',
  'name',
  'time',
  'timestamp',
  'datetime',
  'date',
  'value',
  't',
  'iso',
  'utc',
  'utcTime',
  'utc_time',
]

const NUMBER_PATTERN = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/
const NUMBER_GLOBAL_PATTERN = /[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/g

/* -------------------------------------------------------------------------- */
/* 基础工具                                                                    */
/* -------------------------------------------------------------------------- */

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function normalizeKey(key: string): string {
  return key.toLowerCase().replace(/[_\-\s]/g, '')
}

function normalizedRecord(record: JsonRecord): Map<string, unknown> {
  const map = new Map<string, unknown>()
  for (const key of Object.keys(record)) {
    map.set(normalizeKey(key), record[key])
  }
  return map
}

/** 按 normalized key（忽略大小写 / 下划线 / 连字符）查找第一个非空值。 */
function normalizedLookup(record: JsonRecord, aliases: string[]): unknown {
  const map = normalizedRecord(record)
  for (const alias of aliases) {
    const key = normalizeKey(alias)
    if (map.has(key)) {
      const value = map.get(key)
      if (value !== null && value !== undefined) return value
    }
  }
  return undefined
}

/**
 * 收集某组别名在根节点及嵌套容器内出现的所有候选值（根节点优先，别名按声明顺序优先）。
 * 这样调用方可以逐个尝试，遇到无效值（如 null / 空字符串）时继续向更深层查找。
 */
function collectCandidates(root: unknown, aliases: string[], depth = 0): unknown[] {
  if (!isRecord(root) || depth > MAX_NEST_DEPTH) return []
  const out: unknown[] = []
  for (const alias of aliases) {
    if (Object.prototype.hasOwnProperty.call(root, alias)) {
      const value = root[alias]
      if (value !== null && value !== undefined) out.push(value)
    }
  }
  for (const key of CONTAINER_KEYS) {
    if (Object.prototype.hasOwnProperty.call(root, key)) {
      const child = root[key]
      if (isRecord(child)) out.push(...collectCandidates(child, aliases, depth + 1))
    }
  }
  return out
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string') {
    const text = value.trim().replace(/[,_\s]/g, '')
    if (!text || !NUMBER_PATTERN.test(text)) return null
    const num = Number(text)
    return Number.isFinite(num) ? num : null
  }
  return null
}

function toCount(value: unknown, allowArrayLength = false, depth = 0): number | null {
  if (depth > 3) return null
  if (Array.isArray(value)) return allowArrayLength ? value.length : null
  if (isRecord(value)) {
    for (const key of ['count', 'total', 'value', 'length', 'size', 'num']) {
      if (Object.prototype.hasOwnProperty.call(value, key)) {
        const num = toCount(value[key], false, depth + 1)
        if (num !== null) return num
      }
    }
    return null
  }
  return toNumber(value)
}

function firstArrayProp(record: JsonRecord, keys: string[]): unknown[] | null {
  for (const key of keys) {
    const value = record[key]
    if (Array.isArray(value)) return value
  }
  return null
}

/* -------------------------------------------------------------------------- */
/* metaJson 解析                                                                */
/* -------------------------------------------------------------------------- */

/**
 * 将 dataset.metaJson 解析为对象。
 * 兼容：合法 JSON 对象字符串、已解析对象、被二次 JSON 编码的字符串；其余（空 / 非法 / 数组）返回 null。
 */
export function parseMetaJson(metaJson: unknown): JsonRecord | null {
  if (isRecord(metaJson)) return metaJson
  if (typeof metaJson !== 'string') return null
  let text = metaJson.trim()
  if (!text) return null
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const parsed: unknown = JSON.parse(text)
      if (isRecord(parsed)) return parsed
      if (typeof parsed === 'string' && attempt === 0) {
        text = parsed.trim()
        if (!text) return null
        continue
      }
      return null
    } catch {
      return null
    }
  }
  return null
}

/* -------------------------------------------------------------------------- */
/* 通用文本 / 布尔 / 时间标签解析                                                */
/* -------------------------------------------------------------------------- */

const TEXT_KEYS = ['symbol', 'name', 'label', 'text', 'value', 'unit', 'title', 'id']

function extractText(value: unknown, keys = TEXT_KEYS, depth = 0): string | null {
  if (depth > 3) return null
  if (typeof value === 'string') {
    const text = value.trim()
    return text || null
  }
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (Array.isArray(value)) {
    const parts = value
      .map((item) => extractText(item, keys, depth + 1))
      .filter((item): item is string => Boolean(item))
    return parts.length ? parts.join(', ') : null
  }
  if (isRecord(value)) {
    for (const key of keys) {
      const text = extractText(value[key], keys, depth + 1)
      if (text) return text
    }
  }
  return null
}

function firstText(meta: JsonRecord, aliases: string[]): string | null {
  for (const candidate of collectCandidates(meta, aliases)) {
    const text = extractText(candidate)
    if (text) return text
  }
  return null
}

function toBoolean(value: unknown): boolean | null {
  if (typeof value === 'boolean') return value
  if (typeof value === 'number') {
    if (value === 1) return true
    if (value === 0) return false
    return null
  }
  if (typeof value === 'string') {
    const text = value.trim().toLowerCase()
    if (!text) return null
    if (
      ['true', '1', 'yes', 'y', 'on', '是', '时变', 'dynamic', 'time-varying', 'time_varying', 'timevarying', 'temporal'].includes(
        text,
      )
    ) {
      return true
    }
    if (
      ['false', '0', 'no', 'n', 'off', '否', '静态', '静态场', 'static', 'non-time-varying', 'non_time_varying', 'nontimevarying'].includes(
        text,
      )
    ) {
      return false
    }
  }
  return null
}

function extractTimeLabel(value: unknown, depth = 0): string {
  if (depth > 3) return ''
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (isRecord(value)) {
    for (const key of TIME_LABEL_KEYS) {
      const child = value[key]
      if (typeof child === 'string' && child.trim()) return child.trim()
      if (typeof child === 'number' && Number.isFinite(child)) return String(child)
    }
  }
  return ''
}

function firstTime(meta: JsonRecord, aliases: string[]): string | null {
  for (const candidate of collectCandidates(meta, aliases)) {
    const label = extractTimeLabel(candidate)
    if (label) return label
  }
  return null
}

/* -------------------------------------------------------------------------- */
/* three_model（model_3d 单体模型）                                             */
/* -------------------------------------------------------------------------- */

function toVertexCount(value: unknown): number | null {
  if (Array.isArray(value)) {
    if (value.length === 0) return 0
    if (value.every((item) => Array.isArray(item))) return value.length
    if (value.every((item) => typeof item === 'number')) {
      // 扁平顶点坐标数组：每 3 个分量构成一个顶点
      return value.length % 3 === 0 ? value.length / 3 : value.length
    }
    return value.length
  }
  return toCount(value)
}

function toTriangleCount(value: unknown): number | null {
  if (Array.isArray(value)) {
    if (value.length === 0) return 0
    if (value.every((item) => Array.isArray(item))) return value.length
    if (value.every((item) => typeof item === 'number')) {
      // 扁平三角形索引数组：每 3 个索引构成一个三角面
      return value.length % 3 === 0 ? value.length / 3 : value.length
    }
    return value.length
  }
  return toCount(value)
}

function firstCountValue(
  meta: JsonRecord,
  aliases: string[],
  coerce: (value: unknown) => number | null,
): number | null {
  for (const candidate of collectCandidates(meta, aliases)) {
    const num = coerce(candidate)
    if (num !== null) return num
  }
  return null
}

function extractAnimationLabel(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (isRecord(value)) {
    for (const key of ANIMATION_LABEL_KEYS) {
      const child = value[key]
      if (typeof child === 'string' && child.trim()) return child.trim()
      if (typeof child === 'number' && Number.isFinite(child)) return String(child)
    }
  }
  return ''
}

function parseAnimations(meta: JsonRecord): { count: number | null; names: string[] } {
  let numericCount: number | null = null
  for (const candidate of collectCandidates(meta, ANIMATION_ARRAY_ALIASES)) {
    if (Array.isArray(candidate)) {
      return {
        count: candidate.length,
        names: candidate.map(extractAnimationLabel).filter(Boolean),
      }
    }
    if (isRecord(candidate)) {
      const list = firstArrayProp(candidate, ['items', 'list', 'names', 'animations', 'clips', 'values'])
      if (list) {
        return {
          count: list.length,
          names: list.map(extractAnimationLabel).filter(Boolean),
        }
      }
      const direct = toCount(candidate)
      if (direct !== null) {
        if (numericCount === null) numericCount = direct
        continue
      }
      const keys = Object.keys(candidate).filter(
        (key) => !['count', 'total', 'length', 'size', 'num'].includes(key),
      )
      if (keys.length > 0) {
        return { count: keys.length, names: keys }
      }
      continue
    }
    const num = toNumber(candidate)
    if (num !== null && numericCount === null) numericCount = num
  }
  for (const candidate of collectCandidates(meta, ANIMATION_COUNT_ALIASES)) {
    const num = toCount(candidate)
    if (num !== null) return { count: numericCount ?? num, names: [] }
  }
  return { count: numericCount, names: [] }
}

function toPoint(value: unknown): number[] | null {
  if (Array.isArray(value)) {
    const nums: number[] = []
    for (const item of value) {
      const num = toNumber(item)
      if (num === null) return null
      nums.push(num)
    }
    return nums.length >= 2 ? nums : null
  }
  if (isRecord(value)) {
    const map = normalizedRecord(value)
    const pick = (aliases: string[]): number | null => {
      for (const alias of aliases) {
        const key = normalizeKey(alias)
        if (map.has(key)) {
          const num = toNumber(map.get(key))
          if (num !== null) return num
        }
      }
      return null
    }
    const x = pick(['x', 'minx', 'maxx', 'xmin', 'xmax', 'lon', 'lng', 'longitude'])
    const y = pick(['y', 'miny', 'maxy', 'ymin', 'ymax', 'lat', 'latitude'])
    if (x === null || y === null) return null
    const z = pick(['z', 'minz', 'maxz', 'zmin', 'zmax', 'alt', 'height'])
    return z === null ? [x, y] : [x, y, z]
  }
  return null
}

function makeBbox(min: number[], max: number[]): ThreeModelBbox | null {
  if (min.length < 2 || max.length < 2) return null
  if (min.length >= 3 && max.length >= 3) {
    return { min: min.slice(0, 3), max: max.slice(0, 3), dimension: 3 }
  }
  return { min: min.slice(0, 2), max: max.slice(0, 2), dimension: 2 }
}

function pairFromFlatArray(nums: number[]): ThreeModelBbox | null {
  if (nums.length === 6) {
    return { min: nums.slice(0, 3), max: nums.slice(3, 6), dimension: 3 }
  }
  if (nums.length === 4) {
    return { min: nums.slice(0, 2), max: nums.slice(2, 4), dimension: 2 }
  }
  return null
}

function parseBboxValue(value: unknown): ThreeModelBbox | null {
  if (typeof value === 'string') {
    const text = value.trim()
    if (!text) return null
    if (text.startsWith('[') || text.startsWith('{')) {
      try {
        const parsed: unknown = JSON.parse(text)
        if (typeof parsed !== 'string') {
          const nested = parseBboxValue(parsed)
          if (nested) return nested
        }
      } catch {
        // 非 JSON 字符串继续走数字提取
      }
    }
    const matches = text.match(NUMBER_GLOBAL_PATTERN)
    if (!matches) return null
    const nums = matches.map((item) => Number(item)).filter((num) => Number.isFinite(num))
    return pairFromFlatArray(nums)
  }

  if (Array.isArray(value)) {
    // 兼容 [[minX, minY, minZ], [maxX, maxY, maxZ]] / [{x,y,z}, {x,y,z}]
    const first = value[0]
    const second = value[1]
    if (
      value.length === 2 &&
      (Array.isArray(first) || isRecord(first)) &&
      (Array.isArray(second) || isRecord(second))
    ) {
      const min = toPoint(first)
      const max = toPoint(second)
      if (min && max) return makeBbox(min, max)
    }
    const nums: number[] = []
    for (const item of value) {
      const num = toNumber(item)
      if (num === null) return null
      nums.push(num)
    }
    return pairFromFlatArray(nums)
  }

  if (isRecord(value)) {
    const map = normalizedRecord(value)

    const pickPoint = (aliases: string[]): number[] | null => {
      for (const alias of aliases) {
        const key = normalizeKey(alias)
        if (map.has(key)) {
          const point = toPoint(map.get(key))
          if (point) return point
        }
      }
      return null
    }

    // { min: [...], max: [...] } / { min: {x,y,z}, max: {x,y,z} } / { lower, upper }
    const minPoint = pickPoint([
      'min',
      'minimum',
      'minpoint',
      'minbound',
      'minbounds',
      'lower',
      'lowercorner',
      'lowerleft',
      'sw',
      'southwest',
      'mincorner',
    ])
    const maxPoint = pickPoint([
      'max',
      'maximum',
      'maxpoint',
      'maxbound',
      'maxbounds',
      'upper',
      'uppercorner',
      'upperright',
      'ne',
      'northeast',
      'maxcorner',
    ])
    if (minPoint && maxPoint) return makeBbox(minPoint, maxPoint)

    // { minX, minY, minZ, maxX, maxY, maxZ } / { xmin, ymin, xmax, ymax, ... }
    const pickNumber = (aliases: string[]): number | null => {
      for (const alias of aliases) {
        const key = normalizeKey(alias)
        if (map.has(key)) {
          const num = toNumber(map.get(key))
          if (num !== null) return num
        }
      }
      return null
    }
    const minX = pickNumber(['minx', 'xmin', 'minlon', 'lonmin', 'left', 'west'])
    const maxX = pickNumber(['maxx', 'xmax', 'maxlon', 'lonmax', 'right', 'east'])
    const minY = pickNumber(['miny', 'ymin', 'minlat', 'latmin', 'bottom', 'south'])
    const maxY = pickNumber(['maxy', 'ymax', 'maxlat', 'latmax', 'top', 'north'])
    if (minX !== null && maxX !== null && minY !== null && maxY !== null) {
      const minZ = pickNumber(['minz', 'zmin', 'minalt', 'altmin'])
      const maxZ = pickNumber(['maxz', 'zmax', 'maxalt', 'altmax'])
      if (minZ !== null && maxZ !== null) {
        return { min: [minX, minY, minZ], max: [maxX, maxY, maxZ], dimension: 3 }
      }
      return { min: [minX, minY], max: [maxX, maxY], dimension: 2 }
    }
  }

  return null
}

function formatCoord(value: number): string {
  if (!Number.isFinite(value)) return '—'
  if (Number.isInteger(value)) return String(value)
  return String(Number(value.toFixed(6)))
}

/** 格式化包围盒文本：`min (x, y, z) → max (x, y, z)`；缺失返回 `—`。 */
export function formatMetaBbox(bbox: ThreeModelBbox | null): string {
  if (!bbox) return '—'
  const min = bbox.min.map(formatCoord).join(', ')
  const max = bbox.max.map(formatCoord).join(', ')
  return `min (${min}) → max (${max})`
}

/** 数量千分位格式化（整数使用千分位；非整数保留最多 6 位小数）；缺失返回 `—`。 */
export function formatMetaCount(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—'
  if (Number.isInteger(value)) return value.toLocaleString('en-US')
  return value.toLocaleString('en-US', { maximumFractionDigits: 6 })
}

/** 原始数字格式化（不加千分位，供网格尺寸 / 原始值使用）；缺失返回 `—`。 */
export function formatMetaRawNumber(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—'
  if (Number.isInteger(value)) return String(value)
  return String(Number(value.toFixed(6)))
}

function emptyThreeModelMeta(): ThreeModelMeta {
  return {
    bbox: null,
    bboxText: '—',
    vertexCount: null,
    triangleCount: null,
    meshCount: null,
    materialCount: null,
    animationCount: null,
    animationNames: [],
    hasAny: false,
  }
}

function parseThreeModelMetaRecord(meta: JsonRecord): ThreeModelMeta {
  let bbox: ThreeModelBbox | null = null
  for (const candidate of collectCandidates(meta, BBOX_ALIASES)) {
    const parsed = parseBboxValue(candidate)
    if (parsed) {
      bbox = parsed
      break
    }
  }

  const vertexCount = firstCountValue(meta, VERTEX_COUNT_ALIASES, toVertexCount)
  const triangleCount = firstCountValue(meta, TRIANGLE_COUNT_ALIASES, toTriangleCount)
  const meshCount = firstCountValue(meta, MESH_COUNT_ALIASES, (value) => toCount(value, true))
  const materialCount = firstCountValue(meta, MATERIAL_COUNT_ALIASES, (value) => toCount(value, true))
  const animations = parseAnimations(meta)

  const hasAny = Boolean(
    bbox ||
      vertexCount !== null ||
      triangleCount !== null ||
      meshCount !== null ||
      materialCount !== null ||
      animations.count !== null ||
      animations.names.length > 0,
  )

  return {
    bbox,
    bboxText: formatMetaBbox(bbox),
    vertexCount,
    triangleCount,
    meshCount,
    materialCount,
    animationCount: animations.count,
    animationNames: animations.names,
    hasAny,
  }
}

/**
 * 解析单体模型（ingest_three_model / convert_model_3d 单模型）的扩展元数据。
 * 字段：bbox / vertexCount / triangleCount / meshCount / materialCount / animationCount / animationNames。
 */
export function parseThreeModelMeta(metaJson: unknown): ThreeModelMeta {
  const meta = parseMetaJson(metaJson)
  if (!meta) return emptyThreeModelMeta()
  return parseThreeModelMetaRecord(meta)
}

/* -------------------------------------------------------------------------- */
/* model_3d：3D Tiles 打包元数据 + 自适应识别                                    */
/* -------------------------------------------------------------------------- */

export type Model3dMetadataKind = 'single_model' | 'tiles' | 'empty' | 'invalid'

export interface TilesModelMeta {
  kind: string | null
  generator: string | null
  tileCount: number | null
  fileCount: number | null
  modelFileCount: number | null
  fileFormats: string[]
  totalBytes: number | null
  geometricError: number | null
  assetVersion: string | null
  tilesetKey: string | null
  packagingMode: string | null
  boundingMethod: string | null
  sourceFormat: string | null
  targetFormat: string | null
  featureCount: number | null
  warnings: string[]
  hasTileset: boolean | null
  /** metaJson 中是否解析到任意 3D Tiles / 模型产物字段（含共享的 fileCount 等） */
  hasAny: boolean
  /** 是否命中 3D Tiles 强信号（tileCount / tilesetKey / packagingMode / extrusion 等） */
  hasTileSignals: boolean
}

export interface Model3dMeta {
  kind: Model3dMetadataKind
  /** 单体模型统计与动画（兼容旧 three_model 元数据） */
  single: ThreeModelMeta
  /** 3D Tiles 打包元数据（兼容 package_3dtiles / extrude_3dtiles / convert_model_3d / probe） */
  tiles: TilesModelMeta
}

const MODEL_KIND_ALIASES = ['kind', 'assetKind', 'asset_kind', 'modelKind', 'model_kind']

const GENERATOR_ALIASES = ['generator', 'producer', 'handler', 'jobType', 'job_type']

const TILE_COUNT_ALIASES = [
  'tileCount',
  'tile_count',
  'tilesCount',
  'tiles_count',
  'tileTotal',
  'tile_total',
  'numTiles',
  'num_tiles',
]

const FILE_COUNT_ALIASES = [
  'fileCount',
  'file_count',
  'filesCount',
  'files_count',
  'numFiles',
  'num_files',
  'totalFiles',
  'total_files',
]

const MODEL_FILE_COUNT_ALIASES = [
  'modelFileCount',
  'model_file_count',
  'modelFilesCount',
  'model_files_count',
  'modelFiles',
  'model_files',
  'numModelFiles',
  'num_model_files',
]

const FILE_FORMAT_ALIASES = [
  'fileFormats',
  'file_formats',
  'formats',
  'modelFormats',
  'model_formats',
]

const TOTAL_BYTES_ALIASES = [
  'totalBytes',
  'total_bytes',
  'totalSize',
  'total_size',
  'bytes',
  'sizeBytes',
  'size_bytes',
]

const GEOMETRIC_ERROR_ALIASES = ['geometricError', 'geometric_error']

const ASSET_VERSION_ALIASES = ['assetVersion', 'asset_version', 'tilesetVersion', 'tileset_version']

/** 仅当显式资产版本字段缺失时，才回退到嵌套 tileset.asset.version 之类的通用 version。 */
const VERSION_FALLBACK_ALIASES = ['version']

const TILESET_KEY_ALIASES = [
  'tilesetKey',
  'tileset_key',
  'tilesetPath',
  'tileset_path',
  'tilesetUrl',
  'tileset_url',
  'tilesetFile',
  'tileset_file',
]

const PACKAGING_MODE_ALIASES = [
  'packagingMode',
  'packaging_mode',
  'packageMode',
  'package_mode',
]

const BOUNDING_METHOD_ALIASES = [
  'boundingMethod',
  'bounding_method',
  'locationMethod',
  'location_method',
]

const SOURCE_FORMAT_ALIASES = ['sourceFormat', 'source_format', 'inputFormat', 'input_format']

const TARGET_FORMAT_ALIASES = ['targetFormat', 'target_format', 'outputFormat', 'output_format']

const FEATURE_COUNT_ALIASES = [
  'featureCount',
  'feature_count',
  'featureTotal',
  'feature_total',
  'numFeatures',
  'num_features',
]

const WARNING_ALIASES = ['warnings', 'warning', 'warningList', 'warning_list']

const HAS_TILESET_ALIASES = ['hasTileset', 'has_tileset', 'tilesetPresent', 'tileset_present']

const EXTRUSION_ALIASES = ['extrusion', 'isExtrusion', 'is_extrusion', 'extruded']

const SINGLE_MODEL_KIND_TOKENS = [
  'threemodel',
  'singlemodel',
  'single3dmodel',
  'threejsmodel',
  'singlemesh',
]

const SINGLE_MODEL_TARGET_FORMATS = ['glb', 'gltf', 'obj']

function emptyTilesModelMeta(): TilesModelMeta {
  return {
    kind: null,
    generator: null,
    tileCount: null,
    fileCount: null,
    modelFileCount: null,
    fileFormats: [],
    totalBytes: null,
    geometricError: null,
    assetVersion: null,
    tilesetKey: null,
    packagingMode: null,
    boundingMethod: null,
    sourceFormat: null,
    targetFormat: null,
    featureCount: null,
    warnings: [],
    hasTileset: null,
    hasAny: false,
    hasTileSignals: false,
  }
}

function normalizedMetaText(value: string | null | undefined): string {
  return (value ?? '').toLowerCase().replace(/[_\-\s]/g, '')
}

function extractScalarText(value: unknown): string | null {
  if (typeof value === 'string') {
    const text = value.trim()
    return text || null
  }
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'boolean') return String(value)
  return null
}

/** 解析资产版本：兼容字符串 / 数字 / `{ version }` 对象。 */
function firstVersionText(meta: JsonRecord, aliases: string[]): string | null {
  for (const candidate of collectCandidates(meta, aliases)) {
    const direct = extractScalarText(candidate)
    if (direct) return direct
    if (isRecord(candidate)) {
      const nested = normalizedLookup(candidate, ['version', 'versionString', 'version_string'])
      const text = extractScalarText(nested)
      if (text) return text
    }
  }
  return null
}

function parseFileFormats(meta: JsonRecord): string[] {
  const pushText = (out: string[], value: unknown): void => {
    const text = extractScalarText(value)
    if (!text) return
    for (const part of text.split(/[,|;\s]+/)) {
      const item = part.trim()
      if (item) out.push(item)
    }
  }

  for (const candidate of collectCandidates(meta, FILE_FORMAT_ALIASES)) {
    const out: string[] = []
    if (Array.isArray(candidate)) {
      for (const item of candidate) {
        if (isRecord(item)) {
          const text =
            extractText(item, ['format', 'name', 'type', 'value', 'ext', 'extension', 'mime']) ??
            extractText(item)
          if (text) out.push(text)
        } else {
          pushText(out, item)
        }
      }
    } else if (isRecord(candidate)) {
      for (const key of Object.keys(candidate)) {
        if (!['count', 'total', 'length', 'size', 'num'].includes(key)) out.push(key)
      }
    } else {
      pushText(out, candidate)
    }
    const unique = Array.from(new Set(out.filter(Boolean)))
    if (unique.length > 0) return unique
  }
  return []
}

function parseWarningList(meta: JsonRecord): string[] {
  for (const candidate of collectCandidates(meta, WARNING_ALIASES)) {
    const items: string[] = []
    if (typeof candidate === 'string') {
      if (candidate.trim()) items.push(candidate.trim())
    } else if (Array.isArray(candidate)) {
      for (const item of candidate) {
        const text =
          extractText(item, ['message', 'msg', 'text', 'warning', 'name', 'label', 'value', 'code']) ||
          extractScalarText(item)
        if (text) items.push(text)
      }
    } else if (isRecord(candidate)) {
      const list = firstArrayProp(candidate, ['items', 'list', 'values', 'warnings', 'messages'])
      if (list) {
        for (const item of list) {
          const text =
            extractText(item, ['message', 'msg', 'text', 'warning', 'name', 'label', 'value', 'code']) ||
            extractScalarText(item)
          if (text) items.push(text)
        }
      } else {
        const text = extractText(candidate, ['message', 'msg', 'text', 'warning', 'name', 'label', 'value'])
        if (text) items.push(text)
      }
    }
    const unique = Array.from(new Set(items))
    if (unique.length > 0) return unique
  }
  return []
}

function parseTilesModelMetaRecord(meta: JsonRecord): TilesModelMeta {
  const tileCount = firstCountValue(meta, TILE_COUNT_ALIASES, (value) => toCount(value))
  const fileCount = firstCountValue(meta, FILE_COUNT_ALIASES, (value) => toCount(value))
  const modelFileCount = firstCountValue(meta, MODEL_FILE_COUNT_ALIASES, (value) => toCount(value))
  const featureCount = firstCountValue(meta, FEATURE_COUNT_ALIASES, (value) => toCount(value))
  const totalBytes = firstCountValue(meta, TOTAL_BYTES_ALIASES, (value) => toCount(value))
  const geometricError = firstCountValue(meta, GEOMETRIC_ERROR_ALIASES, (value) => toNumber(value))
  const fileFormats = parseFileFormats(meta)
  const warnings = parseWarningList(meta)
  const assetVersion =
    firstVersionText(meta, ASSET_VERSION_ALIASES) ?? firstVersionText(meta, VERSION_FALLBACK_ALIASES)
  const tilesetKey = firstText(meta, TILESET_KEY_ALIASES)
  const packagingMode = firstText(meta, PACKAGING_MODE_ALIASES)
  const boundingMethod = firstText(meta, BOUNDING_METHOD_ALIASES)
  const generator = firstText(meta, GENERATOR_ALIASES)
  const kind = firstText(meta, MODEL_KIND_ALIASES)
  const sourceFormat = firstText(meta, SOURCE_FORMAT_ALIASES)
  const targetFormat = firstText(meta, TARGET_FORMAT_ALIASES)

  let hasTileset: boolean | null = null
  for (const candidate of collectCandidates(meta, HAS_TILESET_ALIASES)) {
    const parsed = toBoolean(candidate)
    if (parsed !== null) {
      hasTileset = parsed
      break
    }
  }

  let extrusion = false
  for (const candidate of collectCandidates(meta, EXTRUSION_ALIASES)) {
    if (toBoolean(candidate) === true) {
      extrusion = true
      break
    }
  }

  const hasTileSignals = Boolean(
    tileCount !== null ||
      tilesetKey !== null ||
      packagingMode !== null ||
      geometricError !== null ||
      hasTileset === true ||
      extrusion,
  )

  const hasAny = Boolean(
    hasTileSignals ||
      fileCount !== null ||
      modelFileCount !== null ||
      fileFormats.length > 0 ||
      totalBytes !== null ||
      assetVersion !== null ||
      warnings.length > 0 ||
      kind !== null ||
      generator !== null ||
      featureCount !== null ||
      boundingMethod !== null,
  )

  return {
    kind,
    generator,
    tileCount,
    fileCount,
    modelFileCount,
    fileFormats,
    totalBytes,
    geometricError,
    assetVersion,
    tilesetKey,
    packagingMode,
    boundingMethod,
    sourceFormat,
    targetFormat,
    featureCount,
    warnings,
    hasTileset,
    hasAny,
    hasTileSignals,
  }
}

function isSingleModelMeta(single: ThreeModelMeta, tiles: TilesModelMeta): boolean {
  if (single.hasAny) return true
  const kind = normalizedMetaText(tiles.kind)
  if (kind && SINGLE_MODEL_KIND_TOKENS.some((token) => kind.includes(token))) return true
  const generator = normalizedMetaText(tiles.generator)
  if (generator && generator.includes('ingestthreemodel')) return true
  const targetFormat = normalizedMetaText(tiles.targetFormat)
  if (targetFormat && SINGLE_MODEL_TARGET_FORMATS.includes(targetFormat)) return true
  // probe 对单模型文件的探测结果：无 tileset 且仅 1 个模型文件
  if (tiles.hasTileset === false && tiles.modelFileCount === 1) return true
  return false
}

/**
 * 自适应解析 model_3d 的 metaJson：
 * - 命中 3D Tiles 强信号（tileCount / tilesetKey / tilesetPath / packagingMode / geometricError /
 *   hasTileset=true / extrusion 等）→ `tiles`，即使该元数据同时带有 vertexCount/triangleCount
 *   （extrude_3dtiles、convert_model_3d→3dtiles 等 3D Tiles 产物也会有这些统计）；
 * - 否则命中单体模型信号（包围盒/顶点/三角面/动画等统计、kind=three_model-ish、
 *   generator=ingest_three_model、单模型转换目标格式、probe 单模型结果）→ `single_model`；
 * - 其余合法 JSON → `empty`；空值 → `empty`；非法 JSON → `invalid`。
 * 判定只依赖 metaJson 内容，不依赖已移除的 three_model 类别。
 */
export function parseModel3dMeta(metaJson: unknown): Model3dMeta {
  const meta = parseMetaJson(metaJson)
  if (!meta) {
    const blank =
      metaJson === null ||
      metaJson === undefined ||
      (typeof metaJson === 'string' && !metaJson.trim())
    return {
      kind: blank ? 'empty' : 'invalid',
      single: emptyThreeModelMeta(),
      tiles: emptyTilesModelMeta(),
    }
  }

  const single = parseThreeModelMetaRecord(meta)
  const tiles = parseTilesModelMetaRecord(meta)
  let kind: Model3dMetadataKind
  if (tiles.hasTileSignals) {
    kind = 'tiles'
  } else if (isSingleModelMeta(single, tiles)) {
    kind = 'single_model'
  } else {
    kind = 'empty'
  }
  return { kind, single, tiles }
}

/* -------------------------------------------------------------------------- */
/* gravity_field                                                               */
/* -------------------------------------------------------------------------- */

function parseGrid(meta: JsonRecord): { width: number | null; height: number | null } {
  let width: number | null = null
  let height: number | null = null

  for (const candidate of collectCandidates(meta, GRID_CONTAINER_ALIASES)) {
    if (!isRecord(candidate)) continue
    const w = toNumber(normalizedLookup(candidate, GRID_WIDTH_ALIASES))
    const h = toNumber(normalizedLookup(candidate, GRID_HEIGHT_ALIASES))
    if (w !== null || h !== null) {
      width = w
      height = h
      break
    }
  }

  if (width === null) {
    for (const candidate of collectCandidates(meta, GRID_WIDTH_FALLBACK_ALIASES)) {
      const num = toNumber(candidate)
      if (num !== null) {
        width = num
        break
      }
    }
  }
  if (height === null) {
    for (const candidate of collectCandidates(meta, GRID_HEIGHT_FALLBACK_ALIASES)) {
      const num = toNumber(candidate)
      if (num !== null) {
        height = num
        break
      }
    }
  }

  return { width, height }
}

function parseTimeVarying(meta: JsonRecord): boolean | null {
  for (const candidate of collectCandidates(meta, TIME_VARYING_ALIASES)) {
    const parsed = toBoolean(candidate)
    if (parsed !== null) return parsed
  }
  return null
}

function parseEpochs(meta: JsonRecord): { epochs: string[]; count: number | null } {
  let numericCount: number | null = null

  for (const candidate of collectCandidates(meta, EPOCH_ARRAY_ALIASES)) {
    if (Array.isArray(candidate)) {
      return {
        epochs: candidate.map((item) => extractTimeLabel(item)).filter(Boolean),
        // 数量取数组长度优先（即使部分历元对象缺少可展示的标签）
        count: candidate.length,
      }
    }
    if (isRecord(candidate)) {
      const list = firstArrayProp(candidate, ['items', 'list', 'values', 'epochs', 'times', 'timestamps'])
      if (list) {
        return {
          epochs: list.map((item) => extractTimeLabel(item)).filter(Boolean),
          count: list.length,
        }
      }
      const direct = toCount(candidate)
      if (direct !== null && numericCount === null) numericCount = direct
      continue
    }
    const num = toNumber(candidate)
    if (num !== null && numericCount === null) numericCount = num
  }

  for (const candidate of collectCandidates(meta, EPOCH_COUNT_ALIASES)) {
    const num = toCount(candidate)
    if (num !== null) return { epochs: [], count: numericCount ?? num }
  }

  return { epochs: [], count: numericCount }
}

function parseRangeObject(candidate: JsonRecord): { start: string | null; end: string | null } | null {
  const start = extractTimeLabel(normalizedLookup(candidate, TIME_RANGE_START_KEYS))
  const end = extractTimeLabel(normalizedLookup(candidate, TIME_RANGE_END_KEYS))
  if (!start && !end) return null
  return { start: start || null, end: end || null }
}

function parseTimeRange(meta: JsonRecord): { start: string | null; end: string | null; raw: string | null } {
  for (const candidate of collectCandidates(meta, TIME_RANGE_ALIASES)) {
    if (typeof candidate === 'string' && candidate.trim()) {
      return { start: null, end: null, raw: candidate.trim() }
    }
    if (Array.isArray(candidate)) {
      const labels = candidate.map((item) => extractTimeLabel(item)).filter(Boolean)
      if (labels.length >= 2) {
        return { start: labels[0], end: labels[labels.length - 1], raw: null }
      }
      if (labels.length === 1) {
        return { start: labels[0], end: labels[0], raw: null }
      }
      continue
    }
    if (isRecord(candidate)) {
      const parsed = parseRangeObject(candidate)
      if (parsed) return { ...parsed, raw: null }
    }
  }

  // 兼容 { time: { start, end } } 之类的嵌套时间对象（字符串 time 不当作范围）
  for (const candidate of collectCandidates(meta, ['timeInfo', 'time_info', 'temporal', 'time'])) {
    if (!isRecord(candidate)) continue
    const parsed = parseRangeObject(candidate)
    if (parsed) return { ...parsed, raw: null }
  }

  const start = firstTime(meta, START_TIME_ALIASES)
  const end = firstTime(meta, END_TIME_ALIASES)
  if (start || end) return { start, end, raw: null }

  return { start: null, end: null, raw: null }
}

/**
 * 解析 gravity_field（重力数据，含静态/时变重力场）的扩展元数据。
 * 字段：quantity / unit / grid(width×height) / timeVarying / epochCount / epochs / timeRange。
 */
export function parseGravityFieldMeta(metaJson: unknown): GravityFieldMeta {
  const empty: GravityFieldMeta = {
    quantity: null,
    unit: null,
    gridWidth: null,
    gridHeight: null,
    gridText: '—',
    timeVarying: null,
    timeVaryingText: '—',
    epochs: [],
    epochCount: null,
    timeRangeStart: null,
    timeRangeEnd: null,
    timeRangeText: '—',
    hasAny: false,
  }
  const meta = parseMetaJson(metaJson)
  if (!meta) return empty

  // quantity 缺失时才回退 fieldType（避免 fieldType 抢在嵌套 quantity 之前）
  const quantity =
    firstText(meta, QUANTITY_PRIMARY_ALIASES) ?? firstText(meta, QUANTITY_FALLBACK_ALIASES)
  const unit = firstText(meta, UNIT_ALIASES)

  const { width, height } = parseGrid(meta)
  const timeVarying = parseTimeVarying(meta)
  const { epochs, count: epochCount } = parseEpochs(meta)
  const range = parseTimeRange(meta)

  let start = range.start
  let end = range.end
  const raw = range.raw

  if (!raw) {
    if (start === null && epochs.length > 0) start = epochs[0]
    if (end === null && epochs.length > 0) end = epochs[epochs.length - 1]
  }

  let timeRangeText = '—'
  if (raw) {
    timeRangeText = raw
  } else if (start && end) {
    timeRangeText = start === end ? start : `${start} → ${end}`
  } else if (start) {
    timeRangeText = `${start} → —`
  } else if (end) {
    timeRangeText = `— → ${end}`
  } else if (timeVarying === false) {
    timeRangeText = '静态（非时变）'
  }

  const gridText =
    width !== null && height !== null
      ? `${formatMetaRawNumber(width)} × ${formatMetaRawNumber(height)}`
      : width !== null
        ? `${formatMetaRawNumber(width)} × —`
        : height !== null
          ? `— × ${formatMetaRawNumber(height)}`
          : '—'

  const timeVaryingText =
    timeVarying === true ? '是（时变）' : timeVarying === false ? '否（静态）' : '—'

  const hasAny = Boolean(
    quantity !== null ||
      unit !== null ||
      width !== null ||
      height !== null ||
      timeVarying !== null ||
      epochCount !== null ||
      epochs.length > 0 ||
      start !== null ||
      end !== null ||
      raw !== null,
  )

  return {
    quantity,
    unit,
    gridWidth: width,
    gridHeight: height,
    gridText,
    timeVarying,
    timeVaryingText,
    epochs,
    epochCount,
    timeRangeStart: start,
    timeRangeEnd: end,
    timeRangeText,
    hasAny,
  }
}
