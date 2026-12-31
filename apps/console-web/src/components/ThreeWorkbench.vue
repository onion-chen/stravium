<script setup lang="ts">
/**
 * v1.6 Three.js 预览工作台
 *
 * - 从 WorkbenchLayerItem[] 中筛选 visible !== false && serviceType === 'three_model' 的图层
 * - 支持 .glb / .gltf / .obj / .fbx / .stl / .ply（按 URL pathname 扩展名，忽略 query/hash）
 * - OrbitControls 交互、自动居中/相机适配、主题联动、网格/坐标轴/线框/自动旋转
 * - glTF 动画（AnimationMixer）与模型统计 HUD（顶点/三角面/网格/动画）
 * - 只读、无副作用；卸载/切换时释放 GPU 资源；异步加载带竞态保护
 *
 * 说明：focusBbox 为三引擎统一 props 的一部分；Three.js 预览按模型自身包围盒取景，
 * 不依赖地理坐标，因此这里仅接收并记录，不参与相机计算。
 */
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import type { BboxTuple } from '@/types/domain'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { useTheme } from '@/composables/useTheme'
import { hasModifierKey, isEditableTarget } from '@/utils/shortcuts'
import { toAbsoluteUrl } from '@/utils/format'
import {
  THREE_MODEL_FORMATS_LABEL,
  buildUnsupportedFormatMessage,
  centerModelAtOrigin,
  computeCameraFit,
  createEmptyStats,
  detectModelFormat,
  disposeObject3D,
  loadThreeModel,
  niceGridSize,
  resolveThreeModelError,
  type ThreeModelBounds,
  type ThreeModelErrorCode,
  type ThreeModelFormat,
  type ThreeModelLoadResult,
  type ThreeModelStats,
} from '@/utils/threeModel'

const props = withDefaults(
  defineProps<{
    layers?: WorkbenchLayerItem[]
    focusBbox?: BboxTuple | null
    height?: string
    /** 空态是否显示「切回 OpenLayers」按钮：仅能处理 switch-open-layers 事件的调用方（如图层预览）开启 */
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
}>()

const { isLight } = useTheme()

interface ThreeThemePalette {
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

/** 深色主题（与 Cesium/OpenLayers 工作台同一套深空底色） */
const THEME_DARK: ThreeThemePalette = {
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

/** 浅色主题（白底浅蓝网格） */
const THEME_LIGHT: ThreeThemePalette = {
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

const statsCollapsed = ref(false)
const CAMERA_DIRECTION = new THREE.Vector3(0.95, 0.72, 1.25).normalize()
type ThreeCameraPreset = 'iso' | 'front' | 'top' | 'side'
const CAMERA_PRESETS: Record<ThreeCameraPreset, THREE.Vector3> = {
  iso: CAMERA_DIRECTION.clone(),
  front: new THREE.Vector3(0, 0, 1),
  top: new THREE.Vector3(0, 1, 0.001).normalize(),
  side: new THREE.Vector3(1, 0, 0),
}
const GRID_DIVISIONS = 20
const ANIMATION_AUTO_ROTATE_SPEED = 1.8
const WEBGL_ERROR_MESSAGE = '当前浏览器不支持三维图形渲染（WebGL 不可用），请检查浏览器图形加速设置后重试。'
const DURATION_TEXT = (seconds: number): string => {
  const value = Number.isFinite(seconds) && seconds > 0 ? seconds : 0
  return `${value >= 10 ? value.toFixed(1) : value.toFixed(2)}s`
}
const formatsLabel = THREE_MODEL_FORMATS_LABEL

const shellRef = ref<HTMLDivElement | null>(null)
const viewportRef = ref<HTMLDivElement | null>(null)
// 同一页面可能挂载多个工作台实例：用 useId 生成唯一 label/select 关联 id
const modelSelectId = `gis-three-model-select-${useId()}`

const ready = ref(false)
const loading = ref(false)
const loadProgress = ref<number | null>(null)
const error = ref('')
const errorCode = ref<ThreeModelErrorCode | ''>('')
const loadedFormat = ref<ThreeModelFormat | ''>('')
const stats = ref<ThreeModelStats>(createEmptyStats())
const animationNames = ref<string[]>([])
const animationDurations = ref<number[]>([])
const currentAnimationIndex = ref(0)
const animationPlaying = ref(false)
const autoRotate = ref(false)
const wireframe = ref(false)
const showGrid = ref(true)
const showAxes = ref(true)
const selectedKey = ref('')

/* ---------------- 图层选择 ---------------- */

function layerKey(layer: WorkbenchLayerItem): string {
  const slug = typeof layer.slug === 'string' ? layer.slug.trim() : ''
  return slug || String(layer.id ?? '')
}

function layerLabel(layer: WorkbenchLayerItem): string {
  const name = typeof layer.name === 'string' ? layer.name.trim() : ''
  return name || layerKey(layer) || '未命名模型'
}

const hasAnyModelLayers = computed(() =>
  (props.layers || []).some((layer) => Boolean(layer) && layer.serviceType === 'three_model'),
)

const modelLayers = computed<WorkbenchLayerItem[]>(() =>
  (props.layers || []).filter(
    (layer) => Boolean(layer) && layer.visible !== false && layer.serviceType === 'three_model',
  ),
)

const hasModelLayers = computed(() => modelLayers.value.length > 0)

const activeLayer = computed<WorkbenchLayerItem | null>(() => {
  const list = modelLayers.value
  if (list.length === 0) return null
  return list.find((layer) => layerKey(layer) === selectedKey.value) || list[0]
})

const activeLayerKey = computed(() => (activeLayer.value ? layerKey(activeLayer.value) : ''))
const activeLayerName = computed(() =>
  activeLayer.value ? layerLabel(activeLayer.value) : '',
)
const activeLayerUrl = computed(() => {
  const raw = activeLayer.value?.serviceUrl
  return typeof raw === 'string' ? raw.trim() : ''
})
const activeAbsoluteUrl = computed(() => {
  if (!activeLayerUrl.value) return ''
  try {
    return toAbsoluteUrl(activeLayerUrl.value)
  } catch {
    return activeLayerUrl.value
  }
})

/** 只有选中图层/URL/版本真正变化时才重新加载，避免父组件重渲染导致模型抖动 */
const loadSignature = computed(() => {
  const layer = activeLayer.value
  if (!layer) return ''
  return JSON.stringify([activeLayerKey.value, activeLayerUrl.value, layer.styleVersion ?? ''])
})

watch(
  modelLayers,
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

/* ---------------- 展示计算 ---------------- */

const animationNamesText = computed(() =>
  animationNames.value.length > 0 ? animationNames.value.join(' / ') : '无',
)

const currentAnimationName = computed(() => {
  if (animationNames.value.length === 0) return loading.value ? '加载中…' : '无动画'
  return animationNames.value[currentAnimationIndex.value] ?? animationNames.value[0] ?? '无动画'
})

const currentAnimationDuration = computed(
  () => animationDurations.value[currentAnimationIndex.value] ?? 0,
)

const animationToggleLabel = computed(() => (animationPlaying.value ? '暂停动画' : '播放动画'))

const errorTitle = computed(() => {
  switch (errorCode.value) {
    case 'unsupported-format':
      return '暂不支持该模型格式'
    case 'empty-url':
      return '缺少模型服务地址'
    case 'webgl':
      return '无法初始化 3D 渲染'
    case 'http-404':
      return '模型文件不存在'
    case 'parse':
    case 'draco':
    case 'ktx2':
      return '模型解析失败'
    default:
      return '模型加载失败'
  }
})

/* ---------------- Three.js 运行时（非响应式，避免代理 Three 对象） ---------------- */

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let controls: OrbitControls | null = null
let modelRoot: THREE.Group | null = null
let currentBounds: ThreeModelBounds | null = null
let gridHelper: THREE.GridHelper | null = null
let axesHelper: THREE.AxesHelper | null = null
let hemiLight: THREE.HemisphereLight | null = null
let dirLight: THREE.DirectionalLight | null = null
let ambientLight: THREE.AmbientLight | null = null
let mixer: THREE.AnimationMixer | null = null
let animationClips: THREE.AnimationClip[] = []
let currentAction: THREE.AnimationAction | null = null
let wireframeOriginals = new WeakMap<THREE.Material, boolean>()

let resizeObserver: ResizeObserver | null = null
let viewportAbort: AbortController | null = null
let rafId = 0
let lastFrameTime = 0
let loadSeq = 0
let sceneReady = false
let sceneMounted = false
let unmounted = false

function currentPalette(): ThreeThemePalette {
  return isLight.value ? THEME_LIGHT : THEME_DARK
}

function renderNow(): void {
  if (renderer && scene && camera) {
    try {
      renderer.render(scene, camera)
    } catch {
      // 渲染异常不向上抛出（避免未捕获异常）；下一帧/重试会重新渲染
    }
  }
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
  const shellRect = shellRef.value?.getBoundingClientRect()
  const shellWidth = shellRect?.width ?? 0
  const shellHeight = shellRect?.height ?? 0
  return {
    width: shellWidth > 1 ? Math.round(shellWidth) : 640,
    height: shellHeight > 1 ? Math.round(shellHeight) : 400,
  }
}

/** 尺寸变化只更新 camera.aspect 与 renderer 尺寸，不重置视角/相机位置 */
function handleResize(): void {
  if (unmounted || !renderer || !camera) return
  const { width, height } = measureViewport()
  if (width < 1 || height < 1) return
  renderer.setSize(width, height, false)
  camera.aspect = width / height
  camera.updateProjectionMatrix()
  renderNow()
}

function bindViewportSize(host: HTMLElement): void {
  try {
    resizeObserver = new ResizeObserver(() => handleResize())
    resizeObserver.observe(host)
  } catch {
    resizeObserver = null
  }
  window.addEventListener('resize', handleResize)
}

/**
 * 指针/滚轮/触摸事件在预览区域内不冒泡到页面。
 *
 * OrbitControls（r188）把 pointerdown 监听挂在 canvas 上，但 pointermove/pointerup
 * 是在 pointerdown 时动态挂到 ownerDocument 上的；如果直接在预览祖先节点拦住
 * move/up 的冒泡，旋转拖拽就会失效。因此这里对 move/up 先手动转发给
 * OrbitControls 的处理器（释放 pointer capture、更新旋转/缩放惯性），再阻止冒泡；
 * 若未来版本内部处理器改名，则退回为不拦截 move/up，保证交互不失效。
 * 右键菜单与拖拽选择也被阻止，避免与平移手势冲突。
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
  for (const name of ['click'] as const) {
    host.addEventListener(name, stop, { signal })
  }
  host.addEventListener(
    'dblclick',
    (event: Event) => {
      event.stopPropagation()
      if (ready.value) resetView()
    },
    { signal },
  )
  for (const name of ['touchstart', 'touchmove', 'touchend', 'touchcancel'] as const) {
    host.addEventListener(name, stop, { signal, passive: true })
  }
  host.addEventListener('wheel', stop, { signal, passive: true })
  host.addEventListener('contextmenu', block, { signal })
  host.addEventListener('dragstart', block, { signal })
}

/* ---------------- 场景初始化 / 主题 / 辅助对象 ---------------- */

function initScene(): void {
  if (sceneReady || unmounted || !viewportRef.value) return
  const host = viewportRef.value
  const palette = currentPalette()
  try {
    const rendererInstance = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: 'high-performance',
      // 便于测试读取 canvas 像素（截图 / toDataURL），也便于用户保存当前画面
      preserveDrawingBuffer: true,
    })
    rendererInstance.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    rendererInstance.setClearColor(new THREE.Color(palette.background), 1)
    rendererInstance.toneMapping = THREE.ACESFilmicToneMapping
    rendererInstance.toneMappingExposure = palette.exposure
    rendererInstance.domElement.classList.add('gis-three-canvas')
    rendererInstance.domElement.dataset.threeCanvas = 'true'
    rendererInstance.domElement.setAttribute('aria-hidden', 'true')
    host.appendChild(rendererInstance.domElement)
    renderer = rendererInstance

    const { width, height } = measureViewport()
    rendererInstance.setSize(width, height, false)

    const sceneInstance = new THREE.Scene()
    sceneInstance.background = new THREE.Color(palette.background)
    scene = sceneInstance

    camera = new THREE.PerspectiveCamera(45, width / height, 0.01, 1000)
    // 模型加载前的占位机位；加载完成后由 frameCamera() 按模型尺寸适配
    camera.position.set(3, 2.2, 3.8)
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
    controlsInstance.autoRotateSpeed = ANIMATION_AUTO_ROTATE_SPEED
    controlsInstance.minDistance = 0.01
    controlsInstance.maxDistance = 1000
    controlsInstance.target.set(0, 0, 0)
    controlsInstance.update()
    controls = controlsInstance

    bindViewportIsolation(host, controlsInstance)
    bindViewportSize(host)

    sceneReady = true
    startLoop()
    applyTheme()
  } catch {
    teardownScene()
    error.value = WEBGL_ERROR_MESSAGE
    errorCode.value = 'webgl'
    ready.value = false
    loading.value = false
  }
}

function disposeHelper(helper: THREE.Object3D): void {
  helper.removeFromParent()
  helper.traverse((object) => {
    const line = object as THREE.LineSegments
    try {
      line.geometry?.dispose()
    } catch {
      // ignore
    }
    const material = line.material as THREE.Material | THREE.Material[] | undefined
    if (Array.isArray(material)) {
      for (const item of material) {
        try {
          item?.dispose()
        } catch {
          // ignore
        }
      }
    } else if (material) {
      try {
        material.dispose()
      } catch {
        // ignore
      }
    }
  })
}

function clearHelpers(): void {
  if (gridHelper) {
    disposeHelper(gridHelper)
    gridHelper = null
  }
  if (axesHelper) {
    disposeHelper(axesHelper)
    axesHelper = null
  }
}

function buildHelpers(): void {
  if (!scene || !currentBounds) return
  const palette = currentPalette()
  const maxDim = Math.max(
    currentBounds.size.x,
    currentBounds.size.y,
    currentBounds.size.z,
    0.001,
  )

  const grid = new THREE.GridHelper(
    niceGridSize(maxDim * 2.2),
    GRID_DIVISIONS,
    new THREE.Color(palette.gridCenter),
    new THREE.Color(palette.grid),
  )
  grid.name = 'ThreeGridHelper'
  grid.position.set(0, currentBounds.bottomY - maxDim * 0.002, 0)
  grid.visible = showGrid.value
  const gridMaterial = grid.material as THREE.LineBasicMaterial
  gridMaterial.transparent = true
  gridMaterial.opacity = isLight.value ? 0.8 : 0.62
  gridMaterial.depthWrite = false
  gridMaterial.toneMapped = false
  scene.add(grid)
  gridHelper = grid

  // 放在模型底座左前角外侧：模型贴地时不会被自身遮挡；叠加渲染保证开关后清晰可见
  const axes = new THREE.AxesHelper(Math.max(maxDim * 0.34, 0.18))
  axes.name = 'ThreeAxesHelper'
  // r188 AxesHelper 支持 setColors：深/浅主题下分别使用更适配背景的 R/G/B 色值
  axes.setColors(palette.axisX, palette.axisY, palette.axisZ)
  axes.position.set(
    -currentBounds.size.x / 2 - maxDim * 0.14,
    currentBounds.bottomY,
    currentBounds.size.z / 2 + maxDim * 0.14,
  )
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
  // 网格/坐标轴颜色由顶点色决定：按新主题重建（不触碰模型与相机）
  if (scene && currentBounds) buildHelpers()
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
  if (animationPlaying.value && mixer && animationClips.length > 0) {
    mixer.update(delta)
  }
  if (controls) controls.update(delta)
  renderer.render(scene, camera)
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

/* ---------------- 相机适配 ---------------- */

function frameCamera(direction: THREE.Vector3 = CAMERA_PRESETS.iso): void {
  if (!camera || !controls || !currentBounds) return
  const dampingWasEnabled = controls.enableDamping
  controls.enableDamping = false
  controls.update()
  controls.enableDamping = dampingWasEnabled

  const aspect = camera.aspect > 0 ? camera.aspect : 1
  const fit = computeCameraFit(currentBounds.radius, aspect, camera.fov)
  camera.position.copy(direction).multiplyScalar(fit.distance)
  camera.near = fit.near
  camera.far = fit.far
  camera.updateProjectionMatrix()
  controls.target.set(0, 0, 0)
  controls.minDistance = fit.minDistance
  controls.maxDistance = fit.maxDistance
  controls.update()
  renderNow()
}

/** 重置视角：重新按当前模型包围盒适配相机，并暂停自动旋转 */
function resetView(): void {
  if (!currentBounds) return
  if (autoRotate.value) toggleAutoRotate()
  frameCamera(CAMERA_PRESETS.iso)
}

function setCameraPreset(preset: ThreeCameraPreset): void {
  if (!currentBounds) return
  if (autoRotate.value) toggleAutoRotate()
  frameCamera(CAMERA_PRESETS[preset])
}

/* ---------------- 动画 ---------------- */

function stopAnimation(): void {
  if (mixer) {
    try {
      mixer.stopAllAction()
    } catch {
      // ignore
    }
    if (modelRoot) {
      try {
        mixer.uncacheRoot(modelRoot)
      } catch {
        // ignore
      }
    }
  }
  mixer = null
  animationClips = []
  currentAction = null
}

function startAnimation(index: number): void {
  if (!mixer || animationClips.length === 0) return
  const nextIndex = Math.max(0, Math.min(animationClips.length - 1, Math.trunc(index)))
  const clip = animationClips[nextIndex]
  if (!clip) return
  if (currentAction) {
    try {
      currentAction.stop()
    } catch {
      // ignore
    }
    currentAction = null
  }
  const action = mixer.clipAction(clip)
  action.reset()
  action.setLoop(THREE.LoopRepeat, Infinity)
  action.clampWhenFinished = false
  action.enabled = true
  action.paused = false
  action.setEffectiveTimeScale(1)
  action.setEffectiveWeight(1)
  action.play()
  currentAction = action
  currentAnimationIndex.value = nextIndex
  animationPlaying.value = true
  mixer.update(0)
}

function selectAnimation(index: number): void {
  if (!mixer || animationClips.length === 0) return
  const nextIndex = Math.max(0, Math.min(animationClips.length - 1, Math.trunc(index)))
  if (nextIndex === currentAnimationIndex.value && currentAction) {
    // 重复选择当前动画：从头播放
    currentAction.reset()
    currentAction.paused = false
    currentAction.play()
    mixer.update(0)
    animationPlaying.value = true
    return
  }
  startAnimation(nextIndex)
}

function toggleAnimation(): void {
  if (!mixer || !currentAction || animationClips.length === 0) return
  const next = !animationPlaying.value
  animationPlaying.value = next
  currentAction.paused = !next
  if (next) {
    currentAction.enabled = true
    currentAction.play()
    mixer.update(0)
  }
}

function onAnimationSelectChange(event: Event): void {
  const raw = Number((event.target as HTMLSelectElement | null)?.value ?? 0)
  selectAnimation(Number.isFinite(raw) ? raw : 0)
}

/* ---------------- 材质 / 开关 ---------------- */

function forEachModelMaterial(callback: (material: THREE.Material) => void): void {
  if (!modelRoot) return
  const seen = new Set<THREE.Material>()
  modelRoot.traverse((object) => {
    const mesh = object as THREE.Mesh
    if (!mesh.isMesh || !mesh.material) return
    const material = mesh.material
    const list = Array.isArray(material) ? material : [material]
    for (const item of list) {
      if (item && !seen.has(item)) {
        seen.add(item)
        callback(item)
      }
    }
  })
}

function applyWireframeToModel(enabled: boolean): void {
  forEachModelMaterial((material) => {
    const candidate = material as THREE.Material & { wireframe?: boolean }
    if (typeof candidate.wireframe !== 'boolean') return
    if (!wireframeOriginals.has(material)) wireframeOriginals.set(material, candidate.wireframe)
    candidate.wireframe = enabled ? true : (wireframeOriginals.get(material) ?? false)
    material.needsUpdate = true
  })
}

function toggleWireframe(): void {
  wireframe.value = !wireframe.value
  applyWireframeToModel(wireframe.value)
  renderNow()
}

function toggleAutoRotate(): void {
  autoRotate.value = !autoRotate.value
  if (controls) controls.autoRotate = autoRotate.value
}

function toggleGrid(): void {
  showGrid.value = !showGrid.value
  if (gridHelper) gridHelper.visible = showGrid.value
  renderNow()
}

function toggleAxes(): void {
  showAxes.value = !showAxes.value
  if (axesHelper) axesHelper.visible = showAxes.value
  renderNow()
}

function countWireframeMaterials(): number {
  let count = 0
  forEachModelMaterial((material) => {
    if ((material as THREE.Material & { wireframe?: boolean }).wireframe === true) count += 1
  })
  return count
}

/* ---------------- 模型加载 ---------------- */

function resetReactiveModelState(): void {
  ready.value = false
  loading.value = false
  error.value = ''
  errorCode.value = ''
  loadedFormat.value = ''
  loadProgress.value = null
  stats.value = createEmptyStats()
  animationNames.value = []
  animationDurations.value = []
  currentAnimationIndex.value = 0
  animationPlaying.value = false
}

function clearLoadedModel(): void {
  clearHelpers()
  disposeModel()
}

function disposeModel(): void {
  stopAnimation()
  if (modelRoot) {
    try {
      modelRoot.removeFromParent()
    } catch {
      // ignore
    }
    disposeObject3D(modelRoot)
    modelRoot = null
  }
  wireframeOriginals = new WeakMap<THREE.Material, boolean>()
  currentBounds = null
}

function applyLoadedModel(result: ThreeModelLoadResult): void {
  if (!scene || !camera || !controls) {
    disposeObject3D(result.root)
    throw new Error('Three.js 场景尚未就绪')
  }

  modelRoot = result.root
  scene.add(modelRoot)
  loadedFormat.value = result.format
  stats.value = result.stats
  animationNames.value = [...result.stats.animationNames]
  animationDurations.value = result.animations.map((clip) =>
    Number.isFinite(clip.duration) && clip.duration > 0 ? clip.duration : 0,
  )
  currentAnimationIndex.value = 0
  currentBounds = centerModelAtOrigin(modelRoot)

  // 延续当前线框状态；重新记录每个材质的原始 wireframe 以便关闭时恢复
  wireframeOriginals = new WeakMap<THREE.Material, boolean>()
  if (wireframe.value) applyWireframeToModel(true)

  if (result.animations.length > 0) {
    mixer = new THREE.AnimationMixer(modelRoot)
    animationClips = result.animations
    // 默认播放第一段动画，便于验证与预览
    startAnimation(0)
  } else {
    stopAnimation()
    animationPlaying.value = false
  }

  // 背景/灯光/网格/坐标轴按当前主题重建（主题切换只调用 applyTheme，不重载模型）
  applyTheme()
  frameCamera()
  renderNow()
  ready.value = true
  loading.value = false
  loadProgress.value = null
}

/** 加载当前选中图层；seq 用于竞态保护：过期请求的结果/异常均被忽略，过期模型会被释放 */
async function startLoad(): Promise<void> {
  if (unmounted) return
  const seq = ++loadSeq
  clearLoadedModel()
  resetReactiveModelState()

  const layer = activeLayer.value
  if (!layer) return

  const layerName = activeLayerName.value
  const rawUrl = activeLayerUrl.value
  if (!rawUrl) {
    errorCode.value = 'empty-url'
    error.value = `当前图层「${layerName}」未配置模型地址，无法加载模型。`
    return
  }
  if (!detectModelFormat(rawUrl)) {
    errorCode.value = 'unsupported-format'
    error.value = buildUnsupportedFormatMessage(rawUrl)
    return
  }

  if (!sceneReady) initScene()
  if (!sceneReady || !scene || !camera || !controls) {
    errorCode.value = 'webgl'
    error.value = WEBGL_ERROR_MESSAGE
    ready.value = false
    loading.value = false
    return
  }

  loading.value = true
  loadProgress.value = null
  const url = activeAbsoluteUrl.value
  try {
    const result = await loadThreeModel(url, {
      isStale: () => unmounted || seq !== loadSeq,
      onProgress: (percent) => {
        if (!unmounted && seq === loadSeq) loadProgress.value = percent
      },
    })
    // 过期结果已在 loadThreeModel 内释放；这里不再触碰当前场景
    if (!result || unmounted || seq !== loadSeq) return
    applyLoadedModel(result)
  } catch (caught) {
    if (unmounted || seq !== loadSeq) return
    clearLoadedModel()
    resetReactiveModelState()
    const resolved = resolveThreeModelError(caught, rawUrl)
    errorCode.value = resolved.code
    error.value = resolved.message
    ready.value = false
  } finally {
    if (!unmounted && seq === loadSeq) {
      loading.value = false
      loadProgress.value = null
    }
  }
}

async function syncWithSelection(): Promise<void> {
  if (unmounted) return
  if (!activeLayer.value) {
    // 没有可加载的三维模型图层：立即取消在途加载并回到空态
    loadSeq += 1
    clearLoadedModel()
    resetReactiveModelState()
    return
  }
  await startLoad()
}

function retryLoad(): void {
  if (unmounted) return
  if (!sceneReady) {
    initScene()
    if (!sceneReady) return
  }
  void syncWithSelection()
}

function onModelSelectChange(event: Event): void {
  const next = (event.target as HTMLSelectElement | null)?.value || ''
  if (next && next !== selectedKey.value) selectedKey.value = next
}

/* ---------------- 生命周期 ---------------- */

watch(
  loadSignature,
  () => {
    if (!sceneMounted) return
    void syncWithSelection()
  },
  { flush: 'post' },
)

// 主题联动：只更新背景/灯光/网格/坐标轴，不重载模型、不动相机
watch(isLight, () => {
  applyTheme()
})

function teardownScene(): void {
  stopLoop()
  clearHelpers()
  disposeModel()
  if (controls) {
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
  sceneReady = false
  hemiLight = null
  dirLight = null
  ambientLight = null
  currentBounds = null
  modelRoot = null
}

function handleThreeKeydown(event: KeyboardEvent): void {
  if (!hasModelLayers.value || error.value) return
  if (isEditableTarget(event.target) || hasModifierKey(event)) return
  const key = event.key.toLowerCase()
  if (key === 'r') {
    resetView()
  } else if (event.key === ' ') {
    event.preventDefault()
    if (animationNames.value.length > 0) toggleAnimation()
    else toggleAutoRotate()
  } else if (key === 'w') {
    toggleWireframe()
  } else if (key === 'g') {
    toggleGrid()
  } else if (key === 'a') {
    toggleAxes()
  }
}

onMounted(() => {
  sceneMounted = true
  window.addEventListener('keydown', handleThreeKeydown)
  if (modelLayers.value.length === 0) return
  initScene()
  if (sceneReady) {
    void startLoad()
  } else if (!error.value) {
    errorCode.value = 'webgl'
    error.value = WEBGL_ERROR_MESSAGE
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleThreeKeydown)
  unmounted = true
  sceneMounted = false
  loadSeq += 1
  teardownScene()
})

/* ---------------- 对外暴露（测试/父组件只读检查） ---------------- */

function getState() {
  return {
    ready: ready.value,
    loading: loading.value,
    error: error.value,
    errorCode: errorCode.value,
    layer: activeLayerKey.value,
    layerName: activeLayerName.value,
    url: activeLayerUrl.value,
    modelCount: modelLayers.value.length,
    format: loadedFormat.value,
    stats: { ...stats.value, animationNames: [...stats.value.animationNames] },
    animations: [...animationNames.value],
    currentAnimation: currentAnimationIndex.value,
    animationName: currentAnimationName.value,
    animationPlaying: animationPlaying.value,
    animationTime: currentAction ? currentAction.time : 0,
    animationDuration: currentAnimationDuration.value,
    mixerTime: mixer ? mixer.time : 0,
    autoRotate: autoRotate.value,
    controlsAutoRotate: controls ? controls.autoRotate : false,
    wireframe: wireframe.value,
    wireframeMaterials: countWireframeMaterials(),
    gridVisible: gridHelper ? gridHelper.visible : showGrid.value,
    axesVisible: axesHelper ? axesHelper.visible : showAxes.value,
    mode: isLight.value ? 'light' : 'dark',
    camera: camera
      ? {
          position: camera.position.toArray(),
          target: controls ? controls.target.toArray() : [0, 0, 0],
          near: camera.near,
          far: camera.far,
          fov: camera.fov,
          aspect: camera.aspect,
        }
      : null,
    bounds: currentBounds
      ? {
          size: currentBounds.size.toArray(),
          radius: currentBounds.radius,
          bottomY: currentBounds.bottomY,
        }
      : null,
    canvas: renderer
      ? {
          width: renderer.domElement.width,
          height: renderer.domElement.height,
          pixelRatio: renderer.getPixelRatio(),
        }
      : null,
    focusBbox: props.focusBbox ? [...props.focusBbox] : null,
  }
}

defineExpose({
  resetView,
  reload: retryLoad,
  getState,
  getCanvas: () => renderer?.domElement ?? null,
})
</script>

<template>
  <div
    ref="shellRef"
    class="gis-three-shell"
    data-three-workbench
    data-three-engine="three"
    :data-three-mode="isLight ? 'light' : 'dark'"
    :data-three-ready="ready ? 'true' : 'false'"
    :data-three-loading="loading ? 'true' : 'false'"
    :data-three-layer="activeLayerKey"
    :data-three-model-url="activeLayerUrl"
    :data-three-model-count="modelLayers.length"
    :data-three-format="loadedFormat"
    :data-three-animation-count="animationNames.length"
    :data-three-animation-playing="animationPlaying ? 'true' : 'false'"
    :data-three-auto-rotate-active="autoRotate ? 'true' : 'false'"
    :data-three-wireframe-active="wireframe ? 'true' : 'false'"
    :data-three-grid-visible="showGrid ? 'true' : 'false'"
    :data-three-axes-visible="showAxes ? 'true' : 'false'"
    :style="{ height }"
    role="region"
    aria-label="Three.js 三维模型预览"
  >
    <!-- 渲染画布容器 -->
    <div ref="viewportRef" class="gis-three-viewport" data-three-viewport />

    <!-- 左上：图层/引擎标识 + 多模型切换 -->
    <div class="gis-three-topleft">
      <div class="gis-three-brand">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round">
            <path d="M12 2.8 20 7v10l-8 4.2L4 17V7l8-4.2Z" />
            <path d="M4.3 7.1 12 11.4l7.7-4.3M12 11.4v9.6" />
          </svg>
        </span>
        <span class="brand-copy">
          <span class="brand-title" :title="activeLayerName || 'Three.js 模型预览'">
            {{ activeLayerName || 'Three.js 模型预览' }}
          </span>
          <span class="brand-sub">
            <span class="brand-engine">THREE.JS</span>
            <template v-if="loadedFormat">
              <span class="brand-sep" aria-hidden="true">/</span>
              <span class="brand-format">.{{ loadedFormat.toUpperCase() }}</span>
            </template>
            <template v-if="ready">
              <span class="brand-sep" aria-hidden="true">/</span>
              <span class="brand-state"><i class="brand-state-dot" aria-hidden="true" />已就绪</span>
            </template>
            <template v-else-if="loading">
              <span class="brand-sep" aria-hidden="true">/</span>
              <span class="brand-state">加载中</span>
            </template>
          </span>
        </span>
      </div>
      <div v-if="modelLayers.length > 1" class="gis-three-picker">
        <label class="picker-label" :for="modelSelectId">模型图层</label>
        <select
          :id="modelSelectId"
          data-three-model-select
          class="gis-three-select model-select"
          aria-label="切换模型图层"
          title="切换模型图层"
          :value="activeLayerKey"
          @change="onModelSelectChange"
        >
          <option v-for="layer in modelLayers" :key="layerKey(layer)" :value="layerKey(layer)">
            {{ layerLabel(layer) }}
          </option>
        </select>
      </div>
    </div>

    <!-- 右上：模型统计 HUD -->
    <div class="gis-three-topright">
      <button
        v-if="hasModelLayers && !error && statsCollapsed"
        type="button"
        class="tool-btn stats-expand-pill"
        data-three-stats-expand
        @click="statsCollapsed = false"
      >
        模型统计
      </button>
      <div
        v-if="hasModelLayers && !error && !statsCollapsed"
        class="gis-three-stats"
        data-three-stats
        role="group"
        aria-label="模型统计"
      >
        <div class="stats-head">
          <span class="stats-title"><i class="stats-dot" aria-hidden="true" />模型统计</span>
          <span v-if="loading" class="stats-status">解析中…</span>
          <span v-else-if="ready" class="stats-status stats-status--ok">已就绪</span>
          <span v-else class="stats-status stats-status--idle">未加载</span>
          <button
            type="button"
            class="stats-collapse-btn"
            title="收起统计卡片"
            aria-label="收起统计卡片"
            @click="statsCollapsed = true"
          >收起</button>
        </div>
        <div class="stats-grid">
          <div class="stat-cell">
            <span class="stat-label">顶点</span>
            <span class="stat-value" data-three-stats-vertices :data-value="stats.vertices">{{ stats.vertices.toLocaleString() }}</span>
          </div>
          <div class="stat-cell">
            <span class="stat-label">三角面</span>
            <span class="stat-value" data-three-stats-triangles :data-value="stats.triangles">{{ stats.triangles.toLocaleString() }}</span>
          </div>
          <div class="stat-cell">
            <span class="stat-label">网格</span>
            <span class="stat-value" data-three-stats-meshes :data-value="stats.meshCount">{{ stats.meshCount.toLocaleString() }}</span>
          </div>
          <div class="stat-cell">
            <span class="stat-label">动画</span>
            <span class="stat-value" data-three-stats-animations :data-value="animationNames.length">{{ animationNames.length }}</span>
          </div>
        </div>
        <div v-if="animationNames.length > 0" class="stats-anim">
          <div class="stats-anim-row">
            <span class="stats-anim-key">动画列表</span>
            <span class="stats-anim-val" :title="animationNamesText">{{ animationNamesText }}</span>
          </div>
          <div class="stats-anim-row">
            <span class="stats-anim-key">当前动画</span>
            <span class="stats-anim-val stats-anim-current" :title="currentAnimationName">
              <span class="stats-anim-name" data-three-animation-name>{{ currentAnimationName }}</span>
              <span v-if="currentAnimationDuration > 0" class="stats-anim-duration">
                {{ DURATION_TEXT(currentAnimationDuration) }}
              </span>
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- 空态：区分「目录有模型但未勾选」与「目录无可用模型」 -->
    <div v-if="!hasModelLayers" class="gis-three-state gis-three-empty" data-three-empty role="status">
      <div class="state-icon state-icon--empty" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round">
          <path d="M12 2.8 20 7v10l-8 4.2L4 17V7l8-4.2Z" />
          <path d="M4.3 7.1 12 11.4l7.7-4.3M12 11.4v9.6" />
        </svg>
      </div>
      <template v-if="hasAnyModelLayers">
        <div class="state-title">未勾选三维模型</div>
        <p class="state-desc">
          请在左侧图层目录中勾选需要预览的三维模型。
        </p>
      </template>
      <template v-else>
        <div class="state-title">暂无可预览的三维模型</div>
        <p class="state-desc">
          当前公开目录中没有三维模型或地质模型图层。
        </p>
        <div v-if="showSwitchOpenLayers" class="state-actions">
          <button
            type="button"
            class="gis-switch-openlayers-btn"
            data-three-switch-openlayers
            data-switch-openlayers
            title="切回二维地图"
            @click="emit('switch-open-layers')"
          >
            切回二维地图
          </button>
        </div>
      </template>
      <div class="state-hint">支持 {{ formatsLabel }}</div>
    </div>

    <!-- 错误态：格式不支持 / URL 为空 / 404 / 解析失败 / WebGL 不可用 -->
    <div
      v-else-if="error"
      class="gis-three-state gis-three-error"
      data-three-error
      :data-three-error-code="errorCode"
      role="alert"
    >
      <div class="state-icon state-icon--error" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 7.6v5.6" />
          <path d="M12 16.6v.2" />
          <path d="M10.3 3.9 2.7 17.1A1.9 1.9 0 0 0 4.3 20h15.4a1.9 1.9 0 0 0 1.6-2.9L13.7 3.9a1.9 1.9 0 0 0-3.4 0Z" />
        </svg>
      </div>
      <div class="state-title">{{ errorTitle }}</div>
      <p class="state-desc">{{ error }}</p>
      <div v-if="activeLayerName" class="state-meta">
        <span class="state-meta-key">图层</span>
        <span class="state-meta-val">{{ activeLayerName }}</span>
      </div>
      <div v-if="activeLayerUrl" class="state-url" :title="activeLayerUrl">{{ activeLayerUrl }}</div>
      <div class="state-actions">
        <button
          type="button"
          class="state-btn"
          data-three-retry
          aria-label="重试加载模型"
          title="重试加载模型"
          @click="retryLoad"
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3.5 12a8.5 8.5 0 1 0 2.7-6.2" />
            <path d="M3.5 4.2v4.6h4.6" />
          </svg>
          <span>重试</span>
        </button>
      </div>
      <div class="state-hint">
        支持 {{ formatsLabel }}；加载失败时请检查模型文件是否完整或网络是否正常。
      </div>
    </div>

    <!-- 加载中 -->
    <div
      v-if="loading"
      class="gis-three-loading"
      data-three-loading-indicator
      role="status"
      aria-live="polite"
    >
      <span class="gis-spinner" aria-hidden="true" />
      <span class="loading-text">
        正在加载模型{{ loadProgress !== null ? ` ${loadProgress}%` : '…' }}
      </span>
    </div>

    <!-- 底部工具条 -->
    <div
      v-if="hasModelLayers && !error"
      class="gis-three-toolbar"
      data-three-toolbar
      role="toolbar"
      aria-label="Three.js 预览工具"
    >
      <div class="tool-group">
        <button
          type="button"
          class="tool-btn"
          data-three-reset
          aria-label="重置视角"
          title="重置视角"
          :disabled="!ready"
          @click="resetView"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3.5 12a8.5 8.5 0 1 0 2.7-6.2" />
            <path d="M3.5 4.2v4.6h4.6" />
          </svg>
          <span class="tool-label">重置视角</span>
        </button>
        <button
          type="button"
          class="tool-btn"
          :class="{ 'is-active': autoRotate }"
          data-three-auto-rotate
          :aria-pressed="autoRotate ? 'true' : 'false'"
          aria-label="自动旋转"
          title="自动旋转"
          @click="toggleAutoRotate"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="3.2" />
            <path d="M3.2 12a8.8 8.8 0 0 1 14.9-6.3M20.8 12a8.8 8.8 0 0 1-14.9 6.3" />
          </svg>
          <span class="tool-label">自动旋转</span>
        </button>
        <button
          type="button"
          class="tool-btn"
          :class="{ 'is-active': wireframe }"
          data-three-wireframe
          :aria-pressed="wireframe ? 'true' : 'false'"
          aria-label="线框模式"
          title="线框模式"
          @click="toggleWireframe"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 2.8 20 7v10l-8 4.2L4 17V7l8-4.2Z" />
            <path d="M4.3 7.1 12 11.4l7.7-4.3M12 11.4v9.6M4.3 16.9 12 12.6l7.7 4.3" />
          </svg>
          <span class="tool-label">线框</span>
        </button>
        <button
          type="button"
          class="tool-btn"
          :class="{ 'is-active': showGrid }"
          data-three-grid-toggle
          :aria-pressed="showGrid ? 'true' : 'false'"
          aria-label="网格"
          title="网格"
          @click="toggleGrid"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="3.6" y="3.6" width="16.8" height="16.8" rx="2" />
            <path d="M3.6 9.2h16.8M3.6 14.8h16.8M9.2 3.6v16.8M14.8 3.6v16.8" />
          </svg>
          <span class="tool-label">网格</span>
        </button>
        <button
          type="button"
          class="tool-btn"
          :class="{ 'is-active': showAxes }"
          data-three-axes-toggle
          :aria-pressed="showAxes ? 'true' : 'false'"
          aria-label="坐标轴"
          title="坐标轴"
          @click="toggleAxes"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M5.5 19V4.5M5.5 19h14.5M5.5 19l8-8.5" />
            <path d="M3.6 6.6 5.5 4.5l2 2M18 17.2l2 1.8-1.9 2M12.3 11.8l1.9-1.7" />
          </svg>
          <span class="tool-label">坐标轴</span>
        </button>
      </div>

      <span class="tool-divider" aria-hidden="true" />

      <div class="tool-group" role="group" aria-label="常用视角">
        <button type="button" class="tool-btn" :disabled="!ready" @click="setCameraPreset('iso')">等轴</button>
        <button type="button" class="tool-btn" :disabled="!ready" @click="setCameraPreset('front')">正面</button>
        <button type="button" class="tool-btn" :disabled="!ready" @click="setCameraPreset('top')">俯视</button>
        <button type="button" class="tool-btn" :disabled="!ready" @click="setCameraPreset('side')">侧面</button>
      </div>

      <span v-if="animationNames.length > 0" class="tool-divider" aria-hidden="true" />

      <div v-if="animationNames.length > 0" class="tool-group tool-group--anim">
        <button
          type="button"
          class="tool-btn"
          :class="{ 'is-active': animationPlaying }"
          data-three-animation-toggle
          :disabled="animationNames.length === 0"
          :aria-label="animationToggleLabel"
          :title="animationToggleLabel"
          :aria-pressed="animationPlaying ? 'true' : 'false'"
          @click="toggleAnimation"
        >
          <svg v-if="animationPlaying" viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true">
            <rect x="6.5" y="4.8" width="3.8" height="14.4" rx="1" />
            <rect x="13.7" y="4.8" width="3.8" height="14.4" rx="1" />
          </svg>
          <svg v-else viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true">
            <path d="M7.2 4.8v14.4L19.5 12 7.2 4.8Z" />
          </svg>
          <span class="tool-label">{{ animationPlaying ? '暂停' : '播放' }}</span>
        </button>

        <select
          data-three-animation-select
          class="gis-three-select anim-select"
          aria-label="选择动画"
          title="选择动画"
          :disabled="animationNames.length === 0"
          :value="currentAnimationIndex"
          @change="onAnimationSelectChange"
        >
          <option v-if="animationNames.length === 0" :value="0">无动画</option>
          <option
            v-for="(name, index) in animationNames"
            :key="`${index}-${name}`"
            :value="index"
          >
            {{ name }}
          </option>
        </select>

        <span class="anim-current" :title="`当前动画：${currentAnimationName}`">
          <span class="anim-current-key">当前</span>
          <span class="anim-current-val">{{ currentAnimationName }}</span>
        </span>
      </div>
    </div>

    <!-- 右下角操作提示 -->
    <div v-if="hasModelLayers && !error && !loading" class="gis-three-hint" aria-hidden="true">
      <span>左键旋转</span><i /><span>滚轮缩放</span><i /><span>右键平移</span><i /><span>触屏手势</span>
    </div>
  </div>
</template>

<style scoped>
.gis-three-shell {
  --t3-bg: #050b16;
  --t3-panel: rgba(8, 15, 29, 0.82);
  --t3-panel-strong: rgba(9, 17, 33, 0.95);
  --t3-inset: rgba(148, 163, 184, 0.08);
  --t3-border: rgba(56, 189, 248, 0.26);
  --t3-border-strong: rgba(34, 211, 238, 0.62);
  --t3-text: #e6eefb;
  --t3-text-dim: #9db2cf;
  --t3-text-faint: #6b82a3;
  --t3-accent: #22d3ee;
  --t3-accent-contrast: #04212b;
  --t3-accent-soft: rgba(34, 211, 238, 0.13);
  --t3-btn-hover: rgba(30, 52, 86, 0.86);
  --t3-select-bg: rgba(8, 17, 33, 0.94);
  --t3-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%2394a3b8' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  --t3-shadow: 0 14px 38px -18px rgba(0, 0, 0, 0.85);
  --t3-danger: #fb7185;
  --t3-danger-bg: rgba(244, 63, 94, 0.1);
  --t3-danger-border: rgba(251, 113, 133, 0.42);
  --t3-mono: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace;
  --t3-sans: 'Fira Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'PingFang SC',
    'Hiragino Sans GB', 'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif;

  position: relative;
  width: 100%;
  min-height: 320px;
  container-type: inline-size;
  overflow: hidden;
  border-radius: 10px;
  border: 1px solid var(--t3-border);
  background: var(--t3-bg);
  color: var(--t3-text);
  font-family: var(--t3-sans);
  isolation: isolate;
  user-select: none;
  -webkit-user-select: none;
  box-shadow: 0 12px 36px -22px rgba(0, 0, 0, 0.8);
}

.gis-three-shell[data-three-mode='light'] {
  --t3-bg: #e8f1f8;
  --t3-panel: rgba(255, 255, 255, 0.86);
  --t3-panel-strong: rgba(255, 255, 255, 0.97);
  --t3-inset: rgba(15, 23, 42, 0.045);
  --t3-border: rgba(8, 145, 178, 0.22);
  --t3-border-strong: rgba(8, 145, 178, 0.55);
  --t3-text: #0f172a;
  --t3-text-dim: #475569;
  --t3-text-faint: #64748b;
  --t3-accent: #0891b2;
  --t3-accent-contrast: #ffffff;
  --t3-accent-soft: rgba(8, 145, 178, 0.1);
  --t3-btn-hover: rgba(255, 255, 255, 0.96);
  --t3-select-bg: rgba(255, 255, 255, 0.96);
  --t3-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23475569' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  --t3-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 18px 36px -24px rgba(15, 23, 42, 0.32);
  --t3-danger: #be123c;
  --t3-danger-bg: rgba(225, 29, 72, 0.07);
  --t3-danger-border: rgba(225, 29, 72, 0.3);
  box-shadow: 0 12px 36px -24px rgba(15, 23, 42, 0.35);
}

.gis-three-viewport {
  position: absolute;
  inset: 0;
  z-index: 0;
  touch-action: none;
}

.gis-three-viewport :deep(canvas),
.gis-three-viewport :deep(.gis-three-canvas) {
  display: block;
  width: 100%;
  height: 100%;
  outline: none;
  cursor: grab;
}

.gis-three-viewport :deep(canvas:active) {
  cursor: grabbing;
}

/* ---------------- 左上 brand ---------------- */

.gis-three-topleft {
  position: absolute;
  top: 12px;
  left: 12px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  max-width: min(50%, 360px);
  pointer-events: none;
}

.gis-three-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
  padding: 8px 12px 8px 9px;
  border-radius: 11px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: auto;
}

.stats-collapse-btn {
  margin-left: 4px;
  padding: 1px 5px;
  border: 1px solid var(--t3-border);
  border-radius: 5px;
  background: transparent;
  color: var(--t3-text-faint);
  font-size: 10px;
  cursor: pointer;
}

.stats-collapse-btn:hover {
  color: var(--t3-text);
  border-color: var(--t3-border-strong);
}

.stats-expand-pill {
  pointer-events: auto;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  color: var(--t3-accent);
  background: var(--t3-accent-soft);
  border: 1px solid var(--t3-border-strong);
}

.brand-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.brand-title {
  display: block;
  max-width: 250px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.01em;
  line-height: 1.35;
  color: var(--t3-text);
}

.brand-sub {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-family: var(--t3-mono);
  font-size: 9.5px;
  letter-spacing: 0.04em;
  line-height: 1.3;
  color: var(--t3-text-faint);
  white-space: nowrap;
}

.brand-engine {
  color: var(--t3-accent);
  font-weight: 600;
}

.brand-format {
  color: var(--t3-text-dim);
  font-weight: 600;
}

.brand-sep {
  opacity: 0.45;
}

.brand-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--t3-text-dim);
}

.brand-state-dot {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--t3-accent);
  box-shadow: 0 0 6px var(--t3-accent);
}

.gis-three-picker {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: 100%;
  padding: 5px 7px 5px 9px;
  border-radius: 9px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: auto;
}

.picker-label {
  flex-shrink: 0;
  font-size: 10px;
  letter-spacing: 0.04em;
  color: var(--t3-text-dim);
  white-space: nowrap;
}

/* ---------------- 通用 select ---------------- */

.gis-three-select {
  height: 27px;
  max-width: 100%;
  padding: 0 24px 0 8px;
  border-radius: 7px;
  border: 1px solid var(--t3-border);
  background-color: var(--t3-select-bg);
  background-image: var(--t3-chevron);
  background-repeat: no-repeat;
  background-position: right 8px center;
  color: var(--t3-text);
  font-family: var(--t3-sans);
  font-size: 11px;
  line-height: 1;
  cursor: pointer;
  appearance: none;
  -webkit-appearance: none;
  outline: none;
  text-overflow: ellipsis;
  transition: border-color 160ms ease, box-shadow 160ms ease;
}

.gis-three-select:hover:not(:disabled) {
  border-color: var(--t3-border-strong);
}

.gis-three-select:focus-visible {
  outline: 2px solid var(--t3-accent);
  outline-offset: 2px;
}

.gis-three-select:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.gis-three-select option {
  background: var(--t3-select-bg);
  color: var(--t3-text);
}

.model-select {
  min-width: 96px;
  max-width: 190px;
  font-weight: 500;
}

.anim-select {
  min-width: 86px;
  max-width: 150px;
}

/* ---------------- 右上统计 HUD ---------------- */

.gis-three-topright {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 5;
  display: flex;
  justify-content: flex-end;
  max-width: 46%;
  pointer-events: none;
}

.gis-three-stats {
  width: 218px;
  max-width: 100%;
  padding: 9px 11px 10px;
  border-radius: 11px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  pointer-events: auto;
}

.stats-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 7px;
  font-family: var(--t3-mono);
  font-size: 9.5px;
  letter-spacing: 0.08em;
  color: var(--t3-text-faint);
}

.stats-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--t3-text-dim);
  font-weight: 600;
}

.stats-dot {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--t3-accent);
  box-shadow: 0 0 7px var(--t3-accent);
}

.stats-status {
  color: var(--t3-text-faint);
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.stats-status--ok {
  color: var(--t3-accent);
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px 6px;
}

.stat-cell {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
  padding: 4px 7px;
  border-radius: 6px;
  background: var(--t3-inset);
}

.stat-label {
  flex-shrink: 0;
  font-size: 10.5px;
  line-height: 1.2;
  color: var(--t3-text-dim);
  white-space: nowrap;
}

.stat-value {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--t3-mono);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--t3-text);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.stats-anim {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 7px;
  padding-top: 7px;
  border-top: 1px dashed var(--t3-border);
}

.stats-anim-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  font-size: 10.5px;
  line-height: 1.45;
}

.stats-anim-key {
  flex-shrink: 0;
  color: var(--t3-text-faint);
}

.stats-anim-val {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--t3-text-dim);
}

.stats-anim-current {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
}

.stats-anim-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--t3-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--t3-accent);
}

.stats-anim-duration {
  flex-shrink: 0;
  font-family: var(--t3-mono);
  font-size: 9.5px;
  color: var(--t3-text-faint);
}

/* ---------------- 底部工具条 ---------------- */

.gis-three-toolbar {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 6;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  max-width: calc(100% - 24px);
  padding: 5px 7px;
  border-radius: 12px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  pointer-events: auto;
}

.tool-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
  min-width: 0;
}

.tool-divider {
  width: 1px;
  height: 18px;
  margin: 0 2px;
  background: var(--t3-border);
  flex-shrink: 0;
}

.tool-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  padding: 0 8px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--t3-text-dim);
  font-family: var(--t3-sans);
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease, border-color 150ms ease;
}

.tool-btn:hover:not(:disabled) {
  background: var(--t3-btn-hover);
  border-color: var(--t3-border);
  color: var(--t3-text);
}

.tool-btn:focus-visible {
  outline: 2px solid var(--t3-accent);
  outline-offset: 1px;
}

.tool-btn.is-active {
  background: var(--t3-accent-soft);
  border-color: var(--t3-border-strong);
  color: var(--t3-accent);
}

.tool-btn:disabled {
  opacity: 0.38;
  cursor: not-allowed;
}

.tool-btn svg {
  flex-shrink: 0;
}

.anim-current {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  max-width: 118px;
  padding: 0 5px;
  font-size: 10px;
  line-height: 1.2;
  white-space: nowrap;
}

.anim-current-key {
  flex-shrink: 0;
  color: var(--t3-text-faint);
}

.anim-current-val {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--t3-mono);
  font-weight: 600;
  color: var(--t3-accent);
}

/* ---------------- 右下提示 ---------------- */

.gis-three-hint {
  position: absolute;
  right: 12px;
  bottom: 16px;
  z-index: 4;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 9px;
  border-radius: 999px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel);
  color: var(--t3-text-faint);
  font-family: var(--t3-mono);
  font-size: 9.5px;
  letter-spacing: 0.02em;
  white-space: nowrap;
  pointer-events: none;
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

.gis-three-hint i {
  width: 2px;
  height: 2px;
  border-radius: 999px;
  background: var(--t3-text-faint);
  opacity: 0.7;
}

/* ---------------- 空态 / 错误态 ---------------- */

.gis-three-state {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 8;
  width: min(430px, calc(100% - 32px));
  max-height: calc(100% - 140px);
  overflow: auto;
  transform: translate(-50%, -50%);
  padding: 22px 24px 18px;
  text-align: center;
  border-radius: 14px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel-strong);
  box-shadow: var(--t3-shadow);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.state-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  margin-bottom: 10px;
  border-radius: 13px;
  border: 1px solid var(--t3-border-strong);
  background: var(--t3-accent-soft);
  color: var(--t3-accent);
}

.state-icon--error {
  border-color: var(--t3-danger-border);
  background: var(--t3-danger-bg);
  color: var(--t3-danger);
}

.state-title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.01em;
  color: var(--t3-text);
}

.state-desc {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--t3-text-dim);
  word-break: break-word;
}

.state-desc code {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--t3-border);
  background: var(--t3-inset);
  font-family: var(--t3-mono);
  font-size: 11px;
  color: var(--t3-accent);
}

.state-meta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 100%;
  margin-top: 10px;
  padding: 3px 9px;
  border-radius: 6px;
  background: var(--t3-inset);
  font-size: 10.5px;
}

.state-meta-key {
  flex-shrink: 0;
  color: var(--t3-text-faint);
}

.state-meta-val {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--t3-text);
  font-weight: 500;
}

.state-url {
  margin: 8px auto 0;
  max-width: 100%;
  overflow-wrap: anywhere;
  font-family: var(--t3-mono);
  font-size: 10px;
  line-height: 1.5;
  color: var(--t3-text-faint);
}

.state-actions {
  display: flex;
  justify-content: center;
  margin-top: 14px;
}

.state-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  padding: 0 18px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: var(--t3-accent);
  color: var(--t3-accent-contrast);
  font-family: var(--t3-sans);
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  transition: filter 150ms ease, transform 150ms ease;
}

.state-btn:hover {
  filter: brightness(1.08);
}

.state-btn:active {
  transform: translateY(1px);
}

.state-btn:focus-visible {
  outline: 2px solid var(--t3-accent);
  outline-offset: 3px;
}

.state-hint {
  margin-top: 13px;
  font-size: 10px;
  line-height: 1.6;
  color: var(--t3-text-faint);
  word-break: break-word;
}

/* ---------------- 加载中 ---------------- */

.gis-three-loading {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 7;
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 9px 14px;
  transform: translate(-50%, -50%);
  border-radius: 10px;
  border: 1px solid var(--t3-border);
  background: var(--t3-panel-strong);
  box-shadow: var(--t3-shadow);
  color: var(--t3-text);
  font-size: 12px;
  line-height: 1.2;
  white-space: nowrap;
  pointer-events: none;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}

.gis-spinner {
  width: 14px;
  height: 14px;
  border-radius: 999px;
  border: 2px solid var(--t3-border);
  border-top-color: var(--t3-accent);
  animation: gis-three-spin 0.8s linear infinite;
}

.loading-text {
  font-family: var(--t3-mono);
  font-size: 11px;
  letter-spacing: 0.02em;
}

@keyframes gis-three-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .gis-spinner {
    animation-duration: 2.4s;
  }
}

/* ---------------- 响应式 ---------------- */

@container (max-width: 980px) {
  .gis-three-hint {
    display: none;
  }
}

@container (max-width: 640px) {
  .gis-three-shell {
    border-radius: 8px;
  }

  .gis-three-topleft {
    top: 8px;
    left: 8px;
    max-width: calc(100% - 170px);
    gap: 6px;
  }

  .gis-three-topright {
    top: 8px;
    right: 8px;
    max-width: 158px;
  }

  .gis-three-stats {
    width: 158px;
    padding: 7px 8px 8px;
  }

  .stats-head {
    margin-bottom: 5px;
    font-size: 9px;
  }

  .stats-grid {
    gap: 3px;
  }

  .stat-cell {
    padding: 3px 5px;
    gap: 4px;
  }

  .stat-label {
    font-size: 10px;
  }

  .stat-value {
    font-size: 11.5px;
  }

  .stats-anim {
    margin-top: 5px;
    padding-top: 5px;
  }

  .stats-anim-row {
    font-size: 9.5px;
    gap: 5px;
  }

  .gis-three-brand {
    max-width: 100%;
    padding: 6px 8px 6px 7px;
    gap: 7px;
  }

  .brand-mark {
    width: 26px;
    height: 26px;
  }

  .brand-title {
    max-width: 150px;
    font-size: 12px;
  }

  .gis-three-toolbar {
    left: 8px;
    right: 8px;
    bottom: 8px;
    max-width: calc(100% - 16px);
    padding: 4px 5px;
    gap: 3px 3px;
  }

  .tool-btn {
    padding: 0 6px;
    height: 27px;
    font-size: 10.5px;
    gap: 4px;
  }

  .tool-divider {
    display: none;
  }

  .anim-current {
    max-width: 86px;
    padding: 0 2px;
  }

  .gis-three-state {
    padding: 18px 16px 14px;
    width: calc(100% - 20px);
    max-height: calc(100% - 120px);
  }
}

@media (max-width: 480px) {
  .gis-three-toolbar {
    left: 6px;
    right: 6px;
    bottom: 6px;
    max-width: calc(100% - 12px);
    border-radius: 10px;
  }

  .tool-btn {
    width: 30px;
    padding: 0;
  }

  .tool-btn .tool-label {
    display: none;
  }

  .tool-group--anim {
    flex: 1 1 auto;
  }

  .anim-select {
    flex: 1 1 80px;
    min-width: 72px;
    max-width: none;
  }

  .anim-current {
    display: none;
  }

  .gis-three-topleft {
    max-width: calc(100% - 150px);
  }

  .gis-three-topright {
    max-width: 138px;
  }

  .gis-three-stats {
    width: 138px;
  }

  .stats-anim-key {
    display: none;
  }

  .brand-title {
    max-width: 110px;
  }
}
</style>
