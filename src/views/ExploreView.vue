<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NCheckbox,
  NCollapse,
  NCollapseItem,
  NEmpty,
  NIcon,
  NInput,
  NSlider,
  NSpin,
} from 'naive-ui'
import {
  CopyOutline,
  EyeOffOutline,
  EyeOutline,
  HelpCircleOutline,
  InformationCircleOutline,
  LocateOutline,
  OptionsOutline,
  RefreshOutline,
  SearchOutline,
  SettingsOutline,
} from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { fetchFolderTree } from '@/api/folders'
import { listLayers } from '@/api/layers'
import { listOpenLayers } from '@/api/openGis'
import DatasetDirectoryTree from '@/components/DatasetDirectoryTree.vue'
import MapWorkbench, { type WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import PageGuideTour from '@/components/PageGuideTour.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ThemeSwitcher from '@/components/ThemeSwitcher.vue'
import TechAmbientCanvas from '@/components/kinetic/TechAmbientCanvas.vue'
import { EXPLORE_GUIDE_STEPS } from '@/config/pageGuides'
import { usePageGuide } from '@/composables/usePageGuide'
import { useAuthStore } from '@/stores/auth'
import type {
  AssetCategory,
  BboxTuple,
  GisDataset,
  GisLayer,
  GisFolderTreeNodeView,
  GisFolderTreeResponse,
  OpenGisLayer,
} from '@/types/domain'
import { useTheme } from '@/composables/useTheme'
import {
  collectFolderSubtreeIds,
  findFolderById,
  flattenFolderTree,
} from '@/utils/folders'
import { copyText, parseBbox, toAbsoluteUrl } from '@/utils/format'
import { CATEGORY_LABELS, normalizeServiceVersion } from '@/utils/gisMeta'
import {
  PREVIEW_ENGINE_OPTIONS,
  countPreviewEngineLayers,
  isLayerSupportedByEngine,
  layerSupportedEngines,
  previewEngineLabel,
  recommendedEngineForLayers,
  recommendedPreviewEngine,
  type PreviewEngine,
} from '@/utils/previewEngine'

const CesiumWorkbench = defineAsyncComponent(() => import('@/components/CesiumWorkbench.vue'))
const GeologyThreeWorkbench = defineAsyncComponent(
  () => import('@/components/GeologyThreeWorkbench.vue'),
)
const ThreeWorkbench = defineAsyncComponent(() => import('@/components/ThreeWorkbench.vue'))

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()
const { isLight } = useTheme()

// setup 同步判定登录态（未登录时首帧即不渲染指引按钮 / 挂载点）
authStore.syncFromStorage()

/**
 * Explore 轻量指引（仅已登录可用）：完成态按 userId/username 持久化，与 ConsoleLayout 使用同一 userKey。
 * 不启用 composable 自带自动首开，由页面在「身份 + 图层目录」都就绪后再 tryAutoOpen()，
 * 确保稳定目标已渲染，避免在目录加载前弹出。
 */
const {
  visible: guideVisible,
  open: openGuide,
  close: closeGuide,
  complete: completeGuide,
  canOpen: guideCanOpen,
  tryAutoOpen: tryAutoOpenGuide,
} = usePageGuide('explore', { autoOpen: false })

const loading = ref(false)
const loadError = ref('')
/** 公开图层目录是否已完成首次加载（成功或失败）；用于等目录与身份都就绪后再尝试自动打开指引 */
const catalogLoaded = ref(false)
/** 仅当已登录且用户身份（user）就绪时为 true；匿名访问恒为 false */
const guideAuthReady = ref(false)
const openLayers = ref<OpenGisLayer[]>([])
/** 数据集逻辑目录树（scope=dataset），供左侧「数据集目录」按目录筛选图层。 */
const datasetTree = ref<GisFolderTreeResponse | null>(null)
const directoryLoading = ref(false)
const directoryError = ref('')
/** 当前数据集目录：null=全部，0=未分类，正整数=具体文件夹（含子目录）。 */
const selectedDirectoryId = ref<number | null>(null)
/** 数据集 → 所属数据集文件夹；图层 → 所属数据集（均来自管理端接口，仅用于目录映射）。 */
const datasetFolderByDataset = ref<Map<number, number | null>>(new Map())
const layerDatasetId = ref<Map<number, number>>(new Map())
const directoryReady = ref(false)
let directoryRequestSeq = 0
const mapRef = ref<InstanceType<typeof MapWorkbench> | null>(null)
const focusBbox = ref<BboxTuple | null>(null)
/** v1.6 三引擎预览：null 表示采用按图层类型自动推荐的引擎；用户手动切换后固定为用户所选。 */
const selectedEngine = ref<PreviewEngine | null>(null)

/** 三引擎各自维护独立的勾选状态；透明度按图层 id 跨引擎共享。 */
const visibleByEngine = reactive<Record<PreviewEngine, Record<string, boolean>>>({
  openlayers: {},
  cesium: {},
  three: {},
})
const opacityById = reactive<Record<string, number>>({})
const expandedLayerIds = reactive<Record<string, boolean>>({})
const searchQuery = ref('')
const onlyCurrentEngine = ref(false)

/** Cesium 下同一时刻仅挂载一个实例的服务类型（单选互斥）。 */
const CESIUM_SINGLE_SELECT_TYPES = new Set<OpenGisLayer['serviceType']>([
  'terrain',
  'gravity_field',
  'geology_model',
])

const categoryOrder: AssetCategory[] = [
  'vector',
  'imagery',
  'terrain',
  'model_3d',
  'gravity_field',
  'geology',
]

/** 三引擎可见状态键顺序（与 PREVIEW_ENGINE_OPTIONS 一致）。 */
const PREVIEW_ENGINES: PreviewEngine[] = PREVIEW_ENGINE_OPTIONS.map((option) => option.value)

const hasUnsupportedLayers = computed(() =>
  openLayers.value.some((layer) => !isLayerSupportedByEngine(layer, activeEngine.value)),
)

const validDatasetFolderIds = computed(
  () => new Set(flattenFolderTree(datasetTree.value?.tree).map(({ node }) => node.id)),
)

/** 当前图层所属的数据集文件夹；数据集缺失或文件夹已不存在时归入「未分类」。 */
const layerDirectoryFolderIds = computed(() => {
  const result = new Map<number, number | null>()
  for (const layer of openLayers.value) {
    const datasetId = layerDatasetId.value.get(layer.id)
    let folderId =
      datasetId === undefined ? null : (datasetFolderByDataset.value.get(datasetId) ?? null)
    if (folderId !== null && !validDatasetFolderIds.value.has(folderId)) folderId = null
    result.set(layer.id, folderId)
  }
  return result
})

const selectedDirectorySubtreeIds = computed<Set<number> | null>(() => {
  const selected = selectedDirectoryId.value
  if (selected === null || selected === 0) return null
  return collectFolderSubtreeIds(datasetTree.value?.tree, selected)
})

function matchesSelectedDirectory(layer: OpenGisLayer): boolean {
  const selected = selectedDirectoryId.value
  if (selected === null || !directoryReady.value) return true
  const folderId = layerDirectoryFolderIds.value.get(layer.id) ?? null
  if (selected === 0) return folderId === null
  if (folderId === null) return false
  return folderId === selected || Boolean(selectedDirectorySubtreeIds.value?.has(folderId))
}

const layersInSelectedDirectory = computed(() =>
  openLayers.value.filter((layer) => matchesSelectedDirectory(layer)),
)

/** 数据集目录角标：各文件夹（含子目录）内可浏览的图层数；未分类含数据集缺失的图层。 */
const directoryLayerCounts = computed(() => {
  const directByFolder = new Map<number, number>()
  let uncategorizedCount = 0
  for (const layer of openLayers.value) {
    const folderId = layerDirectoryFolderIds.value.get(layer.id) ?? null
    if (folderId === null) {
      uncategorizedCount += 1
    } else {
      directByFolder.set(folderId, (directByFolder.get(folderId) ?? 0) + 1)
    }
  }
  const folderCounts: Record<number, number> = {}
  const sumSubtree = (node: GisFolderTreeNodeView): number => {
    let total = directByFolder.get(node.id) ?? 0
    for (const child of node.children ?? []) total += sumSubtree(child)
    folderCounts[node.id] = total
    return total
  }
  for (const node of datasetTree.value?.tree ?? []) sumSubtree(node)
  return {
    totalCount: openLayers.value.length,
    uncategorizedCount,
    folderCounts,
  }
})

const filteredLayers = computed(() => {
  const kw = searchQuery.value.trim().toLowerCase()
  return openLayers.value.filter((l) => {
    if (!matchesSelectedDirectory(l)) return false
    if (onlyCurrentEngine.value && !isLayerSupportedByEngine(l, activeEngine.value)) {
      return false
    }
    if (!kw) return true
    return l.name.toLowerCase().includes(kw) || l.slug.toLowerCase().includes(kw)
  })
})

const groupedLayers = computed(() => {
  const groups: Array<{
    category: AssetCategory
    label: string
    layers: OpenGisLayer[]
  }> = []
  for (const cat of categoryOrder) {
    const list = filteredLayers.value.filter((l) => l.category === cat)
    if (list.length > 0) {
      groups.push({
        category: cat,
        label: CATEGORY_LABELS[cat],
        layers: list,
      })
    }
  }
  return groups
})

const filteredEmptyDescription = computed(() => {
  if (
    directoryReady.value &&
    selectedDirectoryId.value !== null &&
    layersInSelectedDirectory.value.length === 0
  ) {
    return '当前目录下暂无可浏览图层'
  }
  if (onlyCurrentEngine.value && !searchQuery.value) return '当前引擎暂无兼容图层'
  return '未找到匹配的图层'
})

const defaultExpandedGroups = computed(() => groupedLayers.value.map((g) => g.category))

const engineSupportedLayers = computed(() =>
  openLayers.value.filter((layer) => isLayerSupportedByEngine(layer, activeEngine.value)),
)

function isLayerVisible(layerId: number, engine: PreviewEngine = activeEngine.value): boolean {
  return Boolean(visibleByEngine[engine][String(layerId)])
}

function setLayerVisible(layer: OpenGisLayer, engine: PreviewEngine, checked: boolean) {
  const key = String(layer.id)
  visibleByEngine[engine][key] = checked
  if (!checked) return
  if (engine === 'cesium' && CESIUM_SINGLE_SELECT_TYPES.has(layer.serviceType)) {
    for (const item of openLayers.value) {
      if (item.id !== layer.id && item.serviceType === layer.serviceType) {
        visibleByEngine.cesium[String(item.id)] = false
      }
    }
    return
  }
  if (engine === 'three') {
    if (layer.serviceType === 'geology_model') {
      for (const item of openLayers.value) {
        if (
          item.id !== layer.id &&
          (item.serviceType === 'geology_model' || item.serviceType === 'three_model')
        ) {
          visibleByEngine.three[String(item.id)] = false
        }
      }
    } else if (layer.serviceType === 'three_model') {
      for (const item of openLayers.value) {
        if (item.serviceType === 'geology_model') {
          visibleByEngine.three[String(item.id)] = false
        }
      }
    }
  }
}

function isSingleSelectInEngine(layer: OpenGisLayer, engine: PreviewEngine): boolean {
  if (engine === 'cesium') return CESIUM_SINGLE_SELECT_TYPES.has(layer.serviceType)
  if (engine === 'three') return layer.serviceType === 'geology_model'
  return false
}

function showSingleSelectBadge(layer: OpenGisLayer): boolean {
  if (!isLayerSupportedByEngine(layer, activeEngine.value)) return false
  if (!isSingleSelectInEngine(layer, activeEngine.value)) return false
  return (
    engineSupportedLayers.value.filter((item) => item.serviceType === layer.serviceType).length >= 2
  )
}

const visibleCount = computed(() =>
  engineSupportedLayers.value.reduce(
    (acc, l) => acc + (isLayerVisible(l.id, activeEngine.value) ? 1 : 0),
    0,
  ),
)

/** 当前引擎有公开图层但一个都未勾选：显示轻量非阻塞提示条（与登录 / 指引无关，匿名同样适用）。 */
const showEmptySelectionHint = computed(
  () => openLayers.value.length > 0 && visibleCount.value === 0,
)

const maxSelectableCount = computed(() => {
  const supported = engineSupportedLayers.value
  if (!supported.length) return 0
  if (activeEngine.value === 'openlayers') return supported.length
  if (activeEngine.value === 'cesium') {
    let count = 0
    const seenSingleTypes = new Set<OpenGisLayer['serviceType']>()
    for (const layer of supported) {
      if (CESIUM_SINGLE_SELECT_TYPES.has(layer.serviceType)) {
        if (!seenSingleTypes.has(layer.serviceType)) {
          seenSingleTypes.add(layer.serviceType)
          count += 1
        }
      } else {
        count += 1
      }
    }
    return count
  }
  const standaloneCount = supported.filter((l) => l.serviceType === 'three_model').length
  return standaloneCount > 0 ? standaloneCount : 1
})

const allVisible = computed(
  () => maxSelectableCount.value > 0 && visibleCount.value >= maxSelectableCount.value,
)

function toggleAllVisible() {
  const engine = activeEngine.value
  const supported = engineSupportedLayers.value
  if (allVisible.value) {
    for (const l of supported) {
      visibleByEngine[engine][String(l.id)] = false
    }
    return
  }
  if (engine === 'openlayers') {
    for (const l of supported) {
      visibleByEngine.openlayers[String(l.id)] = true
    }
    return
  }
  if (engine === 'cesium') {
    const pickedSingleTypes = new Set<OpenGisLayer['serviceType']>()
    for (const l of supported) {
      if (CESIUM_SINGLE_SELECT_TYPES.has(l.serviceType)) {
        const alreadyPicked = supported.some(
          (other) =>
            other.serviceType === l.serviceType && visibleByEngine.cesium[String(other.id)],
        )
        if (!alreadyPicked && !pickedSingleTypes.has(l.serviceType)) {
          pickedSingleTypes.add(l.serviceType)
          visibleByEngine.cesium[String(l.id)] = true
        }
      } else {
        visibleByEngine.cesium[String(l.id)] = true
      }
    }
    return
  }
  const standalone = supported.filter((l) => l.serviceType === 'three_model')
  if (standalone.length > 0) {
    for (const l of supported) {
      visibleByEngine.three[String(l.id)] = l.serviceType === 'three_model'
    }
  } else {
    const firstGeo = supported.find((l) => l.serviceType === 'geology_model')
    if (firstGeo) setLayerVisible(firstGeo, 'three', true)
  }
}

function toggleLayerOptions(id: number) {
  const key = String(id)
  expandedLayerIds[key] = !expandedLayerIds[key]
}

function jumpTargetEngine(layer: OpenGisLayer): PreviewEngine {
  return recommendedPreviewEngine(layer.serviceType)
}

function jumpToLayerEngine(layer: OpenGisLayer) {
  const target = jumpTargetEngine(layer)
  selectedEngine.value = target
  setLayerVisible(layer, target, true)
  if (target !== 'three') {
    locateLayer(layer)
  }
}

function layerCardClass(layer: OpenGisLayer): string {
  const supported = isLayerSupportedByEngine(layer, activeEngine.value)
  const visible = isLayerVisible(layer.id, activeEngine.value)
  if (isLight.value) {
    if (!supported) {
      return 'bg-slate-100/80 border-slate-200/80 opacity-70'
    }
    return visible
      ? 'bg-blue-50/75 border-blue-500/45 shadow-[inset_3px_0_0_#2563eb]'
      : 'bg-white border-slate-200 opacity-80 hover:opacity-100 hover:border-blue-300/70'
  }
  if (!supported) {
    return 'bg-[#070d1c]/60 border-slate-800/80 opacity-65'
  }
  return visible
    ? 'bg-cyan-500/12 border-cyan-400/55 shadow-[inset_3px_0_0_#00e5ff,0_0_18px_-8px_rgba(0,229,255,0.45)]'
    : 'bg-[#0b1426]/80 border-slate-700/55 opacity-80 hover:opacity-100 hover:border-cyan-400/40'
}

function supportsOpacityInEngine(layer: OpenGisLayer): boolean {
  if (activeEngine.value === 'openlayers') {
    return layer.serviceType === 'wms_wmts' || layer.serviceType === 'mvt'
  }
  if (activeEngine.value === 'cesium') {
    return layer.serviceType === 'wms_wmts'
  }
  return false
}

function resolveLayerBbox(layer: OpenGisLayer): BboxTuple | null {
  const parsed = parseBbox(layer.bbox)
  if (parsed) return parsed
  if (layer.centerLng !== null && layer.centerLat !== null) {
    return [layer.centerLng, layer.centerLat, layer.centerLng, layer.centerLat]
  }
  return null
}

function buildWorkbenchItems(engine: PreviewEngine): WorkbenchLayerItem[] {
  return openLayers.value.map((l) => {
    const key = String(l.id)
    return {
      id: l.id,
      slug: l.slug,
      name: l.name,
      serviceType: l.serviceType,
      serviceVersion: normalizeServiceVersion(l.serviceType, l.serviceVersion),
      category: l.category,
      serviceUrl: l.serviceUrl,
      styleVersion: l.styleVersion,
      styleJson: l.styleJson ?? null,
      supportedEngines: l.supportedEngines,
      visible: Boolean(visibleByEngine[engine][key]),
      opacity: opacityById[key] ?? 0.9,
      minZoom: l.minZoom,
      maxZoom: l.maxZoom,
      bbox: parseBbox(l.bbox),
    }
  })
}

/** OpenLayers 地图仅传入兼容的 2D OGC 图层（WMS/WMTS、WFS、MVT） */
const openLayersItems = computed(() =>
  buildWorkbenchItems('openlayers').filter((layer) =>
    isLayerSupportedByEngine(layer, 'openlayers'),
  ),
)
/** Cesium 场景叠加栅格/矢量（WMS/WMTS、WFS）、地形、3D Tiles、重力数据与地质模型 */
const sceneLayers = computed(() =>
  buildWorkbenchItems('cesium').filter((layer) => isLayerSupportedByEngine(layer, 'cesium')),
)
/** Three.js 引擎加载 three_model 单体模型与 geology_model 地质模型 */
const threeLayers = computed(() =>
  buildWorkbenchItems('three').filter((layer) => isLayerSupportedByEngine(layer, 'three')),
)
/** 仅当有已勾选的地质模型图层时才切换到地质模型 Three 舞台 */
const hasGeologyThreeLayers = computed(() =>
  threeLayers.value.some((layer) => layer.visible && layer.serviceType === 'geology_model'),
)

/** 默认推荐引擎由当前公开图层的 serviceType 决定，同时允许手动切换任一引擎。 */
const recommendedEngine = computed<PreviewEngine>(() => recommendedEngineForLayers(openLayers.value))
const activeEngine = computed<PreviewEngine>(() => selectedEngine.value ?? recommendedEngine.value)

/** 三引擎按钮直接展示各自兼容的图层数（按兼容矩阵交叉计数，与 Cesium / OpenLayers / Three 工作台一致）。 */
const engineCounts = computed(() => countPreviewEngineLayers(openLayers.value))
const engineOptions = computed(() =>
  PREVIEW_ENGINE_OPTIONS.map((option) => ({
    ...option,
    count: engineCounts.value[option.value],
  })),
)

function normalizeBboxTuple(bbox: BboxTuple): BboxTuple {
  const [lngA, latA, lngB, latB] = bbox
  return [Math.min(lngA, lngB), Math.min(latA, latB), Math.max(lngA, lngB), Math.max(latA, latB)]
}

function unionBboxes(list: BboxTuple[]): BboxTuple | null {
  if (!list.length) return null
  let minLng = Infinity
  let minLat = Infinity
  let maxLng = -Infinity
  let maxLat = -Infinity
  for (const bbox of list) {
    minLng = Math.min(minLng, bbox[0])
    minLat = Math.min(minLat, bbox[1])
    maxLng = Math.max(maxLng, bbox[2])
    maxLat = Math.max(maxLat, bbox[3])
  }
  if (![minLng, minLat, maxLng, maxLat].every((value) => Number.isFinite(value))) return null
  return [minLng, minLat, maxLng, maxLat]
}

/**
 * 首屏自动取景目标：当前可见图层的联合 bbox；可见图层均无有效 bbox 时，
 * 不自动定位到任何未勾选图层（保持世界视图）。仅作为 MapWorkbench 首次自动适配的输入，
 * 后续显隐切换、手动定位 / 适配按钮不受它影响。
 */
const initialFitBbox = computed<BboxTuple | null>(() => {
  const layers = openLayers.value.filter((l) => isLayerSupportedByEngine(l, 'openlayers'))
  if (!layers.length) return null
  const isVisible = (layer: OpenGisLayer) => visibleByEngine.openlayers[String(layer.id)] === true
  const visibleBboxes = layers
    .filter(isVisible)
    .map((layer) => parseBbox(layer.bbox))
    .filter((bbox): bbox is BboxTuple => bbox !== null)
    .map(normalizeBboxTuple)
  return visibleBboxes.length ? unionBboxes(visibleBboxes) : null
})

function selectEngine(engine: PreviewEngine) {
  selectedEngine.value = engine
}

/** 将三引擎的全部可见状态置为 false（保留键结构，便于后续精确勾选）。 */
function resetVisibleState() {
  for (const engine of PREVIEW_ENGINES) {
    for (const key of Object.keys(visibleByEngine[engine])) {
      visibleByEngine[engine][key] = false
    }
  }
}

/**
 * 单个图层的首选预览引擎：优先推荐引擎，其次控制面声明的兼容引擎。
 * 多引擎兼容图层（wms_wmts / wfs / geology_model）只启用一个引擎，避免同一图层同时叠三处。
 */
function preferredEngineForLayer(layer: OpenGisLayer): PreviewEngine {
  const recommended = recommendedPreviewEngine(layer.serviceType)
  if (isLayerSupportedByEngine(layer, recommended)) return recommended
  return layerSupportedEngines(layer)[0] ?? recommended
}

/**
 * `?layer=<slug>` 精准定位：重置三引擎全部可见状态，仅为目标图层在其首选引擎勾选一次，
 * 并按既有单选互斥规则保持其它图层全部未勾选；slug 不存在时回退为全部未勾选。
 * 目标不在推荐引擎时（如声明仅兼容 Cesium 的 WMS）同时切到该引擎，确保能直接看到目标。
 */
function applyLayerQuerySelection(layers: OpenGisLayer[]): OpenGisLayer | null {
  const raw = route.query.layer
  const slug = (Array.isArray(raw) ? raw[0] : raw)?.toString().trim() ?? ''
  if (!slug) return null
  resetVisibleState()
  const target = layers.find((layer) => layer.slug === slug)
  if (!target) return null
  const engine = preferredEngineForLayer(target)
  visibleByEngine[engine][String(target.id)] = true
  selectedEngine.value = engine
  return target
}

let layerQueryApplied = false

/**
 * 初始化 / 刷新目录的按需勾选状态（v1.11）：
 * - 新加载图层在 openlayers / cesium / three 下默认全部 false，不再默认全选或自动勾选首层；
 * - 「刷新目录」只保留刷新前用户已手动勾选且当前仍兼容的 (engine, id) 状态，新出现图层为 false；
 * - 已从目录消失的图层 id 清理残留状态；
 * - `?layer=<slug>` 仅在首次拿到非空目录时应用一次，之后刷新尊重用户手动勾选。
 */
function initLayerSelectionDefaults(layers: OpenGisLayer[]): void {
  const ids = new Set(layers.map((layer) => String(layer.id)))
  for (const engine of PREVIEW_ENGINES) {
    for (const key of Object.keys(visibleByEngine[engine])) {
      if (!ids.has(key)) delete visibleByEngine[engine][key]
    }
  }
  for (const key of Object.keys(opacityById)) {
    if (!ids.has(key)) delete opacityById[key]
  }
  for (const key of Object.keys(expandedLayerIds)) {
    if (!ids.has(key)) delete expandedLayerIds[key]
  }
  for (const layer of layers) {
    const key = String(layer.id)
    if (opacityById[key] === undefined) opacityById[key] = 0.9
    for (const engine of PREVIEW_ENGINES) {
      const supported = isLayerSupportedByEngine(layer, engine)
      // 仅保留刷新前用户已勾选（true）且仍兼容的状态；其余（新图层、不可用引擎）一律 false
      const wasVisible = visibleByEngine[engine][key] === true
      visibleByEngine[engine][key] = supported && wasVisible
    }
  }
}

async function fetchOpenLayers() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await listOpenLayers()
    openLayers.value = Array.isArray(data) ? data : []
    initLayerSelectionDefaults(openLayers.value)
    if (!layerQueryApplied && openLayers.value.length > 0) {
      layerQueryApplied = true
      applyLayerQuerySelection(openLayers.value)
    }
    // 等目录、显隐状态与三引擎栏渲染完成后再显式触发首屏取景，避免按旧布局 / 空图层计算
    await nextTick()
    mapRef.value?.refreshViewport()
  } catch {
    loadError.value = '暂无法获取图层目录，请确认 gis-console-server 服务是否正常运行。'
    openLayers.value = []
  } finally {
    loading.value = false
    catalogLoaded.value = true
  }
}

/** 分页拉取全部数据集（单页上限 100），仅用于把图层映射到其所属的数据集目录。 */
async function fetchAllDatasets(): Promise<GisDataset[]> {
  const all: GisDataset[] = []
  let page = 1
  let total = 0
  do {
    const result = await listDatasets({ page, size: 100 }, { silentError: true })
    const list = Array.isArray(result?.list) ? result.list : []
    all.push(...list)
    total = Number.isFinite(result?.total) ? result.total : all.length
    if (list.length === 0) break
    page += 1
  } while (all.length < total && page <= 100)
  return all
}

/** 分页拉取全部已启用图层（管理端视图），用于把当前目录图层映射回所属数据集。 */
async function fetchAllAdminLayers(): Promise<GisLayer[]> {
  const all: GisLayer[] = []
  let page = 1
  let total = 0
  do {
    const result = await listLayers(
      { page, size: 100, enabled: true },
      { silentError: true },
    )
    const list = Array.isArray(result?.list) ? result.list : []
    all.push(...list)
    total = Number.isFinite(result?.total) ? result.total : all.length
    if (list.length === 0) break
    page += 1
  } while (all.length < total && page <= 100)
  return all
}

/**
 * 加载左侧「数据集目录」及图层归属映射：
 * - 目录树取数据集作用域（scope=dataset）；
 * - 数据集列表提供 datasetId → folderId；
 * - 管理端已启用图层列表提供 layerId → datasetId，仅用于映射，不改变当前公开图层数据源。
 * 三者任一失败则保留已有目录映射并提示重试，不影响图层列表与地图预览。
 */
async function fetchDatasetDirectory() {
  if (!authStore.isAuthenticated) return
  const seq = ++directoryRequestSeq
  directoryLoading.value = true
  directoryError.value = ''
  try {
    const [tree, datasets, adminLayers] = await Promise.all([
      fetchFolderTree('dataset', { silentError: true }),
      fetchAllDatasets(),
      fetchAllAdminLayers(),
    ])
    if (seq !== directoryRequestSeq) return
    datasetTree.value = {
      scope: tree?.scope ?? 'dataset',
      totalCount: Math.max(0, Number(tree?.totalCount) || 0),
      uncategorizedCount: Math.max(0, Number(tree?.uncategorizedCount) || 0),
      tree: Array.isArray(tree?.tree) ? tree.tree : [],
    }
    const nextFolderByDataset = new Map<number, number | null>()
    for (const dataset of datasets) {
      nextFolderByDataset.set(dataset.id, dataset.folderId ?? null)
    }
    const nextLayerDataset = new Map<number, number>()
    for (const layer of adminLayers) {
      nextLayerDataset.set(layer.id, layer.datasetId)
    }
    datasetFolderByDataset.value = nextFolderByDataset
    layerDatasetId.value = nextLayerDataset
    directoryReady.value = true
    const selected = selectedDirectoryId.value
    if (selected !== null && selected > 0 && !findFolderById(datasetTree.value.tree, selected)) {
      selectedDirectoryId.value = null
    }
  } catch {
    if (seq !== directoryRequestSeq) return
    directoryError.value = '数据集目录加载失败，请稍后重试'
  } finally {
    if (seq === directoryRequestSeq) directoryLoading.value = false
  }
}

function handleRefreshCatalog() {
  void fetchOpenLayers()
  if (guideAuthReady.value) void fetchDatasetDirectory()
}

function handleDirectorySelect(value: number | null) {
  if (selectedDirectoryId.value === value) return
  selectedDirectoryId.value = value
}

function locateLayer(layer: OpenGisLayer) {
  const bbox = resolveLayerBbox(layer)
  if (!bbox) return
  focusBbox.value = null
  requestAnimationFrame(() => {
    focusBbox.value = bbox
  })
}

function copyServiceUrl(layer: OpenGisLayer) {
  void copyText(toAbsoluteUrl(layer.serviceUrl), `已复制 ${layer.name} 的服务地址`)
}

// MapWorkbench 在非 OpenLayers 引擎下以 v-show 隐藏：切回时同步画布尺寸并补做待处理的首次取景 / 定位
watch(activeEngine, async (engine) => {
  if (engine !== 'openlayers') return
  await nextTick()
  requestAnimationFrame(() => {
    mapRef.value?.refreshViewport()
  })
})

/**
 * 解析已登录身份：/explore 是 public 路由，从控制台 window.open 新标签打开时
 * localStorage 已有 token 但 Pinia 的 authStore.user 仍为 null，这里补拉 /auth/me；
 * 拉取失败（token 失效 / 接口不可用）则 logout 并按匿名处理，绝不启用指引。
 */
async function validateStoredSession(): Promise<boolean> {
  const token = authStore.token
  if (!token) return false
  const base = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')
  try {
    // 公开页自校验：不走全局 axios 拦截器，避免失效 token 的 401 触发全局跳转 /login
    const response = await fetch(`${base}/api/v1/auth/me`, {
      headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' },
      cache: 'no-store',
    })
    if (!response.ok) return false
    const payload = (await response.json()) as { code?: number } | null
    return payload?.code === 0
  } catch {
    return false
  }
}

async function initGuideAuth(): Promise<void> {
  authStore.syncFromStorage()
  if (!authStore.isAuthenticated) {
    guideAuthReady.value = false
    return
  }
  if (!authStore.user) {
    const sessionValid = await validateStoredSession()
    if (!sessionValid) {
      // token 已失效或身份接口不可用：按匿名处理（/explore 公开页继续可用），不渲染任何指引
      authStore.logout()
      guideAuthReady.value = false
      return
    }
    try {
      await authStore.fetchMe()
    } catch {
      authStore.logout()
    }
  }
  guideAuthReady.value = authStore.isAuthenticated === true && Boolean(authStore.user)
  if (guideAuthReady.value) void fetchDatasetDirectory()
}

let guideAutoOpenScheduled = false

/**
 * 等「用户身份 + 图层目录」都就绪后再尝试自动首开一次 Explore 轻量指引。
 * 延迟 500ms 让 PageGuideTour 测量到已渲染的目录 / 引擎栏 / 定位 / 复制目标；
 * 是否真正打开仍由 usePageGuide 校验（已登录、userKey 就绪、未完成）。
 */
function scheduleGuideAutoOpen(): void {
  if (guideAutoOpenScheduled) return
  if (!guideAuthReady.value || !catalogLoaded.value) return
  if (authStore.isAuthenticated !== true || !authStore.user) return
  guideAutoOpenScheduled = true
  window.setTimeout(() => {
    if (authStore.isAuthenticated !== true || !authStore.user) return
    tryAutoOpenGuide()
  }, 500)
}

watch([guideAuthReady, catalogLoaded], scheduleGuideAutoOpen)

onMounted(() => {
  // 先判定登录态（匿名不会拉 /auth/me、不会展示或自动触发任何指引）
  void initGuideAuth()
  void fetchOpenLayers()
})

</script>

<template>
  <div class="h-screen w-screen flex flex-col tech-canvas overflow-hidden relative">
    <TechAmbientCanvas mode="explore" />
    <!-- Top Bar -->
    <header
      class="min-h-16 px-3 sm:px-5 py-2 backdrop-blur-xl border-b flex items-center justify-between gap-2 sm:gap-4 shrink-0 relative z-20"
      :class="
        isLight
          ? 'bg-white/82 border-slate-200/80'
          : 'bg-[#070d1c]/82 border-cyan-500/18'
      "
    >
      <div class="flex items-center gap-2.5 sm:gap-3 min-w-0 flex-1">
        <div class="w-9 h-9 shrink-0 rounded-[10px] flex items-center justify-center gis-orbit-ring">
          <img
            src="/gis-console-icon.svg"
            alt="GIS Console"
            class="relative z-[1] block w-full h-full rounded-[inherit] select-none drop-shadow-[0_4px_12px_rgba(37,99,235,0.2)]"
            draggable="false"
          />
        </div>
        <div class="min-w-0 flex-1">
          <div
            class="text-sm font-semibold font-display tracking-wide truncate"
            :class="isLight ? 'text-slate-900' : 'text-slate-50'"
          >
            图层浏览
          </div>
          <div
            class="hidden md:block text-xs truncate"
            :class="isLight ? 'text-slate-500' : 'text-cyan-300/75'"
          >
            支持按数据集目录筛选、OGC 图层叠加、点击属性查询与 OpenLayers / Cesium / Three.js 三引擎预览
          </div>
        </div>
      </div>

      <div class="flex items-center gap-1.5 sm:gap-2 shrink-0">
        <NButton
          v-if="guideCanOpen"
          size="small"
          secondary
          data-page-guide-trigger
          title="重新查看当前页面操作指引"
          aria-label="页面指引"
          @click="openGuide"
        >
          <template #icon>
            <NIcon><HelpCircleOutline /></NIcon>
          </template>
          <span class="hidden sm:inline">页面指引</span>
        </NButton>
        <ThemeSwitcher />
        <NButton
          size="small"
          secondary
          :loading="loading || directoryLoading"
          title="刷新目录"
          aria-label="刷新目录"
          @click="handleRefreshCatalog"
        >
          <template #icon><NIcon><RefreshOutline /></NIcon></template>
          <span class="hidden sm:inline">刷新目录</span>
        </NButton>
        <NButton
          size="small"
          type="primary"
          class="kinetic-sheen"
          title="进入控制台"
          aria-label="进入控制台"
          @click="router.push('/')"
        >
          <template #icon><NIcon><SettingsOutline /></NIcon></template>
          <span class="hidden sm:inline">进入控制台</span>
        </NButton>
      </div>
      <div class="gis-energy-line absolute bottom-0 left-0 right-0" aria-hidden="true" />
    </header>

    <!-- Main Split -->
    <div class="flex-1 flex flex-col md:flex-row min-h-0 relative z-10">
      <!-- Left Layer Tree -->
      <aside
        data-tour="explore-layer-panel"
        style="--stagger-index: 0"
        class="gis-stagger-item w-full md:w-[300px] lg:w-[320px] md:shrink-0 border-b md:border-b-0 md:border-r flex flex-col min-h-0 max-h-72 md:max-h-none backdrop-blur-xl"
        :class="
          isLight
            ? 'bg-white/86 border-slate-200/80'
            : 'bg-[#070d1c]/88 border-cyan-500/18'
        "
      >
        <DatasetDirectoryTree
          v-if="guideAuthReady"
          :tree="datasetTree"
          :total-count="directoryLayerCounts.totalCount"
          :uncategorized-count="directoryLayerCounts.uncategorizedCount"
          :folder-counts="directoryLayerCounts.folderCounts"
          :selected-folder-id="selectedDirectoryId"
          :loading="directoryLoading"
          :error="directoryError"
          @select="handleDirectorySelect"
          @retry="fetchDatasetDirectory"
        />

        <div
          class="px-3.5 py-2.5 border-b flex items-center justify-between gap-2 shrink-0"
          :class="isLight ? 'border-slate-200' : 'border-cyan-500/15'"
        >
          <div class="flex items-center gap-2 min-w-0">
            <span
              class="text-xs font-semibold tracking-wide"
              :class="isLight ? 'text-slate-700' : 'text-cyan-300'"
            >
              图层列表
            </span>
            <span
              class="px-1.5 py-0.5 rounded text-[10px] font-mono-code leading-none"
              :class="
                isLight
                  ? 'bg-slate-200/80 text-slate-600'
                  : 'bg-cyan-500/15 text-cyan-300'
              "
            >
              {{ visibleCount }}/{{ engineSupportedLayers.length }}
            </span>
          </div>
          <NButton
            v-if="engineSupportedLayers.length > 0"
            quaternary
            size="tiny"
            :title="allVisible ? '隐藏全部可用图层' : '显示全部可用图层'"
            @click="toggleAllVisible"
          >
            <template #icon>
              <NIcon><component :is="allVisible ? EyeOffOutline : EyeOutline" /></NIcon>
            </template>
            {{ allVisible ? '全部隐藏' : '全部显示' }}
          </NButton>
        </div>

        <div
          v-if="openLayers.length > 3 || searchQuery || hasUnsupportedLayers"
          class="px-3 pt-2.5 shrink-0 flex items-center gap-1.5"
        >
          <NInput
            v-if="openLayers.length > 3 || searchQuery"
            v-model:value="searchQuery"
            size="small"
            clearable
            placeholder="筛选图层名称或标识"
            class="min-w-0 flex-1"
          >
            <template #prefix>
              <NIcon class="text-slate-400"><SearchOutline /></NIcon>
            </template>
          </NInput>
          <NButton
            v-if="hasUnsupportedLayers || onlyCurrentEngine"
            size="small"
            :type="onlyCurrentEngine ? 'primary' : 'default'"
            :secondary="!onlyCurrentEngine"
            :aria-pressed="onlyCurrentEngine"
            data-filter-current-engine
            class="shrink-0 whitespace-nowrap"
            :title="onlyCurrentEngine ? '显示全部图层' : '仅显示当前引擎兼容的图层'"
            @click="onlyCurrentEngine = !onlyCurrentEngine"
          >
            仅当前引擎
          </NButton>
        </div>

        <div data-tour="explore-layer-list" class="flex-1 overflow-auto p-3 space-y-2">
          <NAlert v-if="loadError" type="warning" class="text-xs">
            {{ loadError }}
          </NAlert>

          <div v-if="loading" class="flex justify-center py-8">
            <NSpin size="small" />
          </div>

          <NEmpty
            v-else-if="openLayers.length === 0"
            description="暂无公开且已启用的图层"
            class="py-8"
          />

          <NEmpty
            v-else-if="filteredLayers.length === 0"
            :description="filteredEmptyDescription"
            class="py-8"
          />

          <NCollapse v-else :default-expanded-names="defaultExpandedGroups">
            <NCollapseItem
              v-for="group in groupedLayers"
              :key="group.category"
              :name="group.category"
              :title="`${group.label} (${group.layers.length})`"
            >
              <div class="space-y-1.5">
                  <div
                    v-for="layer in group.layers"
                    :key="layer.id"
                    data-tour="explore-layer-item"
                    class="rounded-lg border px-2.5 py-2 transition-all duration-200"
                    :class="layerCardClass(layer)"
                  >
                  <div class="flex items-center justify-between gap-1.5 min-w-0">
                    <NCheckbox
                      :checked="isLayerVisible(layer.id, activeEngine)"
                      :aria-label="layer.name"
                      :data-layer-checkbox="layer.slug"
                      :disabled="!isLayerSupportedByEngine(layer, activeEngine)"
                      class="min-w-0 flex-1"
                      @update:checked="(checked: boolean) => setLayerVisible(layer, activeEngine, checked)"
                    >
                      <span
                        class="block truncate text-[13px] font-medium"
                        :class="isLight ? 'text-slate-800' : 'text-slate-100'"
                        :title="layer.name"
                      >
                        {{ layer.name }}
                      </span>
                    </NCheckbox>
                    <div class="flex items-center gap-0.5 shrink-0">
                      <NButton
                        quaternary
                        size="tiny"
                        data-tour="explore-locate"
                        :title="
                          activeEngine === 'three'
                            ? 'Three.js 模式按模型包围盒自动居中，不支持地理坐标定位'
                            : '定位到图层范围'
                        "
                        :aria-label="
                          activeEngine === 'three'
                            ? 'Three.js 模式不支持地理坐标定位'
                            : '定位到图层范围'
                        "
                        :disabled="activeEngine === 'three' || !resolveLayerBbox(layer)"
                        @click="locateLayer(layer)"
                      >
                        <template #icon><NIcon size="14"><LocateOutline /></NIcon></template>
                      </NButton>
                      <NButton
                        quaternary
                        size="tiny"
                        data-tour="explore-copy-service"
                        title="复制服务地址"
                        aria-label="复制服务地址"
                        @click="copyServiceUrl(layer)"
                      >
                        <template #icon><NIcon size="14"><CopyOutline /></NIcon></template>
                      </NButton>
                      <NButton
                        quaternary
                        size="tiny"
                        :type="expandedLayerIds[String(layer.id)] ? 'primary' : 'default'"
                        :title="expandedLayerIds[String(layer.id)] ? '收起设置' : '透明度与详情'"
                        aria-label="透明度与详情"
                        @click="toggleLayerOptions(layer.id)"
                      >
                        <template #icon><NIcon size="14"><OptionsOutline /></NIcon></template>
                      </NButton>
                    </div>
                  </div>

                  <div class="mt-1 pl-6 flex items-center justify-between gap-2 min-w-0">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <StatusBadge
                        kind="serviceType"
                        :value="layer.serviceType"
                        :service-version="layer.serviceVersion"
                      />
                      <span
                        v-if="showSingleSelectBadge(layer)"
                        class="shrink-0 rounded border px-1 py-0.5 text-[10px] leading-none"
                        :class="
                          isLight
                            ? 'border-sky-600/35 bg-sky-50 text-sky-800'
                            : 'border-sky-400/35 bg-sky-500/10 text-sky-300'
                        "
                        title="当前引擎下同类型图层同一时刻仅激活一个"
                      >
                        单选
                      </span>
                      <button
                        v-if="!isLayerSupportedByEngine(layer, activeEngine)"
                        type="button"
                        class="shrink-0 cursor-pointer rounded border px-1.5 py-0.5 text-[10px] leading-none transition-colors"
                        :class="
                          isLight
                            ? 'border-cyan-600/40 bg-cyan-50 text-cyan-800 hover:bg-cyan-100'
                            : 'border-cyan-400/40 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20'
                        "
                        :title="`切换到 ${previewEngineLabel(jumpTargetEngine(layer))} 引擎并勾选此图层`"
                        :data-jump-engine="jumpTargetEngine(layer)"
                        @click="jumpToLayerEngine(layer)"
                      >
                        切至 {{ previewEngineLabel(jumpTargetEngine(layer)) }} ↗
                      </button>
                      <span
                        v-else
                        class="truncate text-[11px] font-mono-code text-slate-400"
                        :title="layer.slug"
                      >
                        {{ layer.slug }}
                      </span>
                    </div>
                    <span class="text-[10px] font-mono-code text-slate-400 shrink-0">
                      <template
                        v-if="
                          supportsOpacityInEngine(layer) &&
                          isLayerVisible(layer.id, activeEngine)
                        "
                      >
                        {{ Math.round((opacityById[String(layer.id)] ?? 0.9) * 100) }}%
                      </template>
                      <template v-else>v{{ layer.styleVersion }}</template>
                    </span>
                  </div>

                  <Transition name="gis-disclosure">
                    <div
                      v-if="expandedLayerIds[String(layer.id)]"
                      class="mt-2 pt-2 pl-6 border-t space-y-1.5"
                      :class="isLight ? 'border-slate-200/90' : 'border-slate-700/60'"
                    >
                      <div
                        v-if="supportsOpacityInEngine(layer)"
                        class="flex items-center gap-2"
                      >
                        <span class="text-[11px] text-slate-400 shrink-0">透明度</span>
                        <NSlider
                          :value="opacityById[String(layer.id)] ?? 0.9"
                          :min="0"
                          :max="1"
                          :step="0.05"
                          class="flex-1"
                          @update:value="(val: number) => (opacityById[String(layer.id)] = val)"
                        />
                        <span class="w-8 text-right text-[11px] font-mono-code text-slate-400 shrink-0">
                          {{ Math.round((opacityById[String(layer.id)] ?? 0.9) * 100) }}%
                        </span>
                      </div>
                      <div class="text-[11px] font-mono-code text-slate-400">
                        样式 v{{ layer.styleVersion }} · 缩放 z{{ layer.minZoom }}–{{ layer.maxZoom }}
                      </div>
                    </div>
                  </Transition>
                </div>
              </div>
            </NCollapseItem>
          </NCollapse>
        </div>
      </aside>

      <!-- Right Map Canvas -->
      <main class="flex flex-1 flex-col min-w-0 p-3 min-h-[360px]">
        <div
          v-if="openLayers.length > 0"
          data-tour="explore-engine-bar"
          style="--stagger-index: 1"
          class="gis-stagger-item mb-2 flex shrink-0 flex-wrap items-center gap-2 min-w-0 md:flex-nowrap"
          data-explore-engine-bar
          :data-active-engine="activeEngine"
          :data-recommended-engine="recommendedEngine"
        >
          <div
            class="inline-flex shrink-0 flex-nowrap items-center gap-1 rounded-full p-1 border backdrop-blur-md"
            :class="
              isLight
                ? 'bg-white/95 border-slate-200 shadow-sm'
                : 'bg-[#070d1c]/88 border-cyan-500/22 shadow-[0_6px_22px_-10px_rgba(0,229,255,0.28)]'
            "
            role="group"
            aria-label="三引擎预览切换"
          >
            <NButton
              v-for="option in engineOptions"
              :key="option.value"
              size="small"
              round
              class="whitespace-nowrap transition-all duration-200"
              :class="
                activeEngine === option.value
                  ? isLight
                    ? 'shadow-[0_4px_14px_-2px_rgba(37,99,235,0.42)]'
                    : 'shadow-[0_0_16px_-2px_rgba(0,229,255,0.55)]'
                  : ''
              "
              :type="activeEngine === option.value ? 'primary' : 'default'"
              :quaternary="activeEngine !== option.value"
              :title="option.hint"
              :aria-pressed="activeEngine === option.value"
              :data-preview-engine="option.value"
              :data-engine-count="option.count"
              @click="selectEngine(option.value)"
            >
              {{ option.label }} ({{ option.count }})
            </NButton>
          </div>
        </div>
        <!-- 空选提示：仅当前引擎可见数为 0 时出现；位于画布上方独立一行，不遮挡画布、不拦截三引擎切换 -->
        <Transition name="gis-disclosure">
          <div
            v-if="showEmptySelectionHint"
            data-explore-empty-hint
            role="status"
            aria-live="polite"
            class="pointer-events-none mb-2 flex shrink-0 items-center gap-2 self-start rounded-md border px-3 py-1.5 text-xs leading-relaxed"
            :class="
              isLight
                ? 'border-cyan-600/30 bg-cyan-50/90 text-slate-700'
                : 'border-cyan-400/30 bg-cyan-500/10 text-cyan-100/90'
            "
          >
            <NIcon size="15" class="shrink-0" aria-hidden="true">
              <InformationCircleOutline />
            </NIcon>
            <span class="min-w-0">
              当前共 {{ openLayers.length }} 个可浏览图层，默认不自动叠加以免卡顿，请在左侧目录按需勾选。
              <span v-if="engineSupportedLayers.length === 0">当前引擎暂无兼容图层，可切换其他引擎。</span>
            </span>
          </div>
        </Transition>
        <div
          class="relative min-h-[340px] flex-1"
          :data-active-engine="activeEngine"
          :data-recommended-engine="recommendedEngine"
        >
          <MapWorkbench
            v-show="activeEngine === 'openlayers'"
            ref="mapRef"
            :layers="openLayersItems"
            :focus-bbox="focusBbox"
            :initial-bbox="initialFitBbox"
            :enable-feature-info="true"
            height="100%"
          />
          <CesiumWorkbench
            v-if="activeEngine === 'cesium'"
            :layers="sceneLayers"
            :focus-bbox="focusBbox"
            :show-switch-open-layers="true"
            :enable-feature-info="true"
            height="100%"
            @switch-open-layers="selectEngine('openlayers')"
          />
          <GeologyThreeWorkbench
            v-if="activeEngine === 'three' && hasGeologyThreeLayers"
            :layers="threeLayers"
            :focus-bbox="focusBbox"
            :show-switch-open-layers="true"
            height="100%"
            @switch-open-layers="selectEngine('openlayers')"
          />
          <ThreeWorkbench
            v-else-if="activeEngine === 'three'"
            :layers="threeLayers"
            :focus-bbox="focusBbox"
            :show-switch-open-layers="true"
            height="100%"
            @switch-open-layers="selectEngine('openlayers')"
          />
        </div>
      </main>
    </div>

    <!-- 已登录 Explore 轻量指引：匿名（guideCanOpen=false）时完全不挂载 -->
    <PageGuideTour
      v-if="guideCanOpen"
      v-model:show="guideVisible"
      tour-id="explore-light"
      :steps="EXPLORE_GUIDE_STEPS"
      @close="closeGuide"
      @complete="completeGuide"
    />
  </div>
</template>
