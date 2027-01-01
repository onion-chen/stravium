<script setup lang="ts">
import {
  computed,
  defineAsyncComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NIcon, NInput, NPopover, NSpin, NTreeSelect } from 'naive-ui'
import type { TreeSelectOption } from 'naive-ui'
import {
  ChevronBackOutline,
  ChevronForwardOutline,
  CloseOutline,
  CopyOutline,
  EllipsisHorizontalOutline,
  EyeOffOutline,
  EyeOutline,
  FolderOutline,
  LayersOutline,
  LocateOutline,
  LockClosedOutline,
  RefreshOutline,
  ReorderThreeOutline,
  SearchOutline,
  TrashOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { fetchFolderTree } from '@/api/folders'
import { listPreviewLayers } from '@/api/layers'
import MapWorkbench, { type WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import LayerLegendCard from '@/components/LayerLegendCard.vue'
import { useTheme } from '@/composables/useTheme'
import type {
  BboxTuple,
  GisFolderTreeNodeView,
  GisFolderTreeResponse,
  GisLayerPreview,
  PreviewEngine,
} from '@/types/domain'
import { message } from '@/utils/discrete'
import { copyText, parseBbox, toAbsoluteUrl } from '@/utils/format'
import { collectFolderSubtreeIds, findFolderById } from '@/utils/folders'
import { normalizeServiceVersion } from '@/utils/gisMeta'
import {
  PREVIEW_ENGINE_ORDER,
  buildPreviewCategoryGroups,
  buildPreviewFolderGroups,
  collectPreviewFolderIds,
  filterPreviewLayers,
  preferredPreviewEngineForLayer,
  previewProtocolTag,
  resolvePreviewLayerBbox,
  type PreviewLayerGroup,
} from '@/utils/layerPreview'
import {
  PREVIEW_ENGINE_OPTIONS,
  countPreviewEngineLayers,
  isLayerSupportedByEngine,
  previewEngineLabel,
  recommendedEngineForLayers,
} from '@/utils/previewEngine'
import { hasModifierKey, isEditableTarget } from '@/utils/shortcuts'

const CesiumWorkbench = defineAsyncComponent(() => import('@/components/CesiumWorkbench.vue'))
const GeologyThreeWorkbench = defineAsyncComponent(
  () => import('@/components/GeologyThreeWorkbench.vue'),
)
const ThreeWorkbench = defineAsyncComponent(() => import('@/components/ThreeWorkbench.vue'))

const router = useRouter()
const route = useRoute()
const { isLight } = useTheme()

const SIDEBAR_MIN = 300
const SIDEBAR_MAX = 520
const SIDEBAR_DEFAULT = 360
const SIDEBAR_WIDTH_STORAGE_KEY = 'gis_preview_sidebar_width_v1'
const OPACITY_DEFAULT = 0.9
/** Cesium 下同一时刻仅挂载一个实例的服务类型（单选互斥）。 */
const CESIUM_SINGLE_SELECT_TYPES = new Set<GisLayerPreview['serviceType']>([
  'terrain',
  'gravity_field',
  'geology_model',
])
const PREVIEW_ENGINES: PreviewEngine[] = PREVIEW_ENGINE_ORDER

function clampSidebarWidth(value: number): number {
  if (!Number.isFinite(value)) return SIDEBAR_DEFAULT
  return Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(value)))
}

function readStoredSidebarWidth(): number {
  if (typeof window === 'undefined') return SIDEBAR_DEFAULT
  try {
    const raw = Number(window.localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY))
    if (Number.isFinite(raw) && raw > 0) return clampSidebarWidth(raw)
  } catch {
    // localStorage 不可用时使用默认宽度
  }
  return SIDEBAR_DEFAULT
}

type PreviewTab = 'catalog' | 'stack'
type PreviewViewMode = 'category' | 'folder'

// ---------------------------------------------------------------------------
// 页面与目录数据
// ---------------------------------------------------------------------------
const loading = ref(false)
const loadError = ref('')
const layers = ref<GisLayerPreview[]>([])
/** 是否至少成功加载过一次图层目录；失败重试后仍可应用 ?layer。 */
const layersLoaded = ref(false)
let layerRequestSeq = 0

const folderTree = ref<GisFolderTreeResponse | null>(null)
const folderLoading = ref(false)
const folderError = ref('')
let folderRequestSeq = 0

const activeTab = ref<PreviewTab>('catalog')
const searchQuery = ref('')
const folderSelection = ref<number | null>(null)
const viewMode = ref<PreviewViewMode>('category')
const otherExpanded = ref(false)

// ---------------------------------------------------------------------------
// 侧栏收起 / 宽度
// ---------------------------------------------------------------------------
const sidebarCollapsed = ref(false)
const sidebarWidth = ref(readStoredSidebarWidth())
const sidebarResizing = ref(false)
const collapseButtonRef = ref<HTMLButtonElement | null>(null)
const expandPillRef = ref<HTMLButtonElement | null>(null)
const searchInputRef = ref<{ focus?: () => void } | null>(null)

// ---------------------------------------------------------------------------
// 三引擎独立叠加栈 / 显隐 / 透明度
// ---------------------------------------------------------------------------
const selectedEngine = ref<PreviewEngine | null>(null)
const selectedByEngine = reactive<Record<PreviewEngine, number[]>>({
  openlayers: [],
  cesium: [],
  three: [],
})
/** 显隐与叠加栈分离：隐藏后仍保留在「已叠加」中，按引擎独立记录。 */
const hiddenByEngine = reactive<Record<PreviewEngine, Record<string, boolean>>>({
  openlayers: {},
  cesium: {},
  three: {},
})
/** 透明度按图层 id 跨引擎共享，默认 0.9。 */
const opacityById = reactive<Record<string, number>>({})
const expandedOpacityIds = reactive<Record<string, boolean>>({})
const moreOpenLayerId = ref<number | null>(null)
const draggingStackId = ref<number | null>(null)
const dragOverStackId = ref<number | null>(null)

// ---------------------------------------------------------------------------
// 地图与定位
// ---------------------------------------------------------------------------
const mapRef = ref<InstanceType<typeof MapWorkbench> | null>(null)
const catalogScrollRef = ref<HTMLDivElement | null>(null)
const focusBbox = ref<BboxTuple | null>(null)
const cesiumReady = ref(false)
const pendingCesiumFocus = ref<{ bbox: BboxTuple; token: number } | null>(null)
let locateToken = 0

// ---------------------------------------------------------------------------
// 派生数据
// ---------------------------------------------------------------------------
const layerById = computed(() => new Map<number, GisLayerPreview>(layers.value.map((l) => [l.id, l])))
const recommendedEngine = computed<PreviewEngine>(() => recommendedEngineForLayers(layers.value))
const activeEngine = computed<PreviewEngine>(() => selectedEngine.value ?? recommendedEngine.value)

const hasCustomFolders = computed(() => (folderTree.value?.tree?.length ?? 0) > 0)
const validFolderIds = computed(() => collectPreviewFolderIds(folderTree.value?.tree))
const selectedFolderSubtreeIds = computed<Set<number> | null>(() => {
  const selected = folderSelection.value
  if (selected === null || selected <= 0) return null
  return collectFolderSubtreeIds(folderTree.value?.tree, selected)
})

const folderSelectOptions = computed<TreeSelectOption[]>(() => {
  if (!hasCustomFolders.value) return []
  const mapNode = (node: GisFolderTreeNodeView): TreeSelectOption => ({
    key: node.id,
    label: node.name,
    children: node.children?.length ? node.children.map(mapNode) : undefined,
  })
  return [{ key: 0, label: '未分类' }, ...(folderTree.value?.tree ?? []).map(mapNode)]
})

const searchActive = computed(() => searchQuery.value.trim().length > 0)
const folderActive = computed(() => folderSelection.value !== null)

/** 当前目录 + 搜索范围内的全部图层（含当前引擎不支持的图层）。 */
const scopedLayers = computed(() =>
  filterPreviewLayers(layers.value, {
    keyword: searchQuery.value,
    folderId: folderSelection.value,
    subtreeIds: selectedFolderSubtreeIds.value,
    validFolderIds: validFolderIds.value,
    hasFolderTree: hasCustomFolders.value,
  }),
)
/** 当前引擎在筛选范围内可用的图层。 */
const scopedEngineLayers = computed(() =>
  scopedLayers.value.filter((layer) => isLayerSupportedByEngine(layer, activeEngine.value)),
)
/** 当前引擎不支持、可一键切引擎的图层（同样受筛选范围影响）。 */
const scopedOtherLayers = computed(() =>
  scopedLayers.value.filter((layer) => !isLayerSupportedByEngine(layer, activeEngine.value)),
)

const engineCounts = computed(() => countPreviewEngineLayers(scopedLayers.value))
const otherEngineCount = computed(() => scopedOtherLayers.value.length)
const engineOptions = computed(() =>
  PREVIEW_ENGINE_OPTIONS.map((option) => ({
    ...option,
    count: engineCounts.value[option.value],
  })),
)

const catalogGroups = computed<PreviewLayerGroup[]>(() =>
  viewMode.value === 'folder'
    ? buildPreviewFolderGroups(scopedEngineLayers.value, folderTree.value?.tree)
    : buildPreviewCategoryGroups(scopedEngineLayers.value),
)

/** 分组计数之和 = 当前引擎在筛选范围内的可用图层数（顶部统计 / 收起胶囊 / 主列表共用同一来源）。 */
const catalogGroupLayerCount = computed(() =>
  catalogGroups.value.reduce((sum, group) => sum + group.layers.length, 0),
)
const engineAvailableCount = computed(() => catalogGroupLayerCount.value)

const emptyCatalogKind = computed<'none' | 'filtered' | 'engine' | null>(() => {
  if (loading.value && !layersLoaded.value) return null
  if (loadError.value && layers.value.length === 0) return null
  if (scopedLayers.value.length === 0) return layers.value.length === 0 ? 'none' : 'filtered'
  if (engineAvailableCount.value === 0) return 'engine'
  return null
})

const filteredEmptyTitle = computed(() => {
  if (searchActive.value && folderActive.value) return '当前筛选条件下没有图层'
  if (searchActive.value) return '没有找到匹配的图层'
  if (folderActive.value) return '该目录下暂无可预览的图层'
  return '当前筛选范围内没有图层'
})

const filteredEmptyHint = computed(() => {
  if (searchActive.value && folderActive.value) return '试试清空搜索词，或切换到其他目录。'
  if (searchActive.value) return '换个关键词试试，支持按图层名称或服务标识搜索。'
  if (folderActive.value) return '试试切换到其他目录。'
  return '调整筛选条件后再试试。'
})

const currentStackIds = computed(() => selectedByEngine[activeEngine.value])
const currentStackLayers = computed(() =>
  currentStackIds.value
    .map((id) => layerById.value.get(id))
    .filter((layer): layer is GisLayerPreview => Boolean(layer)),
)
const stackCount = computed(() => currentStackLayers.value.length)
/** 当前引擎栈是否非空：空栈时不挂载 Cesium / Three 工作台，避免画布出现常驻空态引导。 */
const hasCurrentEngineStack = computed(() => stackCount.value > 0)

const refreshing = computed(() => loading.value || folderLoading.value)

const bboxById = computed(() => {
  const result = new Map<number, BboxTuple | null>()
  for (const layer of layers.value) {
    result.set(layer.id, resolvePreviewLayerBbox(layer))
  }
  return result
})

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------
function previewEngineShort(): string {
  return previewEngineLabel(activeEngine.value)
}

function jumpTargetEngine(layer: GisLayerPreview): PreviewEngine {
  return preferredPreviewEngineForLayer(layer)
}

function layerBbox(layer: GisLayerPreview): BboxTuple | null {
  return bboxById.value.get(layer.id) ?? null
}

function canLocateLayer(layer: GisLayerPreview): boolean {
  return activeEngine.value !== 'three' && layerBbox(layer) !== null
}

function locateTitle(layer: GisLayerPreview): string {
  if (activeEngine.value === 'three') {
    return '三维模型会自动居中展示，无需按地图坐标定位'
  }
  if (!layerBbox(layer)) return '该图层缺少范围信息，无法定位'
  return '定位到图层范围'
}

function isSelected(layerId: number): boolean {
  return selectedByEngine[activeEngine.value].includes(layerId)
}

function isHidden(layerId: number, engine: PreviewEngine = activeEngine.value): boolean {
  return Boolean(hiddenByEngine[engine][String(layerId)])
}

function opacityOf(layerId: number): number {
  const value = opacityById[String(layerId)]
  return typeof value === 'number' && Number.isFinite(value) ? value : OPACITY_DEFAULT
}

function isOpacityOpen(layerId: number): boolean {
  return Boolean(expandedOpacityIds[String(layerId)])
}

function groupIndentStyle(group: PreviewLayerGroup): Record<string, string> {
  if (!group.folder) return {}
  const level = Math.max(0, Math.min(group.depth - 1, 5))
  return { paddingLeft: `${6 + level * 10}px` }
}

function findLayerByQueryToken(token: string): GisLayerPreview | null {
  const normalized = token.trim()
  if (!normalized) return null
  return (
    layers.value.find((layer) => String(layer.id) === normalized) ??
    layers.value.find((layer) => layer.slug === normalized) ??
    null
  )
}

// ---------------------------------------------------------------------------
// 叠加栈操作（每引擎独立；勾选即入栈，取消即移出）
// ---------------------------------------------------------------------------
function resetDragState() {
  draggingStackId.value = null
  dragOverStackId.value = null
}

function closeMorePopover() {
  moreOpenLayerId.value = null
}

function removeIdsFromStack(engine: PreviewEngine, predicate: (layer: GisLayerPreview) => boolean) {
  const before = selectedByEngine[engine]
  if (before.length === 0) return
  const removed: number[] = []
  const next = before.filter((id) => {
    const layer = layerById.value.get(id)
    if (layer && predicate(layer)) {
      removed.push(id)
      return false
    }
    return true
  })
  if (removed.length === 0) return
  selectedByEngine[engine] = next
  for (const id of removed) {
    const key = String(id)
    delete hiddenByEngine[engine][key]
    delete expandedOpacityIds[key]
    if (moreOpenLayerId.value === id) moreOpenLayerId.value = null
    if (draggingStackId.value === id) resetDragState()
  }
}

function addToStack(layer: GisLayerPreview, engine: PreviewEngine) {
  if (!isLayerSupportedByEngine(layer, engine)) return
  // Cesium：terrain / gravity_field / geology_model 同类型单选，选中即替换旧项。
  if (engine === 'cesium' && CESIUM_SINGLE_SELECT_TYPES.has(layer.serviceType)) {
    removeIdsFromStack(
      'cesium',
      (item) => item.id !== layer.id && item.serviceType === layer.serviceType,
    )
  } else if (engine === 'three') {
    // Three.js：地质模型独占舞台；选择 three_model 时取消地质模型，多个 three_model 可共存。
    if (layer.serviceType === 'geology_model') {
      removeIdsFromStack(
        'three',
        (item) =>
          item.id !== layer.id &&
          (item.serviceType === 'geology_model' || item.serviceType === 'three_model'),
      )
    } else if (layer.serviceType === 'three_model') {
      removeIdsFromStack('three', (item) => item.serviceType === 'geology_model')
    }
  }
  // 若本次是从空栈（或单选替换后）重新加入第一层，清掉旧的显式定位，
  // 避免之后挂载的 Cesium / OpenLayers 仍保留上一个图层的镜头。
  const wasEmptyBeforePush = selectedByEngine[engine].length === 0
  if (!selectedByEngine[engine].includes(layer.id)) selectedByEngine[engine].push(layer.id)
  delete hiddenByEngine[engine][String(layer.id)]
  if (wasEmptyBeforePush && engine === activeEngine.value) {
    focusBbox.value = null
    pendingCesiumFocus.value = null
  }
}

function removeFromStack(layer: GisLayerPreview, engine: PreviewEngine = activeEngine.value) {
  const key = String(layer.id)
  const next = selectedByEngine[engine].filter((id) => id !== layer.id)
  if (next.length === selectedByEngine[engine].length) return
  selectedByEngine[engine] = next
  if (next.length === 0 && engine === activeEngine.value) {
    focusBbox.value = null
    pendingCesiumFocus.value = null
  }
  delete hiddenByEngine[engine][key]
  delete expandedOpacityIds[key]
  if (moreOpenLayerId.value === layer.id) moreOpenLayerId.value = null
  if (draggingStackId.value === layer.id) resetDragState()
}

function handleLayerCheckboxChange(layer: GisLayerPreview, event: Event) {
  const input = event.target as HTMLInputElement | null
  const checked = Boolean(input?.checked)
  if (!isLayerSupportedByEngine(layer, activeEngine.value)) {
    if (input) input.checked = false
    return
  }
  if (checked) addToStack(layer, activeEngine.value)
  else removeFromStack(layer, activeEngine.value)
}

function toggleLayerVisibility(layer: GisLayerPreview) {
  const engine = activeEngine.value
  const key = String(layer.id)
  if (!selectedByEngine[engine].includes(layer.id)) return
  hiddenByEngine[engine][key] = !hiddenByEngine[engine][key]
  if (hiddenByEngine[engine][key]) delete expandedOpacityIds[key]
}

function toggleOpacityPanel(layerId: number) {
  const key = String(layerId)
  expandedOpacityIds[key] = !expandedOpacityIds[key]
}

function handleOpacityInput(layerId: number, event: Event) {
  const input = event.target as HTMLInputElement | null
  const raw = Number(input?.value)
  if (!Number.isFinite(raw)) return
  opacityById[String(layerId)] = Math.min(1, Math.max(0, Math.round(raw * 100) / 100))
}

function clearCurrentStack() {
  const engine = activeEngine.value
  const ids = [...selectedByEngine[engine]]
  if (ids.length === 0) return
  selectedByEngine[engine] = []
  focusBbox.value = null
  pendingCesiumFocus.value = null
  for (const id of ids) {
    const key = String(id)
    delete hiddenByEngine[engine][key]
    delete expandedOpacityIds[key]
    if (moreOpenLayerId.value === id) moreOpenLayerId.value = null
  }
  resetDragState()
}

function resetAllStacks() {
  for (const engine of PREVIEW_ENGINES) {
    selectedByEngine[engine] = []
    hiddenByEngine[engine] = {}
  }
  for (const key of Object.keys(expandedOpacityIds)) delete expandedOpacityIds[key]
  resetDragState()
  closeMorePopover()
  pendingCesiumFocus.value = null
  focusBbox.value = null
}

/** 刷新目录后保留「仍存在且当前引擎支持」的选中项与原有顺序，新图层默认不选。 */
function reconcileAfterLayersLoaded() {
  const ids = new Set(layers.value.map((layer) => layer.id))
  for (const key of Object.keys(opacityById)) {
    if (!ids.has(Number(key))) delete opacityById[key]
  }
  for (const layer of layers.value) {
    if (opacityById[String(layer.id)] === undefined) opacityById[String(layer.id)] = OPACITY_DEFAULT
  }
  for (const key of Object.keys(expandedOpacityIds)) {
    if (!ids.has(Number(key))) delete expandedOpacityIds[key]
  }
  for (const engine of PREVIEW_ENGINES) {
    const previous = selectedByEngine[engine]
    const next: number[] = []
    const removed: number[] = []
    for (const id of previous) {
      const layer = layerById.value.get(id)
      if (layer && isLayerSupportedByEngine(layer, engine)) next.push(id)
      else removed.push(id)
    }
    if (next.length !== previous.length) selectedByEngine[engine] = next
    for (const id of removed) delete hiddenByEngine[engine][String(id)]
    const stackSet = new Set(next)
    for (const key of Object.keys(hiddenByEngine[engine])) {
      if (!stackSet.has(Number(key))) delete hiddenByEngine[engine][key]
    }
  }
  if (moreOpenLayerId.value !== null && !ids.has(moreOpenLayerId.value)) moreOpenLayerId.value = null
  if (draggingStackId.value !== null && !ids.has(draggingStackId.value)) resetDragState()
}

// ---------------------------------------------------------------------------
// 拖拽排序（栈面板第一行为最上层；传给工作台时反转）
// ---------------------------------------------------------------------------
/** 行点击判定：按钮 / 输入控件 / 拖拽手柄都视为交互元素，不触发透明度折叠。 */
function isInteractiveTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  return Boolean(
    target.closest(
      'button, input, [data-stack-action], [data-stack-opacity], [data-stack-opacity-toggle], [data-stack-drag-handle]',
    ),
  )
}

/**
 * 拖拽起始判定：只阻止真正的交互控件，允许从 [data-stack-drag-handle] 或行空白处开始拖拽。
 */
function isDragBlockedTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  return Boolean(target.closest('button, input, textarea, select, a, [data-stack-opacity]'))
}

function readDraggedLayerId(event: DragEvent): number | null {
  let raw = ''
  try {
    raw = event.dataTransfer?.getData('text/plain') ?? ''
    if (!raw) raw = event.dataTransfer?.getData('application/x-gis-preview-layer') ?? ''
  } catch {
    raw = ''
  }
  if (!raw) return null
  const id = Number(raw)
  if (!Number.isFinite(id)) return null
  return selectedByEngine[activeEngine.value].includes(id) ? id : null
}

function handleStackDragStart(event: DragEvent, layerId: number) {
  if (isDragBlockedTarget(event.target)) {
    event.preventDefault()
    return
  }
  draggingStackId.value = layerId
  dragOverStackId.value = null
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    try {
      event.dataTransfer.setData('text/plain', String(layerId))
    } catch {
      // 某些环境不允许写入自定义数据，拖拽仍通过内部状态完成
    }
  }
}

function handleStackDragOver(event: DragEvent, layerId: number) {
  if (draggingStackId.value === null) {
    const transferId = readDraggedLayerId(event)
    if (transferId === null) return
    draggingStackId.value = transferId
  }
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  dragOverStackId.value = draggingStackId.value === layerId ? null : layerId
}

function handleStackDragLeave(event: DragEvent, layerId: number) {
  if (dragOverStackId.value !== layerId) return
  const current = event.currentTarget
  const related = event.relatedTarget
  if (current instanceof Node && related instanceof Node && current.contains(related)) return
  dragOverStackId.value = null
}

function handleStackDrop(event: DragEvent, targetId: number) {
  event.preventDefault()
  const engine = activeEngine.value
  const sourceId = draggingStackId.value ?? readDraggedLayerId(event)
  dragOverStackId.value = null
  draggingStackId.value = null
  if (sourceId === null || sourceId === targetId) return
  const stack = selectedByEngine[engine]
  const sourceIndex = stack.indexOf(sourceId)
  const targetIndex = stack.indexOf(targetId)
  if (sourceIndex < 0 || targetIndex < 0) return
  const next = [...stack]
  next.splice(sourceIndex, 1)
  next.splice(targetIndex, 0, sourceId)
  selectedByEngine[engine] = next
}

function handleStackDragEnd() {
  resetDragState()
}

function handleStackRowClick(event: MouseEvent, layer: GisLayerPreview) {
  if (isInteractiveTarget(event.target)) return
  toggleOpacityPanel(layer.id)
}

// ---------------------------------------------------------------------------
// 工作台数据：仅当前栈内图层；顺序反转（数组底→顶，栈首行在最上层）
// ---------------------------------------------------------------------------
function buildWorkbenchItems(engine: PreviewEngine): WorkbenchLayerItem[] {
  const stack = selectedByEngine[engine]
  const items: WorkbenchLayerItem[] = []
  for (let index = stack.length - 1; index >= 0; index -= 1) {
    const layer = layerById.value.get(stack[index])
    if (!layer) continue
    if (!isLayerSupportedByEngine(layer, engine)) continue
    items.push({
      id: layer.id,
      slug: layer.slug,
      name: layer.name,
      serviceType: layer.serviceType,
      serviceVersion: normalizeServiceVersion(layer.serviceType, layer.serviceVersion),
      category: layer.category,
      serviceUrl: layer.serviceUrl,
      styleVersion: layer.styleVersion,
      styleJson: layer.styleJson ?? null,
      supportedEngines: layer.supportedEngines,
      visible: !isHidden(layer.id, engine),
      opacity: opacityOf(layer.id),
      minZoom: layer.minZoom,
      maxZoom: layer.maxZoom,
      bbox: parseBbox(layer.bbox),
    })
  }
  return items
}

const openLayersItems = computed(() => buildWorkbenchItems('openlayers'))
const cesiumItems = computed(() => buildWorkbenchItems('cesium'))
const threeItems = computed(() => buildWorkbenchItems('three'))
const activeLegendLayers = computed<WorkbenchLayerItem[]>(() => {
  if (activeEngine.value === 'openlayers') return openLayersItems.value
  if (activeEngine.value === 'cesium') return cesiumItems.value
  return []
})
const hasVisibleGeologyThreeLayers = computed(() =>
  threeItems.value.some((layer) => layer.serviceType === 'geology_model' && layer.visible !== false),
)

// ---------------------------------------------------------------------------
// 定位 / 引擎切换 / 跳转
// ---------------------------------------------------------------------------
function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => resolve())
    else window.setTimeout(resolve, 16)
  })
}

async function triggerFocusBbox(bbox: BboxTuple, engine: PreviewEngine, token: number) {
  focusBbox.value = null
  await nextTick()
  await nextFrame()
  if (token !== locateToken || activeEngine.value !== engine) return
  focusBbox.value = bbox
}

async function locateLayer(layer: GisLayerPreview): Promise<void> {
  const engine = activeEngine.value
  if (engine === 'three') return
  const bbox = layerBbox(layer)
  if (!bbox) return
  const token = ++locateToken
  if (engine === 'cesium' && !cesiumReady.value) {
    // 场景尚未就绪：先挂起，待 @ready 后再触发，避免首次定位丢失。
    pendingCesiumFocus.value = { bbox, token }
    focusBbox.value = null
    return
  }
  pendingCesiumFocus.value = null
  await triggerFocusBbox(bbox, engine, token)
}

function handleCesiumReady() {
  if (activeEngine.value !== 'cesium') return
  cesiumReady.value = true
  const pending = pendingCesiumFocus.value
  if (!pending) return
  pendingCesiumFocus.value = null
  if (pending.token !== locateToken) return
  void triggerFocusBbox(pending.bbox, 'cesium', pending.token)
}

async function refreshOpenLayersViewport() {
  await nextTick()
  await nextFrame()
  if (activeEngine.value === 'openlayers') mapRef.value?.refreshViewport()
}

function selectEngine(engine: PreviewEngine) {
  if (selectedEngine.value === engine && activeEngine.value === engine) return
  closeMorePopover()
  resetDragState()
  selectedEngine.value = engine
}

function jumpToLayerEngine(layer: GisLayerPreview) {
  const target = jumpTargetEngine(layer)
  if (!isLayerSupportedByEngine(layer, target)) return
  activeTab.value = 'catalog'
  closeMorePopover()
  resetDragState()
  selectedEngine.value = target
  addToStack(layer, target)
  void (async () => {
    await nextTick()
    await scrollLayerRowIntoView(layer.id)
    if (target !== 'three') await locateLayer(layer)
  })()
}

function setActiveTab(tab: PreviewTab) {
  activeTab.value = tab
  closeMorePopover()
  resetDragState()
}

function setViewMode(mode: PreviewViewMode) {
  if (viewMode.value === mode) return
  viewMode.value = mode
  closeMorePopover()
}

function clearFilters() {
  searchQuery.value = ''
  folderSelection.value = null
  otherExpanded.value = true
}

function handleFolderSelect(value: unknown) {
  folderSelection.value = typeof value === 'number' && Number.isFinite(value) ? value : null
}

function goLayers() {
  void router.push('/layers')
}

function copyServiceUrl(layer: GisLayerPreview) {
  const raw = (layer.serviceUrl || '').trim()
  if (!raw) {
    message.warning('该图层暂无服务地址，无法复制')
    return
  }
  void copyText(toAbsoluteUrl(raw), `已复制 ${layer.name} 的服务地址`)
}

function handleMoreShowChange(layerId: number, show: boolean) {
  if (show) {
    moreOpenLayerId.value = layerId
  } else if (moreOpenLayerId.value === layerId) {
    moreOpenLayerId.value = null
  }
}

function goEditStyle(layer: GisLayerPreview) {
  closeMorePopover()
  void router.push(`/layers/${layer.id}`)
}

async function scrollLayerRowIntoView(layerId: number) {
  await nextTick()
  await nextFrame()
  const container = catalogScrollRef.value
  if (!container) return
  const row = container.querySelector<HTMLElement>(
    `[data-preview-layer-row][data-layer-id="${layerId}"]`,
  )
  if (!row || typeof row.scrollIntoView !== 'function') return
  const reduceMotion =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  row.scrollIntoView({
    block: 'nearest',
    inline: 'nearest',
    behavior: reduceMotion ? 'auto' : 'smooth',
  })
}

// ---------------------------------------------------------------------------
// 加载、刷新、?layer 直达
// ---------------------------------------------------------------------------
const layerQueryToken = computed(() => {
  const raw = route.query.layer
  const value = Array.isArray(raw) ? raw[0] : raw
  return value == null ? '' : String(value).trim()
})

let initialLayerQuerySettled = false
let lastAppliedLayerQuery = ''
let queryApplySeq = 0

async function applyLayerQuerySelection(token: string) {
  const seq = ++queryApplySeq
  const target = findLayerByQueryToken(token)
  if (!target) {
    message.warning('未找到指定图层，可能已停用或被删除，请在图层目录中重新选择')
    return
  }
  const engine = preferredPreviewEngineForLayer(target)
  activeTab.value = 'catalog'
  selectedEngine.value = engine
  resetAllStacks()
  addToStack(target, engine)
  await nextTick()
  if (seq !== queryApplySeq) return
  await scrollLayerRowIntoView(target.id)
  if (seq !== queryApplySeq) return
  if (engine !== 'three') await locateLayer(target)
}

function normalizeFolderTreeResponse(
  response: GisFolderTreeResponse | null | undefined,
): GisFolderTreeResponse {
  return {
    scope: 'layer',
    totalCount: Math.max(0, Number(response?.totalCount) || 0),
    uncategorizedCount: Math.max(0, Number(response?.uncategorizedCount) || 0),
    tree: Array.isArray(response?.tree) ? response.tree : [],
  }
}

async function loadFolderTree() {
  const seq = ++folderRequestSeq
  folderLoading.value = true
  folderError.value = ''
  try {
    const response = await fetchFolderTree('layer', { silentError: true })
    if (seq !== folderRequestSeq) return
    const next = normalizeFolderTreeResponse(response)
    folderTree.value = next
    // 保留仍然有效的目录选择；目录被删除或全部清空时回退到「全部目录」。
    const selected = folderSelection.value
    if (selected !== null) {
      if (next.tree.length === 0) folderSelection.value = null
      else if (selected > 0 && !findFolderById(next.tree, selected)) folderSelection.value = null
    }
  } catch {
    if (seq !== folderRequestSeq) return
    folderError.value = folderTree.value ? '目录刷新失败' : '目录加载失败'
    // 目录加载失败不影响图层列表与预览；保留上一次成功加载的目录树。
  } finally {
    if (seq === folderRequestSeq) folderLoading.value = false
  }
}

async function loadLayers() {
  const seq = ++layerRequestSeq
  loading.value = true
  loadError.value = ''
  try {
    const data = await listPreviewLayers(undefined, { silentError: true })
    if (seq !== layerRequestSeq) return
    layers.value = Array.isArray(data) ? data : []
    layersLoaded.value = true
    reconcileAfterLayersLoaded()
    loading.value = false
    if (!initialLayerQuerySettled) {
      initialLayerQuerySettled = true
      const token = layerQueryToken.value
      lastAppliedLayerQuery = token
      if (token) await applyLayerQuerySelection(token)
      else await refreshOpenLayersViewport()
    } else {
      await refreshOpenLayersViewport()
    }
    if (seq !== layerRequestSeq) return
  } catch {
    if (seq !== layerRequestSeq) return
    loadError.value = '图层目录加载失败，请稍后重试'
    // 刷新失败时保留已加载的目录与叠加状态，避免画布被清空。
  } finally {
    if (seq === layerRequestSeq) loading.value = false
  }
}

function handleRefresh() {
  resetDragState()
  closeMorePopover()
  void loadLayers()
  void loadFolderTree()
}

function handleFolderRetry() {
  void loadFolderTree()
}

function goCatalogFromStack() {
  setActiveTab('catalog')
}

// ---------------------------------------------------------------------------
// 侧栏收起 / 展开 / 宽度拖拽
// ---------------------------------------------------------------------------
function refreshMapSoon() {
  void nextTick(() => {
    requestAnimationFrame(() => {
      if (activeEngine.value === 'openlayers') mapRef.value?.refreshViewport()
    })
  })
}

async function collapseSidebar() {
  stopSidebarResize()
  closeMorePopover()
  resetDragState()
  sidebarCollapsed.value = true
  await nextTick()
  expandPillRef.value?.focus()
  refreshMapSoon()
}

async function expandSidebar() {
  sidebarCollapsed.value = false
  await nextTick()
  collapseButtonRef.value?.focus()
  refreshMapSoon()
}

let resizeAbort: AbortController | null = null
let resizeBodyBackup: { cursor: string; userSelect: string } | null = null
let resizeStartX = 0
let resizeStartWidth = SIDEBAR_DEFAULT

function restoreResizeBody() {
  if (!resizeBodyBackup) return
  document.body.style.cursor = resizeBodyBackup.cursor
  document.body.style.userSelect = resizeBodyBackup.userSelect
  resizeBodyBackup = null
}

function persistSidebarWidth() {
  try {
    window.localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(sidebarWidth.value))
  } catch {
    // 忽略持久化失败
  }
}

function startSidebarResize(event: PointerEvent) {
  if (event.button !== 0) return
  event.preventDefault()
  resizeAbort?.abort()
  const controller = new AbortController()
  resizeAbort = controller
  sidebarResizing.value = true
  resizeStartX = event.clientX
  resizeStartWidth = sidebarWidth.value
  if (!resizeBodyBackup) {
    resizeBodyBackup = {
      cursor: document.body.style.cursor,
      userSelect: document.body.style.userSelect,
    }
  }
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  document.documentElement.classList.add('preview-sidebar-resizing')

  const onPointerMove = (moveEvent: PointerEvent) => {
    if (!sidebarResizing.value) return
    moveEvent.preventDefault()
    sidebarWidth.value = clampSidebarWidth(resizeStartWidth + (moveEvent.clientX - resizeStartX))
  }
  const finish = () => {
    if (!sidebarResizing.value && resizeAbort !== controller) return
    sidebarResizing.value = false
    restoreResizeBody()
    document.documentElement.classList.remove('preview-sidebar-resizing')
    if (resizeAbort === controller) resizeAbort = null
    controller.abort()
    persistSidebarWidth()
    refreshMapSoon()
  }
  window.addEventListener('pointermove', onPointerMove, { signal: controller.signal })
  window.addEventListener('pointerup', finish, { signal: controller.signal })
  window.addEventListener('pointercancel', finish, { signal: controller.signal })
  window.addEventListener('blur', finish, { signal: controller.signal })
}

function stopSidebarResize() {
  resizeAbort?.abort()
  resizeAbort = null
  sidebarResizing.value = false
  restoreResizeBody()
  document.documentElement.classList.remove('preview-sidebar-resizing')
}

function handleResizeKeydown(event: KeyboardEvent) {
  let next: number | null = null
  if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') next = sidebarWidth.value - 16
  else if (event.key === 'ArrowRight' || event.key === 'ArrowUp') next = sidebarWidth.value + 16
  else if (event.key === 'Home') next = SIDEBAR_MIN
  else if (event.key === 'End') next = SIDEBAR_MAX
  if (next === null) return
  event.preventDefault()
  sidebarWidth.value = clampSidebarWidth(next)
  persistSidebarWidth()
  refreshMapSoon()
}

// ---------------------------------------------------------------------------
// 监听
// ---------------------------------------------------------------------------
watch(activeEngine, async (engine) => {
  resetDragState()
  closeMorePopover()
  pendingCesiumFocus.value = null
  cesiumReady.value = false
  if (engine === 'openlayers') {
    await nextTick()
    await nextFrame()
    mapRef.value?.refreshViewport()
  }
})

// 栈清空时仅重置挂起的定位（Cesium 默认常驻挂载，不随空栈卸载）。
watch(hasCurrentEngineStack, (hasStack) => {
  if (hasStack) return
  pendingCesiumFocus.value = null
})

watch(layerQueryToken, (token) => {
  if (!layersLoaded.value || !initialLayerQuerySettled) return
  if (!token) {
    lastAppliedLayerQuery = ''
    return
  }
  if (token === lastAppliedLayerQuery) return
  lastAppliedLayerQuery = token
  void applyLayerQuerySelection(token)
})

function handlePreviewKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (moreOpenLayerId.value !== null) {
      moreOpenLayerId.value = null
    }
    return
  }
  if (isEditableTarget(event.target) || hasModifierKey(event)) return
  if (event.key === '[') {
    if (sidebarCollapsed.value) expandSidebar()
    else collapseSidebar()
  } else if (event.key === '/') {
    event.preventDefault()
    if (sidebarCollapsed.value) expandSidebar()
    activeTab.value = 'catalog'
    void nextTick(() => {
      searchInputRef.value?.focus?.()
    })
  }
}

onMounted(() => {
  void loadLayers()
  void loadFolderTree()
  window.addEventListener('keydown', handlePreviewKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handlePreviewKeydown)
  stopSidebarResize()
  locateToken += 1
  queryApplySeq += 1
})
</script>

<template>
  <div
    class="preview-page"
    :class="isLight ? 'preview-page--light' : 'preview-page--dark'"
    data-preview-page
    :data-sidebar-width="sidebarWidth"
    :data-sidebar-collapsed="sidebarCollapsed ? 'true' : 'false'"
  >
    <!-- 左侧：图层目录 / 已叠加 -->
    <div
      v-show="!sidebarCollapsed"
      class="preview-sidebar"
      :style="{ width: `${sidebarWidth}px` }"
    >
      <aside
        id="preview-layer-panel"
        class="preview-panel"
        data-tour="preview-layer-panel"
        data-preview-layer-panel
        :data-sidebar-width="sidebarWidth"
        aria-label="图层预览侧栏"
      >
        <div class="preview-tabs">
          <div class="preview-tabs__list" role="tablist" aria-label="图层预览工作区">
            <button
              id="preview-tab-catalog"
              type="button"
              role="tab"
              class="preview-tab"
              :class="{ 'is-active': activeTab === 'catalog' }"
              :aria-selected="activeTab === 'catalog' ? 'true' : 'false'"
              aria-controls="preview-panel-catalog"
              data-preview-tab="catalog"
              @click="setActiveTab('catalog')"
            >图层目录</button>
            <button
              id="preview-tab-stack"
              type="button"
              role="tab"
              class="preview-tab"
              :class="{ 'is-active': activeTab === 'stack' }"
              :aria-selected="activeTab === 'stack' ? 'true' : 'false'"
              aria-controls="preview-panel-stack"
              data-preview-tab="stack"
              data-tour="preview-stack-tab"
              @click="setActiveTab('stack')"
            >已叠加 ({{ stackCount }})</button>
          </div>
          <button
            ref="collapseButtonRef"
            type="button"
            class="icon-action preview-tabs__collapse"
            data-sidebar-collapse
            title="收起侧栏"
            aria-label="收起侧栏"
            @click="collapseSidebar"
          >
            <NIcon size="16"><ChevronBackOutline /></NIcon>
          </button>
        </div>

        <!-- 图层目录 -->
        <div
          v-show="activeTab === 'catalog'"
          id="preview-panel-catalog"
          class="preview-tabpanel preview-catalog"
          role="tabpanel"
          aria-labelledby="preview-tab-catalog"
        >
          <div class="catalog-top">
            <NInput
              ref="searchInputRef"
              v-model:value="searchQuery"
              size="small"
              clearable
              placeholder="搜索图层名称"
              class="catalog-search"
              data-preview-search
              :input-props="{
                'aria-label': '搜索图层名称',
                autocomplete: 'off',
                spellcheck: false,
              }"
            >
              <template #prefix>
                <NIcon size="14" class="catalog-search__icon"><SearchOutline /></NIcon>
              </template>
            </NInput>

            <div
              class="catalog-filters"
              :class="{ 'catalog-filters--single': !hasCustomFolders }"
            >
              <NTreeSelect
                v-if="hasCustomFolders"
                size="small"
                clearable
                placeholder="全部目录"
                :value="folderSelection"
                :options="folderSelectOptions"
                default-expand-all
                class="catalog-folder-select"
                data-preview-folder-select
                aria-label="按图层目录筛选"
                @update:value="handleFolderSelect"
              />
              <div class="view-toggle" role="group" aria-label="图层分组方式">
                <button
                  type="button"
                  class="view-toggle__btn"
                  :class="{ 'is-active': viewMode === 'category' }"
                  :aria-pressed="viewMode === 'category' ? 'true' : 'false'"
                  data-preview-view-mode="category"
                  @click="setViewMode('category')"
                >按数据类型分组</button>
                <button
                  type="button"
                  class="view-toggle__btn"
                  :class="{ 'is-active': viewMode === 'folder' }"
                  :aria-pressed="viewMode === 'folder' ? 'true' : 'false'"
                  data-preview-view-mode="folder"
                  @click="setViewMode('folder')"
                >按目录树</button>
              </div>
            </div>

            <div v-if="folderError" class="folder-error" role="status">
              <span class="folder-error__text">{{ folderError }}，仍可继续浏览图层</span>
              <button
                type="button"
                class="text-btn"
                :disabled="folderLoading"
                data-folder-retry
                @click="handleFolderRetry"
              >{{ folderLoading ? '重试中…' : '重试' }}</button>
            </div>
          </div>

          <div
            ref="catalogScrollRef"
            class="catalog-scroll"
            :aria-busy="loading && !layersLoaded ? 'true' : 'false'"
          >
            <div v-if="loadError" class="inline-error" role="alert" data-preview-load-error>
              <NIcon size="16" class="inline-error__icon" aria-hidden="true"><WarningOutline /></NIcon>
              <div class="inline-error__body">
                <div class="inline-error__title">{{ loadError }}</div>
                <div class="inline-error__hint">请稍后重试，已叠加的图层不会被清除。</div>
              </div>
              <button
                type="button"
                class="text-btn"
                data-preview-retry
                @click="handleRefresh"
              >重试</button>
            </div>

            <div
              v-if="loading && !layersLoaded && !loadError"
              class="catalog-loading"
              role="status"
              aria-live="polite"
            >
              <NSpin size="small" />
              <span>正在加载图层目录…</span>
            </div>

            <template v-else>
              <!-- 空态 -->
              <div
                v-if="emptyCatalogKind === 'none'"
                class="empty-state"
                data-preview-empty="none"
              >
                <span class="empty-state__icon" aria-hidden="true">
                  <NIcon size="26"><LayersOutline /></NIcon>
                </span>
                <div class="empty-state__title">暂无可预览的图层</div>
                <div class="empty-state__desc">
                  请先在「图层服务」中发布并启用图层，再回到这里预览。
                </div>
                <NButton size="small" secondary data-empty-goto-layers @click="goLayers">
                  去图层服务
                </NButton>
              </div>

              <div
                v-else-if="emptyCatalogKind === 'filtered'"
                class="empty-state empty-state--compact"
                data-preview-empty="filtered"
              >
                <span class="empty-state__icon" aria-hidden="true">
                  <NIcon size="24"><SearchOutline /></NIcon>
                </span>
                <div class="empty-state__title">{{ filteredEmptyTitle }}</div>
                <div class="empty-state__desc">{{ filteredEmptyHint }}</div>
                <button
                  type="button"
                  class="text-btn"
                  data-preview-clear-filters
                  @click="clearFilters"
                >清空筛选条件</button>
              </div>

              <div
                v-else-if="emptyCatalogKind === 'engine'"
                class="empty-state empty-state--compact"
                data-preview-empty="engine"
              >
                <span class="empty-state__icon" aria-hidden="true">
                  <NIcon size="24"><LayersOutline /></NIcon>
                </span>
                <div class="empty-state__title">当前引擎暂无可预览的图层</div>
                <div class="empty-state__desc">
                  可在下方「其他引擎图层」中切换引擎，或切换上方引擎查看。
                </div>
              </div>

              <!-- 当前引擎可用图层分组 -->
              <template v-else>
                <section
                  v-for="group in catalogGroups"
                  :key="group.key"
                  class="preview-group"
                  :data-preview-group="group.key"
                >
                  <div class="preview-group__head" :style="groupIndentStyle(group)">
                    <NIcon
                      v-if="group.folder"
                      size="12"
                      class="preview-group__folder-icon"
                      aria-hidden="true"
                    ><FolderOutline /></NIcon>
                    <span class="preview-group__title" :title="group.title"
                      >{{ group.label }}
                      <span class="preview-group__count">({{ group.layers.length }})</span></span
                    >
                  </div>
                  <div class="preview-group__rows">
                    <div
                      v-for="layer in group.layers"
                      :key="layer.id"
                      class="layer-row"
                      :class="{
                        'is-selected': isSelected(layer.id),
                        'is-menu-open': moreOpenLayerId === layer.id,
                      }"
                      data-preview-layer-row
                      data-tour="preview-layer-item"
                      :data-layer-id="layer.id"
                      :data-layer-slug="layer.slug"
                      :data-layer-group="group.key"
                      :data-layer-category="layer.category"
                    >
                      <label class="layer-row__main" :title="layer.name">
                        <input
                          type="checkbox"
                          class="layer-row__checkbox"
                          :checked="isSelected(layer.id)"
                          :aria-label="`叠加 ${layer.name}`"
                          data-layer-checkbox
                          :data-layer-checkbox-id="layer.id"
                          @click.stop
                          @change="handleLayerCheckboxChange(layer, $event)"
                        />
                        <span
                          class="asset-bar"
                          :class="`is-${layer.category}`"
                          aria-hidden="true"
                        />
                        <span class="layer-row__name">{{ layer.name }}</span>
                      </label>

                      <div class="layer-row__trail">
                        <span class="layer-row__meta">
                          <NIcon
                            v-if="layer.visibility === 'private'"
                            size="12"
                            class="layer-row__lock"
                            title="私有图层"
                            aria-label="私有图层"
                          ><LockClosedOutline /></NIcon>
                          <span class="proto-tag">{{ previewProtocolTag(layer.serviceType) }}</span>
                        </span>
                        <span class="layer-row__actions">
                          <button
                            type="button"
                            class="icon-action"
                            data-layer-action="locate"
                            data-tour="preview-locate"
                            :disabled="!canLocateLayer(layer)"
                            :title="locateTitle(layer)"
                            :aria-label="locateTitle(layer)"
                            @click="locateLayer(layer)"
                          >
                            <NIcon size="14"><LocateOutline /></NIcon>
                          </button>
                          <button
                            type="button"
                            class="icon-action"
                            data-layer-action="copy"
                            data-tour="preview-copy-service"
                            title="复制服务地址"
                            aria-label="复制服务地址"
                            @click="copyServiceUrl(layer)"
                          >
                            <NIcon size="14"><CopyOutline /></NIcon>
                          </button>
                          <NPopover
                            :show="moreOpenLayerId === layer.id"
                            trigger="click"
                            placement="bottom-end"
                            :width="236"
                            :show-arrow="false"
                            :style="{ maxWidth: 'calc(100vw - 24px)' }"
                            @update:show="(show: boolean) => handleMoreShowChange(layer.id, show)"
                          >
                            <template #trigger>
                              <button
                                type="button"
                                class="icon-action"
                                data-layer-action="more"
                                title="更多服务信息"
                                aria-label="更多服务信息"
                                aria-haspopup="true"
                                :aria-expanded="moreOpenLayerId === layer.id ? 'true' : 'false'"
                              >
                                <NIcon size="14"><EllipsisHorizontalOutline /></NIcon>
                              </button>
                            </template>
                            <div class="service-pop">
                              <div class="service-pop__name" :title="layer.name">{{ layer.name }}</div>
                              <div class="service-pop__row">
                                <span class="service-pop__key">服务标识</span>
                                <span class="service-pop__val font-mono-code">{{ layer.slug }}</span>
                              </div>
                              <div class="service-pop__row">
                                <span class="service-pop__key">版本</span>
                                <span class="service-pop__val font-mono-code"
                                  >v{{ layer.styleVersion }}</span
                                >
                              </div>
                              <div class="service-pop__row">
                                <span class="service-pop__key">协议</span>
                                <span class="service-pop__val">
                                  {{ previewProtocolTag(layer.serviceType) }} ·
                                  {{
                                    normalizeServiceVersion(
                                      layer.serviceType,
                                      layer.serviceVersion,
                                    )
                                  }}
                                </span>
                              </div>
                              <NButton
                                size="tiny"
                                type="primary"
                                secondary
                                block
                                class="service-pop__edit"
                                data-edit-layer-style
                                @click="goEditStyle(layer)"
                              >去编辑样式</NButton>
                            </div>
                          </NPopover>
                        </span>
                      </div>
                    </div>
                  </div>
                </section>
              </template>

            </template>

            <!-- 其他引擎图层（沉底折叠）：独立于主列表 / 空态，只要当前范围内存在就展示 -->
            <section
              v-if="otherEngineCount > 0"
              class="other-section"
              data-preview-other-engines
            >
              <button
                type="button"
                class="other-section__toggle"
                data-preview-other-engines-toggle
                :aria-expanded="otherExpanded ? 'true' : 'false'"
                @click="otherExpanded = !otherExpanded"
              >
                <NIcon
                  size="12"
                  class="other-section__chevron"
                  :class="{ 'is-open': otherExpanded }"
                  aria-hidden="true"
                ><ChevronForwardOutline /></NIcon>
                <span>其他引擎图层 ({{ otherEngineCount }})</span>
              </button>
              <div v-if="otherExpanded" class="other-section__list">
                <div
                  v-for="layer in scopedOtherLayers"
                  :key="layer.id"
                  class="other-row"
                  data-preview-other-row
                  :data-layer-id="layer.id"
                  :data-layer-slug="layer.slug"
                >
                  <span class="asset-bar" :class="`is-${layer.category}`" aria-hidden="true" />
                  <span class="other-row__name" :title="`${layer.name} · ${layer.slug}`">{{
                    layer.name
                  }}</span>
                  <NIcon
                    v-if="layer.visibility === 'private'"
                    size="12"
                    class="layer-row__lock"
                    title="私有图层"
                    aria-label="私有图层"
                  ><LockClosedOutline /></NIcon>
                  <span class="proto-tag">{{ previewProtocolTag(layer.serviceType) }}</span>
                  <button
                    type="button"
                    class="jump-engine-btn"
                    :data-jump-engine="jumpTargetEngine(layer)"
                    :title="`切换到 ${previewEngineLabel(jumpTargetEngine(layer))} 并叠加此图层`"
                    @click="jumpToLayerEngine(layer)"
                  >切换到 {{ previewEngineLabel(jumpTargetEngine(layer)) }}</button>
                </div>
              </div>
            </section>
          </div>
        </div>

        <!-- 已叠加 -->
        <div
          v-show="activeTab === 'stack'"
          id="preview-panel-stack"
          class="preview-tabpanel preview-stack"
          role="tabpanel"
          aria-labelledby="preview-tab-stack"
        >
          <div class="stack-toolbar">
            <div class="stack-toolbar__info">
              <span class="stack-toolbar__engine">{{ previewEngineShort() }} 引擎</span>
              <span class="stack-toolbar__count">已叠加 {{ stackCount }} 个</span>
            </div>
            <NButton
              size="tiny"
              secondary
              data-stack-clear
              :disabled="stackCount === 0"
              title="清空当前引擎的已叠加图层"
              aria-label="清空当前引擎的已叠加图层"
              @click="clearCurrentStack"
            >
              <template #icon><NIcon size="13"><TrashOutline /></NIcon></template>
              清空叠加
            </NButton>
          </div>

          <div class="stack-scroll">
            <div v-if="loading && !layersLoaded" class="catalog-loading" role="status">
              <NSpin size="small" />
              <span>正在加载图层目录…</span>
            </div>

            <div
              v-else-if="loadError && layers.length === 0"
              class="inline-error"
              role="alert"
            >
              <NIcon size="16" class="inline-error__icon" aria-hidden="true"><WarningOutline /></NIcon>
              <div class="inline-error__body">
                <div class="inline-error__title">{{ loadError }}</div>
              </div>
              <button type="button" class="text-btn" @click="handleRefresh">重试</button>
            </div>

            <div v-else-if="stackCount === 0" class="stack-empty" data-stack-empty>
              <span class="stack-empty__icon" aria-hidden="true">
                <NIcon size="28"><LayersOutline /></NIcon>
              </span>
              <div class="stack-empty__title">还没有叠加图层</div>
              <div class="stack-empty__desc">
                切回「图层目录」，勾选当前引擎支持的图层后，可在这里调整顺序、透明度和显隐。
              </div>
              <NButton
                size="small"
                secondary
                data-stack-goto-catalog
                @click="goCatalogFromStack"
              >去图层目录</NButton>
            </div>

            <template v-else>
              <div class="stack-hint">拖动调整叠加顺序，第一行显示在最上层。</div>
              <div class="stack-list">
                <div
                  v-for="(layer, index) in currentStackLayers"
                  :key="layer.id"
                  class="stack-row"
                  :class="{
                    'is-hidden': isHidden(layer.id),
                    'is-dragging': draggingStackId === layer.id,
                    'is-drag-over': dragOverStackId === layer.id && draggingStackId !== layer.id,
                    'is-opacity-open': isOpacityOpen(layer.id),
                  }"
                  draggable="true"
                  data-stack-row
                  :data-stack-layer-id="layer.id"
                  :data-stack-layer-slug="layer.slug"
                  :data-stack-index="index"
                  @dragstart="handleStackDragStart($event, layer.id)"
                  @dragover="handleStackDragOver($event, layer.id)"
                  @dragleave="handleStackDragLeave($event, layer.id)"
                  @drop="handleStackDrop($event, layer.id)"
                  @dragend="handleStackDragEnd"
                  @click="handleStackRowClick($event, layer)"
                >
                  <span
                    class="stack-row__handle"
                    data-stack-drag-handle
                    title="拖拽调整叠加顺序"
                    aria-hidden="true"
                  >
                    <NIcon size="15"><ReorderThreeOutline /></NIcon>
                  </span>
                  <div class="stack-row__content">
                    <div class="stack-row__line">
                      <button
                        type="button"
                        class="stack-row__main"
                        data-stack-opacity-toggle
                        :aria-expanded="isOpacityOpen(layer.id) ? 'true' : 'false'"
                        :aria-controls="`stack-opacity-${layer.id}`"
                        :title="isOpacityOpen(layer.id) ? '收起透明度' : '展开透明度'"
                        @click.stop="toggleOpacityPanel(layer.id)"
                      >
                        <span
                          class="asset-bar"
                          :class="`is-${layer.category}`"
                          aria-hidden="true"
                        />
                        <span class="stack-row__name" :title="layer.name">{{ layer.name }}</span>
                        <span class="stack-row__opacity-badge" aria-hidden="true">
                          {{ Math.round(opacityOf(layer.id) * 100) }}% {{ isOpacityOpen(layer.id) ? '▾' : '▸' }}
                        </span>
                      </button>
                      <span class="stack-row__actions">
                        <button
                          type="button"
                          class="icon-action"
                          :class="{ 'is-off': isHidden(layer.id) }"
                          data-stack-action="toggle-visibility"
                          :title="isHidden(layer.id) ? '显示图层' : '隐藏图层'"
                          :aria-label="
                            isHidden(layer.id) ? `显示 ${layer.name}` : `隐藏 ${layer.name}`
                          "
                          :aria-pressed="isHidden(layer.id) ? 'false' : 'true'"
                          @click.stop="toggleLayerVisibility(layer)"
                        >
                          <NIcon size="15"
                            ><component :is="isHidden(layer.id) ? EyeOffOutline : EyeOutline"
                          /></NIcon>
                        </button>
                        <button
                          type="button"
                          class="icon-action"
                          data-stack-action="locate"
                          :disabled="!canLocateLayer(layer)"
                          :title="locateTitle(layer)"
                          :aria-label="locateTitle(layer)"
                          @click.stop="locateLayer(layer)"
                        >
                          <NIcon size="14"><LocateOutline /></NIcon>
                        </button>
                        <button
                          type="button"
                          class="icon-action icon-action--danger"
                          data-stack-action="remove"
                          title="移出画布"
                          :aria-label="`将 ${layer.name} 移出画布`"
                          @click.stop="removeFromStack(layer)"
                        >
                          <NIcon size="14"><CloseOutline /></NIcon>
                        </button>
                      </span>
                    </div>

                    <div
                      v-if="isOpacityOpen(layer.id)"
                      :id="`stack-opacity-${layer.id}`"
                      class="stack-row__opacity"
                      data-stack-opacity-panel
                      @click.stop
                    >
                      <span class="stack-row__opacity-label">透明度</span>
                      <input
                        type="range"
                        class="opacity-range"
                        min="0"
                        max="1"
                        step="0.05"
                        :value="opacityOf(layer.id)"
                        :aria-label="`${layer.name} 透明度`"
                        :aria-valuetext="`${Math.round(opacityOf(layer.id) * 100)}%`"
                        data-stack-opacity
                        :data-stack-opacity-layer-id="layer.id"
                        @input="handleOpacityInput(layer.id, $event)"
                      />
                      <span class="stack-row__opacity-value"
                        >{{ Math.round(opacityOf(layer.id) * 100) }}%</span
                      >
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>
      </aside>

      <!-- 右边缘拖拽调宽 -->
      <div
        class="preview-resize"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整图层侧栏宽度"
        aria-controls="preview-layer-panel"
        :aria-valuenow="sidebarWidth"
        aria-valuemin="300"
        aria-valuemax="520"
        :aria-valuetext="`${sidebarWidth} 像素`"
        tabindex="0"
        data-sidebar-resize
        :class="{ 'is-dragging': sidebarResizing }"
        title="拖拽调整侧栏宽度"
        @pointerdown="startSidebarResize"
        @keydown="handleResizeKeydown"
      >
        <span class="preview-resize__grip" aria-hidden="true" />
      </div>
    </div>

    <!-- 右侧：工具栏 + 地图 -->
    <main class="preview-main">
      <div class="preview-toolbar" data-preview-toolbar>
        <div class="preview-toolbar__left">
          <button
            v-if="sidebarCollapsed"
            ref="expandPillRef"
            type="button"
            class="expand-pill"
            data-sidebar-expand
            title="展开图层侧栏"
            :aria-label="`展开图层侧栏，当前引擎可用 ${engineAvailableCount} 个图层`"
            @click="expandSidebar"
          >
            <NIcon size="15" aria-hidden="true"><LayersOutline /></NIcon>
            <span>图层 ({{ engineAvailableCount }})</span>
          </button>

          <div
            class="engine-group"
            role="group"
            aria-label="预览引擎切换"
            data-tour="preview-engine-bar"
            data-preview-engine-bar
            :data-active-engine="activeEngine"
            :data-recommended-engine="recommendedEngine"
          >
            <NButton
              v-for="option in engineOptions"
              :key="option.value"
              size="small"
              round
              class="engine-btn whitespace-nowrap"
              :class="{
                'engine-btn--active': activeEngine === option.value,
                'engine-btn--active-light': activeEngine === option.value && isLight,
              }"
              :type="activeEngine === option.value ? 'primary' : 'default'"
              :quaternary="activeEngine !== option.value"
              :title="`${option.hint}（当前范围可用 ${option.count} 个）`"
              :aria-pressed="activeEngine === option.value ? 'true' : 'false'"
              :data-preview-engine="option.value"
              :data-engine-count="option.count"
              @click="selectEngine(option.value)"
            >{{ option.label }} ({{ option.count }})</NButton>
          </div>
        </div>

        <div class="preview-toolbar__meta">
          <span
            class="preview-stats"
            data-preview-stats
            :title="`当前引擎可用 ${engineAvailableCount} 个，筛选范围内共 ${scopedLayers.length} 个图层`"
          >当前引擎可用 <strong>{{ engineAvailableCount }}</strong> / 共
            <strong>{{ scopedLayers.length }}</strong></span
          >
          <NButton
            size="small"
            secondary
            data-preview-refresh
            :loading="refreshing"
            title="刷新目录"
            aria-label="刷新目录"
            @click="handleRefresh"
          >
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新目录
          </NButton>
        </div>
      </div>

      <div class="preview-canvas" data-preview-canvas>
        <MapWorkbench
          v-show="activeEngine === 'openlayers'"
          ref="mapRef"
          :layers="openLayersItems"
          :focus-bbox="focusBbox"
          :enable-feature-info="true"
          height="100%"
        />
        <CesiumWorkbench
          v-if="activeEngine === 'cesium'"
          :layers="cesiumItems"
          :focus-bbox="focusBbox"
          :show-switch-open-layers="true"
          :show-empty-banner="false"
          :enable-feature-info="true"
          height="100%"
          @switch-open-layers="selectEngine('openlayers')"
          @ready="handleCesiumReady"
        />
        <GeologyThreeWorkbench
          v-if="activeEngine === 'three' && hasCurrentEngineStack && hasVisibleGeologyThreeLayers"
          :layers="threeItems"
          :focus-bbox="focusBbox"
          :show-switch-open-layers="true"
          height="100%"
          @switch-open-layers="selectEngine('openlayers')"
        />
        <ThreeWorkbench
          v-else-if="activeEngine === 'three' && hasCurrentEngineStack"
          :layers="threeItems"
          :focus-bbox="focusBbox"
          :show-switch-open-layers="true"
          height="100%"
          @switch-open-layers="selectEngine('openlayers')"
        />

        <!-- 栈为空时的干净画布占位：不展示任何常驻引导文案，引导统一收进「已叠加」空状态 -->
        <div
          v-if="activeEngine === 'three' && !hasCurrentEngineStack"
          class="canvas-blank"
          data-preview-canvas-blank
          aria-hidden="true"
        />

        <LayerLegendCard :layers="activeLegendLayers" />
      </div>
    </main>
  </div>
</template>

<style scoped>
/* =========================================================================
 * 图层预览：全高双栏紧凑工作台（深色 / 浅色双主题）
 * ========================================================================= */
.preview-page {
  --pv-border: rgba(148, 163, 184, 0.2);
  --pv-border-strong: rgba(56, 189, 248, 0.34);
  --pv-panel-bg: rgba(7, 13, 28, 0.9);
  --pv-panel-solid: #070d1c;
  --pv-toolbar-bg: rgba(7, 13, 28, 0.9);
  --pv-row-hover: rgba(56, 189, 248, 0.075);
  --pv-row-selected: rgba(0, 229, 255, 0.105);
  --pv-row-selected-border: rgba(0, 229, 255, 0.78);
  --pv-text: #dbe5f3;
  --pv-text-strong: #f8fafc;
  --pv-text-muted: #8fa1ba;
  --pv-text-faint: #64748b;
  --pv-input-bg: rgba(8, 16, 32, 0.86);
  --pv-chip-bg: rgba(148, 163, 184, 0.09);
  --pv-chip-border: rgba(148, 163, 184, 0.2);
  --pv-danger: #fb7185;
  --pv-danger-bg: rgba(244, 63, 94, 0.13);
  --pv-accent: #00e5ff;
  --pv-accent-contrast: #04212d;
  --pv-shadow: 0 10px 30px -16px rgba(0, 0, 0, 0.7);
  position: relative;
  display: flex;
  width: 100%;
  /* 控制台顶栏固定 62px：用确定高度而非百分比，避免父级高度未传递时 flex 子项塌陷 */
  height: calc(100vh - 62px);
  max-height: calc(100vh - 62px);
  min-height: 0;
  align-items: stretch;
  min-width: 0;
  overflow: hidden;
  color: var(--pv-text);
  background: transparent;
}

.preview-page--light {
  --pv-border: rgba(148, 163, 184, 0.32);
  --pv-border-strong: rgba(37, 99, 235, 0.32);
  --pv-panel-bg: rgba(255, 255, 255, 0.9);
  --pv-panel-solid: #ffffff;
  --pv-toolbar-bg: rgba(255, 255, 255, 0.9);
  --pv-row-hover: rgba(37, 99, 235, 0.055);
  --pv-row-selected: rgba(37, 99, 235, 0.085);
  --pv-row-selected-border: rgba(37, 99, 235, 0.78);
  --pv-text: #1e293b;
  --pv-text-strong: #0f172a;
  --pv-text-muted: #64748b;
  --pv-text-faint: #94a3b8;
  --pv-input-bg: rgba(255, 255, 255, 0.92);
  --pv-chip-bg: rgba(100, 116, 139, 0.08);
  --pv-chip-border: rgba(100, 116, 139, 0.22);
  --pv-danger: #be123c;
  --pv-danger-bg: rgba(225, 29, 72, 0.09);
  --pv-accent: #2563eb;
  --pv-accent-contrast: #ffffff;
  --pv-shadow: 0 10px 30px -18px rgba(15, 23, 42, 0.35);
}

/* -------------------------------------------------------------------------
 * 侧栏 / 面板
 * ------------------------------------------------------------------------- */
.preview-sidebar {
  position: relative;
  z-index: 6;
  flex: 0 0 auto;
  height: 100%;
  min-height: 0;
  min-width: 300px;
  max-width: 520px;
}

.preview-panel {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  border-right: 1px solid var(--pv-border);
  background: var(--pv-panel-bg);
  -webkit-backdrop-filter: blur(18px) saturate(1.15);
  backdrop-filter: blur(18px) saturate(1.15);
  box-shadow: 8px 0 26px -22px rgba(0, 0, 0, 0.55);
}

.preview-tabs {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 8px 0 10px;
  border-bottom: 1px solid var(--pv-border);
}

.preview-tabs__list {
  display: flex;
  align-items: stretch;
  gap: 2px;
  min-width: 0;
  height: 38px;
}

.preview-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  margin-bottom: -1px;
  padding: 0 9px;
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 6px 6px 0 0;
  background: transparent;
  color: var(--pv-text-muted);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color 0.16s ease,
    border-color 0.16s ease,
    background-color 0.16s ease;
}

.preview-tab:hover {
  color: var(--pv-text-strong);
  background: var(--pv-row-hover);
}

.preview-tab.is-active {
  color: var(--pv-accent);
  font-weight: 600;
  border-bottom-color: var(--pv-accent);
}

.preview-tab:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: -3px;
}

.preview-tabs__collapse {
  margin-bottom: 4px;
}

.preview-tabpanel {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

/* -------------------------------------------------------------------------
 * 通用小按钮 / 图标动作
 * ------------------------------------------------------------------------- */
.icon-action {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--pv-text-muted);
  cursor: pointer;
  transition:
    color 0.14s ease,
    background-color 0.14s ease,
    opacity 0.14s ease;
}

.icon-action:hover:not(:disabled) {
  color: var(--pv-accent);
  background: var(--pv-row-hover);
}

.icon-action:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: -2px;
}

.icon-action:disabled {
  opacity: 0.32;
  cursor: not-allowed;
}

.icon-action--danger:hover:not(:disabled) {
  color: var(--pv-danger);
  background: var(--pv-danger-bg);
}

.icon-action.is-off {
  color: var(--pv-text-faint);
}

.text-btn {
  flex: none;
  padding: 2px 6px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--pv-accent);
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.14s ease;
}

.text-btn:hover:not(:disabled) {
  background: var(--pv-row-hover);
}

.text-btn:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 1px;
}

.text-btn:disabled {
  opacity: 0.5;
  cursor: default;
}

/* -------------------------------------------------------------------------
 * 目录顶部：搜索 + 筛选 + 视图切换
 * ------------------------------------------------------------------------- */
.catalog-top {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 7px;
  padding: 9px 10px 8px;
}

.catalog-search {
  width: 100%;
}

.catalog-search__icon {
  color: var(--pv-text-muted);
}

.catalog-filters {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.catalog-filters--single {
  justify-content: flex-end;
}

.catalog-folder-select {
  flex: 1 1 0;
  min-width: 88px;
}

.view-toggle {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 1px;
  padding: 2px;
  border: 1px solid var(--pv-border);
  border-radius: 8px;
  background: var(--pv-chip-bg);
}

.view-toggle__btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 24px;
  padding: 0 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--pv-text-muted);
  font: inherit;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color 0.14s ease,
    background-color 0.14s ease,
    box-shadow 0.14s ease;
}

.view-toggle__btn:hover {
  color: var(--pv-text-strong);
}

.view-toggle__btn.is-active {
  background: var(--pv-accent);
  color: var(--pv-accent-contrast);
  font-weight: 600;
}

.preview-page--light .view-toggle__btn.is-active {
  color: #ffffff;
}

.view-toggle__btn:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 1px;
}

.folder-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 4px 6px;
  border: 1px dashed var(--pv-border);
  border-radius: 6px;
  color: var(--pv-text-muted);
  font-size: 11px;
  line-height: 1.4;
}

.folder-error__text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* -------------------------------------------------------------------------
 * 目录滚动区 / 分组 / 单行图层
 * ------------------------------------------------------------------------- */
.catalog-scroll {
  flex: 1;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 4px 8px 14px;
  overscroll-behavior: contain;
}

.catalog-loading,
.stack-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 26px 10px;
  color: var(--pv-text-muted);
  font-size: 12px;
}

.preview-group + .preview-group {
  margin-top: 2px;
}

.preview-group__head {
  display: flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 4px 4px 0;
  color: var(--pv-text-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  line-height: 1.2;
  user-select: none;
}

.preview-group__folder-icon {
  flex: none;
  opacity: 0.7;
}

.preview-group__title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-group__count {
  margin-left: 2px;
  color: var(--pv-text-faint);
  font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas,
    monospace;
  font-size: 10.5px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.preview-group__rows {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.layer-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 4px;
  height: 36px;
  min-height: 36px;
  padding: 0 4px;
  border-radius: 7px;
  transition:
    background-color 0.14s ease,
    box-shadow 0.14s ease;
}

.layer-row:hover {
  background: var(--pv-row-hover);
}

.layer-row.is-selected {
  background: var(--pv-row-selected);
  box-shadow: inset 2px 0 0 var(--pv-row-selected-border);
}

.layer-row.is-selected:hover {
  background: var(--pv-row-selected);
}

.layer-row__main {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 7px;
  min-width: 0;
  height: 100%;
  cursor: pointer;
}

.layer-row__checkbox {
  flex: none;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--pv-accent);
  cursor: pointer;
}

.layer-row__checkbox:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 2px;
}

.asset-bar {
  flex: none;
  width: 3px;
  height: 16px;
  border-radius: 2px;
  background: #94a3b8;
}

.asset-bar.is-vector {
  background: #22d3ee;
}
.asset-bar.is-imagery {
  background: #fbbf24;
}
.asset-bar.is-terrain {
  background: #34d399;
}
.asset-bar.is-model_3d {
  background: #818cf8;
}
.asset-bar.is-gravity_field {
  background: #fb7185;
}
.asset-bar.is-geology {
  background: #fb923c;
}
.asset-bar.is-other {
  background: #94a3b8;
}

.preview-page--light .asset-bar.is-vector {
  background: #0891b2;
}
.preview-page--light .asset-bar.is-imagery {
  background: #d97706;
}
.preview-page--light .asset-bar.is-terrain {
  background: #059669;
}
.preview-page--light .asset-bar.is-model_3d {
  background: #4f46e5;
}
.preview-page--light .asset-bar.is-gravity_field {
  background: #e11d48;
}
.preview-page--light .asset-bar.is-geology {
  background: #ea580c;
}

.layer-row__name {
  min-width: 0;
  overflow: hidden;
  color: var(--pv-text);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.layer-row.is-selected .layer-row__name {
  color: var(--pv-text-strong);
}

.layer-row__trail {
  position: relative;
  flex: none;
  width: 76px;
  height: 26px;
}

.layer-row__meta,
.layer-row__actions {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
}

.layer-row__meta {
  gap: 4px;
  padding-right: 2px;
  transition: opacity 0.14s ease;
}

.layer-row__actions {
  gap: 1px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.14s ease;
}

.layer-row:hover .layer-row__actions,
.layer-row:focus-within .layer-row__actions,
.layer-row.is-menu-open .layer-row__actions {
  opacity: 1;
  pointer-events: auto;
}

.layer-row:hover .layer-row__meta,
.layer-row:focus-within .layer-row__meta,
.layer-row.is-menu-open .layer-row__meta {
  opacity: 0;
  pointer-events: none;
}

.layer-row__lock {
  flex: none;
  color: var(--pv-text-faint);
}

.proto-tag {
  display: inline-flex;
  flex: none;
  align-items: center;
  height: 17px;
  padding: 0 4px;
  border: 1px solid var(--pv-chip-border);
  border-radius: 4px;
  background: var(--pv-chip-bg);
  color: var(--pv-text-muted);
  font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas,
    monospace;
  font-size: 9.5px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0.01em;
  white-space: nowrap;
}

/* -------------------------------------------------------------------------
 * 空态 / 错误
 * ------------------------------------------------------------------------- */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  padding: 46px 16px 30px;
  text-align: center;
}

.empty-state--compact {
  padding: 22px 14px 18px;
}

.empty-state__icon,
.stack-empty__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border: 1px solid var(--pv-border);
  border-radius: 14px;
  background: var(--pv-chip-bg);
  color: var(--pv-text-muted);
}

.empty-state__title,
.stack-empty__title {
  color: var(--pv-text-strong);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
}

.empty-state__desc,
.stack-empty__desc {
  max-width: 258px;
  color: var(--pv-text-muted);
  font-size: 11.5px;
  line-height: 1.65;
}

.inline-error {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 4px 2px 8px;
  padding: 8px 9px;
  border: 1px solid rgba(244, 63, 94, 0.34);
  border-radius: 8px;
  background: var(--pv-danger-bg);
  color: var(--pv-text);
}

.preview-page--light .inline-error {
  border-color: rgba(225, 29, 72, 0.28);
}

.inline-error__icon {
  flex: none;
  margin-top: 1px;
  color: var(--pv-danger);
}

.inline-error__body {
  flex: 1;
  min-width: 0;
}

.inline-error__title {
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.inline-error__hint {
  margin-top: 2px;
  color: var(--pv-text-muted);
  font-size: 11px;
  line-height: 1.5;
}

/* -------------------------------------------------------------------------
 * 其他引擎图层（沉底折叠）
 * ------------------------------------------------------------------------- */
.other-section {
  margin-top: 8px;
  padding-top: 2px;
  border-top: 1px dashed var(--pv-border);
}

.other-section__toggle {
  display: flex;
  align-items: center;
  gap: 5px;
  width: 100%;
  height: 30px;
  padding: 0 5px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--pv-text-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  transition:
    color 0.14s ease,
    background-color 0.14s ease;
}

.other-section__toggle:hover {
  color: var(--pv-text-strong);
  background: var(--pv-row-hover);
}

.other-section__toggle:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: -2px;
}

.other-section__chevron {
  flex: none;
  transition: transform 0.16s ease;
}

.other-section__chevron.is-open {
  transform: rotate(90deg);
}

.other-section__list {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 1px 0 2px;
}

.other-row {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 5px;
  border-radius: 6px;
  opacity: 0.82;
  transition:
    opacity 0.14s ease,
    background-color 0.14s ease;
}

.other-row:hover {
  background: var(--pv-row-hover);
  opacity: 1;
}

.other-row__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--pv-text);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.jump-engine-btn {
  flex: none;
  height: 22px;
  padding: 0 6px;
  border: 1px solid var(--pv-border-strong);
  border-radius: 5px;
  background: var(--pv-chip-bg);
  color: var(--pv-accent);
  font: inherit;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background-color 0.14s ease,
    border-color 0.14s ease,
    color 0.14s ease;
}

.jump-engine-btn:hover {
  border-color: var(--pv-accent);
  background: var(--pv-row-selected);
}

.jump-engine-btn:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 1px;
}

/* -------------------------------------------------------------------------
 * 「已叠加」面板
 * ------------------------------------------------------------------------- */
.stack-toolbar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--pv-border);
}

.stack-toolbar__info {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 7px;
  min-width: 0;
}

.stack-toolbar__engine {
  color: var(--pv-text-strong);
  font-size: 12px;
  font-weight: 600;
}

.stack-toolbar__count {
  color: var(--pv-text-muted);
  font-size: 11px;
}

.stack-scroll {
  flex: 1;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 8px 8px 14px;
  overscroll-behavior: contain;
}

.stack-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 54px 16px 30px;
  text-align: center;
}

.stack-hint {
  padding: 0 5px 6px;
  color: var(--pv-text-faint);
  font-size: 10.5px;
  line-height: 1.5;
}

.stack-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.stack-row {
  display: flex;
  align-items: flex-start;
  gap: 2px;
  min-height: 36px;
  padding: 2px 4px 2px 1px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  cursor: default;
  transition:
    background-color 0.14s ease,
    border-color 0.14s ease,
    opacity 0.14s ease;
}

.stack-row:hover {
  background: var(--pv-row-hover);
}

.stack-row.is-opacity-open {
  background: var(--pv-row-hover);
  border-color: var(--pv-border);
}

.stack-row.is-dragging {
  opacity: 0.42;
}

.stack-row.is-drag-over {
  border-color: var(--pv-border-strong);
  box-shadow: inset 0 2px 0 var(--pv-accent);
}

.stack-row__handle {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 30px;
  margin-top: 1px;
  border-radius: 5px;
  color: var(--pv-text-faint);
  cursor: grab;
}

.stack-row__handle:hover {
  color: var(--pv-text-muted);
  background: var(--pv-row-hover);
}

.stack-row__handle:active {
  cursor: grabbing;
}

.stack-row__content {
  flex: 1;
  min-width: 0;
}

.stack-row__line {
  display: flex;
  align-items: center;
  gap: 2px;
  height: 30px;
  min-width: 0;
}

.stack-row__main {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 7px;
  min-width: 0;
  height: 30px;
  padding: 0 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.14s ease;
}

.stack-row__main:hover {
  background: var(--pv-row-hover);
}

.stack-row__main:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: -2px;
}

.stack-row__name {
  min-width: 0;
  overflow: hidden;
  color: var(--pv-text);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stack-row__opacity-badge {
  flex: none;
  margin-left: auto;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(148, 163, 184, 0.14);
  color: var(--pv-text-muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  line-height: 1.3;
}

.stack-row.is-hidden .stack-row__name {
  color: var(--pv-text-muted);
}

.stack-row.is-hidden .asset-bar {
  opacity: 0.42;
}

.stack-row__actions {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 1px;
}

.stack-row__opacity {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 2px 5px 7px 6px;
}

.stack-row__opacity-label {
  flex: none;
  color: var(--pv-text-muted);
  font-size: 10.5px;
  white-space: nowrap;
}

.stack-row__opacity-value {
  flex: none;
  width: 30px;
  color: var(--pv-text-muted);
  font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas,
    monospace;
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.opacity-range {
  flex: 1;
  min-width: 0;
  height: 18px;
  margin: 0;
  accent-color: var(--pv-accent);
  cursor: pointer;
}

.opacity-range:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 2px;
  border-radius: 4px;
}

/* -------------------------------------------------------------------------
 * 拖拽调宽手柄
 * ------------------------------------------------------------------------- */
.preview-resize {
  position: absolute;
  top: 0;
  right: -5px;
  bottom: 0;
  z-index: 30;
  display: flex;
  justify-content: center;
  width: 10px;
  cursor: col-resize;
  touch-action: none;
  outline: none;
}

.preview-resize__grip {
  width: 2px;
  height: 100%;
  background: transparent;
  transition:
    background-color 0.14s ease,
    box-shadow 0.14s ease;
}

.preview-resize:hover .preview-resize__grip,
.preview-resize:focus-visible .preview-resize__grip,
.preview-resize.is-dragging .preview-resize__grip {
  background: var(--pv-accent);
  box-shadow: 0 0 10px -1px var(--pv-accent);
}

/* -------------------------------------------------------------------------
 * 右侧地图区
 * ------------------------------------------------------------------------- */
.preview-main {
  position: relative;
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
}

.preview-toolbar {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
  min-height: 48px;
  padding: 7px 12px;
  border-bottom: 1px solid var(--pv-border);
  background: var(--pv-toolbar-bg);
  -webkit-backdrop-filter: blur(18px);
  backdrop-filter: blur(18px);
}

.preview-toolbar__left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.engine-group {
  display: inline-flex;
  flex: none;
  flex-wrap: nowrap;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--pv-border);
  border-radius: 999px;
  background: var(--pv-panel-bg);
  box-shadow: var(--pv-shadow);
}

.engine-group :deep(.n-button) {
  font-size: 12px;
}

.preview-toolbar__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
  margin-left: auto;
}

.preview-stats {
  color: var(--pv-text-muted);
  font-size: 11.5px;
  line-height: 1.4;
  white-space: nowrap;
}

.preview-stats strong {
  color: var(--pv-text-strong);
  font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas,
    monospace;
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.preview-canvas {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

.preview-canvas > :deep(:not([data-preview-legend])) {
  height: 100%;
}

.canvas-blank {
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  border: 1px solid var(--pv-border-strong);
  border-radius: 10px;
  background-color: #050b16;
  background-image:
    radial-gradient(ellipse 68% 58% at 50% 44%, rgba(34, 211, 238, 0.085), transparent 70%),
    linear-gradient(rgba(56, 189, 248, 0.055) 1px, transparent 1px),
    linear-gradient(90deg, rgba(56, 189, 248, 0.055) 1px, transparent 1px);
  background-size:
    auto,
    44px 44px,
    44px 44px;
}

.preview-page--light .canvas-blank {
  border-color: rgba(148, 163, 184, 0.34);
  background-color: #e8f1f8;
  background-image:
    radial-gradient(ellipse 68% 58% at 50% 44%, rgba(255, 255, 255, 0.8), transparent 72%),
    linear-gradient(rgba(100, 116, 139, 0.13) 1px, transparent 1px),
    linear-gradient(90deg, rgba(100, 116, 139, 0.13) 1px, transparent 1px);
}

.expand-pill {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--pv-border-strong);
  border-radius: 999px;
  background: var(--pv-panel-bg);
  color: var(--pv-text-strong);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  box-shadow: var(--pv-shadow);
  transition:
    border-color 0.16s ease,
    color 0.16s ease,
    background-color 0.16s ease;
}

.expand-pill:hover {
  border-color: var(--pv-accent);
  color: var(--pv-accent);
}

.expand-pill:focus-visible {
  outline: 2px solid var(--pv-accent);
  outline-offset: 2px;
}

/* -------------------------------------------------------------------------
 * 服务信息气泡
 * ------------------------------------------------------------------------- */
.service-pop {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.service-pop__name {
  padding-bottom: 5px;
  margin-bottom: 1px;
  overflow: hidden;
  color: var(--pv-text-strong);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-bottom: 1px solid var(--pv-border);
}

.service-pop__row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 11.5px;
  line-height: 1.55;
}

.service-pop__key {
  flex: none;
  color: var(--pv-text-muted);
}

.service-pop__val {
  min-width: 0;
  overflow: hidden;
  color: var(--pv-text);
  text-align: right;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.service-pop__edit {
  margin-top: 4px;
}

/* -------------------------------------------------------------------------
 * 响应式 / 减弱动效
 * ------------------------------------------------------------------------- */
@media (prefers-reduced-motion: reduce) {
  .preview-page *,
  .preview-page *::before,
  .preview-page *::after {
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }

  .other-section__chevron {
    transition: none;
  }
}

/* 窄屏：侧栏改为覆盖在画布上，避免把地图挤成零宽；收起后即可全宽查看地图。 */
@media (max-width: 720px) {
  .preview-page {
    position: relative;
  }

  .preview-sidebar {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
    z-index: 45;
    width: min(100%, 360px) !important;
    min-width: 0;
    max-width: 100%;
    box-shadow: 10px 0 28px -12px rgba(0, 0, 0, 0.65);
  }

  .preview-main {
    flex: 1 1 100%;
    width: 100%;
  }

  .preview-resize {
    display: none;
  }
}

:global(html.preview-sidebar-resizing),
:global(html.preview-sidebar-resizing body) {
  cursor: col-resize !important;
  user-select: none !important;
}
</style>
