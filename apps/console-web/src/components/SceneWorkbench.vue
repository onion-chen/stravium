<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NAlert, NButton, NIcon, NRadioButton, NRadioGroup, NSpin } from 'naive-ui'
import { CloseOutline, LocateOutline, WarningOutline } from '@vicons/ionicons5'
import 'cesium/Build/Cesium/Widgets/widgets.css'
import type { BboxTuple } from '@/types/domain'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import { useTheme } from '@/composables/useTheme'
import { loadCesium, type CesiumModule } from '@/utils/cesiumLoader'
import { copyText, toAbsoluteUrl } from '@/utils/format'
import { formatServiceVersionLabel } from '@/utils/gisMeta'
import { getLayerAuthHeaderRecord } from '@/utils/layerAuth'
import { formatFeatureInfoGridTsv } from '@/utils/ogcRequests'
import type { FeatureInfoFeatureView, FeatureInfoPropertyRow } from '@/utils/ogcRequests'
import {
  TILES_FEATURE_HIGHLIGHT_COLOR,
  buildSceneFeatureTable,
  isTilesFeatureLike,
  type SceneFeatureTableData,
} from '@/utils/sceneFeatures'
import {
  buildCesium3DTileStyleOptions,
  parseWhiteModelStyleJson,
} from '@/utils/whiteModelStyle'

const props = withDefaults(
  defineProps<{
    layers?: WorkbenchLayerItem[]
    focusBbox?: BboxTuple | null
    enableFeatureInfo?: boolean
    height?: string
  }>(),
  {
    layers: () => [],
    focusBbox: null,
    enableFeatureInfo: true,
    height: '100%',
  },
)

const { isLight } = useTheme()
const emit = defineEmits<{
  (e: 'ready'): void
}>()

type SceneBasemapMode = 'blank' | 'osm'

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

const SCENE_DARK = {
  background: '#050b16',
  globe: '#0b1629',
}
const SCENE_LIGHT = {
  background: '#e8f1f8',
  globe: '#dbe7ef',
}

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

const visible3dLayers = computed(() =>
  props.layers.filter(
    (layer) =>
      layer.visible !== false &&
      (layer.serviceType === 'terrain' || layer.serviceType === '3dtiles'),
  ),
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
const tilesStyleSignature = computed(() =>
  JSON.stringify(
    visible3dLayers.value
      .filter((layer) => layer.serviceType === '3dtiles')
      .map((layer) => [layer.id, layer.styleJson || '']),
  ),
)
const hasVisible3dLayers = computed(() => visible3dLayers.value.length > 0)
const statusText = computed(() => {
  const terrainPart = activeTerrainLabel.value ? `地形 ${activeTerrainLabel.value}` : '椭球地形'
  return `Cesium 3D · ${terrainPart} · 3D Tiles ${loadedTilesetCount.value}`
})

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
 * 为 Cesium 资源请求附加当前登录用户的 Bearer 令牌（地形 layer.json / 3D Tiles tileset.json 与瓦片）。
 * 有有效登录令牌时返回带 `Authorization` 头的 Resource，Cesium 派生出的子请求会继承该请求头；
 * 未登录时返回绝对地址字符串，保持原有加载路径。
 */
function authResource(url: string): import('cesium').Resource | string {
  if (!Cesium) throw new Error('Cesium 尚未加载')
  const absolute = toAbsoluteUrl(url)
  const headers = getLayerAuthHeaderRecord()
  if (!headers.Authorization) return absolute
  return new Cesium.Resource({ url: absolute, headers })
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

function findLayerForFeature(feature: import('@/utils/sceneFeatures').TilesFeatureLike): WorkbenchLayerItem | null {
  const primitive = (feature as { tileset?: unknown; primitive?: unknown }).tileset
    ?? (feature as { primitive?: unknown }).primitive
  if (primitive) {
    for (const entry of tilesetMap.values()) {
      if (entry.tileset === primitive || entry.tileset === (feature as { tileset?: unknown }).tileset) {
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
  const protocolLabel = layer
    ? formatServiceVersionLabel('3dtiles', layer.serviceVersion)
    : '3D Tiles'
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
  const picked = viewer.scene.pick(
    new Cesium!.Cartesian2(clientX - rect.left, clientY - rect.top),
  )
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
      if (!url) throw new Error('缺少地形服务地址')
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
      const parsedStyle = parseWhiteModelStyleJson(layer.styleJson)
      const styleSpec = buildCesium3DTileStyleOptions(parsedStyle)
      try {
        tileset.style = styleSpec ? new Cesium.Cesium3DTileStyle(styleSpec) : undefined
      } catch {
        tileset.style = undefined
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
    const bbox = terrainLayer?.bbox || null
    if (bbox) flyToBbox(bbox)
    else resetCamera()
  } else if (!firstLoadedTileset && terrainLayer?.bbox) {
    flyToBbox(terrainLayer.bbox)
  }
  layerLoading.value = false
}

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
  // 关闭 Cesium 默认的实体拾取/双击跟踪/鼠标移动选择处理器，仅保留相机交互与我们的白模点击拾取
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
    handlePicked(viewer.scene.pick(movement.position))
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK)

  ready.value = true
  engineLoading.value = false
  emit('ready')
  await refreshSceneLayers()
}

watch(isLight, () => {
  applySceneTheme()
})
watch(basemapMode, () => {
  applyBasemap()
})
watch(sceneSignature, () => {
  if (ready.value) void refreshSceneLayers()
})
watch(tilesStyleSignature, () => {
  if (!ready.value || !Cesium) return
  for (const layer of visible3dLayers.value) {
    if (layer.serviceType !== '3dtiles') continue
    const entry = tilesetMap.get(String(layer.id))
    if (!entry) continue
    entry.layer = layer
    const parsedStyle = parseWhiteModelStyleJson(layer.styleJson)
    const styleSpec = buildCesium3DTileStyleOptions(parsedStyle)
    try {
      entry.tileset.style = styleSpec ? new Cesium.Cesium3DTileStyle(styleSpec) : undefined
    } catch {
      entry.tileset.style = undefined
    }
  }
  viewer?.scene.requestRender()
})
watch(
  () => props.focusBbox,
  (bbox) => {
    if (bbox && ready.value) flyToBbox(bbox)
  },
)

onMounted(() => {
  void initScene()
})

onBeforeUnmount(() => {
  unmounted = true
  refreshSeq += 1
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
})

defineExpose({
  flyToBbox,
  resetCamera,
  handlePicked,
  pickFeatureAt,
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
  }),
  getViewer: () => viewer,
})
</script>

<template>
  <div
    class="gis-scene-shell relative w-full overflow-hidden rounded-lg border border-cyan-500/25 shadow-[0_12px_36px_-16px_rgba(0,0,0,0.8)]"
    :style="{ height, backgroundColor: isLight ? '#e8f1f8' : '#050b16' }"
    :data-scene-ready="ready ? 'true' : 'false'"
    :data-tileset-count="loadedTilesetCount"
    :data-terrain-layer="activeTerrainLabel"
    :data-basemap="basemapMode"
    aria-label="Cesium 三维场景"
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

    <!-- Cesium 3D status -->
    <div
      class="gis-scene-status pointer-events-none absolute right-3 top-3 z-10 rounded border border-cyan-500/20 bg-[#0b1120]/85 px-2.5 py-1 font-mono-code text-[10px] text-cyan-300/90 shadow"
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

    <!-- Empty 3D layer hint -->
    <div
      v-if="ready && !hasVisible3dLayers && !layerLoading"
      class="pointer-events-none absolute inset-x-4 top-1/2 z-10 mx-auto max-w-md -translate-y-1/2 rounded-lg border border-cyan-500/20 bg-[#0b1120]/85 px-4 py-3 text-center text-xs leading-relaxed text-slate-300 shadow-lg backdrop-blur"
    >
      当前没有显示地形或 3D Tiles 图层。请在左侧勾选后再查看三维场景。
    </div>

    <!-- Loading overlay -->
    <div
      v-if="engineLoading || layerLoading"
      class="gis-scene-loading pointer-events-none absolute inset-0 z-[15] flex items-center justify-center bg-[#050b16]/45"
    >
      <div class="flex items-center gap-2 rounded-md border border-cyan-500/25 bg-[#0b1120]/90 px-3 py-2 text-xs text-cyan-200 shadow-xl">
        <NSpin size="small" />
        <span>{{ engineLoading ? '正在加载 Cesium 三维引擎…' : '正在加载地形与 3D Tiles…' }}</span>
      </div>
    </div>

    <!-- Bottom hint -->
    <div
      v-if="ready"
      class="gis-scene-hint pointer-events-none absolute bottom-2 right-2 z-10 rounded border border-cyan-500/20 bg-[#0b1120]/80 px-2 py-1 font-mono-code text-[10px] text-slate-400 shadow"
    >
      左键点击白模要素高亮并查看横向属性表
    </div>

    <!-- 白模要素横向属性表（复用 GetFeatureInfo 横向属性表样式与交互） -->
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
</style>
