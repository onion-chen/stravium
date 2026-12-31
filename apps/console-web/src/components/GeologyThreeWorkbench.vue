<script setup lang="ts">
/**
 * v1.10 地质模型 Three.js 工作台
 *
 * - 仅消费 visible !== false && serviceType === 'geology_model' 的图层；
 * - manifest.json → 分层 GLB（本地 ENU / glTF Y-up 原点加载，不做自动居中）；
 * - 样式上下文复用 loadGeologyRenderContext（图层 styleJson / 方案库 / 内置兜底）；
 * - 支持 scheme / solid 切换、单层显隐与透明度、分层剥离、Z-Scale、3D 钻孔柱；
 * - 贴图按方案 / 覆盖项异步准备，失败自动降级为纯色并记录告警，不重载 GLB；
 * - 点击（pointerdown → pointerup 位移 ≤ 5px）射线拾取：优先钻孔柱，其次地层；
 * - 所有异步加载带 generation + AbortController 竞态保护；卸载 / 切换释放 GPU 资源。
 */
import { computed, markRaw, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import type { BboxTuple } from '@/types/domain'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { useTheme } from '@/composables/useTheme'
import { hasModifierKey, isEditableTarget } from '@/utils/shortcuts'
import type {
  GeologyBoreholeStratum,
  GeologyBoreholesData,
  GeologyDisplayMode,
  GeologyFillMode,
  GeologyLayerOverride,
  GeologyManifest,
  GeologyManifestStratum,
  GeologyResolvedStratumStyle,
  GeologyRule,
  GeologyTexture,
} from '@/types/geology'
import {
  BUILTIN_FALLBACK_RULES,
  DEFAULT_GEOLOGY_STYLE,
  isRecord,
  normalizeGeologyBoreholes,
  normalizeGeologyManifest,
  resolveGeologyStratumStyle,
} from '@/utils/geology'
import {
  loadGeologyRenderContext,
  type GeologyContextSource,
  type GeologyRenderContext,
} from '@/utils/geologyRenderContext'
import { prepareGeologyTextureUrl } from '@/utils/geologyTexture'
import { getLayerAuthHeaderRecord, layerFetch } from '@/utils/layerAuth'
import { computeCameraFit, disposeObject3D, niceGridSize } from '@/utils/threeModel'
import {
  buildGeologyBoreholeSegments,
  describeGeologyRuleMatch,
  findRowOrderByStratumCode,
  formatGeologyCoordinates,
  formatGeologyMeasure,
  geologyBoreholeRadius,
  geologyFillModeLabel,
  geologyManifestBounds,
  geologySchemeSourceLabel,
  geologyStratumStats,
  resolveGeologyBoreholesUrl,
  resolveGeologyManifestUrl,
  type GeologyBoreholePickInfo,
  type GeologyBoreholesLoadState,
  type GeologyBoreholeSegment,
  type GeologyDegradedState,
  type GeologyFailedState,
  type GeologyHoleStratumBrief,
  type GeologyPickInfo,
  type GeologyRangeStat,
  type GeologyStratumPickInfo,
  type GeologyStratumState,
  type GeologyStratumStats,
  type GeologyTextureLoadState,
  type GeologyWorkbenchState,
} from '@/utils/geologyThree'

const props = withDefaults(
  defineProps<{
    layers?: WorkbenchLayerItem[]
    focusBbox?: BboxTuple | null
    height?: string
    /** 空态是否显示「切回 OpenLayers」按钮：仅能处理 switch-open-layers 事件的调用方开启 */
    showSwitchOpenLayers?: boolean
  }>(),
  {
    layers: () => [],
    focusBbox: null,
    height: '100%',
    showSwitchOpenLayers: false,
  },
)

const emit = defineEmits<{
  (e: 'switch-open-layers'): void
  (e: 'ready', state: GeologyWorkbenchState): void
}>()

const { isLight } = useTheme()
const layerSelectId = `gis-geology-layer-select-${useId()}`

/* ---------------- 主题调色板（与 Three 工作台保持同一套深空 / 浅蓝语言） ---------------- */

interface GeologyThemePalette {
  background: string
  grid: string
  gridCenter: string
  axisX: string
  axisY: string
  axisZ: string
  hemiSky: string
  hemiGround: string
  hemiIntensity: number
  dirColor: string
  dirIntensity: number
  ambientColor: string
  ambientIntensity: number
  exposure: number
}

const THEME_DARK: GeologyThemePalette = {
  background: '#050b16',
  grid: '#1a3552',
  gridCenter: '#0e7490',
  axisX: '#fb7185',
  axisY: '#4ade80',
  axisZ: '#60a5fa',
  hemiSky: '#e6f2ff',
  hemiGround: '#1e293b',
  hemiIntensity: 1.85,
  dirColor: '#fff6e8',
  dirIntensity: 2.9,
  ambientColor: '#bfdbfe',
  ambientIntensity: 0.5,
  exposure: 1.12,
}

const THEME_LIGHT: GeologyThemePalette = {
  background: '#e8f1f8',
  grid: '#b6c8da',
  gridCenter: '#0891b2',
  axisX: '#dc2626',
  axisY: '#16a34a',
  axisZ: '#2563eb',
  hemiSky: '#ffffff',
  hemiGround: '#9fb3c8',
  hemiIntensity: 2.05,
  dirColor: '#ffffff',
  dirIntensity: 2.5,
  ambientColor: '#e0f2fe',
  ambientIntensity: 0.65,
  exposure: 1.05,
}

const CAMERA_DIRECTION = new THREE.Vector3(0.95, 0.72, 1.25).normalize()
const GRID_DIVISIONS = 20
const Z_SCALE_MIN = 1
const Z_SCALE_MAX = 5
const PEEL_MAX = 3
const BOREHOLE_RENDER_ORDER_BASE = 1000
const WEBGL_ERROR_MESSAGE =
  '当前浏览器环境无法初始化 WebGL 渲染上下文，请检查浏览器图形加速设置后重试。'
const EMPTY_TEXTURES = new Map<number, GeologyTexture>()
const EMPTY_OVERRIDES: Record<string, GeologyLayerOverride> = {}

/* ---------------- 图层筛选与选中 ---------------- */

function layerKey(layer: WorkbenchLayerItem): string {
  const slug = typeof layer.slug === 'string' ? layer.slug.trim() : ''
  return slug || String(layer.id ?? '')
}

function layerLabel(layer: WorkbenchLayerItem): string {
  const name = typeof layer.name === 'string' ? layer.name.trim() : ''
  return name || layerKey(layer) || '未命名地质模型'
}

const geologyLayers = computed<WorkbenchLayerItem[]>(() =>
  (props.layers || []).filter(
    (layer) => Boolean(layer) && layer.visible !== false && layer.serviceType === 'geology_model',
  ),
)

const hasGeologyLayers = computed(() => geologyLayers.value.length > 0)
const selectedKey = ref('')

const activeLayer = computed<WorkbenchLayerItem | null>(() => {
  const list = geologyLayers.value
  if (list.length === 0) return null
  return list.find((layer) => layerKey(layer) === selectedKey.value) || list[0]
})

const activeLayerKey = computed(() => (activeLayer.value ? layerKey(activeLayer.value) : ''))
const activeLayerName = computed(() =>
  activeLayer.value ? layerLabel(activeLayer.value) : '',
)
const activeLayerId = computed<number | string | null>(() =>
  activeLayer.value ? activeLayer.value.id : null,
)

watch(
  geologyLayers,
  (list) => {
    if (list.length === 0) {
      selectedKey.value = ''
      return
    }
    if (!list.some((layer) => layerKey(layer) === selectedKey.value)) {
      selectedKey.value = layerKey(list[0])
    }
  },
  { immediate: true },
)

/** 只有活动图层 / 清单地址 / 样式版本 / 内联样式真正变化时才重新加载。 */
const loadSignature = computed(() => {
  const layer = activeLayer.value
  if (!layer) return ''
  return JSON.stringify([
    activeLayerKey.value,
    layer.id ?? '',
    layer.styleVersion ?? '',
    layer.styleJson ?? '',
    resolveGeologyManifestUrl(layer),
  ])
})

/* ---------------- 响应式状态 ---------------- */

interface StratumRow {
  order: number
  index: number
  key: string
  stratum: GeologyManifestStratum
  glbUrl: string
  code: string
  name: string
  lithologyCode: string | null
  color: string
  requestedFillMode: GeologyFillMode
  fillMode: GeologyFillMode
  textureId: number | null
  textureState: GeologyTextureLoadState
  uvScale: number
  roughness: number
  opacity: number
  visible: boolean
  matched: boolean
  degraded: boolean
  degradedReason: string
  rule: GeologyRule | null
  override: GeologyLayerOverride | null
  ruleSummary: string
  stats: GeologyStratumStats
  loaded: boolean
  failed: boolean
  loadError: string
}

const shellRef = ref<HTMLDivElement | null>(null)
const stageRef = ref<HTMLDivElement | null>(null)
const viewportRef = ref<HTMLDivElement | null>(null)

const ready = ref(false)
const loading = ref(false)
const error = ref('')
const errorCode = ref('')
const manifest = shallowRef<GeologyManifest | null>(null)
const context = shallowRef<GeologyRenderContext | null>(null)
const rows = ref<StratumRow[]>([])
const mode = ref<GeologyDisplayMode>('scheme')
const zScale = ref(1)
const explode = ref(0)
const boreholesVisible = ref(true)
const showGrid = ref(true)
const showAxes = ref(true)
const autoRotate = ref(false)
const pick = ref<GeologyPickInfo | null>(null)
const warnings = ref<string[]>([])
const boreholeCount = ref(0)
const boreholeSegmentsCount = ref(0)
const boreholesState = ref<GeologyBoreholesLoadState>('idle')
const boreholesError = ref('')
const schemeSource = ref<GeologyContextSource | ''>('')
const schemeName = ref('')
const schemeNote = ref('')
const usingFallback = ref(false)
const glbRequests = ref(0)
const manifestUrl = ref('')
const boreholesUrl = ref('')

/* ---------------- 展示计算 ---------------- */

const strataCount = computed(() => manifest.value?.strata.length ?? 0)
const loadedStrata = computed(() => rows.value.filter((row) => row.loaded).length)
const failedStrata = computed(() => rows.value.filter((row) => row.failed).length)
const visibleStratumCount = computed(() => rows.value.filter((row) => row.visible).length)

const degradedStrata = computed<GeologyDegradedState[]>(() =>
  rows.value
    .filter((row) => row.degraded)
    .map((row) => ({
      order: row.order,
      index: row.index,
      stratumCode: row.code,
      stratumName: row.name,
      reason: row.degradedReason,
    })),
)

const failedStrataDetails = computed<GeologyFailedState[]>(() =>
  rows.value
    .filter((row) => row.failed)
    .map((row) => ({
      order: row.order,
      index: row.index,
      stratumCode: row.code,
      stratumName: row.name,
      reason: row.loadError,
    })),
)

const schemeSourceLabel = computed(() => geologySchemeSourceLabel(schemeSource.value))

const modeNote = computed(() =>
  mode.value === 'scheme'
    ? '按配色方案渲染「纯色 / 成品贴图 / 底色 + 花纹」；贴图缺失或加载失败会自动降级为纯色。'
    : '忽略方案贴图与填充模式，所有地层统一使用方案色或兜底纯色。',
)

const boreholeStatusLabel = computed(() => {
  switch (boreholesState.value) {
    case 'ready':
      return `${boreholeCount.value} 孔 · ${boreholeSegmentsCount.value} 段`
    case 'loading':
      return '加载中'
    case 'empty':
      return '暂无数据'
    case 'failed':
      return '加载失败'
    default:
      return '待加载'
  }
})

const boreholeTone = computed(() => {
  switch (boreholesState.value) {
    case 'ready':
      return 'g3-badge--ok'
    case 'failed':
      return 'g3-badge--warn'
    case 'loading':
      return 'g3-badge--muted'
    default:
      return 'g3-badge--muted'
  }
})

const errorTitle = computed(() => {
  switch (errorCode.value) {
    case 'webgl':
      return '无法初始化三维渲染'
    case 'http-404':
      return '地质模型产物尚未就绪'
    case 'network':
      return '地质模型服务不可达'
    case 'parse':
      return '地质模型清单解析失败'
    default:
      return '地质模型加载失败'
  }
})

const errorHint = computed(() => {
  switch (errorCode.value) {
    case 'webgl':
      return '请确认浏览器已启用 WebGL / 硬件加速，或尝试更新显卡驱动后重试。'
    case 'network':
      return '请检查网络连接、代理与跨域配置后重试。'
    default:
      return '请确认图层已发布、manifest / strata GLB 产物完整，并检查网络与跨域配置。'
  }
})

const loadingText = computed(() => {
  if (rows.value.length > 0) {
    return `正在加载地层与贴图（${loadedStrata.value}/${strataCount.value}）…`
  }
  if (manifest.value) return '正在解析配色方案与地层样式…'
  return '正在加载地质模型…'
})

const showNoGeometry = computed(
  () =>
    ready.value &&
    !loading.value &&
    !error.value &&
    hasGeologyLayers.value &&
    loadedStrata.value === 0 &&
    boreholeSegmentsCount.value === 0,
)

const noGeometryText = computed(() =>
  strataCount.value === 0
    ? '清单未包含地层模型数据，暂无可渲染地层。'
    : '地层模型未能加载，请查看告警信息或重试。',
)

function rowStatus(row: StratumRow): string {
  if (row.failed) return 'failed'
  if (!row.loaded) return 'loading'
  if (row.textureState === 'loading') return 'texture-loading'
  if (row.degraded) return 'degraded'
  return row.matched ? 'matched' : 'fallback'
}

function rowStatusLabel(row: StratumRow): string {
  switch (rowStatus(row)) {
    case 'failed':
      return 'GLB 失败'
    case 'loading':
      return '加载中'
    case 'texture-loading':
      return '贴图加载中'
    case 'degraded':
      return '已降级'
    case 'matched':
      return '方案匹配'
    default:
      return '兜底色'
  }
}

function rowStatusTone(row: StratumRow): string {
  switch (rowStatus(row)) {
    case 'failed':
      return 'danger'
    case 'degraded':
    case 'fallback':
      return 'warn'
    case 'loading':
    case 'texture-loading':
      return 'muted'
    default:
      return 'ok'
  }
}

function formatStatRange(stat: GeologyRangeStat, digits = 2): string {
  if (stat.min !== null && stat.max !== null && stat.min !== stat.max) {
    const mean = stat.mean !== null ? `均值 ${formatGeologyMeasure(stat.mean, digits)}` : ''
    return `${formatGeologyMeasure(stat.min, digits)} ~ ${formatGeologyMeasure(stat.max, digits)}${
      mean ? `（${mean}）` : ''
    }`
  }
  return formatGeologyMeasure(stat.mean ?? stat.min ?? stat.max, digits)
}

function cloneStats(stats: GeologyStratumStats): GeologyStratumStats {
  return {
    thickness: { ...stats.thickness },
    topElevation: { ...stats.topElevation },
    bottomElevation: { ...stats.bottomElevation },
    holeCount: stats.holeCount,
    vertexCount: stats.vertexCount,
    triangleCount: stats.triangleCount,
  }
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.min(1, Math.max(0, Math.round(value * 100) / 100))
}

function clampZScale(value: number): number {
  if (!Number.isFinite(value)) return 1
  return Math.min(Z_SCALE_MAX, Math.max(Z_SCALE_MIN, Math.round(value * 10) / 10))
}

/* ---------------- Three.js 运行时（非响应式，避免代理 Three 对象） ---------------- */

interface StratumRuntime {
  order: number
  group: THREE.Group
  material: THREE.MeshStandardMaterial | null
  meshes: THREE.Mesh[]
  styleToken: number
}

interface PointerDownState {
  id: number
  x: number
  y: number
}

interface GeologyDebugPoint {
  x: number
  y: number
  clientX: number
  clientY: number
  canvasX: number
  canvasY: number
  kind: 'stratum' | 'borehole'
  stratumCode: string
  holeId?: string
}

interface GeologyDebugHandle {
  getState: () => GeologyWorkbenchState
  screenPointForStratum: (code: string) => GeologyDebugPoint | null
  screenPointForBorehole: (holeId: string) => GeologyDebugPoint | null
  projectStratum: (code: string) => GeologyDebugPoint | null
  projectBorehole: (holeId: string) => GeologyDebugPoint | null
}

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let controls: OrbitControls | null = null
let hemiLight: THREE.HemisphereLight | null = null
let dirLight: THREE.DirectionalLight | null = null
let ambientLight: THREE.AmbientLight | null = null
let gridHelper: THREE.GridHelper | null = null
let axesHelper: THREE.AxesHelper | null = null
let resizeObserver: ResizeObserver | null = null
let viewportAbort: AbortController | null = null
let pickAbort: AbortController | null = null
let rafId = 0
let lastFrameTime = 0
let sceneReady = false
let mounted = false
let unmounted = false
let loadSeq = 0
let loadAbort: AbortController | null = null
let currentFitBox: THREE.Box3 | null = null
let helpersBox: THREE.Box3 | null = null
let hasFramedGeometry = false
let userMovedCamera = false
let pointerDownState: PointerDownState | null = null

const runtimeByOrder = new Map<number, StratumRuntime>()
let boreholeData: GeologyBoreholesData | null = null
let boreholeRoot: THREE.Group | null = null
const boreholeMaterials = new Map<string, THREE.MeshBasicMaterial>()
const boreholeMeshes = new Map<string, THREE.Mesh[]>()
const warningMap = new Map<string, string>()
const raycaster = new THREE.Raycaster()

function currentPalette(): GeologyThemePalette {
  return isLight.value ? THEME_LIGHT : THEME_DARK
}

function renderNow(): void {
  if (renderer && scene && camera) {
    try {
      renderer.render(scene, camera)
    } catch {
      // 渲染异常不向上抛出；下一帧 / 重试会重新渲染
    }
  }
}

/* ---------------- 告警注册（按 key 去重，避免切换模式反复堆叠） ---------------- */

function setWarning(key: string, message: string): void {
  if (warningMap.get(key) === message) return
  warningMap.set(key, message)
  warnings.value = Array.from(warningMap.values())
}

function clearWarning(key: string): void {
  if (!warningMap.has(key)) return
  warningMap.delete(key)
  warnings.value = Array.from(warningMap.values())
}

function setStratumDegradedWarning(order: number, reason: string): void {
  const row = rows.value[order]
  if (!row) return
  const clean = reason.trim() || '贴图不可用'
  const text = /降级/.test(clean) ? clean : `${clean}，已自动降级为纯色`
  setWarning(`texture:${order}`, `地层「${row.name}」${text}`)
}

function clearStratumDegradedWarning(order: number): void {
  clearWarning(`texture:${order}`)
}

/* ---------------- 尺寸 / 布局 ---------------- */

function measureViewport(): { width: number; height: number } {
  const host = viewportRef.value
  const rect = host?.getBoundingClientRect()
  const rawWidth = rect?.width ?? 0
  const rawHeight = rect?.height ?? 0
  if (rawWidth > 1 && rawHeight > 1) {
    return { width: Math.round(rawWidth), height: Math.round(rawHeight) }
  }
  const fallback = (stageRef.value ?? shellRef.value)?.getBoundingClientRect()
  return {
    width: fallback && fallback.width > 1 ? Math.round(fallback.width) : 640,
    height: fallback && fallback.height > 1 ? Math.round(fallback.height) : 400,
  }
}

function handleResize(): void {
  if (unmounted || !renderer || !camera) return
  const { width, height } = measureViewport()
  if (width < 1 || height < 1) return
  renderer.setSize(width, height, false)
  camera.aspect = width / height
  camera.updateProjectionMatrix()
  renderNow()
}

/* ---------------- 事件绑定 ---------------- */

/**
 * 预览区域内拦截指针 / 滚轮 / 触摸事件，避免冒泡到宿主页面；
 * OrbitControls（r188）的 pointermove / pointerup 挂在 ownerDocument 上，
 * 因此在宿主层拦截前先手动转发给其内部处理器。拾取监听在转发之后注册，
 * 同一元素上的 stopPropagation 不会阻止后续监听器，因此点击拾取仍正常触发。
 */
function bindViewportIsolation(host: HTMLElement, orbit: OrbitControls): void {
  viewportAbort = new AbortController()
  const { signal } = viewportAbort
  const stop = (event: Event) => {
    event.stopPropagation()
  }
  const block = (event: Event) => {
    event.preventDefault()
    event.stopPropagation()
  }
  type OrbitPointerInternals = {
    _onPointerMove?: (event: PointerEvent) => void
    _onPointerUp?: (event: PointerEvent) => void
  }
  const internals = orbit as unknown as OrbitPointerInternals
  const forwardMove =
    typeof internals._onPointerMove === 'function' ? internals._onPointerMove : null
  const forwardUp = typeof internals._onPointerUp === 'function' ? internals._onPointerUp : null

  host.addEventListener('pointerdown', stop, { signal })
  if (forwardMove && forwardUp) {
    host.addEventListener(
      'pointermove',
      (event) => {
        try {
          forwardMove.call(orbit, event as PointerEvent)
        } catch {
          // 内部处理器异常不影响事件隔离
        }
        event.stopPropagation()
      },
      { signal },
    )
    const finishPointer = (event: Event) => {
      try {
        forwardUp.call(orbit, event as PointerEvent)
      } catch {
        // ignore
      }
      event.stopPropagation()
    }
    host.addEventListener('pointerup', finishPointer, { signal })
    host.addEventListener('pointercancel', finishPointer, { signal })
  }
  for (const name of ['click', 'dblclick'] as const) {
    host.addEventListener(name, stop, { signal })
  }
  for (const name of ['touchstart', 'touchmove', 'touchend', 'touchcancel'] as const) {
    host.addEventListener(name, stop, { signal, passive: true })
  }
  host.addEventListener('wheel', stop, { signal, passive: true })
  host.addEventListener('contextmenu', block, { signal })
  host.addEventListener('dragstart', block, { signal })

  pickAbort = new AbortController()
  const pickSignal = pickAbort.signal
  host.addEventListener('pointerdown', onViewportPointerDown, { signal: pickSignal })
  host.addEventListener('pointerup', onViewportPointerUp, { signal: pickSignal })
  host.addEventListener('pointercancel', onViewportPointerCancel, { signal: pickSignal })
}

function onViewportPointerDown(event: PointerEvent): void {
  if (!event.isPrimary || event.button !== 0) {
    pointerDownState = null
    return
  }
  pointerDownState = { id: event.pointerId, x: event.clientX, y: event.clientY }
}

function onViewportPointerUp(event: PointerEvent): void {
  const down = pointerDownState
  if (!down || down.id !== event.pointerId) return
  pointerDownState = null
  const dx = event.clientX - down.x
  const dy = event.clientY - down.y
  if (Math.hypot(dx, dy) > 5) return
  const canvas = renderer?.domElement
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  if (rect.width < 1 || rect.height < 1) return
  if (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  ) {
    return
  }
  const ndc = new THREE.Vector2(
    ((event.clientX - rect.left) / rect.width) * 2 - 1,
    -(((event.clientY - rect.top) / rect.height) * 2 - 1),
  )
  pickAtNdc(ndc)
}

function onViewportPointerCancel(): void {
  pointerDownState = null
}

function handleControlsStart(): void {
  userMovedCamera = true
}

/* ---------------- 场景初始化 / 主题 / 辅助对象 ---------------- */

const onContextLost = (event: Event): void => {
  event.preventDefault()
  if (unmounted) return
  sceneReady = false
  stopLoop()
  loadSeq += 1
  abortActiveLoad()
  loading.value = false
  ready.value = false
  errorCode.value = 'webgl'
  error.value = 'WebGL 渲染上下文已丢失，请点击「重试加载」重新初始化三维视图。'
}

function initScene(): boolean {
  if (sceneReady) return true
  if (unmounted || !viewportRef.value) return false
  const host = viewportRef.value
  const palette = currentPalette()
  try {
    const rendererInstance = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: 'high-performance',
      // 便于自动化测试截图 / 读取 canvas 像素
      preserveDrawingBuffer: true,
    })
    rendererInstance.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    rendererInstance.setClearColor(new THREE.Color(palette.background), 1)
    rendererInstance.toneMapping = THREE.ACESFilmicToneMapping
    rendererInstance.toneMappingExposure = palette.exposure
    rendererInstance.domElement.classList.add('gis-geology-canvas')
    rendererInstance.domElement.dataset.geologyCanvas = 'true'
    rendererInstance.domElement.setAttribute('aria-hidden', 'true')
    host.appendChild(rendererInstance.domElement)
    renderer = rendererInstance

    const { width, height } = measureViewport()
    rendererInstance.setSize(width, height, false)

    const sceneInstance = new THREE.Scene()
    sceneInstance.background = new THREE.Color(palette.background)
    scene = sceneInstance

    camera = new THREE.PerspectiveCamera(45, width / height, 0.05, 5000)
    camera.position.set(90, 70, 110)
    camera.lookAt(0, 0, 0)

    hemiLight = new THREE.HemisphereLight(palette.hemiSky, palette.hemiGround, palette.hemiIntensity)
    hemiLight.position.set(0, 1, 0)
    dirLight = new THREE.DirectionalLight(palette.dirColor, palette.dirIntensity)
    dirLight.position.set(4.5, 7.5, 5.5)
    ambientLight = new THREE.AmbientLight(palette.ambientColor, palette.ambientIntensity)
    sceneInstance.add(hemiLight, dirLight, ambientLight)

    const controlsInstance = new OrbitControls(camera, rendererInstance.domElement)
    controlsInstance.enableDamping = true
    controlsInstance.dampingFactor = 0.08
    controlsInstance.rotateSpeed = 0.9
    controlsInstance.zoomSpeed = 0.9
    controlsInstance.panSpeed = 0.85
    controlsInstance.screenSpacePanning = true
    controlsInstance.enableRotate = true
    controlsInstance.enableZoom = true
    controlsInstance.enablePan = true
    controlsInstance.autoRotate = autoRotate.value
    controlsInstance.autoRotateSpeed = 1.4
    controlsInstance.minDistance = 0.05
    controlsInstance.maxDistance = 5000
    controlsInstance.target.set(0, 0, 0)
    controlsInstance.update()
    controls = controlsInstance
    controlsInstance.addEventListener('start', handleControlsStart)

    rendererInstance.domElement.addEventListener('webglcontextlost', onContextLost)
    bindViewportIsolation(host, controlsInstance)

    try {
      resizeObserver = new ResizeObserver(() => handleResize())
      resizeObserver.observe(host)
    } catch {
      resizeObserver = null
    }
    window.addEventListener('resize', handleResize)

    sceneReady = true
    error.value = ''
    errorCode.value = ''
    applyTheme()
    startLoop()
    return true
  } catch {
    teardownScene()
    errorCode.value = 'webgl'
    error.value = WEBGL_ERROR_MESSAGE
    ready.value = false
    loading.value = false
    return false
  }
}

function teardownScene(): void {
  stopLoop()
  disposeRuntime()
  clearHelpers()
  helpersBox = null
  currentFitBox = null
  pointerDownState = null
  if (controls) {
    try {
      controls.removeEventListener('start', handleControlsStart)
    } catch {
      // ignore
    }
    try {
      controls.dispose()
    } catch {
      // ignore
    }
    controls = null
  }
  if (viewportAbort) {
    try {
      viewportAbort.abort()
    } catch {
      // ignore
    }
    viewportAbort = null
  }
  if (pickAbort) {
    try {
      pickAbort.abort()
    } catch {
      // ignore
    }
    pickAbort = null
  }
  if (resizeObserver) {
    try {
      resizeObserver.disconnect()
    } catch {
      // ignore
    }
    resizeObserver = null
  }
  window.removeEventListener('resize', handleResize)
  if (renderer) {
    const canvas = renderer.domElement
    canvas.removeEventListener('webglcontextlost', onContextLost)
    try {
      renderer.dispose()
    } catch {
      // ignore
    }
    try {
      renderer.forceContextLoss()
    } catch {
      // ignore
    }
    try {
      canvas.remove()
    } catch {
      // ignore
    }
    renderer = null
  }
  scene = null
  camera = null
  hemiLight = null
  dirLight = null
  ambientLight = null
  sceneReady = false
}

function clearHelpers(): void {
  if (gridHelper) {
    try {
      gridHelper.removeFromParent()
    } catch {
      // ignore
    }
    disposeObject3D(gridHelper)
    gridHelper = null
  }
  if (axesHelper) {
    try {
      axesHelper.removeFromParent()
    } catch {
      // ignore
    }
    disposeObject3D(axesHelper)
    axesHelper = null
  }
}

function buildHelpers(box: THREE.Box3): void {
  if (!scene || box.isEmpty()) return
  clearHelpers()
  const palette = currentPalette()
  const size = box.getSize(new THREE.Vector3())
  const center = box.getCenter(new THREE.Vector3())
  const extent = Math.max(size.x, size.z, 0.001)
  helpersBox = box.clone()

  const grid = new THREE.GridHelper(
    niceGridSize(extent * 1.7),
    GRID_DIVISIONS,
    new THREE.Color(palette.gridCenter),
    new THREE.Color(palette.grid),
  )
  grid.name = 'GeologyGridHelper'
  grid.position.set(center.x, box.min.y - extent * 0.002, center.z)
  grid.visible = showGrid.value
  const gridMaterial = grid.material as THREE.LineBasicMaterial
  gridMaterial.transparent = true
  gridMaterial.opacity = isLight.value ? 0.8 : 0.62
  gridMaterial.depthWrite = false
  gridMaterial.toneMapped = false
  scene.add(grid)
  gridHelper = grid

  const axes = new THREE.AxesHelper(Math.max(extent * 0.26, 0.2))
  axes.name = 'GeologyAxesHelper'
  axes.setColors(palette.axisX, palette.axisY, palette.axisZ)
  axes.position.set(box.min.x - extent * 0.08, box.min.y, box.max.z + extent * 0.08)
  axes.visible = showAxes.value
  axes.renderOrder = 5
  const axesMaterial = axes.material as THREE.LineBasicMaterial
  axesMaterial.toneMapped = false
  axesMaterial.depthTest = false
  axesMaterial.transparent = true
  axesMaterial.opacity = isLight.value ? 0.95 : 1
  scene.add(axes)
  axesHelper = axes
}

function applyTheme(): void {
  const palette = currentPalette()
  if (renderer) {
    renderer.setClearColor(new THREE.Color(palette.background), 1)
    renderer.toneMappingExposure = palette.exposure
  }
  if (scene) scene.background = new THREE.Color(palette.background)
  if (hemiLight) {
    hemiLight.color.set(palette.hemiSky)
    hemiLight.groundColor.set(palette.hemiGround)
    hemiLight.intensity = palette.hemiIntensity
  }
  if (dirLight) {
    dirLight.color.set(palette.dirColor)
    dirLight.intensity = palette.dirIntensity
  }
  if (ambientLight) {
    ambientLight.color.set(palette.ambientColor)
    ambientLight.intensity = palette.ambientIntensity
  }
  if (scene && helpersBox && !helpersBox.isEmpty()) buildHelpers(helpersBox)
  renderNow()
}

/* ---------------- 渲染循环 ---------------- */

function frame(now: number): void {
  if (unmounted) return
  rafId = requestAnimationFrame(frame)
  if (!renderer || !scene || !camera) return
  const rawDelta = (now - lastFrameTime) / 1000
  lastFrameTime = now
  const delta = Math.min(Math.max(Number.isFinite(rawDelta) ? rawDelta : 0, 0), 0.1)
  if (controls) controls.update(delta)
  try {
    renderer.render(scene, camera)
  } catch {
    // 忽略瞬时渲染异常
  }
}

function startLoop(): void {
  if (rafId) return
  lastFrameTime = performance.now()
  rafId = requestAnimationFrame(frame)
}

function stopLoop(): void {
  if (rafId) {
    cancelAnimationFrame(rafId)
    rafId = 0
  }
}

/* ---------------- 相机适配 / 辅助对象尺寸 ---------------- */

function manifestFitBox(data: GeologyManifest | null): THREE.Box3 | null {
  const bounds = geologyManifestBounds(data)
  if (!bounds) return null
  const box = new THREE.Box3(
    new THREE.Vector3(bounds.min[0], bounds.min[1], bounds.min[2]),
    new THREE.Vector3(bounds.max[0], bounds.max[1], bounds.max[2]),
  )
  return box.isEmpty() ? null : box
}

function computeGeometryBox(): THREE.Box3 | null {
  if (!scene) return null
  scene.updateMatrixWorld(true)
  const box = new THREE.Box3()
  let has = false
  const merge = (object: THREE.Object3D) => {
    const target = new THREE.Box3().setFromObject(object)
    if (target.isEmpty()) return
    if (has) box.union(target)
    else {
      box.copy(target)
      has = true
    }
  }
  for (const runtime of runtimeByOrder.values()) {
    if (runtime.meshes.length > 0 && runtime.group.visible) merge(runtime.group)
  }
  if (boreholeRoot && boreholesVisible.value && boreholeRoot.visible) merge(boreholeRoot)
  return has ? box : null
}

const panelCollapsed = ref(false)
type GeologyCameraPreset = 'iso' | 'front' | 'top' | 'side'
const GEOLOGY_CAMERA_PRESETS: Record<GeologyCameraPreset, THREE.Vector3> = {
  iso: CAMERA_DIRECTION.clone(),
  front: new THREE.Vector3(0, 0, 1),
  top: new THREE.Vector3(0, 1, 0.001).normalize(),
  side: new THREE.Vector3(1, 0, 0),
}

function frameCamera(box: THREE.Box3, direction: THREE.Vector3 = GEOLOGY_CAMERA_PRESETS.iso): void {
  if (!camera || !controls || box.isEmpty()) return
  const center = box.getCenter(new THREE.Vector3())
  const size = box.getSize(new THREE.Vector3())
  const radius = Math.max(size.length() / 2, 0.5)
  const dampingWasEnabled = controls.enableDamping
  controls.enableDamping = false
  controls.update()
  controls.enableDamping = dampingWasEnabled

  const fit = computeCameraFit(radius, camera.aspect > 0 ? camera.aspect : 1, camera.fov, 1.35)
  camera.position.copy(center).addScaledVector(direction, fit.distance)
  camera.near = fit.near
  camera.far = fit.far
  camera.updateProjectionMatrix()
  controls.target.copy(center)
  controls.minDistance = fit.minDistance
  controls.maxDistance = fit.maxDistance
  controls.update()
  renderNow()
}

function resetView(): void {
  if (!camera || !controls) return
  if (autoRotate.value) toggleAutoRotate()
  userMovedCamera = false
  const box = computeGeometryBox() ?? manifestFitBox(manifest.value)
  if (box && !box.isEmpty()) {
    currentFitBox = box.clone()
    frameCamera(box, GEOLOGY_CAMERA_PRESETS.iso)
    return
  }
  controls.enableDamping = false
  controls.update()
  controls.enableDamping = true
  camera.position.set(90, 70, 110)
  camera.near = 0.05
  camera.far = 5000
  camera.updateProjectionMatrix()
  controls.target.set(0, 0, 0)
  controls.update()
  renderNow()
}

function setCameraPreset(preset: GeologyCameraPreset): void {
  if (!camera || !controls) return
  if (autoRotate.value) toggleAutoRotate()
  userMovedCamera = false
  const box = computeGeometryBox() ?? manifestFitBox(manifest.value)
  if (!box || box.isEmpty()) return
  currentFitBox = box.clone()
  frameCamera(box, GEOLOGY_CAMERA_PRESETS[preset])
}

function finalizeGeometryView(): void {
  const box = computeGeometryBox() ?? manifestFitBox(manifest.value)
  if (box && !box.isEmpty()) {
    currentFitBox = box.clone()
    helpersBox = box.clone()
    buildHelpers(box)
    if (!userMovedCamera) frameCamera(box)
  } else {
    currentFitBox = null
    helpersBox = null
    clearHelpers()
  }
  renderNow()
}

/* ---------------- 地层 / 钻孔变换 ---------------- */

function resolveVerticalSpan(): number {
  const range = manifest.value?.elevationRange
  if (range && range[1] - range[0] > 0) return range[1] - range[0]
  const bounds = geologyManifestBounds(manifest.value)
  if (bounds && bounds.max[1] - bounds.min[1] > 0) return bounds.max[1] - bounds.min[1]
  const box = computeGeometryBox()
  if (box) {
    const size = box.getSize(new THREE.Vector3())
    if (size.y > 0) return size.y
  }
  return 0
}

function resolveHorizontalSpan(): number {
  const bounds = geologyManifestBounds(manifest.value)
  if (bounds) {
    const spanX = bounds.max[0] - bounds.min[0]
    const spanZ = bounds.max[2] - bounds.min[2]
    const maxSpan = Math.max(spanX, spanZ)
    if (maxSpan > 0) return maxSpan
  }
  const box = computeGeometryBox()
  if (box) {
    const size = box.getSize(new THREE.Vector3())
    const maxSpan = Math.max(size.x, size.z)
    if (maxSpan > 0) return maxSpan
  }
  return 0
}

function explodeGap(): number {
  const verticalSpan = resolveVerticalSpan()
  const horizontalSpan = resolveHorizontalSpan()
  return Math.max(5, verticalSpan * zScale.value * 0.65, horizontalSpan * 0.08)
}

const peelGapMeters = computed(() => explodeGap() * explode.value)

const peelGapLabel = computed(() => {
  const gap = peelGapMeters.value
  if (gap <= 0) return '0 m'
  return gap < 10 ? `${gap.toFixed(1)} m` : `${Math.round(gap)} m`
})

const canPeelTop = computed(() => rows.value.filter((row) => row.visible).length > 1)
const canRestoreLayer = computed(() => rows.value.some((row) => !row.visible))

function isStratumSolo(order: number): boolean {
  const row = rows.value[order]
  if (!row || !row.visible || rows.value.length <= 1) return false
  return rows.value.every((item) => item.order === order || !item.visible)
}

function setStratumVisibility(order: number, visible: boolean): void {
  const row = rows.value[order]
  if (!row) return
  row.visible = visible
  const runtime = runtimeByOrder.get(order)
  if (runtime) runtime.group.visible = visible
  applyBoreholeRow(order)
  if (!visible) clearPickForRow(order)
}

function peelTopStratum(): void {
  const target = rows.value.find((row) => row.visible)
  if (!target || !canPeelTop.value) return
  setStratumVisibility(target.order, false)
  renderNow()
}

function restoreNextStratum(): void {
  const hidden = rows.value.filter((row) => !row.visible)
  const target = hidden[hidden.length - 1]
  if (!target) return
  setStratumVisibility(target.order, true)
  renderNow()
}

function resetAllPeeling(): void {
  for (const row of rows.value) {
    setStratumVisibility(row.order, true)
  }
  explode.value = 0
  applyStratumTransforms()
}

function toggleStratumSolo(order: number): void {
  if (rows.value.length <= 1) return
  const solo = isStratumSolo(order)
  for (const row of rows.value) {
    setStratumVisibility(row.order, solo ? true : row.order === order)
  }
  renderNow()
}

function applyStratumTransforms(): void {
  const count = rows.value.length
  const midIndex = (count - 1) / 2
  const gap = explodeGap()
  for (const row of rows.value) {
    const runtime = runtimeByOrder.get(row.order)
    if (!runtime) continue
    runtime.group.position.y = (midIndex - row.order) * gap * explode.value
    runtime.group.scale.y = zScale.value
  }
  if (boreholeRoot) boreholeRoot.scale.y = zScale.value
  renderNow()
}

/* ---------------- 材质 / 贴图 / 告警 ---------------- */

function resolveRowStyle(row: StratumRow): GeologyResolvedStratumStyle {
  const ctx = context.value
  return resolveGeologyStratumStyle(
    row.stratum,
    ctx?.rules ?? BUILTIN_FALLBACK_RULES,
    ctx?.texturesById ?? EMPTY_TEXTURES,
    mode.value,
    ctx?.style.layerOverrides ?? EMPTY_OVERRIDES,
    row.order,
  )
}

function applyResolutionToRow(row: StratumRow, resolved: GeologyResolvedStratumStyle): void {
  row.color = resolved.color
  row.requestedFillMode = resolved.fillMode
  row.fillMode = resolved.degraded ? 'solid' : resolved.fillMode
  row.textureId = resolved.textureId
  row.matched = resolved.matched
  row.uvScale = resolved.uvScale
  row.roughness = resolved.roughness
  row.rule = resolved.rule ? markRaw(resolved.rule) : null
  row.override = resolved.override ? markRaw(resolved.override) : null
  row.ruleSummary = describeGeologyRuleMatch(row.stratum, resolved.rule, resolved.override)
}

function isRowCurrent(
  order: number,
  row: StratumRow,
  runtime: StratumRuntime,
  token: number,
): boolean {
  return (
    !unmounted &&
    rows.value[order] === row &&
    runtimeByOrder.get(order) === runtime &&
    runtime.styleToken === token
  )
}

function detachMaterialMap(material: THREE.MeshStandardMaterial): void {
  if (material.map) {
    const previous = material.map
    material.map = null
    try {
      previous.dispose()
    } catch {
      // ignore
    }
  }
}

function loadThreeTexture(dataUrl: string): Promise<THREE.Texture> {
  return new Promise((resolve, reject) => {
    const loader = new THREE.TextureLoader()
    loader.load(
      dataUrl,
      (texture) => resolve(texture),
      undefined,
      () => reject(new Error('贴图纹理创建失败')),
    )
  })
}

function configureTexture(texture: THREE.Texture, uvScale: number): void {
  texture.colorSpace = THREE.SRGBColorSpace
  texture.wrapS = THREE.RepeatWrapping
  texture.wrapT = THREE.RepeatWrapping
  const repeat = Math.max(0.001, Number.isFinite(uvScale) ? uvScale : 1)
  texture.repeat.set(repeat, repeat)
  texture.offset.set(0, 0)
  try {
    texture.anisotropy = Math.min(8, renderer?.capabilities.getMaxAnisotropy() ?? 4)
  } catch {
    // ignore
  }
  texture.needsUpdate = true
}

/**
 * 按当前 mode / 规则 / 覆盖项刷新单层样式与材质：
 * - 纯色：移除 map，使用 resolved.color；
 * - 贴图 / 底色+花纹：使用 prepareGeologyTextureUrl 的合成结果（白色底 × map）；
 * - 失败：自动降级纯色并记录 warning，不清空 GLB。
 */
async function refreshStratum(order: number): Promise<void> {
  const row = rows.value[order]
  if (!row) return
  const resolved = resolveRowStyle(row)
  applyResolutionToRow(row, resolved)
  const runtime = runtimeByOrder.get(order)
  const token = runtime ? ++runtime.styleToken : 0
  const material = runtime?.material ?? null

  const applySolid = (): void => {
    if (!material) return
    detachMaterialMap(material)
    material.color.set(resolved.color)
    material.roughness = resolved.roughness
    material.metalness = 0
    material.needsUpdate = true
  }

  if (resolved.fillMode === 'solid' || resolved.degraded || !resolved.texture) {
    applySolid()
    row.fillMode = 'solid'
    row.textureState = 'none'
    row.degraded = resolved.degraded
    row.degradedReason = resolved.degradedReason
    if (resolved.degraded) setStratumDegradedWarning(order, resolved.degradedReason)
    else clearStratumDegradedWarning(order)
    return
  }

  if (!runtime || !material) {
    // 几何体尚未到达：先记录配置层降级状态，GLB 到达后会再次刷新
    row.fillMode = 'solid'
    row.textureState = resolved.degraded ? 'none' : 'idle'
    row.degraded = resolved.degraded
    row.degradedReason = resolved.degradedReason
    if (resolved.degraded) setStratumDegradedWarning(order, resolved.degradedReason)
    else clearStratumDegradedWarning(order)
    return
  }

  // 贴图准备中：先以方案底色显示，移除旧 map，避免闪回旧贴图
  applySolid()
  row.fillMode = resolved.fillMode
  row.degraded = false
  row.degradedReason = ''
  row.textureState = 'loading'
  clearStratumDegradedWarning(order)
  renderNow()

  try {
    // 不向共享缓存传入本次加载的 AbortSignal：避免旧请求被中止后污染新加载的缓存任务；
    // 结果返回后通过 row / runtime / styleToken 校验是否仍为当前请求。
    let preparedUrl: string
    try {
      preparedUrl = await prepareGeologyTextureUrl(
        resolved.texture,
        resolved.fillMode,
        resolved.color,
      )
    } catch (caught) {
      // 共享缓存里的旧任务可能被其它工作台（如 Cesium）的 AbortSignal 中止；
      // 若当前请求仍然有效，重新发起一次（失败任务不会留在缓存中）。
      if (!isAbortError(caught) || !isRowCurrent(order, row, runtime, token)) throw caught
      preparedUrl = await prepareGeologyTextureUrl(
        resolved.texture,
        resolved.fillMode,
        resolved.color,
      )
    }
    if (!isRowCurrent(order, row, runtime, token)) return
    const texture = await loadThreeTexture(preparedUrl)
    if (!isRowCurrent(order, row, runtime, token)) {
      texture.dispose()
      return
    }
    configureTexture(texture, resolved.uvScale)
    const previous = material.map
    material.map = texture
    material.color.set('#ffffff')
    material.roughness = resolved.roughness
    material.metalness = 0
    material.needsUpdate = true
    if (previous && previous !== texture) {
      try {
        previous.dispose()
      } catch {
        // ignore
      }
    }
    row.fillMode = resolved.fillMode
    row.textureState = 'ready'
    row.degraded = false
    row.degradedReason = ''
    clearStratumDegradedWarning(order)
    renderNow()
  } catch (caught) {
    if (!isRowCurrent(order, row, runtime, token)) return
    const reason = `贴图加载失败，已降级为纯色（${errorText(caught)}）`
    detachMaterialMap(material)
    material.color.set(resolved.color)
    material.roughness = resolved.roughness
    material.metalness = 0
    material.needsUpdate = true
    row.fillMode = 'solid'
    row.textureState = 'failed'
    row.degraded = true
    row.degradedReason = reason
    setStratumDegradedWarning(order, reason)
    renderNow()
  }
}

async function refreshAllStrata(): Promise<void> {
  const tasks = rows.value.map((row) => refreshStratum(row.order))
  await Promise.allSettled(tasks)
  renderNow()
}

function applyRowMaterialOpacity(order: number): void {
  const row = rows.value[order]
  const runtime = runtimeByOrder.get(order)
  if (!row || !runtime) return
  runtime.group.visible = row.visible
  const material = runtime.material
  if (!material) return
  const transparent = row.opacity < 1
  const depthWrite = row.opacity >= 0.99
  if (material.transparent !== transparent || material.depthWrite !== depthWrite) {
    material.transparent = transparent
    material.depthWrite = depthWrite
    material.needsUpdate = true
  }
  material.opacity = row.opacity
}

/* ---------------- 钻孔柱 ---------------- */

function resolveUnmatchedBoreholeStyle(layer: GeologyBoreholeStratum): GeologyResolvedStratumStyle {
  const ctx = context.value
  const fallbackIndex = Math.max(0, Math.round(layer.layerSeq) - 1)
  return resolveGeologyStratumStyle(
    {
      stratumCode: layer.stratumCode,
      stratumName: layer.stratumName,
      lithologyCode: layer.lithologyCode,
      index: fallbackIndex,
    },
    ctx?.rules ?? BUILTIN_FALLBACK_RULES,
    ctx?.texturesById ?? EMPTY_TEXTURES,
    mode.value,
    ctx?.style.layerOverrides ?? EMPTY_OVERRIDES,
    fallbackIndex,
  )
}

function boreholeStratumColor(layer: GeologyBoreholeStratum): string {
  const order = findRowOrderByStratumCode(rows.value, layer.stratumCode)
  if (order >= 0) return rows.value[order]?.color || '#94A3B8'
  return resolveUnmatchedBoreholeStyle(layer).color || '#94A3B8'
}

function applyBoreholeRow(order: number): void {
  const row = rows.value[order]
  if (!row) return
  const key = `row:${order}`
  const material = boreholeMaterials.get(key)
  if (material) {
    material.color.set(row.color)
    material.opacity = row.opacity
    material.needsUpdate = true
  }
  const meshes = boreholeMeshes.get(key)
  if (meshes) {
    for (const mesh of meshes) mesh.visible = row.visible
  }
  if (boreholeRoot) boreholeRoot.visible = boreholesVisible.value
  renderNow()
}

function resolveHorizontalExtent(): number {
  const bounds = geologyManifestBounds(manifest.value)
  if (bounds) {
    const extent = Math.max(bounds.max[0] - bounds.min[0], bounds.max[2] - bounds.min[2])
    if (extent > 0) return extent
  }
  const box = computeGeometryBox()
  if (box) {
    const size = box.getSize(new THREE.Vector3())
    return Math.max(size.x, size.z)
  }
  return 0
}

function buildBoreholes(segments: GeologyBoreholeSegment[]): void {
  const data = boreholeData
  if (!scene || !data || segments.length === 0) return

  const root = new THREE.Group()
  root.name = 'GeologyBoreholes'
  root.visible = boreholesVisible.value
  scene.add(root)
  boreholeRoot = root

  const radius = geologyBoreholeRadius(resolveHorizontalExtent())
  const geometry = new THREE.CylinderGeometry(radius, radius, 1, 12, 1, false)
  geometry.name = 'GeologyBoreholeCylinder'

  for (const segment of segments) {
    const hole = data.boreholes[segment.holeIndex]
    const layer = hole?.strata[segment.layerIndex]
    if (!hole || !layer) continue
    const rowOrder = findRowOrderByStratumCode(rows.value, layer.stratumCode)
    const row = rowOrder >= 0 ? rows.value[rowOrder] : null

    let color: string
    let visible: boolean
    let opacity: number
    if (row) {
      color = row.color
      visible = row.visible
      opacity = row.opacity
    } else {
      const resolved = resolveUnmatchedBoreholeStyle(layer)
      color = resolved.color
      visible = resolved.visible
      opacity = resolved.opacity
    }
    if (!color) color = '#94A3B8'

    const key = row ? `row:${rowOrder}` : `code:${layer.stratumCode}`
    let material = boreholeMaterials.get(key)
    if (!material) {
      material = new THREE.MeshBasicMaterial({
        color: new THREE.Color(color),
        transparent: true,
        opacity: clamp01(opacity),
        depthTest: false,
        depthWrite: false,
        toneMapped: false,
      })
      material.name = `GeologyBorehole_${row ? row.code : layer.stratumCode}`
      boreholeMaterials.set(key, material)
      boreholeMeshes.set(key, [])
    }

    const mesh = new THREE.Mesh(geometry, material)
    mesh.name = `GeologyBorehole_${hole.holeId}_${layer.layerSeq}`
    mesh.position.set(hole.local.x, segment.centerY, hole.local.z)
    mesh.scale.set(1, segment.length, 1)
    mesh.renderOrder = BOREHOLE_RENDER_ORDER_BASE + Math.max(1, layer.layerSeq)
    mesh.visible = visible
    mesh.userData.geologyPick = {
      kind: 'borehole',
      holeIndex: segment.holeIndex,
      layerIndex: segment.layerIndex,
    }
    mesh.userData.geologyBoreholeKey = key
    root.add(mesh)
    boreholeMeshes.get(key)?.push(mesh)
  }

  root.scale.y = zScale.value
  renderNow()
}

/* ---------------- 拾取 ---------------- */

function collectBoreholePickMeshes(): THREE.Mesh[] {
  const targets: THREE.Mesh[] = []
  if (!boreholesVisible.value || !boreholeRoot || !boreholeRoot.visible) return targets
  for (const child of boreholeRoot.children) {
    const mesh = child as THREE.Mesh
    if (!mesh.isMesh || !mesh.visible) continue
    const material = mesh.material as THREE.MeshBasicMaterial | undefined
    if ((material?.opacity ?? 0) <= 0.01) continue
    targets.push(mesh)
  }
  return targets
}

function collectStratumPickMeshes(): THREE.Mesh[] {
  const targets: THREE.Mesh[] = []
  for (const row of rows.value) {
    const runtime = runtimeByOrder.get(row.order)
    if (!runtime || !row.loaded || row.failed) continue
    if (!row.visible || row.opacity <= 0.01) continue
    if (!runtime.group.visible || runtime.meshes.length === 0) continue
    for (const mesh of runtime.meshes) targets.push(mesh)
  }
  return targets
}

function buildStratumPick(row: StratumRow): GeologyStratumPickInfo {
  return {
    kind: 'stratum',
    rowIndex: row.order,
    index: row.index,
    stratumCode: row.code,
    stratumName: row.name,
    lithologyCode: row.lithologyCode,
    color: row.color,
    fillMode: row.fillMode,
    fillModeLabel: geologyFillModeLabel(row.fillMode),
    matched: row.matched,
    degraded: row.degraded,
    degradedReason: row.degradedReason,
    ruleSummary: row.ruleSummary,
    averageThickness: row.stats.thickness.mean,
    topElevation: row.stats.topElevation.mean,
    bottomElevation: row.stats.bottomElevation.mean,
    stats: cloneStats(row.stats),
  }
}

function buildHoleStratumBrief(layer: GeologyBoreholeStratum): GeologyHoleStratumBrief {
  const thickness =
    layer.thickness > 0 ? layer.thickness : Math.max(0, layer.bottomDepth - layer.topDepth)
  return {
    layerSeq: layer.layerSeq,
    stratumCode: layer.stratumCode,
    stratumName: layer.stratumName,
    lithologyCode: layer.lithologyCode,
    topDepth: layer.topDepth,
    bottomDepth: layer.bottomDepth,
    thickness,
    topElevation: layer.topElevation,
    bottomElevation: layer.bottomElevation,
    description: layer.description,
    geologicAge: layer.geologicAge,
    genesis: layer.genesis,
    color: boreholeStratumColor(layer),
  }
}

function buildBoreholePick(
  data: GeologyBoreholesData,
  holeIndex: number,
  layerIndex: number,
): GeologyBoreholePickInfo | null {
  const hole = data.boreholes[holeIndex]
  const layer = hole?.strata[layerIndex]
  if (!hole || !layer) return null
  const rowOrder = findRowOrderByStratumCode(rows.value, layer.stratumCode)
  const thickness =
    layer.thickness > 0 ? layer.thickness : Math.max(0, layer.bottomDepth - layer.topDepth)
  const strata: GeologyHoleStratumBrief[] = hole.strata.map((item) =>
    buildHoleStratumBrief(item),
  )
  return {
    kind: 'borehole',
    rowIndex: rowOrder >= 0 ? rowOrder : null,
    holeIndex,
    layerIndex,
    holeId: hole.holeId,
    holeName: hole.holeName || hole.holeId,
    holeType: hole.holeType,
    elevation: hole.elevation,
    totalDepth: hole.totalDepth,
    lng: hole.lng,
    lat: hole.lat,
    layerSeq: layer.layerSeq,
    stratumCode: layer.stratumCode,
    stratumName: layer.stratumName,
    lithologyCode: layer.lithologyCode,
    topDepth: layer.topDepth,
    bottomDepth: layer.bottomDepth,
    thickness,
    topElevation: layer.topElevation,
    bottomElevation: layer.bottomElevation,
    description: layer.description,
    geologicAge: layer.geologicAge,
    genesis: layer.genesis,
    color: boreholeStratumColor(layer),
    strata,
  }
}

/** 射线拾取：先钻孔柱，再地层；返回 plain 数据，不修改当前 pick。 */
function resolvePickAtNdc(ndc: THREE.Vector2): GeologyPickInfo | null {
  if (!scene || !camera) return null
  raycaster.setFromCamera(ndc, camera)

  const boreholeTargets = collectBoreholePickMeshes()
  if (boreholeTargets.length > 0 && boreholeData) {
    const hits = raycaster.intersectObjects(boreholeTargets, false)
    for (const hit of hits) {
      const meta = hit.object.userData?.geologyPick as
        | { kind?: string; holeIndex?: number; layerIndex?: number }
        | undefined
      if (
        meta &&
        meta.kind === 'borehole' &&
        typeof meta.holeIndex === 'number' &&
        typeof meta.layerIndex === 'number'
      ) {
        const info = buildBoreholePick(boreholeData, meta.holeIndex, meta.layerIndex)
        if (info) return info
      }
    }
  }

  const stratumTargets = collectStratumPickMeshes()
  if (stratumTargets.length > 0) {
    const hits = raycaster.intersectObjects(stratumTargets, false)
    for (const hit of hits) {
      const order = hit.object.userData?.geologyStratumOrder
      if (typeof order === 'number') {
        const row = rows.value[order]
        if (row && row.loaded) return buildStratumPick(row)
      }
    }
  }
  return null
}

function pickAtNdc(ndc: THREE.Vector2): void {
  if (!scene || !camera) return
  scene.updateMatrixWorld(true)
  pick.value = resolvePickAtNdc(ndc)
}

function closePick(): void {
  pick.value = null
}

function clearPickForRow(order: number): void {
  if (pick.value && pick.value.rowIndex === order) pick.value = null
}

/* ---------------- 调试 / 自动化辅助：屏幕拾取坐标 ---------------- */

function debugPointAtWorld(
  world: THREE.Vector3,
  predicate: (info: GeologyPickInfo) => boolean,
): GeologyDebugPoint | null {
  if (!camera || !renderer) return null
  const projected = world.clone().project(camera)
  if (
    !Number.isFinite(projected.x) ||
    !Number.isFinite(projected.y) ||
    projected.z < -1 ||
    projected.z > 1
  ) {
    return null
  }
  if (projected.x < -0.999 || projected.x > 0.999 || projected.y < -0.999 || projected.y > 0.999) {
    return null
  }
  const ndc = new THREE.Vector2(projected.x, projected.y)
  const info = resolvePickAtNdc(ndc)
  if (!info || !predicate(info)) return null
  const rect = renderer.domElement.getBoundingClientRect()
  if (rect.width < 1 || rect.height < 1) return null
  const clientX = rect.left + ((projected.x + 1) / 2) * rect.width
  const clientY = rect.top + ((1 - projected.y) / 2) * rect.height
  const topElement = document.elementFromPoint(clientX, clientY)
  if (topElement !== renderer.domElement && topElement !== viewportRef.value) return null
  return {
    x: clientX,
    y: clientY,
    clientX,
    clientY,
    canvasX: clientX - rect.left,
    canvasY: clientY - rect.top,
    kind: info.kind,
    stratumCode: info.stratumCode,
    holeId: info.kind === 'borehole' ? info.holeId : undefined,
  }
}

function screenPointForStratum(code: string): GeologyDebugPoint | null {
  if (!scene || !camera || !renderer) return null
  const row = rows.value.find((item) => item.code === code)
  if (!row) return null
  const runtime = runtimeByOrder.get(row.order)
  if (!runtime || runtime.meshes.length === 0) return null
  scene.updateMatrixWorld(true)
  for (const mesh of runtime.meshes) {
    const geometry = mesh.geometry
    const position = geometry?.getAttribute('position')
    if (!geometry || !position) continue
    const indexAttr = geometry.getIndex()
    const triangleCount = Math.floor(
      (indexAttr ? indexAttr.count : position.count) / 3,
    )
    if (triangleCount <= 0) continue
    const stride = Math.max(1, Math.ceil(triangleCount / 2500))
    for (let tri = 0; tri < triangleCount; tri += stride) {
      const i0 = indexAttr ? indexAttr.getX(tri * 3) : tri * 3
      const i1 = indexAttr ? indexAttr.getX(tri * 3 + 1) : tri * 3 + 1
      const i2 = indexAttr ? indexAttr.getX(tri * 3 + 2) : tri * 3 + 2
      const world = new THREE.Vector3(
        (position.getX(i0) + position.getX(i1) + position.getX(i2)) / 3,
        (position.getY(i0) + position.getY(i1) + position.getY(i2)) / 3,
        (position.getZ(i0) + position.getZ(i1) + position.getZ(i2)) / 3,
      )
      mesh.localToWorld(world)
      const point = debugPointAtWorld(
        world,
        (info) => info.kind === 'stratum' && info.rowIndex === row.order,
      )
      if (point) return point
    }
  }
  return null
}

function screenPointForBorehole(holeId: string): GeologyDebugPoint | null {
  if (!scene || !camera || !renderer || !boreholeRoot || !boreholeData) return null
  if (!boreholesVisible.value) return null
  const targetIndex = boreholeData.boreholes.findIndex((hole) => hole.holeId === holeId)
  if (targetIndex < 0) return null
  scene.updateMatrixWorld(true)
  const candidates: THREE.Vector3[] = []
  for (const child of boreholeRoot.children) {
    const mesh = child as THREE.Mesh
    const meta = mesh.userData?.geologyPick as { holeIndex?: number } | undefined
    if (!mesh.isMesh || !mesh.visible || !meta || meta.holeIndex !== targetIndex) continue
    const params = (mesh.geometry as THREE.CylinderGeometry | undefined)?.parameters
    const radius = params?.radiusTop ?? 0.5
    const axisYs = [0, -0.32, 0.32, -0.16, 0.16]
    for (const y of axisYs) {
      candidates.push(mesh.localToWorld(new THREE.Vector3(0, y, 0)))
    }
    for (const y of [0, -0.2, 0.2]) {
      for (const [x, z] of [
        [radius * 0.7, 0],
        [-radius * 0.7, 0],
        [0, radius * 0.7],
        [0, -radius * 0.7],
      ] as const) {
        candidates.push(mesh.localToWorld(new THREE.Vector3(x, y, z)))
      }
    }
  }
  for (const point of candidates) {
    const hit = debugPointAtWorld(
      point,
      (info) => info.kind === 'borehole' && info.holeId === holeId,
    )
    if (hit) return hit
  }
  return null
}

const debugHandle: GeologyDebugHandle = {
  getState,
  screenPointForStratum,
  screenPointForBorehole,
  projectStratum: screenPointForStratum,
  projectBorehole: screenPointForBorehole,
}

function installDebugHandle(): void {
  if (typeof window === 'undefined') return
  ;(window as unknown as Record<string, unknown>).__gisGeologyThreeDebug = debugHandle
}

function uninstallDebugHandle(): void {
  if (typeof window === 'undefined') return
  const host = window as unknown as Record<string, unknown>
  if (host.__gisGeologyThreeDebug === debugHandle) delete host.__gisGeologyThreeDebug
}

/* ---------------- 资源释放 ---------------- */

function disposeOriginalMaterials(materials: Set<THREE.Material>): void {
  for (const material of materials) {
    try {
      const record = material as unknown as Record<string, unknown>
      const textures = new Set<THREE.Texture>()
      const collect = (value: unknown) => {
        if (value && typeof value === 'object' && (value as THREE.Texture).isTexture) {
          textures.add(value as THREE.Texture)
        }
      }
      for (const value of Object.values(record)) {
        if (!value || typeof value !== 'object') continue
        if ((value as THREE.Texture).isTexture) {
          collect(value)
        } else if (value === record.uniforms) {
          for (const uniform of Object.values(value as Record<string, unknown>)) {
            const holder = uniform as { value?: unknown } | null
            if (holder && typeof holder === 'object') collect(holder.value)
          }
        }
      }
      for (const texture of textures) {
        try {
          texture.dispose()
        } catch {
          // ignore
        }
      }
      material.dispose()
    } catch {
      // ignore
    }
  }
}

function disposeRuntime(): void {
  for (const runtime of runtimeByOrder.values()) {
    runtime.styleToken += 1
    try {
      runtime.group.removeFromParent()
    } catch {
      // ignore
    }
    disposeObject3D(runtime.group)
  }
  runtimeByOrder.clear()
  boreholeMaterials.clear()
  boreholeMeshes.clear()
  if (boreholeRoot) {
    try {
      boreholeRoot.removeFromParent()
    } catch {
      // ignore
    }
    disposeObject3D(boreholeRoot)
    boreholeRoot = null
  }
  boreholeData = null
}

/* ---------------- 加载流程 ---------------- */

class GeologyFetchError extends Error {
  readonly code: 'network' | 'http' | 'http-404' | 'parse'

  constructor(code: 'network' | 'http' | 'http-404' | 'parse', message: string) {
    super(message)
    this.name = 'GeologyFetchError'
    this.code = code
  }
}

function isAbortError(caught: unknown): boolean {
  return Boolean(
    caught &&
      typeof caught === 'object' &&
      'name' in caught &&
      (caught as { name?: unknown }).name === 'AbortError',
  )
}

function errorText(caught: unknown): string {
  let text = ''
  if (caught instanceof Error) text = caught.message || caught.name
  else if (typeof caught === 'string') text = caught
  else if (caught && typeof caught === 'object' && 'message' in caught) {
    text = String((caught as { message?: unknown }).message ?? '')
  }
  const clean = text.replace(/\s+/g, ' ').trim()
  if (!clean) return '未知错误'
  return clean.length > 180 ? `${clean.slice(0, 180)}…` : clean
}

function isStale(seq: number): boolean {
  return unmounted || seq !== loadSeq
}

function abortActiveLoad(): void {
  if (loadAbort) {
    try {
      loadAbort.abort()
    } catch {
      // ignore
    }
    loadAbort = null
  }
}

/** 兼容个别处理器 / 夹具把 GLB 地址写在 `strata[].glbUrl` 而非 `glbPath` 的情况。 */
function prepareManifestRaw(raw: Record<string, unknown>): Record<string, unknown> {
  const strata = raw.strata
  if (!Array.isArray(strata)) return raw
  let changed = false
  const pathKeys = ['glbPath', 'glb_path', 'path', 'url', 'glb', 'file', 'assetPath']
  const mapped = strata.map((item) => {
    if (!isRecord(item)) return item
    const hasPath = pathKeys.some(
      (key) => item[key] !== undefined && item[key] !== null && String(item[key]).trim() !== '',
    )
    const glbUrl = item.glbUrl
    if (!hasPath && typeof glbUrl === 'string' && glbUrl.trim()) {
      changed = true
      return { ...item, glbPath: glbUrl }
    }
    return item
  })
  return changed ? { ...raw, strata: mapped } : raw
}

async function fetchJsonResource(
  url: string,
  signal: AbortSignal,
  kind: 'manifest' | 'boreholes',
): Promise<unknown> {
  const label = kind === 'manifest' ? '地质模型清单' : '钻孔数据'
  let response: Response
  try {
    response = await layerFetch(url, {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
  } catch (caught) {
    if (isAbortError(caught)) throw caught
    throw new GeologyFetchError(
      'network',
      kind === 'manifest'
        ? '无法获取地质模型清单：网络异常、跨域受限或服务暂不可用。'
        : '无法获取钻孔数据：网络异常或服务不可用。',
    )
  }
  if (!response.ok) {
    if (response.status === 404) {
      throw new GeologyFetchError(
        'http-404',
        kind === 'manifest'
          ? '地质模型清单不存在或模型尚未发布（HTTP 404）。'
          : '钻孔数据文件不存在（HTTP 404）。',
      )
    }
    throw new GeologyFetchError('http', `${label}加载失败（HTTP ${response.status}）。`)
  }
  let text = ''
  try {
    text = await response.text()
  } catch (caught) {
    if (isAbortError(caught)) throw caught
    throw new GeologyFetchError('network', `${label}读取失败，请检查网络后重试。`)
  }
  if (!text.trim()) {
    throw new GeologyFetchError('parse', `${label}为空，无法解析。`)
  }
  try {
    return JSON.parse(text) as unknown
  } catch {
    throw new GeologyFetchError(
      'parse',
      kind === 'manifest'
        ? '地质模型清单 JSON 解析失败，请检查产物文件是否完整。'
        : '钻孔数据 JSON 解析失败。',
    )
  }
}

function fallbackRenderContext(): GeologyRenderContext {
  return {
    style: { ...DEFAULT_GEOLOGY_STYLE, layerOverrides: {} },
    rules: BUILTIN_FALLBACK_RULES,
    texturesById: new Map<number, GeologyTexture>(),
    scheme: null,
    source: 'fallback',
    note: '样式上下文加载异常：已使用内置地质纯色方案兜底。',
    usingFallback: true,
  }
}

async function loadContextSafe(
  layer: WorkbenchLayerItem,
  data: GeologyManifest,
  signal: AbortSignal,
): Promise<GeologyRenderContext> {
  try {
    return await loadGeologyRenderContext(layer, data, signal)
  } catch (caught) {
    if (isAbortError(caught)) throw caught
    return fallbackRenderContext()
  }
}

function resetLoadState(): void {
  disposeRuntime()
  clearHelpers()
  rows.value = []
  manifest.value = null
  context.value = null
  pick.value = null
  warningMap.clear()
  warnings.value = []
  manifestUrl.value = ''
  boreholesUrl.value = ''
  schemeSource.value = ''
  schemeName.value = ''
  schemeNote.value = ''
  usingFallback.value = false
  boreholeCount.value = 0
  boreholeSegmentsCount.value = 0
  boreholesState.value = 'idle'
  boreholesError.value = ''
  glbRequests.value = 0
  mode.value = 'scheme'
  zScale.value = 1
  explode.value = 0
  boreholesVisible.value = true
  error.value = ''
  errorCode.value = ''
  ready.value = false
  loading.value = false
  currentFitBox = null
  helpersBox = null
  hasFramedGeometry = false
  userMovedCamera = false
  pointerDownState = null
}

function applyLoadFailure(caught: unknown): void {
  disposeRuntime()
  clearHelpers()
  rows.value = []
  manifest.value = null
  context.value = null
  pick.value = null
  warningMap.clear()
  warnings.value = []
  schemeSource.value = ''
  schemeName.value = ''
  schemeNote.value = ''
  usingFallback.value = false
  boreholeCount.value = 0
  boreholeSegmentsCount.value = 0
  boreholesState.value = 'idle'
  boreholesError.value = ''
  currentFitBox = null
  helpersBox = null
  hasFramedGeometry = false
  ready.value = false
  loading.value = false
  if (caught instanceof GeologyFetchError) {
    errorCode.value = caught.code
    error.value = caught.message
  } else {
    errorCode.value = 'scene'
    error.value = `初始化地质模型场景失败：${errorText(caught)}`
  }
  renderNow()
}

function buildRows(data: GeologyManifest, ctx: GeologyRenderContext): void {
  const list: StratumRow[] = data.strata.map((stratum, order) => {
    const resolved = resolveGeologyStratumStyle(
      stratum,
      ctx.rules,
      ctx.texturesById,
      mode.value,
      ctx.style.layerOverrides,
      order,
    )
    const row: StratumRow = {
      order,
      index: stratum.index,
      key: `s${order}`,
      stratum: markRaw(stratum),
      glbUrl: stratum.glbUrl,
      code: stratum.stratumCode,
      name: stratum.stratumName,
      lithologyCode: stratum.lithologyCode,
      color: resolved.color,
      requestedFillMode: resolved.fillMode,
      fillMode: resolved.degraded ? 'solid' : resolved.fillMode,
      textureId: resolved.textureId,
      textureState:
        resolved.fillMode === 'solid' || resolved.degraded ? 'none' : 'idle',
      uvScale: resolved.uvScale,
      roughness: resolved.roughness,
      opacity: clamp01(resolved.opacity),
      visible: resolved.visible,
      matched: resolved.matched,
      degraded: resolved.degraded,
      degradedReason: resolved.degradedReason,
      rule: null,
      override: null,
      ruleSummary: '',
      stats: geologyStratumStats(stratum),
      loaded: false,
      failed: false,
      loadError: '',
    }
    applyResolutionToRow(row, resolved)
    return row
  })
  rows.value = list
  for (const row of list) {
    if (row.degraded) setStratumDegradedWarning(row.order, row.degradedReason)
  }
}

function createRuntimeGroups(): void {
  if (!scene) throw new Error('Three.js 场景尚未就绪')
  for (const row of rows.value) {
    const group = new THREE.Group()
    group.name = `GeologyStratum_${row.order}_${row.code}`
    group.userData.geologyStratumOrder = row.order
    group.visible = row.visible
    scene.add(group)
    runtimeByOrder.set(row.order, {
      order: row.order,
      group,
      material: null,
      meshes: [],
      styleToken: 0,
    })
  }
}

function markStratumFailed(order: number, detail: string): void {
  const row = rows.value[order]
  if (!row) return
  const runtime = runtimeByOrder.get(order)
  if (runtime) {
    runtime.styleToken += 1
    runtime.group.visible = false
  }
  row.failed = true
  row.loaded = false
  row.loadError = detail
  setWarning(`glb:${order}`, `地层「${row.name}」GLB 加载失败：${detail}`)
}

function attachStratumGltf(
  order: number,
  runtime: StratumRuntime,
  row: StratumRow,
  root: THREE.Object3D,
): boolean {
  const material = new THREE.MeshStandardMaterial({
    color: new THREE.Color(row.color),
    roughness: row.roughness,
    metalness: 0,
    side: THREE.DoubleSide,
  })
  material.name = `GeologyStratum_${row.code}_${order}`
  const meshes: THREE.Mesh[] = []
  const oldMaterials = new Set<THREE.Material>()
  root.traverse((object) => {
    const mesh = object as THREE.Mesh
    if (!(mesh as unknown as { isMesh?: boolean }).isMesh) return
    const previous = mesh.material
    if (Array.isArray(previous)) {
      for (const item of previous) if (item) oldMaterials.add(item)
    } else if (previous) {
      oldMaterials.add(previous)
    }
    mesh.material = material
    mesh.userData.geologyStratumOrder = order
    const geometry = mesh.geometry
    if (geometry && !geometry.getAttribute('normal')) {
      try {
        geometry.computeVertexNormals()
      } catch {
        // ignore
      }
    }
    meshes.push(mesh)
  })
  if (meshes.length === 0) {
    material.dispose()
    disposeOriginalMaterials(oldMaterials)
    return false
  }
  disposeOriginalMaterials(oldMaterials)
  runtime.material = material
  runtime.meshes = meshes
  runtime.group.visible = row.visible
  runtime.group.add(root)
  applyRowMaterialOpacity(order)
  return true
}

async function loadStratum(order: number, seq: number): Promise<void> {
  const row = rows.value[order]
  const runtime = runtimeByOrder.get(order)
  if (!row || !runtime) return
  if (!row.glbUrl) {
    markStratumFailed(order, '清单未提供 GLB 地址')
    return
  }
  glbRequests.value += 1

  let root: THREE.Object3D
  try {
    const loader = new GLTFLoader()
    const headers = getLayerAuthHeaderRecord()
    if (Object.keys(headers).length) loader.setRequestHeader(headers)
    const gltf = await loader.loadAsync(row.glbUrl)
    root = gltf.scene
  } catch (caught) {
    if (isStale(seq)) return
    markStratumFailed(order, errorText(caught))
    return
  }
  if (isStale(seq) || runtimeByOrder.get(order) !== runtime || rows.value[order] !== row) {
    try {
      disposeObject3D(root)
    } catch {
      // ignore
    }
    return
  }

  let attached = false
  try {
    attached = attachStratumGltf(order, runtime, row, root)
  } catch {
    attached = false
  }
  if (!attached) {
    try {
      disposeObject3D(root)
    } catch {
      // ignore
    }
    markStratumFailed(order, 'GLB 中未找到可渲染网格')
    return
  }

  row.loaded = true
  row.failed = false
  row.loadError = ''
  clearWarning(`glb:${order}`)

  // 首批几何体到达即按真实几何包围盒取景（若用户尚未操作相机）
  if (!hasFramedGeometry && !userMovedCamera) {
    const box = computeGeometryBox()
    if (box && !box.isEmpty()) {
      hasFramedGeometry = true
      currentFitBox = box.clone()
      helpersBox = box.clone()
      buildHelpers(box)
      frameCamera(box)
    }
  }

  try {
    await refreshStratum(order)
  } catch (caught) {
    if (!isStale(seq)) {
      setWarning(`texture:${order}`, `地层「${row.name}」材质更新失败：${errorText(caught)}`)
    }
  }
  if (isStale(seq)) return
  renderNow()
}

async function loadBoreholes(seq: number, signal: AbortSignal): Promise<void> {
  if (!boreholesUrl.value) {
    boreholesState.value = 'empty'
    return
  }
  boreholesState.value = 'loading'
  boreholesError.value = ''
  let raw: unknown
  try {
    raw = await fetchJsonResource(boreholesUrl.value, signal, 'boreholes')
  } catch (caught) {
    if (isStale(seq) || isAbortError(caught)) return
    const detail = errorText(caught)
    boreholesState.value = 'failed'
    boreholesError.value = detail
    setWarning('boreholes', `钻孔数据加载失败，已跳过钻孔柱渲染：${detail}`)
    return
  }
  if (isStale(seq)) return
  let data: GeologyBoreholesData
  try {
    data = normalizeGeologyBoreholes(raw, manifest.value)
  } catch (caught) {
    if (isStale(seq)) return
    const detail = errorText(caught)
    boreholesState.value = 'failed'
    boreholesError.value = detail
    setWarning('boreholes', `钻孔数据加载失败，已跳过钻孔柱渲染：${detail}`)
    return
  }
  if (isStale(seq)) return
  boreholeData = data
  boreholeCount.value = data.boreholes.length
  if (data.boreholes.length === 0) {
    boreholesState.value = 'empty'
    return
  }
  const segments = buildGeologyBoreholeSegments(data.boreholes)
  boreholeSegmentsCount.value = segments.length
  buildBoreholes(segments)
  boreholesState.value = 'ready'
  renderNow()
}

async function startLoad(): Promise<void> {
  if (unmounted) return
  const seq = ++loadSeq
  abortActiveLoad()
  const layer = activeLayer.value
  resetLoadState()
  if (!layer) {
    renderNow()
    return
  }
  const url = resolveGeologyManifestUrl(layer)
  manifestUrl.value = url
  boreholesUrl.value = resolveGeologyBoreholesUrl(url)
  loading.value = true
  if (!sceneReady && !initScene()) {
    loading.value = false
    return
  }
  const controller = new AbortController()
  loadAbort = controller
  const signal = controller.signal

  let raw: unknown
  try {
    raw = await fetchJsonResource(url, signal, 'manifest')
  } catch (caught) {
    if (isStale(seq) || isAbortError(caught)) return
    applyLoadFailure(caught)
    return
  }
  if (isStale(seq)) return

  try {
    if (!isRecord(raw)) {
      throw new GeologyFetchError('parse', '地质模型清单内容格式无效（应为 JSON 对象）。')
    }
    const normalized = normalizeGeologyManifest(prepareManifestRaw(raw), url)
    manifest.value = normalized

    const initialBox = manifestFitBox(normalized)
    if (initialBox && !initialBox.isEmpty()) {
      currentFitBox = initialBox.clone()
      helpersBox = initialBox.clone()
      buildHelpers(initialBox)
      frameCamera(initialBox)
    }

    let ctx: GeologyRenderContext
    try {
      ctx = await loadContextSafe(layer, normalized, signal)
    } catch (caught) {
      if (isAbortError(caught) || isStale(seq)) return
      ctx = fallbackRenderContext()
    }
    if (isStale(seq)) return

    context.value = ctx
    schemeSource.value = ctx.source
    schemeName.value = ctx.scheme?.name ?? ''
    schemeNote.value = ctx.note || ''
    usingFallback.value = ctx.usingFallback
    mode.value = ctx.style.displayMode === 'solid' ? 'solid' : 'scheme'
    zScale.value = clampZScale(ctx.style.verticalExaggeration)
    explode.value = 0

    buildRows(normalized, ctx)
    createRuntimeGroups()
    applyStratumTransforms()
    if (isStale(seq)) return

    const tasks: Promise<void>[] = []
    for (const row of rows.value) tasks.push(loadStratum(row.order, seq))
    tasks.push(loadBoreholes(seq, signal))
    await Promise.allSettled(tasks)
    if (isStale(seq)) return

    finalizeGeometryView()
    loading.value = false
    ready.value = true
    renderNow()
    emit('ready', getState())
  } catch (caught) {
    if (isStale(seq) || isAbortError(caught)) return
    applyLoadFailure(caught)
  }
}

async function retryLoad(): Promise<void> {
  if (unmounted) return
  if (!sceneReady) {
    teardownScene()
    if (!initScene()) return
  }
  await startLoad()
}

/* ---------------- 交互 ---------------- */

function onLayerSelectChange(event: Event): void {
  const value = (event.target as HTMLSelectElement | null)?.value ?? ''
  if (value && value !== selectedKey.value) selectedKey.value = value
}

function setDisplayMode(next: GeologyDisplayMode): void {
  if (next !== 'scheme' && next !== 'solid') return
  if (mode.value === next) return
  mode.value = next
  closePick()
  void refreshAllStrata()
}

function onStratumVisibleChange(order: number, event: Event): void {
  const row = rows.value[order]
  if (!row) return
  const input = event.target as HTMLInputElement | null
  const visible = input ? input.checked : !row.visible
  row.visible = visible
  const runtime = runtimeByOrder.get(order)
  if (runtime) runtime.group.visible = visible
  applyBoreholeRow(order)
  if (!visible) clearPickForRow(order)
  renderNow()
}

function readRangeValue(event: Event): number | null {
  const input = event.target as HTMLInputElement | null
  if (!input) return null
  const parsed = Number(input.value)
  return Number.isFinite(parsed) ? parsed : null
}

function onStratumOpacityInput(order: number, event: Event): void {
  const row = rows.value[order]
  if (!row) return
  const value = readRangeValue(event)
  if (value === null) return
  row.opacity = clamp01(value)
  applyRowMaterialOpacity(order)
  applyBoreholeRow(order)
  renderNow()
}

function onExplodeInput(event: Event): void {
  const value = readRangeValue(event)
  if (value === null) return
  explode.value = Math.min(PEEL_MAX, Math.max(0, value))
  applyStratumTransforms()
}

function onZScaleInput(event: Event): void {
  const value = readRangeValue(event)
  if (value === null) return
  zScale.value = clampZScale(value)
  applyStratumTransforms()
}

function setBoreholesVisible(next: boolean): void {
  const value = Boolean(next)
  if (boreholesVisible.value === value) return
  boreholesVisible.value = value
  if (boreholeRoot) boreholeRoot.visible = value
  if (!value && pick.value?.kind === 'borehole') pick.value = null
  renderNow()
}

function toggleBoreholes(): void {
  setBoreholesVisible(!boreholesVisible.value)
}

function onBoreholesToggleChange(event: Event): void {
  const input = event.target as HTMLInputElement | null
  setBoreholesVisible(input ? input.checked : !boreholesVisible.value)
}

function toggleAutoRotate(): void {
  autoRotate.value = !autoRotate.value
  if (controls) controls.autoRotate = autoRotate.value
  renderNow()
}

function toggleGrid(): void {
  showGrid.value = !showGrid.value
  if (gridHelper) gridHelper.visible = showGrid.value
  else if (helpersBox && scene) buildHelpers(helpersBox)
  renderNow()
}

function toggleAxes(): void {
  showAxes.value = !showAxes.value
  if (axesHelper) axesHelper.visible = showAxes.value
  else if (helpersBox && scene) buildHelpers(helpersBox)
  renderNow()
}

/* ---------------- 状态快照 ---------------- */

function snapshotStrata(): GeologyStratumState[] {
  return rows.value.map((row) => ({
    order: row.order,
    index: row.index,
    stratumCode: row.code,
    stratumName: row.name,
    lithologyCode: row.lithologyCode,
    glbUrl: row.glbUrl,
    color: row.color,
    requestedFillMode: row.requestedFillMode,
    fillMode: row.fillMode,
    fillModeLabel: geologyFillModeLabel(row.fillMode),
    textureId: row.textureId,
    textureState: row.textureState,
    uvScale: row.uvScale,
    roughness: row.roughness,
    opacity: row.opacity,
    visible: row.visible,
    matched: row.matched,
    degraded: row.degraded,
    degradedReason: row.degradedReason,
    ruleSummary: row.ruleSummary,
    loaded: row.loaded,
    failed: row.failed,
    loadError: row.loadError,
    stats: cloneStats(row.stats),
  }))
}

function clonePickInfo(info: GeologyPickInfo): GeologyPickInfo {
  return JSON.parse(JSON.stringify(info)) as GeologyPickInfo
}

function getState(): GeologyWorkbenchState {
  const strata = snapshotStrata()
  const degraded = degradedStrata.value.map((item) => ({ ...item }))
  const failed = failedStrataDetails.value.map((item) => ({ ...item }))
  const warningList = [...warnings.value]

  let bounds: GeologyWorkbenchState['bounds'] = null
  if (currentFitBox && !currentFitBox.isEmpty()) {
    const center = currentFitBox.getCenter(new THREE.Vector3())
    const size = currentFitBox.getSize(new THREE.Vector3())
    bounds = {
      min: [currentFitBox.min.x, currentFitBox.min.y, currentFitBox.min.z],
      max: [currentFitBox.max.x, currentFitBox.max.y, currentFitBox.max.z],
      center: [center.x, center.y, center.z],
      size: [size.x, size.y, size.z],
    }
  }

  return {
    ready: ready.value,
    loading: loading.value,
    error: error.value,
    errorCode: errorCode.value,
    mode: mode.value,
    zScale: zScale.value,
    explode: explode.value,
    boreholesVisible: boreholesVisible.value,
    layer: activeLayerKey.value,
    layerId: activeLayerId.value,
    layerName: activeLayerName.value,
    layerCount: geologyLayers.value.length,
    manifestUrl: manifestUrl.value,
    boreholesUrl: boreholesUrl.value,
    strataCount: strataCount.value,
    loadedStrata: loadedStrata.value,
    failedStrata: failedStrata.value,
    boreholeCount: boreholeCount.value,
    boreholeSegments: boreholeSegmentsCount.value,
    boreholesState: boreholesState.value,
    boreholesError: boreholesError.value,
    pick: pick.value ? clonePickInfo(pick.value) : null,
    schemeSource: schemeSource.value,
    schemeSourceLabel: schemeSourceLabel.value,
    schemeName: schemeName.value,
    schemeNote: schemeNote.value,
    usingFallback: usingFallback.value,
    warnings: warningList,
    degradedStrata: degraded,
    degradedCount: degraded.length,
    failedStrataDetails: failed,
    strata,
    autoRotate: autoRotate.value,
    gridVisible: showGrid.value,
    axesVisible: showAxes.value,
    theme: isLight.value ? 'light' : 'dark',
    camera: camera
      ? {
          position: camera.position.toArray() as [number, number, number],
          target: controls
            ? (controls.target.toArray() as [number, number, number])
            : [0, 0, 0],
          near: camera.near,
          far: camera.far,
          fov: camera.fov,
          aspect: camera.aspect,
        }
      : null,
    bounds,
    canvas: renderer
      ? {
          width: renderer.domElement.width,
          height: renderer.domElement.height,
          pixelRatio: renderer.getPixelRatio(),
        }
      : null,
    focusBbox: props.focusBbox ? ([...props.focusBbox] as BboxTuple) : null,
    glbRequests: glbRequests.value,
    geology: {
      mode: mode.value,
      zScale: zScale.value,
      explode: explode.value,
      boreholesVisible: boreholesVisible.value,
      strataCount: strataCount.value,
      loadedStrata: loadedStrata.value,
      failedStrata: failedStrata.value,
      boreholeCount: boreholeCount.value,
      strata,
      degradedStrata: degraded,
      warnings: warningList,
      manifestUrl: manifestUrl.value,
      boreholesUrl: boreholesUrl.value,
    },
  }
}

/* ---------------- 生命周期 ---------------- */

watch(
  loadSignature,
  () => {
    if (!mounted) return
    void startLoad()
  },
  // DOM 更新后再加载：图层从空态恢复时，舞台 / viewportRef 需要先重新挂载
  { flush: 'post' },
)

// 全部地质图层被隐藏 / 移除时，模板会卸载舞台（其中包含 WebGL canvas）。
// 这里同步销毁场景，避免之后图层恢复时 sceneReady 仍为 true 而把旧 canvas 留在已脱离文档的节点里。
watch(hasGeologyLayers, (has) => {
  if (!mounted || has) return
  loadSeq += 1
  abortActiveLoad()
  teardownScene()
  resetLoadState()
  renderNow()
})

watch(isLight, () => {
  applyTheme()
})

function handleGeologyKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    if (pick.value) closePick()
    return
  }
  if (isEditableTarget(event.target) || hasModifierKey(event)) return
  if (event.key === 'r' || event.key === 'R') {
    resetView()
  }
}

onMounted(() => {
  mounted = true
  window.addEventListener('keydown', handleGeologyKeydown)
  installDebugHandle()
  if (hasGeologyLayers.value) void startLoad()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGeologyKeydown)
  unmounted = true
  mounted = false
  loadSeq += 1
  abortActiveLoad()
  teardownScene()
  uninstallDebugHandle()
})

defineExpose({
  resetView,
  reload: retryLoad,
  getState,
  getCanvas: () => renderer?.domElement ?? null,
})
</script>

<template>
  <section
    ref="shellRef"
    class="gis-geology-shell"
    :class="{ 'is-light': isLight, 'is-panel-collapsed': panelCollapsed }"
    data-geology-workbench
    data-three-geology-root
    data-geology-engine="three"
    :data-geology-theme="isLight ? 'light' : 'dark'"
    :data-geology-mode="mode"
    :data-geology-ready="ready ? 'true' : 'false'"
    :data-geology-loading="loading ? 'true' : 'false'"
    :data-geology-error="error ? 'true' : 'false'"
    :data-geology-error-code="errorCode || undefined"
    :data-geology-strata-count="strataCount"
    :data-geology-loaded-strata="loadedStrata"
    :data-geology-failed-strata="failedStrata"
    :data-geology-visible-count="visibleStratumCount"
    :data-geology-borehole-count="boreholeCount"
    :data-geology-boreholes-count="boreholeCount"
    :data-geology-boreholes-visible="boreholesVisible ? 'true' : 'false'"
    :data-geology-degraded-count="degradedStrata.length"
    :data-geology-warning-count="warnings.length"
    :data-geology-z-scale="zScale"
    :data-geology-explode-state="explode"
    :data-geology-layer="activeLayerKey"
    :data-geology-layer-id="activeLayerId ?? ''"
    :data-geology-layer-count="geologyLayers.length"
    :data-geology-manifest-url="manifestUrl"
    :data-geology-using-fallback="usingFallback ? 'true' : 'false'"
    :style="{ height }"
    role="region"
    aria-label="地质模型三维预览"
  >
    <!-- 空态：没有可见的 geology_model 图层 -->
    <div v-if="!hasGeologyLayers" class="gis-geology-empty" data-geology-empty role="status">
      <div class="g3-empty-art" aria-hidden="true">
        <svg viewBox="0 0 72 72" width="72" height="72" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round">
          <path d="M10 24 36 12l26 12-26 12-26-12Z" />
          <path d="M10 24v14l26 12 26-12V24" />
          <path d="M10 38v12l26 12 26-12V38" opacity=".72" />
          <path d="M20 31.5 36 39l16-7.5" opacity=".55" />
          <path d="M36 12v9" opacity=".45" />
          <circle cx="52" cy="54" r="2.6" />
          <path d="M52 48v-6" opacity=".55" />
        </svg>
      </div>
      <h3 class="g3-empty-title">暂无可预览的地质模型</h3>
      <p class="g3-empty-desc">
        当前没有可见的地质模型图层。请先在图层面板中勾选地质模型图层，再查看地层与钻孔的三维预览。
      </p>
      <div v-if="showSwitchOpenLayers" class="g3-empty-actions">
        <button
          type="button"
          class="gis-geology-action-btn"
          data-geology-switch-openlayers
          data-switch-openlayers
          title="切回二维地图"
          @click="emit('switch-open-layers')"
        >
          切回二维地图
        </button>
      </div>
      <div class="g3-empty-hint">地层 GLB · 3D 钻孔柱 · 方案 / 纯色切换 · 贴图失败自动降级</div>
    </div>

    <template v-else>
      <div ref="stageRef" class="gis-geology-stage" data-geology-stage>
        <!-- WebGL 画布：Three 渲染器挂载于此 -->
        <div ref="viewportRef" class="gis-geology-viewport" data-geology-viewport @dblclick="resetView" />

        <!-- 左上：图层标识 / 多图层切换 / 统计 -->
        <div class="gis-geology-topbar">
          <div class="gis-geology-brand">
            <span class="brand-mark" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round">
                <path d="M12 2.8 20 7v10l-8 4.2L4 17V7l8-4.2Z" />
                <path d="M4.3 11.2 12 15.5l7.7-4.3M4.3 15.1 12 19.4l7.7-4.3" opacity=".72" />
              </svg>
            </span>
            <span class="brand-copy">
              <span class="brand-title" :title="activeLayerName">
                {{ activeLayerName || '地质模型预览' }}
              </span>
              <span class="brand-sub">
                <span class="brand-engine">三维地质</span>
                <template v-if="error">
                  <span class="brand-sep" aria-hidden="true">/</span>
                  <span class="brand-state brand-state--err"><i class="brand-dot" aria-hidden="true" />加载失败</span>
                </template>
                <template v-else-if="ready">
                  <span class="brand-sep" aria-hidden="true">/</span>
                  <span class="brand-state brand-state--ok"><i class="brand-dot" aria-hidden="true" />已就绪</span>
                </template>
                <template v-else-if="loading">
                  <span class="brand-sep" aria-hidden="true">/</span>
                  <span class="brand-state">加载中</span>
                </template>
              </span>
            </span>
          </div>

          <div v-if="geologyLayers.length > 1" class="gis-geology-layer-picker">
            <label class="layer-picker-label" :for="layerSelectId">地质模型图层</label>
            <select
              :id="layerSelectId"
              class="gis-geology-select"
              data-geology-layer-select
              aria-label="切换地质模型图层"
              :value="activeLayerKey"
              @change="onLayerSelectChange"
            >
              <option
                v-for="layer in geologyLayers"
                :key="layerKey(layer)"
                :value="layerKey(layer)"
              >
                {{ layerLabel(layer) }}
              </option>
            </select>
          </div>

          <div class="gis-geology-hud" data-geology-hud aria-label="地质模型统计">
            <span class="hud-chip">
              <span class="hud-key">地层</span>
              <b class="hud-val" data-geology-hud-strata>{{ loadedStrata }}/{{ strataCount }}</b>
            </span>
            <span class="hud-chip">
              <span class="hud-key">钻孔</span>
              <b class="hud-val" data-geology-hud-boreholes>{{ boreholeCount }}</b>
            </span>
            <span class="hud-chip">
              <span class="hud-key">模式</span>
              <b class="hud-val">{{ mode === 'scheme' ? '方案' : '纯色' }}</b>
            </span>
          </div>
        </div>

        <!-- 错误态：manifest / WebGL 初始化失败 -->
        <div v-if="error" class="gis-geology-error" data-geology-error-card role="alert">
          <div class="g3-error-inner">
            <div class="state-icon state-icon--error" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M12 7.6v5.6" />
                <path d="M12 16.6v.2" />
                <path d="M10.3 3.9 2.7 17.1A1.9 1.9 0 0 0 4.3 20h15.4a1.9 1.9 0 0 0 1.6-2.9L13.7 3.9a1.9 1.9 0 0 0-3.4 0Z" />
              </svg>
            </div>
            <div class="state-title">{{ errorTitle }}</div>
            <p class="state-desc">{{ error }}</p>
            <div class="state-meta">
              <span class="state-meta-key">图层</span>
              <span class="state-meta-val">{{ activeLayerName || '—' }}</span>
            </div>
            <div v-if="manifestUrl" class="state-url" :title="manifestUrl">{{ manifestUrl }}</div>
            <div class="state-actions">
              <button
                type="button"
                class="gis-geology-action-btn"
                data-geology-retry
                aria-label="重试加载地质模型"
                title="重试加载地质模型"
                @click="retryLoad"
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M3.5 12a8.5 8.5 0 1 0 2.7-6.2" />
                  <path d="M3.5 4.2v4.6h4.6" />
                </svg>
                <span>重试加载</span>
              </button>
            </div>
            <div class="state-hint">
              {{ errorHint }}
            </div>
          </div>
        </div>

        <template v-else>
          <!-- 点击属性弹窗 -->
          <div
            v-if="pick"
            class="gis-geology-pick"
            data-geology-pick
            :data-geology-pick-kind="pick.kind"
            role="dialog"
            aria-label="地质属性详情"
          >
            <div class="g3-pick-head">
              <div class="g3-pick-heading">
                <span class="g3-pick-eyebrow">
                  <i class="g3-pick-dot" :style="{ backgroundColor: pick.color }" aria-hidden="true" />
                  {{ pick.kind === 'stratum' ? '地层属性' : '钻孔分层属性' }}
                </span>
                <h3 class="g3-pick-title" data-geology-pick-title>
                  {{ pick.kind === 'stratum' ? pick.stratumName : pick.holeName || pick.holeId }}
                </h3>
                <div class="g3-pick-sub">
                  <template v-if="pick.kind === 'stratum'">
                    <code data-geology-pick-code>{{ pick.stratumCode }}</code>
                    <template v-if="pick.lithologyCode">
                      <span class="g3-pick-sub-sep" aria-hidden="true">·</span>
                      <span>岩性 {{ pick.lithologyCode }}</span>
                    </template>
                    <span class="g3-pick-sub-sep" aria-hidden="true">·</span>
                    <span>#{{ pick.index }}</span>
                  </template>
                  <template v-else>
                    <code data-geology-pick-hole>{{ pick.holeId }}</code>
                    <span class="g3-pick-sub-sep" aria-hidden="true">·</span>
                    <span>{{ pick.holeType || '钻孔' }}</span>
                    <span class="g3-pick-sub-sep" aria-hidden="true">·</span>
                    <span>第 {{ pick.layerSeq }} 层</span>
                  </template>
                </div>
              </div>
              <button
                type="button"
                class="g3-pick-close"
                data-geology-pick-close
                aria-label="关闭属性弹窗"
                title="关闭"
                @click="closePick"
              >
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
                  <path d="m5.5 5.5 13 13M18.5 5.5l-13 13" />
                </svg>
              </button>
            </div>

            <div class="g3-pick-body">
              <template v-if="pick.kind === 'stratum'">
                <dl class="g3-pick-grid">
                  <div class="g3-pick-field">
                    <dt>岩性编码</dt>
                    <dd>{{ pick.lithologyCode || '—' }}</dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>平均厚度</dt>
                    <dd>
                      {{ formatGeologyMeasure(pick.averageThickness) }}
                      <span v-if="pick.averageThickness !== null" class="g3-unit">m</span>
                    </dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>顶板高程</dt>
                    <dd>{{ formatStatRange(pick.stats.topElevation) }}</dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>底板高程</dt>
                    <dd>{{ formatStatRange(pick.stats.bottomElevation) }}</dd>
                  </div>
                  <div class="g3-pick-field g3-pick-field--wide">
                    <dt>厚度范围</dt>
                    <dd>{{ formatStatRange(pick.stats.thickness) }}</dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>钻孔数</dt>
                    <dd>{{ pick.stats.holeCount ?? '—' }}</dd>
                  </div>
                  <div v-if="pick.stats.vertexCount !== null" class="g3-pick-field">
                    <dt>顶点 / 三角面</dt>
                    <dd>{{ pick.stats.vertexCount ?? '—' }} / {{ pick.stats.triangleCount ?? '—' }}</dd>
                  </div>
                </dl>
                <div class="g3-pick-style">
                  <div class="g3-pick-style-row">
                    <span class="g3-pick-key">当前填充</span>
                    <span class="g3-pick-pill" data-geology-pick-fill-mode>
                      {{ pick.fillModeLabel }}（{{ pick.fillMode }}）
                    </span>
                  </div>
                  <div class="g3-pick-style-row">
                    <span class="g3-pick-key">生效颜色</span>
                    <span class="g3-pick-color">
                      <i class="g3-swatch" :style="{ backgroundColor: pick.color }" aria-hidden="true" />
                      <code>{{ pick.color }}</code>
                    </span>
                  </div>
                  <div class="g3-pick-style-row">
                    <span class="g3-pick-key">规则命中</span>
                    <span class="g3-pick-pill" :class="pick.matched ? 'is-ok' : 'is-fallback'">
                      {{ pick.matched ? '已匹配方案' : '未命中 · 兜底色' }}
                    </span>
                  </div>
                  <div v-if="pick.degraded" class="g3-pick-degraded" data-geology-pick-degraded>
                    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M10.3 3.9 2.7 17.1A1.9 1.9 0 0 0 4.3 20h15.4a1.9 1.9 0 0 0 1.6-2.9L13.7 3.9a1.9 1.9 0 0 0-3.4 0Z" />
                      <path d="M12 9v4.2M12 16.4v.2" />
                    </svg>
                    <span>已降级：{{ pick.degradedReason }}</span>
                  </div>
                  <p class="g3-pick-rule" data-geology-pick-rule>{{ pick.ruleSummary }}</p>
                </div>
              </template>

              <template v-else>
                <dl class="g3-pick-grid">
                  <div class="g3-pick-field">
                    <dt>钻孔编号</dt>
                    <dd><code>{{ pick.holeId }}</code></dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>钻孔类型</dt>
                    <dd>{{ pick.holeType || '—' }}</dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>孔口高程</dt>
                    <dd>
                      {{ formatGeologyMeasure(pick.elevation) }}
                      <span v-if="pick.elevation !== null" class="g3-unit">m</span>
                    </dd>
                  </div>
                  <div class="g3-pick-field">
                    <dt>总孔深</dt>
                    <dd>
                      {{ formatGeologyMeasure(pick.totalDepth) }}
                      <span v-if="pick.totalDepth !== null" class="g3-unit">m</span>
                    </dd>
                  </div>
                  <div class="g3-pick-field g3-pick-field--wide">
                    <dt>经纬度（WGS84）</dt>
                    <dd>{{ formatGeologyCoordinates(pick.lng, pick.lat) }}</dd>
                  </div>
                </dl>

                <div class="g3-pick-layer">
                  <div class="g3-pick-layer-title">
                    <span class="g3-pick-eyebrow">当前分层</span>
                    <span class="g3-pick-layer-name">
                      #{{ pick.layerSeq }} · {{ pick.stratumName }}
                    </span>
                    <code class="g3-pick-layer-code">{{ pick.stratumCode }}</code>
                  </div>
                  <dl class="g3-pick-grid">
                    <div class="g3-pick-field">
                      <dt>顶深 / 底深</dt>
                      <dd>
                        {{ formatGeologyMeasure(pick.topDepth) }} ~
                        {{ formatGeologyMeasure(pick.bottomDepth) }}
                        <span class="g3-unit">m</span>
                      </dd>
                    </div>
                    <div class="g3-pick-field">
                      <dt>分层厚度</dt>
                      <dd>
                        {{ formatGeologyMeasure(pick.thickness) }}
                        <span class="g3-unit">m</span>
                      </dd>
                    </div>
                    <div class="g3-pick-field">
                      <dt>顶板高程</dt>
                      <dd>
                        {{ formatGeologyMeasure(pick.topElevation) }}
                        <span v-if="pick.topElevation !== null" class="g3-unit">m</span>
                      </dd>
                    </div>
                    <div class="g3-pick-field">
                      <dt>底板高程</dt>
                      <dd>
                        {{ formatGeologyMeasure(pick.bottomElevation) }}
                        <span v-if="pick.bottomElevation !== null" class="g3-unit">m</span>
                      </dd>
                    </div>
                    <div class="g3-pick-field">
                      <dt>岩性编码</dt>
                      <dd>
                        {{ pick.lithologyCode || '—' }}
                        <i class="g3-swatch g3-swatch--pick" :style="{ backgroundColor: pick.color }" aria-hidden="true" />
                      </dd>
                    </div>
                    <div class="g3-pick-field">
                      <dt>年代 / 成因</dt>
                      <dd>{{ [pick.geologicAge, pick.genesis].filter(Boolean).join(' / ') || '—' }}</dd>
                    </div>
                  </dl>
                  <p v-if="pick.description" class="g3-pick-desc">{{ pick.description }}</p>
                </div>

                <div class="g3-pick-hole-list">
                  <div class="g3-pick-list-head">
                    <span>该孔全部分层</span>
                    <b>{{ pick.strata.length }}</b>
                  </div>
                  <ul class="g3-pick-hole-items">
                    <li
                      v-for="item in pick.strata"
                      :key="`${item.layerSeq}-${item.stratumCode}`"
                      class="g3-pick-hole-item"
                      :class="{
                        'is-selected':
                          item.layerSeq === pick.layerSeq &&
                          item.stratumCode === pick.stratumCode,
                      }"
                      :data-geology-pick-hole-layer="item.stratumCode"
                    >
                      <span class="g3-pick-hole-seq">#{{ item.layerSeq }}</span>
                      <i class="g3-swatch g3-swatch--xs" :style="{ backgroundColor: item.color }" aria-hidden="true" />
                      <span class="g3-pick-hole-name">
                        {{ item.stratumName }}<em>{{ item.stratumCode }}</em>
                      </span>
                      <span class="g3-pick-hole-depth">
                        {{ formatGeologyMeasure(item.topDepth) }}–{{ formatGeologyMeasure(item.bottomDepth) }}<i>m</i>
                      </span>
                    </li>
                  </ul>
                </div>
              </template>
            </div>
          </div>

          <!-- 加载中 -->
          <div
            v-if="loading"
            class="gis-geology-loading"
            data-geology-loading-indicator
            role="status"
            aria-live="polite"
          >
            <span class="gis-spinner" aria-hidden="true" />
            <span class="loading-text">{{ loadingText }}</span>
          </div>

          <!-- 无几何体提示（非错误：清单为空或全部 GLB 失败） -->
          <div
            v-if="showNoGeometry"
            class="gis-geology-no-geometry"
            data-geology-no-geometry
            role="status"
          >
            {{ noGeometryText }}
          </div>

          <!-- 底部工具条 -->
          <div
            class="gis-geology-toolbar"
            data-geology-toolbar
            role="toolbar"
            aria-label="地质模型视图工具"
          >
            <button
              type="button"
              class="g3-tool-btn"
              data-geology-reset
              title="重置视角（按当前地层包围盒重新取景）"
              aria-label="重置视角"
              @click="resetView"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3.5 12a8.5 8.5 0 1 0 2.7-6.2" />
                <path d="M3.5 4.2v4.6h4.6" />
              </svg>
              <span>重置视角</span>
            </button>
            <button type="button" class="g3-tool-btn" @click="setCameraPreset('iso')">等轴</button>
            <button type="button" class="g3-tool-btn" @click="setCameraPreset('front')">正面</button>
            <button type="button" class="g3-tool-btn" @click="setCameraPreset('top')">俯视</button>
            <button type="button" class="g3-tool-btn" @click="setCameraPreset('side')">侧面</button>
            <button
              type="button"
              class="g3-tool-btn"
              :class="{ 'is-active': autoRotate }"
              data-geology-auto-rotate
              :aria-pressed="autoRotate ? 'true' : 'false'"
              title="自动旋转"
              aria-label="自动旋转"
              @click="toggleAutoRotate"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="3.2" />
                <path d="M3.2 12a8.8 8.8 0 0 1 14.9-6.3M20.8 12a8.8 8.8 0 0 1-14.9 6.3" />
              </svg>
              <span>自动旋转</span>
            </button>
            <button
              type="button"
              class="g3-tool-btn"
              :class="{ 'is-active': showGrid }"
              data-geology-grid-toggle
              :aria-pressed="showGrid ? 'true' : 'false'"
              title="网格"
              aria-label="网格"
              @click="toggleGrid"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="3.6" y="3.6" width="16.8" height="16.8" rx="2" />
                <path d="M3.6 9.2h16.8M3.6 14.8h16.8M9.2 3.6v16.8M14.8 3.6v16.8" />
              </svg>
              <span>网格</span>
            </button>
            <button
              type="button"
              class="g3-tool-btn"
              :class="{ 'is-active': showAxes }"
              data-geology-axes-toggle
              :aria-pressed="showAxes ? 'true' : 'false'"
              title="坐标轴（X 东 / Y 上 / Z 南）"
              aria-label="坐标轴"
              @click="toggleAxes"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M5.5 19V4.5M5.5 19h14.5M5.5 19l8-8.5" />
                <path d="M3.6 6.6 5.5 4.5l2 2M18 17.2l2 1.8-1.9 2M12.3 11.8l1.9-1.7" />
              </svg>
              <span>坐标轴</span>
            </button>
            <span class="g3-tool-divider" aria-hidden="true" />
            <label
              class="g3-tool-check"
              :class="{ 'is-active': boreholesVisible }"
              :title="boreholesVisible ? '隐藏钻孔柱' : '显示钻孔柱'"
              data-geology-boreholes-toolbar
            >
              <input
                type="checkbox"
                class="g3-tool-check-input"
                data-geology-boreholes-toggle
                :checked="boreholesVisible"
                aria-label="显示钻孔柱"
                @change="onBoreholesToggleChange"
              />
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M9 4h6v3H9zM10 7v13M14 7v13M10 11h4M10 15h4" />
              </svg>
              <span>钻孔</span>
            </label>
          </div>

          <div v-if="!loading && !pick" class="gis-geology-hint" aria-hidden="true">
            <span>左键旋转</span><i /><span>滚轮缩放</span><i /><span>右键平移</span><i /><span>点击地层 / 钻孔查看属性</span>
          </div>
        </template>
      </div>

      <!-- 右侧（窄屏为下方）样式 / 地层控制面板 -->
      <button
        v-if="!error && panelCollapsed"
        type="button"
        class="g3-panel-expand-pill"
        data-geology-panel-expand
        @click="panelCollapsed = false"
      >
        地层与显示
      </button>
      <aside
        v-if="!error && !panelCollapsed"
        class="gis-geology-panel"
        data-geology-controls
        aria-label="地质模型样式与地层控制"
      >
        <header class="g3-panel-head">
          <div class="g3-panel-heading">
            <span class="g3-panel-eyebrow">地质工作台</span>
            <span class="g3-panel-title">地层与显示</span>
          </div>
          <div class="g3-panel-head-right">
            <span class="g3-panel-count" data-geology-panel-count>{{ loadedStrata }}/{{ strataCount }} 层</span>
            <button
              type="button"
              class="g3-panel-collapse-btn"
              title="收起面板"
              aria-label="收起地层与显示面板"
              @click="panelCollapsed = true"
            >收起</button>
          </div>
        </header>

        <div class="g3-panel-body">
          <section class="g3-section">
            <div class="g3-section-head">
              <span class="g3-section-title">显示模式</span>
              <span class="g3-section-hint">实时切换，无需重新加载</span>
            </div>
            <div class="g3-mode-switch" role="group" aria-label="显示模式">
              <button
                type="button"
                class="g3-mode-btn"
                :class="{ 'is-active': mode === 'scheme' }"
                data-geology-mode-btn="scheme"
                :aria-pressed="mode === 'scheme' ? 'true' : 'false'"
                :disabled="rows.length === 0"
                @click="setDisplayMode('scheme')"
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true">
                  <path d="M12 3.2 20 7.5v9L12 20.8 4 16.5v-9L12 3.2Z" />
                  <path d="M4.3 7.6 12 11.8l7.7-4.2M12 11.8v8.8" opacity=".6" />
                </svg>
                <span class="g3-mode-cn">跟随方案</span>
              </button>
              <button
                type="button"
                class="g3-mode-btn"
                :class="{ 'is-active': mode === 'solid' }"
                data-geology-mode-btn="solid"
                :aria-pressed="mode === 'solid' ? 'true' : 'false'"
                :disabled="rows.length === 0"
                @click="setDisplayMode('solid')"
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true">
                  <rect x="4" y="4" width="16" height="16" rx="3.2" />
                  <path d="M8.2 12h7.6" opacity=".65" />
                </svg>
                <span class="g3-mode-cn">强制纯色</span>
              </button>
            </div>
            <p class="g3-mode-note">{{ modeNote }}</p>
          </section>

          <section v-if="schemeNote" class="g3-note" data-geology-scheme-note>
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="8.6" />
              <path d="M12 11v5M12 7.8v.2" />
            </svg>
            <span>{{ schemeNote }}</span>
          </section>

          <section v-if="warnings.length > 0" class="g3-warnings" data-geology-warnings role="status">
            <div class="g3-warnings-head">
              <span class="g3-warnings-title">
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M10.3 3.9 2.7 17.1A1.9 1.9 0 0 0 4.3 20h15.4a1.9 1.9 0 0 0 1.6-2.9L13.7 3.9a1.9 1.9 0 0 0-3.4 0Z" />
                  <path d="M12 9v4.2M12 16.4v.2" />
                </svg>
                告警（{{ warnings.length }}）
              </span>
            </div>
            <ul class="g3-warning-list">
              <li
                v-for="(warning, index) in warnings"
                :key="`${index}-${warning}`"
                class="g3-warning-item"
                data-geology-warning
              >
                {{ warning }}
              </li>
            </ul>
          </section>

          <section class="g3-section">
            <div class="g3-section-head">
              <span class="g3-section-title">分层剥离</span>
              <span class="g3-value" data-geology-explode-value>{{ peelGapLabel }}</span>
            </div>
            <input
              type="range"
              class="g3-range"
              min="0"
              :max="PEEL_MAX"
              step="0.05"
              :value="explode"
              data-geology-explode
              aria-label="分层剥离间距"
              @input="onExplodeInput"
              @change="onExplodeInput"
            />
            <div class="g3-range-scale" aria-hidden="true"><span>0</span><span>1×</span><span>2×</span><span>3×</span></div>
            <div v-if="rows.length > 0" class="g3-peel-actions">
              <button
                type="button"
                class="g3-inline-btn g3-peel-btn"
                data-geology-peel-top
                :disabled="!canPeelTop"
                title="隐藏当前最顶层可见地层"
                @click="peelTopStratum"
              >
                剥离顶层
              </button>
              <button
                type="button"
                class="g3-inline-btn g3-peel-btn"
                data-geology-restore-layer
                :disabled="!canRestoreLayer"
                title="恢复最靠下的一层已隐藏地层"
                @click="restoreNextStratum"
              >
                恢复一层
              </button>
              <button
                type="button"
                class="g3-inline-btn g3-peel-btn"
                data-geology-reset-peel
                :disabled="!canRestoreLayer && explode === 0"
                title="恢复全部地层显示并归零剥离间距"
                @click="resetAllPeeling"
              >
                全部还原
              </button>
            </div>
            <p class="g3-range-desc">按层序沿垂向逐层拉开地层间距，钻孔柱保持原位。</p>
          </section>

          <section class="g3-section">
            <div class="g3-section-head">
              <span class="g3-section-title">垂向拉伸</span>
              <span class="g3-value" data-geology-zscale-value>{{ zScale.toFixed(2) }}×</span>
            </div>
            <input
              type="range"
              class="g3-range"
              min="1"
              max="5"
              step="0.1"
              :value="zScale"
              data-geology-zscale
              aria-label="垂向拉伸"
              @input="onZScaleInput"
              @change="onZScaleInput"
            />
            <div class="g3-range-scale" aria-hidden="true"><span>1×</span><span>5×</span></div>
            <p class="g3-range-desc">同时缩放各地层组与钻孔柱的 Y 轴，保持空间对应；钻孔不参与分层剥离。</p>
          </section>

          <section class="g3-section">
            <div class="g3-section-head">
              <span class="g3-section-title">地层列表</span>
              <span class="g3-section-hint">{{ visibleStratumCount }} 层可见</span>
            </div>
            <div v-if="rows.length === 0" class="g3-empty-list">
              清单中暂无可控制的地层。
            </div>
            <div v-else class="g3-strata" data-geology-strata-list>
              <article
                v-for="row in rows"
                :key="row.key"
                class="g3-stratum"
                :class="{
                  'is-hidden': !row.visible,
                  'is-degraded': row.degraded,
                  'is-failed': row.failed,
                  'is-pending': !row.loaded && !row.failed,
                }"
                :data-geology-stratum="row.code"
                :data-geology-stratum-index="row.order"
                :data-geology-stratum-state="rowStatus(row)"
                :data-geology-stratum-fill-mode="row.fillMode"
                :data-geology-stratum-color="row.color"
              >
                <div class="g3-stratum-main">
                  <label class="g3-stratum-check">
                    <input
                      type="checkbox"
                      class="g3-check-input"
                      :data-geology-stratum-visible="row.code"
                      :data-geology-stratum-visible-index="row.order"
                      :checked="row.visible"
                      :aria-label="`显示地层 ${row.name}`"
                      @change="onStratumVisibleChange(row.order, $event)"
                    />
                    <span
                      class="g3-swatch"
                      :style="{ backgroundColor: row.color }"
                      :data-geology-stratum-swatch="row.code"
                      :data-color="row.color"
                      aria-hidden="true"
                    />
                    <span class="g3-stratum-names">
                      <span class="g3-stratum-name" :title="row.name" :data-geology-stratum-name="row.code">
                        {{ row.name }}
                      </span>
                      <span class="g3-stratum-code">
                        <code>{{ row.code }}</code>
                        <template v-if="row.lithologyCode">
                          <span class="g3-dot-sep" aria-hidden="true">·</span>{{ row.lithologyCode }}
                        </template>
                      </span>
                    </span>
                    <span
                      class="g3-badge"
                      :class="`g3-badge--${rowStatusTone(row)}`"
                      :data-geology-stratum-status="rowStatus(row)"
                      :data-geology-degraded="row.degraded ? row.code : undefined"
                    >
                      {{ rowStatusLabel(row) }}
                    </span>
                  </label>
                  <button
                    v-if="rows.length > 1"
                    type="button"
                    class="g3-solo-btn"
                    :class="{ 'is-active': isStratumSolo(row.order) }"
                    :data-geology-stratum-solo="row.code"
                    :title="isStratumSolo(row.order) ? '恢复显示全部地层' : '仅显示此地层'"
                    :aria-pressed="isStratumSolo(row.order) ? 'true' : 'false'"
                    @click="toggleStratumSolo(row.order)"
                  >
                    独显
                  </button>
                </div>
                <div class="g3-stratum-meta">
                  <span class="g3-stratum-meta-item">填充 <b>{{ geologyFillModeLabel(row.fillMode) }}</b></span>
                  <span v-if="row.matched" class="g3-meta-ok">方案规则</span>
                  <span v-else class="g3-meta-fallback">兜底色</span>
                  <span class="g3-stratum-rule" :title="row.ruleSummary">{{ row.ruleSummary }}</span>
                </div>
                <div
                  v-if="row.degraded"
                  class="g3-stratum-degrade"
                  data-geology-degraded-reason
                >
                  {{ row.degradedReason }}
                </div>
                <div
                  v-if="row.failed"
                  class="g3-stratum-fail"
                  :title="row.loadError || 'GLB 加载失败'"
                >
                  {{ row.loadError || 'GLB 加载失败' }}
                </div>
                <div class="g3-opacity-row">
                  <label class="g3-opacity-label" :for="`geo-opacity-${row.key}`">不透明度</label>
                  <input
                    :id="`geo-opacity-${row.key}`"
                    type="range"
                    class="g3-range g3-range--small"
                    min="0"
                    max="1"
                    step="0.01"
                    :value="row.opacity"
                    :data-geology-stratum-opacity="row.code"
                    :data-geology-stratum-opacity-index="row.order"
                    :aria-label="`${row.name} 不透明度`"
                    @input="onStratumOpacityInput(row.order, $event)"
                    @change="onStratumOpacityInput(row.order, $event)"
                  />
                  <span class="g3-opacity-value">{{ row.opacity.toFixed(2) }}</span>
                </div>
              </article>
            </div>
          </section>

          <section class="g3-section g3-section--borehole">
            <div class="g3-section-head">
              <span class="g3-section-title">钻孔柱</span>
              <span class="g3-badge" :class="boreholeTone" :data-geology-boreholes-state="boreholesState">
                {{ boreholeStatusLabel }}
              </span>
            </div>
            <p class="g3-range-desc">
              <template v-if="boreholesState === 'ready'">
                已加载 {{ boreholeCount }} 个钻孔、{{ boreholeSegmentsCount }} 段分层；透视显示（不被地层遮挡）
                透视显示，随地层显隐 / 透明度 / Z-Scale 联动，不参与分层剥离。
              </template>
              <template v-else-if="boreholesState === 'loading'">正在加载钻孔数据…</template>
              <template v-else-if="boreholesState === 'empty'">钻孔数据为空，未渲染钻孔柱。</template>
              <template v-else-if="boreholesState === 'failed'">
                钻孔数据加载失败（地层照常渲染）：{{ boreholesError }}
              </template>
              <template v-else>尚未加载钻孔数据。</template>
            </p>
            <button
              type="button"
              class="g3-inline-btn"
              data-geology-boreholes-toggle-panel
              :aria-pressed="boreholesVisible ? 'true' : 'false'"
              @click="toggleBoreholes"
            >
              {{ boreholesVisible ? '隐藏钻孔柱' : '显示钻孔柱' }}
            </button>
          </section>

          <section class="g3-section g3-scheme-meta" data-geology-scheme-meta>
            <div class="g3-section-head">
              <span class="g3-section-title">样式来源</span>
            </div>
            <div class="g3-meta-grid">
              <span class="g3-meta-key">方案来源</span>
              <span class="g3-meta-val" data-geology-scheme-source>{{ schemeSourceLabel }}</span>
              <span class="g3-meta-key">配色方案</span>
              <span class="g3-meta-val">{{ schemeName || '—' }}</span>
              <span class="g3-meta-key">兜底状态</span>
              <span class="g3-meta-val">{{ usingFallback ? '使用内置兜底方案' : '未使用兜底' }}</span>
            </div>
          </section>
        </div>
      </aside>
    </template>
  </section>
</template>

<style scoped>
.gis-geology-shell {
  --g3-bg: #050b16;
  --g3-panel: rgba(8, 15, 29, 0.86);
  --g3-panel-solid: rgba(8, 16, 31, 0.97);
  --g3-panel-inset: rgba(148, 163, 184, 0.065);
  --g3-border: rgba(56, 189, 248, 0.26);
  --g3-border-soft: rgba(56, 189, 248, 0.14);
  --g3-border-strong: rgba(34, 211, 238, 0.6);
  --g3-text: #e6eefb;
  --g3-text-dim: #9db2cf;
  --g3-text-faint: #6b82a3;
  --g3-accent: #22d3ee;
  --g3-accent-contrast: #04212b;
  --g3-accent-soft: rgba(34, 211, 238, 0.12);
  --g3-accent-soft-2: rgba(34, 211, 238, 0.24);
  --g3-btn-bg: rgba(10, 20, 38, 0.72);
  --g3-btn-hover: rgba(30, 52, 86, 0.86);
  --g3-select-bg: rgba(8, 17, 33, 0.95);
  --g3-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%2394a3b8' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  --g3-shadow: 0 14px 38px -18px rgba(0, 0, 0, 0.85);
  --g3-shadow-soft: 0 8px 24px -16px rgba(0, 0, 0, 0.7);
  --g3-warn: #fbbf24;
  --g3-warn-text: #fcd34d;
  --g3-warn-bg: rgba(245, 158, 11, 0.11);
  --g3-warn-border: rgba(245, 158, 11, 0.38);
  --g3-danger: #fb7185;
  --g3-danger-bg: rgba(244, 63, 94, 0.1);
  --g3-danger-border: rgba(251, 113, 133, 0.42);
  --g3-ok: #34d399;
  --g3-ok-bg: rgba(16, 185, 129, 0.1);
  --g3-ok-border: rgba(52, 211, 153, 0.35);
  --g3-mono: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace;
  --g3-sans: 'Fira Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'PingFang SC',
    'Hiragino Sans GB', 'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif;

  position: relative;
  width: 100%;
  min-height: 360px;
  container-type: inline-size;
  overflow: hidden;
  border-radius: 10px;
  border: 1px solid var(--g3-border);
  background: var(--g3-bg);
  color: var(--g3-text);
  font-family: var(--g3-sans);
  isolation: isolate;
  user-select: none;
  -webkit-user-select: none;
  box-shadow: 0 12px 36px -22px rgba(0, 0, 0, 0.8);
}

.gis-geology-shell.is-light {
  --g3-bg: #e8f1f8;
  --g3-panel: rgba(255, 255, 255, 0.87);
  --g3-panel-solid: rgba(255, 255, 255, 0.97);
  --g3-panel-inset: rgba(15, 23, 42, 0.04);
  --g3-border: rgba(8, 145, 178, 0.22);
  --g3-border-soft: rgba(8, 145, 178, 0.13);
  --g3-border-strong: rgba(8, 145, 178, 0.55);
  --g3-text: #0f172a;
  --g3-text-dim: #475569;
  --g3-text-faint: #64748b;
  --g3-accent: #0891b2;
  --g3-accent-contrast: #ffffff;
  --g3-accent-soft: rgba(8, 145, 178, 0.1);
  --g3-accent-soft-2: rgba(8, 145, 178, 0.2);
  --g3-btn-bg: rgba(255, 255, 255, 0.74);
  --g3-btn-hover: rgba(255, 255, 255, 0.98);
  --g3-select-bg: rgba(255, 255, 255, 0.96);
  --g3-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23475569' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  --g3-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 18px 36px -24px rgba(15, 23, 42, 0.32);
  --g3-shadow-soft: 0 1px 2px rgba(15, 23, 42, 0.04), 0 10px 24px -18px rgba(15, 23, 42, 0.28);
  --g3-warn: #d97706;
  --g3-warn-text: #b45309;
  --g3-warn-bg: rgba(217, 119, 6, 0.09);
  --g3-warn-border: rgba(217, 119, 6, 0.34);
  --g3-danger: #be123c;
  --g3-danger-bg: rgba(225, 29, 72, 0.07);
  --g3-danger-border: rgba(225, 29, 72, 0.3);
  --g3-ok: #047857;
  --g3-ok-bg: rgba(5, 150, 105, 0.09);
  --g3-ok-border: rgba(5, 150, 105, 0.32);
  box-shadow: 0 12px 36px -24px rgba(15, 23, 42, 0.35);
}

/* ---------------- 舞台 / 画布 ---------------- */

.gis-geology-stage {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
}

.gis-geology-viewport {
  position: absolute;
  inset: 0;
  z-index: 0;
  touch-action: none;
}

.gis-geology-viewport :deep(canvas),
.gis-geology-viewport :deep(.gis-geology-canvas) {
  display: block;
  width: 100%;
  height: 100%;
  outline: none;
  cursor: grab;
}

.gis-geology-viewport :deep(canvas:active) {
  cursor: grabbing;
}

/* ---------------- 空态 ---------------- */

.gis-geology-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 100%;
  min-height: 360px;
  padding: 34px 22px;
  text-align: center;
  background:
    radial-gradient(ellipse 70% 50% at 50% 6%, rgba(14, 165, 233, 0.15), transparent 68%),
    linear-gradient(180deg, #050b16 0%, #071120 100%);
}

.gis-geology-shell.is-light .gis-geology-empty {
  background:
    radial-gradient(ellipse 70% 50% at 50% 6%, rgba(8, 145, 178, 0.1), transparent 68%),
    linear-gradient(180deg, #eef5fb 0%, #e3edf6 100%);
}

.g3-empty-art {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 92px;
  height: 92px;
  margin-bottom: 4px;
  border-radius: 22px;
  border: 1px solid var(--g3-border);
  color: var(--g3-accent);
  background: var(--g3-accent-soft);
  box-shadow: var(--g3-shadow);
}

.g3-empty-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 0.01em;
  color: var(--g3-text);
}

.g3-empty-desc {
  max-width: 430px;
  margin: 0;
  font-size: 12px;
  line-height: 1.75;
  color: var(--g3-text-dim);
}

.g3-empty-desc code {
  color: var(--g3-accent);
  font-size: 11px;
}

.g3-empty-actions {
  margin-top: 8px;
}

.g3-empty-hint {
  margin-top: 6px;
  font-size: 10px;
  letter-spacing: 0.04em;
  color: var(--g3-text-faint);
}

.gis-geology-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  padding: 0 14px;
  border: 1px solid var(--g3-border-strong);
  border-radius: 8px;
  background: var(--g3-accent);
  color: var(--g3-accent-contrast);
  font: inherit;
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
  cursor: pointer;
  transition: filter 0.16s ease, transform 0.16s ease;
}

.gis-geology-action-btn:hover {
  filter: brightness(1.08);
}

.gis-geology-action-btn:active {
  transform: translateY(1px);
}

.gis-geology-action-btn:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 2px;
}

/* ---------------- 左上品牌 / 图层 / HUD ---------------- */

.gis-geology-topbar {
  position: absolute;
  top: 12px;
  left: 12px;
  z-index: 20;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  max-width: calc(100% - 340px);
  pointer-events: none;
}

.gis-geology-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
  padding: 8px 12px 8px 9px;
  border: 1px solid var(--g3-border);
  border-radius: 11px;
  background: var(--g3-panel);
  box-shadow: var(--g3-shadow);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: none;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border: 1px solid var(--g3-border-strong);
  border-radius: 8px;
  color: var(--g3-accent);
  background: var(--g3-accent-soft);
}

.brand-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.brand-title {
  display: block;
  max-width: 100%;
  overflow: hidden;
  color: var(--g3-text);
  font-size: 12.5px;
  font-weight: 700;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.brand-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  color: var(--g3-text-faint);
  font-size: 9px;
  letter-spacing: 0.06em;
  line-height: 1.25;
}

.brand-engine {
  color: var(--g3-accent);
  font-weight: 700;
}

.brand-kind {
  color: var(--g3-text-dim);
}

.brand-sep {
  opacity: 0.45;
}

.brand-state {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--g3-text-dim);
}

.brand-dot {
  display: inline-block;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
}

.brand-state--ok {
  color: var(--g3-ok);
}

.brand-state--err {
  color: var(--g3-danger);
}

.gis-geology-layer-picker {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 100%;
  padding: 5px 8px 5px 10px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 9px;
  background: var(--g3-panel);
  box-shadow: var(--g3-shadow-soft);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: auto;
}

.layer-picker-label {
  flex-shrink: 0;
  color: var(--g3-text-faint);
  font-size: 10px;
  letter-spacing: 0.06em;
  white-space: nowrap;
}

.gis-geology-select {
  -webkit-appearance: none;
  appearance: none;
  max-width: 220px;
  height: 26px;
  padding: 0 26px 0 8px;
  overflow: hidden;
  border: 1px solid var(--g3-border);
  border-radius: 6px;
  outline: none;
  background-color: var(--g3-select-bg);
  background-image: var(--g3-chevron);
  background-repeat: no-repeat;
  background-position: right 8px center;
  color: var(--g3-text);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  text-overflow: ellipsis;
  cursor: pointer;
}

.gis-geology-select:focus-visible {
  border-color: var(--g3-border-strong);
  box-shadow: 0 0 0 2px var(--g3-accent-soft);
}

.gis-geology-select option {
  background: #0b1526;
  color: #e6eefb;
}

.gis-geology-shell.is-light .gis-geology-select option {
  background: #ffffff;
  color: #0f172a;
}

.gis-geology-hud {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  pointer-events: none;
}

.hud-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 23px;
  padding: 0 8px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 6px;
  background: var(--g3-panel);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  font-size: 10px;
  line-height: 1;
}

.hud-key {
  color: var(--g3-text-faint);
  letter-spacing: 0.04em;
}

.hud-val {
  color: var(--g3-text);
  font-family: var(--g3-mono);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}

/* ---------------- 加载 / 无几何体 / 提示 ---------------- */

.gis-geology-loading {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 24;
  display: flex;
  align-items: center;
  gap: 9px;
  max-width: calc(100% - 32px);
  padding: 10px 14px;
  overflow: hidden;
  border: 1px solid var(--g3-border);
  border-radius: 10px;
  background: var(--g3-panel-solid);
  box-shadow: var(--g3-shadow);
  color: var(--g3-text);
  font-size: 12px;
  white-space: nowrap;
  transform: translate(-50%, -50%);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  pointer-events: none;
}

.loading-text {
  overflow: hidden;
  text-overflow: ellipsis;
}

.gis-spinner {
  flex-shrink: 0;
  width: 14px;
  height: 14px;
  border: 2px solid var(--g3-accent-soft-2);
  border-top-color: var(--g3-accent);
  border-radius: 50%;
  animation: g3-spin 0.8s linear infinite;
}

@keyframes g3-spin {
  to {
    transform: rotate(360deg);
  }
}

.gis-geology-no-geometry {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 12;
  max-width: calc(100% - 32px);
  padding: 9px 14px;
  border: 1px dashed var(--g3-border);
  border-radius: 8px;
  background: var(--g3-panel);
  color: var(--g3-text-dim);
  font-size: 12px;
  line-height: 1.6;
  text-align: center;
  transform: translate(-50%, -50%);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  pointer-events: none;
}

.gis-geology-hint {
  position: absolute;
  bottom: 66px;
  left: 12px;
  z-index: 8;
  display: none;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 6px;
  background: rgba(5, 11, 22, 0.42);
  color: var(--g3-text-faint);
  font-size: 10px;
  line-height: 1.2;
  pointer-events: none;
}

.gis-geology-shell.is-light .gis-geology-hint {
  background: rgba(255, 255, 255, 0.55);
}

.gis-geology-hint i {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.6;
}

@media (min-width: 1180px) {
  .gis-geology-hint {
    display: flex;
  }
}

/* ---------------- 错误态 ---------------- */

.gis-geology-error {
  position: absolute;
  inset: 0;
  z-index: 15;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 86px 18px 24px;
  overflow-y: auto;
  background:
    radial-gradient(ellipse 60% 46% at 50% 34%, rgba(244, 63, 94, 0.08), transparent 62%),
    var(--g3-bg);
}

.g3-error-inner {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  width: min(100%, 520px);
  padding: 22px 22px 18px;
  border: 1px solid var(--g3-danger-border);
  border-radius: 14px;
  background: var(--g3-panel-solid);
  box-shadow: var(--g3-shadow);
  text-align: center;
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.state-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 46px;
  height: 46px;
  border-radius: 12px;
}

.state-icon--error {
  border: 1px solid var(--g3-danger-border);
  background: var(--g3-danger-bg);
  color: var(--g3-danger);
}

.state-title {
  color: var(--g3-text);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.4;
}

.state-desc {
  margin: 0;
  color: var(--g3-text-dim);
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.state-meta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 100%;
  padding: 4px 9px;
  border-radius: 6px;
  background: var(--g3-panel-inset);
  font-size: 11px;
}

.state-meta-key {
  flex-shrink: 0;
  color: var(--g3-text-faint);
}

.state-meta-val {
  max-width: 280px;
  overflow: hidden;
  color: var(--g3-text);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.state-url {
  max-width: 100%;
  padding: 5px 9px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 6px;
  background: var(--g3-panel-inset);
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 10px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.state-actions {
  margin-top: 6px;
}

.state-hint {
  color: var(--g3-text-faint);
  font-size: 10px;
  line-height: 1.6;
}

/* ---------------- 控制面板 ---------------- */

.gis-geology-panel {
  position: absolute;
  top: 64px;
  right: 12px;
  z-index: 32;
  display: flex;
  flex-direction: column;
  width: 304px;
  max-height: calc(100% - 76px);
  overflow: hidden;
  border: 1px solid var(--g3-border);
  border-radius: 12px;
  background: var(--g3-panel);
  box-shadow: var(--g3-shadow);
  color: var(--g3-text);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.g3-panel-head {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--g3-border-soft);
  background: linear-gradient(180deg, rgba(34, 211, 238, 0.06), transparent);
}

.g3-panel-heading {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.g3-panel-eyebrow {
  color: var(--g3-accent);
  font-size: 8.5px;
  font-weight: 700;
  letter-spacing: 0.16em;
}

.g3-panel-title {
  color: var(--g3-text);
  font-size: 13px;
  font-weight: 700;
  line-height: 1.4;
}

.g3-panel-count {
  flex-shrink: 0;
  padding: 3px 7px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 5px;
  background: var(--g3-panel-inset);
  color: var(--g3-text-dim);
  font-family: var(--g3-mono);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.g3-panel-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px 12px;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-color: var(--g3-border) transparent;
  scrollbar-width: thin;
}

.g3-panel-body::-webkit-scrollbar {
  width: 6px;
}

.g3-panel-body::-webkit-scrollbar-thumb {
  border-radius: 3px;
  background: var(--g3-border);
}

.g3-panel-body::-webkit-scrollbar-track {
  background: transparent;
}

.g3-section {
  padding: 9px 0;
  border-bottom: 1px dashed var(--g3-border-soft);
}

.g3-section:last-child {
  padding-bottom: 2px;
  border-bottom: none;
}

.g3-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 20px;
  margin-bottom: 6px;
}

.g3-section-title {
  color: var(--g3-text);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  line-height: 1.4;
}

.g3-section-hint {
  color: var(--g3-text-faint);
  font-size: 9.5px;
  white-space: nowrap;
}

.g3-value {
  color: var(--g3-accent);
  font-family: var(--g3-mono);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}

.g3-mode-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.g3-mode-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-width: 0;
  height: 34px;
  padding: 0 7px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 8px;
  background: var(--g3-btn-bg);
  color: var(--g3-text-dim);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, color 0.16s ease;
}

.g3-mode-btn:hover:not(:disabled) {
  border-color: var(--g3-border-strong);
  color: var(--g3-text);
}

.g3-mode-btn.is-active {
  border-color: var(--g3-border-strong);
  background: var(--g3-accent-soft);
  color: var(--g3-text);
  box-shadow: inset 0 0 0 1px var(--g3-accent-soft);
}

.g3-mode-btn.is-active svg {
  color: var(--g3-accent);
}

.g3-mode-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.g3-mode-btn:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 1px;
}

.g3-mode-cn {
  overflow: hidden;
  text-overflow: ellipsis;
}

.g3-mode-code {
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 9px;
  font-weight: 500;
  letter-spacing: 0.02em;
}

.g3-mode-btn.is-active .g3-mode-code {
  color: var(--g3-accent);
}

.g3-mode-note {
  margin: 7px 0 0;
  color: var(--g3-text-faint);
  font-size: 10px;
  line-height: 1.65;
}

.g3-note {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin: 4px 0 6px;
  padding: 7px 9px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 8px;
  background: var(--g3-accent-soft);
  color: var(--g3-text-dim);
  font-size: 10px;
  line-height: 1.6;
}

.g3-note svg {
  flex-shrink: 0;
  margin-top: 1px;
  color: var(--g3-accent);
}

.g3-warnings {
  margin: 4px 0 6px;
  padding: 8px 9px;
  border: 1px solid var(--g3-warn-border);
  border-radius: 8px;
  background: var(--g3-warn-bg);
}

.g3-warnings-head {
  margin-bottom: 4px;
}

.g3-warnings-title {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--g3-warn-text);
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1.4;
}

.g3-warning-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 116px;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}

.g3-warning-item {
  position: relative;
  padding-left: 9px;
  color: var(--g3-warn-text);
  font-size: 10px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.g3-warning-item::before {
  content: '';
  position: absolute;
  top: 0.58em;
  left: 0;
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.8;
}

/* 滑块 */

.g3-range {
  width: 100%;
  height: 18px;
  margin: 0;
  padding: 0;
  border: none;
  outline: none;
  background: transparent;
  accent-color: var(--g3-accent);
  cursor: pointer;
  -webkit-appearance: none;
  appearance: none;
}

.g3-range:focus-visible {
  border-radius: 4px;
  outline: 2px solid var(--g3-accent);
  outline-offset: 2px;
}

.g3-range::-webkit-slider-runnable-track {
  height: 4px;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--g3-accent), var(--g3-accent-soft-2));
}

.g3-range::-moz-range-track {
  height: 4px;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--g3-accent), var(--g3-accent-soft-2));
}

.g3-range::-webkit-slider-thumb {
  width: 13px;
  height: 13px;
  margin-top: -4.5px;
  border: 2px solid var(--g3-bg);
  border-radius: 50%;
  background: var(--g3-accent);
  box-shadow: 0 0 0 1px var(--g3-border-strong), 0 2px 6px rgba(0, 0, 0, 0.35);
  cursor: grab;
  -webkit-appearance: none;
  appearance: none;
}

.g3-range::-moz-range-thumb {
  width: 10px;
  height: 10px;
  border: 2px solid var(--g3-bg);
  border-radius: 50%;
  background: var(--g3-accent);
  box-shadow: 0 0 0 1px var(--g3-border-strong);
  cursor: grab;
}

.g3-range:active::-webkit-slider-thumb {
  cursor: grabbing;
}

.g3-range--small {
  height: 16px;
}

.g3-range--small::-webkit-slider-runnable-track {
  height: 3px;
  background: rgba(148, 163, 184, 0.26);
}

.g3-range--small::-moz-range-track {
  height: 3px;
  background: rgba(148, 163, 184, 0.26);
}

.g3-range--small::-webkit-slider-thumb {
  width: 11px;
  height: 11px;
  margin-top: -4px;
}

.g3-range--small::-moz-range-thumb {
  width: 8px;
  height: 8px;
}

.g3-range-scale {
  display: flex;
  justify-content: space-between;
  margin-top: -2px;
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 8.5px;
  line-height: 1.2;
}

.g3-range-desc {
  margin: 6px 0 0;
  color: var(--g3-text-faint);
  font-size: 10px;
  line-height: 1.6;
}

.g3-range-desc code {
  color: var(--g3-text-dim);
  font-size: 9.5px;
}

/* 地层列表 */

.g3-empty-list {
  padding: 10px;
  border: 1px dashed var(--g3-border-soft);
  border-radius: 8px;
  color: var(--g3-text-faint);
  font-size: 10px;
  line-height: 1.6;
  text-align: center;
}

.g3-strata {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.g3-stratum {
  padding: 8px 8px 7px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 9px;
  background: var(--g3-panel-inset);
  transition: border-color 0.16s ease, opacity 0.16s ease, background 0.16s ease;
}

.g3-stratum:hover {
  border-color: var(--g3-border);
}

.g3-stratum.is-hidden {
  opacity: 0.58;
}

.g3-stratum.is-degraded {
  border-color: var(--g3-warn-border);
}

.g3-stratum.is-failed {
  border-color: var(--g3-danger-border);
}

.g3-stratum-main {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.g3-stratum-check {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 7px;
  min-width: 0;
  margin: 0;
  cursor: pointer;
}

.g3-panel-head-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.g3-panel-collapse-btn {
  padding: 2px 6px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 5px;
  background: transparent;
  color: var(--g3-text-dim);
  font-size: 10px;
  cursor: pointer;
}

.g3-panel-collapse-btn:hover {
  color: var(--g3-text);
  border-color: var(--g3-border-strong);
}

.g3-panel-expand-pill {
  position: absolute;
  top: 64px;
  right: 12px;
  z-index: 32;
  padding: 6px 12px;
  border: 1px solid var(--g3-border);
  border-radius: 999px;
  background: var(--g3-panel);
  color: var(--g3-text);
  font-size: 12px;
  font-weight: 600;
  box-shadow: var(--g3-shadow);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  cursor: pointer;
}

.gis-geology-shell.is-panel-collapsed .gis-geology-toolbar {
  max-width: calc(100% - 24px);
}

.gis-geology-shell.is-panel-collapsed .gis-geology-pick {
  width: min(420px, calc(100% - 24px));
}

.g3-check-input {
  flex-shrink: 0;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--g3-accent);
  cursor: pointer;
}

.g3-check-input:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 1px;
}

.g3-swatch {
  display: inline-block;
  flex-shrink: 0;
  width: 14px;
  height: 14px;
  border: 1px solid rgba(255, 255, 255, 0.35);
  border-radius: 4px;
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.18);
}

.gis-geology-shell.is-light .g3-swatch {
  border-color: rgba(15, 23, 42, 0.25);
}

.g3-swatch--xs {
  width: 9px;
  height: 9px;
  border-radius: 2px;
}

.g3-swatch--pick {
  width: 11px;
  height: 11px;
  margin-left: 6px;
  border-radius: 3px;
  vertical-align: -1px;
}

.g3-stratum-names {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.g3-stratum-name {
  overflow: hidden;
  color: var(--g3-text);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.g3-stratum-code {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow: hidden;
  color: var(--g3-text-faint);
  font-size: 9.5px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.g3-stratum-code code {
  color: var(--g3-text-dim);
  font-size: 9.5px;
}

.g3-dot-sep {
  opacity: 0.6;
}

.g3-badge {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 5px;
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.01em;
  line-height: 1;
  white-space: nowrap;
}

.g3-badge--ok {
  border-color: var(--g3-ok-border);
  background: var(--g3-ok-bg);
  color: var(--g3-ok);
}

.g3-badge--warn {
  border-color: var(--g3-warn-border);
  background: var(--g3-warn-bg);
  color: var(--g3-warn-text);
}

.g3-badge--danger {
  border-color: var(--g3-danger-border);
  background: var(--g3-danger-bg);
  color: var(--g3-danger);
}

.g3-badge--muted {
  border-color: var(--g3-border-soft);
  background: var(--g3-panel-inset);
  color: var(--g3-text-faint);
}

.g3-peel-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
  margin-top: 7px;
}

.g3-peel-btn {
  padding: 0 4px;
  font-size: 10px;
  white-space: nowrap;
}

.g3-peel-btn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.g3-solo-btn {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  height: 18px;
  padding: 0 5px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 5px;
  background: var(--g3-btn-bg);
  color: var(--g3-text-faint);
  font: inherit;
  font-size: 9px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 0.14s ease, background 0.14s ease, color 0.14s ease;
}

.g3-solo-btn:hover {
  border-color: var(--g3-border-strong);
  color: var(--g3-text);
}

.g3-solo-btn.is-active {
  border-color: var(--g3-border-strong);
  background: var(--g3-accent-soft);
  color: var(--g3-accent);
}

.g3-stratum-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  margin: 5px 0 0 20px;
  color: var(--g3-text-faint);
  font-size: 9.5px;
  line-height: 1.5;
}

.g3-stratum-meta b {
  color: var(--g3-text-dim);
  font-weight: 600;
}

.g3-meta-ok {
  color: var(--g3-ok);
}

.g3-meta-fallback {
  color: var(--g3-warn);
}

.g3-stratum-rule {
  flex: 1 1 100%;
  min-width: 0;
  overflow: hidden;
  color: var(--g3-text-faint);
  font-size: 9px;
  opacity: 0.85;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.g3-stratum-degrade,
.g3-stratum-fail {
  margin: 5px 0 0 20px;
  font-size: 9.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.g3-stratum-degrade {
  color: var(--g3-warn-text);
}

.g3-stratum-fail {
  color: var(--g3-danger);
}

.g3-opacity-row {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 6px 0 0 20px;
}

.g3-opacity-label {
  flex-shrink: 0;
  color: var(--g3-text-faint);
  font-size: 9.5px;
  white-space: nowrap;
}

.g3-opacity-row .g3-range {
  flex: 1 1 auto;
  min-width: 0;
}

.g3-opacity-value {
  flex-shrink: 0;
  width: 27px;
  color: var(--g3-text-dim);
  font-family: var(--g3-mono);
  font-size: 9.5px;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.g3-inline-btn {
  height: 28px;
  margin-top: 8px;
  padding: 0 10px;
  border: 1px solid var(--g3-border);
  border-radius: 7px;
  background: var(--g3-btn-bg);
  color: var(--g3-text-dim);
  font: inherit;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, color 0.16s ease;
}

.g3-inline-btn:hover {
  border-color: var(--g3-border-strong);
  background: var(--g3-btn-hover);
  color: var(--g3-text);
}

.g3-inline-btn:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 1px;
}

.g3-meta-grid {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 5px 10px;
  align-items: baseline;
  font-size: 10px;
  line-height: 1.5;
}

.g3-meta-key {
  color: var(--g3-text-faint);
  white-space: nowrap;
}

.g3-meta-val {
  color: var(--g3-text-dim);
  overflow-wrap: anywhere;
}

/* ---------------- 属性弹窗 ---------------- */

.gis-geology-pick {
  position: absolute;
  bottom: 66px;
  left: 12px;
  z-index: 34;
  display: flex;
  flex-direction: column;
  width: min(390px, calc(100% - 344px));
  max-height: min(440px, calc(100% - 204px));
  overflow: hidden;
  border: 1px solid var(--g3-border-strong);
  border-radius: 12px;
  background: var(--g3-panel-solid);
  box-shadow: var(--g3-shadow);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.g3-pick-head {
  display: flex;
  flex-shrink: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 11px 9px 12px;
  border-bottom: 1px solid var(--g3-border-soft);
  background: linear-gradient(180deg, rgba(34, 211, 238, 0.07), transparent);
}

.g3-pick-heading {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.g3-pick-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--g3-text-faint);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.g3-pick-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.3);
}

.g3-pick-title {
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--g3-text);
  font-size: 14px;
  font-weight: 700;
  line-height: 1.3;
}

.g3-pick-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  color: var(--g3-text-dim);
  font-size: 10px;
  line-height: 1.5;
}

.g3-pick-sub code {
  color: var(--g3-accent);
  font-size: 10px;
  font-weight: 600;
}

.g3-pick-sub-sep {
  color: var(--g3-text-faint);
  opacity: 0.7;
}

.g3-pick-close {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--g3-text-dim);
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, color 0.16s ease;
}

.g3-pick-close:hover {
  border-color: var(--g3-border-soft);
  background: var(--g3-btn-hover);
  color: var(--g3-text);
}

.g3-pick-close:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 1px;
}

.g3-pick-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 12px 12px;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-color: var(--g3-border) transparent;
  scrollbar-width: thin;
}

.g3-pick-body::-webkit-scrollbar {
  width: 6px;
}

.g3-pick-body::-webkit-scrollbar-thumb {
  border-radius: 3px;
  background: var(--g3-border);
}

.g3-pick-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 7px 10px;
  margin: 0;
}

.g3-pick-field {
  min-width: 0;
}

.g3-pick-field--wide {
  grid-column: 1 / -1;
}

.g3-pick-field dt {
  margin: 0 0 1px;
  color: var(--g3-text-faint);
  font-size: 9px;
  letter-spacing: 0.03em;
  line-height: 1.4;
}

.g3-pick-field dd {
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--g3-text);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  line-height: 1.45;
}

.g3-pick-field dd code {
  color: var(--g3-accent);
  font-family: var(--g3-mono);
  font-size: 10.5px;
}

.g3-unit {
  margin-left: 1px;
  color: var(--g3-text-faint);
  font-size: 9px;
  font-weight: 500;
}

.g3-pick-style {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 8px 9px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 9px;
  background: var(--g3-panel-inset);
}

.g3-pick-style-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 20px;
  font-size: 10px;
}

.g3-pick-key {
  flex-shrink: 0;
  color: var(--g3-text-faint);
}

.g3-pick-pill {
  display: inline-flex;
  align-items: center;
  min-height: 19px;
  padding: 1px 7px;
  border: 1px solid var(--g3-border-soft);
  border-radius: 5px;
  background: var(--g3-btn-bg);
  color: var(--g3-text-dim);
  font-size: 9.5px;
  font-weight: 600;
  line-height: 1.35;
  text-align: right;
}

.g3-pick-pill.is-ok {
  border-color: var(--g3-ok-border);
  background: var(--g3-ok-bg);
  color: var(--g3-ok);
}

.g3-pick-pill.is-fallback {
  border-color: var(--g3-warn-border);
  background: var(--g3-warn-bg);
  color: var(--g3-warn-text);
}

.g3-pick-color {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.g3-pick-color code {
  color: var(--g3-text-dim);
  font-family: var(--g3-mono);
  font-size: 10px;
}

.g3-pick-degraded {
  display: flex;
  align-items: flex-start;
  gap: 5px;
  padding: 5px 6px;
  border-radius: 6px;
  background: var(--g3-warn-bg);
  color: var(--g3-warn-text);
  font-size: 9.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.g3-pick-degraded svg {
  flex-shrink: 0;
  margin-top: 1px;
}

.g3-pick-rule {
  margin: 1px 0 0;
  padding-top: 5px;
  border-top: 1px dashed var(--g3-border-soft);
  color: var(--g3-text-faint);
  font-size: 9.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.g3-pick-layer {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 9px;
  border-top: 1px dashed var(--g3-border-soft);
}

.g3-pick-layer-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.g3-pick-layer-name {
  color: var(--g3-text);
  font-size: 11px;
  font-weight: 700;
}

.g3-pick-layer-code {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--g3-accent-soft);
  color: var(--g3-accent);
  font-family: var(--g3-mono);
  font-size: 9.5px;
}

.g3-pick-desc {
  margin: 0;
  color: var(--g3-text-dim);
  font-size: 10px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.g3-pick-hole-list {
  padding-top: 9px;
  border-top: 1px dashed var(--g3-border-soft);
}

.g3-pick-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 5px;
  color: var(--g3-text-dim);
  font-size: 10px;
  font-weight: 700;
}

.g3-pick-list-head b {
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 9.5px;
  font-weight: 600;
}

.g3-pick-hole-items {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.g3-pick-hole-item {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 4px 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  color: var(--g3-text-dim);
  font-size: 10px;
  line-height: 1.4;
}

.g3-pick-hole-item.is-selected {
  border-color: var(--g3-border-strong);
  background: var(--g3-accent-soft);
  color: var(--g3-text);
}

.g3-pick-hole-seq {
  flex-shrink: 0;
  width: 22px;
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 9px;
}

.g3-pick-hole-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.g3-pick-hole-name em {
  margin-left: 4px;
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 9px;
  font-style: normal;
}

.g3-pick-hole-depth {
  flex-shrink: 0;
  color: var(--g3-text-faint);
  font-family: var(--g3-mono);
  font-size: 9px;
  font-variant-numeric: tabular-nums;
}

.g3-pick-hole-depth i {
  margin-left: 1px;
  font-style: normal;
  opacity: 0.7;
}

/* ---------------- 底部工具条 ---------------- */

.gis-geology-toolbar {
  position: absolute;
  bottom: 12px;
  left: 12px;
  z-index: 26;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  max-width: calc(100% - 332px);
  padding: 5px;
  border: 1px solid var(--g3-border);
  border-radius: 12px;
  background: var(--g3-panel);
  box-shadow: var(--g3-shadow);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
}

.g3-tool-btn,
.g3-tool-check {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  padding: 0 9px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--g3-text-dim);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, color 0.16s ease;
}

.g3-tool-btn:hover,
.g3-tool-check:hover {
  border-color: var(--g3-border-soft);
  background: var(--g3-btn-hover);
  color: var(--g3-text);
}

.g3-tool-btn.is-active,
.g3-tool-check.is-active {
  border-color: var(--g3-border-strong);
  background: var(--g3-accent-soft);
  color: var(--g3-accent);
}

.g3-tool-btn:focus-visible,
.g3-tool-check:focus-visible {
  outline: 2px solid var(--g3-accent);
  outline-offset: 1px;
}

.g3-tool-btn svg,
.g3-tool-check svg {
  flex-shrink: 0;
}

.g3-tool-check {
  margin: 0;
  user-select: none;
}

.g3-tool-check-input {
  flex-shrink: 0;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--g3-accent);
  cursor: pointer;
}

.g3-tool-divider {
  width: 1px;
  height: 16px;
  margin: 0 1px;
  background: var(--g3-border);
}

/* ---------------- 响应式：≤860px 面板移至舞台下方 ---------------- */

@container (max-width: 860px) {
  .gis-geology-toolbar {
    max-width: calc(100% - 24px);
  }
}

@media (max-width: 860px) {
  .gis-geology-toolbar {
    max-width: calc(100% - 24px);
  }

  .gis-geology-shell {
    display: flex;
    flex-direction: column;
    min-height: 480px;
  }

  .gis-geology-stage {
    position: relative;
    inset: auto;
    flex: 1 1 auto;
    min-height: 280px;
  }

  .gis-geology-panel {
    position: relative;
    top: auto;
    right: auto;
    flex: 0 1 auto;
    width: auto;
    max-height: 46%;
    margin: 0 8px 8px;
    border-radius: 11px;
  }

  .gis-geology-topbar {
    top: 8px;
    right: 8px;
    left: 8px;
    gap: 6px;
    max-width: none;
  }

  .gis-geology-brand {
    max-width: 100%;
  }

  .gis-geology-layer-picker {
    width: 100%;
  }

  .gis-geology-layer-picker .gis-geology-select {
    flex: 1 1 auto;
    max-width: none;
  }

  .gis-geology-hud {
    display: none;
  }

  .gis-geology-toolbar {
    right: 8px;
    bottom: 8px;
    left: 8px;
    gap: 3px;
    max-width: none;
    padding: 5px;
  }

  .g3-tool-btn,
  .g3-tool-check {
    height: 27px;
    padding: 0 7px;
    gap: 4px;
    font-size: 10px;
  }

  .gis-geology-hint {
    display: none !important;
  }

  .gis-geology-pick {
    top: 92px;
    right: 8px;
    bottom: auto;
    left: 8px;
    width: auto;
    max-height: calc(100% - 164px);
  }

  .gis-geology-error {
    padding: 84px 12px 16px;
  }

  .g3-error-inner {
    padding: 18px 14px 14px;
  }
}

@media (max-width: 520px) {
  .gis-geology-shell {
    min-height: 500px;
  }

  .gis-geology-stage {
    min-height: 300px;
  }

  .gis-geology-brand {
    gap: 8px;
    padding: 6px 9px 6px 7px;
  }

  .brand-mark {
    width: 26px;
    height: 26px;
    border-radius: 7px;
  }

  .brand-title {
    font-size: 11.5px;
  }

  .brand-sub {
    gap: 3px;
    font-size: 8px;
  }

  .gis-geology-layer-picker {
    padding: 4px 6px 4px 8px;
  }

  .layer-picker-label {
    font-size: 9px;
  }

  .g3-panel-head {
    padding: 8px 10px;
  }

  .g3-panel-body {
    padding: 8px 10px 10px;
  }

  .g3-pick-body {
    padding: 9px 10px 11px;
  }

  .g3-error-inner {
    padding: 16px 12px 12px;
  }

  .state-meta-val {
    max-width: 190px;
  }

  .gis-geology-loading {
    padding: 8px 11px;
    font-size: 11px;
  }
}

@media (max-width: 380px) {
  .g3-tool-btn span,
  .g3-tool-check span {
    display: none;
  }

  .g3-mode-code {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .gis-spinner {
    animation-duration: 1.8s;
  }

  .g3-tool-btn,
  .g3-tool-check,
  .g3-mode-btn,
  .g3-pick-close,
  .g3-inline-btn,
  .g3-stratum,
  .gis-geology-action-btn {
    transition: none;
  }
}
</style>
