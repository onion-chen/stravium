<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import OlMap from 'ol/Map.js'
import View from 'ol/View.js'
import TileLayer from 'ol/layer/Tile.js'
import VectorLayer from 'ol/layer/Vector.js'
import VectorTileLayer from 'ol/layer/VectorTile.js'
import XYZ from 'ol/source/XYZ.js'
import OSM from 'ol/source/OSM.js'
import ImageWMS from 'ol/source/ImageWMS.js'
import VectorSource from 'ol/source/Vector.js'
import VectorTileSource from 'ol/source/VectorTile.js'
import GeoJSON from 'ol/format/GeoJSON.js'
import MVT from 'ol/format/MVT.js'
import Feature from 'ol/Feature.js'
import Polygon from 'ol/geom/Polygon.js'
import { defaults as defaultControls, ScaleLine, Zoom } from 'ol/control.js'
import { Circle as CircleStyle, Fill, Stroke, Style } from 'ol/style.js'
import { fromLonLat, get as getProjection, toLonLat, transformExtent } from 'ol/proj.js'
import 'ol/ol.css'
import { NAlert, NButton, NIcon, NRadioButton, NRadioGroup, NSpin } from 'naive-ui'
import { CloseOutline, LocateOutline, WarningOutline } from '@vicons/ionicons5'
import type { AssetCategory, BboxTuple, ServiceType } from '@/types/domain'
import type { AreaUnit, DistanceUnit, MapToolId, MapToolResultItem } from '@/types/mapTools'
import MapToolDock from '@/components/mapTools/MapToolDock.vue'
import { OlMeasureEngine, type OlMeasureToolId } from '@/utils/mapTools/olMeasureEngine'
import { useTheme } from '@/composables/useTheme'
import { hasModifierKey, isEditableTarget } from '@/utils/shortcuts'
import { message } from '@/utils/discrete'
import { buildTileUrl, buildWmsEndpointBase, copyText } from '@/utils/format'
import { hasGisStylePayload, resolveGisStyleConfig, type ResolvedGisStyleConfig } from '@/utils/gisStyle'
import { buildOpenLayersStyleFunction } from '@/utils/gisStyleOpenLayers'
import { formatServiceVersionLabel, normalizeServiceVersion } from '@/utils/gisMeta'
import { getLayerAuthHeaders, getLayerAuthToken, layerFetch } from '@/utils/layerAuth'
import {
  EMPTY_FEATURE_MESSAGE,
  WFS_PREVIEW_COUNT,
  WFS_QUERY_COUNT,
  buildFeatureInfoWindow,
  buildWfsFeatureRequest,
  clampLatitude,
  formatOgcHttpError,
  formatFeatureInfoGridTsv,
  isEmptyFeatureCollection,
  parseFeatureInfoTable,
  collectFeatureInfoColumns,
  wrapLongitude,
} from '@/utils/ogcRequests'
import type { FeatureInfoFeatureView, FeatureInfoPropertyRow } from '@/utils/ogcRequests'

export interface WorkbenchLayerItem {
  id: number | string
  slug: string
  name: string
  serviceType: ServiceType
  serviceVersion?: string | null
  category?: AssetCategory | null
  serviceUrl?: string | null
  styleVersion: number
  /** 图层样式 JSON（地质模型渲染读取 schemeId/displayMode/overrides；公开视图可选） */
  styleJson?: string | null
  /** 服务类型兼容引擎（控制面下发，优先于本地矩阵） */
  supportedEngines?: import('@/types/domain').PreviewEngine[]
  visible?: boolean
  opacity?: number
  minZoom?: number
  maxZoom?: number
  wmsUrl?: string | null
  wfsUrl?: string | null
  bbox?: BboxTuple | null
}

type BasemapMode = 'blank' | 'custom' | 'osm'
type OverlayKind = 'wms' | 'bbox' | 'wfs' | 'mvt'

/**
 * 同一图层可能同时产出 bbox 轮廓与业务叠加层（如 WFS）。
 * 每个图层占 10 个 zIndex 档位，层内偏移都小于 10，保证 `layers` 中靠后的图层的任意叠加层
 * 都压在前一个图层之上；层内顺序固定为 bbox < wms < mvt < wfs。
 */
const OVERLAY_Z_OFFSET: Record<OverlayKind, number> = {
  bbox: 0,
  wms: 2,
  mvt: 3,
  wfs: 4,
}

function overlayZIndex(layerIndex: number, kind: OverlayKind): number {
  return (layerIndex + 1) * 10 + OVERLAY_Z_OFFSET[kind]
}

interface OverlayEntry {
  kind: OverlayKind
  key: string
  name: string
  keySignature: string
  layer: TileLayer | VectorLayer | VectorTileLayer
  /** MVT / WFS 的 styleJson 签名：变化时就地替换样式函数，不重建数据源 */
  styleSignature?: string
}

interface FeatureInfoEntry {
  key: string
  layerName: string
  protocolLabel: string
  requestLabel: string
  /** 原始响应文本（调试折叠区展示/复制；空响应为空串） */
  rawContent: string
  /** 错误/空态/非结构化文本回退的展示内容 */
  content: string
  features: FeatureInfoFeatureView[]
  /** 合并全部命中要素后的属性表头列（按首次出现顺序） */
  columns: string[]
  debugOpen: boolean
  isError: boolean
  isEmpty: boolean
}

const BBOX_COLORS_DARK: Record<ServiceType, string> = {
  wms_wmts: '#22d3ee',
  wfs: '#38bdf8',
  mvt: '#a78bfa',
  terrain: '#10b981',
  '3dtiles': '#f59e0b',
  three_model: '#818cf8',
  gravity_field: '#fb7185',
  geology_model: '#fb923c',
}

const BBOX_COLORS_LIGHT: Record<ServiceType, string> = {
  wms_wmts: '#0891b2',
  wfs: '#0284c7',
  mvt: '#7c3aed',
  terrain: '#059669',
  '3dtiles': '#d97706',
  three_model: '#4f46e5',
  gravity_field: '#be123c',
  geology_model: '#c2410c',
}

const WORLD_BBOX: BboxTuple = [-180, -90, 180, 90]
// EPSG:3857 纵向可表示的最大纬度；bbox 含 ±90°（全球图层）时必须夹紧后再转投影，否则轮廓会落到画布之外
const MERCATOR_MAX_LAT = 85.0511287798066
const WORLD_EXTENT_3857 = getProjection('EPSG:3857')?.getExtent() ?? [
  -20037508.342789244, -20037508.342789244, 20037508.342789244, 20037508.342789244,
]

const props = withDefaults(
  defineProps<{
    layers?: WorkbenchLayerItem[]
    focusBbox?: BboxTuple | null
    /** 仅用于首次自动取景的显式范围（如图层预览页计算的可见图层联合 bbox）；不影响手动定位 / 适配 */
    initialBbox?: BboxTuple | null
    enableFeatureInfo?: boolean
    height?: string
  }>(),
  {
    layers: () => [],
    focusBbox: null,
    initialBbox: null,
    enableFeatureInfo: false,
    height: '100%',
  },
)

const customBasemapUrl = (import.meta.env.VITE_BASEMAP_TILE_URL || '').trim()
const { isLight } = useTheme()

/**
 * 仅同步显式可见的图层（`visible !== false`；缺省按旧行为视为可见，兼容 LayerEditor 等调用方）。
 * 不可见图层在源头被过滤：不创建 XYZ / MVT / WFS / bbox 源与图层，因此不会发起任何瓦片或 OGC 请求。
 */
const visibleLayers = computed<WorkbenchLayerItem[]>(() =>
  (props.layers || []).filter((layer) => Boolean(layer) && layer.visible !== false),
)

const mapContainer = ref<HTMLDivElement | null>(null)
const mapReady = ref(false)
const basemapMode = ref<BasemapMode>('blank')
const cursorCoord = ref<{ lng: number; lat: number } | null>(null)
const initialFitApplied = ref(false)
const viewState = ref<{ lng: number; lat: number; zoom: number } | null>(null)
const tileErrorCount = ref(0)
const tileWarningVisible = ref(false)
const failedLayerNames = ref<string[]>([])

const featureInfoOpen = ref(false)
const featureInfoLoading = ref(false)
const featureInfoTitle = ref<string>('要素属性查询')
const featureInfoEntries = ref<FeatureInfoEntry[]>([])
const hideEmptyColumns = ref(false)
const hasEmptyColumns = computed(() =>
  featureInfoEntries.value.some(
    (entry) => entry.features.length > 0 && entry.columns.some((column) => isColumnAllEmpty(entry, column)),
  ),
)
const activeFeatureEntries = computed(() =>
  featureInfoEntries.value.filter(
    (entry) => entry.isError || entry.features.length > 0 || !entry.isEmpty,
  ),
)
const emptyLayerNames = computed(() =>
  activeFeatureEntries.value.length > 0
    ? featureInfoEntries.value
        .filter((entry) => entry.isEmpty && !entry.isError)
        .map((entry) => entry.layerName)
    : [],
)
let featureQuerySeq = 0

let map: OlMap | null = null
let gridSource: XYZ | null = null
let gridLayer: TileLayer | null = null
let osmLayer: TileLayer | null = null
let customLayer: TileLayer | null = null
let mapResizeObserver: ResizeObserver | null = null
let olMeasureEngine: OlMeasureEngine | null = null
const activeMapTool = ref<MapToolId | null>(null)
const mapToolHint = ref('')
const mapToolResults = ref<MapToolResultItem[]>([])
const mapDistanceUnit = ref<DistanceUnit>('auto')
const mapAreaUnit = ref<AreaUnit>('auto')
let pendingFocusFit = false
const activeLayerState = new Map<string, OverlayEntry>()
const wmsQuerySources = new Map<string, { signature: string; source: ImageWMS }>()
const probedTileErrors = new Set<string>()

/** 网格底图随主题切换配色：深色为暗蓝网格，白色主题为浅蓝制图网格 */
const gridCanvasDataUrl = computed(() => {
  const bg = isLight.value ? '#eaf1f8' : '#09111f'
  const major = isLight.value ? '#c7d5e4' : '#162844'
  const minor = isLight.value ? '#dbe6f1' : '#112036'
  const dot = isLight.value ? '#0891b2' : '#22d3ee'
  return (
    'data:image/svg+xml;utf8,' +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">' +
        `<rect width="256" height="256" fill="${bg}"/>` +
        `<path d="M 256 0 L 0 0 0 256" fill="none" stroke="${major}" stroke-width="1"/>` +
        `<path d="M 128 0 L 128 256 M 0 128 L 256 128" fill="none" stroke="${minor}" stroke-width="1" stroke-dasharray="4,4"/>` +
        `<circle cx="0" cy="0" r="1.5" fill="${dot}" fill-opacity="0.35"/>` +
        '</svg>',
    )
  )
})

function bboxColorOf(serviceType: ServiceType): string {
  const palette = isLight.value ? BBOX_COLORS_LIGHT : BBOX_COLORS_DARK
  return palette[serviceType] || (isLight.value ? '#64748b' : '#94a3b8')
}

function clampBboxToWorld(bbox: BboxTuple): BboxTuple {
  const minLng = Math.max(-180, Math.min(180, Math.min(bbox[0], bbox[2])))
  const maxLng = Math.max(-180, Math.min(180, Math.max(bbox[0], bbox[2])))
  const minLat = Math.max(-90, Math.min(90, Math.min(bbox[1], bbox[3])))
  const maxLat = Math.max(-90, Math.min(90, Math.max(bbox[1], bbox[3])))
  return [minLng, minLat, maxLng, maxLat]
}

function ensureNonZeroBbox(bbox: BboxTuple, minSpan = 0.01): BboxTuple {
  let [west, south, east, north] = clampBboxToWorld(bbox)
  if (east - west < minSpan) {
    west = Math.max(-180, west - minSpan / 2)
    east = Math.min(180, east + minSpan / 2)
  }
  if (north - south < minSpan) {
    south = Math.max(-90, south - minSpan / 2)
    north = Math.min(90, north + minSpan / 2)
  }
  return [west, south, east, north]
}

/** 校验并规范化 bbox：忽略非有限值，经度夹紧到 ±180、纬度夹紧到 ±90，并纠正经纬顺序 */
function normalizeBbox(bbox?: BboxTuple | null): BboxTuple | null {
  if (!bbox || !Array.isArray(bbox) || bbox.length !== 4) return null
  const nums = bbox.map((value) => Number(value))
  if (!nums.every((value) => Number.isFinite(value))) return null
  return clampBboxToWorld([nums[0], nums[1], nums[2], nums[3]])
}

/** 合并多个 bbox 为联合范围；无有效输入或结果非有限时返回 null */
function unionBboxes(bboxes: Array<BboxTuple | null | undefined>): BboxTuple | null {
  let minLng = Infinity
  let minLat = Infinity
  let maxLng = -Infinity
  let maxLat = -Infinity
  let count = 0
  for (const raw of bboxes) {
    const bbox = normalizeBbox(raw)
    if (!bbox) continue
    count += 1
    minLng = Math.min(minLng, bbox[0])
    minLat = Math.min(minLat, bbox[1])
    maxLng = Math.max(maxLng, bbox[2])
    maxLat = Math.max(maxLat, bbox[3])
  }
  if (!count || ![minLng, minLat, maxLng, maxLat].every((value) => Number.isFinite(value))) {
    return null
  }
  return clampBboxToWorld([minLng, minLat, maxLng, maxLat])
}

/**
 * 首屏自动取景的图层范围：当前可见图层中全部有效 bbox 的联合范围；
 * 若可见图层均无有效 bbox，则回退为第一个可见且带有效 bbox 的图层。
 * 不可见图层不参与取景（默认全部未勾选时保持世界视图，不自动定位到未加载图层）。
 */
function resolveInitialLayerBbox(): BboxTuple | null {
  const layers = visibleLayers.value
  const visibleBboxes: BboxTuple[] = []
  let firstValid: BboxTuple | null = null
  for (const layer of layers) {
    const bbox = normalizeBbox(layer.bbox)
    if (!bbox) continue
    if (!firstValid) firstValid = bbox
    if (layer.visible !== false) visibleBboxes.push(bbox)
  }
  if (visibleBboxes.length) return unionBboxes(visibleBboxes)
  return firstValid
}

/** 地图容器当前是否有可绘制尺寸（图层预览切换到非 OpenLayers 引擎时为 v-show 隐藏，尺寸为 0） */
function hasMapLayout(): boolean {
  const element = mapContainer.value
  if (!map || !element) return false
  return element.clientWidth > 1 && element.clientHeight > 1
}

/** 仅在容器尺寸与 OL 记录不一致时调用 updateSize，避免 ResizeObserver 中无谓地反复重排 */
function syncMapSize(): boolean {
  if (!map || !hasMapLayout()) return false
  const element = mapContainer.value
  if (!element) return false
  const size = map.getSize()
  if (!size || size[0] !== element.clientWidth || size[1] !== element.clientHeight) {
    map.updateSize()
  }
  return true
}

function updateViewState() {
  if (!map) {
    viewState.value = null
    return
  }
  const view = map.getView()
  const center = view.getCenter()
  const zoom = view.getZoom()
  if (!center || typeof zoom !== 'number' || !Number.isFinite(zoom)) return
  const [lng, lat] = toLonLat(center)
  viewState.value = {
    lng: Number(lng.toFixed(4)),
    lat: Number(lat.toFixed(4)),
    zoom: Number(zoom.toFixed(2)),
  }
}

function bboxFeature(bbox: BboxTuple, serviceType: ServiceType): Feature<Polygon> {
  const [minLng, minLat, maxLng, maxLat] = bbox
  const south = Math.max(-MERCATOR_MAX_LAT, Math.min(MERCATOR_MAX_LAT, minLat))
  const north = Math.max(-MERCATOR_MAX_LAT, Math.min(MERCATOR_MAX_LAT, maxLat))
  const coordinates = [
    [
      fromLonLat([minLng, south]),
      fromLonLat([maxLng, south]),
      fromLonLat([maxLng, north]),
      fromLonLat([minLng, north]),
      fromLonLat([minLng, south]),
    ],
  ]
  const feature = new Feature({ geometry: new Polygon(coordinates) })
  feature.set('serviceType', serviceType)
  return feature
}

function bboxStyleFor(serviceType: ServiceType) {
  return () =>
    new Style({
      stroke: new Stroke({
        color: bboxColorOf(serviceType),
        width: 2,
        lineDash: [7, 5],
      }),
    })
}

function wfsPreviewStyle() {
  return () =>
    new Style({
      stroke: new Stroke({
        color: bboxColorOf('wfs'),
        width: 1.8,
      }),
      fill: new Fill({
        color: isLight.value ? 'rgba(2, 132, 199, 0.12)' : 'rgba(56, 189, 248, 0.16)',
      }),
      image: new CircleStyle({
        radius: 4,
        fill: new Fill({ color: bboxColorOf('wfs') }),
        stroke: new Stroke({ color: isLight.value ? '#ffffff' : '#0b1120', width: 1 }),
      }),
    })
}

function parseWorkbenchStyle(styleJson: string | null | undefined): ResolvedGisStyleConfig | null {
  if (!styleJson) return null
  try {
    const raw: unknown = typeof styleJson === 'string' ? JSON.parse(styleJson) : styleJson
    if (!hasGisStylePayload(raw)) return null
    return resolveGisStyleConfig(raw)
  } catch {
    return null
  }
}

function currentMapZoom(): number | null {
  const zoom = map?.getView().getZoom()
  return typeof zoom === 'number' && Number.isFinite(zoom) ? zoom : null
}

/** MVT 矢量瓦片样式：优先读取图层 styleJson，缺失时回退服务类型主题色。 */
function mvtStyleFor(item: WorkbenchLayerItem) {
  return buildOpenLayersStyleFunction(parseWorkbenchStyle(item.styleJson), {
    fallback: () => {
      const color = bboxColorOf('mvt')
      return new Style({
        fill: new Fill({ color: `${color}33` }),
        stroke: new Stroke({ color, width: 1.2 }),
      })
    },
    getZoom: currentMapZoom,
  })
}

/** WFS 要素样式：优先读取图层 styleJson，缺失时回退服务类型主题色。 */
function wfsStyleFor(item: WorkbenchLayerItem) {
  return buildOpenLayersStyleFunction(parseWorkbenchStyle(item.styleJson), {
    fallback: wfsPreviewStyle(),
    getZoom: currentMapZoom,
  })
}

function applyBasemapVisibility() {
  gridLayer?.setVisible(basemapMode.value === 'blank')
  osmLayer?.setVisible(basemapMode.value === 'osm')
  customLayer?.setVisible(basemapMode.value === 'custom')
}

function markTileFailed(name: string) {
  tileErrorCount.value += 1
  tileWarningVisible.value = true
  if (!failedLayerNames.value.includes(name)) {
    failedLayerNames.value.push(name)
  }
}

/**
 * OpenLayers 的瓦片异常事件不直接携带 HTTP 状态码，这里对失败瓦片 URL 做一次轻量探测：
 * 404/204/416 视为空白瓦片/无数据，按普通空结果处理，不弹告警；5xx 或网络故障才提示。
 */
function handleTileLoadError(name: string, tile: unknown) {
  // ImageTile 出错时会把 image.src 替换为空白 data URL，因此读取自定义 loader 记录的原始瓦片 URL
  const recordedSrc = (tile as { __gisTileSrc?: string }).__gisTileSrc || ''
  const image = (tile as { getImage?: () => HTMLImageElement | null | undefined }).getImage?.()
  const imageSrc = image?.src && !image.src.startsWith('data:') ? image.src : ''
  const src = recordedSrc || imageSrc
  if (!src) {
    markTileFailed(name)
    return
  }
  if (probedTileErrors.has(src)) return
  probedTileErrors.add(src)
  void layerFetch(src, { cache: 'no-store' })
    .then((response) => {
      if (response.status === 404 || response.status === 204 || response.status === 416) return
      markTileFailed(name)
    })
    .catch(() => markTileFailed(name))
}

function removeOverlay(key: string) {
  const entry = activeLayerState.get(key)
  if (!entry) return
  activeLayerState.delete(key)
  map?.removeLayer(entry.layer)
  if (entry.kind === 'wms' || entry.kind === 'mvt') {
    failedLayerNames.value = failedLayerNames.value.filter((n) => n !== entry.name)
    if (failedLayerNames.value.length === 0) tileWarningVisible.value = false
  }
}

/** 为 WMS 点查构建 OpenLayers 原生 ImageWMS 源：VERSION 随图层协议版本，投影 EPSG:4326。 */
function getWmsQuerySource(target: WorkbenchLayerItem, version: string): ImageWMS {
  const cacheKey = String(target.id)
  const endpointBase = buildWmsEndpointBase(
    target.wmsUrl || (target.serviceUrl?.includes('/ogc/wms') ? target.serviceUrl : undefined),
  )
  const signature = `${endpointBase}|${target.slug}|${version}`
  const cached = wmsQuerySources.get(cacheKey)
  if (cached && cached.signature === signature) return cached.source
  cached?.source.dispose()
  const source = new ImageWMS({
    url: endpointBase,
    projection: 'EPSG:4326',
    params: {
      LAYERS: target.slug,
      QUERY_LAYERS: target.slug,
      VERSION: version,
    },
  })
  wmsQuerySources.set(cacheKey, { signature, source })
  return source
}

function createWmsOverlay(key: string, item: WorkbenchLayerItem, specSignature: string, zIndex: number) {
  if (!map) return
  const visible = item.visible !== false
  const opacity = typeof item.opacity === 'number' ? Math.max(0, Math.min(1, item.opacity)) : 0.9
  const minzoom = typeof item.minZoom === 'number' ? Math.max(0, item.minZoom) : 0
  const maxzoom = typeof item.maxZoom === 'number' ? Math.min(24, item.maxZoom) : 22
  const tileUrl = buildTileUrl(item.slug, item.styleVersion, item.serviceUrl)
  const source = new XYZ({
    url: tileUrl,
    tileSize: 256,
    minZoom: minzoom,
    maxZoom: maxzoom,
    wrapX: false,
    transition: 0,
  })
  source.setTileLoadFunction((tile, src) => {
    // OpenLayers 10 的 Tile 类型未公开 getImage，但 XYZ 图像瓦片在运行时仍提供该方法
    const image = (tile as unknown as { getImage?: () => HTMLImageElement | null }).getImage?.()
    if (!image) return
    ;(tile as unknown as { __gisTileSrc?: string }).__gisTileSrc = src
    // 无登录态时保持原生图片加载；有登录态时用 fetch 带上 Bearer 拉取私有瓦片二进制，
    // 再转成 blob URL 交给图片元素，避免私有瓦片被网关以 401 拦截。
    if (!getLayerAuthToken()) {
      image.src = src
      return
    }
    let objectUrl: string | null = null
    const revoke = () => {
      if (!objectUrl) return
      URL.revokeObjectURL(objectUrl)
      objectUrl = null
    }
    image.addEventListener('load', revoke, { once: true })
    image.addEventListener('error', revoke, { once: true })
    void layerFetch(src)
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        const blob = await response.blob()
        objectUrl = URL.createObjectURL(blob)
        image.src = objectUrl
      })
      .catch(() => {
        // 拉取失败回退到原始地址，让图片元素产生 error 事件，沿用既有的瓦片失败探测与告警
        revoke()
        image.src = src
      })
  })
  source.on('tileloaderror', (event) => {
    handleTileLoadError(item.name, event.tile)
  })
  const layer = new TileLayer({
    source,
    visible,
    opacity,
    minZoom: minzoom,
    maxZoom: maxzoom,
    zIndex,
  })
  map.addLayer(layer)
  activeLayerState.set(key, {
    kind: 'wms',
    key,
    name: item.name,
    keySignature: specSignature,
    layer,
  })
}

function createBboxOverlay(
  key: string,
  item: WorkbenchLayerItem,
  specSignature: string,
  zIndex: number,
) {
  if (!map || !item.bbox) return
  const visible = item.visible !== false
  const opacity = typeof item.opacity === 'number' ? Math.max(0, Math.min(1, item.opacity)) : 0.9
  const source = new VectorSource({
    features: [bboxFeature(item.bbox, item.serviceType)],
    wrapX: false,
  })
  const layer = new VectorLayer({
    source,
    visible,
    opacity,
    style: bboxStyleFor(item.serviceType),
    zIndex,
  })
  map.addLayer(layer)
  activeLayerState.set(key, {
    kind: 'bbox',
    key,
    name: item.name,
    keySignature: specSignature,
    layer,
  })
}

/** MVT 瓦片 URL：优先使用图层 serviceUrl（兼容不同基地址），否则回退同源 /mvt 模板。 */
function mvtTileUrlOf(item: WorkbenchLayerItem): string {
  const version = Number.isFinite(item.styleVersion) ? item.styleVersion : 1
  if (item.serviceUrl && item.serviceUrl.trim()) {
    const built = buildTileUrl(item.slug, item.styleVersion, item.serviceUrl)
    if (built.includes('{z}') && built.includes('{x}') && built.includes('{y}')) return built
  }
  return `/mvt/${encodeURIComponent(item.slug)}/{z}/{x}/{y}.pbf?v=${version}`
}

/**
 * MVT 矢量瓦片叠加层（v1.5）：通过 OpenLayers VectorTileSource + MVT 格式解析
 * /mvt/{slug}/{z}/{x}/{y}.pbf；样式取服务类型主题色，随深/浅色主题就地刷新。
 */
function createMvtOverlay(key: string, item: WorkbenchLayerItem, specSignature: string, zIndex: number) {
  if (!map) return
  const visible = item.visible !== false
  const opacity = typeof item.opacity === 'number' ? Math.max(0, Math.min(1, item.opacity)) : 0.9
  const minzoom = typeof item.minZoom === 'number' ? Math.max(0, item.minZoom) : 0
  const maxzoom = typeof item.maxZoom === 'number' ? Math.min(24, item.maxZoom) : 22
  const format = new MVT()
  const source = new VectorTileSource({
    format,
    url: mvtTileUrlOf(item),
    minZoom: minzoom,
    maxZoom: maxzoom,
    wrapX: false,
  })
  // MVT 瓦片同样可能来自私有图层：重写加载函数，用 fetch 携带 Bearer 拉取二进制，
  // 再按瓦片自身的范围/投影用 MVT 格式解析成要素；失败时标记瓦片错误以触发 tileloaderror。
  source.setTileLoadFunction((tile, url) => {
    const vectorTile = tile as unknown as {
      extent?: number[] | null
      projection?: import('ol/proj/Projection.js').default | null
      setFeatures?: (features: ReturnType<MVT['readFeatures']>) => void
      onError?: () => void
    }
    // VectorTileSource 会在 load() 前把 extent / projection 写到源瓦片上，先同步取出来，
    // 避免异步 fetch 返回后瓦片引用状态变化。
    const extent = vectorTile.extent ?? undefined
    const projection = vectorTile.projection ?? undefined
    void (async () => {
      try {
        const response = await layerFetch(url, {
          headers: getLayerAuthHeaders({
            Accept: 'application/vnd.mapbox-vector-tile, application/octet-stream',
          }),
        })
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        const buffer = await response.arrayBuffer()
        const features = format.readFeatures(buffer, {
          extent,
          featureProjection: projection,
        })
        if (!vectorTile.setFeatures) throw new Error('当前瓦片不支持写入要素')
        vectorTile.setFeatures(features)
      } catch {
        vectorTile.onError?.()
      }
    })()
  })
  source.on('tileloaderror', () => {
    markTileFailed(item.name)
  })
  const layer = new VectorTileLayer({
    source,
    visible,
    opacity,
    zIndex,
    declutter: true,
    style: mvtStyleFor(item),
  })
  map.addLayer(layer)
  activeLayerState.set(key, {
    kind: 'mvt',
    key,
    name: item.name,
    keySignature: specSignature,
    styleSignature: item.styleJson || '',
    layer,
  })
}

function createWfsPreviewOverlay(
  key: string,
  item: WorkbenchLayerItem,
  previewUrl: string,
  specSignature: string,
  zIndex: number,
) {
  if (!map) return
  const visible = item.visible !== false
  const opacity = typeof item.opacity === 'number' ? Math.max(0, Math.min(1, item.opacity)) : 0.9
  const format = new GeoJSON({
    dataProjection: 'EPSG:4326',
    featureProjection: 'EPSG:3857',
  })
  const source = new VectorSource({
    format,
    loader: async (_extent, _resolution, _projection, success) => {
      try {
        const response = await layerFetch(previewUrl, {
          headers: getLayerAuthHeaders({ Accept: 'application/geo+json, application/json' }),
        })
        if (!response.ok) {
          success?.([])
          return []
        }
        const text = await response.text()
        if (!text.trim()) {
          success?.([])
          return []
        }
        const features = format.readFeatures(JSON.parse(text))
        success?.(features)
        return features
      } catch {
        // WFS 预览失败保持静默（仍可看到 bbox 轮廓或点击点查），不弹非必要告警
        success?.([])
        return []
      }
    },
  })
  const layer = new VectorLayer({
    source,
    visible,
    opacity,
    declutter: true,
    style: wfsStyleFor(item),
    zIndex,
  })
  map.addLayer(layer)
  activeLayerState.set(key, {
    kind: 'wfs',
    key,
    name: item.name,
    keySignature: specSignature,
    styleSignature: item.styleJson || '',
    layer,
  })
}

function syncOverlayLayers() {
  if (!map || !mapReady.value) return
  // 防御性过滤：只有可见图层才进入同步，不可见图层不会创建任何 layer/source（也不会触发请求）
  const desired = visibleLayers.value

  interface Spec {
    key: string
    kind: OverlayKind
    item: WorkbenchLayerItem
    signature: string
    styleSignature?: string
    zIndex: number
    previewUrl?: string
  }
  const specs: Spec[] = []
  for (let layerIndex = 0; layerIndex < desired.length; layerIndex += 1) {
    const item = desired[layerIndex]
    if (!item) continue
    const idKey = String(item.id)
    if (item.serviceType === 'wms_wmts') {
      const minzoom = typeof item.minZoom === 'number' ? Math.max(0, item.minZoom) : 0
      const maxzoom = typeof item.maxZoom === 'number' ? Math.min(24, item.maxZoom) : 22
      const tileUrl = buildTileUrl(item.slug, item.styleVersion, item.serviceUrl)
      specs.push({
        key: `wms:${idKey}`,
        kind: 'wms',
        item,
        signature: `${tileUrl}|${minzoom}|${maxzoom}`,
        zIndex: overlayZIndex(layerIndex, 'wms'),
      })
      continue
    }
    if (item.serviceType === 'mvt') {
      const minzoom = typeof item.minZoom === 'number' ? Math.max(0, item.minZoom) : 0
      const maxzoom = typeof item.maxZoom === 'number' ? Math.min(24, item.maxZoom) : 22
      const mvtUrl = mvtTileUrlOf(item)
      specs.push({
        key: `mvt:${idKey}`,
        kind: 'mvt',
        item,
        signature: `${mvtUrl}|${minzoom}|${maxzoom}`,
        styleSignature: item.styleJson || '',
        zIndex: overlayZIndex(layerIndex, 'mvt'),
      })
      continue
    }
    if (item.bbox) {
      specs.push({
        key: `bbox:${idKey}`,
        kind: 'bbox',
        item,
        signature: `${item.serviceType}:${item.bbox.join(',')}`,
        zIndex: overlayZIndex(layerIndex, 'bbox'),
      })
    }
    if (item.serviceType === 'wfs') {
      const preview = buildWfsFeatureRequest(
        item,
        ensureNonZeroBbox(item.bbox ?? WORLD_BBOX),
        WFS_PREVIEW_COUNT,
      )
      specs.push({
        key: `wfs:${idKey}`,
        kind: 'wfs',
        item,
        signature: preview.url,
        styleSignature: item.styleJson || '',
        previewUrl: preview.url,
        zIndex: overlayZIndex(layerIndex, 'wfs'),
      })
    }
  }

  const desiredKeys = new Set(specs.map((s) => s.key))
  for (const key of Array.from(activeLayerState.keys())) {
    if (!desiredKeys.has(key)) removeOverlay(key)
  }

  for (const spec of specs) {
    const { key, kind, item, signature } = spec
    const visible = item.visible !== false
    const opacity = typeof item.opacity === 'number' ? Math.max(0, Math.min(1, item.opacity)) : 0.9
    const existing = activeLayerState.get(key)
    if (existing && (existing.kind !== kind || existing.keySignature !== signature)) {
      removeOverlay(key)
    }
    if (!activeLayerState.has(key)) {
      if (kind === 'wms') createWmsOverlay(key, item, signature, spec.zIndex)
      else if (kind === 'mvt') createMvtOverlay(key, item, signature, spec.zIndex)
      else if (kind === 'bbox') createBboxOverlay(key, item, signature, spec.zIndex)
      else createWfsPreviewOverlay(key, item, spec.previewUrl || '', signature, spec.zIndex)
      continue
    }
    const entry = activeLayerState.get(key)
    if (!entry) continue
    entry.layer.setVisible(visible)
    // 每次同步都按 `layers` 当前顺序刷新 zIndex：拖拽排序后无需重建 source 即可即时调整叠加顺序
    entry.layer.setZIndex(spec.zIndex)
    // 透明度对 WMS / MVT / WFS / bbox 全部生效，且只更新图层属性、不重建 source
    entry.layer.setOpacity(opacity)
    // styleJson 变化时就地替换矢量样式函数，不重新拉取瓦片或要素
    if (
      (kind === 'mvt' || kind === 'wfs') &&
      (entry.styleSignature ?? '') !== (spec.styleSignature ?? '')
    ) {
      const styledLayer = entry.layer as VectorLayer | VectorTileLayer
      styledLayer.setStyle(kind === 'mvt' ? mvtStyleFor(item) : wfsStyleFor(item))
      entry.styleSignature = spec.styleSignature ?? ''
    }
    if (kind === 'wms') {
      const minzoom = typeof item.minZoom === 'number' ? Math.max(0, item.minZoom) : 0
      const maxzoom = typeof item.maxZoom === 'number' ? Math.min(24, item.maxZoom) : 22
      entry.layer.setMinZoom(minzoom)
      entry.layer.setMaxZoom(maxzoom)
    }
  }

  // 叠加图层首次到达时自动适配首屏范围（只执行一次，后续显隐/透明度调整不再重置视野）。
  // 延后到 nextTick，待本次目录/三引擎栏渲染完成、地图容器尺寸稳定后再计算；容器不可见时由 refreshViewport 补做。
  if (!initialFitApplied.value) {
    void nextTick(() => {
      refreshViewport()
    })
  }
}

/** 覆盖全球范围（或几乎覆盖全球）的图层：按世界范围适配视口，而不是按局部 bbox 放大 */
function isGlobalBbox(bbox: BboxTuple): boolean {
  const spanLng = Math.abs(bbox[2] - bbox[0])
  const spanLat = Math.abs(bbox[3] - bbox[1])
  return spanLng >= 350 || spanLat >= 170
}

/** 将整幅 EPSG:3857 世界范围适配到当前视口（四周保留 16px 内边距） */
function fitGlobalExtent(duration = 450) {
  if (!map || !syncMapSize()) return
  const view = map.getView()
  const worldExtent = view.getProjection().getExtent() ?? WORLD_EXTENT_3857
  view.fit(worldExtent, { padding: [16, 16, 16, 16], duration })
}

function fitToBbox(bbox?: BboxTuple | null) {
  if (!map) return
  const normalized = normalizeBbox(bbox)
  if (!normalized) return
  // 容器隐藏时不做无效适配（浏览器不可见尺寸下的 resolve 计算会失真）
  if (!syncMapSize()) return
  const [minLng, minLat, maxLng, maxLat] = normalized
  const view = map.getView()
  if (minLng === maxLng && minLat === maxLat) {
    view.animate({ center: fromLonLat([minLng, minLat]), zoom: 12, duration: 400 })
    return
  }
  if (isGlobalBbox(normalized)) {
    fitGlobalExtent(450)
    return
  }
  const south = Math.max(-MERCATOR_MAX_LAT, Math.min(MERCATOR_MAX_LAT, minLat))
  const north = Math.max(-MERCATOR_MAX_LAT, Math.min(MERCATOR_MAX_LAT, maxLat))
  const extent = transformExtent([minLng, south, maxLng, north], 'EPSG:4326', 'EPSG:3857')
  view.fit(extent, { padding: [48, 48, 48, 48], duration: 450, maxZoom: 16 })
}

/** 首次自动取景目标：显式定位（focusBbox）> 调用方首屏范围（initialBbox）> 可见图层联合 bbox / 第一个有效 bbox */
function resolveInitialFitTarget(): BboxTuple | null {
  const focus = normalizeBbox(props.focusBbox)
  if (focus) return focus
  const explicitInitial = normalizeBbox(props.initialBbox)
  if (explicitInitial) return explicitInitial
  return resolveInitialLayerBbox()
}

/**
 * 首次自动取景（整个 MapWorkbench 生命周期仅执行一次）：
 * - 容器不可见 / 尚无图层且无显式范围时保持待适配，不消耗首次机会；
 * - 有图层但全部没有有效 bbox 时，按世界范围适配并结束首次适配；
 * - 之后图层显隐、透明度变化不会再次触发取景；手动定位 / 适配按钮照常生效。
 */
function ensureInitialFit(): boolean {
  if (!map || initialFitApplied.value || !syncMapSize()) return false
  const target = resolveInitialFitTarget()
  const hasLayers = visibleLayers.value.length > 0
  if (!target && !hasLayers) return false
  initialFitApplied.value = true
  if (target) fitToBbox(target)
  else fitGlobalExtent(450)
  updateViewState()
  return true
}

/**
 * 容器尺寸 / 可见性变化后的视口同步（ResizeObserver 与调用方 nextTick 后均可调用）：
 * - 先同步 OL 画布尺寸；
 * - 补做隐藏期间挂起的定位取景（手动定位优先）；
 * - 补做尚未执行的首次自动取景（例如图层预览默认落在 Cesium / Three.js，随后切回 OpenLayers）。
 */
function refreshViewport() {
  if (!syncMapSize()) return
  if (pendingFocusFit) {
    pendingFocusFit = false
    const focus = normalizeBbox(props.focusBbox)
    if (focus) {
      initialFitApplied.value = true
      fitToBbox(focus)
      return
    }
  }
  if (!initialFitApplied.value) {
    ensureInitialFit()
  }
}

function fitAllLayers() {
  if (!map || !syncMapSize()) return
  const visibleBboxes = visibleLayers.value.map((layer) => normalizeBbox(layer.bbox))
  const union = unionBboxes(visibleBboxes)
  if (union) {
    fitToBbox(union)
    return
  }
  const focus = normalizeBbox(props.focusBbox)
  if (focus) {
    fitToBbox(focus)
    return
  }
  fitGlobalExtent()
}

/** 可点查的可见图层：矢量 WMS 与 WFS；栅格数据 WMS、地形、3D Tiles 不参与要素查询 */
function queryableLayerTargets(): WorkbenchLayerItem[] {
  return visibleLayers.value.filter((layer) => {
    if (layer.serviceType === 'wms_wmts' || layer.serviceType === 'wfs') {
      // 未携带 category 的调用方保持旧行为视为可查；显式 imagery 的 WMS 不可点查
      return !layer.category || layer.category === 'vector'
    }
    return false
  })
}

/**
 * 点击点查：
 * - 先将点击坐标转换为 EPSG:4326 并环绕归一化到 [-180,180]、纬度夹紧 [-90,90]；
 * - 以归一化点击点为中心构造 ±0.01° 小查询窗口（101×101，中心像素 50/50），不再传整屏 BBOX；
 * - WMS 使用 OpenLayers 原生 ImageWMS.getFeatureInfoUrl（VERSION 由图层 serviceVersion 构造），
 *   自动处理 CRS/SRS、1.3.0 纬度在前 / 1.1.1 经度在前 BBOX 与 I/J、X/Y 中心像素；
 * - WFS 仍按 2.0.0 TYPENAMES/COUNT/STARTINDEX、1.1.0 TYPENAME/MAXFEATURES 查询同一小窗口。
 */
async function queryFeatureInfo(coordinate: number[]) {
  if (!map || !props.enableFeatureInfo) return
  const targets = queryableLayerTargets()
  if (!targets.length) return

  const [rawLng, rawLat] = toLonLat(coordinate)
  const wrappedLng = wrapLongitude(rawLng)
  const wrappedLat = clampLatitude(rawLat)
  const queryWindow = buildFeatureInfoWindow(wrappedLng, wrappedLat)
  const coordText = `${wrappedLng.toFixed(5)}, ${wrappedLat.toFixed(5)}`

  const requests = targets
    .map((target) => {
      if (target.serviceType === 'wms_wmts') {
        const version = normalizeServiceVersion('wms_wmts', target.serviceVersion)
        const wmsSource = getWmsQuerySource(target, version)
        const url = wmsSource.getFeatureInfoUrl(
          queryWindow.center,
          queryWindow.resolution,
          'EPSG:4326',
          {
            QUERY_LAYERS: target.slug,
            INFO_FORMAT: 'application/json',
          },
        )
        if (!url) return null
        return {
          target,
          built: {
            url,
            protocolLabel: formatServiceVersionLabel('wms_wmts', version),
            requestLabel: url,
          },
        }
      }
      const built = buildWfsFeatureRequest(target, queryWindow.extent, WFS_QUERY_COUNT)
      return { target, built }
    })
    .filter((r): r is NonNullable<typeof r> => r !== null)

  if (!requests.length) return

  featureInfoTitle.value =
    requests.length === 1
      ? `${requests[0].target.name} · ${requests[0].built.protocolLabel}（${coordText}）`
      : `${requests.length} 个图层要素查询（${coordText}）`
  featureInfoOpen.value = true
  featureInfoLoading.value = true
  featureInfoEntries.value = []
  hideEmptyColumns.value = false
  const seq = ++featureQuerySeq

  const results = await Promise.all(
    requests.map(async ({ target, built }) => {
      const base = {
        key: String(target.id),
        layerName: target.name,
        protocolLabel: built.protocolLabel,
        requestLabel: built.requestLabel,
      }
      const emptyShape = {
        rawContent: '',
        content: EMPTY_FEATURE_MESSAGE,
        features: [] as FeatureInfoFeatureView[],
        columns: [] as string[],
        debugOpen: false,
        isError: false,
        isEmpty: true,
      }
      try {
        const res = await layerFetch(built.url)
        const text = await res.text()
        if (!res.ok) {
          return {
            ...base,
            rawContent: text,
            content: formatOgcHttpError(res.status, text, res.headers.get('x-trace-id')),
            features: [] as FeatureInfoFeatureView[],
            columns: [] as string[],
            debugOpen: false,
            isError: true,
            isEmpty: false,
          }
        }
        const trimmed = text.trim()
        if (!trimmed) {
          return { ...base, ...emptyShape }
        }
        try {
          const parsed: unknown = JSON.parse(trimmed)
          if (isEmptyFeatureCollection(parsed)) {
            return { ...base, ...emptyShape, rawContent: trimmed }
          }
          // 结构化属性表：GeoJSON FeatureCollection / Feature / 数组 / 属性对象
          if (parsed !== null && typeof parsed === 'object') {
            const table = parseFeatureInfoTable(parsed)
            if (!table.features.length) {
              return { ...base, ...emptyShape, rawContent: trimmed }
            }
            const pretty = JSON.stringify(parsed, null, 2)
            return {
              ...base,
              rawContent: pretty,
              content: pretty,
              features: table.features,
              columns: collectFeatureInfoColumns(table.features),
              debugOpen: false,
              isError: false,
              isEmpty: false,
            }
          }
          // JSON 基本类型（非对象/数组）保留文本回退
          return {
            ...base,
            rawContent: trimmed,
            content: trimmed,
            features: [] as FeatureInfoFeatureView[],
            columns: [] as string[],
            debugOpen: false,
            isError: false,
            isEmpty: false,
          }
        } catch {
          return {
            ...base,
            rawContent: trimmed,
            content: trimmed,
            features: [] as FeatureInfoFeatureView[],
            columns: [] as string[],
            debugOpen: false,
            isError: false,
            isEmpty: false,
          }
        }
      } catch (err) {
        return {
          ...base,
          rawContent: '',
          content: `无法连接要素查询服务（${
            err instanceof Error && err.message ? err.message : '网络异常'
          }）。请稍后重试，或检查数据服务是否可用。`,
          features: [] as FeatureInfoFeatureView[],
          columns: [] as string[],
          debugOpen: false,
          isError: true,
          isEmpty: false,
        }
      }
    }),
  )

  if (seq !== featureQuerySeq) return
  featureInfoEntries.value = results
  featureInfoLoading.value = false
  if (results.length > 0 && results.every((entry) => entry.isEmpty && !entry.isError)) {
    featureInfoOpen.value = false
    message.info('当前位置未查到要素')
  }
}

/** 横向标准属性表：取要素在指定字段列的值；该要素缺少此字段时返回空值占位单元格。 */
function featureCell(feature: FeatureInfoFeatureView, column: string): FeatureInfoPropertyRow {
  const property = feature.properties.find((item) => item.key === column)
  if (property) return property
  return { key: column, value: undefined, displayText: '—', copyText: '', isEmpty: true }
}

/** 某字段列是否在全部命中要素中均为空（用于「隐藏空值列」可选过滤）。 */
function isColumnAllEmpty(entry: FeatureInfoEntry, column: string): boolean {
  return entry.features.length > 0 && entry.features.every((feature) => featureCell(feature, column).isEmpty)
}

function visibleColumns(entry: FeatureInfoEntry): string[] {
  if (!hideEmptyColumns.value) return entry.columns
  return entry.columns.filter((column) => !isColumnAllEmpty(entry, column))
}

function copyPropertyValue(property: FeatureInfoPropertyRow, feature: FeatureInfoFeatureView) {
  const owner = feature.featureId ? `要素 ${feature.featureId}` : `要素 #${feature.index + 1}`
  void copyText(
    property.copyText,
    property.isEmpty ? `属性「${property.key}」（${owner}）为空，已复制空值` : `已复制属性值「${property.key}」（${owner}）`,
  )
}

function copyFeatureId(feature: FeatureInfoFeatureView | null) {
  if (!feature?.featureId) return
  void copyText(feature.featureId, '已复制要素 ID')
}

function copyFeatureTable(entry: FeatureInfoEntry) {
  if (!entry.features.length) return
  const columns = visibleColumns(entry)
  void copyText(
    formatFeatureInfoGridTsv(entry.features, columns),
    `已复制属性表（${entry.features.length} 行 × ${columns.length} 列）`,
  )
}

function copyRequestUrl(entry: FeatureInfoEntry) {
  void copyText(entry.requestLabel, '已复制请求 URL')
}

function copyRawResponse(entry: FeatureInfoEntry) {
  void copyText(entry.rawContent || entry.content, entry.isError ? '已复制原始错误响应' : '已复制原始 JSON')
}

function createMapInstance() {
  if (!mapContainer.value) return

  gridSource = new XYZ({
    url: gridCanvasDataUrl.value,
    tileSize: 256,
    wrapX: false,
    transition: 0,
  })
  gridLayer = new TileLayer({
    source: gridSource,
    visible: basemapMode.value === 'blank',
    zIndex: 0,
  })
  osmLayer = new TileLayer({
    source: new OSM({ wrapX: false }),
    visible: basemapMode.value === 'osm',
    zIndex: 1,
  })
  const baseLayers: Array<TileLayer> = [gridLayer, osmLayer]
  if (customBasemapUrl) {
    customLayer = new TileLayer({
    source: new XYZ({ url: customBasemapUrl, tileSize: 256, wrapX: false, transition: 0 }),
      visible: basemapMode.value === 'custom',
      zIndex: 2,
    })
    baseLayers.push(customLayer)
  }

  map = new OlMap({
    target: mapContainer.value,
    layers: baseLayers,
    view: new View({
      projection: 'EPSG:3857',
      // 默认落在世界全貌（无图层 / 全球图层时）；区域图层到达后仍自动 fit 到图层 bbox
      center: fromLonLat([0, 0]),
      zoom: 1.5,
      minZoom: 0,
      maxZoom: 22,
      extent: WORLD_EXTENT_3857,
      showFullExtent: true,
      multiWorld: false,
      constrainOnlyCenter: false,
      constrainResolution: false,
    }),
    controls: defaultControls({ attribution: false, rotate: false, zoom: false }).extend([
      new Zoom(),
      new ScaleLine({ units: 'metric' }),
    ]),
  })
  mapReady.value = true

  map.on('pointermove', (evt) => {
    const [lng, lat] = toLonLat(evt.coordinate)
    // 多世界平铺时指针坐标可能超出 ±180：统一环绕归一化并夹紧纬度
    cursorCoord.value = { lng: wrapLongitude(lng), lat: clampLatitude(lat) }
  })

  map.on('click', (evt) => {
    if (props.enableFeatureInfo && !activeMapTool.value) {
      void queryFeatureInfo(evt.coordinate)
    }
  })

  olMeasureEngine = new OlMeasureEngine(map, {
    onResultAdd: (item) => {
      mapToolResults.value = [item, ...mapToolResults.value]
    },
    onResultUpdate: (id, patch) => {
      const idx = mapToolResults.value.findIndex((r) => r.id === id)
      if (idx >= 0) {
        mapToolResults.value = mapToolResults.value.map((r, i) =>
          i === idx ? { ...r, ...patch } : r,
        )
      }
    },
    onHintChange: (hint) => {
      mapToolHint.value = hint
    },
    onToolChange: (tool) => {
      activeMapTool.value = tool
    },
  })
  olMeasureEngine.setUnits(mapDistanceUnit.value, mapAreaUnit.value)

  map.on('moveend', updateViewState)
  updateViewState()

  // 容器尺寸 / 可见性变化（三引擎栏出现、从 Cesium/Three.js 切回、侧栏折叠等）时同步画布并补做待处理取景
  if (typeof ResizeObserver !== 'undefined' && mapContainer.value) {
    mapResizeObserver = new ResizeObserver(() => {
      refreshViewport()
    })
    mapResizeObserver.observe(mapContainer.value)
  }

  syncOverlayLayers()
  void nextTick(() => {
    // 隐藏（display:none）时不做无效适配，待容器可见后由 ResizeObserver / refreshViewport 补做
    if (!syncMapSize()) return
    if (!initialFitApplied.value && !ensureInitialFit()) {
      fitGlobalExtent(0)
    }
  })
}

function destroyMap() {
  activeLayerState.clear()
  mapReady.value = false
  initialFitApplied.value = false
  pendingFocusFit = false
  viewState.value = null
  if (mapResizeObserver) {
    try {
      mapResizeObserver.disconnect()
    } catch {
      // ignore
    }
    mapResizeObserver = null
  }
  tileErrorCount.value = 0
  tileWarningVisible.value = false
  failedLayerNames.value = []
  probedTileErrors.clear()
  featureInfoOpen.value = false
  featureInfoLoading.value = false
  featureInfoEntries.value = []
  featureQuerySeq += 1
  cursorCoord.value = null
  for (const cached of wmsQuerySources.values()) cached.source.dispose()
  wmsQuerySources.clear()
  olMeasureEngine?.destroy()
  olMeasureEngine = null
  activeMapTool.value = null
  mapToolHint.value = ''
  mapToolResults.value = []
  if (map) {
    map.setTarget(undefined)
    map = null
  }
  gridSource = null
  gridLayer = null
  osmLayer = null
  customLayer = null
}

/** 主题切换时就地刷新网格底图配色、bbox/WFS 轮廓样式，保留当前视野与全部叠加图层 */
function refreshThemeVisuals() {
  if (gridSource) {
    gridSource.setUrl(gridCanvasDataUrl.value)
    gridSource.refresh()
  }
  for (const entry of activeLayerState.values()) {
    if (entry.kind === 'bbox' || entry.kind === 'wfs' || entry.kind === 'mvt') {
      entry.layer.changed()
    }
  }
  map?.render()
}

function handleWorkbenchKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (featureInfoOpen.value) featureInfoOpen.value = false
    return
  }
  if (isEditableTarget(event.target) || hasModifierKey(event)) return
  if (event.key === 'r' || event.key === 'R') {
    fitAllLayers()
  }
}

onMounted(() => {
  createMapInstance()
  window.addEventListener('keydown', handleWorkbenchKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleWorkbenchKeydown)
  destroyMap()
})

watch(isLight, refreshThemeVisuals)

watch([mapDistanceUnit, mapAreaUnit], ([du, au]) => {
  olMeasureEngine?.setUnits(du, au)
})

function handleSelectMapTool(tool: MapToolId) {
  if (tool === 'distance' || tool === 'area' || tool === 'coord') {
    olMeasureEngine?.activate(tool as OlMeasureToolId)
  }
}

function handleCancelMapTool() {
  olMeasureEngine?.deactivate()
}

function handleToggleMapToolVisible(id: string, visible: boolean) {
  olMeasureEngine?.toggleResultVisible(id, visible)
  mapToolResults.value = mapToolResults.value.map((r) => (r.id === id ? { ...r, visible } : r))
}

function handleRemoveMapToolResult(id: string) {
  olMeasureEngine?.removeResult(id)
  mapToolResults.value = mapToolResults.value.filter((r) => r.id !== id)
}

function handleClearMapToolResults() {
  olMeasureEngine?.clearAll()
  mapToolResults.value = []
}

function handleCopyMapToolResult(item: MapToolResultItem) {
  void copyText(item.copyText, `已复制${item.title}`)
}

watch(basemapMode, applyBasemapVisibility)

watch(
  () => props.layers,
  () => {
    syncOverlayLayers()
  },
  { deep: true },
)

watch(
  () => props.focusBbox,
  (bbox) => {
    if (!mapReady.value) return
    const target = normalizeBbox(bbox)
    if (!target) return
    if (!syncMapSize()) {
      // 地图当前隐藏（图层预览处于 Cesium / Three.js 引擎）：挂起定位，切回 OpenLayers 后补做
      pendingFocusFit = true
      return
    }
    pendingFocusFit = false
    // 手动定位优先于尚未执行的首次自动取景
    initialFitApplied.value = true
    fitToBbox(target)
  },
)

defineExpose({
  fitToBbox,
  fitAllLayers,
  ensureInitialFit,
  refreshViewport,
  resetTileWarning: () => {
    tileErrorCount.value = 0
    tileWarningVisible.value = false
    failedLayerNames.value = []
    probedTileErrors.clear()
  },
})
</script>

<template>
  <div
    class="relative w-full overflow-hidden rounded-lg border border-cyan-500/25 bg-[#09111f] shadow-[0_12px_36px_-16px_rgba(0,0,0,0.8)]"
    :style="{ height, backgroundColor: isLight ? '#f3f7fb' : '#09111f' }"
    :data-map-initial-fit="initialFitApplied ? 'true' : 'false'"
    :data-map-center="viewState ? `${viewState.lng},${viewState.lat}` : ''"
    :data-map-zoom="viewState ? viewState.zoom : ''"
  >
    <div
      ref="mapContainer"
      class="gis-ol-map w-full h-full"
      @mouseleave="cursorCoord = null"
    />

    <!-- Top-left toolbar: basemap switch & fit bounds -->
    <div class="absolute top-3 left-3 z-10 flex items-center gap-2">
      <div class="bg-[#0b1120]/90 backdrop-blur rounded-md border border-cyan-500/25 p-0.5 shadow-lg">
        <NRadioGroup v-model:value="basemapMode" size="small">
          <NRadioButton value="blank">网格底图</NRadioButton>
          <NRadioButton v-if="customBasemapUrl" value="custom">自定义底图</NRadioButton>
          <NRadioButton value="osm">在线底图</NRadioButton>
        </NRadioGroup>
      </div>
      <NButton
        size="small"
        class="!bg-[#0b1120]/90 !border-cyan-500/25 !text-cyan-300 hover:!border-cyan-400"
        title="缩放到图层范围"
        @click="fitAllLayers"
      >
        <template #icon>
          <NIcon><LocateOutline /></NIcon>
        </template>
      </NButton>
    </div>

    <!-- 2D 量测工具箱（右上角，避开缩放按钮） -->
    <MapToolDock
      mode="2d"
      position-class="top-3 right-[52px]"
      :active-tool="activeMapTool"
      :hint="mapToolHint"
      :results="mapToolResults"
      :distance-unit="mapDistanceUnit"
      :area-unit="mapAreaUnit"
      @select-tool="handleSelectMapTool"
      @cancel-tool="handleCancelMapTool"
      @update:distance-unit="(v) => (mapDistanceUnit = v)"
      @update:area-unit="(v) => (mapAreaUnit = v)"
      @toggle-visible="handleToggleMapToolVisible"
      @focus-result="(id) => olMeasureEngine?.focusResult(id)"
      @remove-result="handleRemoveMapToolResult"
      @clear-all="handleClearMapToolResults"
      @copy-result="handleCopyMapToolResult"
    />

    <!-- Non-blocking tile service warning -->
    <div v-if="tileWarningVisible" class="absolute top-14 left-3 right-14 z-10 max-w-md">
      <NAlert type="warning" closable @close="tileWarningVisible = false">
        <template #icon>
          <NIcon><WarningOutline /></NIcon>
        </template>
        <div class="text-xs leading-relaxed">
          部分瓦片加载失败（{{ failedLayerNames.join('、') || '图层' }}）。请稍后重试，或检查数据服务是否可用。
        </div>
      </NAlert>
    </div>

    <!-- OGC feature query popup (WMS GetFeatureInfo / WFS GetFeature)：结构化属性表 -->
    <div
      v-if="featureInfoOpen"
      class="gis-feature-popup absolute bottom-10 left-3 z-20 rounded-lg border border-cyan-500/35 bg-[#0b1120]/95 backdrop-blur shadow-2xl overflow-hidden"
    >
      <div class="gis-feature-popup-header flex items-center justify-between gap-2 px-3 py-2 border-b border-cyan-500/20 bg-[#111d35]">
        <span
          class="text-sm font-semibold text-cyan-200 truncate font-mono-code"
          :title="featureInfoTitle"
        >{{ featureInfoTitle }}</span>
        <NButton text size="tiny" class="!text-slate-400 hover:!text-cyan-300 shrink-0" @click="featureInfoOpen = false">
          <template #icon>
            <NIcon><CloseOutline /></NIcon>
          </template>
        </NButton>
      </div>
      <div class="gis-feature-popup-body p-3 overflow-y-auto">
        <div v-if="featureInfoLoading" class="flex justify-center py-4">
          <NSpin size="small" />
        </div>
        <div v-else-if="featureInfoEntries.length === 0" class="text-sm text-slate-400">
          未命中可查询图层。
        </div>
        <div v-else-if="activeFeatureEntries.length === 0" class="gis-empty-message text-sm text-slate-300">
          当前位置无要素数据
        </div>
        <div v-else class="space-y-3">
          <div v-if="hasEmptyColumns && !featureInfoLoading" class="gis-feature-toolbar flex items-center justify-end">
            <label class="gis-empty-toggle">
              <input v-model="hideEmptyColumns" type="checkbox" /> 隐藏空值列
            </label>
          </div>
          <div v-for="entry in activeFeatureEntries" :key="entry.key" class="gis-feature-entry">
            <div class="gis-feature-entry-head flex flex-wrap items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs font-mono-code">
                  <span class="font-medium text-cyan-200">{{ entry.layerName }}</span>
                  <span class="text-cyan-300/90">{{ entry.protocolLabel }}</span>
                </div>
              </div>
              <div
                v-if="!entry.isError && !entry.isEmpty && entry.features.length"
                class="gis-feature-head-actions flex items-center gap-2"
              >
                <span class="gis-hit-count shrink-0 text-xs font-mono-code text-cyan-300/90">共命中 {{ entry.features.length }} 条要素</span>
                <button
                  type="button"
                  class="gis-copy-btn"
                  title="复制全部命中要素属性表"
                  @click="copyFeatureTable(entry)"
                >复制整表</button>
              </div>
            </div>

            <!-- 真实错误：保留后端 message + traceId 标红 -->
            <template v-if="entry.isError">
              <pre class="mt-1.5 mb-0 text-sm font-mono-code whitespace-pre-wrap break-words text-rose-300">{{ entry.content }}</pre>
            </template>

            <!-- 空结果：普通态灰字，不标红、不展示原始空 JSON -->
            <template v-else-if="entry.isEmpty">
              <div class="gis-empty-message mt-1.5 text-sm font-mono-code text-slate-300">{{ entry.content }}</div>
            </template>

            <!-- 横向标准属性表：表头为合并后的字段名，每条命中要素占一行 -->
            <template v-else-if="entry.features.length">
              <div class="gis-feature-table-wrap mt-2">
                <table class="gis-feature-table">
                  <thead>
                    <tr>
                      <th scope="col" class="gis-feature-table-id-col" data-column="__feature_id">要素 ID</th>
                      <th
                        v-for="column in visibleColumns(entry)"
                        :key="column"
                        scope="col"
                        :data-column="column"
                      >{{ column }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(feature, featureIndex) in entry.features"
                      :key="feature.index"
                      :data-feature-index="featureIndex"
                    >
                      <td class="gis-feature-table-id-cell" data-column="__feature_id">
                        <div class="gis-feature-id-cell">
                          <span class="gis-feature-row-index">#{{ featureIndex + 1 }}</span>
                          <span class="gis-feature-id" :title="feature.featureId ?? '未提供'">{{ feature.featureId ?? '未提供' }}</span>
                          <button
                            v-if="feature.featureId"
                            type="button"
                            class="gis-copy-btn"
                            :title="`复制要素 ID：${feature.featureId}`"
                            :aria-label="`复制要素 ID ${feature.featureId}`"
                            @click="copyFeatureId(feature)"
                          >复制</button>
                        </div>
                      </td>
                      <td
                        v-for="column in visibleColumns(entry)"
                        :key="column"
                        class="gis-feature-table-val"
                        :data-column="column"
                      >
                        <div class="gis-feature-value-cell">
                          <span
                            class="gis-feature-value-text"
                            :class="{ 'gis-empty-value': featureCell(feature, column).isEmpty }"
                          >{{ featureCell(feature, column).displayText }}</span>
                          <button
                            v-if="!featureCell(feature, column).isEmpty"
                            type="button"
                            class="gis-copy-btn gis-cell-copy-btn shrink-0"
                            :title="`复制属性值：${column}（要素 ${featureIndex + 1}）`"
                            :aria-label="`复制属性值 ${column} 要素 ${featureIndex + 1}`"
                            @click="copyPropertyValue(featureCell(feature, column), feature)"
                          >复制</button>
                        </div>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="visibleColumns(entry).length === 0" class="gis-feature-table-empty mt-1.5">
                {{ entry.columns.length ? '当前已隐藏全部空值列' : '该要素暂无属性字段' }}
              </div>
            </template>

            <!-- 非结构化文本回退（如 200 纯文本/非对象 JSON） -->
            <template v-else>
              <pre class="mt-1.5 mb-0 text-xs font-mono-code whitespace-pre-wrap break-all text-cyan-100/90">{{ entry.content }}</pre>
            </template>

            <!-- 默认折叠的调试入口：原始 JSON / 请求 URL；默认不渲染正文，不干扰主属性表 -->
            <div v-if="entry.isError || entry.features.length" class="gis-feature-debug mt-1.5">
              <button
                type="button"
                class="gis-debug-toggle"
                :aria-expanded="entry.debugOpen ? 'true' : 'false'"
                @click="entry.debugOpen = !entry.debugOpen"
              >
                <span class="gis-debug-caret">{{ entry.debugOpen ? '▾' : '▸' }}</span>
                查看调试详情
              </button>
              <div v-if="entry.debugOpen" class="gis-feature-debug-body">
                <div class="flex items-center justify-between gap-2">
                  <span class="text-[10px] font-mono-code text-slate-500">请求 URL</span>
                  <button type="button" class="gis-copy-btn" @click="copyRequestUrl(entry)">复制 URL</button>
                </div>
                <div class="gis-debug-url mt-1 text-[10px] font-mono-code">{{ entry.requestLabel }}</div>
                <div class="mt-2 flex items-center justify-between gap-2">
                  <span class="text-[10px] font-mono-code text-slate-500">{{ entry.isError ? '原始错误响应' : '原始 JSON' }}</span>
                  <button type="button" class="gis-copy-btn" @click="copyRawResponse(entry)">
                    {{ entry.isError ? '复制原始响应' : '复制原始 JSON' }}
                  </button>
                </div>
                <pre class="gis-debug-raw mt-1 mb-0 text-[10px] font-mono-code whitespace-pre-wrap break-all">{{ entry.rawContent || entry.content }}</pre>
              </div>
            </div>
          </div>
          <div
            v-if="emptyLayerNames.length"
            class="pt-2 border-t border-dashed border-cyan-500/20 text-xs text-slate-500"
          >
            未命中图层：{{ emptyLayerNames.join('、') }}
          </div>
        </div>
      </div>
    </div>

    <!-- Bottom-center WGS84 coordinate readout (clears ScaleLine & LegendCard) -->
    <div
      class="absolute bottom-2.5 left-1/2 -translate-x-1/2 z-10 max-w-[calc(100%-260px)] truncate rounded bg-[#0b1120]/90 px-2 sm:px-2.5 py-1 text-[10px] sm:text-[11px] font-mono-code text-cyan-300 shadow-lg border border-cyan-500/25"
    >
      <template v-if="cursorCoord">
        <span class="hidden sm:inline">经纬度 </span>{{ cursorCoord.lng.toFixed(5) }}, {{ cursorCoord.lat.toFixed(5) }}
      </template>
      <template v-else><span class="hidden sm:inline">经纬度 </span>--.-----, --.-----</template>
    </div>
  </div>
</template>
