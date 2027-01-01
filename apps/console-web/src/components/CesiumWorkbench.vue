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
 * - v1.10 geology_model（钻孔地质模型）渲染：
 *   - manifest.json + boreholes.json + strata/*.glb，ENU 锚定（glTF Y-up → Cesium ENU）
 *   - 纯色 / 贴图 / 底色+花纹（CustomShader + TextureUniform），贴图失败自动降级纯色
 *   - 逐层显隐 / 不透明度、分层剥离、Z-Scale、3D 钻孔柱、地表半透明、地下相机
 *   - 地层 / 钻孔柱点查（优先于重力与 3D Tiles），与既有行为互不干扰
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { NAlert, NButton, NIcon, NRadioButton, NRadioGroup, NSpin } from 'naive-ui'
import { CloseOutline, LocateOutline, WarningOutline } from '@vicons/ionicons5'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import type { BboxTuple } from '@/types/domain'
import type {
  AreaUnit,
  DistanceMode,
  DistanceUnit,
  FloodOptions,
  LosOptions,
  MapToolId,
  MapToolResultItem,
  ProfileResultData,
  ShadowOptions,
} from '@/types/mapTools'
import MapToolDock from '@/components/mapTools/MapToolDock.vue'
import ElevationProfilePanel from '@/components/mapTools/ElevationProfilePanel.vue'
import { CesiumToolEngine } from '@/utils/mapTools/cesiumToolEngine'
import { todayDateString } from '@/utils/mapTools/formatters'
import type {
  GeologyBorehole,
  GeologyBoreholeStratum,
  GeologyDisplayMode,
  GeologyEnuBbox,
  GeologyFillMode,
  GeologyManifest,
  GeologyManifestStratum,
  GeologyOrigin,
  GeologyResolvedStratumStyle,
  GeologyRule,
} from '@/types/geology'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { useTheme } from '@/composables/useTheme'
import { hasModifierKey, isEditableTarget } from '@/utils/shortcuts'
import { loadCesium, type CesiumModule } from '@/utils/cesiumLoader'
import { buildTileUrl, copyText, toAbsoluteUrl } from '@/utils/format'
import { formatServiceVersionLabel } from '@/utils/gisMeta'
import {
  darkenHexColor,
  hasGisStylePayload,
  resolveGisStyleConfig,
  type ResolvedGisStyleConfig,
} from '@/utils/gisStyle'
import {
  buildCesium3DTileStyleOptions,
  buildWhiteModelLegend,
  parseWhiteModelStyleJson,
} from '@/utils/whiteModelStyle'
import { getLayerAuthHeaderRecord, getLayerAuthToken, layerFetch } from '@/utils/layerAuth'
import {
  BUILTIN_FALLBACK_RULES,
  DEFAULT_GEOLOGY_STYLE,
  normalizeGeologyBoreholes,
  normalizeGeologyManifest,
  resolveGeologyEnuBbox,
  resolveGeologyStratumStyle,
} from '@/utils/geology'
import {
  loadGeologyRenderContext,
  type GeologyRenderContext,
} from '@/utils/geologyRenderContext'
import { prepareGeologyTextureUrl } from '@/utils/geologyTexture'
import {
  GEOLOGY_DEFAULT_GLOBE_OPACITY,
  GEOLOGY_FILL_MODE_LABELS,
  GEOLOGY_GLOBE_OPACITY_MAX,
  GEOLOGY_GLOBE_OPACITY_MIN,
  GEOLOGY_ZSCALE_MAX,
  GEOLOGY_ZSCALE_MIN,
  buildGeologyBoreholesUrl,
  buildGeologyManifestUrl,
  buildGeologyModelMatrix,
  computeGeologyCameraTarget,
  computeGeologyStratumPeelOffset,
  createGeologyEnuFrame,
  createGeologyShader,
  formatGeologyNumber,
  geologyBoreholeRadius,
  geologyCameraOffset,
  geologyLocalToWorld,
  geologyRuleLabel,
  geologyStratumDescription,
  isGeologyPickModelMeta,
  loadGeologyTexturePixels,
  resolveGeologyOrigin,
  resolveGeologyPeelMax,
  resolveStratumEnuBounds,
  type GeologyBoreholePickInfo,
  type GeologyPickState,
  type GeologyStratumPickInfo,
  type GeologyStratumUi,
  type GeologyTexturePixels,
} from '@/utils/geologyCesium'
import {
  WFS_PREVIEW_COUNT,
  buildWfsFeatureRequest,
  collectFeatureInfoColumns,
  formatFeatureInfoGridTsv,
  parseFeatureInfoTable,
} from '@/utils/ogcRequests'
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
    /** 空态是否显示「切回 OpenLayers」按钮：仅能处理 switch-open-layers 事件的调用方（如图层预览）开启 */
    showSwitchOpenLayers?: boolean
    /** 未叠加任何 Cesium 图层时是否显示底部空态提示条，默认 true */
    showEmptyBanner?: boolean
  }>(),
  {
    layers: () => [],
    focusBbox: null,
    enableFeatureInfo: true,
    height: '100%',
    showSwitchOpenLayers: false,
    showEmptyBanner: true,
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
const loadedWmsCount = ref(0)
const loadedWfsCount = ref(0)
const basemapMode = ref<SceneBasemapMode>('blank')
const sceneFeatureOpen = ref(false)
const sceneFeatureEntry = ref<SceneFeaturePopupEntry | null>(null)

let Cesium: CesiumModule | null = null
let viewer: import('cesium').Viewer | null = null
let clickHandler: import('cesium').ScreenSpaceEventHandler | null = null
let osmLayer: import('cesium').ImageryLayer | null = null
let cesiumToolEngine: CesiumToolEngine | null = null
let shadowPlayTimer: number | null = null
let floodPlayTimer: number | null = null
const activeMapTool = ref<MapToolId | null>(null)
const mapToolHint = ref('')
const mapToolResults = ref<MapToolResultItem[]>([])
const mapDistanceUnit = ref<DistanceUnit>('auto')
const mapAreaUnit = ref<AreaUnit>('auto')
const mapDistanceMode = ref<DistanceMode>('ground')
const mapLosOptions = ref<LosOptions>({ observerHeight: 1.8, sampleCount: 80 })
const mapShadowOptions = ref<ShadowOptions>({ date: todayDateString(), minutes: 600, playing: false })
const mapFloodOptions = ref<FloodOptions>({
  minHeight: 0,
  maxHeight: 50,
  currentHeight: 0,
  speed: 2,
  playing: false,
})
const hasActiveFlood = ref(false)
const depthTestEnabled = ref(true)
const activeProfileData = ref<ProfileResultData | null>(null)
let unmounted = false
let refreshSeq = 0
let wfsRefreshSeq = 0
let wfsAbort: AbortController | null = null
let ogcInitialFitDone = false
/** 场景就绪前收到的显式定位范围，待 viewer 可用的下一帧补做 */
let pendingFocusBbox: BboxTuple | null = null
let highlightedFeature: import('@/utils/sceneFeatures').TilesFeatureLike | null = null
let highlightedOriginalColor: unknown
let highlightedHadOriginalColor = false

const tilesetMap = new Map<string, TilesetEntry>()
const wmsImageryMap = new Map<
  string,
  { imageryLayer: import('cesium').ImageryLayer; signature: string }
>()
const wfsDataSourceMap = new Map<
  string,
  {
    dataSource: import('cesium').GeoJsonDataSource
    layer: WorkbenchLayerItem
    signature: string
  }
>()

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
// 地质模型状态（v1.10）
// ---------------------------------------------------------------------------
interface GeologyStratumRuntime {
  manifest: GeologyManifestStratum
  uiIndex: number
  style: GeologyResolvedStratumStyle
  model: import('cesium').Model | null
  shader: import('cesium').CustomShader | null
  shaderTranslucent: boolean
  texturePixels: GeologyTexturePixels | null
  useTexture: boolean
}

interface GeologyBoreholeEntry {
  id: string
  hole: GeologyBorehole
  stratum: GeologyBoreholeStratum
  holeIndex: number
  stratumIndex: number
  topY: number
  bottomY: number
}

interface GeologyBoreholeStratumDisplay {
  color: string
  fillMode: GeologyFillMode
  opacity: number
  roughness: number
  textureId: number | null
  visible: boolean
  matched: boolean
  degraded: boolean
  degradedReason: string
  rule: GeologyRule | null
}

interface GeologySceneSnapshot {
  translucencyEnabled: boolean
  frontFaceAlpha: number
  backFaceAlpha: number
  depthTestAgainstTerrain: boolean
  collisionDetection: boolean
}

interface GeologyDebugApi {
  getState: () => ReturnType<typeof getComponentState>
  getViewer: () => import('cesium').Viewer | null
  getCesium: () => CesiumModule | null
  pickAt: (clientX: number, clientY: number) => GeologyPickState | null
  screenPointForStratum: (stratumCode: string) => { x: number; y: number } | null
  screenPointForBorehole: (holeId: string) => { x: number; y: number } | null
  retry: () => void
}

const GEOLOGY_SOURCE_LABELS: Record<string, string> = {
  layer: '图层样式',
  admin: '管理端图层样式',
  manifest: '模型自带样式',
  api: '方案库',
  fallback: '内置默认方案',
}

const geologyManifest = shallowRef<GeologyManifest | null>(null)
const geologyStrataUi = ref<GeologyStratumUi[]>([])
const geologyPick = ref<GeologyPickState | null>(null)
const geologyReady = ref(false)
const geologyLoading = ref(false)
const geologyError = ref('')
const geologyLayerName = ref('')
const geologyDisplayMode = ref<GeologyDisplayMode>('scheme')
const geologyZScale = ref(1)
const geologyExplode = ref(0)
const geologyBboxRef = ref<GeologyEnuBbox | null>(null)
const geologyPeelMax = computed(() =>
  resolveGeologyPeelMax(geologyBboxRef.value, geologyZScale.value),
)
const geologyCanPeelTop = computed(
  () => geologyStrataUi.value.filter((item) => item.visible).length > 1,
)
const geologyCanRestoreLayer = computed(() =>
  geologyStrataUi.value.some((item) => !item.visible),
)
const geologyBoreholesVisible = ref(true)
const geologyGlobeOpacity = ref(GEOLOGY_DEFAULT_GLOBE_OPACITY)
const geologyWarnings = ref<string[]>([])
const geologyLoadedStrata = ref(0)
const geologyFailedStrata = ref(0)
const geologyBoreholeCount = ref(0)
const geologyBoreholeRendered = ref(0)
const geologySchemeSource = ref('')
const geologySchemeName = ref('')
const geologyUsingFallback = ref(false)
const geologyContextNote = ref('')

let geologyGeneration = 0
let geologyStyleGeneration = 0
let geologyAbort: AbortController | null = null
let geologyManifestUrl = ''
let geologyContext: GeologyRenderContext | null = null
let geologyStrataRuntime: GeologyStratumRuntime[] = []
const geologyStratumRuntimeByCode = new Map<string, GeologyStratumRuntime>()
let geologyBoreholes: GeologyBorehole[] = []
let geologyBoreholeEntries: GeologyBoreholeEntry[] = []
const geologyBoreholePickMap = new Map<string, GeologyBoreholeEntry>()
let geologyBoreholePrimitive: import('cesium').Primitive | null = null
let geologyOrigin: GeologyOrigin | null = null
let geologyBbox: GeologyEnuBbox | null = null
let geologyEnuFrame: import('cesium').Matrix4 | null = null
let geologyCameraFitKey = ''
let geologySceneApplied = false
let geologySceneSnapshot: GeologySceneSnapshot | null = null
let geologyDebugHandle: GeologyDebugApi | null = null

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
const visibleWmsLayers = computed(() =>
  props.layers.filter(
    (layer) => layer.visible !== false && layer.serviceType === 'wms_wmts',
  ),
)
const visibleWfsLayers = computed(() =>
  props.layers.filter(
    (layer) => layer.visible !== false && layer.serviceType === 'wfs',
  ),
)
const visibleGravityLayers = computed(() =>
  props.layers.filter(
    (layer) => layer.visible !== false && layer.serviceType === 'gravity_field',
  ),
)
const visibleGeologyLayers = computed(() =>
  props.layers.filter(
    (layer) => layer.visible !== false && layer.serviceType === 'geology_model',
  ),
)
const wmsLayerSignature = computed(() =>
  JSON.stringify(
    visibleWmsLayers.value.map((layer, index) => [
      // 顺序参与签名，仅拖拽调整叠加顺序时也会触发同步（只重排，不重建 provider）
      index,
      layer.id,
      layer.slug,
      layer.serviceUrl || '',
      layer.styleVersion,
      layer.minZoom ?? 0,
      layer.maxZoom ?? 18,
    ]),
  ),
)
const wmsOpacitySignature = computed(() =>
  JSON.stringify(
    visibleWmsLayers.value.map((layer) => [layer.id, layer.opacity ?? 0.9]),
  ),
)
const wfsLayerSignature = computed(() =>
  JSON.stringify(
    visibleWfsLayers.value.map((layer) => [
      layer.id,
      layer.slug,
      layer.serviceUrl || '',
      layer.serviceVersion || '',
      layer.wfsUrl || '',
      layer.styleVersion,
      layer.bbox ?? null,
    ]),
  ),
)
/** WFS 透明度单独触发，不进入 wfsLayerSignature，避免拖动滑块时重新拉取要素 */
const wfsOpacitySignature = computed(() =>
  JSON.stringify(visibleWfsLayers.value.map((layer) => [layer.id, layer.opacity ?? 0.9])),
)
/** WFS 样式单独触发：只就地重着色与重标注，不重新拉取要素 */
const wfsStyleSignature = computed(() =>
  JSON.stringify(visibleWfsLayers.value.map((layer) => [layer.id, layer.styleJson || ''])),
)
/** 3D Tiles 白模样式单独触发：就地更新 tileset.style，不重新加载切片 */
const tilesStyleSignature = computed(() =>
  JSON.stringify(
    visible3dLayers.value
      .filter((layer) => layer.serviceType === '3dtiles')
      .map((layer) => [layer.id, layer.styleJson || '']),
  ),
)
const activeWhiteModelLegend = computed(() => {
  for (const layer of visible3dLayers.value) {
    if (layer.serviceType !== '3dtiles') continue
    const legend = buildWhiteModelLegend(layer.name, layer.styleJson)
    if (legend) return legend
  }
  return null
})
/** 多个 gravity 图层时取第一个可见图层；隐藏/切换/出现会改变签名并触发重载 */
const activeGravityLayer = computed<WorkbenchLayerItem | null>(
  () => visibleGravityLayers.value[0] ?? null,
)
/** 多个 geology 图层时取第一个可见图层；隐藏/切换/出现会改变签名并触发重载 */
const activeGeologyLayer = computed<WorkbenchLayerItem | null>(
  () => visibleGeologyLayers.value[0] ?? null,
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
const geologyLayerSignature = computed(() => {
  const layer = activeGeologyLayer.value
  if (!layer) return ''
  return JSON.stringify([
    layer.id,
    layer.serviceUrl || '',
    layer.styleVersion ?? null,
    layer.slug || '',
    layer.name || '',
    layer.bbox ?? null,
    layer.styleJson || '',
  ])
})
const hasAnyCesiumLayers = computed(() => props.layers.length > 0)
const hasVisible3dLayers = computed(
  () =>
    visible3dLayers.value.length > 0 ||
    visibleWmsLayers.value.length > 0 ||
    visibleWfsLayers.value.length > 0 ||
    visibleGravityLayers.value.length > 0 ||
    visibleGeologyLayers.value.length > 0,
)
const statusText = computed(() => {
  const terrainPart = activeTerrainLabel.value ? `地形 ${activeTerrainLabel.value}` : '椭球地形'
  const base = `Cesium 3D · ${terrainPart} · 3D Tiles ${loadedTilesetCount.value}`
  const manifest = gravityManifest.value
  const parts = [base]
  if (loadedWmsCount.value > 0) parts.push(`栅格/瓦片 ${loadedWmsCount.value}`)
  if (loadedWfsCount.value > 0) parts.push(`矢量 WFS ${loadedWfsCount.value}`)
  if (manifest) {
    const unitPart = manifest.unit && manifest.unit !== '—' ? ` (${manifest.unit})` : ''
    parts.push(`重力数据 ${manifest.quantity}${unitPart}`)
  }
  if (activeGeologyLayer.value || geologyManifest.value || geologyError.value) {
    const name = geologyLayerName.value || geologyManifest.value?.name || '地质模型'
    let statePart = '加载中'
    if (geologyError.value) statePart = '加载失败'
    else if (geologyReady.value) statePart = `${geologyStrataUi.value.length} 层`
    parts.push(`地质模型 ${name}（${statePart}）`)
  }
  return parts.join(' · ')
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
  if (gravityLoadingKind.value === 'manifest') return '正在加载重力数据…'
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
// geology 展示派生状态
// ---------------------------------------------------------------------------
const showGeologyUi = computed(() =>
  Boolean(activeGeologyLayer.value || geologyManifest.value || geologyError.value || geologyLoading.value),
)
const geologyStrataCount = computed(() => geologyStrataUi.value.length)
const geologyDegradedStrata = computed(() =>
  geologyStrataUi.value.filter((item) => item.degraded).map((item) => item.stratumCode),
)
const geologyVisibleCount = computed(
  () => geologyStrataUi.value.filter((item) => item.visible).length,
)
const geologySchemeSourceLabel = computed(
  () => GEOLOGY_SOURCE_LABELS[geologySchemeSource.value] || geologySchemeSource.value || '—',
)
const geologyModeTargetLabel = computed(() =>
  geologyDisplayMode.value === 'scheme' ? '纯色模式' : '配色方案',
)
const geologyLoadingLabel = computed(() => {
  if (!geologyLoading.value) return ''
  return geologyManifest.value ? '正在加载地层模型与贴图…' : '正在加载地质模型…'
})
const geologyOriginText = computed(() => {
  const origin = geologyOrigin
  if (!origin) return ''
  return `${origin.lng.toFixed(5)}°, ${origin.lat.toFixed(5)}° · 高程 ${origin.alt.toFixed(1)} m`
})
const geologyPickBorehole = computed<GeologyBoreholePickInfo | null>(() =>
  geologyPick.value?.kind === 'borehole' ? geologyPick.value : null,
)
const geologyPickStratum = computed<GeologyStratumPickInfo | null>(() =>
  geologyPick.value?.kind === 'stratum' ? geologyPick.value : null,
)
const sceneHintText = computed(() => {
  if (geologyReady.value || (activeGeologyLayer.value && geologyLoading.value)) {
    return gravityManifest.value
      ? '左键点击地质体 / 钻孔柱查看地层属性（优先）· 空白处可点查重力数据 · 可旋转进入地下'
      : '左键点击地质体 / 钻孔柱查看地层属性 · 可旋转进入地下'
  }
  if (gravityManifest.value) return '左键点击重力数据采样 · 范围外沿用白模点查'
  if (loadedTilesetCount.value > 0) return '左键点击白模要素高亮并查看横向属性表'
  if (loadedWfsCount.value > 0) return '左键点击矢量要素查看属性 · 左键旋转 · 滚轮缩放 · 右键倾斜视角'
  if (!hasVisible3dLayers.value && hasAnyCesiumLayers.value) {
    return '未勾选图层 · 可在左侧勾选叠加或切换 OSM 底图'
  }
  return '左键拖拽旋转 · 滚轮缩放 · 右键倾斜视角'
})

/** 地层行状态（与 Three 工作台文案 / data hook 对齐）。 */
function geologyStratumState(row: GeologyStratumUi): string {
  if (row.error) return 'failed'
  if (!row.loaded) return 'loading'
  if (row.degraded) return 'degraded'
  return row.matched ? 'matched' : 'fallback'
}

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

/**
 * 为 Cesium 资源请求附加当前登录用户的 Bearer 令牌。
 * 地形 layer.json、3D Tiles、WMS 瓦片模板与地层 GLB 都可能受网关鉴权保护：
 * - 有有效登录令牌时返回带 `Authorization` 头的 Resource，Cesium 派生出的子请求会继承该请求头；
 * - 未登录且没有额外请求头时返回绝对地址字符串，保持原有加载路径。
 */
function authResource(
  url: string,
  extraHeaders?: Record<string, string>,
): import('cesium').Resource | string {
  if (!Cesium) throw new Error('Cesium 尚未加载')
  const absolute = toAbsoluteUrl(url)
  if (!getLayerAuthToken() && !extraHeaders) return absolute
  return new Cesium.Resource({
    url: absolute,
    headers: getLayerAuthHeaderRecord(extraHeaders),
  })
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
    scene.globe.depthTestAgainstTerrain = depthTestEnabled.value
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
      osmLayer = viewer.imageryLayers.addImageryProvider(provider, 0)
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
  // 1. 地质模型激活时回到适配视角
  if (geologyManifest.value && geologyOrigin) {
    fitGeologyCamera(true, true)
    return
  }
  // 2. 3D Tiles 激活时缩放至首个瓦片集
  if (tilesetMap.size > 0) {
    const firstTileset = tilesetMap.values().next().value
    if (firstTileset) {
      void viewer.zoomTo(firstTileset).catch(() => {})
      viewer.scene.requestRender()
      return
    }
  }
  // 3. 重力场激活时回到重力场适配视角
  if (gravityManifest.value) {
    fitGravityCamera(true, true)
    return
  }
  // 4. 地形图层有范围时飞行至地形范围
  const terrainLayer = visible3dLayers.value.find((layer) => layer.serviceType === 'terrain')
  const terrainBbox = normalizedBboxForCamera(terrainLayer?.bbox)
  if (terrainBbox) {
    flyToBbox(terrainBbox)
    return
  }
  // 5. WMS/WFS 可见时计算并飞行至联合范围
  if (visibleWmsLayers.value.length || visibleWfsLayers.value.length) {
    const bboxes = [...visibleWmsLayers.value, ...visibleWfsLayers.value]
      .map((layer) => normalizedBboxForCamera(layer.bbox))
      .filter((bbox): bbox is BboxTuple => bbox !== null)
    if (bboxes.length) {
      let west = Infinity
      let south = Infinity
      let east = -Infinity
      let north = -Infinity
      for (const [w, s, e, n] of bboxes) {
        west = Math.min(west, w)
        south = Math.min(south, s)
        east = Math.max(east, e)
        north = Math.max(north, n)
      }
      if ([west, south, east, north].every((value) => Number.isFinite(value))) {
        flyToBbox([west, south, east, north])
        return
      }
    }
  }
  // 6. 显式 focusBbox 回退
  const focus = normalizedFocusBbox(props.focusBbox)
  if (focus) {
    flyToBbox(focus)
    return
  }
  // 7. 无资产时的默认全球视角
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

/**
 * 规范化显式 focusBbox：只要求四个角点均为有限数值，允许单点/零跨度范围（与 OpenLayers 侧一致），
 * 这样哪怕是很小的定位范围也不会被误判为“没有显式定位”而触发自动取景。
 */
function normalizedFocusBbox(bbox: BboxTuple | null | undefined): BboxTuple | null {
  if (!bbox || bbox.length < 4) return null
  const [rawWest, rawSouth, rawEast, rawNorth] = bbox
  if (![rawWest, rawSouth, rawEast, rawNorth].every((value) => Number.isFinite(value))) return null
  let west = Math.max(-180, Math.min(180, Math.min(rawWest, rawEast)))
  let east = Math.min(180, Math.max(-180, Math.max(rawWest, rawEast)))
  let south = Math.max(-90, Math.min(90, Math.min(rawSouth, rawNorth)))
  let north = Math.min(90, Math.max(-90, Math.max(rawSouth, rawNorth)))
  // 单点/极小范围扩成最小跨度，避免 Cesium 以零面积矩形计算相机高度时落到地表
  const minSpan = 0.001
  if (east - west < minSpan) {
    const center = (east + west) / 2
    west = Math.max(-180, center - minSpan / 2)
    east = Math.min(180, center + minSpan / 2)
  }
  if (north - south < minSpan) {
    const center = (north + south) / 2
    south = Math.max(-90, center - minSpan / 2)
    north = Math.min(90, center + minSpan / 2)
  }
  return [west, south, east, north]
}

/** 显式 focusBbox（规范化后）；存在时优先于各种首次自动取景 */
function explicitFocusBbox(): BboxTuple | null {
  return normalizedFocusBbox(props.focusBbox)
}

function hasExplicitFocus(): boolean {
  return explicitFocusBbox() !== null
}

/**
 * 应用场景就绪前挂起的显式定位。一旦显式定位生效，就视为首屏取景已完成，
 * 后续 WMS/WFS/地形/重力/地质的自动适配都不会再把镜头拉走。
 */
function applyPendingFocus(): void {
  if (!Cesium || !viewer || viewer.isDestroyed() || !ready.value) return
  const target = pendingFocusBbox ?? explicitFocusBbox()
  if (!target) return
  pendingFocusBbox = null
  ogcInitialFitDone = true
  flyToBbox(target)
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

function fitGravityCamera(force = false, ignoreFocus = false) {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  // 显式定位优先：重力首帧自动适配不覆盖 focusBbox
  if (!ignoreFocus && hasExplicitFocus()) return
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
  // 地质模型已加载时由地质适配视角主导，避免重力首帧把相机拉回而看不到地质体
  if (geologyManifest.value && geologyOrigin) return
  fitGravityCamera(force)
}

function applySceneCameraFallback() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  if (hasExplicitFocus()) return
  if (tilesetMap.size > 0) return
  if (geologyManifest.value && geologyOrigin) {
    fitGeologyCamera(true)
    return
  }
  const terrainLayer = visible3dLayers.value.find((layer) => layer.serviceType === 'terrain')
  const bbox = normalizedBboxForCamera(terrainLayer?.bbox)
  if (bbox) flyToBbox(bbox)
  else if (visibleWmsLayers.value.length || visibleWfsLayers.value.length) maybeFitOgcCamera()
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
  window.removeEventListener('keydown', handleCesiumKeydown)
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
    // 尝试拾取 WFS GeoJSON 矢量要素（通过 entityCollection.owner 上的标记关联图层）
    const entity = (picked as { id?: unknown } | null)?.id as
      | (import('cesium').Entity & {
          entityCollection?: { owner?: unknown }
          properties?: { getValue?: (time: import('cesium').JulianDate) => unknown }
        })
      | undefined
    const owner = entity?.entityCollection?.owner as
      | { __gisWfsLayer?: WorkbenchLayerItem }
      | undefined
    const wfsLayer = owner?.__gisWfsLayer
    if (Cesium && entity && wfsLayer) {
      window.removeEventListener('keydown', handleCesiumKeydown)
  clearHighlight()
      const rawProps = entity.properties?.getValue?.(Cesium.JulianDate.now())
      const properties =
        rawProps && typeof rawProps === 'object' && !Array.isArray(rawProps)
          ? (rawProps as Record<string, unknown>)
          : {}
      const featureCollection = {
        type: 'FeatureCollection',
        features: [
          {
            type: 'Feature',
            id: entity.id,
            properties,
          },
        ],
      }
      const table = parseFeatureInfoTable(featureCollection)
      const columns = collectFeatureInfoColumns(table.features)
      const requestUrl = buildWfsFeatureRequest(
        wfsLayer,
        normalizedBboxForCamera(wfsLayer.bbox) ?? [-180, -90, 180, 90],
        WFS_PREVIEW_COUNT,
      ).requestLabel
      sceneFeatureEntry.value = {
        layerName: wfsLayer.name,
        protocolLabel: formatServiceVersionLabel('wfs', wfsLayer.serviceVersion),
        requestLabel: requestUrl,
        rawContent: JSON.stringify(featureCollection, null, 2),
        features: table.features,
        columns,
        debugOpen: false,
      }
      sceneFeatureOpen.value = true
      viewer?.scene.requestRender()
      return
    }
    window.removeEventListener('keydown', handleCesiumKeydown)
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
  void copyText(entry.requestLabel, '已复制模型服务地址')
}

function copySceneRaw() {
  const entry = sceneFeatureEntry.value
  if (!entry) return
  void copyText(entry.rawContent, '已复制要素完整数据')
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

function applyTilesetStyle(
  tileset: import('cesium').Cesium3DTileset,
  layer: WorkbenchLayerItem,
) {
  if (!Cesium) return
  const parsed = parseWhiteModelStyleJson(layer.styleJson)
  const spec = buildCesium3DTileStyleOptions(parsed)
  try {
    tileset.style = spec ? new Cesium.Cesium3DTileStyle(spec) : undefined
  } catch {
    tileset.style = undefined
  }
}

async function refreshSceneLayers() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const seq = ++refreshSeq
  const layers = visible3dLayers.value
  const terrainLayers = layers.filter((layer) => layer.serviceType === 'terrain')
  const tilesLayers = layers.filter((layer) => layer.serviceType === '3dtiles')

  layerLoading.value = true
  loadErrors.value = []
  window.removeEventListener('keydown', handleCesiumKeydown)
  clearHighlight()
  closeFeaturePopup()
  disposeTilesets()

  // 1) terrain：同一时刻只使用一个 CesiumTerrainProvider；无可见地形时回退椭球
  const terrainLayer = terrainLayers[0]
  activeTerrainLabel.value = ''
  if (terrainLayer) {
    const url = terrainBaseUrl(terrainLayer)
    try {
      if (!url) throw new Error('缺少地形服务地址')
      // 地形 layer.json 及后续 .terrain 瓦片都需要携带登录 Bearer（Cesium 会从 Resource 继承请求头）
      const provider = await Cesium.CesiumTerrainProvider.fromUrl(authResource(url))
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
      // tileset.json 与瓦片内容请求共用一个带鉴权头的 Resource
      const tileset = await Cesium.Cesium3DTileset.fromUrl(authResource(url), {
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
      applyTilesetStyle(tileset, layer)
      viewer.scene.primitives.add(tileset)
      tilesetMap.set(String(layer.id), { tileset, layer })
      loadedTilesetCount.value = tilesetMap.size
      if (!firstLoadedTileset) firstLoadedTileset = tileset
      // 自动缩放至 3D Tiles 范围；显式 focusBbox 存在时让位给 focusBbox，不阻塞其余图层加载
      if (!hasExplicitFocus()) {
        void viewer.zoomTo(tileset).catch(() => undefined)
      }
    } catch (err) {
      if (seq !== refreshSeq || unmounted) return
      loadErrors.value.push(
        `3D Tiles 图层「${layer.name}」加载失败：${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }

  if (seq !== refreshSeq || unmounted) return
  // 显式 focusBbox 优先：由 applyPendingFocus / focusBbox watcher 统一负责镜头，
  // 这里不再执行任何首屏自动适配，避免把镜头从显式范围拉回图层范围。
  if (!hasExplicitFocus()) {
    if (!tilesLayers.length) {
      if (!activeGravityLayer.value && !activeGeologyLayer.value) {
        const bbox = normalizedBboxForCamera(terrainLayer?.bbox)
        if (bbox) flyToBbox(bbox)
        else if (visibleWmsLayers.value.length || visibleWfsLayers.value.length) maybeFitOgcCamera()
        else resetCamera()
      }
      // 有 gravity / geology 图层时：分别由 loadActiveGravity / loadActiveGeology 做相机适配，避免互相覆盖
    } else if (!firstLoadedTileset && terrainLayer?.bbox) {
      flyToBbox(terrainLayer.bbox)
    }
  }
  layerLoading.value = false
}

// ---------------------------------------------------------------------------
// OGC 栅格 / 矢量叠加（WMS/WMTS 瓦片与 WFS 贴地矢量）
// ---------------------------------------------------------------------------
function maybeFitOgcCamera() {
  if (ogcInitialFitDone || !Cesium || !viewer || viewer.isDestroyed()) return
  // 显式定位优先：OGC 图层首次加载完成时不自动取景，避免覆盖 focusBbox
  if (hasExplicitFocus()) return
  if (
    tilesetMap.size > 0 ||
    activeGravityLayer.value ||
    activeGeologyLayer.value ||
    visible3dLayers.value.some((layer) => layer.serviceType === 'terrain')
  ) {
    return
  }
  const bboxes = [...visibleWmsLayers.value, ...visibleWfsLayers.value]
    .map((layer) => normalizedBboxForCamera(layer.bbox))
    .filter((bbox): bbox is BboxTuple => bbox !== null)
  if (!bboxes.length) return
  let west = Infinity
  let south = Infinity
  let east = -Infinity
  let north = -Infinity
  for (const [w, s, e, n] of bboxes) {
    west = Math.min(west, w)
    south = Math.min(south, s)
    east = Math.max(east, e)
    north = Math.max(north, n)
  }
  if (![west, south, east, north].every((value) => Number.isFinite(value))) return
  ogcInitialFitDone = true
  flyToBbox([west, south, east, north])
}

function syncWmsImageryLayers() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const layers = visibleWmsLayers.value
  const nextKeys = new Map<string, { layer: WorkbenchLayerItem; signature: string }>()
  for (const layer of layers) {
    const key = String(layer.id)
    const signature = JSON.stringify([
      layer.id,
      layer.slug,
      layer.serviceUrl || '',
      layer.styleVersion,
      layer.minZoom ?? 0,
      layer.maxZoom ?? 18,
    ])
    nextKeys.set(key, { layer, signature })
  }
  // 移除不可见或签名已变的瓦片层
  for (const [key, entry] of Array.from(wmsImageryMap.entries())) {
    const next = nextKeys.get(key)
    if (!next || next.signature !== entry.signature) {
      try {
        viewer.imageryLayers.remove(entry.imageryLayer, true)
      } catch {
        // ignore
      }
      wmsImageryMap.delete(key)
    }
  }
  // 按列表顺序新增缺失瓦片层（底图固定在 index 0，新层叠加在其上方）
  for (const layer of layers) {
    const key = String(layer.id)
    const info = nextKeys.get(key)
    if (!info || wmsImageryMap.has(key)) continue
    try {
      const url = toAbsoluteUrl(buildTileUrl(layer.slug, layer.styleVersion, layer.serviceUrl))
      const provider = new Cesium.UrlTemplateImageryProvider({
        // 瓦片模板交给带登录 Bearer 的 Resource；Cesium 派生瓦片请求时会保留 ?v 与 Authorization 头
        url: authResource(url),
        minimumLevel: Math.max(0, layer.minZoom ?? 0),
        maximumLevel: Math.min(22, layer.maxZoom ?? 18),
      })
      const imageryLayer = viewer.imageryLayers.addImageryProvider(provider)
      const alpha = typeof layer.opacity === 'number' && Number.isFinite(layer.opacity)
        ? Math.min(1, Math.max(0, layer.opacity))
        : 0.9
      imageryLayer.alpha = alpha
      wmsImageryMap.set(key, { imageryLayer, signature: info.signature })
    } catch (err) {
      loadErrors.value.push(
        `栅格/瓦片图层「${layer.name}」加载失败：${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }
  // 叠加顺序跟随 `layers`：越靠后越靠上。raiseToTop 只调整 imageryLayers 顺序，
  // 不会重建 provider / 重新请求瓦片；底图始终位于最底层。
  for (const layer of layers) {
    const entry = wmsImageryMap.get(String(layer.id))
    if (!entry) continue
    try {
      viewer.imageryLayers.raiseToTop(entry.imageryLayer)
    } catch {
      // 图层已被移除时忽略
    }
  }
  loadedWmsCount.value = wmsImageryMap.size
  if (wmsImageryMap.size > 0) maybeFitOgcCamera()
  viewer.scene.requestRender()
}

function syncWmsOpacity() {
  if (!viewer || viewer.isDestroyed()) return
  for (const layer of visibleWmsLayers.value) {
    const entry = wmsImageryMap.get(String(layer.id))
    if (!entry) continue
    const alpha = typeof layer.opacity === 'number' && Number.isFinite(layer.opacity)
      ? Math.min(1, Math.max(0, layer.opacity))
      : 0.9
    entry.imageryLayer.alpha = alpha
  }
  viewer.scene.requestRender()
}

const WFS_STROKE_COLOR_CSS = '#22d3ee'
const WFS_FILL_ALPHA = 0.28

function wfsLayerOpacity(layer: WorkbenchLayerItem): number {
  return typeof layer.opacity === 'number' && Number.isFinite(layer.opacity)
    ? Math.min(1, Math.max(0, layer.opacity))
    : 0.9
}

function parseCesiumWfsStyle(layer: WorkbenchLayerItem): ResolvedGisStyleConfig | null {
  if (!layer.styleJson) return null
  try {
    const raw: unknown =
      typeof layer.styleJson === 'string' ? JSON.parse(layer.styleJson) : layer.styleJson
    if (!hasGisStylePayload(raw)) return null
    return resolveGisStyleConfig(raw)
  } catch {
    return null
  }
}

function cesiumAlphaColor(hex: string, alpha: number): import('cesium').Color | null {
  if (!Cesium) return null
  try {
    return Cesium.Color.fromCssColorString(hex).withAlpha(Math.min(1, Math.max(0, alpha)))
  } catch {
    return null
  }
}

function wfsEntityProperties(entity: import('cesium').Entity): Record<string, unknown> {
  if (!Cesium) return {}
  const props = entity.properties as unknown as
    | {
        getValue?: (time: unknown) => unknown
        propertyNames?: string[]
        [key: string]: unknown
      }
    | undefined
  if (!props) return {}
  const out: Record<string, unknown> = {}
  try {
    const now = Cesium.JulianDate.now()
    if (typeof props.getValue === 'function') {
      const bag = props.getValue(now) as unknown
      if (bag && typeof bag === 'object') {
        for (const [key, value] of Object.entries(bag as Record<string, unknown>)) {
          if (key !== 'propertyNames') out[key] = value
        }
      }
    }
    if (Object.keys(out).length === 0 && Array.isArray(props.propertyNames)) {
      for (const key of props.propertyNames) {
        const prop = props[key] as unknown
        if (prop && typeof prop === 'object' && 'getValue' in prop) {
          const getter = prop as { getValue: (time: unknown) => unknown }
          out[key] = getter.getValue(now)
        } else {
          out[key] = prop
        }
      }
    }
  } catch {
    // 属性读取失败时保持空对象，回退基础样式
  }
  return out
}

function wfsPropertyValue(props: Record<string, unknown>, field: string): unknown {
  const key = field.trim()
  if (!key) return undefined
  if (Object.prototype.hasOwnProperty.call(props, key)) return props[key]
  const lower = key.toLowerCase()
  for (const propKey of Object.keys(props)) {
    if (propKey.toLowerCase() === lower) return props[propKey]
  }
  return undefined
}

function wfsOverrideSymbol(
  props: Record<string, unknown>,
  style: ResolvedGisStyleConfig,
) {
  if (style.renderMode === 'categorized' && style.categorized.field.trim()) {
    const value = wfsPropertyValue(props, style.categorized.field)
    if (value !== undefined && value !== null) {
      const text = String(value)
      const hit = style.categorized.items.find((item) => String(item.value) === text)
      if (hit?.symbol) return hit.symbol
    }
    if (style.categorized.showOther) return style.categorized.otherSymbol
    return undefined
  }
  if (style.renderMode === 'graduated' && style.graduated.field.trim()) {
    const raw = wfsPropertyValue(props, style.graduated.field)
    const num = typeof raw === 'number' ? raw : Number(raw)
    if (Number.isFinite(num)) {
      for (const br of style.graduated.breaks) {
        const minOk = br.min === null || num >= br.min
        const maxOk = br.max === null || num <= br.max
        if (minOk && maxOk) {
          if (br.symbol && Object.keys(br.symbol).length > 0) return br.symbol
          break
        }
      }
    }
    if (style.graduated.showOther) return style.graduated.otherSymbol
  }
  return undefined
}

/**
 * 把图层样式与透明度应用到已加载的 WFS 矢量要素上（不重新拉取数据）：
 * 优先读取 styleJson 的单符号 / 分类 / 分级与标注配置，缺失时回退服务类型主题色。
 */
function applyWfsLayerStyle(
  dataSource: import('cesium').GeoJsonDataSource,
  layer: WorkbenchLayerItem,
): void {
  if (!Cesium || !dataSource) return
  const opacity = wfsLayerOpacity(layer)
  const style = parseCesiumWfsStyle(layer)
  const baseStroke = Cesium.Color.fromCssColorString(WFS_STROKE_COLOR_CSS)
  const baseFill = baseStroke.withAlpha(WFS_FILL_ALPHA)
  for (const entity of dataSource.entities.values) {
    try {
      const props = style ? wfsEntityProperties(entity) : {}
      const override = style ? wfsOverrideSymbol(props, style) : undefined

      if (entity.polygon) {
        if (style) {
          const base = style.polygon
          const fillHex = override?.fillColor ?? base.fillColor
          const fillAlpha = (override?.fillOpacity ?? base.fillOpacity) * opacity
          const strokeHex =
            override?.strokeColor ??
            (override?.fillColor ? darkenHexColor(override.fillColor, 0.75) : base.strokeColor)
          const strokeAlpha = (override?.strokeOpacity ?? base.strokeOpacity) * opacity
          const fillColor = cesiumAlphaColor(fillHex, fillAlpha)
          const strokeColor = cesiumAlphaColor(strokeHex, strokeAlpha)
          if (fillColor) entity.polygon.material = new Cesium.ColorMaterialProperty(fillColor)
          if (strokeColor && entity.polygon.outlineColor !== undefined) {
            entity.polygon.outlineColor = new Cesium.ConstantProperty(strokeColor)
          }
        } else {
          entity.polygon.material = new Cesium.ColorMaterialProperty(
            baseFill.withAlpha(WFS_FILL_ALPHA * opacity),
          )
          if (entity.polygon.outlineColor !== undefined) {
            entity.polygon.outlineColor = new Cesium.ConstantProperty(baseStroke.withAlpha(opacity))
          }
        }
      }

      if (entity.polyline) {
        if (style) {
          const base = style.line
          const lineHex = override?.strokeColor ?? override?.fillColor ?? base.color
          const lineAlpha = (override?.strokeOpacity ?? base.opacity) * opacity
          const color = cesiumAlphaColor(lineHex, lineAlpha)
          if (color) entity.polyline.material = new Cesium.ColorMaterialProperty(color)
          const width = override?.strokeWidth ?? base.width
          if (width > 0) entity.polyline.width = new Cesium.ConstantProperty(width)
        } else {
          entity.polyline.material = new Cesium.ColorMaterialProperty(baseStroke.withAlpha(opacity))
        }
      }

      if (entity.billboard || entity.point) {
        if (style) {
          const base = style.point
          const pointHex = override?.fillColor ?? base.fillColor
          const pointAlpha = (override?.fillOpacity ?? base.fillOpacity) * opacity
          const pointColor = cesiumAlphaColor(pointHex, pointAlpha)
          if (pointColor) {
            if (entity.billboard) entity.billboard.color = new Cesium.ConstantProperty(pointColor)
            if (entity.point) entity.point.color = new Cesium.ConstantProperty(pointColor)
          }
          if (entity.point) {
            entity.point.pixelSize = new Cesium.ConstantProperty(
              override?.pointSize ?? base.size,
            )
          }
        } else {
          if (entity.billboard) {
            entity.billboard.color = new Cesium.ConstantProperty(Cesium.Color.WHITE.withAlpha(opacity))
          }
          if (entity.point) {
            entity.point.color = new Cesium.ConstantProperty(baseStroke.withAlpha(opacity))
          }
        }
      }

      if (style?.label.enabled && style.label.field.trim()) {
        const raw = wfsPropertyValue(props, style.label.field)
        const text =
          raw === undefined || raw === null ? '' : String(raw).trim()
        if (text) {
          const fillColor =
            cesiumAlphaColor(style.label.color, style.label.opacity * opacity) ??
            Cesium.Color.WHITE
          const outlineColor =
            cesiumAlphaColor(style.label.haloColor, style.label.opacity * opacity) ??
            Cesium.Color.BLACK
          entity.label = new Cesium.LabelGraphics({
            text,
            font: `600 ${Math.round(style.label.size)}px "Microsoft YaHei", sans-serif`,
            fillColor,
            outlineColor,
            outlineWidth: style.label.haloRadius * 2,
            style: Cesium.LabelStyle.FILL_AND_OUTLINE,
            pixelOffset: new Cesium.Cartesian2(style.label.offsetX, style.label.offsetY),
            horizontalOrigin: Cesium.HorizontalOrigin.CENTER,
            verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          })
        } else if (entity.label) {
          entity.label = undefined
        }
      } else if (entity.label) {
        entity.label = undefined
      }
    } catch {
      // 单个要素样式异常不影响其他要素
    }
  }
  viewer?.scene.requestRender()
}

async function syncWfsLayers() {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  wfsAbort?.abort()
  const controller = new AbortController()
  wfsAbort = controller
  const seq = ++wfsRefreshSeq
  const layers = visibleWfsLayers.value
  const nextKeys = new Map<string, { layer: WorkbenchLayerItem; signature: string }>()
  for (const layer of layers) {
    const key = String(layer.id)
    const signature = JSON.stringify([
      layer.id,
      layer.slug,
      layer.serviceUrl || '',
      layer.serviceVersion || '',
      layer.wfsUrl || '',
      layer.styleVersion,
      layer.bbox ?? null,
    ])
    nextKeys.set(key, { layer, signature })
  }
  for (const [key, entry] of Array.from(wfsDataSourceMap.entries())) {
    const next = nextKeys.get(key)
    if (!next || next.signature !== entry.signature) {
      try {
        viewer.dataSources.remove(entry.dataSource, true)
      } catch {
        // ignore
      }
      wfsDataSourceMap.delete(key)
    }
  }
  loadedWfsCount.value = wfsDataSourceMap.size
  const strokeColor = Cesium.Color.fromCssColorString(WFS_STROKE_COLOR_CSS)
  const fillColor = strokeColor.withAlpha(WFS_FILL_ALPHA)
  for (const layer of layers) {
    if (seq !== wfsRefreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
    const key = String(layer.id)
    const info = nextKeys.get(key)
    if (!info || wfsDataSourceMap.has(key)) continue
    try {
      const bbox = normalizedBboxForCamera(layer.bbox) ?? [-180, -90, 180, 90]
      const request = buildWfsFeatureRequest(layer, bbox, WFS_PREVIEW_COUNT)
      const response = await layerFetch(toAbsoluteUrl(request.url), {
        signal: controller.signal,
      })
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`)
      }
      const geojson = (await response.json()) as unknown
      if (seq !== wfsRefreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
      const dataSource = await Cesium.GeoJsonDataSource.load(geojson as never, {
        clampToGround: true,
        stroke: strokeColor,
        fill: fillColor,
        strokeWidth: 2,
        markerColor: strokeColor,
      })
      if (seq !== wfsRefreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
      ;(dataSource as unknown as { __gisWfsLayer?: WorkbenchLayerItem }).__gisWfsLayer = layer
      await viewer.dataSources.add(dataSource)
      // 首次加载即按图层样式与透明度着色，后续变化由 wfsStyleSignature / wfsOpacitySignature watcher 就地刷新
      applyWfsLayerStyle(dataSource, layer)
      wfsDataSourceMap.set(key, { dataSource, layer, signature: info.signature })
      loadedWfsCount.value = wfsDataSourceMap.size
    } catch (err) {
      if (controller.signal.aborted || seq !== wfsRefreshSeq || unmounted) return
      loadErrors.value.push(
        `矢量 WFS 图层「${layer.name}」加载失败：${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }
  if (seq !== wfsRefreshSeq || unmounted || !viewer || viewer.isDestroyed()) return
  loadedWfsCount.value = wfsDataSourceMap.size
  if (wfsDataSourceMap.size > 0) maybeFitOgcCamera()
  viewer.scene.requestRender()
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
  if (!Cesium || !viewer || viewer.isDestroyed()) throw new GravityFieldError('三维场景暂不可用，无法显示重力数据，请稍后重试', 'UNKNOWN')
  const manifest = gravityManifest.value
  const frame = gravityFrame.value
  if (!manifest || !frame) return
  ensureGravityDataSources()
  const ds = gravity2dDataSource
  if (!ds) throw new GravityFieldError('重力数据显示初始化失败，请重试', 'UNKNOWN')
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
  gravityRectMaterial.color = new Cesium.ConstantProperty(
    Cesium.Color.WHITE.withAlpha(Math.min(1, Math.max(0, gravityOpacity.value))),
  )
  viewer?.scene.requestRender()
}

function renderGravity3D() {
  if (!Cesium || !viewer || viewer.isDestroyed()) throw new GravityFieldError('三维场景暂不可用，无法显示 3D 起伏，请稍后重试', 'UNKNOWN')
  const manifest = gravityManifest.value
  const frame = gravityFrame.value
  clearGravity3D()
  if (!manifest || !frame) return
  ensureGravityDataSources()
  const ds = gravity3dDataSource
  if (!ds) throw new GravityFieldError('重力数据 3D 起伏初始化失败，请重试', 'UNKNOWN')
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
    return `重力数据加载失败：${detail || '网络请求失败，请检查网络后重试'}`
  }
  return `重力数据历元加载失败：${detail || '网络请求失败，请检查网络后重试'}`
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
      response = await layerFetch(frameUrl, {
        signal: controller.signal,
        cache: 'no-store',
        headers: { Accept: 'application/octet-stream' },
      })
    } catch (err) {
      if (isAbortError(err)) return
      throw new GravityFieldError(
        `历元「${epoch.label}」加载失败：网络请求失败（${err instanceof Error ? err.message : String(err)}）`,
        'FRAME_HTTP',
      )
    }
    if (generation !== gravityGeneration || seq !== gravityFrameSeq || unmounted) return
    if (!response.ok) {
      throw new GravityFieldError(
        `历元「${epoch.label}」加载失败（HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}）`,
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
        `历元「${epoch.label}」没有有效数值，请检查数据文件或切换其他历元`,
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
      gravityError.value = '重力数据没有有效数值，请检查数据文件后重试'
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
      response = await layerFetch(manifestUrl, {
        signal: controller.signal,
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      })
    } catch (err) {
      if (isAbortError(err)) return
      throw new GravityFieldError(
        `重力数据加载失败：网络请求失败（${err instanceof Error ? err.message : String(err)}）`,
        'MANIFEST_HTTP',
      )
    }
    if (generation !== gravityGeneration || unmounted) return
    if (!response.ok) {
      throw new GravityFieldError(
        `重力数据加载失败（HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}）`,
        'MANIFEST_HTTP',
      )
    }
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      throw new GravityFieldError('重力数据无法解析：返回内容格式无效', 'MANIFEST')
    }
    if (generation !== gravityGeneration || unmounted) return
    let parsed: GravityManifest
    try {
      parsed = parseGravityManifest(payload, { manifestUrl })
    } catch (err) {
      if (err instanceof GravityFieldError) throw err
      throw new GravityFieldError(
        `重力数据解析失败：${err instanceof Error ? err.message : String(err)}`,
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
  window.removeEventListener('keydown', handleCesiumKeydown)
  clearHighlight()
  closeFeaturePopup()
  viewer?.scene.requestRender()
  return true
}

// ---------------------------------------------------------------------------
// geology：通用清理 / 地表半透明 / 相机适配
// ---------------------------------------------------------------------------
function clampNumber(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function errMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err)
}

function addGeologyWarning(message: string): void {
  const text = (message || '').trim()
  if (!text) return
  if (!geologyWarnings.value.includes(text)) {
    geologyWarnings.value = [...geologyWarnings.value, text]
  }
}

function abortGeologyRequests(): void {
  if (geologyAbort) {
    try {
      geologyAbort.abort()
    } catch {
      // ignore
    }
    geologyAbort = null
  }
}

function destroyGeologyShader(rt: GeologyStratumRuntime): void {
  const shader = rt.shader
  rt.shader = null
  rt.shaderTranslucent = false
  if (!shader) return
  try {
    if (!shader.isDestroyed()) shader.destroy()
  } catch {
    // ignore
  }
}

function disposeGeologyModels(): void {
  for (const rt of geologyStrataRuntime) {
    const model = rt.model
    rt.model = null
    if (model && viewer && !viewer.isDestroyed()) {
      try {
        viewer.scene.primitives.remove(model)
      } catch {
        // ignore
      }
    }
    try {
      if (model && !model.isDestroyed()) model.destroy()
    } catch {
      // ignore
    }
    destroyGeologyShader(rt)
  }
  geologyStrataRuntime = []
  geologyStratumRuntimeByCode.clear()
}

function clearGeologyBoreholes(): void {
  if (geologyBoreholePrimitive && viewer && !viewer.isDestroyed()) {
    try {
      viewer.scene.primitives.remove(geologyBoreholePrimitive)
    } catch {
      // ignore
    }
  }
  geologyBoreholePrimitive = null
  geologyBoreholeEntries = []
  geologyBoreholePickMap.clear()
  geologyBoreholeCount.value = 0
  geologyBoreholeRendered.value = 0
}

function applyGeologySceneOverrides(): void {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  try {
    const globe = viewer.scene.globe
    if (globe) {
      globe.translucency.enabled = true
      const alpha = clampNumber(
        geologyGlobeOpacity.value,
        GEOLOGY_GLOBE_OPACITY_MIN,
        GEOLOGY_GLOBE_OPACITY_MAX,
      )
      globe.translucency.frontFaceAlpha = alpha
      globe.translucency.backFaceAlpha = alpha
      // 允许透过地表看到地下地质体 / 钻孔柱（仅地质激活期间关闭，清理时恢复）
      globe.depthTestAgainstTerrain = false
      depthTestEnabled.value = false
    }
    viewer.scene.screenSpaceCameraController.enableCollisionDetection = false
  } catch {
    // ignore
  }
  viewer.scene.requestRender()
}

function applyGeologySceneState(): void {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  if (!geologySceneApplied) {
    try {
      const globe = viewer.scene.globe
      geologySceneSnapshot = {
        translucencyEnabled: globe.translucency.enabled,
        frontFaceAlpha: globe.translucency.frontFaceAlpha,
        backFaceAlpha: globe.translucency.backFaceAlpha,
        depthTestAgainstTerrain: globe.depthTestAgainstTerrain,
        collisionDetection: viewer.scene.screenSpaceCameraController.enableCollisionDetection,
      }
    } catch {
      geologySceneSnapshot = null
    }
    geologySceneApplied = true
  }
  applyGeologySceneOverrides()
}

function restoreGeologySceneState(): void {
  if (!geologySceneApplied) return
  geologySceneApplied = false
  const snapshot = geologySceneSnapshot
  geologySceneSnapshot = null
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  try {
    const globe = viewer.scene.globe
    if (globe && snapshot) {
      globe.translucency.enabled = snapshot.translucencyEnabled
      globe.translucency.frontFaceAlpha = snapshot.frontFaceAlpha
      globe.translucency.backFaceAlpha = snapshot.backFaceAlpha
      globe.depthTestAgainstTerrain = snapshot.depthTestAgainstTerrain
    }
    viewer.scene.screenSpaceCameraController.enableCollisionDetection = snapshot
      ? snapshot.collisionDetection
      : true
  } catch {
    // ignore
  }
  viewer.scene.requestRender()
}

function fitGeologyCamera(force = false, ignoreFocus = false): void {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  // 显式定位优先：地质模型首屏自动适配不覆盖 focusBbox
  if (!ignoreFocus && hasExplicitFocus()) return
  const manifest = geologyManifest.value
  const origin = geologyOrigin
  if (!manifest || !origin) return
  const key = `${geologyLayerSignature.value}|${geologyBbox ? JSON.stringify(geologyBbox) : ''}`
  if (!force && geologyCameraFitKey === key) return
  geologyCameraFitKey = key
  const target = computeGeologyCameraTarget(
    Cesium,
    origin,
    geologyBbox,
    activeGeologyLayer.value?.bbox ?? null,
    geologyZScale.value,
  )
  const offset = geologyCameraOffset(Cesium, target.radius)
  viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(target.center, target.radius), {
    offset: new Cesium.HeadingPitchRange(offset.heading, offset.pitch, offset.range),
    duration: 0,
  })
  viewer.scene.requestRender()
}

async function fetchGeologyJson(
  url: string,
  signal: AbortSignal,
  label: string,
): Promise<unknown> {
  let response: Response
  try {
    response = await layerFetch(url, {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
  } catch (err) {
    if (isAbortError(err)) throw err
    throw new Error(`${label}加载失败：网络请求失败（${errMessage(err)}）`)
  }
  if (!response.ok) {
    throw new Error(
      `${label}加载失败（HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}）`,
    )
  }
  try {
    return await response.json()
  } catch {
    throw new Error(`${label}解析失败：返回内容格式无效`)
  }
}

function teardownGeology(): void {
  geologyStyleGeneration += 1
  geologyPick.value = null
  disposeGeologyModels()
  clearGeologyBoreholes()
  geologyManifest.value = null
  geologyContext = null
  geologyStrataUi.value = []
  geologyStrataRuntime = []
  geologyStratumRuntimeByCode.clear()
  geologyBoreholes = []
  geologyEnuFrame = null
  geologyOrigin = null
  geologyBbox = null
  geologyBboxRef.value = null
  geologyCameraFitKey = ''
  geologyManifestUrl = ''
  geologyLayerName.value = ''
  geologyLoadedStrata.value = 0
  geologyFailedStrata.value = 0
  geologySchemeSource.value = ''
  geologySchemeName.value = ''
  geologyUsingFallback.value = false
  geologyContextNote.value = ''
  geologyWarnings.value = []
  geologyError.value = ''
  geologyLoading.value = false
  geologyReady.value = false
  geologyDisplayMode.value = 'scheme'
  geologyZScale.value = 1
  geologyExplode.value = 0
  geologyBoreholesVisible.value = true
  geologyGlobeOpacity.value = GEOLOGY_DEFAULT_GLOBE_OPACITY
  restoreGeologySceneState()
}

// ---------------------------------------------------------------------------
// geology：样式解析 / 模型与钻孔柱渲染
// ---------------------------------------------------------------------------
function buildGeologyRuntime(context: GeologyRenderContext): void {
  const manifest = geologyManifest.value
  if (!manifest) return
  const displayMode = geologyDisplayMode.value
  const uiList: GeologyStratumUi[] = []
  const runtimes: GeologyStratumRuntime[] = []
  manifest.strata.forEach((stratum, index) => {
    const style = resolveGeologyStratumStyle(
      stratum,
      context.rules,
      context.texturesById,
      displayMode,
      context.style.layerOverrides,
      index,
    )
    uiList.push({
      index: stratum.index,
      stratumCode: stratum.stratumCode,
      stratumName: stratum.stratumName,
      lithologyCode: stratum.lithologyCode,
      color: style.color,
      fillMode: style.degraded ? 'solid' : style.fillMode,
      requestedFillMode: style.fillMode,
      textureId: style.textureId,
      opacity: style.opacity,
      roughness: style.roughness,
      uvScale: style.uvScale,
      visible: style.visible,
      matched: style.matched,
      degraded: style.degraded,
      degradedReason: style.degradedReason,
      loaded: false,
      error: '',
      pending: true,
      hasModel: false,
      ruleLabel: geologyRuleLabel(style.rule),
      description: geologyStratumDescription(stratum.raw),
      topElevation: stratum.topElevation,
      bottomElevation: stratum.bottomElevation,
      thickness: stratum.averageThickness,
      holeCount: stratum.holeCount,
    })
    runtimes.push({
      manifest: stratum,
      uiIndex: index,
      style,
      model: null,
      shader: null,
      shaderTranslucent: false,
      texturePixels: null,
      useTexture: false,
    })
  })
  geologyStrataUi.value = uiList
  geologyStrataRuntime = runtimes
  geologyStratumRuntimeByCode.clear()
  for (const rt of runtimes) {
    if (rt.manifest.stratumCode && !geologyStratumRuntimeByCode.has(rt.manifest.stratumCode)) {
      geologyStratumRuntimeByCode.set(rt.manifest.stratumCode, rt)
    }
  }
  geologyLoadedStrata.value = 0
  geologyFailedStrata.value = 0
}

function resolveBoreholeStratumDisplay(
  stratum: GeologyBoreholeStratum,
  index: number,
): GeologyBoreholeStratumDisplay {
  const rt = geologyStratumRuntimeByCode.get(stratum.stratumCode)
  if (rt) {
    const ui = geologyStrataUi.value[rt.uiIndex]
    if (ui) {
      return {
        color: ui.color,
        fillMode: ui.fillMode,
        opacity: ui.opacity,
        roughness: ui.roughness,
        textureId: ui.textureId,
        visible: ui.visible,
        matched: ui.matched,
        degraded: ui.degraded,
        degradedReason: ui.degradedReason,
        rule: rt.style.rule,
      }
    }
  }
  const context = geologyContext
  if (!context) {
    return {
      color: '#94A3B8',
      fillMode: 'solid',
      opacity: 1,
      roughness: 0.85,
      textureId: null,
      visible: true,
      matched: false,
      degraded: false,
      degradedReason: '',
      rule: null,
    }
  }
  const style = resolveGeologyStratumStyle(
    {
      stratumCode: stratum.stratumCode,
      stratumName: stratum.stratumName,
      lithologyCode: stratum.lithologyCode,
      index,
    },
    context.rules,
    context.texturesById,
    geologyDisplayMode.value,
    context.style.layerOverrides,
    index,
  )
  return {
    color: style.color,
    fillMode: style.fillMode,
    opacity: style.opacity,
    roughness: style.roughness,
    textureId: style.textureId,
    visible: style.visible,
    matched: style.matched,
    degraded: style.degraded,
    degradedReason: style.degradedReason,
    rule: style.rule,
  }
}

function boreholeWorldCenter(
  cesium: CesiumModule,
  hole: GeologyBorehole,
  topY: number,
  bottomY: number,
  zScale: number,
): import('cesium').Cartesian3 {
  const centerY = ((topY + bottomY) / 2) * zScale
  return geologyLocalToWorld(cesium, geologyEnuFrame!, hole.local.x, centerY, hole.local.z)
}

/**
 * 钻孔柱外观：关闭深度测试（始终绘制在地层 / 地表之上），等价于 Three 侧的 depthTest=false。
 * 说明：Cesium 的 `CylinderGraphics` 并没有 `disableDepthTestDistance`（该属性只存在于
 * Point/Billboard/Label 等公告板类 Graphics），因此钻孔柱改用 `Primitive + GeometryInstance`
 * 实现，通过 `PerInstanceColorAppearance.renderState` 关闭 depthTest，同时保留拾取。
 */
function createBoreholeAppearance(
  cesium: CesiumModule,
): import('cesium').PerInstanceColorAppearance {
  return new cesium.PerInstanceColorAppearance({
    flat: true,
    translucent: true,
    closed: true,
    // 注意：Cesium 1.148 顶层未导出 RenderState；PerInstanceColorAppearance 接受部分
    // renderState 对象（内部会与默认状态合并），关闭深度测试以实现「始终置顶」。
    renderState: {
      depthTest: { enabled: false },
      depthMask: false,
      cull: { enabled: false },
      blending: cesium.BlendingState.ALPHA_BLEND,
    },
  })
}

function renderGeologyBoreholes(): void {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyEnuFrame || !geologyOrigin) return
  clearGeologyBoreholes()
  const holes = geologyBoreholes
  if (!holes.length) return
  const cesium = Cesium
  const radius = geologyBoreholeRadius(geologyBbox)
  const zScale = geologyZScale.value
  const originAlt = geologyOrigin.alt
  const fallbackColor = cesium.Color.fromCssColorString('#94A3B8')
  const instances: import('cesium').GeometryInstance[] = []
  let columns = 0
  holes.forEach((hole, holeIndex) => {
    const collarY = Number.isFinite(hole.local.y)
      ? hole.local.y
      : hole.elevation !== null
        ? hole.elevation - originAlt
        : 0
    hole.strata.forEach((stratum, stratumIndex) => {
      let topY: number
      let bottomY: number
      if (stratum.topElevation !== null && hole.elevation !== null) {
        topY = collarY + (stratum.topElevation - hole.elevation)
      } else {
        topY = collarY - stratum.topDepth
      }
      if (stratum.bottomElevation !== null && hole.elevation !== null) {
        bottomY = collarY + (stratum.bottomElevation - hole.elevation)
      } else {
        bottomY = collarY - stratum.bottomDepth
      }
      if (!Number.isFinite(topY) || !Number.isFinite(bottomY)) return
      if (bottomY > topY) {
        const swap = topY
        topY = bottomY
        bottomY = swap
      }
      if (topY - bottomY <= 0) return
      const display = resolveBoreholeStratumDisplay(stratum, stratumIndex)
      // 隐藏 / 全透明的地层不生成钻孔段（同时保证不可被点查）
      if (!display.visible || display.opacity <= 0.001) return
      const length = Math.max(0.01, (topY - bottomY) * zScale)
      const world = boreholeWorldCenter(cesium, hole, topY, bottomY, zScale)
      const color = (
        cesium.Color.fromCssColorString(display.color) ?? fallbackColor
      ).withAlpha(clampNumber(display.opacity, 0, 1))
      const instanceId = `geology-borehole:${hole.holeId}:${stratum.layerSeq}:${stratumIndex}`
      const geometry = new cesium.CylinderGeometry({
        length,
        topRadius: radius,
        bottomRadius: radius,
        slices: 16,
        vertexFormat: cesium.PerInstanceColorAppearance.VERTEX_FORMAT,
      })
      // CylinderGeometry 局部为 z-up：用世界中心处的 ENU 矩阵把 z 对齐天向，长度沿 z
      const modelMatrix = cesium.Transforms.eastNorthUpToFixedFrame(world)
      instances.push(
        new cesium.GeometryInstance({
          geometry,
          modelMatrix,
          id: instanceId,
          attributes: {
            color: cesium.ColorGeometryInstanceAttribute.fromColor(color),
          },
        }),
      )
      const entry: GeologyBoreholeEntry = {
        id: instanceId,
        hole,
        stratum,
        holeIndex,
        stratumIndex,
        topY,
        bottomY,
      }
      geologyBoreholeEntries.push(entry)
      geologyBoreholePickMap.set(instanceId, entry)
      columns += 1
    })
  })
  geologyBoreholeCount.value = holes.length
  geologyBoreholeRendered.value = columns
  if (instances.length > 0) {
    const primitive = new cesium.Primitive({
      geometryInstances: instances,
      appearance: createBoreholeAppearance(cesium),
      asynchronous: false,
      allowPicking: true,
      releaseGeometryInstances: false,
    })
    primitive.show = geologyBoreholesVisible.value
    viewer.scene.primitives.add(primitive)
    geologyBoreholePrimitive = primitive
  }
  viewer.scene.requestRender()
}

/** Z-Scale 变化：钻孔柱的位置 / 长度需按新的局部 +Y 缩放重建（不移动钻孔柱的水平位置）。 */
function updateGeologyBoreholeTransforms(): void {
  renderGeologyBoreholes()
}

/** 逐层显隐 / 不透明度 / 配色模式变化：按当前生效样式重建钻孔柱颜色。 */
function updateGeologyBoreholeStyles(): void {
  renderGeologyBoreholes()
}

function updateGeologyModelMatrices(): void {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyEnuFrame) return
  const totalCount = geologyStrataRuntime.length
  for (const rt of geologyStrataRuntime) {
    if (!rt.model) continue
    const offset = computeGeologyStratumPeelOffset(
      rt.uiIndex,
      totalCount,
      geologyExplode.value,
    )
    rt.model.modelMatrix = buildGeologyModelMatrix(
      Cesium,
      geologyEnuFrame,
      offset,
      geologyZScale.value,
    )
  }
  viewer.scene.requestRender()
}

function assignGeologyShader(rt: GeologyStratumRuntime): void {
  if (!Cesium || !viewer || viewer.isDestroyed() || !rt.model) return
  const ui = geologyStrataUi.value[rt.uiIndex]
  if (!ui) return
  const bundle = createGeologyShader(Cesium, {
    color: ui.color,
    opacity: ui.opacity,
    roughness: ui.roughness,
    uvScale: ui.uvScale,
    useTexture: rt.useTexture,
    texture: rt.texturePixels,
  })
  const oldShader = rt.shader
  rt.shader = bundle.shader
  rt.shaderTranslucent = bundle.translucent
  rt.model.customShader = bundle.shader
  if (oldShader) {
    try {
      if (!oldShader.isDestroyed()) oldShader.destroy()
    } catch {
      // ignore
    }
  }
  viewer.scene.requestRender()
}

async function loadOneGeologyStratum(
  rt: GeologyStratumRuntime,
  generation: number,
  signal: AbortSignal,
): Promise<void> {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyEnuFrame) return
  const ui = geologyStrataUi.value[rt.uiIndex]
  if (!ui) return
  ui.pending = true
  const fillMode = ui.requestedFillMode
  let useTexture = false
  let texturePixels: GeologyTexturePixels | null = null
  let degraded = ui.degraded
  let degradedReason = ui.degradedReason
  // 1) 贴图准备（纯色跳过；失败自动降级纯色并记录 warning，不阻塞模型）
  if (fillMode !== 'solid' && rt.style.texture) {
    try {
      const textureUrl = await prepareGeologyTextureUrl(
        rt.style.texture,
        fillMode,
        ui.color,
        signal,
      )
      if (generation !== geologyGeneration || unmounted) return
      texturePixels = await loadGeologyTexturePixels(textureUrl, signal)
      if (generation !== geologyGeneration || unmounted) return
      useTexture = true
    } catch (err) {
      if (isAbortError(err)) return
      if (generation !== geologyGeneration || unmounted) return
      degraded = true
      degradedReason = `贴图加载失败，已自动改用纯色（${errMessage(err)}）`
      addGeologyWarning(`地层「${ui.stratumName}」${degradedReason}`)
    }
  }
  if (generation !== geologyGeneration || unmounted || !Cesium || !viewer || viewer.isDestroyed()) {
    return
  }
  ui.degraded = degraded
  ui.degradedReason = degradedReason
  // 贴图失败 → 生效填充模式降级为 solid（期望模式保留在 requestedFillMode）
  ui.fillMode = useTexture ? fillMode : 'solid'
  rt.texturePixels = texturePixels
  rt.useTexture = useTexture
  // 2) 自定义着色器（纯色 / 贴图 / 底色+花纹）
  let bundle: ReturnType<typeof createGeologyShader>
  try {
    bundle = createGeologyShader(Cesium, {
      color: ui.color,
      opacity: ui.opacity,
      roughness: ui.roughness,
      uvScale: ui.uvScale,
      useTexture,
      texture: texturePixels,
    })
  } catch (err) {
    ui.pending = false
    ui.error = errMessage(err)
    geologyFailedStrata.value += 1
    addGeologyWarning(`地层「${ui.stratumName}」材质初始化失败：${ui.error}`)
    return
  }
  // 3) 加载 GLB：forwardAxis=X / upAxis=Y 使 glTF (+X 东, +Y 上, -Z 北) 对齐 ENU
  try {
    const offset = computeGeologyStratumPeelOffset(
      rt.uiIndex,
      geologyStrataRuntime.length,
      geologyExplode.value,
    )
    const model = await Cesium.Model.fromGltfAsync({
      // 地层 GLB 同样可能受网关鉴权保护：传带 Bearer 的 Resource，模型内引用的贴图/缓冲也会继承请求头
      url: authResource(rt.manifest.glbUrl),
      modelMatrix: buildGeologyModelMatrix(
        Cesium,
        geologyEnuFrame,
        offset,
        geologyZScale.value,
      ),
      forwardAxis: Cesium.Axis.X,
      upAxis: Cesium.Axis.Y,
      backFaceCulling: false,
      allowPicking: true,
      customShader: bundle.shader,
      id: { geologyPick: true, geologyStratumIndex: rt.uiIndex },
    })
    if (generation !== geologyGeneration || unmounted || !viewer || viewer.isDestroyed()) {
      try {
        model.destroy()
      } catch {
        // ignore
      }
      try {
        bundle.shader.destroy()
      } catch {
        // ignore
      }
      return
    }
    model.id = { geologyPick: true, geologyStratumIndex: rt.uiIndex }
    model.show = ui.visible && ui.opacity > 0.001
    viewer.scene.primitives.add(model)
    rt.model = model
    rt.shader = bundle.shader
    rt.shaderTranslucent = bundle.translucent
    ui.hasModel = true
    ui.loaded = true
    ui.pending = false
    ui.error = ''
    geologyLoadedStrata.value += 1
    viewer.scene.requestRender()
  } catch (err) {
    try {
      bundle.shader.destroy()
    } catch {
      // ignore
    }
    if (generation !== geologyGeneration || unmounted || isAbortError(err)) return
    ui.pending = false
    ui.loaded = false
    ui.hasModel = false
    ui.error = errMessage(err)
    geologyFailedStrata.value += 1
    addGeologyWarning(`地层「${ui.stratumName}」模型加载失败：${ui.error}`)
  }
}

async function loadGeologyStrata(generation: number, signal: AbortSignal): Promise<void> {
  const tasks = geologyStrataRuntime.map((rt) => loadOneGeologyStratum(rt, generation, signal))
  await Promise.all(tasks)
}

async function loadActiveGeology(): Promise<void> {
  if (!ready.value || !Cesium || !viewer || viewer.isDestroyed() || unmounted) return
  const layer = activeGeologyLayer.value
  const generation = ++geologyGeneration
  geologyStyleGeneration += 1
  abortGeologyRequests()
  teardownGeology()
  geologyLayerName.value = layer?.name || ''
  if (!layer) {
    if (!activeGravityLayer.value) applySceneCameraFallback()
    return
  }
  const manifestUrl = buildGeologyManifestUrl(layer)
  geologyManifestUrl = manifestUrl
  geologyLoading.value = true
  geologyError.value = ''
  const controller = new AbortController()
  geologyAbort = controller
  try {
    const rawManifest = await fetchGeologyJson(manifestUrl, controller.signal, '地质模型数据')
    if (generation !== geologyGeneration || unmounted) return
    const manifest = normalizeGeologyManifest(rawManifest, manifestUrl)
    const origin = resolveGeologyOrigin(manifest, layer.bbox ?? null)

    // 钻孔数据：宽容加载（缺失 / 失败仅提示，不阻塞地层模型）
    let boreholes: GeologyBorehole[] = []
    const boreholesUrl = buildGeologyBoreholesUrl(manifestUrl)
    if (boreholesUrl) {
      try {
        const rawBoreholes = await fetchGeologyJson(boreholesUrl, controller.signal, '钻孔数据')
        if (generation !== geologyGeneration || unmounted) return
        boreholes = normalizeGeologyBoreholes(rawBoreholes, manifest).boreholes
      } catch (err) {
        if (isAbortError(err)) return
        if (generation !== geologyGeneration || unmounted) return
        addGeologyWarning(`钻孔数据加载失败，已跳过 3D 钻孔柱：${errMessage(err)}`)
      }
    }
    if (generation !== geologyGeneration || unmounted) return

    // 样式上下文：直接消费图层 styleJson / 方案库 / 内置兜底
    let context: GeologyRenderContext
    try {
      context = await loadGeologyRenderContext(layer, manifest, controller.signal)
    } catch (err) {
      if (isAbortError(err)) return
      context = {
        style: { ...DEFAULT_GEOLOGY_STYLE, layerOverrides: {} },
        rules: BUILTIN_FALLBACK_RULES,
        texturesById: new Map(),
        scheme: null,
        source: 'fallback',
        note: '配色方案加载失败，已使用内置纯色方案。',
        usingFallback: true,
      }
      addGeologyWarning(`配色方案加载失败：${errMessage(err)}；已使用内置纯色方案`)
    }
    if (generation !== geologyGeneration || unmounted) return

    geologyManifest.value = manifest
    geologyContext = context
    geologyOrigin = origin
    geologyEnuFrame = createGeologyEnuFrame(Cesium, origin)
    geologyBoreholes = boreholes
    geologyBbox = resolveGeologyEnuBbox(manifest, boreholes)
    geologyBboxRef.value = geologyBbox
    geologyLayerName.value = layer.name || manifest.name || '地质模型'
    geologyDisplayMode.value = context.style.displayMode === 'solid' ? 'solid' : 'scheme'
    geologyZScale.value = clampNumber(
      context.style.verticalExaggeration,
      GEOLOGY_ZSCALE_MIN,
      GEOLOGY_ZSCALE_MAX,
    )
    geologyExplode.value = 0
    geologyBoreholesVisible.value = true
    geologyGlobeOpacity.value = GEOLOGY_DEFAULT_GLOBE_OPACITY
    geologySchemeSource.value = context.source
    geologySchemeName.value = context.scheme?.name || ''
    geologyUsingFallback.value = context.usingFallback
    geologyContextNote.value = context.note
    if (!manifest.originValid) {
      addGeologyWarning('模型数据未提供有效坐标原点，已改用图层范围中心定位')
    }
    if (manifest.strata.length === 0) {
      addGeologyWarning('模型数据中不含地层模型')
    }
    if (visibleGeologyLayers.value.length > 1) {
      addGeologyWarning(
        `当前有 ${visibleGeologyLayers.value.length} 个可见地质图层，仅渲染第一个「${layer.name}」`,
      )
    }
    applyGeologySceneState()
    fitGeologyCamera(true)
    buildGeologyRuntime(context)
    renderGeologyBoreholes()
    await loadGeologyStrata(generation, controller.signal)
    if (generation !== geologyGeneration || unmounted) return
    if (geologyStrataRuntime.length > 0 && geologyLoadedStrata.value === 0) {
      geologyReady.value = false
      geologyError.value = '地质模型地层加载失败：所有地层模型都未能加载，请检查数据是否完整后重试'
      restoreGeologySceneState()
    } else {
      geologyReady.value = true
      geologyError.value = ''
      fitGeologyCamera()
    }
    geologyLoading.value = false
    viewer.scene.requestRender()
  } catch (err) {
    if (generation !== geologyGeneration || unmounted || isAbortError(err)) return
    geologyLoading.value = false
    geologyReady.value = false
    geologyError.value = `地质模型加载失败：${errMessage(err)}`
    geologyManifest.value = null
    geologyContext = null
    disposeGeologyModels()
    clearGeologyBoreholes()
    restoreGeologySceneState()
  } finally {
    if (geologyAbort === controller) geologyAbort = null
  }
}

function retryGeology(): void {
  if (unmounted) return
  void loadActiveGeology()
}

async function refreshStratumShader(rt: GeologyStratumRuntime, seq: number): Promise<void> {
  if (!Cesium || !viewer || viewer.isDestroyed()) return
  const ui = geologyStrataUi.value[rt.uiIndex]
  if (!ui) return
  let useTexture = false
  let texturePixels: GeologyTexturePixels | null = null
  let degraded = ui.degraded
  let degradedReason = ui.degradedReason
  const requestedFillMode = ui.requestedFillMode
  if (requestedFillMode !== 'solid' && rt.style.texture) {
    try {
      const textureUrl = await prepareGeologyTextureUrl(rt.style.texture, requestedFillMode, ui.color)
      if (seq !== geologyStyleGeneration || unmounted) return
      texturePixels = await loadGeologyTexturePixels(textureUrl)
      if (seq !== geologyStyleGeneration || unmounted) return
      useTexture = true
    } catch (err) {
      if (seq !== geologyStyleGeneration || unmounted) return
      degraded = true
      degradedReason = `贴图加载失败，已自动改用纯色（${errMessage(err)}）`
      addGeologyWarning(`地层「${ui.stratumName}」${degradedReason}`)
    }
  }
  if (seq !== geologyStyleGeneration || unmounted) return
  ui.degraded = degraded
  ui.degradedReason = degradedReason
  ui.fillMode = useTexture ? requestedFillMode : 'solid'
  rt.texturePixels = texturePixels
  rt.useTexture = useTexture
  if (rt.model) assignGeologyShader(rt)
}

async function applyGeologyDisplayMode(): Promise<void> {
  const context = geologyContext
  const manifest = geologyManifest.value
  if (!context || !manifest || !Cesium || !viewer || viewer.isDestroyed()) return
  const seq = ++geologyStyleGeneration
  const mode = geologyDisplayMode.value
  geologyPick.value = null
  const tasks: Promise<void>[] = []
  for (const rt of geologyStrataRuntime) {
    const ui = geologyStrataUi.value[rt.uiIndex]
    if (!ui) continue
    const style = resolveGeologyStratumStyle(
      rt.manifest,
      context.rules,
      context.texturesById,
      mode,
      context.style.layerOverrides,
      rt.uiIndex,
    )
    rt.style = style
    ui.color = style.color
    ui.fillMode = style.degraded ? 'solid' : style.fillMode
    ui.requestedFillMode = style.fillMode
    ui.textureId = style.textureId
    ui.uvScale = style.uvScale
    ui.roughness = style.roughness
    ui.matched = style.matched
    ui.degraded = style.degraded
    ui.degradedReason = style.degradedReason
    ui.ruleLabel = geologyRuleLabel(style.rule)
    tasks.push(refreshStratumShader(rt, seq))
  }
  updateGeologyBoreholeStyles()
  await Promise.all(tasks)
  if (seq !== geologyStyleGeneration || unmounted) return
  viewer.scene.requestRender()
}

function toggleGeologyMode(): void {
  geologyDisplayMode.value = geologyDisplayMode.value === 'scheme' ? 'solid' : 'scheme'
  void applyGeologyDisplayMode()
}

function onGeologyZScaleInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  geologyZScale.value = clampNumber(value, GEOLOGY_ZSCALE_MIN, GEOLOGY_ZSCALE_MAX)
}

function onGeologyExplodeInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  geologyExplode.value = clampNumber(value, 0, geologyPeelMax.value)
}

function isGeologyStratumSolo(index: number): boolean {
  const list = geologyStrataUi.value
  const target = list[index]
  if (!target || !target.visible || list.length <= 1) return false
  return list.every((item, i) => i === index || !item.visible)
}

function setGeologyStratumVisibility(index: number, visible: boolean): void {
  const rt = geologyStrataRuntime[index]
  const ui = geologyStrataUi.value[index]
  if (!rt || !ui) return
  ui.visible = visible
  if (rt.model) rt.model.show = visible && ui.opacity > 0.001
}

function peelTopGeologyStratum(): void {
  const index = geologyStrataUi.value.findIndex((item) => item.visible)
  if (index < 0 || !geologyCanPeelTop.value) return
  setGeologyStratumVisibility(index, false)
  updateGeologyBoreholeStyles()
  viewer?.scene.requestRender()
}

function restoreNextGeologyStratum(): void {
  const list = geologyStrataUi.value
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (!list[i].visible) {
      setGeologyStratumVisibility(i, true)
      updateGeologyBoreholeStyles()
      viewer?.scene.requestRender()
      return
    }
  }
}

function resetAllGeologyPeeling(): void {
  for (let i = 0; i < geologyStrataUi.value.length; i += 1) {
    setGeologyStratumVisibility(i, true)
  }
  geologyExplode.value = 0
  updateGeologyModelMatrices()
  updateGeologyBoreholeStyles()
  viewer?.scene.requestRender()
}

function toggleGeologyStratumSolo(index: number): void {
  const list = geologyStrataUi.value
  if (list.length <= 1) return
  const solo = isGeologyStratumSolo(index)
  for (let i = 0; i < list.length; i += 1) {
    setGeologyStratumVisibility(i, solo ? true : i === index)
  }
  updateGeologyBoreholeStyles()
  viewer?.scene.requestRender()
}

function onGeologyGlobeOpacityInput(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  geologyGlobeOpacity.value = clampNumber(
    value,
    GEOLOGY_GLOBE_OPACITY_MIN,
    GEOLOGY_GLOBE_OPACITY_MAX,
  )
}

function onGeologyStratumVisible(index: number, event: Event): void {
  const rt = geologyStrataRuntime[index]
  const ui = geologyStrataUi.value[index]
  if (!rt || !ui) return
  const checked = (event.target as HTMLInputElement).checked
  ui.visible = checked
  if (rt.model) rt.model.show = checked && ui.opacity > 0.001
  updateGeologyBoreholeStyles()
  viewer?.scene.requestRender()
}

function onGeologyStratumOpacityInput(index: number, event: Event): void {
  const rt = geologyStrataRuntime[index]
  const ui = geologyStrataUi.value[index]
  if (!rt || !ui) return
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  const opacity = clampNumber(value, 0, 1)
  ui.opacity = opacity
  if (rt.model) rt.model.show = ui.visible && opacity > 0.001
  if (rt.shader && rt.model) {
    const translucent = opacity < 1
    if (rt.shaderTranslucent === translucent) {
      try {
        rt.shader.setUniform('u_opacity', opacity)
      } catch {
        assignGeologyShader(rt)
      }
    } else {
      // 跨越 opacity=1 阈值：透明/不透明通道切换需重建 CustomShader
      assignGeologyShader(rt)
    }
  }
  updateGeologyBoreholeStyles()
  viewer?.scene.requestRender()
}

function toggleGeologyBoreholes(): void {
  geologyBoreholesVisible.value = !geologyBoreholesVisible.value
}

function closeGeologyPick(): void {
  geologyPick.value = null
}

// ---------------------------------------------------------------------------
// geology：点查（地层模型 / 钻孔柱）与调试定位
// ---------------------------------------------------------------------------
function buildStratumPick(rt: GeologyStratumRuntime): GeologyStratumPickInfo | null {
  const ui = geologyStrataUi.value[rt.uiIndex]
  if (!ui) return null
  return {
    kind: 'stratum',
    layerId: activeGeologyLayer.value?.id ?? '',
    layerName: geologyLayerName.value,
    manifestName: geologyManifest.value?.name || '',
    index: rt.manifest.index,
    stratumCode: ui.stratumCode,
    stratumName: ui.stratumName,
    lithologyCode: ui.lithologyCode,
    description: ui.description,
    color: ui.color,
    fillMode: ui.fillMode,
    textureId: ui.textureId,
    opacity: ui.opacity,
    roughness: ui.roughness,
    matched: ui.matched,
    degraded: ui.degraded,
    degradedReason: ui.degradedReason,
    rule: rt.style.rule,
    topElevation: rt.manifest.topElevation,
    bottomElevation: rt.manifest.bottomElevation,
    thickness: rt.manifest.averageThickness,
    holeCount: rt.manifest.holeCount,
    displayMode: geologyDisplayMode.value,
    source: geologySchemeSource.value,
    loaded: ui.loaded,
  }
}

function buildBoreholePick(entry: GeologyBoreholeEntry): GeologyBoreholePickInfo {
  const hole = entry.hole
  const stratum = entry.stratum
  const display = resolveBoreholeStratumDisplay(stratum, entry.stratumIndex)
  return {
    kind: 'borehole',
    layerId: activeGeologyLayer.value?.id ?? '',
    layerName: geologyLayerName.value,
    manifestName: geologyManifest.value?.name || '',
    holeId: hole.holeId,
    holeName: hole.holeName || hole.holeId,
    holeType: hole.holeType,
    lng: hole.lng,
    lat: hole.lat,
    elevation: hole.elevation,
    totalDepth: hole.totalDepth,
    layerSeq: stratum.layerSeq,
    topDepth: stratum.topDepth,
    bottomDepth: stratum.bottomDepth,
    stratumCode: stratum.stratumCode,
    stratumName: stratum.stratumName,
    lithologyCode: stratum.lithologyCode,
    description: stratum.description,
    color: display.color,
    fillMode: display.fillMode,
    textureId: display.textureId,
    opacity: display.opacity,
    roughness: display.roughness,
    matched: display.matched,
    degraded: display.degraded,
    degradedReason: display.degradedReason,
    rule: display.rule,
    topElevation: stratum.topElevation,
    bottomElevation: stratum.bottomElevation,
    thickness: stratum.thickness,
    geologicAge: stratum.geologicAge,
    genesis: stratum.genesis,
    strata: hole.strata,
    displayMode: geologyDisplayMode.value,
    source: geologySchemeSource.value,
  }
}

function resolveGeologyPickFromPicked(picked: unknown): GeologyPickState | null {
  if (!picked || typeof picked !== 'object' || !Cesium) return null
  const record = picked as { id?: unknown; primitive?: unknown }
  const id = record.id
  if (isGeologyPickModelMeta(id)) {
    const rt = geologyStrataRuntime[id.geologyStratumIndex]
    if (rt && rt.model) return buildStratumPick(rt)
  }
  const primitive = record.primitive
  if (primitive) {
    for (const rt of geologyStrataRuntime) {
      if (rt.model && rt.model === primitive) return buildStratumPick(rt)
    }
  }
  const tryBorehole = (candidate: unknown): GeologyPickState | null => {
    // Primitive 拾取：picked.id 为 GeometryInstance 的字符串 id
    if (typeof candidate === 'string') {
      const entry = geologyBoreholePickMap.get(candidate)
      if (entry) return buildBoreholePick(entry)
    }
    if (candidate instanceof Cesium!.Entity) {
      const entry = geologyBoreholePickMap.get(candidate.id)
      if (entry) return buildBoreholePick(entry)
    }
    return null
  }
  return tryBorehole(id) ?? tryBorehole(primitive)
}

function projectWorldToCanvas(world: import('cesium').Cartesian3): { x: number; y: number } | null {
  if (!Cesium || !viewer || viewer.isDestroyed()) return null
  try {
    const position = Cesium.SceneTransforms.worldToWindowCoordinates(
      viewer.scene,
      world,
      new Cesium.Cartesian2(),
    )
    if (!position || !Number.isFinite(position.x) || !Number.isFinite(position.y)) return null
    return { x: position.x, y: position.y }
  } catch {
    return null
  }
}

function boreholeWorldTopBottom(
  entry: GeologyBoreholeEntry,
  zScale: number,
): [import('cesium').Cartesian3, import('cesium').Cartesian3] {
  const frame = geologyEnuFrame!
  const top = geologyLocalToWorld(
    Cesium!,
    frame,
    entry.hole.local.x,
    entry.topY * zScale,
    entry.hole.local.z,
  )
  const bottom = geologyLocalToWorld(
    Cesium!,
    frame,
    entry.hole.local.x,
    entry.bottomY * zScale,
    entry.hole.local.z,
  )
  return [top, bottom]
}

function distanceToSegment(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax
  const dy = by - ay
  const lenSq = dx * dx + dy * dy
  let t = lenSq > 0 ? ((px - ax) * dx + (py - ay) * dy) / lenSq : 0
  t = Math.max(0, Math.min(1, t))
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy))
}

/**
 * 钻孔柱屏幕近邻拾取：钻孔柱很细，且可能位于半透明地层之后（scene.pick 会先命中地层），
 * 因此按投影线段距离 + 像素半径判定，保证点击钻孔柱（或调试定位点）时稳定命中。
 */
function findBoreholeAtCanvasPosition(
  position: import('cesium').Cartesian2,
): GeologyBoreholeEntry | null {
  if (
    !Cesium ||
    !viewer ||
    viewer.isDestroyed() ||
    !geologyBoreholesVisible.value ||
    !geologyEnuFrame ||
    !geologyBoreholeEntries.length
  ) {
    return null
  }
  const zScale = geologyZScale.value
  const radius = geologyBoreholeRadius(geologyBbox)
  let best: { entry: GeologyBoreholeEntry; distance: number } | null = null
  for (const entry of geologyBoreholeEntries) {
    const display = resolveBoreholeStratumDisplay(entry.stratum, entry.stratumIndex)
    if (!display.visible || display.opacity <= 0.001) continue
    const centerWorld = boreholeWorldCenter(Cesium, entry.hole, entry.topY, entry.bottomY, zScale)
    const center = projectWorldToCanvas(centerWorld)
    const [topWorld, bottomWorld] = boreholeWorldTopBottom(entry, zScale)
    const top = projectWorldToCanvas(topWorld) ?? center
    const bottom = projectWorldToCanvas(bottomWorld) ?? center
    if (!top || !bottom || !center) continue
    let pixelRadius = 2
    try {
      const eastWorld = Cesium.Matrix4.multiplyByPoint(
        geologyEnuFrame,
        new Cesium.Cartesian3(
          entry.hole.local.x + radius,
          -entry.hole.local.z,
          ((entry.topY + entry.bottomY) / 2) * zScale,
        ),
        new Cesium.Cartesian3(),
      )
      const eastPoint = projectWorldToCanvas(eastWorld)
      if (eastPoint) {
        pixelRadius = Math.max(
          2,
          Math.hypot(eastPoint.x - center.x, eastPoint.y - center.y),
        )
      }
    } catch {
      pixelRadius = 2
    }
    const distance = distanceToSegment(
      position.x,
      position.y,
      top.x,
      top.y,
      bottom.x,
      bottom.y,
    )
    const threshold = Math.max(5, pixelRadius * 1.6 + 2)
    if (distance <= threshold && (!best || distance < best.distance)) {
      best = { entry, distance }
    }
  }
  return best?.entry ?? null
}

function pickGeologyAt(
  position: import('cesium').Cartesian2,
  skipBoreholeProximity = false,
): { hit: GeologyPickState | null; picked: unknown } {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyReady.value) {
    return { hit: null, picked: undefined }
  }
  if (!skipBoreholeProximity) {
    const boreholeEntry = findBoreholeAtCanvasPosition(position)
    if (boreholeEntry) return { hit: buildBoreholePick(boreholeEntry), picked: undefined }
  }
  let picked: unknown
  try {
    picked = viewer.scene.pick(position)
  } catch {
    picked = undefined
  }
  let hit = resolveGeologyPickFromPicked(picked)
  if (hit) return { hit, picked }
  // 点击到 3D Tiles 白模时保留其原有优先级（不穿透到其后的地质体）
  if (picked && isTilesFeatureLike(picked)) return { hit: null, picked }
  // 地表半透明时，地下地质体 / 钻孔柱可能被地球深度遮挡：临时隐藏 globe 再拾取一次
  const globe = viewer.scene.globe
  const wasShown = globe.show
  if (wasShown) {
    let underground: unknown
    try {
      globe.show = false
      underground = viewer.scene.pick(position)
    } catch {
      underground = undefined
    } finally {
      globe.show = wasShown
      viewer.scene.requestRender()
    }
    hit = resolveGeologyPickFromPicked(underground)
    if (hit) return { hit, picked: underground }
  }
  return { hit: null, picked }
}

function tryGeologyPickAt(position: import('cesium').Cartesian2): boolean {
  if (!geologyReady.value) return false
  const result = pickGeologyAt(position)
  if (!result.hit) return false
  geologyPick.value = result.hit
  gravityPick.value = null
  window.removeEventListener('keydown', handleCesiumKeydown)
  clearHighlight()
  closeFeaturePopup()
  viewer?.scene.requestRender()
  return true
}

function scanClientPointForPick(
  candidates: import('cesium').Cartesian3[],
  matches: (hit: GeologyPickState) => boolean,
  skipBoreholeProximity = false,
): { x: number; y: number } | null {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyReady.value) return null
  const rect = viewer.scene.canvas.getBoundingClientRect()
  const sceneCanvas = viewer.scene.canvas
  const scan = (): { x: number; y: number } | null => {
    for (const world of candidates) {
      const canvasPoint = projectWorldToCanvas(world)
      if (!canvasPoint) continue
      if (
        canvasPoint.x < 0 ||
        canvasPoint.y < 0 ||
        canvasPoint.x > rect.width ||
        canvasPoint.y > rect.height
      ) {
        continue
      }
      const result = pickGeologyAt(
        new Cesium!.Cartesian2(canvasPoint.x, canvasPoint.y),
        skipBoreholeProximity,
      )
      if (result.hit && matches(result.hit)) {
        const client = { x: rect.left + canvasPoint.x, y: rect.top + canvasPoint.y }
        // 避开被控制面板 / 弹窗覆盖的区域，保证真实鼠标点击能落到 canvas 上
        const topElement = document.elementFromPoint(client.x, client.y)
        if (topElement && topElement !== sceneCanvas) continue
        return client
      }
    }
    return null
  }
  let found = scan()
  if (found) return found
  // 地下地质体：保持 globe 隐藏扫描一轮，避免每个候选点重复切换
  const globe = viewer.scene.globe
  const wasShown = globe.show
  if (wasShown) {
    try {
      globe.show = false
      found = scan()
    } catch {
      found = null
    } finally {
      globe.show = wasShown
      viewer.scene.requestRender()
    }
  }
  return found
}

/** 调试定位：返回一个可点击到指定地层的客户端坐标（用于 E2E 稳定拾取）。 */
function screenPointForStratum(stratumCode: string): { x: number; y: number } | null {
  if (!Cesium || !viewer || viewer.isDestroyed() || !geologyReady.value) return null
  const rt = geologyStratumRuntimeByCode.get(stratumCode)
  if (!rt || !rt.model || !geologyBbox || !geologyEnuFrame || !geologyOrigin) return null
  // 优先使用单层自身包围盒（下部地层可能收窄）；缺省回退全局 bbox
  const bbox = resolveStratumEnuBounds(rt.manifest) ?? geologyBbox
  const frame = geologyEnuFrame
  const cx = (bbox.minX + bbox.maxX) / 2
  const cz = (bbox.minZ + bbox.maxZ) / 2
  const hx = Math.max(0.5, (bbox.maxX - bbox.minX) / 2)
  const hz = Math.max(0.5, (bbox.maxZ - bbox.minZ) / 2)
  let yTop = bbox.maxY
  let yBottom = bbox.minY
  if (rt.manifest.topElevation !== null && rt.manifest.bottomElevation !== null) {
    yTop = rt.manifest.topElevation - geologyOrigin.alt
    yBottom = rt.manifest.bottomElevation - geologyOrigin.alt
  }
  if (!Number.isFinite(yTop) || !Number.isFinite(yBottom) || yTop <= yBottom) {
    yTop = geologyBbox.maxY
    yBottom = geologyBbox.minY
  }
  const ys = [yTop - 0.02, (yTop + yBottom) / 2, yBottom + 0.02]
  // 侧立面在屏幕上的可见区域通常只有几像素宽：必须采样到非常贴近包围盒边界的位置，
  // 否则射线会先穿过上方地层。±0.999 用于命中东 / 西 / 南 / 北侧立面。
  const fractions = [-0.999, -0.7, -0.35, 0, 0.35, 0.7, 0.999]
  const candidates: import('cesium').Cartesian3[] = []
  for (const y of ys) {
    for (const fx of fractions) {
      for (const fz of fractions) {
        candidates.push(
          geologyLocalToWorld(Cesium, frame, cx + hx * fx, y, cz + hz * fz),
        )
      }
    }
    // 四边中点（立面）与四角
    for (const [fx, fz] of [
      [0.999, 0],
      [-0.999, 0],
      [0, 0.999],
      [0, -0.999],
      [0.999, 0.999],
      [0.999, -0.999],
      [-0.999, 0.999],
      [-0.999, -0.999],
    ]) {
      candidates.push(geologyLocalToWorld(Cesium, frame, cx + hx * fx, y, cz + hz * fz))
    }
  }
  candidates.push(Cesium.Cartesian3.clone(rt.model.boundingSphere.center))
  return scanClientPointForPick(
    candidates,
    (hit) => hit.kind === 'stratum' && hit.stratumCode === stratumCode,
    true,
  )
}

/** 调试定位：返回一个可点击到指定钻孔柱的客户端坐标（用于 E2E 稳定拾取）。 */
function screenPointForBorehole(holeId: string): { x: number; y: number } | null {
  if (
    !Cesium ||
    !viewer ||
    viewer.isDestroyed() ||
    !geologyReady.value ||
    !geologyEnuFrame ||
    !geologyBoreholesVisible.value
  ) {
    return null
  }
  const zScale = geologyZScale.value
  const entries = geologyBoreholeEntries.filter((entry) => entry.hole.holeId === holeId)
  if (!entries.length) return null
  const rect = viewer.scene.canvas.getBoundingClientRect()
  const candidates: Array<{ x: number; y: number }> = []
  for (const entry of entries) {
    const display = resolveBoreholeStratumDisplay(entry.stratum, entry.stratumIndex)
    if (!display.visible || display.opacity <= 0.001) continue
    const center = projectWorldToCanvas(
      boreholeWorldCenter(Cesium, entry.hole, entry.topY, entry.bottomY, zScale),
    )
    if (center) candidates.push(center)
    const [topWorld, bottomWorld] = boreholeWorldTopBottom(entry, zScale)
    const top = projectWorldToCanvas(topWorld)
    const bottom = projectWorldToCanvas(bottomWorld)
    if (top) candidates.push(top)
    if (bottom) candidates.push(bottom)
  }
  for (const point of candidates) {
    if (point.x < 0 || point.y < 0 || point.x > rect.width || point.y > rect.height) continue
    const picked = findBoreholeAtCanvasPosition(new Cesium.Cartesian2(point.x, point.y))
    if (picked && picked.hole.holeId === holeId) {
      const client = { x: rect.left + point.x, y: rect.top + point.y }
      const topElement = document.elementFromPoint(client.x, client.y)
      if (topElement && topElement !== viewer.scene.canvas) continue
      return client
    }
  }
  return null
}

function pickAtClient(clientX: number, clientY: number): GeologyPickState | null {
  if (!Cesium || !viewer || viewer.isDestroyed()) return null
  const rect = viewer.scene.canvas.getBoundingClientRect()
  handleSceneClick(new Cesium.Cartesian2(clientX - rect.left, clientY - rect.top))
  return geologyPick.value
}

function installGeologyDebugHandle(): void {
  if (typeof window === 'undefined') return
  const handle: GeologyDebugApi = {
    getState: () => getComponentState(),
    getViewer: () => viewer,
    getCesium: () => Cesium,
    pickAt: pickAtClient,
    screenPointForStratum,
    screenPointForBorehole,
    retry: retryGeology,
  }
  geologyDebugHandle = handle
  ;(window as unknown as { __gisGeologyCesiumDebug?: GeologyDebugApi }).__gisGeologyCesiumDebug =
    handle
}

function removeGeologyDebugHandle(): void {
  if (typeof window === 'undefined') return
  const host = window as unknown as { __gisGeologyCesiumDebug?: GeologyDebugApi }
  if (host.__gisGeologyCesiumDebug === geologyDebugHandle) {
    try {
      delete host.__gisGeologyCesiumDebug
    } catch {
      host.__gisGeologyCesiumDebug = undefined
    }
  }
  geologyDebugHandle = null
}

function handleSceneClick(position: import('cesium').Cartesian2) {
  if (!viewer || viewer.isDestroyed()) return
  if (tryGeologyPickAt(position)) return
  if (geologyPick.value) geologyPick.value = null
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
    // 量测与空间分析工具激活期间（日照阴影除外），暂停要素/重力/地质点查避免误触
    if (activeMapTool.value && activeMapTool.value !== 'shadow') return
    handleSceneClick(movement.position)
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK)

  cesiumToolEngine = new CesiumToolEngine(Cesium, viewer, {
    onResultAdd: (item) => {
      mapToolResults.value = [item, ...mapToolResults.value]
    },
    onResultUpdate: (id, patch) => {
      mapToolResults.value = mapToolResults.value.map((r) =>
        r.id === id ? { ...r, ...patch } : r,
      )
    },
    onProfileReady: (data) => {
      activeProfileData.value = data
    },
    onFloodReady: (data) => {
      hasActiveFlood.value = true
      mapFloodOptions.value = {
        ...mapFloodOptions.value,
        minHeight: data.minHeight,
        maxHeight: data.maxHeight,
        currentHeight: data.minHeight,
        playing: false,
      }
    },
    onHintChange: (hint) => {
      mapToolHint.value = hint
    },
    onToolChange: (tool) => {
      activeMapTool.value = tool
      if (tool !== 'shadow' && mapShadowOptions.value.playing) {
        stopShadowPlay()
      }
    },
  })
  cesiumToolEngine.setUnits(mapDistanceUnit.value, mapAreaUnit.value)
  cesiumToolEngine.setDistanceMode(mapDistanceMode.value)
  cesiumToolEngine.setLosOptions(mapLosOptions.value)

  installGeologyDebugHandle()
  ready.value = true
  engineLoading.value = false
  emit('ready')
  void refreshSceneLayers()
  syncWmsImageryLayers()
  void syncWfsLayers()
  void loadActiveGravity()
  void loadActiveGeology()
  // focusBbox 可能在 Cesium 就绪前就已传入：watcher 在 ready=false 时无法飞行，
  // 这里在场景就绪后补做显式定位（并压过刚触发的首屏自动取景）。
  if (explicitFocusBbox()) {
    pendingFocusBbox = explicitFocusBbox()
    void nextTick(() => {
      if (!unmounted) applyPendingFocus()
    })
  }
}

// ---------------------------------------------------------------------------
// watchers
// ---------------------------------------------------------------------------
watch(isLight, () => {
  applySceneTheme()
  // applySceneTheme 会恢复 depthTestAgainstTerrain=true；地质激活时需在其后重新应用地下视图状态
  if (geologySceneApplied) applyGeologySceneOverrides()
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
watch(wmsLayerSignature, () => {
  if (ready.value) syncWmsImageryLayers()
})
watch(wmsOpacitySignature, () => {
  if (ready.value) syncWmsOpacity()
})
watch(wfsLayerSignature, () => {
  if (ready.value) void syncWfsLayers()
})
watch(wfsOpacitySignature, () => {
  if (!ready.value) return
  // 透明度变化只就地重着色已加载要素，不重新请求 WFS、不重建数据源
  for (const layer of visibleWfsLayers.value) {
    const entry = wfsDataSourceMap.get(String(layer.id))
    if (!entry) continue
    entry.layer = layer
    applyWfsLayerStyle(entry.dataSource, layer)
  }
  viewer?.scene.requestRender()
})
watch(wfsStyleSignature, () => {
  if (!ready.value) return
  // 样式变化只就地更新已加载要素的颜色/标注，不重新请求 WFS、不重建数据源
  for (const layer of visibleWfsLayers.value) {
    const entry = wfsDataSourceMap.get(String(layer.id))
    if (!entry) continue
    entry.layer = layer
    applyWfsLayerStyle(entry.dataSource, layer)
  }
  viewer?.scene.requestRender()
})
watch(tilesStyleSignature, () => {
  if (!ready.value) return
  // 白模样式变化只就地更新 tileset.style，不重新加载 3D Tiles 切片
  for (const layer of visible3dLayers.value) {
    if (layer.serviceType !== '3dtiles') continue
    const entry = tilesetMap.get(String(layer.id))
    if (!entry) continue
    entry.layer = layer
    applyTilesetStyle(entry.tileset, layer)
  }
  viewer?.scene.requestRender()
})
watch(gravityLayerSignature, () => {
  if (ready.value) void loadActiveGravity()
})
watch(
  () => props.focusBbox,
  (bbox) => {
    const target = normalizedFocusBbox(bbox)
    // 场景尚未就绪时先挂起，待 viewer 可用后由 applyPendingFocus 补做
    pendingFocusBbox = target
    if (!target || !ready.value) return
    pendingFocusBbox = null
    // 显式定位优先于首屏自动取景；后续异步加载完成也不会再覆盖镜头
    ogcInitialFitDone = true
    flyToBbox(target)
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
  // 传入 ignoreFocus=true，避免 focusBbox 存在时用户切换 2D/3D 看不到视角变化
  if (tilesetMap.size === 0) fitGravityCamera(true, true)
})

// ---------------------------------------------------------------------------
// geology watchers
// ---------------------------------------------------------------------------
watch(geologyLayerSignature, () => {
  if (ready.value) void loadActiveGeology()
})
watch(geologyZScale, () => {
  updateGeologyModelMatrices()
  updateGeologyBoreholeTransforms()
})
watch(geologyExplode, () => {
  updateGeologyModelMatrices()
})
watch(geologyBoreholesVisible, (visible) => {
  if (geologyBoreholePrimitive) geologyBoreholePrimitive.show = visible
  viewer?.scene.requestRender()
})
watch(geologyGlobeOpacity, () => {
  if (geologySceneApplied) applyGeologySceneOverrides()
})

// ---------------------------------------------------------------------------
// 3D 量测与分析工具联动
// ---------------------------------------------------------------------------
function stopShadowPlay() {
  if (shadowPlayTimer !== null) {
    window.clearInterval(shadowPlayTimer)
    shadowPlayTimer = null
  }
  if (mapShadowOptions.value.playing) {
    mapShadowOptions.value = { ...mapShadowOptions.value, playing: false }
  }
}

function stopFloodPlay() {
  if (floodPlayTimer !== null) {
    window.clearInterval(floodPlayTimer)
    floodPlayTimer = null
  }
  if (mapFloodOptions.value.playing) {
    mapFloodOptions.value = { ...mapFloodOptions.value, playing: false }
  }
}

watch([mapDistanceUnit, mapAreaUnit], ([du, au]) => {
  cesiumToolEngine?.setUnits(du, au)
})
watch(mapDistanceMode, (mode) => {
  cesiumToolEngine?.setDistanceMode(mode)
})
watch(mapLosOptions, (opts) => {
  cesiumToolEngine?.setLosOptions(opts)
})
watch(depthTestEnabled, (enabled) => {
  if (!viewer || viewer.isDestroyed() || !viewer.scene.globe) return
  viewer.scene.globe.depthTestAgainstTerrain = enabled
  viewer.scene.requestRender()
})
watch(
  () => [mapShadowOptions.value.date, mapShadowOptions.value.minutes] as const,
  ([date, minutes]) => {
    if (activeMapTool.value === 'shadow') {
      cesiumToolEngine?.applyShadowTime(date, minutes)
    }
  },
)
watch(
  () => mapShadowOptions.value.playing,
  (playing) => {
    if (shadowPlayTimer !== null) {
      window.clearInterval(shadowPlayTimer)
      shadowPlayTimer = null
    }
    if (!playing) return
    shadowPlayTimer = window.setInterval(() => {
      if (activeMapTool.value !== 'shadow') {
        stopShadowPlay()
        return
      }
      const next = mapShadowOptions.value.minutes + 10
      mapShadowOptions.value = {
        ...mapShadowOptions.value,
        minutes: next > 1080 ? 360 : next,
      }
    }, 120)
  },
)
watch(
  () => mapFloodOptions.value.currentHeight,
  (h) => {
    if (hasActiveFlood.value) cesiumToolEngine?.updateFloodHeight(h)
  },
)
watch(
  () => mapFloodOptions.value.playing,
  (playing) => {
    if (floodPlayTimer !== null) {
      window.clearInterval(floodPlayTimer)
      floodPlayTimer = null
    }
    if (!playing || !hasActiveFlood.value) return
    floodPlayTimer = window.setInterval(() => {
      const { currentHeight, maxHeight, minHeight, speed } = mapFloodOptions.value
      const next = currentHeight + speed * 0.1
      if (next >= maxHeight) {
        mapFloodOptions.value = { ...mapFloodOptions.value, currentHeight: maxHeight, playing: false }
        stopFloodPlay()
      } else {
        mapFloodOptions.value = {
          ...mapFloodOptions.value,
          currentHeight: Math.max(minHeight, next),
        }
      }
    }, 100)
  },
)

function handleSelect3dTool(tool: MapToolId) {
  cesiumToolEngine?.activate(tool)
  if (tool === 'shadow') {
    cesiumToolEngine?.applyShadowTime(mapShadowOptions.value.date, mapShadowOptions.value.minutes)
  }
}

function handleCancel3dTool() {
  stopShadowPlay()
  cesiumToolEngine?.deactivate()
}

function handleToggle3dToolVisible(id: string, visible: boolean) {
  cesiumToolEngine?.toggleResultVisible(id, visible)
  mapToolResults.value = mapToolResults.value.map((r) => (r.id === id ? { ...r, visible } : r))
}

function handleRemove3dToolResult(id: string) {
  const removed = mapToolResults.value.find((r) => r.id === id)
  cesiumToolEngine?.removeResult(id)
  mapToolResults.value = mapToolResults.value.filter((r) => r.id !== id)
  if (removed?.tool === 'flood') {
    stopFloodPlay()
    hasActiveFlood.value = mapToolResults.value.some((r) => r.tool === 'flood')
  }
  if (activeProfileData.value?.id === id) {
    activeProfileData.value = null
    cesiumToolEngine?.setProfileHoverPoint(null)
  }
}

function handleClear3dToolResults() {
  stopShadowPlay()
  stopFloodPlay()
  hasActiveFlood.value = false
  activeProfileData.value = null
  cesiumToolEngine?.clearAll()
  mapToolResults.value = []
}

function handleOpenProfileResult(id: string) {
  const target = mapToolResults.value.find((r) => r.id === id)
  if (target?.profileData) activeProfileData.value = target.profileData
}

function handleCloseProfile() {
  activeProfileData.value = null
  cesiumToolEngine?.setProfileHoverPoint(null)
}

function handleCopy3dToolResult(item: MapToolResultItem) {
  void copyText(item.copyText, `已复制${item.title}`)
}

const gravityPanelCollapsed = ref(false)
const geologyPanelCollapsed = ref(false)

const isSceneFeatureWfs = computed(() =>
  Boolean(sceneFeatureEntry.value?.protocolLabel?.toUpperCase().includes('WFS')),
)

function handleCesiumKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (sceneFeatureOpen.value) {
      closeFeaturePopup()
      return
    }
    if (gravityPick.value) {
      gravityPick.value = null
      return
    }
    if (geologyPick.value) {
      geologyPick.value = null
      return
    }
    if (activeProfileData.value) {
      handleCloseProfile()
    }
    return
  }
  if (isEditableTarget(event.target) || hasModifierKey(event)) return
  if (event.key === 'r' || event.key === 'R') {
    resetCamera()
  } else if (event.key === ' ' && gravityTimeVarying.value && gravityManifest.value) {
    event.preventDefault()
    toggleGravityPlay()
  }
}

onMounted(() => {
  void initScene()
  window.addEventListener('keydown', handleCesiumKeydown)
})

function getComponentState() {
  return {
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
    geology: {
      ready: geologyReady.value,
      loading: geologyLoading.value,
      error: geologyError.value,
      manifestUrl: geologyManifestUrl,
      layer: activeGeologyLayer.value
        ? {
            id: activeGeologyLayer.value.id,
            slug: activeGeologyLayer.value.slug,
            name: activeGeologyLayer.value.name,
            serviceUrl: activeGeologyLayer.value.serviceUrl || '',
            styleVersion: activeGeologyLayer.value.styleVersion,
            bbox: activeGeologyLayer.value.bbox ?? null,
          }
        : null,
      layerName: geologyLayerName.value,
      manifestName: geologyManifest.value?.name || '',
      mode: geologyDisplayMode.value,
      displayMode: geologyDisplayMode.value,
      zScale: geologyZScale.value,
      explode: geologyExplode.value,
      boreholesVisible: geologyBoreholesVisible.value,
      globeOpacity: geologyGlobeOpacity.value,
      strataCount: geologyStrataUi.value.length,
      loadedStrata: geologyLoadedStrata.value,
      failedStrata: geologyFailedStrata.value,
      boreholeCount: geologyBoreholeCount.value,
      boreholesRendered: geologyBoreholeRendered.value,
      pick: geologyPick.value ? { ...geologyPick.value } : null,
      schemeSource: geologySchemeSource.value,
      schemeName: geologySchemeName.value,
      usingFallback: geologyUsingFallback.value,
      contextNote: geologyContextNote.value,
      warnings: [...geologyWarnings.value],
      degradedStrata: geologyDegradedStrata.value,
      degradedCount: geologyDegradedStrata.value.length,
      visibleCount: geologyVisibleCount.value,
      strata: geologyStrataUi.value.map((item) => ({ ...item })),
      origin: geologyOrigin ? { ...geologyOrigin } : null,
      bboxEnu: geologyBbox ? { ...geologyBbox } : null,
      globeTranslucent: Boolean(
        viewer && !viewer.isDestroyed() && viewer.scene.globe.translucency.enabled,
      ),
      collisionDetection:
        viewer && !viewer.isDestroyed()
          ? viewer.scene.screenSpaceCameraController.enableCollisionDetection
          : null,
      cameraFitKey: geologyCameraFitKey,
      debug: Boolean(geologyDebugHandle),
    },
  }
}

onBeforeUnmount(() => {
  unmounted = true
  refreshSeq += 1
  gravityGeneration += 1
  gravityFrameSeq += 1
  geologyGeneration += 1
  geologyStyleGeneration += 1
  pendingFocusBbox = null
  abortGravityRequests()
  abortGeologyRequests()
  wfsAbort?.abort()
  wfsAbort = null
  stopGravityPlayback()
  clearGravityPlayTimer()
  gravityPick.value = null
  gravityFrameCache.clear()
  wmsImageryMap.clear()
  wfsDataSourceMap.clear()
  loadedWmsCount.value = 0
  loadedWfsCount.value = 0
  window.removeEventListener('keydown', handleCesiumKeydown)
  clearHighlight()
  removeGeologyDebugHandle()
  teardownGeology()
  stopShadowPlay()
  stopFloodPlay()
  cesiumToolEngine?.destroy()
  cesiumToolEngine = null
  activeMapTool.value = null
  activeProfileData.value = null
  hasActiveFlood.value = false
  geologyBoreholePrimitive = null
  geologyBoreholes = []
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
  retryGeology,
  getState: getComponentState,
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
    data-geology-workbench
    data-geology-engine="cesium"
    :data-geology-theme="isLight ? 'light' : 'dark'"
    :data-geology-ready="geologyReady ? 'true' : 'false'"
    :data-geology-loading="geologyLoading ? 'true' : 'false'"
    :data-geology-mode="geologyDisplayMode"
    :data-geology-strata-count="geologyStrataCount"
    :data-geology-loaded-strata="geologyLoadedStrata"
    :data-geology-failed-strata="geologyFailedStrata"
    :data-geology-visible-count="geologyVisibleCount"
    :data-geology-borehole-count="geologyBoreholeCount"
    :data-geology-boreholes-count="geologyBoreholeCount"
    :data-geology-boreholes-visible="geologyBoreholesVisible ? 'true' : 'false'"
    :data-geology-degraded-count="geologyDegradedStrata.length"
    :data-geology-warning-count="geologyWarnings.length"
    :data-geology-z-scale="geologyZScale"
    :data-geology-explode-state="geologyExplode"
    :data-geology-globe-opacity-state="geologyGlobeOpacity"
    :data-geology-layer="String(activeGeologyLayer?.id ?? '')"
    :data-geology-layer-id="activeGeologyLayer?.id ?? ''"
    :data-geology-layer-count="visibleGeologyLayers.length"
    :data-geology-manifest-url="geologyManifestUrl"
    :data-geology-scheme-source="geologySchemeSource"
    :data-geology-using-fallback="geologyUsingFallback ? 'true' : 'false'"
    :data-geology-error="geologyError ? 'true' : 'false'"
    :data-geology-error-message="geologyError"
    aria-label="Cesium 三维、重力数据与地质模型场景"
  >
    <div ref="containerRef" class="gis-cesium-container h-full w-full" />

    <!-- Top-left toolbar: no-basemap / OSM switch & reset view -->
    <div class="gis-scene-toolbar absolute left-3 top-3 z-10 flex items-center gap-2">
      <div class="gis-scene-basemap-switch rounded-md border border-cyan-500/25 bg-[#0b1120]/90 p-0.5 shadow-lg backdrop-blur">
        <NRadioGroup v-model:value="basemapMode" size="small">
          <NRadioButton value="blank">无底图</NRadioButton>
          <NRadioButton value="osm">在线底图</NRadioButton>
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

    <!-- 3D 量测与空间分析工具箱 -->
    <MapToolDock
      mode="3d"
      :position-class="
        showGravityUi
          ? gravityPanelCollapsed
            ? 'top-12 right-[108px]'
            : 'top-12 right-[288px]'
          : 'top-12 right-3'
      "
      :active-tool="activeMapTool"
      :hint="mapToolHint"
      :results="mapToolResults"
      :distance-unit="mapDistanceUnit"
      :area-unit="mapAreaUnit"
      :distance-mode="mapDistanceMode"
      :los-options="mapLosOptions"
      :shadow-options="mapShadowOptions"
      :flood-options="mapFloodOptions"
      :has-active-flood="hasActiveFlood"
      :has-terrain="Boolean(activeTerrainLabel)"
      :depth-test-enabled="depthTestEnabled"
      @select-tool="handleSelect3dTool"
      @cancel-tool="handleCancel3dTool"
      @update:distance-unit="(v) => (mapDistanceUnit = v)"
      @update:area-unit="(v) => (mapAreaUnit = v)"
      @update:distance-mode="(v) => (mapDistanceMode = v)"
      @update:los-options="(v) => (mapLosOptions = v)"
      @update:shadow-options="(v) => (mapShadowOptions = v)"
      @update:flood-options="(v) => (mapFloodOptions = v)"
      @update:depth-test-enabled="(v) => (depthTestEnabled = v)"
      @toggle-visible="handleToggle3dToolVisible"
      @focus-result="(id) => cesiumToolEngine?.focusResult(id)"
      @remove-result="handleRemove3dToolResult"
      @clear-all="handleClear3dToolResults"
      @open-profile="handleOpenProfileResult"
      @copy-result="handleCopy3dToolResult"
    />

    <!-- 底部联动高程剖面图 -->
    <ElevationProfilePanel
      v-if="activeProfileData"
      :data="activeProfileData"
      :distance-unit="mapDistanceUnit"
      :bottom-class="gravityTimeVarying && gravityManifest ? 'bottom-[86px]' : 'bottom-3'"
      @close="handleCloseProfile"
      @hover="(pt) => cesiumToolEngine?.setProfileHoverPoint(pt)"
    />

    <!-- Cesium 3D status -->
    <div
      class="gis-scene-status pointer-events-none absolute right-3 top-3 z-10 max-w-[calc(100%-290px)] truncate rounded border border-cyan-500/20 bg-[#0b1120]/85 px-2.5 py-1 font-mono-code text-[10px] text-cyan-300/90 shadow"
      :title="statusText"
    >
      {{ statusText }}
    </div>

    <!-- Layer/terrain loading warnings -->
    <div
      v-if="loadErrors.length"
      class="gis-scene-load-errors absolute z-20"
    >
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

    <!-- 轻量空态提示条：仅在目录中完全没有 Cesium 兼容图层时显示在底部，不遮挡三维地球；有可用图层但用户未勾选时不弹遮挡层 -->
    <div
      v-if="showEmptyBanner && ready && !hasAnyCesiumLayers && !layerLoading"
      class="gis-scene-empty absolute bottom-3 left-1/2 z-10 flex max-w-[calc(100%-24px)] -translate-x-1/2 flex-wrap items-center justify-center gap-2 rounded-lg border border-cyan-500/25 bg-[#0b1120]/85 px-3.5 py-2 text-xs text-slate-300 shadow-lg backdrop-blur"
      data-cesium-empty
      role="status"
    >
      <span class="whitespace-nowrap">当前目录暂无适用于 Cesium 的图层</span>
      <button
        v-if="showSwitchOpenLayers"
        type="button"
        class="gis-switch-openlayers-btn !h-7 !px-2.5 !text-xs"
        data-cesium-switch-openlayers
        data-switch-openlayers
        title="切回二维地图"
        @click="emit('switch-open-layers')"
      >
        切回二维地图
      </button>
    </div>

    <!-- 重力数据控制面板 -->
    <button
      v-if="showGravityUi && gravityPanelCollapsed"
      type="button"
      class="gis-panel-expand-pill absolute right-3 top-12 z-20 inline-flex items-center gap-1.5 rounded-full border border-cyan-500/35 bg-[#0b1120]/90 px-3 py-1.5 text-xs font-medium text-cyan-200 shadow-lg backdrop-blur hover:border-cyan-400"
      data-gravity-panel-expand
      @click="gravityPanelCollapsed = false"
    >
      重力控制
    </button>
    <aside
      v-if="showGravityUi && !gravityPanelCollapsed"
      class="gis-gravity-panel absolute right-3 top-12 z-20 flex max-w-[calc(100%-24px)] flex-col overflow-hidden rounded-lg border shadow-xl backdrop-blur"
      :class="{
        'gis-gravity-panel--with-player': gravityTimeVarying,
        'gis-gravity-panel--with-geology': showGeologyUi,
      }"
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
        <div class="flex shrink-0 items-center gap-1.5">
          <span
            v-if="gravityReady"
            class="gis-gravity-state is-ready mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >就绪</span>
          <span
            v-else-if="gravityError"
            class="gis-gravity-state is-error mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >异常</span>
          <span
            v-else
            class="gis-gravity-state mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >加载中</span>
          <button
            type="button"
            class="gis-gravity-close text-[11px]"
            title="收起重力控制面板"
            aria-label="收起重力控制面板"
            @click="gravityPanelCollapsed = true"
          >收起</button>
        </div>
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
            {{ gravityLayerName || gravityManifest.name || '重力数据' }} · 版本 v{{ gravityManifest.schemaVersion }}
          </div>
          <div class="gis-gravity-meta mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[11px]">
            <span>网格 <b class="font-mono-code" data-gravity-grid>{{ gravityManifest.grid.width }} × {{ gravityManifest.grid.height }}</b></span>
            <span>
              {{ gravityTimeVarying ? `时变 · ${gravityEpochCount} 历元` : `${GRAVITY_STATIC_LABEL} · ${gravityEpochCount} 历元` }}
            </span>
            <span v-if="gravityManifest.bboxSource === 'default'" class="gis-gravity-warn">范围缺省为全球</span>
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
                title="恢复默认值域（无预设时取首帧最小值和最大值）"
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
                网格过大，已平均降采样至 {{ gravityReliefSampleWidth }} × {{ gravityReliefSampleHeight }}（最多 {{ 1500 }} 个单元）。
              </template>
              <template v-else>每个网格按数值大小 × {{ gravityExaggerationText }} 起伏，可调夸张系数。</template>
              切回 2D 会清除 3D 单元并恢复矩形栅格。
            </div>
          </div>

          <div class="gis-gravity-hint">
            左键点击数据范围以内可采样数值与单位；范围以外仍可点查三维白模。
            <template v-if="gravityTimeVarying">下方时间轴可播放历元，倍速 0.5× / 1× / 2× / 4×。</template>
          </div>
        </template>

        <div v-else-if="!gravityError && !gravityManifest" class="gis-gravity-muted py-3 text-[11px] leading-relaxed">
          正在准备重力数据…
        </div>
      </div>
    </aside>

    <!-- 地质模型控制面板（左侧；重力面板固定在右侧，二者互不遮挡） -->
    <button
      v-if="showGeologyUi && geologyPanelCollapsed"
      type="button"
      class="gis-panel-expand-pill absolute left-3 top-12 z-20 inline-flex items-center gap-1.5 rounded-full border border-cyan-500/35 bg-[#0b1120]/90 px-3 py-1.5 text-xs font-medium text-cyan-200 shadow-lg backdrop-blur hover:border-cyan-400"
      data-geology-panel-expand
      @click="geologyPanelCollapsed = false"
    >
      地质控制
    </button>
    <aside
      v-if="showGeologyUi && !geologyPanelCollapsed"
      class="gis-geology-panel absolute left-3 top-12 z-20 flex max-w-[calc(100%-24px)] flex-col overflow-hidden rounded-lg border shadow-xl backdrop-blur"
      :class="{
        'gis-geology-panel--with-gravity': showGravityUi,
        'gis-geology-panel--with-legend': Boolean(gravityManifest && gravityReady),
        'gis-geology-panel--with-player': Boolean(gravityManifest && gravityReady && gravityTimeVarying),
      }"
      data-geology-panel
      :data-geology-mode="geologyDisplayMode"
      aria-label="地质模型控制面板"
    >
      <div class="gis-geology-panel-head flex shrink-0 items-start justify-between gap-2 px-3 py-2">
        <div class="min-w-0">
          <div class="gis-geology-kicker font-mono-code text-[10px] uppercase tracking-[0.12em]">
            地质模型
          </div>
          <div class="gis-geology-name truncate text-sm font-semibold">
            {{ geologyLayerName || geologyManifest?.name || '地质模型' }}
          </div>
        </div>
        <div class="flex shrink-0 items-center gap-1.5">
          <span
            v-if="geologyReady"
            class="gis-geology-state is-ready mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >就绪</span>
          <span
            v-else-if="geologyError"
            class="gis-geology-state is-error mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >异常</span>
          <span
            v-else
            class="gis-geology-state mt-0.5 shrink-0 rounded-full px-1.5 py-0.5 font-mono-code text-[9px]"
          >加载中</span>
          <button
            type="button"
            class="gis-geology-close text-[11px]"
            title="收起地质控制面板"
            aria-label="收起地质控制面板"
            @click="geologyPanelCollapsed = true"
          >收起</button>
        </div>
      </div>

      <div
        v-if="geologyLoading"
        class="gis-geology-loading flex shrink-0 items-center gap-2"
        data-geology-loading
        role="status"
      >
        <NSpin size="small" />
        <span>{{ geologyLoadingLabel }}</span>
      </div>

      <div
        v-if="geologyError"
        class="gis-geology-error shrink-0"
        data-geology-error
        role="alert"
      >
        <div class="flex items-start gap-2">
          <NIcon class="mt-0.5 shrink-0 text-sm"><WarningOutline /></NIcon>
          <div class="min-w-0 space-y-1">
            <div class="font-medium">地质模型加载失败</div>
            <div class="break-words text-[11px] leading-relaxed">{{ geologyError }}</div>
            <button
              type="button"
              class="gis-geology-retry mt-1"
              data-geology-retry
              @click="retryGeology"
            >重试</button>
          </div>
        </div>
      </div>

      <div class="gis-geology-panel-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-2.5">
        <!-- manifest 摘要 -->
        <div v-if="geologyManifest" class="gis-geology-summary">
          <div class="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span class="gis-geology-title truncate text-[13px] font-semibold">
              {{ geologyManifest.name || geologyLayerName || '地质模型' }}
            </span>
            <span class="gis-geology-unit font-mono-code text-xs">v{{ geologyManifest.schemaVersion }}</span>
          </div>
          <div v-if="geologyOriginText" class="gis-geology-sub mt-0.5 font-mono-code text-[10px] leading-relaxed">
            {{ geologyOriginText }}
          </div>
          <div class="gis-geology-meta mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[11px]">
            <span>地层 <b class="font-mono-code" data-geology-strata-loaded>{{ geologyLoadedStrata }} / {{ geologyStrataCount }}</b></span>
            <span v-if="geologyFailedStrata > 0" class="gis-geology-warn">失败 <b class="font-mono-code">{{ geologyFailedStrata }}</b></span>
            <span>钻孔 <b class="font-mono-code">{{ geologyBoreholeCount }}</b></span>
          </div>
          <div class="gis-geology-meta mt-0.5 text-[11px]">
            配色：{{ geologySchemeName || '—' }}
            <span class="gis-geology-muted">· {{ geologySchemeSourceLabel }}</span>
          </div>
          <div v-if="geologyUsingFallback" class="gis-geology-warn mt-0.5 text-[10px] leading-relaxed" data-geology-fallback>
            配色方案未生效，已改用内置纯色方案。
          </div>
          <div v-if="geologyContextNote" class="gis-geology-muted mt-0.5 text-[10px] leading-relaxed">
            {{ geologyContextNote }}
          </div>
        </div>

        <!-- 告警（钻孔缺失 / 贴图降级 / GLB 失败等） -->
        <div v-if="geologyWarnings.length" class="gis-geology-warnings" data-geology-warnings>
          <div
            v-for="(message, index) in geologyWarnings"
            :key="index"
            class="gis-geology-warning"
            data-geology-warning
          >{{ message }}</div>
        </div>

        <template v-if="geologyManifest">
          <!-- 配色模式：scheme / solid -->
          <div class="gis-geology-section">
            <div class="gis-geology-section-head">
              <span>配色模式</span>
              <span class="gis-geology-muted text-[10px]">
                {{ geologyDisplayMode === 'scheme' ? '方案' : '纯色' }}
              </span>
            </div>
            <button
              type="button"
              class="gis-geology-mode-btn mt-1.5"
              :class="{ 'is-solid': geologyDisplayMode === 'solid' }"
              :data-geology-mode-btn="geologyDisplayMode"
              :data-geology-mode-target="geologyDisplayMode === 'scheme' ? 'solid' : 'scheme'"
              :aria-pressed="geologyDisplayMode === 'solid' ? 'true' : 'false'"
              :aria-label="`当前${geologyDisplayMode === 'scheme' ? '配色方案' : '纯色模式'}，点击切换到${geologyModeTargetLabel}`"
              @click="toggleGeologyMode"
            >
              <span class="gis-geology-mode-track"><span class="gis-geology-mode-dot" /></span>
              <span class="gis-geology-mode-current">
                {{ geologyDisplayMode === 'scheme' ? '配色方案' : '纯色模式' }}
              </span>
              <span class="gis-geology-mode-hint">切换到{{ geologyModeTargetLabel }}</span>
            </button>
            <div class="gis-geology-muted mt-1 text-[10px] leading-relaxed">
              配色方案按方案规则显示纯色、贴图或底色加花纹；纯色模式不显示贴图，只使用每层生效的颜色。贴图加载失败时自动改用纯色。
            </div>
          </div>

          <!-- Z-Scale 与分层剥离 -->
          <div class="gis-geology-section">
            <div class="gis-geology-section-head">
              <span>垂向拉伸</span>
              <span class="gis-geology-muted font-mono-code text-[10px]" data-geology-zscale-value>{{ geologyZScale.toFixed(2) }}×</span>
            </div>
            <input
              type="range"
              class="gis-geology-range mt-1 w-full"
              data-geology-zscale
              :min="GEOLOGY_ZSCALE_MIN"
              :max="GEOLOGY_ZSCALE_MAX"
              step="0.05"
              aria-label="垂向拉伸"
              :value="geologyZScale"
              @input="onGeologyZScaleInput"
            >
            <div class="gis-geology-muted mt-1 text-[10px] leading-relaxed">
              仅拉伸垂向（高度）方向；钻孔柱位置与长度同步缩放。
            </div>
          </div>

          <div class="gis-geology-section">
            <div class="gis-geology-section-head">
              <span>分层剥离</span>
              <span class="gis-geology-muted font-mono-code text-[10px]" data-geology-explode-value>{{ geologyExplode.toFixed(0) }} m</span>
            </div>
            <input
              type="range"
              class="gis-geology-range mt-1 w-full"
              data-geology-explode
              min="0"
              :max="geologyPeelMax"
              step="10"
              aria-label="分层剥离间距"
              :value="geologyExplode"
              @input="onGeologyExplodeInput"
            >
            <div v-if="geologyStrataCount > 0" class="gis-geology-peel-actions mt-1.5">
              <button
                type="button"
                class="gis-geology-peel-btn"
                data-geology-peel-top
                :disabled="!geologyCanPeelTop"
                title="隐藏当前最顶层可见地层"
                @click="peelTopGeologyStratum"
              >
                剥离顶层
              </button>
              <button
                type="button"
                class="gis-geology-peel-btn"
                data-geology-restore-layer
                :disabled="!geologyCanRestoreLayer"
                title="恢复最靠下的一层已隐藏地层"
                @click="restoreNextGeologyStratum"
              >
                恢复一层
              </button>
              <button
                type="button"
                class="gis-geology-peel-btn"
                data-geology-reset-peel
                :disabled="!geologyCanRestoreLayer && geologyExplode === 0"
                title="恢复全部地层显示并归零剥离间距"
                @click="resetAllGeologyPeeling"
              >
                全部还原
              </button>
            </div>
            <div class="gis-geology-muted mt-1 text-[10px] leading-relaxed">
              按层序沿天向逐层拉开各覆盖地层间距，便于观察下伏地层结构，不移动钻孔柱。
            </div>
          </div>

          <!-- 地表半透明与钻孔柱 -->
          <div class="gis-geology-section">
            <div class="gis-geology-section-head">
              <span>地表半透明</span>
              <span class="gis-geology-muted font-mono-code text-[10px]" data-geology-globe-opacity-value>{{ Math.round(geologyGlobeOpacity * 100) }}%</span>
            </div>
            <input
              type="range"
              class="gis-geology-range mt-1 w-full"
              data-geology-globe-opacity
              :min="GEOLOGY_GLOBE_OPACITY_MIN"
              :max="GEOLOGY_GLOBE_OPACITY_MAX"
              step="0.01"
              aria-label="地表半透明程度"
              :value="geologyGlobeOpacity"
              @input="onGeologyGlobeOpacityInput"
            >
            <div class="gis-geology-muted mt-1 text-[10px] leading-relaxed">
              开启地表半透明并关闭相机碰撞检测，可旋转 / 缩放进入地下查看地层。
            </div>
            <div class="mt-2 flex items-center justify-between gap-2">
              <span class="text-[11px]">3D 钻孔柱</span>
              <button
                type="button"
                class="gis-geology-toggle"
                :class="{ 'is-on': geologyBoreholesVisible }"
                role="switch"
                data-geology-boreholes-toggle
                :aria-checked="geologyBoreholesVisible ? 'true' : 'false'"
                :aria-label="geologyBoreholesVisible ? '隐藏 3D 钻孔柱' : '显示 3D 钻孔柱'"
                @click="toggleGeologyBoreholes"
              >
                <span class="gis-geology-switch-track"><span class="gis-geology-switch-dot" /></span>
                <span class="font-mono-code text-[10px]">{{ geologyBoreholesVisible ? 'ON' : 'OFF' }}</span>
              </button>
            </div>
          </div>

          <!-- 地层列表 -->
          <div class="gis-geology-section">
            <div class="gis-geology-section-head">
              <span>地层（{{ geologyStrataCount }}）</span>
              <span class="gis-geology-muted font-mono-code text-[10px]">
                {{ geologyLoadedStrata }} / {{ geologyStrataCount }} 已加载
              </span>
            </div>
            <div v-if="geologyStrataCount === 0" class="gis-geology-muted mt-1.5 text-[11px] leading-relaxed">
              模型数据中不含地层模型，暂无可显示的地层。
            </div>
            <div
              v-for="(stratum, index) in geologyStrataUi"
              :key="`${stratum.stratumCode}:${index}`"
              class="gis-geology-stratum"
              :class="{
                'is-hidden': !stratum.visible,
                'is-error': Boolean(stratum.error),
                'is-degraded': stratum.degraded,
              }"
              :data-geology-stratum="stratum.stratumCode"
              :data-geology-stratum-index="index"
              :data-geology-stratum-loaded="stratum.loaded ? 'true' : 'false'"
              :data-geology-stratum-degraded="stratum.degraded ? 'true' : 'false'"
              :data-geology-stratum-state="geologyStratumState(stratum)"
              :data-geology-stratum-color="stratum.color"
              :data-geology-stratum-fill-mode="stratum.fillMode"
              :data-geology-stratum-requested-fill-mode="stratum.requestedFillMode"
              :data-geology-stratum-name="stratum.stratumName"
            >
              <div class="flex items-center gap-2">
                <input
                  type="checkbox"
                  class="gis-geology-check shrink-0"
                  :data-geology-stratum-visible="stratum.stratumCode"
                  :data-geology-stratum-visible-index="index"
                  :data-geology-stratum-index="index"
                  :checked="stratum.visible"
                  :aria-label="`显示地层 ${stratum.stratumName}`"
                  @change="onGeologyStratumVisible(index, $event)"
                >
                <span
                  class="gis-geology-swatch shrink-0"
                  :style="{ background: stratum.color }"
                  :data-geology-stratum-swatch="stratum.stratumCode"
                  :data-color="stratum.color"
                  aria-hidden="true"
                />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-1.5">
                    <span class="truncate text-[12px] font-medium" :title="stratum.stratumName">{{ stratum.stratumName }}</span>
                    <span class="gis-geology-code shrink-0 font-mono-code text-[10px]">{{ stratum.stratumCode }}</span>
                  </div>
                  <div class="gis-geology-stratum-meta flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[10px]">
                    <span>{{ GEOLOGY_FILL_MODE_LABELS[stratum.requestedFillMode] }}</span>
                    <span v-if="stratum.matched">· {{ stratum.ruleLabel }}</span>
                    <span v-else>· 默认底色</span>
                    <span v-if="stratum.degraded" class="gis-geology-warn" :title="stratum.degradedReason">· 已改用纯色</span>
                    <span v-if="stratum.pending" class="gis-geology-muted">· 加载中…</span>
                    <span v-else-if="stratum.error" class="gis-geology-error-text" :title="stratum.error">· 加载失败</span>
                    <span v-else-if="!stratum.loaded" class="gis-geology-muted">· 未加载</span>
                  </div>
                </div>
                <button
                  v-if="geologyStrataCount > 1"
                  type="button"
                  class="gis-geology-solo-btn shrink-0"
                  :class="{ 'is-active': isGeologyStratumSolo(index) }"
                  :data-geology-stratum-solo="stratum.stratumCode"
                  :title="isGeologyStratumSolo(index) ? '恢复显示全部地层' : '仅显示此地层'"
                  :aria-pressed="isGeologyStratumSolo(index) ? 'true' : 'false'"
                  @click="toggleGeologyStratumSolo(index)"
                >
                  独显
                </button>
              </div>
              <div class="mt-1 flex items-center gap-2 pl-[22px]">
                <span class="gis-geology-muted shrink-0 text-[10px]">不透明度</span>
                <input
                  type="range"
                  class="gis-geology-range gis-geology-stratum-opacity min-w-0 flex-1"
                  :data-geology-stratum-opacity="stratum.stratumCode"
                  :data-geology-stratum-opacity-index="index"
                  :data-geology-stratum-index="index"
                  min="0"
                  max="1"
                  step="0.01"
                  :aria-label="`${stratum.stratumName} 不透明度`"
                  :value="stratum.opacity"
                  @input="onGeologyStratumOpacityInput(index, $event)"
                >
                <span class="gis-geology-muted w-8 shrink-0 text-right font-mono-code text-[10px]">
                  {{ Math.round(stratum.opacity * 100) }}%
                </span>
              </div>
              <div
                v-if="stratum.degraded"
                class="gis-geology-degrade mt-1 pl-[22px] text-[10px] leading-relaxed"
                :data-geology-degraded="stratum.degraded ? stratum.stratumCode : undefined"
                data-geology-degraded-reason
              >
                {{ stratum.degradedReason || '贴图不可用，已改用纯色' }}
              </div>
              <div
                v-else-if="stratum.error"
                class="gis-geology-error-text mt-1 pl-[22px] text-[10px] leading-relaxed"
                data-geology-stratum-error
              >
                {{ stratum.error }}
              </div>
            </div>
          </div>

          <div class="gis-geology-hint">
            左键点击地层或钻孔柱查看属性（优先于重力与白模点查）；开启地表半透明后可旋转进入地下；重置视角回到当前地质体适配视角。
          </div>
        </template>

        <div v-else-if="!geologyError" class="gis-geology-muted py-3 text-[11px] leading-relaxed">
          正在准备地质模型…
        </div>
      </div>
    </aside>

    <!-- 鼠标点查卡片 -->
    <div
      v-if="gravityPick"
      class="gis-gravity-pick absolute z-30 overflow-hidden rounded-lg border shadow-2xl backdrop-blur"
      :class="{ 'gis-gravity-pick--with-geology': showGeologyUi }"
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
          该位置没有有效数值，请点击相邻位置重试。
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
          按周围网格插值取值（当前历元；切换色带或值域时同步更新）
        </div>
      </div>
    </div>

    <!-- 地质模型点查卡片（地层 / 钻孔柱） -->
    <div
      v-if="geologyPick"
      class="gis-geology-pick absolute z-30 overflow-hidden rounded-lg border shadow-2xl backdrop-blur"
      :class="{ 'gis-geology-pick--with-gravity': showGravityUi }"
      data-geology-pick
      :data-geology-pick-kind="geologyPick.kind"
      :data-geology-pick-code="geologyPick.stratumCode"
      :data-geology-pick-hole="geologyPickBorehole?.holeId"
      :data-geology-pick-name="geologyPick.stratumName"
      :data-geology-pick-fill-mode="geologyPick.fillMode"
      :data-geology-pick-degraded="geologyPick.degraded ? 'true' : 'false'"
      :data-geology-pick-rule="geologyPick.rule ? geologyRuleLabel(geologyPick.rule) : 'fallback'"
      role="dialog"
      aria-label="地质模型点查结果"
    >
      <div class="gis-geology-pick-head flex items-center justify-between gap-2 px-2.5 py-1.5">
        <span class="gis-geology-kicker font-mono-code text-[10px] uppercase tracking-[0.1em]">
          {{ geologyPick.kind === 'borehole' ? '钻孔柱点查' : '地层点查' }}
        </span>
        <button
          type="button"
          class="gis-geology-close"
          data-geology-pick-close
          aria-label="关闭地质点查"
          title="关闭"
          @click="closeGeologyPick"
        >
          <NIcon><CloseOutline /></NIcon>
        </button>
      </div>
      <div class="gis-geology-pick-body px-2.5 pb-2.5 pt-1">
        <div class="flex items-center gap-2">
          <span class="gis-geology-pick-dot shrink-0" :style="{ background: geologyPick.color }" />
          <span class="gis-geology-pick-title truncate text-sm font-semibold" data-geology-pick-title>
            {{ geologyPick.stratumName || geologyPick.stratumCode }}
          </span>
          <span class="gis-geology-code shrink-0 font-mono-code text-[10px]">{{ geologyPick.stratumCode }}</span>
        </div>
        <div class="gis-geology-pick-sub mt-0.5 text-[11px] leading-relaxed">
          {{ geologyPick.layerName || geologyPick.manifestName || '地质模型' }}
          <template v-if="geologyPickBorehole">
            · 钻孔 {{ geologyPickBorehole.holeName }}（{{ geologyPickBorehole.holeId }}）
          </template>
        </div>

        <div class="gis-geology-pick-rows mt-1.5">
          <template v-if="geologyPickBorehole">
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">钻孔编号</span>
              <span class="gis-geology-popup-value font-mono-code" data-geology-pick-hole-id>{{ geologyPickBorehole.holeId }}</span>
            </div>
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">钻孔名称 / 类型</span>
              <span class="gis-geology-popup-value">{{ geologyPickBorehole.holeName }} · {{ geologyPickBorehole.holeType || '—' }}</span>
            </div>
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">孔口高程 / 孔深</span>
              <span class="gis-geology-popup-value font-mono-code">
                {{ formatGeologyNumber(geologyPickBorehole.elevation, 1, 'm') }} / {{ formatGeologyNumber(geologyPickBorehole.totalDepth, 1, 'm') }}
              </span>
            </div>
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">孔位经纬度</span>
              <span class="gis-geology-popup-value font-mono-code">
                {{ geologyPickBorehole.lng !== null && geologyPickBorehole.lat !== null ? `${geologyPickBorehole.lng.toFixed(5)}°, ${geologyPickBorehole.lat.toFixed(5)}°` : '—' }}
              </span>
            </div>
          </template>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">地层名称 / 编码</span>
            <span class="gis-geology-popup-value">{{ geologyPick.stratumName }} · <span class="font-mono-code">{{ geologyPick.stratumCode }}</span></span>
          </div>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">岩性</span>
            <span class="gis-geology-popup-value">{{ geologyPick.lithologyCode || '—' }}</span>
          </div>
          <template v-if="geologyPickBorehole">
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">层顶 / 层底埋深</span>
              <span class="gis-geology-popup-value font-mono-code">
                {{ formatGeologyNumber(geologyPickBorehole.topDepth, 2, 'm') }} / {{ formatGeologyNumber(geologyPickBorehole.bottomDepth, 2, 'm') }}
              </span>
            </div>
            <div class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">层厚</span>
              <span class="gis-geology-popup-value font-mono-code">{{ formatGeologyNumber(geologyPickBorehole.thickness, 2, 'm') }}</span>
            </div>
            <div v-if="geologyPickBorehole.geologicAge || geologyPickBorehole.genesis" class="gis-geology-popup-row">
              <span class="gis-geology-popup-label">地质年代 / 成因</span>
              <span class="gis-geology-popup-value">
                {{ geologyPickBorehole.geologicAge || '—' }} / {{ geologyPickBorehole.genesis || '—' }}
              </span>
            </div>
          </template>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">层顶 / 层底高程</span>
            <span class="gis-geology-popup-value font-mono-code">
              {{ formatGeologyNumber(geologyPick.topElevation, 1, 'm') }} / {{ formatGeologyNumber(geologyPick.bottomElevation, 1, 'm') }}
            </span>
          </div>
          <div v-if="geologyPickStratum" class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">平均厚度 / 钻孔数</span>
            <span class="gis-geology-popup-value font-mono-code">
              {{ formatGeologyNumber(geologyPickStratum.thickness, 1, 'm') }} / {{ geologyPickStratum.holeCount ?? '—' }}
            </span>
          </div>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">填充 / 颜色</span>
            <span class="gis-geology-popup-value">
              <span class="gis-geology-swatch inline-block align-middle" :style="{ background: geologyPick.color }" />
              {{ GEOLOGY_FILL_MODE_LABELS[geologyPick.fillMode] }}
              <span class="font-mono-code">{{ geologyPick.color }}</span>
              <span v-if="geologyPick.degraded" class="gis-geology-warn">（已改用纯色）</span>
            </span>
          </div>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">不透明度 / 粗糙度</span>
            <span class="gis-geology-popup-value font-mono-code">
              {{ Math.round(geologyPick.opacity * 100) }}% / {{ geologyPick.roughness.toFixed(2) }}
            </span>
          </div>
          <div class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">配色规则</span>
            <span class="gis-geology-popup-value">
              {{ geologyPick.rule ? geologyRuleLabel(geologyPick.rule) : '默认配色' }}
            </span>
          </div>
          <div v-if="geologyPick.degraded" class="gis-geology-popup-row">
            <span class="gis-geology-popup-label">改用纯色原因</span>
            <span class="gis-geology-popup-value gis-geology-warn">{{ geologyPick.degradedReason || '贴图不可用，已改用纯色' }}</span>
          </div>
          <div v-if="geologyPick.description" class="gis-geology-pick-desc mt-1.5 text-[11px] leading-relaxed">
            {{ geologyPick.description }}
          </div>
        </div>

        <div v-if="geologyPickBorehole" class="gis-geology-borehole-strata mt-2">
          <div class="gis-geology-section-head">
            <span>全部分层（{{ geologyPickBorehole.strata.length }}）</span>
            <span class="gis-geology-muted font-mono-code text-[10px]">埋深 m</span>
          </div>
          <div
            v-for="(layer, layerIndex) in geologyPickBorehole.strata"
            :key="`${layer.layerSeq}:${layerIndex}`"
            class="gis-geology-borehole-stratum"
            :class="{ 'is-picked': layer.layerSeq === geologyPickBorehole.layerSeq && layer.stratumCode === geologyPickBorehole.stratumCode }"
            :data-geology-borehole-stratum="layer.stratumCode"
          >
            <span class="gis-geology-swatch shrink-0" :style="{ background: resolveBoreholeStratumDisplay(layer, layerIndex).color }" />
            <span class="truncate">{{ layer.stratumName }}</span>
            <span class="gis-geology-code shrink-0 font-mono-code">{{ layer.stratumCode }}</span>
            <span class="ml-auto shrink-0 font-mono-code">
              {{ layer.topDepth.toFixed(2) }}–{{ layer.bottomDepth.toFixed(2) }}
            </span>
          </div>
        </div>

        <div class="gis-geology-muted mt-1.5 text-[10px] leading-relaxed">
          左键点击其他地质体切换点查；点击空白处关闭。
        </div>
      </div>
    </div>

    <!-- 色标图例（DOM 悬浮；与渲染共用同一 LUT 与当前值域） -->
    <div
      v-if="gravityManifest && gravityReady && !sceneFeatureOpen"
      class="gis-gravity-legend absolute z-20 rounded-lg border shadow-lg backdrop-blur"
      :class="{
        'gis-gravity-legend--with-player': gravityTimeVarying,
        'gis-gravity-legend--with-geology': showGeologyUi,
      }"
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

    <!-- 白模按高度色带图例（无重力图例占用时显示在左下角） -->
    <div
      v-if="activeWhiteModelLegend && !gravityManifest"
      class="gis-wm-legend absolute bottom-3 left-3 z-20 rounded-lg border shadow-lg backdrop-blur"
      data-white-model-legend
    >
      <div class="mb-1 flex items-center justify-between gap-3">
        <span class="truncate text-xs font-semibold">{{ activeWhiteModelLegend.layerName }}</span>
        <span class="shrink-0 font-mono-code text-[10px] opacity-80">
          {{ activeWhiteModelLegend.fieldName }}
        </span>
      </div>
      <div
        class="gis-wm-legend-bar"
        :style="{ background: activeWhiteModelLegend.gradientCss }"
      />
      <div class="mt-1 flex items-center justify-between font-mono-code text-[10px] opacity-85">
        <span>{{ activeWhiteModelLegend.minLabel }}</span>
        <span>{{ activeWhiteModelLegend.maxLabel }}</span>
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
        <span>{{ engineLoading ? '正在加载三维地球引擎…' : '正在加载三维场景数据…' }}</span>
      </div>
    </div>

    <!-- Bottom hint（有播放器或目录无适用图层时隐藏；gravity 与未勾选态文案自适应） -->
    <div
      v-if="ready && hasAnyCesiumLayers && !gravityTimeVarying"
      class="gis-scene-hint pointer-events-none absolute bottom-2 right-2 z-10 rounded border border-cyan-500/20 bg-[#0b1120]/80 px-2 py-1 font-mono-code text-[10px] text-slate-400 shadow"
    >
      {{ sceneHintText }}
    </div>

    <!-- 白模要素横向属性表（复用 GetFeatureInfo 横向属性表样式与交互，保留原行为） -->
    <div
      v-if="sceneFeatureOpen && sceneFeatureEntry"
      class="gis-feature-popup gis-scene-feature-popup absolute bottom-10 left-3 z-20 overflow-hidden rounded-lg border border-cyan-500/35 bg-[#0b1120]/95 shadow-2xl backdrop-blur"
    >
      <div class="gis-feature-popup-header flex items-center justify-between gap-2 border-b border-cyan-500/20 bg-[#111d35] px-3 py-2">
        <span class="truncate font-mono-code text-sm font-semibold text-cyan-200">
          {{ isSceneFeatureWfs ? '矢量要素属性' : '三维模型属性' }} · {{ sceneFeatureEntry.layerName }}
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
                <span class="text-amber-300/90">{{ isSceneFeatureWfs ? '高亮矢量要素' : '高亮模型要素' }}</span>
              </div>
            </div>
            <div class="gis-feature-head-actions flex items-center gap-2">
              <span class="gis-hit-count shrink-0 font-mono-code text-xs text-cyan-300/90">
                共命中 {{ sceneFeatureEntry.features.length }} 条要素
              </span>
              <button
                type="button"
                class="gis-copy-btn"
                title="复制全部命中要素属性表"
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
              查看服务地址与完整数据
            </button>
            <div v-if="sceneFeatureEntry.debugOpen" class="gis-feature-debug-body mt-2">
              <div class="mb-2 flex items-center justify-between gap-2">
                <span class="font-mono-code text-[10px] text-slate-500">模型服务地址</span>
                <button type="button" class="gis-copy-btn" @click="copySceneUrl">复制地址</button>
              </div>
              <div class="gis-debug-url font-mono-code text-[10px]">
                {{ sceneFeatureEntry.requestLabel || '（当前图层无服务地址）' }}
              </div>
              <div class="mb-1 mt-3 flex items-center justify-between gap-2">
                <span class="font-mono-code text-[10px] text-slate-500">完整数据（要素属性）</span>
                <button type="button" class="gis-copy-btn" @click="copySceneRaw">复制完整数据</button>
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

.gis-gravity-legend--with-geology {
  left: 304px;
}

.gis-scene-load-errors {
  top: 52px;
  left: 50%;
  transform: translateX(-50%);
  width: min(448px, calc(100% - 24px));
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

.gis-wm-legend {
  min-width: 196px;
  max-width: 260px;
  padding: 8px 10px;
  border-color: rgba(148, 163, 184, 0.28);
  background: rgba(15, 23, 42, 0.82);
  color: #e2e8f0;
}

.gis-wm-legend-bar {
  height: 10px;
  border-radius: 5px;
  border: 1px solid rgba(148, 163, 184, 0.35);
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

/* ==========================================================================
   v1.10 地质模型：控制面板 / 地层列表 / 点查卡片
   （复用 gravity 主题变量，dark / light 自动适配；不修改既有 gravity 样式）
   ========================================================================== */
.gis-geology-panel {
  width: 280px;
  left: 12px;
  top: 48px;
  max-height: calc(100% - 64px);
  background: var(--gg-panel-bg);
  border-color: var(--gg-panel-border);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

/* 桌面端重力图例已右移避让（left: 304px），地质面板可保留完整高度 */
.gis-geology-panel--with-legend {
  max-height: calc(100% - 64px);
}

@media (max-width: 1220px) {
  .gis-geology-panel--with-player {
    max-height: calc(100% - 148px);
  }
}

.gis-geology-panel-head {
  border-bottom: 1px solid var(--gg-border-soft);
}

.gis-geology-kicker {
  color: var(--gg-accent);
}

.gis-geology-name {
  color: var(--gg-text-strong);
}

.gis-geology-state {
  background: var(--gg-accent-soft);
  color: var(--gg-accent);
}

.gis-geology-state.is-ready {
  background: rgba(52, 211, 153, 0.16);
  color: #6ee7b7;
}

.gis-geology-state.is-error {
  background: var(--gg-error-bg);
  color: var(--gg-error-text);
}

html.light .gis-geology-state.is-ready {
  background: rgba(16, 185, 129, 0.12);
  color: #047857;
}

.gis-geology-loading {
  margin: 8px 12px 0;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--gg-accent-soft);
  color: var(--gg-accent);
  font-size: 11px;
  line-height: 1.4;
}

.gis-geology-error {
  margin: 8px 12px 0;
  padding: 8px;
  border-radius: 6px;
  border: 1px solid var(--gg-error-border);
  background: var(--gg-error-bg);
  color: var(--gg-error-text);
  font-size: 11px;
}

.gis-geology-retry {
  padding: 3px 10px;
  border-radius: 5px;
  border: 1px solid var(--gg-error-border);
  background: rgba(248, 113, 113, 0.16);
  color: inherit;
  font-size: 11px;
  line-height: 1.4;
  cursor: pointer;
}

.gis-geology-retry:hover {
  background: rgba(248, 113, 113, 0.28);
}

.gis-geology-summary {
  padding-bottom: 9px;
  border-bottom: 1px dashed var(--gg-border-soft);
}

.gis-geology-title {
  color: var(--gg-text-strong);
}

.gis-geology-unit {
  color: var(--gg-accent);
}

.gis-geology-sub,
.gis-geology-muted {
  color: var(--gg-muted);
}

.gis-geology-meta {
  color: var(--gg-text);
}

.gis-geology-meta b {
  color: var(--gg-text-strong);
  font-weight: 600;
}

.gis-geology-warn {
  color: var(--gg-warn);
}

.gis-geology-error-text {
  color: var(--gg-error-text);
}

.gis-geology-degrade {
  color: var(--gg-warn);
  overflow-wrap: anywhere;
}

.gis-geology-stratum.is-degraded {
  border-color: rgba(251, 191, 36, 0.45);
}

.gis-geology-warnings {
  margin-top: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid rgba(251, 191, 36, 0.35);
  background: rgba(120, 53, 15, 0.18);
}

html.light .gis-geology-warnings {
  background: rgba(254, 243, 199, 0.9);
  border-color: rgba(217, 119, 6, 0.35);
}

.gis-geology-warning {
  color: var(--gg-warn);
  font-size: 10px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.gis-geology-warning + .gis-geology-warning {
  margin-top: 3px;
}

.gis-geology-section {
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px dashed var(--gg-border-soft);
}

.gis-geology-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--gg-text);
  font-size: 11px;
  font-weight: 600;
}

/* 配色模式切换按钮 */
.gis-geology-mode-btn {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 5px 8px;
  border-radius: 6px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  color: var(--gg-text);
  font-size: 11px;
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease;
}

.gis-geology-mode-btn:hover {
  border-color: var(--gg-accent);
  color: var(--gg-text-strong);
}

.gis-geology-mode-btn.is-solid {
  border-color: var(--gg-accent);
  box-shadow: inset 0 0 0 1px var(--gg-accent-soft);
}

.gis-geology-mode-track {
  position: relative;
  display: inline-block;
  width: 28px;
  height: 15px;
  flex: none;
  border-radius: 999px;
  background: var(--gg-accent-soft);
  border: 1px solid var(--gg-border-soft);
  transition: background 0.15s ease;
}

.gis-geology-mode-dot {
  position: absolute;
  top: 1px;
  left: 1px;
  width: 11px;
  height: 11px;
  border-radius: 50%;
  background: var(--gg-accent);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  transition: transform 0.15s ease;
}

.gis-geology-mode-btn.is-solid .gis-geology-mode-dot {
  transform: translateX(13px);
  background: var(--gg-warn);
}

.gis-geology-mode-current {
  flex: none;
  color: var(--gg-text-strong);
  font-weight: 600;
}

.gis-geology-mode-hint {
  margin-left: auto;
  color: var(--gg-muted);
  font-size: 10px;
  white-space: nowrap;
}

/* 滑块 */
.gis-geology-range {
  height: 18px;
  accent-color: var(--gg-accent);
  cursor: pointer;
  background: transparent;
}

/* 开关（钻孔柱） */
.gis-geology-toggle {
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

.gis-geology-toggle:hover,
.gis-geology-toggle.is-on {
  border-color: var(--gg-accent);
  color: var(--gg-text-strong);
}

.gis-geology-switch-track {
  position: relative;
  display: inline-block;
  width: 26px;
  height: 14px;
  border-radius: 999px;
  background: var(--gg-border-soft);
  transition: background 0.15s ease;
}

.gis-geology-toggle.is-on .gis-geology-switch-track {
  background: var(--gg-accent);
}

.gis-geology-switch-dot {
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

.gis-geology-toggle.is-on .gis-geology-switch-dot {
  transform: translateX(12px);
}

/* 地层列表 */
.gis-geology-stratum {
  margin-top: 7px;
  padding: 6px 7px;
  border-radius: 6px;
  border: 1px solid var(--gg-border-soft);
  background: var(--gg-control-bg);
  transition: opacity 0.15s ease, border-color 0.15s ease;
}

.gis-geology-stratum.is-hidden {
  opacity: 0.55;
}

.gis-geology-stratum.is-error {
  border-color: var(--gg-error-border);
}

.gis-geology-check {
  width: 13px;
  height: 13px;
  accent-color: var(--gg-accent);
  cursor: pointer;
}

.gis-geology-swatch {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  border: 1px solid var(--gg-border-soft);
}

.gis-geology-code {
  color: var(--gg-accent);
}

.gis-geology-stratum-meta {
  color: var(--gg-muted);
}

.gis-geology-peel-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
}

.gis-geology-peel-btn,
.gis-geology-solo-btn {
  border: 1px solid var(--gg-border-soft);
  border-radius: 5px;
  background: transparent;
  color: var(--gg-text);
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
  transition: border-color 0.14s ease, color 0.14s ease, background 0.14s ease;
}

.gis-geology-peel-btn {
  height: 24px;
  padding: 0 4px;
  white-space: nowrap;
}

.gis-geology-solo-btn {
  height: 20px;
  padding: 0 5px;
  color: var(--gg-muted);
  font-size: 9.5px;
  white-space: nowrap;
}

.gis-geology-peel-btn:hover:not(:disabled),
.gis-geology-solo-btn:hover,
.gis-geology-solo-btn.is-active {
  border-color: var(--gg-accent);
  color: var(--gg-accent);
}

.gis-geology-peel-btn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.gis-geology-hint {
  margin-top: 9px;
  padding-top: 7px;
  border-top: 1px dashed var(--gg-border-soft);
  color: var(--gg-muted);
  font-size: 10px;
  line-height: 1.55;
}

/* 点查卡片：默认在右侧（位于工具按钮下方，避开 MapToolDock 与左侧地质面板）；重力面板可见时居中于两面板之间 */
.gis-geology-pick {
  top: 90px;
  right: 12px;
  width: 284px;
  max-width: calc(100% - 24px);
  max-height: calc(100% - 108px);
  border-color: var(--gg-panel-border);
  background: var(--gg-panel-bg);
  color: var(--gg-text);
  box-shadow: var(--gg-shadow);
}

.gis-geology-pick--with-gravity {
  left: 300px;
  right: 292px;
  width: auto;
  max-width: none;
}

.gis-geology-pick-head {
  border-bottom: 1px solid var(--gg-border-soft);
}

.gis-geology-pick-body {
  max-height: min(64vh, 520px);
  overflow-y: auto;
  overscroll-behavior: contain;
}

.gis-geology-pick-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
  border: 1px solid var(--gg-border-soft);
}

.gis-geology-pick-title {
  color: var(--gg-text-strong);
  line-height: 1.2;
}

.gis-geology-pick-sub {
  color: var(--gg-muted);
}

.gis-geology-close {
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

.gis-geology-close:hover {
  color: var(--gg-accent);
}

.gis-geology-popup-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 1.5px 0;
  font-size: 11px;
  line-height: 1.45;
}

.gis-geology-popup-label {
  flex: none;
  color: var(--gg-muted);
}

.gis-geology-popup-value {
  min-width: 0;
  color: var(--gg-text);
  text-align: right;
  overflow-wrap: anywhere;
}

.gis-geology-pick-desc {
  padding: 5px 7px;
  border-radius: 5px;
  border: 1px dashed var(--gg-border-soft);
  color: var(--gg-text);
}

.gis-geology-borehole-strata {
  padding-top: 7px;
  border-top: 1px dashed var(--gg-border-soft);
}

.gis-geology-borehole-stratum {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  padding: 3px 5px;
  border-radius: 5px;
  border: 1px solid transparent;
  font-size: 10px;
  line-height: 1.4;
  color: var(--gg-text);
}

.gis-geology-borehole-stratum.is-picked {
  border-color: var(--gg-accent);
  background: var(--gg-accent-soft);
}

/* 重力点查卡片在左侧地质面板存在时右移，避免遮挡 */
.gis-gravity-pick--with-geology {
  left: 300px;
}

@media (max-width: 900px) {
  .gis-geology-pick--with-gravity {
    left: 8px;
    right: 8px;
    width: auto;
    max-width: none;
  }
  .gis-gravity-pick--with-geology {
    left: 8px;
  }
}

/* 窄容器：地质面板改底部抽屉，重力面板收紧高度，二者上下错开 */
@media (max-width: 640px) {
  .gis-geology-panel {
    left: 8px;
    right: 8px;
    top: auto;
    bottom: 8px;
    width: auto;
    max-width: none;
    max-height: 46%;
  }
  .gis-geology-panel--with-legend {
    max-height: 46%;
  }
  .gis-gravity-panel--with-geology {
    max-height: 42%;
  }
  .gis-gravity-legend--with-geology {
    display: none;
  }
  .gis-geology-pick,
  .gis-geology-pick--with-gravity {
    left: 8px;
    right: 8px;
    top: 52px;
    width: auto;
    max-width: none;
    max-height: 62%;
  }
  .gis-geology-pick-body {
    max-height: 52vh;
  }
  .gis-gravity-pick--with-geology {
    left: 8px;
    top: 52px;
  }
}

@media (max-height: 640px) {
  .gis-geology-section {
    margin-top: 7px;
    padding-top: 7px;
  }
  .gis-geology-panel {
    max-height: calc(100% - 60px);
  }
  .gis-geology-panel--with-legend {
    max-height: calc(100% - 168px);
  }
}
</style>
