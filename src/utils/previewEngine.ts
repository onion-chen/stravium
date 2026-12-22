import type { ServiceType } from '@/types/domain'

/** 三引擎预览工作台的引擎标识（v1.6）。 */
export type PreviewEngine = 'openlayers' | 'cesium' | 'three'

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
    subtitle: '3D 地球 / 3D Tiles / 重力数据',
    hint: '叠加地形、3D Tiles、白模要素点查与重力数据渲染',
  },
  {
    value: 'three',
    label: 'Three.js',
    subtitle: '3D 单体模型 / 动画',
    hint: '加载 GLB/GLTF/OBJ/FBX/STL/PLY 单体模型，支持线框、自转与动画',
  },
]

export function previewEngineLabel(engine: PreviewEngine): string {
  return PREVIEW_ENGINE_OPTIONS.find((item) => item.value === engine)?.label || engine
}

/**
 * 服务类型 → 承载该图层的预览引擎（三引擎互斥归属，用于切换栏的可用图层计数）：
 * - OpenLayers：wms_wmts / wfs / mvt（以及未知类型的兜底）；
 * - Cesium：terrain / 3dtiles / gravity_field；
 * - Three.js：three_model。
 */
export function previewEngineForServiceType(serviceType?: ServiceType | string | null): PreviewEngine {
  if (serviceType === 'three_model') return 'three'
  if (serviceType === 'terrain' || serviceType === '3dtiles' || serviceType === 'gravity_field') return 'cesium'
  return 'openlayers'
}

/** 按服务类型统计三个引擎各自可用的图层数（与图层显隐无关，统计目录中可用图层）。 */
export function countPreviewEngineLayers(
  layers: Array<{ serviceType?: ServiceType | string | null }>,
): PreviewEngineCounts {
  const counts: PreviewEngineCounts = { openlayers: 0, cesium: 0, three: 0 }
  for (const layer of layers) {
    counts[previewEngineForServiceType(layer?.serviceType)] += 1
  }
  return counts
}

/**
 * 单个服务类型 → 推荐预览引擎：
 * - three_model → Three.js；
 * - terrain / 3dtiles / gravity_field → Cesium；
 * - OGC/矢量/影像 → OpenLayers。
 */
export function recommendedPreviewEngine(serviceType?: ServiceType | string | null): PreviewEngine {
  return previewEngineForServiceType(serviceType)
}

/**
 * 多个公开图层 → 推荐默认引擎：
 * 优先匹配仅能在 3D 引擎呈现的服务（Cesium → Three.js），否则使用 OpenLayers。
 * 手动切换始终可用；切换后的引擎由调用方保存，不会被自动推荐覆盖。
 */
export function recommendedEngineForLayers(
  layers: Array<{ serviceType?: ServiceType | string | null; visible?: boolean }>,
): PreviewEngine {
  const visibleTypes = layers.filter((layer) => layer.visible !== false).map((layer) => layer.serviceType)
  const types = visibleTypes.length ? visibleTypes : layers.map((layer) => layer.serviceType)
  if (types.some((type) => type === 'terrain' || type === '3dtiles' || type === 'gravity_field')) {
    return 'cesium'
  }
  if (types.some((type) => type === 'three_model')) return 'three'
  return 'openlayers'
}
