<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NCard,
  NForm,
  NFormItem,
  NGrid,
  NGridItem,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSpace,
  NSwitch,
  NTag,
  type FormInst,
  type FormRules,
} from 'naive-ui'
import {
  AddOutline,
  ArrowBackOutline,
  ChevronDownOutline,
  CopyOutline,
  InformationCircleOutline,
  OptionsOutline,
  SaveOutline,
  SparklesOutline,
} from '@vicons/ionicons5'
import { getDataset, listDatasets } from '@/api/datasets'
import { createFolder, fetchFolderTree } from '@/api/folders'
import { createLayer, getLayer, updateLayer } from '@/api/layers'
import { listGeologySchemes } from '@/api/geology'
import MapWorkbench, { type WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import LayerStylePanel from '@/components/style/LayerStylePanel.vue'
import WhiteModelStylePanel from '@/components/style/WhiteModelStylePanel.vue'
import { ApiError } from '@/types/api'
import type {
  BboxTuple,
  GisDataset,
  GisFolderTreeResponse,
  GisLayer,
  LayerVisibility,
  SaveLayerRequest,
  ServiceType,
} from '@/types/domain'
import type { GeologyScheme, GeologyStyleConfig } from '@/types/geology'
import { message } from '@/utils/discrete'
import { flattenFolderTree } from '@/utils/folders'
import { copyText, parseBbox, toAbsoluteUrl } from '@/utils/format'
import {
  buildServiceUrl,
  CATEGORY_LABELS,
  CATEGORY_SERVICE_TYPES,
  DEFAULT_SERVICE_VERSION,
  formatServiceVersionLabel,
  normalizeServiceVersion,
  SERVICE_TYPE_LABELS,
  SERVICE_VERSION_OPTIONS,
} from '@/utils/gisMeta'
import {
  cloneGeologyStyle,
  normalizeGeologyStyle,
} from '@/utils/geology'
import {
  PREVIEW_ENGINE_OPTIONS,
  isLayerSupportedByEngine,
  layerSupportedEngines,
  previewEngineLabel,
  recommendedPreviewEngine,
  type PreviewEngine,
} from '@/utils/previewEngine'
import {
  createDefaultStyleConfig,
  hasGisStylePayload,
  resolveGisStyleConfig,
  toGisStylePayload,
  validateGisStyle,
} from '@/utils/gisStyle'
import {
  cloneWhiteModelStyle,
  createDefaultWhiteModelStyle,
  parseWhiteModelStyleJson,
  validateWhiteModelStyle,
} from '@/utils/whiteModelStyle'

const CesiumWorkbench = defineAsyncComponent(() => import('@/components/CesiumWorkbench.vue'))
const GeologyThreeWorkbench = defineAsyncComponent(
  () => import('@/components/GeologyThreeWorkbench.vue'),
)
const ThreeWorkbench = defineAsyncComponent(() => import('@/components/ThreeWorkbench.vue'))

const route = useRoute()
const router = useRouter()

const isEdit = computed(() => Boolean(route.params.id))
const layerId = computed(() => (route.params.id ? Number(route.params.id) : 0))

const formRef = ref<FormInst | null>(null)
const mapRef = ref<InstanceType<typeof MapWorkbench> | null>(null)
/** v1.6 三引擎预览：null 表示按当前 savedLayer.serviceType 自动推荐；用户手动切换后固定。 */
const selectedEngine = ref<PreviewEngine | null>(null)
const loading = ref(false)
const saving = ref(false)
const slugConflictMsg = ref('')
/** 左侧表单分段：① 基础配置 / ② 样式配置（仅 WMS/WMTS）；③ 高级选项为默认折叠的独立折叠区 */
const activeSection = ref<'basic' | 'style'>('basic')
const advancedOpen = ref(false)
/** 新建时 slug 跟随名称自动生成；手动修改 slug 后关闭自动覆盖 */
const slugAuto = ref(true)

const readyDatasets = ref<GisDataset[]>([])
const selectedDatasetDetail = ref<GisDataset | null>(null)
const savedLayer = ref<GisLayer | null>(null)
const styleRestoredFromServer = ref(false)
const geologyStyleRestoredFromServer = ref(false)
const whiteModelStyleRestoredFromServer = ref(false)
const geologySchemes = ref<GeologyScheme[]>([])
const geologySchemeLoading = ref(false)
const geologySchemeLoadError = ref('')
let geologySchemesRequested = false

/** 图层逻辑目录树（仅用于「所属文件夹」下拉；加载失败不阻塞编辑）。 */
const folderTree = ref<GisFolderTreeResponse | null>(null)
const folderTreeLoading = ref(false)
const folderTreeError = ref('')

/** 新建图层时记录上次自动带入的名称，用户手动改过后不再覆盖。 */
const lastAutoName = ref('')
const folderCreateShow = ref(false)
const folderCreateName = ref('')
const folderCreateSaving = ref(false)
const folderCreateError = ref('')

const submitStyle = ref(false)
let suppressStyleWatch = false
let suppressGeologyStyleWatch = false
let suppressWhiteModelStyleWatch = false

const form = reactive({
  name: '',
  slug: '',
  datasetId: null as number | null,
  /** 所属图层文件夹 ID：0=未分类/根目录；正整数=具体文件夹。 */
  folderId: 0 as number | null,
  serviceType: 'wms_wmts' as ServiceType,
  serviceVersion: DEFAULT_SERVICE_VERSION.wms_wmts,
  visibility: 'private' as LayerVisibility,
  enabled: true,
  minZoom: 0,
  maxZoom: 18,
  style: createDefaultStyleConfig(),
  geologyStyle: {
    schemeId: null as number | null,
    displayMode: 'scheme' as GeologyStyleConfig['displayMode'],
    verticalExaggeration: 1,
    layerOverrides: {} as GeologyStyleConfig['layerOverrides'],
  },
  whiteModelStyle: createDefaultWhiteModelStyle(),
})

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{1,119}$/

const rules: FormRules = {
  name: [
    { required: true, message: '请输入图层名称', trigger: ['blur', 'input'] },
    { max: 160, message: '名称长度不能超过 160', trigger: ['blur', 'input'] },
  ],
  slug: [
    { required: true, message: '请输入服务标识', trigger: ['blur', 'input'] },
    {
      validator: (_rule, val: string) => {
        if (!val) return true
        if (!SLUG_RE.test(val)) {
          return new Error('服务标识须为 2–120 位，以小写字母或数字开头，仅含小写字母、数字、- 或 _')
        }
        return true
      },
      trigger: ['blur', 'input'],
    },
  ],
  datasetId: [
    {
      validator: (_rule, val) => {
        if (val === null || val === undefined || val === '') {
          return new Error('请选择已就绪的数据集')
        }
        return true
      },
      trigger: ['change', 'blur'],
    },
  ],
  serviceType: [{ required: true, message: '请选择服务类型', trigger: ['change', 'blur'] }],
  serviceVersion: [{ required: true, message: '请选择协议版本', trigger: ['change', 'blur'] }],
}

function fallbackSlug(): string {
  return form.datasetId !== null ? `layer-${form.datasetId}` : ''
}

/**
 * 根据图层名称生成合法 slug：
 * - 英文/数字名称：转小写并把空白、符号折叠为 -；
 * - 中文等非 ASCII 名称：生成稳定的 layer-<datasetId>-<hash> 兜底，保证自动生成始终可用。
 */
function buildSlugFromName(rawName: string): string {
  const trimmed = rawName.trim()
  if (!trimmed) return ''
  // 纯 ASCII 名称直接转写为可读 slug；含中文等非 ASCII 字符时改用稳定哈希兜底
  if (/^[\x20-\x7E]+$/.test(trimmed)) {
    const ascii = trimmed
      .normalize('NFKD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '-')
      .replace(/^[^a-z0-9]+/, '')
      .slice(0, 120)
      .replace(/-+$/g, '')
    if (SLUG_RE.test(ascii)) return ascii
  }
  let hash = 0
  for (const ch of trimmed) {
    hash = (hash * 31 + (ch.codePointAt(0) ?? 0)) >>> 0
  }
  return `layer-${form.datasetId ?? 'new'}-${hash.toString(36)}`.slice(0, 120).replace(/-+$/g, '')
}

const datasetOptions = computed(() =>
  readyDatasets.value.map((d) => ({
    label: `#${d.id} · ${d.name} (${CATEGORY_LABELS[d.category] || d.category})`,
    value: d.id,
  })),
)

/** 将未知值归一为文件夹 ID：仅正整数视为具体文件夹，其余（null/undefined/0/非法）归为未分类 0。 */
function normalizeFolderId(raw: unknown): number {
  const num =
    typeof raw === 'number'
      ? raw
      : typeof raw === 'string' && raw.trim() !== ''
        ? Number(raw.trim())
        : NaN
  return Number.isInteger(num) && num > 0 ? num : 0
}

/** 解析 route.query.folderId：仅合法正整数生效，否则忽略（默认未分类）。 */
function parseQueryFolderId(raw: unknown): number | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value !== 'string' && typeof value !== 'number') return null
  const text = String(value).trim()
  if (!/^\d+$/.test(text)) return null
  const num = Number(text)
  return Number.isSafeInteger(num) && num > 0 ? num : null
}

/**
 * 所属文件夹下拉：未分类（0）+ 目录树扁平化完整路径。
 * 即使目录树加载失败或当前目录不在树中（如编辑旧数据/目录已被删），也为当前 folderId
 * 追加兜底选项，保证回显且保存时不丢失原归属。
 */
const folderOptions = computed(() => {
  const options: Array<{ label: string; value: number }> = [{ label: '未分类', value: 0 }]
  for (const { node, path } of flattenFolderTree(folderTree.value?.tree)) {
    options.push({
      label: path.map((item) => item.name).join(' / '),
      value: node.id,
    })
  }
  const current = form.folderId
  if (
    typeof current === 'number' &&
    current > 0 &&
    !options.some((item) => item.value === current)
  ) {
    const knownName =
      savedLayer.value && normalizeFolderId(savedLayer.value.folderId) === current
        ? savedLayer.value.folderName
        : null
    options.push({
      label: knownName ? `${knownName}（#${current}）` : `文件夹 #${current}`,
      value: current,
    })
  }
  return options
})

function handleFolderIdChange(value: number | null) {
  form.folderId = typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : 0
}

/** 当前所选数据集所在的数据集文件夹名称（仅用于提示/新建同名图层文件夹建议）。 */
const datasetFolderName = computed(() => {
  const dataset = selectedDatasetDetail.value
  if (!dataset || normalizeFolderId(dataset.folderId) <= 0) return ''
  return (dataset.folderName ?? '').trim()
})

/** 数据集文件夹在图层文件夹里还没有同名目录时，建议一键沿用同名文件夹。 */
const suggestedLayerFolderName = computed(() => {
  const candidate = datasetFolderName.value
  if (!candidate) return ''
  return folderOptions.value.some((item) => item.value > 0 && item.label === candidate)
    ? ''
    : candidate
})

/** 展开所属文件夹下拉时刷新图层文件夹树，避免刚建好的文件夹看不到。 */
function handleFolderSelectShow(show: boolean) {
  if (show) void loadFolderTree()
}

function openFolderCreate() {
  folderCreateName.value = suggestedLayerFolderName.value
  folderCreateError.value = ''
  folderCreateShow.value = true
}

async function submitFolderCreate() {
  if (folderCreateSaving.value) return
  const name = folderCreateName.value.trim()
  if (!name) {
    folderCreateError.value = '请输入文件夹名称'
    return
  }
  if (name.length > 120) {
    folderCreateError.value = '文件夹名称最多 120 个字'
    return
  }
  if (/[\\/]/.test(name)) {
    folderCreateError.value = '文件夹名称不能包含 / 或 \\'
    return
  }
  if (folderOptions.value.some((item) => item.value > 0 && item.label === name)) {
    folderCreateError.value = '已有同名文件夹，请直接选择'
    return
  }
  folderCreateSaving.value = true
  try {
    const created = await createFolder({ scope: 'layer', parentId: null, name })
    message.success('文件夹已创建')
    folderCreateShow.value = false
    await loadFolderTree()
    if (created?.id) form.folderId = created.id
  } catch (err) {
    folderCreateError.value =
      err instanceof ApiError ? err.message : '文件夹创建失败，请稍后重试'
  } finally {
    folderCreateSaving.value = false
  }
}

/** 未选择数据集时可选全部服务类型（含 three_model 与 gravity_field）；选择数据集后按类别限定 */
const DEFAULT_ALLOWED_SERVICE_TYPES: ServiceType[] = [
  'wms_wmts',
  'wfs',
  'mvt',
  'terrain',
  '3dtiles',
  'three_model',
  'gravity_field',
  'geology_model',
]

function resolveAllowedServiceTypes(dataset: GisDataset | null): ServiceType[] {
  if (!dataset) return DEFAULT_ALLOWED_SERVICE_TYPES
  const allowed = CATEGORY_SERVICE_TYPES[dataset.category]
  return allowed && allowed.length > 0 ? allowed : DEFAULT_ALLOWED_SERVICE_TYPES
}

const allowedServiceTypes = computed<ServiceType[]>(() =>
  resolveAllowedServiceTypes(selectedDatasetDetail.value),
)

const serviceTypeOptions = computed(() =>
  allowedServiceTypes.value.map((st) => ({
    label: SERVICE_TYPE_LABELS[st],
    value: st,
  })),
)

const serviceVersionOptions = computed(() => {
  const versions = SERVICE_VERSION_OPTIONS[form.serviceType] || []
  return versions.map((version) => ({
    label: formatServiceVersionLabel(form.serviceType, version),
    value: version,
  }))
})

const isWmsWmts = computed(() => form.serviceType === 'wms_wmts')
const isGeology = computed(() => form.serviceType === 'geology_model')
const is3dTiles = computed(() => form.serviceType === '3dtiles')
const isVectorProtocol = computed(() => form.serviceType === 'mvt' || form.serviceType === 'wfs')
const selectedDatasetCategory = computed(
  () =>
    selectedDatasetDetail.value?.category ??
    readyDatasets.value.find((item) => item.id === form.datasetId)?.category ??
    null,
)
const isRasterLayer = computed(
  () => isWmsWmts.value && selectedDatasetCategory.value === 'imagery',
)
const hasStyleTab = computed(
  () => isWmsWmts.value || isGeology.value || isVectorProtocol.value || is3dTiles.value,
)
const stylePanelKind = computed(() => {
  if (isGeology.value) return 'geology'
  if (is3dTiles.value) return 'white_model'
  if (isWmsWmts.value) return 'wms'
  return 'vector'
})

/** 当前图层（已保存）支持的预览引擎；未保存时允许全部三引擎手动切换。 */
const supportedEngines = computed<PreviewEngine[]>(() =>
  savedLayer.value
    ? layerSupportedEngines(savedLayer.value)
    : ['openlayers', 'cesium', 'three'],
)

function engineAvailable(engine: PreviewEngine): boolean {
  return supportedEngines.value.includes(engine)
}

const geologySchemeOptions = computed(() => {
  const options: Array<{ label: string; value: number }> = [
    { label: '默认方案', value: 0 },
  ]
  for (const scheme of geologySchemes.value) {
    const tags = [scheme.isDefault ? '默认' : '', scheme.isBuiltin ? '内置' : '']
      .filter(Boolean)
      .join(' · ')
    options.push({
      label: `${scheme.name}${tags ? `（${tags}）` : ''} · ${scheme.rules.length} 条规则`,
      value: scheme.id,
    })
  }
  const current = form.geologyStyle.schemeId
  if (current !== null && !options.some((item) => item.value === current)) {
    options.push({ label: `方案 #${current}（当前值）`, value: current })
  }
  return options
})

const selectedGeologyScheme = computed<GeologyScheme | null>(() => {
  const id = form.geologyStyle.schemeId
  if (id === null) return geologySchemes.value.find((item) => item.isDefault) ?? null
  return geologySchemes.value.find((item) => item.id === id) ?? null
})

const currentBbox = computed<BboxTuple | null>(() => {
  const ds = selectedDatasetDetail.value
  if (!ds) return null
  const parsed = parseBbox(ds.bbox)
  if (parsed) return parsed
  if (ds.centerLng !== null && ds.centerLat !== null) {
    return [ds.centerLng, ds.centerLat, ds.centerLng, ds.centerLat]
  }
  return null
})

const currentServiceUrl = computed(() => {
  if (!savedLayer.value) return ''
  return buildServiceUrl(savedLayer.value, selectedDatasetDetail.value?.artifactKey)
})

const previewLayers = computed<WorkbenchLayerItem[]>(() => {
  if (!savedLayer.value) return []
  return [
    {
      id: savedLayer.value.id,
      slug: savedLayer.value.slug,
      name: savedLayer.value.name,
      serviceType: savedLayer.value.serviceType,
      serviceVersion: normalizeServiceVersion(
        savedLayer.value.serviceType,
        savedLayer.value.serviceVersion,
      ),
      category: selectedDatasetDetail.value?.category,
      serviceUrl: currentServiceUrl.value,
      styleVersion: savedLayer.value.styleVersion,
      styleJson: isGeology.value
        ? JSON.stringify(form.geologyStyle)
        : is3dTiles.value
          ? JSON.stringify(form.whiteModelStyle)
          : isWmsWmts.value || isVectorProtocol.value
            ? JSON.stringify(toGisStylePayload(form.style))
            : savedLayer.value.styleJson,
      supportedEngines: savedLayer.value.supportedEngines,
      visible: true,
      opacity: 1,
      minZoom: savedLayer.value.minZoom,
      maxZoom: savedLayer.value.maxZoom,
      bbox: currentBbox.value,
    },
  ]
})

/**
 * v1.6 三引擎预览：按服务类型智能推荐默认引擎（three_model → Three.js；
 * terrain / 3dtiles / gravity_field → Cesium；其余 → OpenLayers），同时支持手动切换。
 * 保存后服务类型变化会重新回到推荐的默认引擎。
 */
const recommendedEngine = computed<PreviewEngine>(() => {
  if (!savedLayer.value) return 'openlayers'
  const preferred = recommendedPreviewEngine(savedLayer.value.serviceType)
  if (engineAvailable(preferred)) return preferred
  if (engineAvailable('cesium')) return 'cesium'
  if (engineAvailable('three')) return 'three'
  return 'openlayers'
})
const activeEngine = computed<PreviewEngine>(() => {
  const selected = selectedEngine.value
  if (selected && engineAvailable(selected)) return selected
  return recommendedEngine.value
})
const activeEngineHint = computed(
  () => PREVIEW_ENGINE_OPTIONS.find((item) => item.value === activeEngine.value)?.hint || '',
)
const activeEngineStatus = computed(() =>
  activeEngine.value === 'openlayers'
    ? 'OpenLayers · 2D'
    : activeEngine.value === 'cesium'
      ? 'CesiumJS · WebGL 3D'
      : 'Three.js · WebGL 3D',
)
/** Cesium 场景叠加栅格/矢量（WMS/WMTS、WFS）、地形、3D Tiles、重力数据与地质模型 */
const sceneLayers = computed<WorkbenchLayerItem[]>(() =>
  previewLayers.value.filter((layer) => isLayerSupportedByEngine(layer, 'cesium')),
)
/** Three.js 引擎加载 three_model 单体模型与 geology_model 地质模型 */
const threeLayers = computed<WorkbenchLayerItem[]>(() =>
  previewLayers.value.filter(
    (layer) => layer.serviceType === 'three_model' || layer.serviceType === 'geology_model',
  ),
)
const hasGeologyThreeLayers = computed(() =>
  threeLayers.value.some((layer) => layer.serviceType === 'geology_model'),
)

function selectEngine(engine: PreviewEngine) {
  if (!engineAvailable(engine)) return
  selectedEngine.value = engine
}

function applyViewQuery(view: unknown) {
  if (!savedLayer.value) return
  if (view === '3d') {
    selectedEngine.value = recommendedEngine.value
  } else if (view === 'three' || view === 'cesium' || view === 'openlayers') {
    if (engineAvailable(view)) selectedEngine.value = view
  }
}

watch(
  () => savedLayer.value?.serviceType,
  () => {
    selectedEngine.value = null
    applyViewQuery(route.query.view)
  },
)

watch(
  () => route.query.view,
  (view) => {
    applyViewQuery(view)
  },
)

watch(
  () => form.style,
  () => {
    if (!suppressStyleWatch && isEdit.value && (isWmsWmts.value || isVectorProtocol.value)) {
      submitStyle.value = true
    }
  },
  { deep: true },
)

watch(
  () => form.geologyStyle,
  () => {
    if (!suppressGeologyStyleWatch && isEdit.value && isGeology.value) {
      submitStyle.value = true
    }
  },
  { deep: true },
)

watch(
  () => form.whiteModelStyle,
  () => {
    if (!suppressWhiteModelStyleWatch && isEdit.value && is3dTiles.value) {
      submitStyle.value = true
    }
  },
  { deep: true },
)

// 切换服务类型时，若当前协议版本不受新类型支持则回退其默认版本
watch(
  () => form.serviceType,
  (serviceType) => {
    const allowed = SERVICE_VERSION_OPTIONS[serviceType] || []
    if (!allowed.includes(form.serviceVersion)) {
      form.serviceVersion = normalizeServiceVersion(serviceType, null)
    }
  },
)

// 新建图层：名称变化时自动同步 slug（用户手动改过 slug 后不再覆盖）
watch(
  () => form.name,
  (name) => {
    if (isEdit.value || !slugAuto.value) return
    const next = buildSlugFromName(name) || fallbackSlug()
    if (form.slug !== next) {
      form.slug = next
      if (slugConflictMsg.value) slugConflictMsg.value = ''
    }
  },
)

// 样式段仅对 WMS/WMTS 与地质模型可见；切换为其他服务类型时回到基础配置段
watch(hasStyleTab, (hasTab) => {
  if (!hasTab && activeSection.value === 'style') activeSection.value = 'basic'
})

function handleSlugInput() {
  slugAuto.value = false
  slugConflictMsg.value = ''
}

function regenerateSlug() {
  const next = buildSlugFromName(form.name) || fallbackSlug()
  slugAuto.value = true
  slugConflictMsg.value = ''
  if (next) {
    form.slug = next
    return
  }
  message.info('请先填写图层名称或选择数据集，再自动生成服务标识')
}

function resetStyleDefaults() {
  Object.assign(form.style, createDefaultStyleConfig())
}

function parseStyleJson(styleJson: string | null | undefined): Record<string, unknown> | null {
  if (!styleJson) return null
  try {
    const raw: unknown = typeof styleJson === 'string' ? JSON.parse(styleJson) : styleJson
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
    return raw as Record<string, unknown>
  } catch {
    return null
  }
}

/**
 * 解析后端返回的样式 JSON 并回填受控样式表单。
 * 兼容旧版 6 个扁平字段与新版分组建模；字段缺失/非法时保留默认值。
 * 返回是否至少回填了一个可识别的样式字段。
 */
function applySavedStyle(styleJson: string | null | undefined): boolean {
  resetStyleDefaults()
  const saved = parseStyleJson(styleJson)
  if (!hasGisStylePayload(saved)) return false
  Object.assign(form.style, resolveGisStyleConfig(saved))
  return true
}

function resetGeologyStyleDefaults() {
  Object.assign(form.geologyStyle, {
    schemeId: null,
    displayMode: 'scheme' as const,
    verticalExaggeration: 1,
    layerOverrides: {},
  })
}

/** 解析白模图层 styleJson（仅 whiteModelStyle 结构）并回填。 */
function applySavedWhiteModelStyle(styleJson: string | null | undefined): boolean {
  const parsed = parseWhiteModelStyleJson(styleJson)
  if (!parsed) {
    Object.assign(form.whiteModelStyle, createDefaultWhiteModelStyle(selectedDatasetDetail.value?.metaJson ?? null))
    return false
  }
  Object.assign(form.whiteModelStyle, parsed)
  return true
}

/** 解析地质图层 styleJson（仅 geologyStyle 结构）并回填。 */
function applySavedGeologyStyle(styleJson: string | null | undefined): boolean {
  resetGeologyStyleDefaults()
  const saved = parseStyleJson(styleJson)
  if (!saved) return false
  const hasGeologyShape =
    'schemeId' in saved ||
    'displayMode' in saved ||
    'verticalExaggeration' in saved ||
    'layerOverrides' in saved
  if (!hasGeologyShape) return false
  const normalized = normalizeGeologyStyle(saved)
  form.geologyStyle.schemeId = normalized.schemeId
  form.geologyStyle.displayMode = normalized.displayMode
  form.geologyStyle.verticalExaggeration = normalized.verticalExaggeration
  form.geologyStyle.layerOverrides = normalized.layerOverrides
  return true
}

async function loadGeologySchemes() {
  geologySchemeLoading.value = true
  geologySchemeLoadError.value = ''
  try {
    const list = await listGeologySchemes()
    geologySchemes.value = Array.isArray(list) ? list : []
    if (form.geologyStyle.schemeId === null) {
      const defaultScheme = geologySchemes.value.find((item) => item.isDefault)
      if (defaultScheme) form.geologyStyle.schemeId = defaultScheme.id
    }
  } catch {
    geologySchemeLoadError.value = '配色方案列表加载失败；可保留「默认方案」继续使用。'
    geologySchemes.value = []
  } finally {
    geologySchemeLoading.value = false
  }
}

async function ensureGeologySchemesLoaded() {
  if (geologySchemesRequested || geologySchemeLoading.value) return
  geologySchemesRequested = true
  await loadGeologySchemes()
  if (geologySchemeLoadError.value) geologySchemesRequested = false
}

watch(
  () => form.serviceType,
  (serviceType) => {
    if (serviceType === 'geology_model') void ensureGeologySchemesLoaded()
  },
)

async function loadReadyDatasets() {
  const res = await listDatasets({ page: 1, size: 100, status: 'ready' })
  readyDatasets.value = res.list ?? []
}

/** 加载图层目录树；失败只展示行内提示，不阻塞表单编辑与保存。 */
let folderTreeSeq = 0

async function loadFolderTree() {
  const seq = ++folderTreeSeq
  folderTreeLoading.value = true
  folderTreeError.value = ''
  try {
    const tree = await fetchFolderTree('layer')
    if (seq !== folderTreeSeq) return
    folderTree.value = tree
  } catch {
    if (seq !== folderTreeSeq) return
    folderTreeError.value = '文件夹列表加载失败，暂时无法切换；当前选择仍会保留。'
  } finally {
    if (seq === folderTreeSeq) folderTreeLoading.value = false
  }
}

async function handleDatasetChange(id: number | null, preserveServiceType = false) {
  if (id === null || id === undefined) {
    selectedDatasetDetail.value = null
    // 清空数据集后回到默认可选集合；若当前服务类型不在其中则回退 WMS/WMTS
    if (!DEFAULT_ALLOWED_SERVICE_TYPES.includes(form.serviceType)) {
      form.serviceType = DEFAULT_ALLOWED_SERVICE_TYPES[0]
    }
    return
  }
  try {
    selectedDatasetDetail.value = await getDataset(id)
  } catch {
    selectedDatasetDetail.value = readyDatasets.value.find((d) => d.id === id) || null
  }
  if (selectedDatasetDetail.value) {
    // 新建图层：自动带入数据集名称作为图层名称；用户手动改过名称后不再覆盖
    if (!isEdit.value) {
      const nextName = (selectedDatasetDetail.value.name ?? '').trim()
      if (nextName && (!form.name.trim() || form.name === lastAutoName.value)) {
        form.name = nextName
        lastAutoName.value = nextName
        formRef.value?.restoreValidation()
      }
    }
    const allowed = resolveAllowedServiceTypes(selectedDatasetDetail.value)
    if (!preserveServiceType || !allowed.includes(form.serviceType)) {
      const nextServiceType = allowed[0]
      form.serviceType = nextServiceType
      if (!(SERVICE_VERSION_OPTIONS[nextServiceType] || []).includes(form.serviceVersion)) {
        form.serviceVersion = normalizeServiceVersion(nextServiceType, null)
      }
    }
    if (form.serviceType === '3dtiles' && !whiteModelStyleRestoredFromServer.value) {
      suppressWhiteModelStyleWatch = true
      Object.assign(
        form.whiteModelStyle,
        createDefaultWhiteModelStyle(selectedDatasetDetail.value?.metaJson ?? null),
      )
      suppressWhiteModelStyleWatch = false
    }
  }
}

async function loadLayer() {
  if (!isEdit.value || !layerId.value) return
  loading.value = true
  suppressStyleWatch = true
  suppressGeologyStyleWatch = true
  suppressWhiteModelStyleWatch = true
  try {
    const data = await getLayer(layerId.value)
    savedLayer.value = data
    form.name = data.name
    form.slug = data.slug
    slugAuto.value = false
    activeSection.value = 'basic'
    advancedOpen.value = false
    form.datasetId = data.datasetId
    // 编辑时回显所属文件夹；目录树加载失败也不影响此值保留与保存
    form.folderId = normalizeFolderId(data.folderId)
    form.serviceType = data.serviceType
    form.serviceVersion = normalizeServiceVersion(data.serviceType, data.serviceVersion)
    form.visibility = data.visibility
    form.enabled = data.enabled
    form.minZoom = data.minZoom ?? 0
    form.maxZoom = data.maxZoom ?? 18
    styleRestoredFromServer.value = applySavedStyle(data.styleJson)
    geologyStyleRestoredFromServer.value = applySavedGeologyStyle(data.styleJson)
    whiteModelStyleRestoredFromServer.value = applySavedWhiteModelStyle(data.styleJson)
    if (
      data.serviceType === 'geology_model' &&
      form.geologyStyle.schemeId === null &&
      geologySchemes.value.length > 0
    ) {
      const defaultScheme = geologySchemes.value.find((item) => item.isDefault)
      if (defaultScheme) form.geologyStyle.schemeId = defaultScheme.id
    }
    submitStyle.value = false
    await handleDatasetChange(data.datasetId, true)
    await nextTick()
  } finally {
    loading.value = false
    suppressStyleWatch = false
    suppressGeologyStyleWatch = false
    suppressWhiteModelStyleWatch = false
    submitStyle.value = false
  }
}

function validateStyleFields(): string | null {
  return validateGisStyle(form.style, isRasterLayer.value)
}

function validateGeologyStyleFields(): string | null {
  const schemeId = form.geologyStyle.schemeId
  if (schemeId !== null) {
    if (!Number.isInteger(schemeId) || schemeId <= 0) {
      return '配色方案编号无效，请重新选择，或留空使用默认方案'
    }
    if (
      geologySchemes.value.length > 0 &&
      !geologySchemes.value.some((item) => item.id === schemeId)
    ) {
      return `配色方案 #${schemeId} 不存在，请重新选择`
    }
  }
  if (form.geologyStyle.displayMode !== 'scheme' && form.geologyStyle.displayMode !== 'solid') {
    return '显示模式仅支持「跟随方案」或「纯色」'
  }
  const z = Number(form.geologyStyle.verticalExaggeration)
  if (!Number.isFinite(z) || z <= 0) {
    return '垂直夸张须为大于 0 的数字'
  }
  return null
}

async function handleSave() {
  slugConflictMsg.value = ''
  const slugValid = SLUG_RE.test(form.slug.trim())
  if (!slugValid && !advancedOpen.value) {
    // 先校验当前可见的基础字段；基础信息未填完时不必急着展开高级选项
    try {
      await formRef.value?.validate()
    } catch {
      if (activeSection.value !== 'basic') activeSection.value = 'basic'
      return
    }
    // 基础字段通过但 slug 为空/非法：展开高级选项，挂载规则并展示 slug 行内错误
    advancedOpen.value = true
    await nextTick()
  }
  try {
    await formRef.value?.validate()
  } catch {
    if (activeSection.value !== 'basic') activeSection.value = 'basic'
    return
  }
  if (form.minZoom > form.maxZoom) {
    advancedOpen.value = true
    message.warning('最小缩放层级不能大于最大缩放层级')
    return
  }
  if (form.datasetId === null) return
  if (!(SERVICE_VERSION_OPTIONS[form.serviceType] || []).includes(form.serviceVersion)) {
    message.warning('当前服务类型不支持所选协议版本，请重新选择')
    return
  }

  const shouldSendStyle =
    (isWmsWmts.value || isVectorProtocol.value) && (!isEdit.value || submitStyle.value)
  if (shouldSendStyle) {
    const styleErr = validateStyleFields()
    if (styleErr) {
      message.warning(styleErr)
      return
    }
  }
  const shouldSendGeologyStyle = isGeology.value && (!isEdit.value || submitStyle.value)
  if (shouldSendGeologyStyle) {
    const geologyStyleErr = validateGeologyStyleFields()
    if (geologyStyleErr) {
      message.warning(geologyStyleErr)
      return
    }
  }
  const shouldSendWhiteModelStyle = is3dTiles.value && (!isEdit.value || submitStyle.value)
  if (shouldSendWhiteModelStyle) {
    const wmStyleErr = validateWhiteModelStyle(form.whiteModelStyle)
    if (wmStyleErr) {
      message.warning(wmStyleErr)
      return
    }
  }

  saving.value = true
  try {
    const payload: SaveLayerRequest = {
      datasetId: form.datasetId,
      slug: form.slug.trim(),
      name: form.name.trim(),
      serviceType: form.serviceType,
      serviceVersion: form.serviceVersion,
      visibility: form.visibility,
      minZoom: form.minZoom,
      maxZoom: form.maxZoom,
      enabled: form.enabled,
      // 更新时 0 表示移回根目录（未分类）；创建时 0/缺省即未分类
      folderId: form.folderId ?? 0,
    }

    if (shouldSendStyle) {
      payload.style = toGisStylePayload(form.style)
    }
    if (shouldSendGeologyStyle) {
      payload.geologyStyle = {
        schemeId: form.geologyStyle.schemeId,
        displayMode: form.geologyStyle.displayMode,
        verticalExaggeration: Number(form.geologyStyle.verticalExaggeration) || 1,
        layerOverrides: cloneGeologyStyle(form.geologyStyle).layerOverrides,
      }
    }
    if (shouldSendWhiteModelStyle) {
      payload.whiteModelStyle = cloneWhiteModelStyle(form.whiteModelStyle)
    }

    let result: GisLayer
    if (isEdit.value) {
      result = await updateLayer(layerId.value, payload)
      savedLayer.value = result
      // 返回 folderId 时以服务端为准；缺省（旧后端）保留当前所选，避免丢失归属
      if (result.folderId !== undefined) form.folderId = normalizeFolderId(result.folderId)
      form.serviceType = result.serviceType
      form.serviceVersion = normalizeServiceVersion(result.serviceType, result.serviceVersion)
      styleRestoredFromServer.value = Boolean(result.styleJson)
      geologyStyleRestoredFromServer.value =
        result.serviceType === 'geology_model' && Boolean(result.styleJson)
      if (result.serviceType === 'geology_model' && result.styleJson) {
        suppressGeologyStyleWatch = true
        applySavedGeologyStyle(result.styleJson)
        suppressGeologyStyleWatch = false
      }
      whiteModelStyleRestoredFromServer.value =
        result.serviceType === '3dtiles' && Boolean(result.styleJson)
      if (result.serviceType === '3dtiles' && result.styleJson) {
        suppressWhiteModelStyleWatch = true
        applySavedWhiteModelStyle(result.styleJson)
        suppressWhiteModelStyleWatch = false
      }
      submitStyle.value = false
      mapRef.value?.resetTileWarning()
      message.success(`图层已保存，当前版本 v${result.styleVersion}`)
    } else {
      result = await createLayer(payload)
      savedLayer.value = result
      if (result.folderId !== undefined) form.folderId = normalizeFolderId(result.folderId)
      form.serviceType = result.serviceType
      form.serviceVersion = normalizeServiceVersion(result.serviceType, result.serviceVersion)
      styleRestoredFromServer.value = Boolean(result.styleJson)
      geologyStyleRestoredFromServer.value =
        result.serviceType === 'geology_model' && Boolean(result.styleJson)
      message.success(`图层创建成功，当前版本 v${result.styleVersion}`)
      // 创建后进入编辑态：回到基础配置并收起高级选项，避免沿用新建时的展开状态
      slugAuto.value = false
      advancedOpen.value = false
      activeSection.value = 'basic'
      await router.replace(`/layers/${result.id}`)
    }
  } catch (err) {
    if (err instanceof ApiError && err.code === 40901) {
      slugConflictMsg.value = err.message || '该服务标识已被使用，请换一个'
      advancedOpen.value = true
    }
  } finally {
    saving.value = false
  }
}

function handleCopyServiceUrl() {
  if (!currentServiceUrl.value) return
  void copyText(toAbsoluteUrl(currentServiceUrl.value), '服务地址已复制')
}

onMounted(async () => {
  // 新建时读取带入的目录（仅合法正整数）；目录树异步加载，失败不阻塞表单
  if (!isEdit.value) {
    const queryFolderId = parseQueryFolderId(route.query.folderId)
    if (queryFolderId !== null) {
      form.folderId = queryFolderId
    }
  }
  void loadFolderTree()
  await loadReadyDatasets()
  if (isEdit.value) {
    await loadLayer()
  } else if (typeof route.query.datasetId === 'string' && route.query.datasetId.trim()) {
    const num = Number(route.query.datasetId.trim())
    if (Number.isFinite(num)) {
      form.datasetId = num
      await handleDatasetChange(num)
    }
  }
})
</script>

<template>
  <div class="layer-editor-shell">
    <!-- Header bar -->
    <div class="layer-editor-header flex flex-wrap items-center justify-between gap-3 gis-stagger-item" style="--stagger-index: 0">
      <div class="flex min-w-0 max-w-full flex-wrap items-center gap-x-3 gap-y-1">
        <NButton quaternary @click="router.push('/layers')">
          <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
          返回列表
        </NButton>
        <div class="flex min-w-0 flex-wrap items-center gap-2">
          <h2 class="m-0 min-w-0 break-words text-base font-semibold text-slate-100">
            {{ isEdit ? `编辑图层 · ${form.name || layerId}` : '新建图层' }}
          </h2>
          <NTag v-if="savedLayer" type="info" size="small" :bordered="false" class="font-mono-code">
            版本 v{{ savedLayer.styleVersion }}
          </NTag>
          <NTag v-if="savedLayer" type="success" size="small" :bordered="false" class="font-mono-code">
            {{ formatServiceVersionLabel(savedLayer.serviceType, savedLayer.serviceVersion) }}
          </NTag>
        </div>
      </div>

      <NSpace>
        <NButton v-if="savedLayer" size="small" secondary @click="handleCopyServiceUrl">
          <template #icon><NIcon><CopyOutline /></NIcon></template>
          复制服务地址
        </NButton>
        <NButton type="primary" class="kinetic-sheen" :loading="saving" @click="handleSave">
          <template #icon><NIcon><SaveOutline /></NIcon></template>
          {{ isEdit ? '保存修改' : '创建图层' }}
        </NButton>
      </NSpace>
    </div>

    <!-- Split Workbench -->
    <div class="layer-editor-grid">
      <!-- Left: Form & Style Config -->
      <NCard class="layer-editor-form-card hud-card gis-stagger-item" style="--stagger-index: 1" size="small" :loading="loading">
        <Transition name="gis-disclosure">
          <NAlert v-if="slugConflictMsg" type="error" class="mb-4" closable @close="slugConflictMsg = ''">
            {{ slugConflictMsg }}
          </NAlert>
        </Transition>

        <NForm ref="formRef" :model="form" :rules="rules" label-placement="top" size="small">
          <!-- 分段导航：① 基础配置 / ② 样式配置（仅 WMS/WMTS 可见） -->
          <div class="layer-segments" role="tablist" aria-label="图层配置分段">
            <button
              id="layer-tab-basic"
              type="button"
              role="tab"
              class="layer-segment"
              :class="{ 'is-active': activeSection === 'basic' }"
              :aria-selected="activeSection === 'basic' ? 'true' : 'false'"
              aria-controls="layer-panel-basic"
              data-section-tab="basic"
              @click="activeSection = 'basic'"
            >
              <span class="layer-segment-title">① 基础配置</span>
              <span class="layer-segment-desc">数据集 · 名称 · 文件夹 · 服务类型与版本</span>
            </button>
            <button
              v-if="hasStyleTab"
              id="layer-tab-style"
              type="button"
              role="tab"
              class="layer-segment"
              :class="{ 'is-active': activeSection === 'style' }"
              :aria-selected="activeSection === 'style' ? 'true' : 'false'"
              aria-controls="layer-panel-style"
              data-section-tab="style"
              @click="activeSection = 'style'"
            >
              <span class="layer-segment-title">{{ isGeology ? '② 地质样式' : '② 样式配置' }}</span>
              <span class="layer-segment-desc">
                {{
                  isGeology
                    ? '配色方案 · 纯色/纹理 · 垂直夸张'
                    : isRasterLayer
                      ? '影像不透明度 · 重采样方式'
                      : '点线面符号 · 分类分级 · 文字标注'
                }}
              </span>
            </button>
          </div>

          <!-- ① 基础配置：默认首屏展示核心字段（关联数据集、图层名称、所属文件夹、服务类型与协议版本） -->
          <div class="layer-editor-scroll">
          <Transition name="gis-tab-fade">
            <div
              v-show="activeSection === 'basic'"
              id="layer-panel-basic"
              role="tabpanel"
              aria-labelledby="layer-tab-basic"
              class="layer-panel"
              data-section-panel="basic"
            >
            <p class="layer-panel-intro">
              填写以下信息后即可发布为图层；其余设置可按需调整。
            </p>

            <NFormItem
              label="关联数据集（仅限已就绪）"
              path="datasetId"
              :label-props="{ for: 'layer-dataset-select' }"
            >
              <NSelect
                v-model:value="form.datasetId"
                filterable
                placeholder="请选择已就绪的数据集"
                :options="datasetOptions"
                :input-props="{ id: 'layer-dataset-select' }"
                @update:value="(val) => handleDatasetChange(val)"
              />
            </NFormItem>

            <NFormItem label="图层名称" path="name" :label-props="{ for: 'layer-name-input' }">
              <NInput
                v-model:value="form.name"
                placeholder="例如：全国主干河流"
                :input-props="{ id: 'layer-name-input' }"
              />
            </NFormItem>

            <NFormItem
              label="所属文件夹"
              path="folderId"
              :label-props="{ for: 'layer-folder-select' }"
            >
              <div class="w-full space-y-1.5">
                <div class="flex flex-wrap items-center gap-2">
                  <NSelect
                    class="min-w-0 flex-1"
                    :value="form.folderId ?? 0"
                    :options="folderOptions"
                    :loading="folderTreeLoading"
                    filterable
                    clearable
                    placeholder="未分类"
                    :input-props="{ id: 'layer-folder-select' }"
                    data-layer-folder-select
                    @update:show="handleFolderSelectShow"
                    @update:value="handleFolderIdChange"
                  />
                  <NButton
                    size="small"
                    secondary
                    :disabled="folderTreeLoading"
                    data-layer-folder-create
                    @click="openFolderCreate"
                  >
                    <template #icon><NIcon><AddOutline /></NIcon></template>
                    新建文件夹
                  </NButton>
                </div>
                <div
                  v-if="folderTreeError"
                  class="layer-folder-error"
                  role="status"
                  data-layer-folder-error
                >
                  <span>{{ folderTreeError }}</span>
                  <NButton size="tiny" quaternary type="primary" @click="loadFolderTree">
                    重试
                  </NButton>
                </div>
                <div v-else class="layer-folder-hint" data-layer-folder-hint>
                  <template v-if="datasetFolderName && suggestedLayerFolderName">
                    当前数据集放在数据集文件夹「{{ datasetFolderName }}」里，图层文件夹单独管理，可点「新建文件夹」沿用同名目录。
                  </template>
                  <template v-else>
                    图层文件夹与数据集的文件夹分开管理；选择「未分类」或清空即可放回最上层。
                  </template>
                </div>
              </div>
            </NFormItem>

            <NGrid :cols="2" :x-gap="12">
              <NGridItem>
                <NFormItem
                  label="服务类型"
                  path="serviceType"
                  :label-props="{ for: 'layer-service-type-select' }"
                >
                  <NSelect
                    v-model:value="form.serviceType"
                    placeholder="请选择服务类型"
                    :options="serviceTypeOptions"
                    :input-props="{ id: 'layer-service-type-select' }"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem
                  label="协议版本"
                  path="serviceVersion"
                  :label-props="{ for: 'layer-service-version-select' }"
                >
                  <NSelect
                    v-model:value="form.serviceVersion"
                    placeholder="请选择协议版本"
                    :options="serviceVersionOptions"
                    :input-props="{ id: 'layer-service-version-select' }"
                  />
                </NFormItem>
              </NGridItem>
            </NGrid>

            <div class="layer-hint">
              服务类型按数据集类别自动限定，协议版本按服务类型限定；未选择数据集时可选全部服务类型（默认 WMS/WMTS）。
            </div>
            </div>
          </Transition>

          <!-- ② 样式配置：矢量 / 影像 WMS 与 MVT/WFS 使用统一矢量样式面板；geology_model 为地质样式 -->
          <Transition name="gis-tab-fade">
            <div
              v-if="hasStyleTab && activeSection === 'style'"
              id="layer-panel-style"
              role="tabpanel"
              aria-labelledby="layer-tab-style"
              class="layer-panel"
              data-section-panel="style"
              :data-style-kind="stylePanelKind"
            >
            <template v-if="isWmsWmts || isVectorProtocol">
              <div class="layer-style-bar">
                <div class="flex min-w-0 flex-wrap items-center gap-2">
                  <span class="font-mono-code text-[11px] font-semibold uppercase tracking-widest text-cyan-400/90 shrink-0">
                    {{ isRasterLayer ? '影像样式' : '矢量样式' }}
                  </span>
                  <span v-if="isEdit" class="layer-style-hint-inline">
                    {{ styleRestoredFromServer ? '已加载上次保存样式' : '当前为默认样式' }}
                  </span>
                </div>
                <div v-if="isEdit" class="flex items-center gap-2 text-xs text-slate-300 shrink-0">
                  <span>更新图层样式</span>
                  <NSwitch v-model:value="submitStyle" size="small" />
                </div>
              </div>

              <LayerStylePanel
                :config="form.style"
                :dataset="selectedDatasetDetail"
                :raster="isRasterLayer"
              />

              <div class="mt-2 text-xs leading-relaxed text-slate-400">
                保存样式后，右侧预览地图会自动刷新显示最新效果。
              </div>
            </template>

            <template v-else-if="isGeology">
              <div class="mb-2 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div class="font-mono-code text-[11px] font-semibold uppercase tracking-widest text-orange-300">
                    地质模型样式
                  </div>
                  <p class="layer-panel-intro layer-panel-intro--tight">
                    选择配色方案、显示模式与垂直夸张；单层显隐、透明度、垂直爆炸与 Z-Scale 可在右侧预览中实时调整。
                  </p>
                </div>
                <div v-if="isEdit" class="flex items-center gap-2 text-xs text-slate-300">
                  <span>更新地质样式</span>
                  <NSwitch v-model:value="submitStyle" size="small" data-geology-submit-style />
                </div>
              </div>

              <div v-if="isEdit" class="layer-style-hint" data-geology-style-hint>
                <template v-if="geologyStyleRestoredFromServer">
                  已加载上次保存的地质样式，修改后点击保存即可更新。
                </template>
                <template v-else>
                  当前使用默认配色方案，保存后将应用到图层。
                </template>
              </div>

              <NFormItem label="配色方案">
                <div class="w-full space-y-2">
                  <NSelect
                    :value="form.geologyStyle.schemeId ?? 0"
                    :options="geologySchemeOptions"
                    :loading="geologySchemeLoading"
                    filterable
                    placeholder="选择配色方案（未选时使用默认方案）"
                    data-geology-scheme-select
                    @update:value="
                      (value) => {
                        form.geologyStyle.schemeId = value && value > 0 ? Number(value) : null
                      }
                    "
                  />
                  <div class="layer-hint layer-hint--inline">
                    <template v-if="selectedGeologyScheme">
                      当前方案「{{ selectedGeologyScheme.name }}」包含 {{ selectedGeologyScheme.rules.length }} 条配色规则，未匹配到的地层会自动分配默认颜色。
                    </template>
                    <template v-else>
                      未选择时将使用默认配色方案，未匹配到的地层会自动分配默认颜色。
                    </template>
                  </div>
                  <NAlert v-if="geologySchemeLoadError" type="warning" :bordered="false" class="text-xs">
                    {{ geologySchemeLoadError }}
                    <NButton size="tiny" quaternary class="ml-2" @click="loadGeologySchemes">重试</NButton>
                  </NAlert>
                </div>
              </NFormItem>

              <NFormItem label="显示模式">
                <NRadioGroup
                  v-model:value="form.geologyStyle.displayMode"
                  aria-label="地质模型显示模式"
                  data-geology-display-mode
                >
                  <NRadioButton value="scheme">跟随方案</NRadioButton>
                  <NRadioButton value="solid">纯色</NRadioButton>
                </NRadioGroup>
              </NFormItem>

              <NFormItem label="垂直夸张（Z-Scale）">
                <NInputNumber
                  v-model:value="form.geologyStyle.verticalExaggeration"
                  :min="0.1"
                  :max="10"
                  :step="0.1"
                  class="w-full"
                  data-geology-vertical-exaggeration
                />
              </NFormItem>

              <div class="layer-hint layer-hint--inline">
                <strong>显示模式：</strong>「跟随方案」按方案规则渲染；「纯色」让全部地层使用规则底色或默认底色，适合低性能设备或对比查看。
                <strong>垂直夸张：</strong>沿垂直方向缩放地层与钻孔柱，1.0 为原始比例。
              </div>

              <div class="text-xs text-slate-400 leading-relaxed">
                保存后右侧预览会自动刷新，已单独调整过的地层样式会继续保留。
              </div>
            </template>

            <template v-else-if="is3dTiles">
              <div class="layer-style-bar">
                <div class="flex min-w-0 flex-wrap items-center gap-2">
                  <span class="font-mono-code text-[11px] font-semibold uppercase tracking-widest text-amber-300 shrink-0">
                    白模样式
                  </span>
                  <span v-if="isEdit" class="layer-style-hint-inline">
                    {{ whiteModelStyleRestoredFromServer ? '已加载上次保存样式' : '当前为默认样式' }}
                  </span>
                </div>
                <div v-if="isEdit" class="flex items-center gap-2 text-xs text-slate-300 shrink-0">
                  <span>更新白模样式</span>
                  <NSwitch v-model:value="submitStyle" size="small" />
                </div>
              </div>

              <WhiteModelStylePanel
                :config="form.whiteModelStyle"
                :dataset="selectedDatasetDetail"
              />

              <div class="mt-2 text-xs leading-relaxed text-slate-400">
                可选择单色或按建筑高度套用色带，调整时会实时在右侧三维画布预览，保存后生效。
              </div>
            </template>
            </div>
          </Transition>

          <!-- 非 WMS/WMTS 且非地质模型：不渲染任何样式字段，仅给出简短说明 -->
          <Transition name="gis-disclosure">
            <div v-if="!hasStyleTab" class="layer-style-off" data-style-off-note>
              <NIcon size="14" class="mt-0.5 shrink-0 text-cyan-400/90"><InformationCircleOutline /></NIcon>
              <span>
                当前服务类型为「{{ SERVICE_TYPE_LABELS[form.serviceType] }}」，无需在此设置样式；保存后将直接按所选协议版本发布。
              </span>
            </div>
          </Transition>

          <!-- ③ 高级选项：默认折叠，低频设置统一收口 -->
          <div class="studio-advanced layer-advanced">
            <button
              type="button"
              class="studio-advanced-toggle layer-advanced-toggle"
              :aria-expanded="advancedOpen ? 'true' : 'false'"
              aria-controls="layer-advanced-panel"
              data-advanced-toggle
              @click="advancedOpen = !advancedOpen"
            >
              <NIcon class="text-slate-400"><OptionsOutline /></NIcon>
              <span class="font-medium text-slate-200">③ 高级选项</span>
              <span class="ml-1 hidden text-[11px] text-slate-500 sm:inline">低频设置，默认值通常可直接使用</span>
              <span class="ml-auto flex items-center gap-1 text-[11px] text-slate-500">
                {{ advancedOpen ? '收起' : '展开' }}
                <NIcon class="transition-transform" :class="{ 'rotate-180': advancedOpen }">
                  <ChevronDownOutline />
                </NIcon>
              </span>
            </button>

            <Transition name="gis-disclosure">
              <div
                v-if="advancedOpen"
                id="layer-advanced-panel"
                class="studio-advanced-panel layer-advanced-panel mt-2"
                data-advanced-panel
              >
              <NFormItem label="服务标识" path="slug" :label-props="{ for: 'layer-slug-input' }">
                <div class="w-full">
                  <div class="flex items-center gap-2">
                    <NInput
                      v-model:value="form.slug"
                      placeholder="china-rivers"
                      class="font-mono-code flex-1"
                      :input-props="{ id: 'layer-slug-input', 'aria-label': '服务标识' }"
                      data-slug-input
                      @update:value="handleSlugInput"
                    />
                    <NButton size="small" secondary data-slug-generate @click="regenerateSlug">
                      <template #icon><NIcon><SparklesOutline /></NIcon></template>
                      自动生成
                    </NButton>
                  </div>
                  <div class="layer-hint layer-hint--inline">
                    <template v-if="slugAuto && form.name.trim()">
                      已根据图层名称自动生成；手动修改后将不再自动覆盖。
                    </template>
                    <template v-else-if="slugAuto">
                      填写图层名称后将自动生成；也可以点击右侧按钮或直接输入。
                    </template>
                    <template v-else>
                      仅支持小写字母、数字、- 与 _，以字母或数字开头，长度 2–120 位。
                    </template>
                  </div>
                </div>
              </NFormItem>

              <NGrid :cols="2" :x-gap="12">
                <NGridItem>
                  <NFormItem label="最小缩放层级" :label-props="{ for: 'layer-min-zoom' }">
                    <NInputNumber
                      v-model:value="form.minZoom"
                      :min="0"
                      :max="22"
                      class="w-full"
                      :input-props="{ id: 'layer-min-zoom' }"
                    />
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="最大缩放层级" :label-props="{ for: 'layer-max-zoom' }">
                    <NInputNumber
                      v-model:value="form.maxZoom"
                      :min="0"
                      :max="22"
                      class="w-full"
                      :input-props="{ id: 'layer-max-zoom' }"
                    />
                  </NFormItem>
                </NGridItem>
              </NGrid>
              <div class="layer-hint layer-hint--inline">
                缩放层级范围为 0–22；最小缩放层级不能大于最大缩放层级。其余开关用于控制服务对外访问与启停。
              </div>

              <NGrid :cols="2" :x-gap="12">
                <NGridItem>
                  <NFormItem label="可见性">
                    <NRadioGroup v-model:value="form.visibility" aria-label="可见性">
                      <NRadioButton value="private">私有</NRadioButton>
                      <NRadioButton value="public">公开</NRadioButton>
                    </NRadioGroup>
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="发布状态">
                    <NSwitch v-model:value="form.enabled" aria-label="发布状态">
                      <template #checked>启用</template>
                      <template #unchecked>停用</template>
                    </NSwitch>
                  </NFormItem>
                </NGridItem>
              </NGrid>
            </div>
            </Transition>
          </div>
          </div>
        </NForm>
      </NCard>

      <!-- Right: Live Map Preview -->
      <div class="layer-editor-preview-col gis-stagger-item" style="--stagger-index: 2">
        <div
          v-if="savedLayer"
          class="flex flex-wrap items-center justify-between gap-2"
          data-layer-preview-engine-bar
          :data-active-engine="activeEngine"
          :data-recommended-engine="recommendedEngine"
        >
          <div class="flex flex-wrap items-center gap-2">
            <div class="flex items-center gap-1" role="group" aria-label="三引擎预览切换">
              <NButton
                v-for="option in PREVIEW_ENGINE_OPTIONS"
                :key="option.value"
                size="small"
                :type="activeEngine === option.value ? 'primary' : 'default'"
                :secondary="activeEngine !== option.value"
                :disabled="!engineAvailable(option.value)"
                :title="
                  engineAvailable(option.value)
                    ? option.hint
                    : `${option.hint}（当前图层不支持该引擎）`
                "
                :aria-pressed="activeEngine === option.value"
                :data-preview-engine="option.value"
                :data-engine-disabled="engineAvailable(option.value) ? undefined : 'true'"
                @click="selectEngine(option.value)"
              >
                {{ option.label }}
              </NButton>
            </div>
            <span class="text-[11px] text-slate-400">{{ activeEngineHint }}</span>
          </div>
          <span class="font-mono-code text-[10px] text-slate-500">
            {{ activeEngineStatus }}
          </span>
        </div>
        <div class="layer-preview-stage">
          <MapWorkbench
            v-show="!savedLayer || activeEngine === 'openlayers'"
            ref="mapRef"
            :layers="previewLayers"
            :focus-bbox="currentBbox"
            :enable-feature-info="Boolean(savedLayer && savedLayer.serviceType === 'wms_wmts')"
            height="100%"
          />
          <CesiumWorkbench
            v-if="savedLayer && activeEngine === 'cesium'"
            :layers="sceneLayers"
            :focus-bbox="currentBbox"
            :enable-feature-info="true"
            height="100%"
          />
          <GeologyThreeWorkbench
            v-if="savedLayer && activeEngine === 'three' && hasGeologyThreeLayers"
            :layers="threeLayers"
            :focus-bbox="currentBbox"
            height="100%"
          />
          <ThreeWorkbench
            v-else-if="savedLayer && activeEngine === 'three'"
            :layers="threeLayers"
            :focus-bbox="currentBbox"
            height="100%"
          />
        </div>

        <NAlert v-if="!savedLayer" type="info" :show-icon="true">
          <span class="text-xs">
          请先在左侧填写基础信息并点击「创建图层」，保存后可在此预览图层，并在 OpenLayers / Cesium / Three.js 之间切换；当前图层不支持的引擎会禁用。
          </span>
        </NAlert>

        <NAlert
          v-else-if="activeEngine === 'cesium'"
          type="info"
          :show-icon="true"
        >
          <span v-if="savedLayer.serviceType === 'gravity_field'" class="text-xs">
            Cesium 重力数据预览已启用：支持 RdBu / Turbo / Viridis 色带、值域拉伸、透明度、色标图例、3D 起伏、鼠标点查与时间轴播放。
          </span>
          <span v-else-if="savedLayer.serviceType === 'geology_model'" class="text-xs">
            Cesium 地质模型预览已启用：支持地表半透明查看地下、方案/纯色切换、单层显隐与透明度、垂直爆炸、Z-Scale、钻孔柱与点击查看分层属性。
          </span>
          <span v-else-if="savedLayer.serviceType === 'terrain' || savedLayer.serviceType === '3dtiles'" class="text-xs">
            3D（Cesium）已启用：左键点击白模要素会高亮并弹出横向属性表；地形与 3D Tiles 加载失败时会在场景内给出提示。
          </span>
          <span v-else-if="savedLayer.serviceType === 'wms_wmts' || savedLayer.serviceType === 'wfs'" class="text-xs">
            Cesium 地球模式已启用：当前栅格/矢量图层已叠加至三维地球表面，可与地形、3D Tiles 联合预览。
          </span>
          <span v-else class="text-xs">
            当前服务类型不是 Cesium 专属类型；可手动切换 OpenLayers / Three.js 查看推荐引擎渲染结果。
          </span>
        </NAlert>

        <NAlert
          v-else-if="activeEngine === 'three'"
          type="info"
          :show-icon="true"
        >
          <span v-if="savedLayer.serviceType === 'three_model'" class="text-xs">
            Three.js 模型预览已启用：支持 GLB / GLTF / OBJ / FBX / STL / PLY，可切换网格、坐标轴、线框与自动旋转，支持 glTF 动画与模型统计。
          </span>
          <span v-else-if="savedLayer.serviceType === 'geology_model'" class="text-xs">
            Three.js 地质模型预览已启用：加载地层模型与钻孔柱，支持方案/纯色切换、贴图失败时改用纯色、单层显隐与透明度、垂直爆炸、Z-Scale 与点击查看分层属性。
          </span>
          <span v-else class="text-xs">
            当前服务类型不是 Three.js 模型，请切换到推荐引擎查看。
          </span>
        </NAlert>

        <NAlert
          v-else-if="savedLayer.serviceType === 'mvt'"
          type="info"
          :show-icon="true"
        >
          <span class="text-xs">
            当前为 MVT 矢量瓦片预览，上方 2D 地图会直接渲染矢量瓦片；可点击右上角「复制服务地址」在 MapLibre / QGIS 等客户端使用。
          </span>
        </NAlert>

        <NAlert
          v-else-if="savedLayer.serviceType === 'wfs'"
          type="info"
          :show-icon="true"
        >
          <span class="text-xs">
            WFS 暂不在此渲染，上方地图以虚线标注数据范围，可点击右上角「复制服务地址」在 QGIS 中查看。
          </span>
        </NAlert>

        <NAlert
          v-else-if="
            savedLayer.serviceType === 'gravity_field' ||
            savedLayer.serviceType === 'three_model' ||
            savedLayer.serviceType === 'geology_model'
          "
          type="info"
          :show-icon="true"
        >
          <span class="text-xs">
            当前图层推荐使用 {{ previewEngineLabel(recommendedEngine) }} 引擎预览；可在上方工具栏手动切换。
          </span>
        </NAlert>
      </div>
    </div>

    <NModal
      v-model:show="folderCreateShow"
      preset="card"
      title="新建图层文件夹"
      :style="{ width: 'min(420px, calc(100vw - 24px))' }"
      :mask-closable="!folderCreateSaving"
      :closable="!folderCreateSaving"
      data-testid="layer-folder-create-modal"
    >
      <div class="space-y-2">
        <NInput
          v-model:value="folderCreateName"
          maxlength="120"
          show-count
          clearable
          placeholder="输入文件夹名称，例如：影像图层"
          data-testid="layer-folder-create-name"
          @keydown.enter.prevent="submitFolderCreate"
        />
        <div v-if="datasetFolderName && suggestedLayerFolderName" class="layer-folder-hint">
          已带入当前数据集所在文件夹名称「{{ datasetFolderName }}」，可直接创建同名图层文件夹。
        </div>
        <div v-if="folderCreateError" class="layer-folder-error" role="alert">
          {{ folderCreateError }}
        </div>
      </div>
      <template #footer>
        <div class="flex justify-end gap-2">
          <NButton :disabled="folderCreateSaving" @click="folderCreateShow = false">取消</NButton>
          <NButton
            type="primary"
            :loading="folderCreateSaving"
            data-testid="layer-folder-create-submit"
            @click="submitFolderCreate"
          >
            创建
          </NButton>
        </div>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
/* ===== 视口稳态双栏工作台 ===== */
.layer-editor-shell {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.layer-editor-header {
  flex: 0 0 auto;
}

.layer-editor-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.layer-editor-form-card {
  min-width: 0;
}

.layer-editor-scroll {
  min-width: 0;
}

.layer-editor-preview-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.layer-preview-stage {
  position: relative;
  height: 520px;
  min-width: 0;
}

@media (min-width: 1024px) {
  .layer-editor-shell {
    height: calc(100vh - 104px);
    min-height: 580px;
    overflow: hidden;
  }

  .layer-editor-grid {
    flex: 1 1 auto;
    min-height: 0;
    grid-template-columns: repeat(12, minmax(0, 1fr));
    grid-template-rows: minmax(0, 1fr);
    align-items: stretch;
    overflow: hidden;
  }

  .layer-editor-form-card {
    grid-column: span 5 / span 5;
    height: 100%;
    max-height: 100%;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .layer-editor-form-card :deep(.n-card-content) {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
    max-height: 100%;
    overflow: hidden;
  }

  .layer-editor-form-card :deep(.n-form) {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
    max-height: 100%;
    overflow: hidden;
  }

  .layer-segments {
    flex: 0 0 auto;
  }

  .layer-editor-scroll {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    scrollbar-gutter: stable;
    padding-right: 6px;
    scrollbar-width: thin;
    scrollbar-color: var(--gis-border-strong) transparent;
  }

  .layer-editor-scroll::-webkit-scrollbar {
    width: 6px;
  }

  .layer-editor-scroll::-webkit-scrollbar-track {
    background: transparent;
  }

  .layer-editor-scroll::-webkit-scrollbar-thumb {
    background: rgba(148, 163, 184, 0.55);
    border-radius: 999px;
  }

  .layer-editor-scroll::-webkit-scrollbar-thumb:hover {
    background: rgba(100, 116, 139, 0.8);
  }

  .layer-editor-preview-col {
    grid-column: span 7 / span 7;
    height: 100%;
    min-height: 0;
  }

  .layer-preview-stage {
    flex: 1 1 auto;
    height: auto;
    min-height: 360px;
  }
}

/* ===== 分段导航：① 基础配置 / ② 样式配置（仅 WMS/WMTS） ===== */
.layer-segments {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: 6px;
  margin-bottom: 10px;
  padding: 4px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
}

.layer-segment {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-width: 0;
  padding: 6px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--gis-text-secondary);
  font: inherit;
  text-align: center;
  cursor: pointer;
  transition:
    border-color 160ms ease,
    background 160ms ease,
    color 160ms ease;
}

.layer-segment:hover {
  border-color: var(--gis-border);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.layer-segment:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.layer-segment.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
  box-shadow: inset 0 0 0 1px var(--gis-accent-soft);
}

.layer-segment-title {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.45;
}

.layer-segment.is-active .layer-segment-title {
  color: var(--gis-accent);
}

.layer-segment-desc {
  display: none;
}

.layer-style-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
  margin-bottom: 8px;
}

.layer-style-hint-inline {
  font-size: 11px;
  color: var(--gis-text-muted);
  white-space: nowrap;
}

/* ===== 分段面板与提示 ===== */
.layer-panel {
  padding-top: 2px;
}

.layer-panel-intro {
  margin: 0 0 12px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.65;
}

.layer-panel-intro--tight {
  margin: 3px 0 0;
}

.layer-hint {
  margin-top: -8px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.65;
}

.layer-hint--inline {
  margin-top: 6px;
  margin-bottom: 8px;
}

.layer-folder-hint {
  margin: 0;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}

.layer-folder-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  color: var(--gis-health-warn-text);
  font-size: 11px;
  line-height: 1.6;
}

.layer-style-hint {
  margin-bottom: 8px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.layer-style-off {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 2px;
  padding: 8px 10px;
  border: 1px dashed var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.65;
}

/* ===== ③ 高级选项折叠区 ===== */
.layer-advanced {
  margin-top: 14px;
  padding-top: 0;
}

.layer-advanced-toggle {
  padding: 9px 10px;
}

.layer-advanced-panel {
  padding-bottom: 10px;
}

.layer-advanced-panel :deep(.n-form-item:last-child) {
  margin-bottom: 0;
}

@media (max-width: 420px) {
  .layer-segment-desc {
    display: none;
  }
}
</style>
