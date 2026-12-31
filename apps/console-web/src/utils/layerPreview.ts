import type {
  AssetCategory,
  BboxTuple,
  GisFolderTreeNodeView,
  GisLayerPreview,
  PreviewEngine,
  ServiceType,
} from '@/types/domain'
import { parseBbox } from './format'
import { flattenFolderTree } from './folders'
import {
  PREVIEW_ENGINE_OPTIONS,
  isLayerSupportedByEngine,
  layerSupportedEngines,
  recommendedPreviewEngine,
} from './previewEngine'

/** v1.14 图层预览：主列表资产分组顺序。 */
export const PREVIEW_CATEGORY_ORDER: AssetCategory[] = [
  'vector',
  'imagery',
  'terrain',
  'model_3d',
  'gravity_field',
  'geology',
]

/** 图层预览专用资产分组文案（不使用全站遗留的 CATEGORY_LABELS）。 */
export const PREVIEW_CATEGORY_LABELS: Record<AssetCategory, string> = {
  vector: '矢量数据',
  imagery: '栅格数据',
  terrain: '地形数据',
  model_3d: '三维模型',
  gravity_field: '重力数据',
  geology: '地质模型',
}

/** 三引擎展示顺序，与 PREVIEW_ENGINE_OPTIONS 保持一致。 */
export const PREVIEW_ENGINE_ORDER: PreviewEngine[] = PREVIEW_ENGINE_OPTIONS.map(
  (option) => option.value,
)

const PREVIEW_PROTOCOL_TAGS: Record<ServiceType, string> = {
  wms_wmts: 'WMS',
  wfs: 'WFS',
  mvt: 'MVT',
  terrain: 'Terrain',
  '3dtiles': '3DTiles',
  three_model: 'Model',
  gravity_field: 'Gravity',
  geology_model: 'Geology',
}

/** 单行图层条目右侧的极简协议标签。 */
export function previewProtocolTag(serviceType?: ServiceType | string | null): string {
  if (serviceType && serviceType in PREVIEW_PROTOCOL_TAGS) {
    return PREVIEW_PROTOCOL_TAGS[serviceType as ServiceType]
  }
  return '图层'
}

export function previewCategoryLabel(category?: AssetCategory | string | null): string {
  if (category && category in PREVIEW_CATEGORY_LABELS) {
    return PREVIEW_CATEGORY_LABELS[category as AssetCategory]
  }
  return '其他'
}

export interface PreviewLayerGroup {
  key: string
  label: string
  /** 完整路径（目录视图下作为 title 提示，避免同名目录歧义） */
  title: string
  /** 目录层级；分类分组恒为 0，用于目录视图缩进 */
  depth: number
  folder: boolean
  layers: GisLayerPreview[]
}

/** 按数据类型分组：矢量数据 / 栅格数据 / 地形数据 / 三维模型 / 重力数据 / 地质模型。 */
export function buildPreviewCategoryGroups(
  layers: readonly GisLayerPreview[],
): PreviewLayerGroup[] {
  const groups: PreviewLayerGroup[] = []
  const known = new Set<string>(PREVIEW_CATEGORY_ORDER)
  for (const category of PREVIEW_CATEGORY_ORDER) {
    const list = layers.filter((layer) => layer.category === category)
    if (list.length > 0) {
      groups.push({
        key: category,
        label: PREVIEW_CATEGORY_LABELS[category],
        title: PREVIEW_CATEGORY_LABELS[category],
        depth: 0,
        folder: false,
        layers: list,
      })
    }
  }
  const others = layers.filter((layer) => !known.has(layer.category))
  if (others.length > 0) {
    groups.push({
      key: 'other',
      label: '其他',
      title: '其他',
      depth: 0,
      folder: false,
      layers: others,
    })
  }
  return groups
}

function normalizeFolderId(folderId: number | null | undefined): number {
  return typeof folderId === 'number' && Number.isFinite(folderId) && folderId > 0 ? folderId : 0
}

/** 目录树中真实存在的文件夹 ID 集合。 */
export function collectPreviewFolderIds(
  tree: GisFolderTreeNodeView[] | null | undefined,
): Set<number> {
  return new Set(flattenFolderTree(tree).map(({ node }) => node.id))
}

/**
 * 按图层逻辑文件夹分组（先序）：只展示有图层的目录，未分类（含目录树中已不存在的 folderId）沉底。
 * 目录树缺失时回退为按 folderId / folderName 聚合，保证分组数量始终等于当前图层总数。
 */
export function buildPreviewFolderGroups(
  layers: readonly GisLayerPreview[],
  tree: GisFolderTreeNodeView[] | null | undefined,
): PreviewLayerGroup[] {
  const flat = flattenFolderTree(tree)
  if (flat.length === 0) {
    const byFolder = new Map<number, GisLayerPreview[]>()
    for (const layer of layers) {
      const key = normalizeFolderId(layer.folderId)
      const bucket = byFolder.get(key)
      if (bucket) bucket.push(layer)
      else byFolder.set(key, [layer])
    }
    const groups: PreviewLayerGroup[] = []
    const positiveIds = [...byFolder.keys()].filter((id) => id > 0).sort((a, b) => a - b)
    for (const id of positiveIds) {
      const list = byFolder.get(id) ?? []
      if (list.length === 0) continue
      const name = list.find((layer) => layer.folderName?.trim())?.folderName?.trim() || '未命名目录'
      groups.push({
        key: `folder-${id}`,
        label: name,
        title: name,
        depth: 1,
        folder: true,
        layers: list,
      })
    }
    const uncategorized = byFolder.get(0)
    if (uncategorized?.length) {
      groups.push({
        key: 'uncategorized',
        label: '未分类',
        title: '未分类',
        depth: 0,
        folder: true,
        layers: uncategorized,
      })
    }
    return groups
  }

  const validIds = new Set(flat.map(({ node }) => node.id))
  const buckets = new Map<number, GisLayerPreview[]>()
  const uncategorized: GisLayerPreview[] = []
  for (const layer of layers) {
    const folderId = normalizeFolderId(layer.folderId)
    if (folderId > 0 && validIds.has(folderId)) {
      const bucket = buckets.get(folderId)
      if (bucket) bucket.push(layer)
      else buckets.set(folderId, [layer])
    } else {
      uncategorized.push(layer)
    }
  }
  const groups: PreviewLayerGroup[] = []
  for (const { node, depth, path } of flat) {
    const list = buckets.get(node.id)
    if (!list?.length) continue
    groups.push({
      key: `folder-${node.id}`,
      label: node.name,
      title: path.map((item) => item.name).join(' / '),
      depth,
      folder: true,
      layers: list,
    })
  }
  if (uncategorized.length > 0) {
    groups.push({
      key: 'uncategorized',
      label: '未分类',
      title: '未分类',
      depth: 0,
      folder: true,
      layers: uncategorized,
    })
  }
  return groups
}

export interface PreviewLayerFilterOptions {
  keyword?: string
  /** null=全部目录；0=未分类；正整数=具体文件夹（含子孙） */
  folderId?: number | null
  /** 所选文件夹及其全部子孙 ID（由目录树计算） */
  subtreeIds?: Set<number> | null
  validFolderIds?: Set<number> | null
  hasFolderTree?: boolean
}

/** 目录 + 关键词（名称 / 标识）客户端筛选，不含公开/私有筛选。 */
export function filterPreviewLayers(
  layers: readonly GisLayerPreview[],
  options: PreviewLayerFilterOptions,
): GisLayerPreview[] {
  const keyword = (options.keyword ?? '').trim().toLowerCase()
  const folderId = options.folderId ?? null
  const validIds = options.validFolderIds ?? new Set<number>()
  const hasFolderTree = Boolean(options.hasFolderTree)
  return layers.filter((layer) => {
    if (keyword) {
      const matched =
        layer.name.toLowerCase().includes(keyword) || layer.slug.toLowerCase().includes(keyword)
      if (!matched) return false
    }
    if (folderId === null) return true
    const rawFolderId = normalizeFolderId(layer.folderId)
    const normalizedFolderId =
      hasFolderTree && rawFolderId > 0 && validIds.has(rawFolderId) ? rawFolderId : 0
    if (folderId === 0) return normalizedFolderId === 0
    if (normalizedFolderId === 0) return false
    return normalizedFolderId === folderId || Boolean(options.subtreeIds?.has(normalizedFolderId))
  })
}

/** 定位范围：优先 bbox，其次中心点（单点定位），均缺失则无法定位。 */
export function resolvePreviewLayerBbox(
  layer: Pick<GisLayerPreview, 'bbox' | 'centerLng' | 'centerLat'>,
): BboxTuple | null {
  const parsed = parseBbox(layer.bbox)
  if (parsed) return parsed
  if (
    typeof layer.centerLng === 'number' &&
    Number.isFinite(layer.centerLng) &&
    typeof layer.centerLat === 'number' &&
    Number.isFinite(layer.centerLat)
  ) {
    return [layer.centerLng, layer.centerLat, layer.centerLng, layer.centerLat]
  }
  return null
}

/**
 * 图层首选预览引擎：推荐引擎受支持时优先，否则回退到控制面声明的第一个兼容引擎。
 * 同时用于 `?layer` 直达与「其他引擎图层」的一键切换目标。
 */
export function preferredPreviewEngineForLayer(
  layer: Pick<GisLayerPreview, 'serviceType' | 'supportedEngines'>,
): PreviewEngine {
  const recommended = recommendedPreviewEngine(layer.serviceType)
  if (isLayerSupportedByEngine(layer, recommended)) return recommended
  return layerSupportedEngines(layer)[0] ?? recommended
}
