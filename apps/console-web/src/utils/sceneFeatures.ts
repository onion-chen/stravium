import { collectFeatureInfoColumns, formatFeatureInfoValue } from '@/utils/ogcRequests'
import type { FeatureInfoFeatureView, FeatureInfoPropertyRow } from '@/utils/ogcRequests'

/**
 * Cesium 3D Tiles 拾取到的要素（Cesium3DTileFeature / ModelFeature）的最小公共接口。
 * 两者都提供 getPropertyIds() / getProperty(name) / color。
 */
export interface TilesFeatureLike {
  getPropertyIds(results?: string[]): string[]
  getProperty(name: string): unknown
  color?: unknown
  featureId?: number | string
  tileset?: unknown
  primitive?: unknown
}

/** 白模要素被选中时的乘色高亮（琥珀黄，深/浅背景下均明显区别于白色模型）。 */
export const TILES_FEATURE_HIGHLIGHT_COLOR = '#fbbf24'

const FEATURE_ID_KEYS = ['id', 'ID', 'fid', 'FID', 'gid', 'GID', 'objectid', 'OBJECTID', 'ogc_fid', 'feature_id']

export function isTilesFeatureLike(value: unknown): value is TilesFeatureLike {
  if (!value || typeof value !== 'object') return false
  const candidate = value as Partial<TilesFeatureLike>
  return typeof candidate.getProperty === 'function' && typeof candidate.getPropertyIds === 'function'
}

function primitiveIdText(value: unknown): string | null {
  if (typeof value === 'string' && value.trim()) return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'bigint') return String(value)
  return null
}

/**
 * 将 Cesium 3D Tiles 要素统一转换为横向属性表的单行数据。
 * - 属性顺序遵循 getPropertyIds()；
 * - 值复用 GetFeatureInfo 的格式化规则（空值 —、数组/对象 JSON、长文本保留）；
 * - 要素 ID 依次取属性 id/fid/gid/objectid/ogc_fid 等，其次 Cesium featureId（batch/feature id）。
 */
export function extractTilesFeatureView(feature: TilesFeatureLike, index = 0): FeatureInfoFeatureView {
  let propertyIds: string[] = []
  try {
    const ids = feature.getPropertyIds()
    if (Array.isArray(ids)) propertyIds = ids.filter((key): key is string => typeof key === 'string')
  } catch {
    propertyIds = []
  }

  const raw: Record<string, unknown> = {}
  const properties: FeatureInfoPropertyRow[] = []
  const seen = new Set<string>()
  for (const key of propertyIds) {
    if (seen.has(key)) continue
    seen.add(key)
    let value: unknown
    try {
      value = feature.getProperty(key)
    } catch {
      value = undefined
    }
    raw[key] = value
    const formatted = formatFeatureInfoValue(value)
    properties.push({
      key,
      value,
      displayText: formatted.displayText,
      copyText: formatted.copyText,
      isEmpty: formatted.isEmpty,
    })
  }

  let featureId: string | null = null
  for (const key of FEATURE_ID_KEYS) {
    const candidate = primitiveIdText(raw[key])
    if (candidate) {
      featureId = candidate
      break
    }
  }
  if (!featureId) featureId = primitiveIdText(feature.featureId)

  return { index, featureId, properties, raw }
}

export interface SceneFeatureTableData {
  features: FeatureInfoFeatureView[]
  columns: string[]
}

/** 从单个拾取要素构建横向属性表数据（表头字段 = 该要素全部属性字段）。 */
export function buildSceneFeatureTable(feature: TilesFeatureLike): SceneFeatureTableData {
  const view = extractTilesFeatureView(feature, 0)
  return { features: [view], columns: collectFeatureInfoColumns([view]) }
}
