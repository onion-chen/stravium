import type { PreviewEngine, ServiceType } from '@/types/domain'

export type { PreviewEngine }

export interface PreviewEngineMeta {
  value: PreviewEngine
  label: string
  subtitle: string
  hint: string
}

export type PreviewEngineCounts = Record<PreviewEngine, number>

export const PREVIEW_ENGINE_OPTIONS: PreviewEngineMeta[] = [
  {
    value: 'openlayers',
    label: 'OpenLayers',
    subtitle: '2D 地图 / OGC 瓦片',
    hint: '叠加 WMS/WMTS、WFS、MVT 与矢量/影像空间范围',
  },
  {
    value: 'cesium',
    label: 'Cesium',
    subtitle: '3D 地球 / 3D Tiles / 重力数据 / 地质模型',
    hint: '叠加地形、3D Tiles、重力数据、地质模型、白模要素点查与重力数据渲染',
  },
  {
    value: 'three',
    label: 'Three.js',
    subtitle: '3D 单体模型 / 地质模型 / 动画',
    hint: '加载 GLB/GLTF/OBJ/FBX/STL/PLY 单体模型，以及钻孔地质模型（地层 GLB、贴图与钻孔柱）',
  },
]

export function previewEngineLabel(engine: PreviewEngine): string {
  return PREVIEW_ENGINE_OPTIONS.find((item) => item.value === engine)?.label || engine
}

/**
 * 服务类型 × 三引擎兼容矩阵（与 `gis-console-server` `GisLayerServiceImpl.SUPPORTED_ENGINES` 对齐）。
 * `wms_wmts` / `wfs` 同时支持 OpenLayers 与 Cesium；`geology_model` 同时支持 Three.js 与 Cesium。
 */
export const SUPPORTED_ENGINES_BY_SERVICE_TYPE: Record<ServiceType, PreviewEngine[]> = {
  wms_wmts: ['openlayers', 'cesium'],
  wfs: ['openlayers', 'cesium'],
  mvt: ['openlayers'],
  terrain: ['cesium'],
  '3dtiles': ['cesium'],
  gravity_field: ['cesium'],
  three_model: ['three'],
  geology_model: ['three', 'cesium'],
}

/** 按服务类型返回兼容预览引擎（未知类型兜底 OpenLayers）。 */
export function supportedEnginesForServiceType(
  serviceType?: ServiceType | string | null,
): PreviewEngine[] {
  const list = serviceType
    ? SUPPORTED_ENGINES_BY_SERVICE_TYPE[serviceType as ServiceType]
    : undefined
  return list && list.length > 0 ? [...list] : ['openlayers']
}

/**
 * 判断图层是否被指定引擎支持：
 * 优先读取控制面下发的 `layer.supportedEngines`（过滤合法引擎），缺省 / 空数组时回退本地兼容矩阵。
 */
export function isLayerSupportedByEngine(
  layer: {
    serviceType?: ServiceType | string | null
    supportedEngines?: PreviewEngine[] | null
  },
  engine: PreviewEngine,
): boolean {
  const declared = Array.isArray(layer?.supportedEngines)
    ? layer.supportedEngines.filter(
        (item): item is PreviewEngine =>
          item === 'openlayers' || item === 'cesium' || item === 'three',
      )
    : []
  if (declared.length > 0) return declared.includes(engine)
  return supportedEnginesForServiceType(layer?.serviceType).includes(engine)
}

/** 图层的兼容引擎列表（优先控制面 supportedEngines，兜底本地矩阵）。 */
export function layerSupportedEngines(layer: {
  serviceType?: ServiceType | string | null
  supportedEngines?: PreviewEngine[] | null
}): PreviewEngine[] {
  const declared = Array.isArray(layer?.supportedEngines)
    ? layer.supportedEngines.filter(
        (item): item is PreviewEngine =>
          item === 'openlayers' || item === 'cesium' || item === 'three',
      )
    : []
  return declared.length > 0 ? declared : supportedEnginesForServiceType(layer?.serviceType)
}

/**
 * 服务类型 → 推荐预览引擎（主引擎）：
 * - OpenLayers：wms_wmts / wfs / mvt（以及未知类型兜底）；
 * - Cesium：terrain / 3dtiles / gravity_field；
 * - Three.js：three_model / geology_model。
 */
export function previewEngineForServiceType(serviceType?: ServiceType | string | null): PreviewEngine {
  if (serviceType === 'three_model' || serviceType === 'geology_model') return 'three'
  if (serviceType === 'terrain' || serviceType === '3dtiles' || serviceType === 'gravity_field') {
    return 'cesium'
  }
  return 'openlayers'
}

/** 按服务类型统计三个引擎各自可用的图层数（兼容矩阵交叉计数，与显隐无关）。 */
export function countPreviewEngineLayers(
  layers: Array<{
    serviceType?: ServiceType | string | null
    supportedEngines?: PreviewEngine[] | null
  }>,
): PreviewEngineCounts {
  const counts: PreviewEngineCounts = { openlayers: 0, cesium: 0, three: 0 }
  for (const layer of layers) {
    const engines = layerSupportedEngines(layer || {})
    for (const engine of engines) {
      counts[engine] += 1
    }
  }
  return counts
}

/**
 * 单个服务类型 → 推荐预览引擎（与 `previewEngineForServiceType` 一致，保留 v1.6 导出名）。
 */
export function recommendedPreviewEngine(serviceType?: ServiceType | string | null): PreviewEngine {
  return previewEngineForServiceType(serviceType)
}

/**
 * 多个公开图层 → 推荐默认引擎：
 * 优先匹配仅能在 3D 引擎呈现的服务（Cesium 专属 → Cesium；Three.js / 地质模型 → Three.js），
 * 否则使用 OpenLayers。手动切换始终可用；切换后的引擎由调用方保存，不会被自动推荐覆盖。
 */
export function recommendedEngineForLayers(
  layers: Array<{
    serviceType?: ServiceType | string | null
    visible?: boolean
    supportedEngines?: PreviewEngine[] | null
  }>,
): PreviewEngine {
  const visible = layers.filter((layer) => layer.visible !== false)
  const candidates = visible.length ? visible : layers
  const types = candidates.map((layer) => layer.serviceType)
  // Cesium 专属（terrain / 3dtiles / gravity_field）优先；地质模型与 three_model 推荐 Three.js；
  // wms_wmts / wfs 虽也可在 Cesium 叠加，但默认仍推荐 OpenLayers。
  if (types.some((type) => type === 'terrain' || type === '3dtiles' || type === 'gravity_field')) {
    return 'cesium'
  }
  if (types.some((type) => type === 'three_model' || type === 'geology_model')) return 'three'
  return 'openlayers'
}
