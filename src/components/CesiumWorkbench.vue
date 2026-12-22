<script setup lang="ts">
/**
 * Cesium 工作台：保留 SceneWorkbench 的全部既有行为（地形 / 3D Tiles / 白模点查 / 属性表 / 主题），
 * 并新增 gravity_field（重力数据）v1.0 渲染：
 * - manifest.json + frames/XXXX.f32（小端 Float32，北到南行优先）
 * - 2D 彩色栅格（Cesium Entity rectangle + ImageMaterialProperty）
 * - 3D 起伏夸张（独立 CustomDataSource + 逐网格单元 PolygonGraphics）
 * - 色带（RdBu / Turbo / Viridis）、值域拉伸、透明度、色标图例
 * - 鼠标点查（经纬度 + 双线性采样值 + 单位 / 历元 / 物理量）
 * - 时间轴播放器（播放 / 暂停 / 倍速 / 循环 / 历元跳转 / 帧缓存 / 防竞态）
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { NAlert, NButton, NIcon, NRadioButton, NRadioGroup, NSpin } from 'naive-ui'
import { CloseOutline, LocateOutline, WarningOutline } from '@vicons/ionicons5'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import type { BboxTuple } from '@/types/domain'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { useTheme } from '@/composables/useTheme'
import { loadCesium, type CesiumModule } from '@/utils/cesiumLoader'
import { copyText, toAbsoluteUrl } from '@/utils/format'
import { formatServiceVersionLabel } from '@/utils/gisMeta'
import { formatFeatureInfoGridTsv } from '@/utils/ogcRequests'
import type { FeatureInfoFeatureView, FeatureInfoPropertyRow } from '@/utils/ogcRequests'
import {
  TILES_FEATURE_HIGHLIGHT_COLOR,
  buildSceneFeatureTable,
  isTilesFeatureLike,
  type SceneFeatureTableData,
} from '@/utils/sceneFeatures'
import {
  GRAVITY_COLORMAP_LABELS,
  GRAVITY_COLORMAPS,
  GRAVITY_STATIC_LABEL,
  GravityFieldError,
  buildGravityCanvas,
  buildGravityLegendGradient,
  buildGravityManifestUrl,
  buildGravityReliefCells,
  computeGravityFrameRange,
  formatGravityEpochTime,
  formatGravityValue,
  normalizeGravityBbox,
  normalizeGravityRange,
  parseGravityFrame,
  parseGravityManifest,
  resolveFrameUrl,
  resolveGravityRange,
  sampleColormap,
  sampleGravityValue,
  type GravityColormap,
  type GravityEpoch,
  type GravityManifest,
} from '@/utils/gravityField'

const props = withDefaults(
  defineProps<{
    layers?: WorkbenchLayerItem[]
    focusBbox?: BboxTuple | null
    enableFeatureInfo?: boolean
    height?: string
    /** 空态是否显示「切回 OpenLayers」按钮：仅能处理 switch-open-layers 事件的调用方（如 Explore）开启 */
    showSwitchOpenLayers?: boolean
  }>(),
  {
    layers: () => [],
    focusBbox: null,
    enableFeatureInfo: true,
    height: '100%',
    showSwitchOpenLayers: false,
  },
)

const { isLight } = useTheme()
const emit = defineEmits<{
  (e: 'ready'): void
  (e: 'switch-open-layers'): void
}>()

type SceneBasemapMode = 'blank' | 'osm'
type GravityMode = '2d' | '3d'
type GravityPlaybackSpeed = 0.5 | 1 | 2 | 4
type GravityLoadingKind = 'idle' | 'manifest' | 'frame'
type GravityFailedAt = 'manifest' | 'frame' | null

interface TilesetEntry {
  tileset: import('cesium').Cesium3DTileset
  layer: WorkbenchLayerItem
}

interface SceneFeaturePopupEntry {
  layerName: string
  protocolLabel: string
  requestLabel: string
  rawContent: string
  features: FeatureInfoFeatureView[]
  columns: string[]
  debugOpen: boolean
}

interface GravityPickState {
  lon: number
  lat: number
  /** 双线性采样值；null 表示该位置无有效数据（NaN/Infinity） */
  value: number | null
  epochLabel: string
  epochTime: string
  epochIndex: number
  quantity: string
  unit: string
}

const SCENE_DARK = {
  background: '#050b16',
  globe: '#0b1629',
}
const SCENE_LIGHT = {
  background: '#e8f1f8',
  globe: '#dbe7ef',
}

const GRAVITY_SPEEDS: readonly GravityPlaybackSpeed[] = [0.5, 1, 2, 4]
/** 1× 播放基准间隔；4× 时约 250ms，0.5× 时 2000ms */
const GRAVITY_PLAY_BASE_MS = 1000
const GRAVITY_RELIEF_MAX_CELLS = 1500
const GRAVITY_RELIEF_MIN_AMPLITUDE_M = 30_000
const GRAVITY_RELIEF_MAX_AMPLITUDE_M = 800_000
const GRAVITY_RELIEF_AMPLITUDE_RATIO = 0.15
const GRAVITY_RELIEF_BASE_HEIGHT_M = 500

// ---------------------------------------------------------------------------
// 场景基础状态（与 SceneWorkbench 保持一致）
// ---------------------------------------------------------------------------
const containerRef = ref<HTMLDivElement | null>(null)
const engineLoading = ref(true)
const layerLoading = ref(false)
const ready = ref(false)
const loadErrors = ref<string[]>([])
const activeTerrainLabel = ref('')
const loadedTilesetCount = ref(0)
const basemapMode = ref<SceneBasemapMode>('blank')
const sceneFeatureOpen = ref(false)
const sceneFeatureEntry = ref<SceneFeaturePopupEntry | null>(null)

let Cesium: CesiumModule | null = null
let viewer: import('cesium').Viewer | null = null
let clickHandler: import('cesium').ScreenSpaceEventHandler | null = null
let osmLayer: import('cesium').ImageryLayer | null = null
let unmounted = false
let refreshSeq = 0
let highlightedFeature: import('@/utils/sceneFeatures').TilesFeatureLike | null = null
let highlightedOriginalColor: unknown
let highlightedHadOriginalColor = false

const tilesetMap = new Map<string, TilesetEntry>()

// ---------------------------------------------------------------------------
// 重力数据状态
// ---------------------------------------------------------------------------
const gravityManifest = shallowRef<GravityManifest | null>(null)
const gravityFrame = shallowRef<Float32Array | null>(null)
const gravityLayerName = ref('')
const gravityReady = ref(false)
const gravityError = ref('')
const gravityFailedAt = ref<GravityFailedAt>(null)
const gravityLoadingKind = ref<GravityLoadingKind>('idle')

const gravityColormap = ref<GravityColormap>('RdBu')
const gravityMode = ref<GravityMode>('2d')
const gravityOpacity = ref(0.85)
const gravityRange = ref<[number, number]>([0, 1])
const gravityRangeDefault = ref<[number, number] | null>(null)
const gravityRangeMinDraft = ref('')
const gravityRangeMaxDraft = ref('')
const gravityRangeError = ref('')
const gravityExaggeration = ref(1)
const gravityExaggerationDraft = ref('1')

const gravityCurrentPos = ref(0)
const gravityPlaying = ref(false)
const gravitySpeed = ref<GravityPlaybackSpeed>(1)
const gravityLoop = ref(true)

const gravityReliefCells = ref(0)
const gravityDownsampled = ref(false)
const gravityReliefSampleWidth = ref(0)
const gravityReliefSampleHeight = ref(0)
const gravityPick = ref<GravityPickState | null>(null)

let gravityGeneration = 0
let gravityFrameSeq = 0
let gravityPlayTimer: number | null = null
let gravityManifestAbort: AbortController | null = null
let gravityFrameAbort: AbortController | null = null
let gravityFirstFrameApplied = false
let gravityCameraFitKey = ''
let gravityManifestUrl = ''
let gravityActiveFrameUrl = ''
let gravity2dDataSource: import('cesium').CustomDataSource | null = null
let gravity3dDataSource: import('cesium').CustomDataSource | null = null
let gravityRectMaterial: import('cesium').ImageMaterialProperty | null = null
const gravityFrameCache = new Map<string, Float32Array>()

// ---------------------------------------------------------------------------
// 图层筛选 / 签名
// ---------------------------------------------------------------------------
const visible3dLayers = computed(() =>
  props.layers.filter(
    (layer) =>
      layer.visible !== false &&
      (layer.serviceType === 'terrain' || layer.serviceType === '3dtiles'),
  ),
)
const visibleGravityLayers = computed(() =>
  props.layers.filter(
    (layer) => layer.visible !== false && layer.serviceType === 'gravity_field',
  ),
)
/** 多个 gravity 图层时取第一个可见图层；隐藏/切换/出现会改变签名并触发重载 */
const activeGravityLayer = computed<WorkbenchLayerItem | null>(
  () => visibleGravityLayers.value[0] ?? null,
)
const sceneSignature = computed(() =>
  JSON.stringify(
    visible3dLayers.value.map((layer) => [
      layer.id,
      layer.serviceType,
      layer.serviceUrl || '',
      layer.styleVersion,
      layer.name,
    ]),
  ),
)
const gravityLayerSignature = computed(() => {
  const layer = activeGravityLayer.value
  if (!layer) return ''
  return JSON.stringify([
    layer.id,
    layer.serviceUrl || '',
    layer.styleVersion ?? null,
    layer.slug || '',
    layer.name || '',
    layer.bbox ?? null,
  ])
})
const hasVisible3dLayers = computed(
  () => visible3dLayers.value.length > 0 || visibleGravityLayers.value.length > 0,
)
const statusText = computed(() => {
  const terrainPart = activeTerrainLabel.value ? `地形 ${activeTerrainLabel.value}` : '椭球地形'
  const base = `Cesium 3D · ${terrainPart} · 3D Tiles ${loadedTilesetCount.value}`
  const manifest = gravityManifest.value
  if (!manifest) return base
  const unitPart = manifest.unit && manifest.unit !== '—' ? ` (${manifest.unit})` : ''
  return `${base} · 重力数据 ${manifest.quantity}${unitPart}`
})

// ---------------------------------------------------------------------------
// gravity 展示派生状态
// ---------------------------------------------------------------------------
const gravityEpochs = computed<GravityEpoch[]>(() => gravityManifest.value?.epochs ?? [])
const gravityEpochCount = computed(() => gravityEpochs.value.length)
/** 只有 timeVarying=true 且历元数 >1 时才启用播放器；单历元按静态场处理 */
const gravityTimeVarying = computed(
  () => Boolean(gravityManifest.value?.timeVarying && gravityEpochs.value.length > 1),
)
const currentGravityEpoch = computed<GravityEpoch | null>(
  () => gravityEpochs.value[gravityCurrentPos.value] ?? gravityEpochs.value[0] ?? null,
)
const gravityFrameIndex = computed(() => currentGravityEpoch.value?.index ?? 0)
const gravityCurrentLabel = computed(
  () => currentGravityEpoch.value?.label || GRAVITY_STATIC_LABEL,
)
const gravityCurrentTime = computed(() => {
  const epoch = currentGravityEpoch.value
  if (!epoch?.time) return ''
  const formatted = formatGravityEpochTime(epoch.time)
  return formatted && formatted !== epoch.label ? formatted : ''
})
const gravityTimeRangeText = computed(() => {
  const range = gravityManifest.value?.timeRange
  if (!range) return ''
  const start = formatGravityEpochTime(range.start)
  const end = formatGravityEpochTime(range.end)
  if (!start && !end) return ''
  if (start === end) return start
  return `${start || '—'} ~ ${end || '—'}`
})
const gravityLegendGradient = computed(() => buildGravityLegendGradient(gravityColormap.value))
const gravityRangeMinText = computed(() => formatGravityValue(gravityRange.value[0]))
const gravityRangeMaxText = computed(() => formatGravityValue(gravityRange.value[1]))
const gravityExaggerationText = computed(() => {
  const value = gravityExaggeration.value
  return Number.isInteger(value) ? String(value) : value.toFixed(1)
})
const gravityLoadingLabel = computed(() => {
  if (gravityLoadingKind.value === 'manifest') return '正在加载重力数据 manifest…'
  if (gravityLoadingKind.value === 'frame') return `正在加载历元「${gravityCurrentLabel.value}」帧…`
  return ''
})
const showGravityUi = computed(
  () => Boolean(activeGravityLayer.value || gravityManifest.value || gravityError.value),
)
/** 首次帧成功后才有值域默认值与控件；manifest 加载中/首帧失败时只显示错误与重试 */
const gravityControlsAvailable = computed(
  () => Boolean(gravityManifest.value && gravityRangeDefault.value),
)
const gravityPickValueText = computed(() => {
  const pick = gravityPick.value
  if (!pick || pick.value === null) return '—'
  return formatGravityValue(pick.value)
})
const gravityPickColor = computed(() => {
  const pick = gravityPick.value
  if (!pick || pick.value === null || !Number.isFinite(pick.value)) return 'transparent'
  const [min, max] = gravityRange.value
  const span = max - min
  const t = span > 0 ? Math.min(1, Math.max(0, (pick.value - min) / span)) : 0.5
  const [r, g, b] = sampleColormap(gravityColormap.value, t)
  return `rgb(${r}, ${g}, ${b})`
})

// ---------------------------------------------------------------------------
// 通用工具
// ---------------------------------------------------------------------------
function layerUrl(layer: WorkbenchLayerItem): string {
  const url = layer.serviceUrl || ''
  if (!url) return ''
  try {
    return toAbsoluteUrl(url)
  } catch {
    return url
  }
}

/**
 * CesiumTerrainProvider.fromUrl 接收的是「地形服务根地址」，会自动拼接 layer.json；
 * 控制面 serviceUrl 约定为 `/terrain/{slug}/layer.json?v={styleVersion}`，这里去掉末尾
 * layer.json 并保留 ?v 缓存参数，避免出现 /layer.json/layer.json 双拼请求。
 */
function terrainBaseUrl(layer: WorkbenchLayerItem): string {
  const raw = layerUrl(layer)
  if (!raw) return ''
  try {
    const url = new URL(raw, window.location.origin)
    url.pathname = url.pathname.replace(/\/layer\.json\/?$/i, '/')
    return url.toString()
  } catch {
    return raw
  }
}

function applySceneTheme() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const palette = isLight.value ? SCENE_LIGHT : SCENE_DARK
  const scene = viewer.scene
  scene.backgroundColor = Cesium.Color.fromCssColorString(palette.background)
  if (scene.globe) {
    scene.globe.baseColor = Cesium.Color.fromCssColorString(palette.globe)
    scene.globe.enableLighting = false
    scene.globe.showGroundAtmosphere = false
    scene.globe.depthTestAgainstTerrain = true
  }
  if (scene.skyBox) scene.skyBox.show = false
  if (scene.sun) scene.sun.show = false
  if (scene.moon) scene.moon.show = false
  if (scene.skyAtmosphere) scene.skyAtmosphere.show = false
  if (scene.fog) scene.fog.enabled = false
  viewer.scene.requestRender()
}

function applyBasemap() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  if (basemapMode.value === 'osm') {
    if (!osmLayer) {
      const provider = new Cesium.OpenStreetMapImageryProvider({
        url: 'https://tile.openstreetmap.org/',
      })
      osmLayer = viewer.imageryLayers.addImageryProvider(provider)
    } else {
      osmLayer.show = true
    }
  } else if (osmLayer) {
    osmLayer.show = false
  }
  viewer.scene.requestRender()
}

function resetCamera() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  viewer.camera.setView({
    destination: Cesium.Cartesian3.fromDegrees(105, 30, 19_500_000),
    orientation: {
      heading: 0,
      pitch: -Cesium.Math.PI_OVER_TWO,
      roll: 0,
    },
  })
  viewer.scene.requestRender()
}

function normalizedBboxForCamera(bbox: BboxTuple | null | undefined): BboxTuple | null {
  if (!bbox) return null
  const normalized = normalizeGravityBbox(bbox)
  return normalized ? [normalized[0], normalized[1], normalized[2], normalized[3]] : null
}

function flyToBbox(bbox: BboxTuple | null | undefined) {
  if (!Cesium || !viewer || viewer.isDestroyed() || !bbox) return
  const [rawWest, rawSouth, rawEast, rawNorth] = bbox
  if (![rawWest, rawSouth, rawEast, rawNorth].every((value) => Number.isFinite(value))) return
  const west = Math.min(rawWest, rawEast)
  const east = Math.max(rawWest, rawEast)
  const south = Math.min(rawSouth, rawNorth)
  const north = Math.max(rawSouth, rawNorth)
  const rectangle = Cesium.Rectangle.fromDegrees(
    Math.max(-180, west),
    Math.max(-89.9, south),
    Math.min(180, east),
    Math.min(89.9, north),
  )
  viewer.camera.flyTo({ destination: rectangle, duration: 0.9 })
}

/** gravity 专用的即时 2D fit：避免测试在 flyTo 动画途中截图/判空 */
function setGravityCameraTopDown(bbox: BboxTuple) {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const centerLon = (bbox[0] + bbox[2]) / 2
  const centerLat = (bbox[1] + bbox[3]) / 2
  const radius = Math.max(bboxSurfaceDistance(bbox) / 2, 25_000)
  const center = Cesium.Cartesian3.fromDegrees(centerLon, centerLat, 0)
  const sphere = new Cesium.BoundingSphere(center, radius)
  viewer.camera.flyToBoundingSphere(sphere, {
    offset: new Cesium.HeadingPitchRange(0, -Cesium.Math.PI_OVER_TWO, Math.max(radius * 2.5, 80_000)),
    duration: 0,
  })
  viewer.scene.requestRender()
}

function bboxSurfaceDistance(bbox: BboxTuple): number {
  if (!Cesium) return 200_000
  try {
    const geodesic = new Cesium.EllipsoidGeodesic(
      Cesium.Cartographic.fromDegrees(bbox[0], Math.max(-89.9, Math.min(89.9, bbox[1]))),
      Cesium.Cartographic.fromDegrees(bbox[2], Math.max(-89.9, Math.min(89.9, bbox[3]))),
    )
    return Number.isFinite(geodesic.surfaceDistance) ? geodesic.surfaceDistance : 200_000
  } catch {
    return 200_000
  }
}

function gravityReliefAmplitude(): number {
  const manifest = gravityManifest.value
  if (!manifest) return 150_000
  const distance = bboxSurfaceDistance(manifest.bbox)
  return Math.min(
    GRAVITY_RELIEF_MAX_AMPLITUDE_M,
    Math.max(GRAVITY_RELIEF_MIN_AMPLITUDE_M, distance * GRAVITY_RELIEF_AMPLITUDE_RATIO),
  )
}

/** 3D 起伏：倾斜视角 + 相机适配，确保起伏清晰可见（即时切换，避免动画中途截图） */
function setGravityCameraRelief(bbox: BboxTuple) {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const centerLon = (bbox[0] + bbox[2]) / 2
  const centerLat = Math.max(-80, Math.min(80, (bbox[1] + bbox[3]) / 2))
  const distance = bboxSurfaceDistance(bbox)
  const radius = Math.max(distance / 2, 20_000)
  const amplitude = gravityReliefAmplitude() * gravityExaggeration.value
  const center = Cesium.Cartesian3.fromDegrees(centerLon, centerLat, amplitude * 0.25)
  const sphere = new Cesium.BoundingSphere(center, radius)
  viewer.camera.flyToBoundingSphere(sphere, {
    offset: new Cesium.HeadingPitchRange(0, -Cesium.Math.toRadians(38), Math.max(radius * 2.7, 60_000)),
    duration: 0,
  })
  viewer.scene.requestRender()
}

function gravityFitTarget(manifest: GravityManifest): BboxTuple {
  // 数据真实地理位置以 manifest 显式 bbox 为准；仅当 manifest 缺省 bbox 时才用 layer.bbox，
  // 避免 harness / 图层元数据 bbox 与网格范围不一致时相机对空。
  if (manifest.bboxSource === 'manifest') {
    return [manifest.bbox[0], manifest.bbox[1], manifest.bbox[2], manifest.bbox[3]]
  }
  const layerBbox = normalizedBboxForCamera(activeGravityLayer.value?.bbox)
  if (layerBbox) return layerBbox
  return [manifest.bbox[0], manifest.bbox[1], manifest.bbox[2], manifest.bbox[3]]
}

function fitGravityCamera(force = false) {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const manifest = gravityManifest.value
  if (!manifest) return
  const key = `${gravityLayerSignature.value}|${gravityMode.value}`
  if (!force && gravityCameraFitKey === key) return
  gravityCameraFitKey = key
  const target = gravityFitTarget(manifest)
  if (gravityMode.value === '3d') setGravityCameraRelief(target)
  else setGravityCameraTopDown(target)
}

function maybeFitGravityCamera(force = false) {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  // 3D Tiles 场景沿用原有 zoomTo(tileset) 视角；gravity-only 场景由 gravity 相机适配
  if (tilesetMap.size > 0 && !force) return
  fitGravityCamera(force)
}

function applySceneCameraFallback() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  if (tilesetMap.size > 0) return
  const terrainLayer = visible3dLayers.value.find((layer) => layer.serviceType === 'terrain')
  const bbox = normalizedBboxForCamera(terrainLayer?.bbox)
  if (bbox) flyToBbox(bbox)
  else resetCamera()
}

// ---------------------------------------------------------------------------
// 3D Tiles 白模高亮 / 属性表（保留 SceneWorkbench 行为）
// ---------------------------------------------------------------------------
function clearHighlight() {
  if (highlightedFeature) {
    try {
      ;(highlightedFeature as { color?: unknown }).color = highlightedHadOriginalColor
        ? highlightedOriginalColor
        : undefined
    } catch {
      // 已销毁的要素忽略即可
    }
  }
  highlightedFeature = null
  highlightedOriginalColor = undefined
  highlightedHadOriginalColor = false
}

function applyHighlight(feature: import('@/utils/sceneFeatures').TilesFeatureLike) {
  if (!Cesium) return
  if (highlightedFeature === feature) return
  clearHighlight()
  try {
    const currentColor = (feature as { color?: unknown }).color
    highlightedHadOriginalColor = currentColor !== undefined
    highlightedOriginalColor = currentColor
    ;(feature as { color?: unknown }).color = Cesium.Color.fromCssColorString(
      TILES_FEATURE_HIGHLIGHT_COLOR,
    )
  } catch {
    highlightedHadOriginalColor = false
  }
  highlightedFeature = feature
  viewer?.scene.requestRender()
}

function findLayerForFeature(
  feature: import('@/utils/sceneFeatures').TilesFeatureLike,
): WorkbenchLayerItem | null {
  const primitive =
    (feature as { tileset?: unknown; primitive?: unknown }).tileset ??
    (feature as { primitive?: unknown }).primitive
  if (primitive) {
    for (const entry of tilesetMap.values()) {
      if (
        entry.tileset === primitive ||
        entry.tileset === (feature as { tileset?: unknown }).tileset
      ) {
        return entry.layer
      }
    }
  }
  return visible3dLayers.value.find((layer) => layer.serviceType === '3dtiles') || null
}

function closeFeaturePopup() {
  sceneFeatureOpen.value = false
}

function handlePicked(picked: unknown) {
  if (!props.enableFeatureInfo) return
  if (!isTilesFeatureLike(picked)) {
    clearHighlight()
    closeFeaturePopup()
    viewer?.scene.requestRender()
    return
  }
  applyHighlight(picked)
  const layer = findLayerForFeature(picked)
  const table: SceneFeatureTableData = buildSceneFeatureTable(picked)
  const view = table.features[0]
  const layerName = layer?.name ?? '三维白模'
  const protocolLabel = layer ? formatServiceVersionLabel('3dtiles', layer.serviceVersion) : '3D Tiles'
  const requestLabel = layer ? layerUrl(layer) : ''
  const rawContent = JSON.stringify(
    {
      layer: layerName,
      serviceUrl: requestLabel,
      featureId: view.featureId,
      properties: view.raw,
    },
    null,
    2,
  )
  sceneFeatureEntry.value = {
    layerName,
    protocolLabel,
    requestLabel,
    rawContent,
    features: table.features,
    columns: table.columns,
    debugOpen: false,
  }
  sceneFeatureOpen.value = true
}

function pickFeatureAt(clientX: number, clientY: number): boolean {
  if (!viewer || viewer.isDestroyed()) return false
  const canvas = viewer.scene.canvas
  const rect = canvas.getBoundingClientRect()
  const picked = viewer.scene.pick(new Cesium!.Cartesian2(clientX - rect.left, clientY - rect.top))
  handlePicked(picked)
  return isTilesFeatureLike(picked)
}

function sceneCell(feature: FeatureInfoFeatureView, column: string): FeatureInfoPropertyRow {
  const property = feature.properties.find((item) => item.key === column)
  if (property) return property
  return { key: column, value: undefined, displayText: '—', copyText: '', isEmpty: true }
}

function copySceneProperty(property: FeatureInfoPropertyRow, feature: FeatureInfoFeatureView) {
  const owner = feature.featureId ? `白模要素 ${feature.featureId}` : '白模要素'
  void copyText(
    property.copyText,
    property.isEmpty
      ? `属性「${property.key}」（${owner}）为空，已复制空值`
      : `已复制属性值「${property.key}」（${owner}）`,
  )
}

function copySceneFeatureId(feature: FeatureInfoFeatureView) {
  if (!feature.featureId) return
  void copyText(feature.featureId, '已复制白模要素 ID')
}

function copySceneTable() {
  const entry = sceneFeatureEntry.value
  if (!entry) return
  void copyText(
    formatFeatureInfoGridTsv(entry.features, entry.columns),
    `已复制白模属性表（${entry.features.length} 行 × ${entry.columns.length} 列）`,
  )
}

function copySceneUrl() {
  const entry = sceneFeatureEntry.value
  if (!entry) return
  void copyText(entry.requestLabel, '已复制模型服务 URL')
}

function copySceneRaw() {
  const entry = sceneFeatureEntry.value
  if (!entry) return
  void copyText(entry.rawContent, '已复制白模要素原始 JSON')
}

// ---------------------------------------------------------------------------
// 地形 / 3D Tiles 刷新（保留原逻辑，仅把 camera 回退条件与 gravity 协同）
// ---------------------------------------------------------------------------
function disposeTilesets() {
  if (viewer && !viewer.isDestroyed()) {
    for (const entry of tilesetMap.values()) {
      try {
        viewer.scene.primitives.remove(entry.tileset)
      } catch {
        // ignore
      }
    }
  }
  tilesetMap.clear()
  loadedTilesetCount.value = 0
}

async function refreshSceneLayers() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const seq = ++refreshSeq
  const layers = visible3dLayers.value
  const terrainLayers = layers.filter((layer) => layer.serviceType === 'terrain')
  const tilesLayers = layers.filter((layer) => layer.serviceType === '3dtiles')

  layerLoading.value = true
  loadErrors.value = []
  clearHighlight()
  closeFeaturePopup()
  disposeTilesets()

  // 1) terrain：同一时刻只使用一个 CesiumTerrainProvider；无可见地形时回退椭球
  const terrainLayer = terrainLayers[0]
  activeTerrainLabel.value = ''
  if (terrainLayer) {
    const url = terrainBaseUrl(terrainLayer)
    try {
      if (!url) throw new Error('缺少 terrain layer.json 地址')
      const provider = await Cesium.CesiumTerrainProvider.fromUrl(url)
      if (seq !== refreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
      viewer.terrainProvider = provider
      activeTerrainLabel.value = terrainLayer.name
    } catch (err) {
      if (seq !== refreshSeq || unmounted) return
      loadErrors.value.push(
        `地形图层「${terrainLayer.name}」加载失败：${err instanceof Error ? err.message : String(err)}`,
      )
      if (viewer && !viewer.isDestroyed()) {
        viewer.terrainProvider = new Cesium.EllipsoidTerrainProvider()
      }
    }
  } else if (viewer && !viewer.isDestroyed()) {
    viewer.terrainProvider = new Cesium.EllipsoidTerrainProvider()
  }
  if (seq !== refreshSeq || unmounted) return

  // 2) 3D Tiles：逐图层加载并自动 viewer.zoomTo(tileset)
  let firstLoadedTileset: import('cesium').Cesium3DTileset | null = null
  for (const layer of tilesLayers) {
    if (seq !== refreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
    const url = layerUrl(layer)
    if (!url) {
      loadErrors.value.push(`3D Tiles 图层「${layer.name}」缺少服务地址，已跳过`)
      continue
    }
    try {
      const tileset = await Cesium.Cesium3DTileset.fromUrl(url, {
        maximumScreenSpaceError: 16,
      })
      if (seq !== refreshSeq || unmounted || !viewer || viewer.isDestroyed()) {
        try {
          tileset.destroy()
        } catch {
          // ignore
        }
        return
      }
      viewer.scene.primitives.add(tileset)
      tilesetMap.set(String(layer.id), { tileset, layer })
      loadedTilesetCount.value = tilesetMap.size
      if (!firstLoadedTileset) firstLoadedTileset = tileset
      // 自动缩放至 3D Tiles 范围；不阻塞其余图层加载
      void viewer.zoomTo(tileset).catch(() => undefined)
    } catch (err) {
      if (seq !== refreshSeq || unmounted) return
      loadErrors.value.push(
        `3D Tiles 图层「${layer.name}」加载失败：${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }

  if (seq !== refreshSeq || unmounted) return
  if (!tilesLayers.length) {
    if (!activeGravityLayer.value) {
      const bbox = normalizedBboxForCamera(terrainLayer?.bbox)
      if (bbox) flyToBbox(bbox)
      else resetCamera()
    }
    // 有 gravity 图层时：由 loadActiveGravity 在首帧成功后做相机适配，避免互相覆盖
  } else if (!firstLoadedTileset && terrainLayer?.bbox) {
    flyToBbox(terrainLayer.bbox)
  }
  layerLoading.value = false
}

// ---------------------------------------------------------------------------
// gravity：数据源 / 清理 / 渲染
// ---------------------------------------------------------------------------
function ensureGravityDataSources() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  if (!gravity2dDataSource) {
    gravity2dDataSource = new Cesium.CustomDataSource('gravity-field-2d')
    void viewer.dataSources.add(gravity2dDataSource).catch(() => undefined)
  }
  if (!gravity3dDataSource) {
    gravity3dDataSource = new Cesium.CustomDataSource('gravity-field-3d')
    void viewer.dataSources.add(gravity3dDataSource).catch(() => undefined)
  }
}

function clearGravity2D() {
  if (gravity2dDataSource) {
    try {
      gravity2dDataSource.entities.removeAll()
    } catch {
      // ignore
    }
  }
  gravityRectMaterial = null
}

function clearGravity3D() {
  if (gravity3dDataSource) {
    try {
      gravity3dDataSource.entities.removeAll()
    } catch {
      // ignore
    }
  }
  gravityReliefCells.value = 0
  gravityDownsampled.value = false
  gravityReliefSampleWidth.value = 0
  gravityReliefSampleHeight.value = 0
}

function clearGravityVisuals() {
  clearGravity2D()
  clearGravity3D()
  viewer?.scene.requestRender()
}

function renderGravity2D() {
  if (!Cesium || !viewer || viewer.isDestroyed()) throw new GravityFieldError('Cesium 场景不可用，无法渲染重力数据', 'UNKNOWN')
  const manifest = gravityManifest.value
  const frame = gravityFrame.value
  if (!manifest || !frame) return
  ensureGravityDataSources()
  const ds = gravity2dDataSource
  if (!ds) throw new GravityFieldError('重力数据源初始化失败', 'UNKNOWN')
  const canvas = buildGravityCanvas(frame, manifest.grid.width, manifest.grid.height, {
    colormap: gravityColormap.value,
    range: gravityRange.value,
  })
  // 透明像素保留 alpha=0；透明度交给材质 color.alpha（改滑块无需重建图像）
  const imageUrl = canvas.toDataURL('image/png')
  const [west, south, east, north] = manifest.bbox
  const material = new Cesium.ImageMaterialProperty({
    image: imageUrl,
    color: Cesium.Color.WHITE.withAlpha(Math.min(1, Math.max(0, gravityOpacity.value))),
    transparent: false,
  })
  ds.entities.removeAll()
  ds.entities.add({
    id: 'gravity-field-rectangle',
    name: `重力数据 ${gravityLayerName.value || manifest.quantity}`,
    rectangle: {
      coordinates: Cesium.Rectangle.fromDegrees(west, south, east, north),
      material,
    },
  })
  gravityRectMaterial = material
  viewer.scene.requestRender()
}

function applyGravity2DOpacity() {
  if (!Cesium || !gravityRectMaterial) return
  gravityRectMaterial.color = Cesium.Color.WHITE.withAlpha(
    Math.min(1, Math.max(0, gravityOpacity.value)),
  )
  viewer?.scene.requestRender()
}

function renderGravity3D() {
  if (!Cesium || !viewer || viewer.isDestroyed()) throw new GravityFieldError('Cesium 场景不可用，无法渲染 3D 起伏', 'UNKNOWN')
  const manifest = gravityManifest.value
  const frame = gravityFrame.value
  clearGravity3D()
  if (!manifest || !frame) return
  ensureGravityDataSources()
  const ds = gravity3dDataSource
  if (!ds) throw new GravityFieldError('重力数据 3D 数据源初始化失败', 'UNKNOWN')
  const build = buildGravityReliefCells(frame, manifest.grid, {
    colormap: gravityColormap.value,
    range: gravityRange.value,
    maxCells: GRAVITY_RELIEF_MAX_CELLS,
  })
  gravityDownsampled.value = build.downsampled
  gravityReliefSampleWidth.value = build.sampleWidth
  gravityReliefSampleHeight.value = build.sampleHeight
  const alpha = Math.min(1, Math.max(0, gravityOpacity.value))
  const amplitude = gravityReliefAmplitude() * gravityExaggeration.value
  const outline = build.cells.length <= 400
  const outlineColor = Cesium.Color.fromCssColorString(isLight.value ? '#0f172a' : '#0b1120').withAlpha(0.35)
  for (const cell of build.cells) {
    const top = GRAVITY_RELIEF_BASE_HEIGHT_M + cell.normalized * amplitude
    const color = Cesium.Color.fromBytes(
      cell.rgb[0],
      cell.rgb[1],
      cell.rgb[2],
      Math.round(alpha * 255),
    )
    const south = Math.max(-89.9, cell.south)
    const north = Math.min(89.9, cell.north)
    const hierarchy = new Cesium.PolygonHierarchy(
      Cesium.Cartesian3.fromDegreesArray([
        cell.west, south,
        cell.east, south,
        cell.east, north,
        cell.west, north,
      ]),
    )
    ds.entities.add({
      id: `gravity-cell-${cell.row}-${cell.col}`,
      name: `重力数据单元 r${cell.row} c${cell.col}`,
      polygon: {
        hierarchy,
        height: top,
        extrudedHeight: 0,
        material: color,
        outline,
        outlineColor,
      },
    })
  }
  gravityReliefCells.value = build.cells.length
  viewer.scene.requestRender()
}

function renderGravityForCurrentMode(): boolean {
  if (!Cesium || !viewer || viewer.isDestroyed()) return false
  try {
    if (gravityMode.value === '3d') {
      clearGravity2D()
      renderGravity3D()
    } else {
      clearGravity3D()
      renderGravity2D()
    }
    return true
  } catch (err) {
    gravityReady.value = false
    gravityFrame.value = null
    gravityPick.value = null
    gravityError.value = gravityErrorMessage(err, 'frame')
    gravityFailedAt.value = 'frame'
    clearGravityVisuals()
    return false
  }
}

function gravityErrorMessage(err: unknown, phase: 'manifest' | 'frame'): string {
  if (err instanceof GravityFieldError) return err.message
  const detail = err instanceof Error ? err.message : String(err)
  if (phase === 'manifest') {
    return `重力数据 manifest 加载失败：${detail || '网络请求失败'}`
  }
  return `重力数据帧加载失败：${detail || '网络请求失败'}`
}

function isAbortError(err: unknown): boolean {
  return Boolean(err && typeof err === 'object' && (err as { name?: string }).name === 'AbortError')
}

function abortGravityRequests() {
  if (gravityManifestAbort) {
    try {
      gravityManifestAbort.abort()
    } catch {
      // ignore
    }
    gravityManifestAbort = null
  }
  if (gravityFrameAbort) {
    try {
      gravityFrameAbort.abort()
    } catch {
      // ignore
    }
    gravityFrameAbort = null
  }
}

// ---------------------------------------------------------------------------
// gravity：时间轴播放器
// ---------------------------------------------------------------------------
function clearGravityPlayTimer() {
  if (gravityPlayTimer !== null) {
    window.clearTimeout(gravityPlayTimer)
    gravityPlayTimer = null
  }
}

function stopGravityPlayback() {
  gravityPlaying.value = false
  clearGravityPlayTimer()
}

function scheduleGravityPlaybackTick() {
  clearGravityPlayTimer()
  if (!gravityPlaying.value || unmounted) return
  const delay = Math.max(80, Math.round(GRAVITY_PLAY_BASE_MS / gravitySpeed.value))
  gravityPlayTimer = window.setTimeout(() => {
    gravityPlayTimer = null
    if (!gravityPlaying.value || unmounted) return
    const count = gravityEpochs.value.length
    if (count <= 1) {
      stopGravityPlayback()
      return
    }
    if (gravityLoadingKind.value !== 'idle') {
      // 当前帧仍在加载：等待完成后继续，避免跳过历元
      scheduleGravityPlaybackTick()
      return
    }
    const next = gravityCurrentPos.value + 1
    if (next >= count) {
      if (gravityLoop.value) {
        setGravityEpoch(0, { fromPlayback: true })
        scheduleGravityPlaybackTick()
      } else {
        stopGravityPlayback()
      }
      return
    }
    setGravityEpoch(next, { fromPlayback: true })
    if (next >= count - 1 && !gravityLoop.value) {
      // 循环关闭：到达末帧后立即停住并暂停
      stopGravityPlayback()
    } else {
      scheduleGravityPlaybackTick()
    }
  }, delay)
}

function toggleGravityPlay() {
  if (!gravityTimeVarying.value) return
  if (gravityPlaying.value) {
    stopGravityPlayback()
    return
  }
  if (gravityCurrentPos.value >= gravityEpochs.value.length - 1) {
    setGravityEpoch(0, { fromPlayback: true })
  }
  gravityPlaying.value = true
  scheduleGravityPlaybackTick()
}

function setGravitySpeed(speed: GravityPlaybackSpeed) {
  gravitySpeed.value = speed
  if (gravityPlaying.value) scheduleGravityPlaybackTick()
}

function toggleGravityLoop() {
  gravityLoop.value = !gravityLoop.value
}

function stepGravityEpoch(delta: number) {
  const count = gravityEpochs.value.length
  if (count <= 0) return
  let next = gravityCurrentPos.value + delta
  if (next >= count) next = gravityLoop.value ? 0 : count - 1
  if (next < 0) next = gravityLoop.value ? count - 1 : 0
  if (next === gravityCurrentPos.value) return
  setGravityEpoch(next)
}

function onGravityEpochInput(event: Event) {
  const raw = Math.round(Number((event.target as HTMLInputElement).value))
  if (!Number.isFinite(raw)) return
  const count = gravityEpochs.value.length
  if (count <= 0) return
  const next = Math.min(count - 1, Math.max(0, raw))
  if (next !== gravityCurrentPos.value) setGravityEpoch(next)
}

function setGravityEpoch(position: number, options: { fromPlayback?: boolean } = {}) {
  const count = gravityEpochs.value.length
  if (count <= 0) return
  const next = Math.min(count - 1, Math.max(0, Math.floor(position)))
  if (next === gravityCurrentPos.value) return
  gravityCurrentPos.value = next
  gravityPick.value = null
  if (!options.fromPlayback) {
    // 手动跳转会清掉旧的待处理帧请求；播放中的 tick 由 schedule 等待 loading 完成
    void loadCurrentGravityFrame()
  } else {
    void loadCurrentGravityFrame()
  }
}

// ---------------------------------------------------------------------------
// gravity：manifest / 帧加载（seq + AbortController 防竞态；Map 缓存）
// ---------------------------------------------------------------------------
async function loadCurrentGravityFrame() {
  if (!Cesium || !viewer || viewer.isDestroyed() || unmounted) return
  const manifest = gravityManifest.value
  if (!manifest) return
  const epoch = manifest.epochs[gravityCurrentPos.value] ?? manifest.epochs[0]
  if (!epoch) return
  const generation = gravityGeneration
  const frameUrl = resolveFrameUrl(gravityManifestUrl, epoch.file)
  gravityActiveFrameUrl = frameUrl
  const cached = gravityFrameCache.get(frameUrl)
  if (cached) {
    gravityError.value = ''
    gravityFailedAt.value = null
    gravityLoadingKind.value = 'idle'
    applyGravityFrameData(cached)
    return
  }
  const seq = ++gravityFrameSeq
  if (gravityFrameAbort) {
    try {
      gravityFrameAbort.abort()
    } catch {
      // ignore
    }
  }
  const controller = new AbortController()
  gravityFrameAbort = controller
  // 进入新帧：先撤下旧帧，避免旧帧被误当成新历元（ready=false + loading）
  gravityReady.value = false
  gravityFrame.value = null
  gravityPick.value = null
  gravityError.value = ''
  gravityFailedAt.value = null
  gravityLoadingKind.value = 'frame'
  clearGravityVisuals()
  try {
    let response: Response
    try {
      response = await fetch(frameUrl, {
        signal: controller.signal,
        cache: 'no-store',
        headers: { Accept: 'application/octet-stream' },
      })
    } catch (err) {
      if (isAbortError(err)) return
      throw new GravityFieldError(
        `历元「${epoch.label}」的帧加载失败：网络请求失败（${err instanceof Error ? err.message : String(err)}）`,
        'FRAME_HTTP',
      )
    }
    if (generation !== gravityGeneration || seq !== gravityFrameSeq || unmounted) return
    if (!response.ok) {
      throw new GravityFieldError(
        `历元「${epoch.label}」的帧加载失败（HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}）`,
        'FRAME_HTTP',
      )
    }
    const buffer = await response.arrayBuffer()
    if (generation !== gravityGeneration || seq !== gravityFrameSeq || unmounted) return
    let parsed: Float32Array
    try {
      parsed = parseGravityFrame(buffer, manifest.grid.width, manifest.grid.height)
    } catch (err) {
      if (err instanceof GravityFieldError) {
        throw new GravityFieldError(`历元「${epoch.label}」${err.message}`, err.code)
      }
      throw err
    }
    if (!computeGravityFrameRange(parsed)) {
      throw new GravityFieldError(
        `历元「${epoch.label}」的帧没有有效数值（全部为 NaN/Infinity）`,
        'EMPTY',
      )
    }
    if (generation !== gravityGeneration || seq !== gravityFrameSeq || unmounted) return
    gravityFrameCache.set(frameUrl, parsed)
    gravityLoadingKind.value = 'idle'
    applyGravityFrameData(parsed)
  } catch (err) {
    if (generation !== gravityGeneration || seq !== gravityFrameSeq || unmounted) return
    if (isAbortError(err)) return
    gravityLoadingKind.value = 'idle'
    gravityReady.value = false
    gravityFrame.value = null
    gravityError.value = gravityErrorMessage(err, 'frame')
    gravityFailedAt.value = 'frame'
    gravityPick.value = null
    clearGravityVisuals()
  } finally {
    if (gravityFrameAbort === controller) gravityFrameAbort = null
  }
}

function applyGravityFrameData(frame: Float32Array): boolean {
  const manifest = gravityManifest.value
  if (!manifest || !Cesium || !viewer || viewer.isDestroyed()) return false
  gravityFrame.value = frame
  gravityLoadingKind.value = 'idle'
  const first = !gravityFirstFrameApplied
  if (first) {
    const defaultRange = resolveGravityRange(frame, manifest.valueRange)
    if (!defaultRange) {
      gravityError.value = '重力数据首帧没有有效数值（全部为 NaN/Infinity）'
      gravityFailedAt.value = 'frame'
      gravityReady.value = false
      gravityFrame.value = null
      clearGravityVisuals()
      return false
    }
    gravityRangeDefault.value = [defaultRange[0], defaultRange[1]]
    gravityRange.value = [defaultRange[0], defaultRange[1]]
    gravityRangeError.value = ''
    syncGravityRangeDrafts()
  }
  const rendered = renderGravityForCurrentMode()
  if (!rendered) return false
  gravityFirstFrameApplied = true
  gravityReady.value = true
  gravityError.value = ''
  gravityFailedAt.value = null
  if (first) maybeFitGravityCamera()
  viewer.scene.requestRender()
  return true
}

async function loadActiveGravity() {
  if (!ready.value || !Cesium || !viewer || viewer.isDestroyed() || unmounted) return
  const layer = activeGravityLayer.value
  const generation = ++gravityGeneration
  gravityFrameSeq += 1
  abortGravityRequests()
  stopGravityPlayback()
  clearGravityPlayTimer()
  clearGravityState()
  gravityLayerName.value = layer?.name || ''
  if (!layer) {
    gravityLoadingKind.value = 'idle'
    gravityManifestUrl = ''
    applySceneCameraFallback()
    return
  }
  const manifestUrl = buildGravityManifestUrl(layer.serviceUrl, layer.styleVersion, layer.slug)
  gravityManifestUrl = manifestUrl
  gravityLoadingKind.value = 'manifest'
  const controller = new AbortController()
  gravityManifestAbort = controller
  try {
    let response: Response
    try {
      response = await fetch(manifestUrl, {
        signal: controller.signal,
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
    } catch (err) {
      if (isAbortError(err)) return
      throw new GravityFieldError(
        `重力数据 manifest 加载失败：网络请求失败（${err instanceof Error ? err.message : String(err)}）`,
        'MANIFEST_HTTP',
      )
    }
    if (generation !== gravityGeneration || unmounted) return
    if (!response.ok) {
      throw new GravityFieldError(
        `重力数据 manifest 加载失败（HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}）`,
        'MANIFEST_HTTP',
      )
    }
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      throw new GravityFieldError('重力数据 manifest 解析失败：返回内容不是有效的 JSON', 'MANIFEST')
    }
    if (generation !== gravityGeneration || unmounted) return
    let parsed: GravityManifest
    try {
      parsed = parseGravityManifest(payload, { manifestUrl })
    } catch (err) {
      if (err instanceof GravityFieldError) throw err
      throw new GravityFieldError(
        `重力数据 manifest 解析失败：${err instanceof Error ? err.message : String(err)}`,
        'MANIFEST',
      )
    }
    if (generation !== gravityGeneration || unmounted) return
    gravityManifest.value = parsed
    gravityLayerName.value = layer.name || parsed.name || '重力数据'
    gravityCurrentPos.value = 0
    gravityLoadingKind.value = 'idle'
    await loadCurrentGravityFrame()
  } catch (err) {
    if (generation !== gravityGeneration || unmounted || isAbortError(err)) return
    gravityLoadingKind.value = 'idle'
    gravityReady.value = false
    gravityFrame.value = null
    gravityManifest.value = null
    gravityError.value = gravityErrorMessage(err, 'manifest')
    gravityFailedAt.value = 'manifest'
    gravityPick.value = null
    clearGravityVisuals()
  } finally {
    if (gravityManifestAbort === controller) gravityManifestAbort = null
  }
}

function clearGravityState() {
  gravityManifest.value = null
  gravityFrame.value = null
  gravityReady.value = false
  gravityError.value = ''
  gravityFailedAt.value = null
  gravityLoadingKind.value = 'idle'
  gravityPick.value = null
  gravityFrameCache.clear()
  gravityManifestUrl = ''
  gravityActiveFrameUrl = ''
  gravityRangeDefault.value = null
  gravityRangeError.value = ''
  gravityRangeMinDraft.value = ''
  gravityRangeMaxDraft.value = ''
  gravityFirstFrameApplied = false
  gravityCameraFitKey = ''
  gravityReliefCells.value = 0
  gravityDownsampled.value = false
  gravityReliefSampleWidth.value = 0
  gravityReliefSampleHeight.value = 0
  gravityCurrentPos.value = 0
  gravityExaggeration.value = 1
  gravityExaggerationDraft.value = '1'
  clearGravityVisuals()
}

function retryGravity() {
  if (unmounted) return
  if (gravityFailedAt.value === 'frame' && gravityManifest.value) {
    gravityError.value = ''
    gravityFailedAt.value = null
    void loadCurrentGravityFrame()
  } else {
    void loadActiveGravity()
  }
}

// ---------------------------------------------------------------------------
// gravity：控件处理
// ---------------------------------------------------------------------------
function syncGravityRangeDrafts() {
  gravityRangeMinDraft.value = String(gravityRange.value[0])
  gravityRangeMaxDraft.value = String(gravityRange.value[1])
  gravityRangeError.value = ''
}

function applyGravityRangeDrafts() {
  const minText = gravityRangeMinDraft.value.trim()
  const maxText = gravityRangeMaxDraft.value.trim()
  if (!minText || !maxText) {
    gravityRangeError.value = '请输入完整的最小值与最大值'
    return
  }
  const min = Number(minText)
  const max = Number(maxText)
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    gravityRangeError.value = '值域必须为有效数字'
    return
  }
  const valid = normalizeGravityRange([min, max])
  if (!valid) {
    gravityRangeError.value = '最小值必须小于最大值，当前输入未应用'
    return
  }
  gravityRangeError.value = ''
  if (gravityRange.value[0] === valid[0] && gravityRange.value[1] === valid[1]) return
  gravityRange.value = [valid[0], valid[1]]
}

function onGravityRangeMinInput(event: Event) {
  gravityRangeMinDraft.value = (event.target as HTMLInputElement).value
  applyGravityRangeDrafts()
}

function onGravityRangeMaxInput(event: Event) {
  gravityRangeMaxDraft.value = (event.target as HTMLInputElement).value
  applyGravityRangeDrafts()
}

function resetGravityRange() {
  const fallback = gravityRangeDefault.value
  if (!fallback) return
  gravityRange.value = [fallback[0], fallback[1]]
  syncGravityRangeDrafts()
}

function onGravityOpacityInput(event: Event) {
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  gravityOpacity.value = Math.min(1, Math.max(0, value))
}

function onGravityExaggerationInput(event: Event) {
  const raw = (event.target as HTMLInputElement).value
  gravityExaggerationDraft.value = raw
  const value = Number(raw)
  if (!Number.isFinite(value) || value <= 0) return
  const clamped = Math.min(10, Math.max(0.5, value))
  if (clamped !== value) gravityExaggerationDraft.value = String(clamped)
  if (gravityExaggeration.value !== clamped) gravityExaggeration.value = clamped
}

function toggleGravityMode() {
  gravityMode.value = gravityMode.value === '3d' ? '2d' : '3d'
}

function closeGravityPick() {
  gravityPick.value = null
}

// ---------------------------------------------------------------------------
// gravity：鼠标点查（优先于 3D Tiles 点查；bbox 外回落到原有逻辑）
// ---------------------------------------------------------------------------
function pickLonLatAt(position: import('cesium').Cartesian2): { lon: number; lat: number } | null {
  if (!Cesium || !viewer || viewer.isDestroyed()) return null
  let cartesian: import('cesium').Cartesian3 | undefined
  try {
    const ray = viewer.camera.getPickRay(position)
    if (ray) cartesian = viewer.scene.globe.pick(ray, viewer.scene)
  } catch {
    cartesian = undefined
  }
  if (!cartesian) {
    try {
      cartesian = viewer.camera.pickEllipsoid(position, viewer.scene.globe.ellipsoid)
    } catch {
      cartesian = undefined
    }
  }
  if (!cartesian) return null
  try {
    const cartographic = Cesium.Cartographic.fromCartesian(cartesian)
    return {
      lon: Cesium.Math.toDegrees(cartographic.longitude),
      lat: Cesium.Math.toDegrees(cartographic.latitude),
    }
  } catch {
    return null
  }
}

function tryGravityPickAt(position: import('cesium').Cartesian2): boolean {
  const manifest = gravityManifest.value
  const frame = gravityFrame.value
  if (!gravityReady.value || !manifest || !frame) return false
  const coord = pickLonLatAt(position)
  if (!coord) return false
  const [west, south, east, north] = manifest.bbox
  if (coord.lon < west || coord.lon > east || coord.lat < south || coord.lat > north) {
    if (gravityPick.value) gravityPick.value = null
    return false
  }
  const value = sampleGravityValue(frame, manifest.grid, coord.lon, coord.lat)
  const epoch = currentGravityEpoch.value
  let epochTime = ''
  if (epoch?.time) {
    const formatted = formatGravityEpochTime(epoch.time)
    if (formatted && formatted !== epoch.label) epochTime = formatted
  }
  gravityPick.value = {
    lon: coord.lon,
    lat: coord.lat,
    value,
    epochLabel: epoch?.label || '—',
    epochTime,
    epochIndex: epoch?.index ?? 0,
    quantity: manifest.quantity,
    unit: manifest.unit,
  }
  clearHighlight()
  closeFeaturePopup()
  viewer?.scene.requestRender()
  return true
}

function handleSceneClick(position: import('cesium').Cartesian2) {
  if (!viewer || viewer.isDestroyed()) return
  if (tryGravityPickAt(position)) return
  handlePicked(viewer.scene.pick(position))
}

// ---------------------------------------------------------------------------
// Cesium 场景初始化 / 销毁
// ---------------------------------------------------------------------------
async function initScene() {
  if (!containerRef.value) return
  try {
    Cesium = await loadCesium()
  } catch (err) {
    engineLoading.value = false
    loadErrors.value.push(
      `Cesium 三维引擎加载失败：${err instanceof Error ? err.message : String(err)}`,
    )
    return
  }
  if (unmounted || !containerRef.value) return

  try {
    viewer = new Cesium.Viewer(containerRef.value, {
      animation: false,
      baseLayerPicker: false,
      baseLayer: false,
      fullscreenButton: false,
      geocoder: false,
      homeButton: false,
      infoBox: false,
      navigationHelpButton: false,
      navigationInstructionsInitiallyVisible: false,
      sceneModePicker: false,
      selectionIndicator: false,
      shouldAnimate: false,
      timeline: false,
      terrainProvider: new Cesium.EllipsoidTerrainProvider(),
      contextOptions: {
        webgl: {
          preserveDrawingBuffer: true,
        },
      },
    })
  } catch (err) {
    engineLoading.value = false
    loadErrors.value.push(
      `Cesium 三维场景初始化失败：${err instanceof Error ? err.message : String(err)}`,
    )
    return
  }

  applySceneTheme()
  applyBasemap()
  resetCamera()
  ensureGravityDataSources()
  // 关闭 Cesium 默认的实体拾取/双击跟踪/鼠标移动选择处理器，仅保留相机交互与我们的点击拾取
  const widgetHandler = viewer.cesiumWidget.screenSpaceEventHandler
  for (const eventType of [
    Cesium.ScreenSpaceEventType.LEFT_CLICK,
    Cesium.ScreenSpaceEventType.LEFT_DOUBLE_CLICK,
    Cesium.ScreenSpaceEventType.RIGHT_CLICK,
    Cesium.ScreenSpaceEventType.MOUSE_MOVE,
  ]) {
    try {
      widgetHandler.removeInputAction(eventType)
    } catch {
      // ignore missing default actions
    }
  }
  clickHandler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas)
  clickHandler.setInputAction((movement: { position: import('cesium').Cartesian2 }) => {
    if (!viewer || viewer.isDestroyed()) return
    handleSceneClick(movement.position)
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK)

  ready.value = true
  engineLoading.value = false
  emit('ready')
  void refreshSceneLayers()
  void loadActiveGravity()
}

// ---------------------------------------------------------------------------
// watchers
// ---------------------------------------------------------------------------
watch(isLight, () => {
  applySceneTheme()
  if (gravityReady.value && gravityMode.value === '3d') {
    // 3D 轮廓线颜色跟随主题重建
    if (!renderGravityForCurrentMode()) return
  }
})
watch(basemapMode, () => {
  applyBasemap()
})
watch(sceneSignature, () => {
  if (ready.value) void refreshSceneLayers()
})
watch(gravityLayerSignature, () => {
  if (ready.value) void loadActiveGravity()
})
watch(
  () => props.focusBbox,
  (bbox) => {
    if (bbox && ready.value) flyToBbox(bbox)
  },
)
watch([gravityColormap, gravityRange], () => {
  if (!gravityReady.value) return
  if (gravityMode.value === '2d') {
    try {
      renderGravity2D()
    } catch (err) {
      gravityReady.value = false
      gravityError.value = gravityErrorMessage(err, 'frame')
      gravityFailedAt.value = 'frame'
      gravityPick.value = null
      clearGravityVisuals()
    }
  } else {
    renderGravityForCurrentMode()
  }
})
watch(gravityOpacity, () => {
  if (!gravityReady.value) return
  if (gravityMode.value === '2d') {
    applyGravity2DOpacity()
  } else {
    renderGravityForCurrentMode()
  }
})
watch(gravityExaggeration, () => {
  if (!gravityReady.value || gravityMode.value !== '3d') return
  renderGravityForCurrentMode()
})
watch(gravityMode, () => {
  if (!gravityReady.value) return
  const rendered = renderGravityForCurrentMode()
  if (!rendered) return
  // 模式切换属于明确的用户操作：重新适配相机（3D 倾斜 / 2D 顶视）
  if (tilesetMap.size === 0) fitGravityCamera(true)
})

onMounted(() => {
  void initScene()
})

onBeforeUnmount(() => {
  unmounted = true
  refreshSeq += 1
  gravityGeneration += 1
  gravityFrameSeq += 1
  abortGravityRequests()
  stopGravityPlayback()
  clearGravityPlayTimer()
  gravityPick.value = null
  gravityFrameCache.clear()
  clearHighlight()
  try {
    clickHandler?.destroy()
  } catch {
    // ignore
  }
  clickHandler = null
  try {
    if (viewer && !viewer.isDestroyed()) viewer.destroy()
  } catch {
    // ignore
  }
  viewer = null
  Cesium = null
  tilesetMap.clear()
  osmLayer = null
  gravity2dDataSource = null
  gravity3dDataSource = null
  gravityRectMaterial = null
})

defineExpose({
  flyToBbox,
  resetCamera,
  handlePicked,
  pickFeatureAt,
  retryGravity,
  getState: () => ({
    ready: ready.value,
    layerLoading: layerLoading.value,
    tilesetCount: tilesetMap.size,
    terrainLayer: activeTerrainLabel.value,
    basemapMode: basemapMode.value,
    background: viewer?.scene.backgroundColor
      ? [
          Math.round(viewer.scene.backgroundColor.red * 255),
          Math.round(viewer.scene.backgroundColor.green * 255),
          Math.round(viewer.scene.backgroundColor.blue * 255),
        ]
      : null,
    highlightedFeatureId:
      (highlightedFeature as { featureId?: unknown } | null)?.featureId ?? null,
    popupOpen: sceneFeatureOpen.value,
    gravity: {
      ready: gravityReady.value,
      loadingKind: gravityLoadingKind.value,
      error: gravityError.value,
      frameIndex: gravityFrameIndex.value,
      position: gravityCurrentPos.value,
      epochCount: gravityEpochCount.value,
      epochLabel: gravityCurrentLabel.value,
      colormap: gravityColormap.value,
      mode: gravityMode.value,
      timeVarying: gravityTimeVarying.value,
      opacity: gravityOpacity.value,
      range: [gravityRange.value[0], gravityRange.value[1]],
      exaggeration: gravityExaggeration.value,
      reliefCells: gravityReliefCells.value,
      downsampled: gravityDownsampled.value,
      sampleWidth: gravityReliefSampleWidth.value,
      sampleHeight: gravityReliefSampleHeight.value,
      manifestUrl: gravityManifestUrl,
      frameUrl: gravityActiveFrameUrl,
      pick: gravityPick.value ? { ...gravityPick.value } : null,
      playing: gravityPlaying.value,
      speed: gravitySpeed.value,
      loop: gravityLoop.value,
    },
  }),
  getViewer: () => viewer,
})
</script>

<template>
  <div
    class="gis-scene-shell gis-gravity-workbench relative w-full overflow-hidden rounded-lg border border-cyan-500/25 shadow-[0_12px_36px_-16px_rgba(0,0,0,0.8)]"
    :style="{ height, backgroundColor: isLight ? '#e8f1f8' : '#050b16' }"
    data-cesium-workbench
    :data-scene-ready="ready ? 'true' : 'false'"
    :data-tileset-count="loadedTilesetCount"
    :data-terrain-layer="activeTerrainLabel"
    :data-basemap="basemapMode"
    :data-gravity-ready="gravityReady ? 'true' : 'false'"
    :data-gravity-frame="gravityFrameIndex"
    :data-gravity-colormap="gravityColormap"
    :data-gravity-mode="gravityMode"
    :data-gravity-time-varying="gravityTimeVarying ? 'true' : 'false'"
    :data-gravity-relief-cells="gravityReliefCells"
    :data-gravity-downsampled="gravityDownsampled ? 'true' : 'false'"
    aria-label="Cesium 三维与重力数据场景"
  >
    <div ref="containerRef" class="gis-cesium-container h-full w-full" />

    <!-- Top-left toolbar: no-basemap / OSM switch & reset view -->
    <div class="gis-scene-toolbar absolute left-3 top-3 z-10 flex items-center gap-2">
      <div class="gis-scene-basemap-switch rounded-md border border-cyan-500/25 bg-[#0b1120]/90 p-0.5 shadow-lg backdrop-blur">
        <NRadioGroup v-model:value="basemapMode" size="small">
          <NRadioButton value="blank">无底图</NRadioButton>
          <NRadioButton value="osm">OSM</NRadioButton>
        </NRadioGroup>
      </div>
      <NButton
        size="small"
        class="!border-cyan-500/25 !bg-[#0b1120]/90 !text-cyan-300 hover:!border-cyan-400"
        title="重置三维视角"
        aria-label="重置三维视角"
        @click="resetCamera"
      >
        <template #icon><NIcon><LocateOutline /></NIcon></template>
      </NButton>
    </div>

    <!-- Cesium 3D status -->
    <div
      class="gis-scene-status pointer-events-none absolute right-3 top-3 z-10 max-w-[calc(100%-290px)] truncate rounded border border-cyan-500/20 bg-[#0b1120]/85 px-2.5 py-1 font-mono-code text-[10px] text-cyan-300/90 shadow"
      :title="statusText"
    >
      {{ statusText }}
    </div>

    <!-- Layer/terrain loading warnings -->
    <div v-if="loadErrors.length" class="absolute left-3 right-14 top-14 z-10 max-w-md">
      <NAlert type="warning">
        <template #icon><NIcon><WarningOutline /></NIcon></template>
        <div class="space-y-1 text-xs leading-relaxed">
          <div v-for="(message, index) in loadErrors" :key="index">{{ message }}</div>
          <button
            type="button"
            class="gis-copy-btn mt-1"
            @click="loadErrors = []"
          >知道了</button>
        </div>
      </NAlert>
    </div>

    <!-- 3D 空态卡片：没有可见的地形 / 3D Tiles / 重力数据图层 -->
    <div
      v-if="ready && !hasVisible3dLayers && !layerLoading"
      class="gis-scene-empty absolute inset-x-4 top-1/2 z-10 mx-auto max-w-md -translate-y-1/2 rounded-lg border border-cyan-500/20 bg-[#0b1120]/85 px-4 py-4 text-center text-xs leading-relaxed text-slate-300 shadow-lg backdrop-blur"
      data-cesium-empty
      role="status"
    >
      <div class="gis-scene-empty-title text-sm font-semibold text-cyan-200">暂无可预览的三维场景图层</div>
      <p class="mt-1.5 mb-0">
        当前没有可见的地形、3D Tiles 或重力数据图层。请在左侧勾选 terrain / 3D Tiles / gravity_field 图层后再查看 Cesium 场景。
      </p>
      <div v-if="showSwitchOpenLayers" class="mt-3 flex justify-center">
        <button
          type="button"
          class="gis-switch-openlayers-btn"
          data-cesium-switch-openlayers
          data-switch-openlayers
          title="切回 OpenLayers 2D 地图"
          @click="emit('switch-open-layers')"
        >
          切回 OpenLayers
        </button>
      </div>
    </div>

    <!-- 重力数据控制面板 -->
    <aside
      v-if="showGravityUi"
      class="gis-gravity-panel absolute right-3 top-12 z-20 flex max-w-[calc(100%-24px)] flex-col overflow-hidden rounded-lg border shadow-xl backdrop-blur"
      :class="{ 'gis-gravity-panel--with-player': gravityTimeVarying }"
      data-gravity-panel
      aria-label="重力数据控制面板"
    >
      <div class="gis-gravity-panel-head flex shrink-0 items-start justify-between gap-2 px-3 py-2">
        <div class="min-w-0">
          <div class="gis-gravity-kicker font-mono-code text-[10px] uppercase tracking-[0.12em]">
            重力数据
          </div>
          <div class="gis-gravity-name truncate text-sm font-semibold">
            {{ gravityLayerName || gravityManifest?.name || '重力数据' }}
          </div>
        </div>
        <span
          v-if="gravityReady"
          class="gis-gravity-state is-ready mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
        >READY</span>
        <span
          v-else-if="gravityError"
          class="gis-gravity-state is-error mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
        >ERROR</span>
        <span
          v-else
          class="gis-gravity-state mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
        >LOADING</span>
      </div>

      <!-- 轻量 loading（manifest / 新帧） -->
      <div
        v-if="gravityLoadingKind !== 'idle'"
        class="gis-gravity-loading flex shrink-0 items-center gap-2"
        data-gravity-loading
        role="status"
      >
        <NSpin size="small" />
        <span>{{ gravityLoadingLabel }}</span>
      </div>

      <!-- 错误态 + 重试（固定在滚动区之上，窄容器也可见） -->
      <div
        v-if="gravityError"
        class="gis-gravity-error shrink-0"
        data-gravity-error
        role="alert"
      >
        <div class="flex items-start gap-2">
          <NIcon class="mt-0.5 shrink-0 text-sm"><WarningOutline /></NIcon>
          <div class="min-w-0 space-y-1">
            <div class="font-medium">重力数据加载失败</div>
            <div class="break-words text-[11px] leading-relaxed">{{ gravityError }}</div>
            <button
              type="button"
              class="gis-gravity-retry mt-1"
              data-gravity-retry
              @click="retryGravity"
            >重试</button>
          </div>
        </div>
      </div>

      <div class="gis-gravity-panel-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-2.5">
        <!-- manifest 摘要（quantity / unit / 网格 / 时变 / 时间范围） -->
        <div
          v-if="gravityManifest"
          class="gis-gravity-summary"
          :data-gravity-epoch-count="gravityEpochCount"
          :data-gravity-time-range="gravityTimeRangeText"
        >
          <div class="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span class="gis-gravity-title text-[13px] font-semibold" data-gravity-quantity>
              {{ gravityManifest.quantity }}
            </span>
            <span class="gis-gravity-unit font-mono-code text-xs" data-gravity-unit>
              {{ gravityManifest.unit }}
            </span>
          </div>
          <div class="gis-gravity-sub mt-0.5 text-[11px] leading-relaxed">
            {{ gravityLayerName || gravityManifest.name || '重力数据' }} · {{ gravityManifest.fieldType }} · v{{ gravityManifest.schemaVersion }}
          </div>
          <div class="gis-gravity-meta mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[11px]">
            <span>网格 <b class="font-mono-code" data-gravity-grid>{{ gravityManifest.grid.width }} × {{ gravityManifest.grid.height }}</b></span>
            <span>
              {{ gravityTimeVarying ? `时变 · ${gravityEpochCount} 历元` : `${GRAVITY_STATIC_LABEL} · ${gravityEpochCount} 历元` }}
            </span>
            <span v-if="gravityManifest.bboxSource === 'default'" class="gis-gravity-warn">bbox 缺省为全球</span>
          </div>
          <div v-if="gravityTimeRangeText" class="gis-gravity-meta mt-0.5 text-[11px]">
            时间范围 <span class="font-mono-code">{{ gravityTimeRangeText }}</span>
          </div>
          <div v-if="gravityTimeVarying" class="gis-gravity-meta mt-0.5 text-[11px]">
            当前历元 <span class="font-mono-code">{{ gravityCurrentPos + 1 }} / {{ gravityEpochCount }}</span>
            · <span class="font-mono-code">{{ gravityCurrentLabel }}</span>
          </div>
        </div>

        <!-- 控件 -->
        <template v-if="gravityControlsAvailable">
          <!-- 色带 -->
          <div class="gis-gravity-section">
            <div class="gis-gravity-section-head">
              <span>色带</span>
              <span class="gis-gravity-muted font-mono-code text-[10px]">{{ GRAVITY_COLORMAP_LABELS[gravityColormap] }}</span>
            </div>
            <div class="mt-1.5 grid grid-cols-3 gap-1.5" role="group" aria-label="重力数据色带">
              <button
                v-for="name in GRAVITY_COLORMAPS"
                :key="name"
                type="button"
                class="gis-gravity-colormap-btn"
                :class="{ 'is-active': gravityColormap === name }"
                :data-gravity-colormap="name"
                :aria-pressed="gravityColormap === name ? 'true' : 'false'"
                :title="GRAVITY_COLORMAP_LABELS[name]"
                @click="gravityColormap = name"
              >
                <span class="gis-gravity-swatch" :style="{ background: buildGravityLegendGradient(name) }" />
                <span>{{ name }}</span>
              </button>
            </div>
          </div>

          <!-- 值域拉伸 -->
          <div class="gis-gravity-section">
            <div class="gis-gravity-section-head">
              <span>值域拉伸</span>
              <span class="gis-gravity-muted font-mono-code text-[10px]">{{ gravityManifest?.unit }}</span>
            </div>
            <div class="mt-1.5 flex items-center gap-1.5">
              <input
                type="number"
                class="gis-gravity-input min-w-0 flex-1"
                data-gravity-range-min
                step="any"
                inputmode="decimal"
                aria-label="值域最小值"
                placeholder="min"
                :value="gravityRangeMinDraft"
                @input="onGravityRangeMinInput"
              >
              <span class="gis-gravity-muted text-[11px]">–</span>
              <input
                type="number"
                class="gis-gravity-input min-w-0 flex-1"
                data-gravity-range-max
                step="any"
                inputmode="decimal"
                aria-label="值域最大值"
                placeholder="max"
                :value="gravityRangeMaxDraft"
                @input="onGravityRangeMaxInput"
              >
              <button
                type="button"
                class="gis-gravity-mini-btn shrink-0"
                data-gravity-range-reset
                title="恢复默认值域（manifest.valueRange，缺省时为首帧 min/max）"
                @click="resetGravityRange"
              >重置</button>
            </div>
            <div
              v-if="gravityRangeError"
              class="gis-gravity-range-error mt-1 text-[10px] leading-relaxed"
              data-gravity-range-error
              role="alert"
            >{{ gravityRangeError }}</div>
            <div v-else class="gis-gravity-muted mt-1 text-[10px]">
              当前应用：<span class="font-mono-code">{{ gravityRangeMinText }} ~ {{ gravityRangeMaxText }}</span>
              <span v-if="gravityManifest && gravityManifest.unit !== '—'" class="ml-1">{{ gravityManifest.unit }}</span>
            </div>
          </div>

          <!-- 透明度 -->
          <div class="gis-gravity-section">
            <div class="gis-gravity-section-head">
              <span>透明度</span>
              <span class="gis-gravity-muted font-mono-code text-[10px]">{{ Math.round(gravityOpacity * 100) }}%</span>
            </div>
            <input
              type="range"
              class="gis-gravity-range mt-1 w-full"
              data-gravity-opacity
              min="0"
              max="1"
              step="0.01"
               aria-label="重力数据透明度"
              :value="gravityOpacity"
              @input="onGravityOpacityInput"
            >
          </div>

          <!-- 3D 起伏 -->
          <div class="gis-gravity-section">
            <div class="gis-gravity-section-head items-center">
              <span>3D 起伏夸张</span>
              <button
                type="button"
                class="gis-gravity-toggle"
                :class="{ 'is-on': gravityMode === '3d' }"
                role="switch"
                data-gravity-relief-toggle
                :aria-checked="gravityMode === '3d' ? 'true' : 'false'"
                :aria-label="gravityMode === '3d' ? '关闭 3D 起伏模式' : '开启 3D 起伏模式'"
                @click="toggleGravityMode"
              >
                <span class="gis-gravity-switch-track"><span class="gis-gravity-switch-dot" /></span>
                <span class="font-mono-code text-[10px]">{{ gravityMode === '3d' ? '3D' : '2D' }}</span>
              </button>
            </div>
            <div class="mt-1.5 flex items-center gap-2">
              <label class="gis-gravity-muted shrink-0 whitespace-nowrap text-[11px]" for="gravity-exaggeration-input">夸张系数</label>
              <input
                id="gravity-exaggeration-input"
                type="number"
                class="gis-gravity-input gis-gravity-exaggeration-input"
                data-gravity-exaggeration
                min="0.5"
                max="10"
                step="0.5"
                inputmode="decimal"
                aria-label="3D 起伏夸张系数"
                :value="gravityExaggerationDraft"
                @input="onGravityExaggerationInput"
              >
              <span class="gis-gravity-muted text-[11px]">×</span>
              <span v-if="gravityMode === '3d'" class="gis-gravity-muted ml-auto text-right font-mono-code text-[10px]">
                单元 {{ gravityReliefCells }}
              </span>
            </div>
            <div v-if="gravityMode === '3d'" class="gis-gravity-muted mt-1 text-[10px] leading-relaxed">
              <template v-if="gravityDownsampled">
                大网格已块平均降采样至 {{ gravityReliefSampleWidth }} × {{ gravityReliefSampleHeight }}（≤ {{ 1500 }} 单元）。
              </template>
              <template v-else>逐网格单元按归一化值 × {{ gravityExaggerationText }} 起伏，可调夸张系数。</template>
              切回 2D 会清除 3D 单元并恢复矩形栅格。
            </div>
          </div>

          <div class="gis-gravity-hint">
            左键点击场景（bbox 内）采样数值与单位；bbox 外仍沿用 3D Tiles 白模点查。
            <template v-if="gravityTimeVarying">下方时间轴可播放历元，倍速 0.5× / 1× / 2× / 4×。</template>
          </div>
        </template>

        <div v-else-if="!gravityError && !gravityManifest" class="gis-gravity-muted py-3 text-[11px] leading-relaxed">
          正在准备重力数据…
        </div>
      </div>
    </aside>

    <!-- 鼠标点查卡片 -->
    <div
      v-if="gravityPick"
      class="gis-gravity-pick absolute z-30 overflow-hidden rounded-lg border shadow-2xl backdrop-blur"
      data-gravity-pick
      role="dialog"
      aria-label="重力数据点查结果"
    >
      <div class="gis-gravity-pick-head flex items-center justify-between gap-2 px-2.5 py-1.5">
        <span class="gis-gravity-kicker font-mono-code text-[10px] uppercase tracking-[0.1em]">重力数据点查</span>
        <button
          type="button"
          class="gis-gravity-close"
          data-gravity-pick-close
          aria-label="关闭重力数据点查"
          title="关闭"
          @click="closeGravityPick"
        >
          <NIcon><CloseOutline /></NIcon>
        </button>
      </div>
      <div class="gis-gravity-pick-body px-2.5 pb-2.5 pt-1">
        <div class="flex items-center gap-2">
          <span class="gis-gravity-pick-dot" :style="{ background: gravityPickColor }" />
          <span class="gis-gravity-pick-value font-mono-code text-base font-semibold" data-gravity-pick-value>
            {{ gravityPickValueText }}
          </span>
          <span class="gis-gravity-unit font-mono-code text-xs" data-gravity-pick-unit>{{ gravityPick.unit }}</span>
        </div>
        <div v-if="gravityPick.value === null" class="gis-gravity-muted mt-1 text-[10px] leading-relaxed" data-gravity-pick-empty>
          该位置无有效数值（NaN / Infinity 按无数据处理），请尝试相邻位置。
        </div>
        <div class="gis-gravity-pick-rows mt-1.5">
          <div class="gis-gravity-popup-row">
            <span class="gis-gravity-popup-label">经度</span>
            <span class="gis-gravity-popup-value font-mono-code" data-gravity-pick-lon>{{ gravityPick.lon.toFixed(5) }}°</span>
          </div>
          <div class="gis-gravity-popup-row">
            <span class="gis-gravity-popup-label">纬度</span>
            <span class="gis-gravity-popup-value font-mono-code" data-gravity-pick-lat>{{ gravityPick.lat.toFixed(5) }}°</span>
          </div>
          <div class="gis-gravity-popup-row">
            <span class="gis-gravity-popup-label">物理量</span>
            <span class="gis-gravity-popup-value">{{ gravityPick.quantity }}</span>
          </div>
          <div class="gis-gravity-popup-row">
            <span class="gis-gravity-popup-label">历元</span>
            <span class="gis-gravity-popup-value">
              {{ gravityPick.epochLabel }}<template v-if="gravityPick.epochTime"> · {{ gravityPick.epochTime }}</template>
              <span class="gis-gravity-muted font-mono-code"> #{{ gravityPick.epochIndex }}</span>
            </span>
          </div>
        </div>
        <div class="gis-gravity-muted mt-1.5 text-[10px] leading-relaxed">
          双线性采样（当前帧 · 色带与值域变化时同步更新）
        </div>
      </div>
    </div>

    <!-- 色标图例（DOM 悬浮；与渲染共用同一 LUT 与当前值域） -->
    <div
      v-if="gravityManifest && gravityReady && !sceneFeatureOpen"
      class="gis-gravity-legend absolute z-20 rounded-lg border shadow-lg backdrop-blur"
      :class="{ 'gis-gravity-legend--with-player': gravityTimeVarying }"
      data-gravity-legend
    >
      <div class="flex items-baseline justify-between gap-2">
        <span class="gis-gravity-legend-title truncate text-xs font-semibold">{{ gravityManifest.quantity }}</span>
        <span class="gis-gravity-legend-unit shrink-0 font-mono-code text-[11px]">{{ gravityManifest.unit }}</span>
      </div>
      <div
        class="gis-gravity-legend-bar"
        :style="{ background: gravityLegendGradient }"
        data-gravity-legend-gradient
      />
      <div class="gis-gravity-legend-scale flex items-center justify-between font-mono-code text-[10px]">
        <span data-gravity-legend-min>{{ gravityRangeMinText }}</span>
        <span data-gravity-legend-max>{{ gravityRangeMaxText }}</span>
      </div>
      <div class="gis-gravity-legend-meta mt-1 flex items-center justify-between gap-2 text-[10px]">
        <span class="font-mono-code">{{ gravityColormap }}</span>
        <span v-if="gravityMode === '3d'">3D 起伏 ×{{ gravityExaggerationText }}</span>
        <span v-else>{{ gravityTimeVarying ? gravityCurrentLabel : GRAVITY_STATIC_LABEL }}</span>
      </div>
    </div>

    <!-- 底部时间轴播放器（仅 timeVarying=true 且历元数 >1） -->
    <div
      v-if="gravityTimeVarying && gravityManifest"
      class="gis-gravity-player absolute bottom-2.5 left-1/2 z-20 flex -translate-x-1/2 flex-col gap-1.5 rounded-xl border px-2.5 pb-2 pt-1.5 shadow-2xl backdrop-blur"
      data-gravity-player
      aria-label="重力数据时间轴播放器"
    >
      <div class="gis-gravity-player-row flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          class="gis-gravity-transport-btn"
          data-gravity-prev
          aria-label="上一历元"
          title="上一历元"
          @click="stepGravityEpoch(-1)"
        >‹</button>
        <button
          type="button"
          class="gis-gravity-transport-btn is-primary min-w-[58px]"
          data-gravity-play
          :aria-label="gravityPlaying ? '暂停时间轴' : '播放时间轴'"
          :aria-pressed="gravityPlaying ? 'true' : 'false'"
          :title="gravityPlaying ? '暂停' : '播放'"
          @click="toggleGravityPlay"
        >{{ gravityPlaying ? '暂停' : '播放' }}</button>
        <button
          type="button"
          class="gis-gravity-transport-btn"
          data-gravity-next
          aria-label="下一历元"
          title="下一历元"
          @click="stepGravityEpoch(1)"
        >›</button>
        <div class="gis-gravity-player-time flex min-w-0 flex-1 items-baseline gap-1.5 px-1">
          <span class="gis-gravity-player-label truncate text-xs font-semibold" data-gravity-time-label>{{ gravityCurrentLabel }}</span>
          <span v-if="gravityCurrentTime" class="gis-gravity-player-sub truncate font-mono-code text-[10px]">{{ gravityCurrentTime }}</span>
          <span class="gis-gravity-epoch-counter ml-auto shrink-0 font-mono-code text-[10px]" data-gravity-epoch-counter>
            {{ gravityCurrentPos + 1 }} / {{ gravityEpochCount }}
          </span>
        </div>
      </div>
      <div class="gis-gravity-player-row flex flex-wrap items-center gap-x-2 gap-y-1">
        <input
          type="range"
          class="gis-gravity-epoch-range min-w-[96px] flex-1"
          data-gravity-epoch
          :min="0"
          :max="Math.max(0, gravityEpochCount - 1)"
          step="1"
          aria-label="选择历元"
          :value="gravityCurrentPos"
          @input="onGravityEpochInput"
        >
        <div class="flex items-center gap-0.5" role="group" aria-label="播放倍速">
          <button
            v-for="speed in GRAVITY_SPEEDS"
            :key="speed"
            type="button"
            class="gis-gravity-speed-btn"
            :class="{ 'is-active': gravitySpeed === speed }"
            :data-gravity-speed="String(speed)"
            :aria-pressed="gravitySpeed === speed ? 'true' : 'false'"
            :aria-label="`播放倍速 ${speed} 倍`"
            @click="setGravitySpeed(speed)"
          >{{ speed }}×</button>
        </div>
        <button
          type="button"
          class="gis-gravity-loop-btn"
          :class="{ 'is-on': gravityLoop }"
          data-gravity-loop
          role="switch"
          :aria-checked="gravityLoop ? 'true' : 'false'"
          :aria-label="gravityLoop ? '循环播放：开' : '循环播放：关'"
          :title="gravityLoop ? '循环播放：开（点击关闭）' : '循环播放：关（点击开启）'"
          @click="toggleGravityLoop"
        >循环<span class="gis-gravity-loop-dot" /></button>
      </div>
    </div>

    <!-- Loading overlay（engine / terrain / 3D Tiles；gravity 有独立轻量 loading） -->
    <div
      v-if="engineLoading || layerLoading"
      class="gis-scene-loading pointer-events-none absolute inset-0 z-[15] flex items-center justify-center bg-[#050b16]/45"
    >
      <div class="flex items-center gap-2 rounded-md border border-cyan-500/25 bg-[#0b1120]/90 px-3 py-2 text-xs text-cyan-200 shadow-xl">
        <NSpin size="small" />
        <span>{{ engineLoading ? '正在加载 Cesium 三维引擎…' : '正在加载地形与 3D Tiles…' }}</span>
      </div>
    </div>

    <!-- Bottom hint（有播放器时让位给播放器；gravity 文案自适应） -->
    <div
      v-if="ready && !gravityTimeVarying"
      class="gis-scene-hint pointer-events-none absolute bottom-2 right-2 z-10 rounded border border-cyan-500/20 bg-[#0b1120]/80 px-2 py-1 font-mono-code text-[10px] text-slate-400 shadow"
    >
      {{ gravityManifest ? '左键点击重力数据采样 · bbox 外沿用白模点查' : '左键点击白模要素高亮并查看横向属性表' }}
    </div>

    <!-- 白模要素横向属性表（复用 GetFeatureInfo 横向属性表样式与交互，保留原行为） -->
    <div
      v-if="sceneFeatureOpen && sceneFeatureEntry"
      class="gis-feature-popup gis-scene-feature-popup absolute bottom-10 left-3 z-20 overflow-hidden rounded-lg border border-cyan-500/35 bg-[#0b1120]/95 shadow-2xl backdrop-blur"
    >
      <div class="gis-feature-popup-header flex items-center justify-between gap-2 border-b border-cyan-500/20 bg-[#111d35] px-3 py-2">
        <span class="truncate font-mono-code text-sm font-semibold text-cyan-200">
          白模要素属性 · {{ sceneFeatureEntry.layerName }}
        </span>
        <NButton
          text
          size="tiny"
          class="!shrink-0 !text-slate-400 hover:!text-cyan-300"
          aria-label="关闭白模属性表"
          @click="closeFeaturePopup"
        >
          <template #icon><NIcon><CloseOutline /></NIcon></template>
        </NButton>
      </div>
      <div class="gis-feature-popup-body overflow-y-auto p-3">
        <div class="gis-feature-entry">
          <div class="gis-feature-entry-head flex flex-wrap items-start justify-between gap-2">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono-code text-xs">
                <span class="font-medium text-cyan-200">{{ sceneFeatureEntry.layerName }}</span>
                <span class="text-cyan-300/90">{{ sceneFeatureEntry.protocolLabel }}</span>
                <span class="text-amber-300/90">白模高亮要素</span>
              </div>
            </div>
            <div class="gis-feature-head-actions flex items-center gap-2">
              <span class="gis-hit-count shrink-0 font-mono-code text-xs text-cyan-300/90">
                共命中 {{ sceneFeatureEntry.features.length }} 条要素
              </span>
              <button
                type="button"
                class="gis-copy-btn"
                title="复制全部命中白模要素属性表（TSV）"
                @click="copySceneTable"
              >复制整表</button>
            </div>
          </div>

          <div class="gis-feature-table-wrap mt-2">
            <table class="gis-feature-table">
              <thead>
                <tr>
                  <th scope="col" class="gis-feature-table-id-col" data-column="__feature_id">要素 ID</th>
                  <th
                    v-for="column in sceneFeatureEntry.columns"
                    :key="column"
                    scope="col"
                    :data-column="column"
                  >{{ column }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(feature, featureIndex) in sceneFeatureEntry.features"
                  :key="feature.index"
                  :data-feature-index="featureIndex"
                >
                  <td class="gis-feature-table-id-cell" data-column="__feature_id">
                    <div class="gis-feature-id-cell">
                      <span class="gis-feature-row-index">#{{ featureIndex + 1 }}</span>
                      <span class="gis-feature-id" :title="feature.featureId ?? '未提供'">
                        {{ feature.featureId ?? `白模要素 #${featureIndex + 1}` }}
                      </span>
                      <button
                        v-if="feature.featureId"
                        type="button"
                        class="gis-copy-btn"
                        :title="`复制白模要素 ID：${feature.featureId}`"
                        :aria-label="`复制白模要素 ID ${feature.featureId}`"
                        @click="copySceneFeatureId(feature)"
                      >复制</button>
                    </div>
                  </td>
                  <td
                    v-for="column in sceneFeatureEntry.columns"
                    :key="column"
                    class="gis-feature-table-val"
                    :data-column="column"
                  >
                    <div class="gis-feature-value-cell">
                      <span
                        class="gis-feature-value-text"
                        :class="{ 'gis-empty-value': sceneCell(feature, column).isEmpty }"
                      >{{ sceneCell(feature, column).displayText }}</span>
                      <button
                        v-if="!sceneCell(feature, column).isEmpty"
                        type="button"
                        class="gis-copy-btn gis-cell-copy-btn shrink-0"
                        :title="`复制白模属性值：${column}（要素 ${featureIndex + 1}）`"
                        :aria-label="`复制白模属性值 ${column} 要素 ${featureIndex + 1}`"
                        @click="copySceneProperty(sceneCell(feature, column), feature)"
                      >复制</button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="sceneFeatureEntry.columns.length === 0" class="gis-feature-table-empty mt-1.5">
            该白模要素暂无属性字段
          </div>

          <div class="gis-feature-debug mt-2">
            <button
              type="button"
              class="gis-debug-toggle"
              :aria-expanded="sceneFeatureEntry.debugOpen ? 'true' : 'false'"
              @click="sceneFeatureEntry.debugOpen = !sceneFeatureEntry.debugOpen"
            >
              <span class="gis-debug-caret">{{ sceneFeatureEntry.debugOpen ? '▾' : '▸' }}</span>
              查看原始 JSON / 模型服务 URL
            </button>
            <div v-if="sceneFeatureEntry.debugOpen" class="gis-feature-debug-body mt-2">
              <div class="mb-2 flex items-center justify-between gap-2">
                <span class="font-mono-code text-[10px] text-slate-500">模型服务 URL</span>
                <button type="button" class="gis-copy-btn" @click="copySceneUrl">复制 URL</button>
              </div>
              <div class="gis-debug-url font-mono-code text-[10px]">
                {{ sceneFeatureEntry.requestLabel || '（当前图层无服务 URL）' }}
              </div>
              <div class="mb-1 mt-3 flex items-center justify-between gap-2">
                <span class="font-mono-code text-[10px] text-slate-500">原始 JSON（要素属性）</span>
                <button type="button" class="gis-copy-btn" @click="copySceneRaw">复制原始 JSON</button>
              </div>
              <pre class="gis-debug-raw mb-0 mt-1 whitespace-pre-wrap break-all font-mono-code text-[10px]">{{ sceneFeatureEntry.rawContent }}</pre>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* ==========================================================================
   原有 Cesium 容器样式（与 SceneWorkbench 一致）
   ========================================================================== */
.gis-cesium-container :deep(.cesium-viewer),
.gis-cesium-container :deep(.cesium-viewer-cesiumWidgetContainer),
.gis-cesium-container :deep(.cesium-widget),
.gis-cesium-container :deep(.cesium-widget canvas) {
  width: 100%;
  height: 100%;
}

/* 禁用 Cesium 默认多余小部件（动画/时间轴/全屏/底图选择/场景模式/GI 等） */
.gis-cesium-container :deep(.cesium-viewer-animationContainer),
.gis-cesium-container :deep(.cesium-viewer-timelineContainer),
.gis-cesium-container :deep(.cesium-viewer-toolbar),
.gis-cesium-container :deep(.cesium-viewer-fullscreenContainer),
.gis-cesium-container :deep(.cesium-viewer-geocoderContainer),
.gis-cesium-container :deep(.cesium-viewer-infoBoxContainer),
.gis-cesium-container :deep(.cesium-viewer-selectionIndicatorContainer),
.gis-cesium-container :deep(.cesium-viewer-homeButton),
.gis-cesium-container :deep(.cesium-viewer-sceneModePickerWrapper),
.gis-cesium-container :deep(.cesium-viewer-navigationHelpButtonWrapper) {
  display: none !important;
}

.gis-cesium-container :deep(.cesium-viewer-bottom) {
  left: 10px;
  bottom: 5px;
}

.gis-cesium-container :deep(.cesium-widget-credits) {
  font-size: 9px;
  opacity: 0.72;
}

.gis-cesium-container :deep(.cesium-widget canvas) {
  outline: none;
}

.gis-scene-feature-popup {
  max-width: calc(100% - 24px);
}

/* ==========================================================================
   gravity 主题变量（scoped；html.light 覆盖；不依赖 main.css）
   ========================================================================== */
.gis-gravity-workbench {
  --gg-panel-bg: rgba(9, 16, 30, 0.93);
  --gg-panel-border: rgba(34, 211, 238, 0.3);
  --gg-border-soft: rgba(148, 163, 184, 0.24);
  --gg-control-bg: rgba(15, 23, 42, 0.88);
  --gg-text: #cbd5e1;
  --gg-text-strong: #f1f5f9;
  --gg-muted: #94a3b8;
  --gg-accent: #22d3ee;
  --gg-accent-contrast: #04212a;
  --gg-accent-soft: rgba(34, 211, 238, 0.13);
  --gg-legend-bg: rgba(5, 11, 22, 0.9);
  --gg-error-bg: rgba(127, 29, 29, 0.28);
  --gg-error-border: rgba(248, 113, 113, 0.48);
  --gg-error-text: #fecaca;
  --gg-warn: #fbbf24;
  --gg-shadow: 0 14px 38px -16px rgba(0, 0, 0, 0.85);
  color: var(--gg-text);
}

html.light .gis-gravity-workbench {
  --gg-panel-bg: rgba(255, 255, 255, 0.95);
  --gg-panel-border: rgba(14, 116, 144, 0.28);
  --gg-border-soft: rgba(100, 116, 139, 0.25);
  --gg-control-bg: rgba(241, 245, 249, 0.95);
  --gg-text: #334155;
  --gg-text-strong: #0f172a;
  --gg-muted: #64748b;
  --gg-accent: #0e7490;
  --gg-accent-contrast: #ffffff;
  --gg-accent-soft: rgba(14, 116, 144, 0.1);
  --gg-legend-bg: rgba(255, 255, 255, 0.94);
  --gg-error-bg: rgba(254, 226, 226, 0.86);
  --gg-error-border: rgba(220, 38, 38, 0.4);
  --gg-error-text: #991b1b;
  --gg-warn: #b45309;
  --gg-shadow: 0 14px 38px -18px rgba(15, 23, 42, 0.4);
}

/* ==========================================================================
   控制面板
   ========================================================================== */
.gis-gravity-panel {
  width: 268px;
  top: 48px;
  right: 12px;
  max-height: calc(100% - 66px);
  background: var(--gg-panel-bg);
  border-color: var(--gg-panel-border);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

.gis-gravity-panel--with-player {
  max-height: calc(100% - 164px);
}

.gis-gravity-panel-head {
  border-bottom: 1px solid var(--gg-border-soft);
}

.gis-gravity-kicker {
  color: var(--gg-accent);
}

.gis-gravity-name {
  color: var(--gg-text-strong);
}

.gis-gravity-state {
  background: var(--gg-accent-soft);
  color: var(--gg-accent);
}

.gis-gravity-state.is-ready {
  background: rgba(52, 211, 153, 0.16);
  color: #6ee7b7;
}

.gis-gravity-state.is-error {
  background: var(--gg-error-bg);
  color: var(--gg-error-text);
}

html.light .gis-gravity-state.is-ready {
  background: rgba(16, 185, 129, 0.12);
  color: #047857;
}

.gis-gravity-loading {
  margin: 8px 12px 0;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--gg-accent-soft);
  color: var(--gg-accent);
  font-size: 11px;
  line-height: 1.4;
}

.gis-gravity-error {
  margin: 8px 12px 0;
  padding: 8px;
  border-radius: 6px;
  border: 1px solid var(--gg-error-border);
  background: var(--gg-error-bg);
  color: var(--gg-error-text);
  font-size: 11px;
}

.gis-gravity-retry {
  padding: 3px 10px;
  border-radius: 5px;
  border: 1px solid var(--gg-error-border);
  background: rgba(248, 113, 113, 0.16);
  color: inherit;
  font-size: 11px;
  line-height: 1.4;
  cursor: pointer;
}

.gis-gravity-retry:hover {
  background: rgba(248, 113, 113, 0.28);
}

.gis-gravity-summary {
  padding-bottom: 9px;
  border-bottom: 1px dashed var(--gg-border-soft);
}

.gis-gravity-title {
  color: var(--gg-text-strong);
}

.gis-gravity-unit {
  color: var(--gg-accent);
}

.gis-gravity-sub,
.gis-gravity-muted {
  color: var(--gg-muted);
}

.gis-gravity-meta {
  color: var(--gg-text);
}

.gis-gravity-meta b {
  color: var(--gg-text-strong);
  font-weight: 600;
}

.gis-gravity-warn {
  color: var(--gg-warn);
}

.gis-gravity-section {
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px dashed var(--gg-border-soft);
}

.gis-gravity-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--gg-text);
  font-size: 11px;
  font-weight: 600;
}

/* 色带按钮 */
.gis-gravity-colormap-btn {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 5px 4px;
  border-radius: 6px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text);
  font-size: 10px;
  line-height: 1.2;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, color 0.15s ease;
}

.gis-gravity-colormap-btn:hover {
  border-color: var(--gg-accent);
  color: var(--gg-text-strong);
}

.gis-gravity-colormap-btn.is-active {
  border-color: var(--gg-accent);
  color: var(--gg-text-strong);
  box-shadow: inset 0 0 0 1px var(--gg-accent);
}

.gis-gravity-swatch {
  display: block;
  width: 100%;
  height: 8px;
  border-radius: 3px;
  border: 1px solid rgba(148, 163, 184, 0.25);
}

/* 输入 */
.gis-gravity-input {
  width: 100%;
  min-width: 0;
  padding: 4px 6px;
  border-radius: 5px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text-strong);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  line-height: 1.35;
  outline: none;
}

.gis-gravity-input:focus {
  border-color: var(--gg-accent);
  box-shadow: 0 0 0 1px var(--gg-accent-soft);
}

.gis-gravity-input::placeholder {
  color: var(--gg-muted);
}

.gis-gravity-exaggeration-input {
  width: 72px;
  flex: none;
}

.gis-gravity-mini-btn {
  padding: 4px 8px;
  border-radius: 5px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text);
  font-size: 11px;
  line-height: 1.35;
  cursor: pointer;
  white-space: nowrap;
}

.gis-gravity-mini-btn:hover {
  border-color: var(--gg-accent);
  color: var(--gg-accent);
}

.gis-gravity-range-error {
  color: var(--gg-error-text);
}

.gis-gravity-range,
.gis-gravity-epoch-range {
  height: 18px;
  accent-color: var(--gg-accent);
  cursor: pointer;
  background: transparent;
}

/* 3D 开关 */
.gis-gravity-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px 3px 4px;
  border-radius: 999px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text);
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.gis-gravity-toggle:hover,
.gis-gravity-toggle.is-on {
  border-color: var(--gg-accent);
  color: var(--gg-text-strong);
}

.gis-gravity-switch-track {
  position: relative;
  display: inline-block;
  width: 26px;
  height: 14px;
  border-radius: 999px;
  background: var(--gg-border-soft);
  transition: background 0.15s ease;
}

.gis-gravity-toggle.is-on .gis-gravity-switch-track {
  background: var(--gg-accent);
}

.gis-gravity-switch-dot {
  position: absolute;
  top: 1px;
  left: 1px;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  transition: transform 0.15s ease;
}

.gis-gravity-toggle.is-on .gis-gravity-switch-dot {
  transform: translateX(12px);
}

.gis-gravity-hint {
  margin-top: 9px;
  padding-top: 7px;
  border-top: 1px dashed var(--gg-border-soft);
  color: var(--gg-muted);
  font-size: 10px;
  line-height: 1.55;
}

/* ==========================================================================
   图例
   ========================================================================== */
.gis-gravity-legend {
  left: 12px;
  bottom: 34px;
  width: 230px;
  max-width: calc(100% - 24px);
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--gg-panel-border);
  background: var(--gg-legend-bg);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

.gis-gravity-legend--with-player {
  bottom: 106px;
}

.gis-gravity-legend-title {
  color: var(--gg-text-strong);
}

.gis-gravity-legend-unit {
  color: var(--gg-accent);
}

.gis-gravity-legend-bar {
  height: 10px;
  margin: 5px 0 3px;
  border-radius: 4px;
  border: 1px solid var(--gg-border-soft);
}

.gis-gravity-legend-scale {
  color: var(--gg-text-strong);
}

.gis-gravity-legend-meta {
  color: var(--gg-muted);
}

/* ==========================================================================
   点查卡片
   ========================================================================== */
.gis-gravity-pick {
  top: 52px;
  left: 12px;
  width: 236px;
  max-width: calc(100% - 24px);
  border-color: var(--gg-panel-border);
  background: var(--gg-panel-bg);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

.gis-gravity-pick-head {
  border-bottom: 1px solid var(--gg-border-soft);
}

.gis-gravity-pick-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
  border: 1px solid var(--gg-border-soft);
  flex: none;
}

.gis-gravity-pick-value {
  color: var(--gg-text-strong);
  line-height: 1.2;
}

.gis-gravity-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px;
  border: none;
  background: transparent;
  color: var(--gg-muted);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}

.gis-gravity-close:hover {
  color: var(--gg-accent);
}

.gis-gravity-popup-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 1.5px 0;
  font-size: 11px;
  line-height: 1.45;
}

.gis-gravity-popup-label {
  flex: none;
  color: var(--gg-muted);
}

.gis-gravity-popup-value {
  min-width: 0;
  color: var(--gg-text);
  text-align: right;
  overflow-wrap: anywhere;
}

/* ==========================================================================
   时间轴播放器
   ========================================================================== */
.gis-gravity-player {
  width: min(600px, calc(100% - 24px));
  border-color: var(--gg-panel-border);
  background: var(--gg-panel-bg);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

.gis-gravity-transport-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  min-width: 26px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text-strong);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
}

.gis-gravity-transport-btn:hover {
  border-color: var(--gg-accent);
  color: var(--gg-accent);
}

.gis-gravity-transport-btn.is-primary {
  border-color: transparent;
  background: var(--gg-accent);
  color: var(--gg-accent-contrast);
  font-weight: 600;
  font-size: 11px;
}

.gis-gravity-transport-btn.is-primary:hover {
  color: var(--gg-accent-contrast);
  filter: brightness(1.08);
}

.gis-gravity-player-time {
  overflow: hidden;
}

.gis-gravity-player-label {
  color: var(--gg-text-strong);
}

.gis-gravity-player-sub {
  color: var(--gg-muted);
}

.gis-gravity-epoch-counter {
  color: var(--gg-muted);
}

.gis-gravity-speed-btn {
  height: 22px;
  padding: 0 6px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--gg-muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
  white-space: nowrap;
}

.gis-gravity-speed-btn:hover {
  color: var(--gg-text-strong);
}

.gis-gravity-speed-btn.is-active {
  background: var(--gg-accent-soft);
  border-color: var(--gg-accent);
  color: var(--gg-accent);
}

.gis-gravity-loop-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 7px;
  border-radius: 4px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-muted);
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
  white-space: nowrap;
}

.gis-gravity-loop-btn:hover {
  color: var(--gg-text-strong);
}

.gis-gravity-loop-dot {
  display: inline-block;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--gg-muted);
}

.gis-gravity-loop-btn.is-on {
  border-color: var(--gg-accent);
  color: var(--gg-accent);
  background: var(--gg-accent-soft);
}

.gis-gravity-loop-btn.is-on .gis-gravity-loop-dot {
  background: var(--gg-accent);
  box-shadow: 0 0 5px var(--gg-accent);
}

/* 窄容器：600px 高/宽时收紧留白，面板内部滚动，不产生页面级溢出 */
@media (max-width: 640px) {
  .gis-gravity-panel {
    width: 250px;
  }
  .gis-gravity-player {
    width: calc(100% - 16px);
    bottom: 8px;
  }
  .gis-gravity-legend {
    width: 212px;
  }
}

@media (max-height: 640px) {
  .gis-gravity-panel {
    max-height: calc(100% - 66px);
  }
  .gis-gravity-panel--with-player {
    max-height: calc(100% - 160px);
  }
  .gis-gravity-section {
    margin-top: 7px;
    padding-top: 7px;
  }
}

/* 极窄容器兜底：允许面板全宽，避免左右溢出 */
@media (max-width: 420px) {
  .gis-gravity-panel {
    width: calc(100% - 16px);
    right: 8px;
  }
  .gis-gravity-legend {
    width: calc(100% - 16px);
    left: 8px;
  }
  .gis-gravity-legend--with-player {
    bottom: 112px;
  }
  .gis-gravity-pick {
    width: calc(100% - 16px);
    left: 8px;
    top: 52px;
  }
}
</style>
