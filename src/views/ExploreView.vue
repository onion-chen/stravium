<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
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
  GlobeOutline,
  LocateOutline,
  MoonOutline,
  OptionsOutline,
  RefreshOutline,
  SearchOutline,
  SettingsOutline,
  SunnyOutline,
} from '@vicons/ionicons5'
import { listOpenLayers } from '@/api/openGis'
import MapWorkbench, { type WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { AssetCategory, BboxTuple, OpenGisLayer } from '@/types/domain'
import { useTheme } from '@/composables/useTheme'
import { copyText, parseBbox, toAbsoluteUrl } from '@/utils/format'
import { CATEGORY_LABELS, normalizeServiceVersion } from '@/utils/gisMeta'
import {
  PREVIEW_ENGINE_OPTIONS,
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
const { isLight, toggleTheme } = useTheme()

const loading = ref(false)
const loadError = ref('')
const openLayers = ref<OpenGisLayer[]>([])
const mapRef = ref<InstanceType<typeof MapWorkbench> | null>(null)
const focusBbox = ref<BboxTuple | null>(null)
/** v1.6 三引擎预览：null 表示采用按图层类型自动推荐的引擎；用户手动切换后固定为用户所选。 */
const selectedEngine = ref<PreviewEngine | null>(null)

const layerState = reactive<Record<string, { visible: boolean; opacity: number }>>({})
const expandedLayerIds = reactive<Record<string, boolean>>({})
const searchQuery = ref('')

const categoryOrder: AssetCategory[] = [
  'vector',
  'imagery',
  'terrain',
  'model_3d',
  'gravity_field',
  'geology',
]

const filteredLayers = computed(() => {
  const kw = searchQuery.value.trim().toLowerCase()
  if (!kw) return openLayers.value
  return openLayers.value.filter(
    (l) => l.name.toLowerCase().includes(kw) || l.slug.toLowerCase().includes(kw),
  )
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

const defaultExpandedGroups = computed(() => groupedLayers.value.map((g) => g.category))

const visibleCount = computed(() =>
  openLayers.value.reduce((acc, l) => acc + (layerState[String(l.id)]?.visible ? 1 : 0), 0),
)

const allVisible = computed(
  () => openLayers.value.length > 0 && visibleCount.value === openLayers.value.length,
)

function toggleAllVisible() {
  const next = !allVisible.value
  for (const l of openLayers.value) {
    const key = String(l.id)
    if (layerState[key]) {
      layerState[key].visible = next
    } else {
      layerState[key] = { visible: next, opacity: 0.9 }
    }
  }
}

function toggleLayerOptions(id: number) {
  const key = String(id)
  expandedLayerIds[key] = !expandedLayerIds[key]
}

function isLayerRenderableInEngine(
  layer: { serviceType: OpenGisLayer['serviceType'] },
  engine: PreviewEngine,
): boolean {
  if (engine === 'openlayers') {
    return (
      layer.serviceType === 'wms_wmts' ||
      layer.serviceType === 'wfs' ||
      layer.serviceType === 'mvt'
    )
  }
  if (engine === 'cesium') {
    return (
      layer.serviceType === 'terrain' ||
      layer.serviceType === '3dtiles' ||
      layer.serviceType === 'gravity_field' ||
      layer.serviceType === 'geology_model'
    )
  }
  return layer.serviceType === 'three_model' || layer.serviceType === 'geology_model'
}

function unsupportedEngineHint(layer: OpenGisLayer): string {
  if (layer.serviceType === 'geology_model') return '仅 3D 引擎'
  return `仅 ${previewEngineLabel(recommendedPreviewEngine(layer.serviceType))}`
}

function layerCardClass(layer: OpenGisLayer): string {
  const supported = isLayerRenderableInEngine(layer, activeEngine.value)
  const visible = Boolean(layerState[String(layer.id)]?.visible)
  if (isLight.value) {
    if (!supported) {
      return 'bg-slate-100/80 border-slate-200/80 opacity-60'
    }
    return visible
      ? 'bg-cyan-50/50 border-cyan-500/45'
      : 'bg-white border-slate-200 opacity-75 hover:opacity-100'
  }
  if (!supported) {
    return 'bg-[#0d1526]/60 border-slate-800/80 opacity-60'
  }
  return visible
    ? 'bg-cyan-950/30 border-cyan-400/40'
    : 'bg-[#10192c]/80 border-slate-700/60 opacity-75 hover:opacity-100'
}

function supportsOpacity(layer: OpenGisLayer): boolean {
  return layer.serviceType === 'wms_wmts' || layer.serviceType === 'mvt'
}

function resolveLayerBbox(layer: OpenGisLayer): BboxTuple | null {
  const parsed = parseBbox(layer.bbox)
  if (parsed) return parsed
  if (layer.centerLng !== null && layer.centerLat !== null) {
    return [layer.centerLng, layer.centerLat, layer.centerLng, layer.centerLat]
  }
  return null
}

const workbenchLayers = computed<WorkbenchLayerItem[]>(() =>
  openLayers.value.map((l) => {
    const key = String(l.id)
    const state = layerState[key] || { visible: true, opacity: 0.9 }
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
      visible: state.visible,
      opacity: state.opacity,
      minZoom: l.minZoom,
      maxZoom: l.maxZoom,
      bbox: parseBbox(l.bbox),
    }
  }),
)

/** Cesium 场景叠加地形、3D Tiles、重力数据与地质模型；矢量/影像仍在 OpenLayers 中查看 */
const sceneLayers = computed(() =>
  workbenchLayers.value.filter(
    (layer) =>
      layer.serviceType === 'terrain' ||
      layer.serviceType === '3dtiles' ||
      layer.serviceType === 'gravity_field' ||
      layer.serviceType === 'geology_model',
  ),
)
/** Three.js 引擎加载 three_model 单体模型与 geology_model 地质模型；其余图层可在 OpenLayers / Cesium 中查看 */
const threeLayers = computed(() =>
  workbenchLayers.value.filter(
    (layer) => layer.serviceType === 'three_model' || layer.serviceType === 'geology_model',
  ),
)
/** 同时存在地质模型与单体模型时，Three 视图优先展示地质模型场景（独立画布避免重叠） */
const hasGeologyThreeLayers = computed(() =>
  threeLayers.value.some((layer) => layer.serviceType === 'geology_model'),
)

/** 默认推荐引擎由当前公开图层的 serviceType 决定，同时允许手动切换任一引擎。 */
const recommendedEngine = computed<PreviewEngine>(() => recommendedEngineForLayers(workbenchLayers.value))
const activeEngine = computed<PreviewEngine>(() => selectedEngine.value ?? recommendedEngine.value)

/** 三引擎按钮直接展示各自当前实际可渲染的图层数（与下方 Workbench 过滤条件严格一致）。 */
const engineCounts = computed(() => ({
  openlayers: openLayers.value.filter((layer) => isLayerRenderableInEngine(layer, 'openlayers'))
    .length,
  cesium: openLayers.value.filter((layer) => isLayerRenderableInEngine(layer, 'cesium')).length,
  three: openLayers.value.filter((layer) => isLayerRenderableInEngine(layer, 'three')).length,
}))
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
 * 回退为第一个有效图层范围（bbox 或中心点）。仅作为 MapWorkbench 首次自动适配的输入，
 * 后续显隐切换、手动定位 / 适配按钮不受它影响。
 */
const initialFitBbox = computed<BboxTuple | null>(() => {
  const layers = openLayers.value
  if (!layers.length) return null
  const isVisible = (layer: OpenGisLayer) => layerState[String(layer.id)]?.visible !== false
  const visibleBboxes = layers
    .filter(isVisible)
    .map((layer) => parseBbox(layer.bbox))
    .filter((bbox): bbox is BboxTuple => bbox !== null)
    .map(normalizeBboxTuple)
  if (visibleBboxes.length) return unionBboxes(visibleBboxes)
  const fallbackOrder = [...layers.filter(isVisible), ...layers.filter((layer) => !isVisible(layer))]
  for (const layer of fallbackOrder) {
    const resolved = resolveLayerBbox(layer)
    if (resolved) return normalizeBboxTuple(resolved)
  }
  return null
})

function selectEngine(engine: PreviewEngine) {
  selectedEngine.value = engine
}

async function fetchOpenLayers() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await listOpenLayers()
    openLayers.value = Array.isArray(data) ? data : []
    for (const l of openLayers.value) {
      const key = String(l.id)
      if (!layerState[key]) {
        layerState[key] = { visible: true, opacity: 0.9 }
      }
    }
    // 等目录、显隐状态与三引擎栏渲染完成后再显式触发首屏取景，避免按旧布局 / 空图层计算
    await nextTick()
    mapRef.value?.refreshViewport()
  } catch {
    loadError.value = '暂无法获取公开图层目录，请确认 gis-console-server 服务是否正常运行。'
    openLayers.value = []
  } finally {
    loading.value = false
  }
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

onMounted(() => {
  void fetchOpenLayers()
})

</script>

<template>
  <div class="h-screen w-screen flex flex-col tech-canvas overflow-hidden">
    <!-- Top Bar -->
    <header
      class="min-h-16 px-3 sm:px-5 py-2 bg-[#0a1020]/90 backdrop-blur-md border-b border-cyan-500/20 flex items-center justify-between gap-2 sm:gap-4 shrink-0"
    >
      <div class="flex items-center gap-2.5 sm:gap-3 min-w-0 flex-1">
        <div
          class="w-9 h-9 shrink-0 rounded-lg bg-cyan-500/15 border border-cyan-400/45 text-cyan-300 flex items-center justify-center shadow-[0_0_16px_rgba(34,211,238,0.2)]"
        >
          <NIcon size="20"><GlobeOutline /></NIcon>
        </div>
        <div class="min-w-0 flex-1">
          <div class="text-sm font-semibold text-slate-100 tracking-wide truncate">
            公开图层与 3D 服务浏览
          </div>
          <div
            class="hidden md:block text-xs truncate"
            :class="isLight ? 'text-slate-500' : 'text-cyan-300/80'"
          >
            支持 OGC 图层叠加、点击属性查询与 OpenLayers / Cesium / Three.js 三引擎预览
          </div>
        </div>
      </div>

      <div class="flex items-center gap-1.5 sm:gap-2 shrink-0">
        <NButton
          size="small"
          secondary
          :title="isLight ? '切换为深色主题' : '切换为白色主题'"
          :aria-label="isLight ? '切换为深色主题' : '切换为白色主题'"
          @click="toggleTheme"
        >
          <template #icon>
            <NIcon><component :is="isLight ? MoonOutline : SunnyOutline" /></NIcon>
          </template>
          <span class="hidden sm:inline">{{ isLight ? '深色主题' : '白色主题' }}</span>
        </NButton>
        <NButton
          size="small"
          secondary
          :loading="loading"
          title="刷新目录"
          aria-label="刷新目录"
          @click="fetchOpenLayers"
        >
          <template #icon><NIcon><RefreshOutline /></NIcon></template>
          <span class="hidden sm:inline">刷新目录</span>
        </NButton>
        <NButton
          size="small"
          type="primary"
          title="进入控制台"
          aria-label="进入控制台"
          @click="router.push('/')"
        >
          <template #icon><NIcon><SettingsOutline /></NIcon></template>
          <span class="hidden sm:inline">进入控制台</span>
        </NButton>
      </div>
    </header>

    <!-- Main Split -->
    <div class="flex-1 flex flex-col md:flex-row min-h-0">
      <!-- Left Layer Tree -->
      <aside
        class="w-full md:w-[300px] lg:w-[320px] md:shrink-0 border-b md:border-b-0 md:border-r flex flex-col min-h-0 max-h-72 md:max-h-none"
        :class="
          isLight
            ? 'bg-slate-50/95 border-slate-200'
            : 'bg-[#0b1222]/95 border-cyan-500/20'
        "
      >
        <div
          class="px-3.5 py-2.5 border-b flex items-center justify-between gap-2 shrink-0"
          :class="isLight ? 'border-slate-200' : 'border-cyan-500/15'"
        >
          <div class="flex items-center gap-2 min-w-0">
            <span
              class="text-xs font-semibold tracking-wide"
              :class="isLight ? 'text-slate-700' : 'text-cyan-300'"
            >
              图层目录
            </span>
            <span
              class="px-1.5 py-0.5 rounded text-[10px] font-mono-code leading-none"
              :class="
                isLight
                  ? 'bg-slate-200/80 text-slate-600'
                  : 'bg-cyan-500/15 text-cyan-300'
              "
            >
              {{ visibleCount }}/{{ openLayers.length }}
            </span>
          </div>
          <NButton
            v-if="openLayers.length > 0"
            quaternary
            size="tiny"
            :title="allVisible ? '隐藏全部图层' : '显示全部图层'"
            @click="toggleAllVisible"
          >
            <template #icon>
              <NIcon><component :is="allVisible ? EyeOffOutline : EyeOutline" /></NIcon>
            </template>
            {{ allVisible ? '全部隐藏' : '全部显示' }}
          </NButton>
        </div>

        <div
          v-if="openLayers.length > 3 || searchQuery"
          class="px-3 pt-2.5 shrink-0"
        >
          <NInput
            v-model:value="searchQuery"
            size="small"
            clearable
            placeholder="筛选图层名称或标识"
          >
            <template #prefix>
              <NIcon class="text-slate-400"><SearchOutline /></NIcon>
            </template>
          </NInput>
        </div>

        <div class="flex-1 overflow-auto p-3 space-y-2">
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
            description="未找到匹配的图层"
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
                  class="rounded-md border px-2.5 py-2 transition-colors"
                  :class="layerCardClass(layer)"
                >
                  <div class="flex items-center justify-between gap-1.5 min-w-0">
                    <NCheckbox
                      v-if="layerState[String(layer.id)]"
                      v-model:checked="layerState[String(layer.id)].visible"
                      :aria-label="layer.name"
                      class="min-w-0 flex-1"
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
                        v-if="!isLayerRenderableInEngine(layer, activeEngine)"
                        class="shrink-0 rounded border px-1 py-0.5 text-[10px] leading-none"
                        :class="
                          isLight
                            ? 'border-amber-600/35 bg-amber-50 text-amber-800'
                            : 'border-amber-400/35 bg-amber-500/10 text-amber-300'
                        "
                      >
                        {{ unsupportedEngineHint(layer) }}
                      </span>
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
                          supportsOpacity(layer) &&
                          layerState[String(layer.id)]?.visible
                        "
                      >
                        {{ Math.round(layerState[String(layer.id)].opacity * 100) }}%
                      </template>
                      <template v-else>v{{ layer.styleVersion }}</template>
                    </span>
                  </div>

                  <div
                    v-if="expandedLayerIds[String(layer.id)]"
                    class="mt-2 pt-2 pl-6 border-t space-y-1.5"
                    :class="isLight ? 'border-slate-200/90' : 'border-slate-700/60'"
                  >
                    <div
                      v-if="supportsOpacity(layer) && layerState[String(layer.id)]"
                      class="flex items-center gap-2"
                    >
                      <span class="text-[11px] text-slate-400 shrink-0">透明度</span>
                      <NSlider
                        v-model:value="layerState[String(layer.id)].opacity"
                        :min="0"
                        :max="1"
                        :step="0.05"
                        class="flex-1"
                      />
                      <span class="w-8 text-right text-[11px] font-mono-code text-slate-400 shrink-0">
                        {{ Math.round(layerState[String(layer.id)].opacity * 100) }}%
                      </span>
                    </div>
                    <div class="text-[11px] font-mono-code text-slate-400">
                      样式 v{{ layer.styleVersion }} · 缩放 z{{ layer.minZoom }}–{{ layer.maxZoom }}
                    </div>
                  </div>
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
          class="mb-2 flex shrink-0 flex-wrap items-center gap-2 min-w-0 md:flex-nowrap"
          data-explore-engine-bar
          :data-active-engine="activeEngine"
          :data-recommended-engine="recommendedEngine"
        >
          <div class="flex shrink-0 flex-nowrap items-center gap-1" role="group" aria-label="三引擎预览切换">
            <NButton
              v-for="option in engineOptions"
              :key="option.value"
              size="small"
              class="whitespace-nowrap"
              :type="activeEngine === option.value ? 'primary' : 'default'"
              :secondary="activeEngine !== option.value"
              :title="option.hint"
              :aria-pressed="activeEngine === option.value"
              :data-preview-engine="option.value"
              :data-engine-count="option.count"
              @click="selectEngine(option.value)"
            >
              {{ option.label }} ({{ option.count }})
            </NButton>
          </div>
          <span
            class="gis-engine-recommend shrink-0 font-mono-code"
            data-engine-recommendation
            :title="`当前公开图层默认推荐 ${previewEngineLabel(recommendedEngine)} 引擎`"
          >
            智能推荐：{{ previewEngineLabel(recommendedEngine) }}
          </span>
        </div>
        <div
          class="relative min-h-[340px] flex-1"
          :data-active-engine="activeEngine"
          :data-recommended-engine="recommendedEngine"
        >
          <MapWorkbench
            v-show="activeEngine === 'openlayers'"
            ref="mapRef"
            :layers="workbenchLayers"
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
  </div>
</template>
