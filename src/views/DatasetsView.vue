<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NDescriptions,
  NDescriptionsItem,
  NDrawer,
  NDrawerContent,
  NIcon,
  NInput,
  NPagination,
  NSpace,
  type DataTableColumns,
} from 'naive-ui'
import {
  CloudUploadOutline,
  ConstructOutline,
  CubeOutline,
  EarthOutline,
  EyeOutline,
  ImageOutline,
  InformationCircleOutline,
  LayersOutline,
  MapOutline,
  PlanetOutline,
  PrismOutline,
  PulseOutline,
  RefreshOutline,
  SearchOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { deleteDataset, getDataset, listDatasets } from '@/api/datasets'
import DatasetMetaDetails from '@/components/DatasetMetaDetails.vue'
import DatasetUploadModal from '@/components/DatasetUploadModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import Extrude3dModal from '@/components/Extrude3dModal.vue'
import JsonViewer from '@/components/JsonViewer.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { AssetCategory, DatasetStatus, GisDataset, GisJob } from '@/types/domain'
import { dialog, message } from '@/utils/discrete'
import { parseModel3dMeta } from '@/utils/datasetMeta'
import { formatBbox, formatBytes, formatDateTime } from '@/utils/format'
import { CATEGORY_LABELS, DATASET_CATEGORY_PAGES } from '@/utils/gisMeta'
import type { StudioToolKey } from '@/utils/studioTools'

type StatusChipValue = 'all' | DatasetStatus
type StatusSummary = { all: number; ready: number; processing: number; failed: number }

const route = useRoute()
const router = useRouter()

/**
 * ready 数据集前往「数据工坊」时按类别直达对应加工向导。
 * gravity_field 暂无对应的数据工坊工具，不配置映射（详情中隐藏「去数据工坊」入口）。
 * geology 使用独立的钻孔建模向导（/geo/modeling），不在此映射中。
 */
const WORKSHOP_TOOL_BY_CATEGORY: Partial<Record<AssetCategory, StudioToolKey>> = {
  imagery: 'imagery',
  terrain: 'terrain',
  model_3d: 'model',
  vector: 'extrude',
}

function workshopToolFor(cat: AssetCategory): StudioToolKey | null {
  return WORKSHOP_TOOL_BY_CATEGORY[cat] ?? null
}

/** 当前页面所属资产类型：由 /datasets/{...} 路由 meta 决定（v1.10 起六类）。 */
const category = computed<AssetCategory>(() => {
  const metaCategory = route.meta.category
  if (
    metaCategory === 'vector' ||
    metaCategory === 'imagery' ||
    metaCategory === 'terrain' ||
    metaCategory === 'model_3d' ||
    metaCategory === 'gravity_field' ||
    metaCategory === 'geology'
  ) {
    return metaCategory
  }
  return 'vector'
})

const pageMeta = computed(() => DATASET_CATEGORY_PAGES[category.value])

/**
 * 页面强调文字色：多数类别由 main.css 的 html.light 覆盖；gravity_field（重力数据）
 * 在浅色主题下使用本文件 scoped 样式提供的深色值，避免浅粉在白底上对比度不足。
 */
const CATEGORY_ACCENT_TEXT: Record<AssetCategory, string> = {
  vector: 'text-cyan-300',
  imagery: 'text-amber-300',
  terrain: 'text-emerald-300',
  model_3d: 'text-indigo-300',
  gravity_field: 'dataset-accent--gravity',
  geology: 'text-orange-300',
}

function iconForCategory(cat: AssetCategory) {
  switch (cat) {
    case 'imagery':
      return ImageOutline
    case 'terrain':
      return EarthOutline
    case 'model_3d':
      return CubeOutline
    case 'gravity_field':
      return PlanetOutline
    case 'geology':
      return PrismOutline
    default:
      return MapOutline
  }
}

const pageIcon = computed(() => iconForCategory(category.value))
const pageAccentText = computed(() => CATEGORY_ACCENT_TEXT[category.value])
/** 重力数据图标固定使用青蓝色星球（侧栏、页头与抽屉一致），避免落入红色强调色。 */
const pageIconClass = computed(() =>
  category.value === 'gravity_field'
    ? 'dataset-icon--gravity'
    : [pageMeta.value.accentBg, pageMeta.value.accentBorder, pageAccentText.value],
)

const loading = ref(false)
const items = ref<GisDataset[]>([])
const total = ref(0)
const uploadModalShow = ref(false)
/** 地质模型不走上传统上传弹窗，页面主入口跳转到钻孔建模向导。 */
const GEOLOGY_WIZARD_PATH = '/geo/modeling'

const detailDrawerShow = ref(false)
const detailLoading = ref(false)
const activeDataset = ref<GisDataset | null>(null)
/** 「技术元数据」默认折叠；每次打开详情都重新收起。 */
const techExpandedNames = ref<string[]>([])
const extrudeModalShow = ref(false)
const extrudeDataset = ref<GisDataset | null>(null)

const summary = reactive<StatusSummary>({ all: 0, ready: 0, processing: 0, failed: 0 })
let lastQueryDatasetKey = ''

const query = reactive<{
  page: number
  size: number
  status: DatasetStatus | null
  q: string
}>({
  page: 1,
  size: 10,
  status: null,
  q: '',
})

const statusChips: Array<{
  value: StatusChipValue
  label: string
  dotClass: string
  activeClass: string
}> = [
  {
    value: 'all',
    label: '全部',
    dotClass: 'bg-cyan-300',
    activeClass: 'border-cyan-400/50 bg-cyan-500/10 text-cyan-200',
  },
  {
    value: 'ready',
    label: '就绪',
    dotClass: 'bg-emerald-400',
    activeClass: 'border-emerald-400/50 bg-emerald-500/10 text-emerald-300',
  },
  {
    value: 'processing',
    label: '处理中',
    dotClass: 'bg-sky-400',
    activeClass: 'border-sky-400/50 bg-sky-500/10 text-sky-300',
  },
  {
    value: 'failed',
    label: '失败',
    dotClass: 'bg-rose-400',
    activeClass: 'border-rose-400/50 bg-rose-500/10 text-rose-300',
  },
]

function chipCount(value: StatusChipValue): number {
  switch (value) {
    case 'ready':
      return summary.ready
    case 'processing':
      return summary.processing
    case 'failed':
      return summary.failed
    default:
      return summary.all
  }
}

function isChipActive(value: StatusChipValue): boolean {
  return value === 'all' ? query.status === null : query.status === value
}

const centerCoordText = computed(() => {
  const ds = activeDataset.value
  if (!ds || (ds.centerLng === null && ds.centerLat === null && ds.centerAlt === null)) {
    return '-'
  }
  const lng = ds.centerLng !== null ? ds.centerLng.toFixed(6) : '-'
  const lat = ds.centerLat !== null ? ds.centerLat.toFixed(6) : '-'
  const alt = ds.centerAlt !== null ? ds.centerAlt.toFixed(2) : '-'
  return `lng: ${lng}, lat: ${lat}, alt: ${alt}`
})

/** SRID 展示：优先使用后端解析的 crsName，缺省回退 `EPSG:${srid}`。 */
function sridDisplay(ds: Pick<GisDataset, 'srid' | 'crsName'> | null | undefined): string {
  if (!ds) return '-'
  const crsName = typeof ds.crsName === 'string' ? ds.crsName.trim() : ''
  if (crsName) return crsName
  return ds.srid !== null && ds.srid !== undefined ? `EPSG:${ds.srid}` : '-'
}

const activeCategoryMeta = computed(() =>
  activeDataset.value
    ? DATASET_CATEGORY_PAGES[activeDataset.value.category]
    : DATASET_CATEGORY_PAGES[category.value],
)

const activeAccentText = computed(() =>
  CATEGORY_ACCENT_TEXT[activeDataset.value?.category ?? category.value],
)

const activeCategoryIcon = computed(() =>
  iconForCategory(activeDataset.value?.category ?? category.value),
)
const activeIconClass = computed(() =>
  (activeDataset.value?.category ?? category.value) === 'gravity_field'
    ? 'dataset-icon--gravity'
    : [
        activeCategoryMeta.value.accentBg,
        activeCategoryMeta.value.accentBorder,
        activeAccentText.value,
      ],
)

const activeIsReady = computed(() => activeDataset.value?.status === 'ready')

/** 地质模型详情抽屉的建模向导入口文案：就绪后偏向「重新建模 / 查看向导」，未就绪时直接引导去建模。 */
const activeGeologyWizardLabel = computed(() =>
  activeDataset.value?.status === 'ready' ? '重新建模 / 查看向导' : '前往钻孔建模向导',
)

/** 仅当类别存在对应的数据工坊工具时才展示「去数据工坊」。 */
const activeWorkshopTool = computed<StudioToolKey | null>(() =>
  activeDataset.value ? workshopToolFor(activeDataset.value.category) : null,
)

/** 非 ready 数据集禁用「去数据工坊 / 发布图层 / 生成白模」，并给出可见原因。 */
const activeActionHint = computed(() => {
  const ds = activeDataset.value
  if (!ds || ds.status === 'ready') return ''
  if (ds.category === 'geology') {
    return ds.status === 'processing'
      ? '地质模型构建中（processing），完成后可发布图层；可打开「钻孔建模向导」查看进度或调整参数。'
      : '地质模型构建失败（failed），请打开「钻孔建模向导」重新建模，或通过「提交处理任务」重新处理。'
  }
  const canWorkshop = Boolean(activeWorkshopTool.value)
  return ds.status === 'processing'
    ? canWorkshop
      ? '数据集处理中（processing），就绪后可前往数据工坊加工或发布图层。'
      : '数据集处理中（processing），就绪后可发布图层。'
    : canWorkshop
      ? '数据集处理失败（failed），请先通过「提交处理任务」重新处理，就绪后再加工或发布图层。'
      : '数据集处理失败（failed），请先通过「提交处理任务」重新处理，就绪后再发布图层。'
})

/** 技术元数据折叠区里 artifactKey 的类别说明。 */
const activeArtifactHint = computed(() => {
  switch (activeDataset.value?.category) {
    case 'imagery':
      return '影像 COG 产物键'
    case 'terrain':
      return '地形瓦片前缀 / layer.json'
    case 'model_3d': {
      const kind = parseModel3dMeta(activeDataset.value?.metaJson).kind
      if (kind === 'single_model') return 'Three.js 模型产物（model.glb / manifest.json）'
      if (kind === 'tiles') return '3D Tiles tileset.json'
      return '3D Tiles tileset.json / Three.js 模型产物'
    }
    case 'gravity_field':
      return '重力数据 manifest.json / frames 帧目录'
    case 'geology':
      return '地质模型产物前缀（manifest.json / boreholes.json / strata/*.glb）'
    default:
      return '矢量入库表 / 派生文件键'
  }
})

/** 技术元数据里 JsonViewer 的标题（按类别提示可关注的 metaJson 字段）。 */
const activeMetaViewerTitle = computed(() => {
  switch (activeDataset.value?.category) {
    case 'model_3d':
      return '元数据 metaJson（3D Tiles 打包 / 单体模型统计与动画）'
    case 'gravity_field':
      return '元数据 metaJson（物理量 / 网格 / 历元 / 时间范围）'
    case 'geology':
      return '元数据 metaJson（钻孔数 / 地层数 / 插值参数 / Warning）'
    default:
      return '元数据 metaJson（字段结构 / 波段统计 / 要素数）'
  }
})

/** 窄屏（如 390px）下抽屉占满视口，避免固定 540px 造成横向溢出。 */
const drawerWidth = 'min(540px, 100vw)'

const columns: DataTableColumns<GisDataset> = [
  {
    title: 'ID',
    key: 'id',
    width: 80,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, `#${row.id}`),
  },
  {
    title: '数据集名称',
    key: 'name',
    minWidth: 220,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'button',
        {
          class:
            'bg-transparent border-0 p-0 text-left text-cyan-300 hover:text-cyan-200 font-medium cursor-pointer transition-colors',
          onClick: () => openDetail(row),
        },
        row.name,
      ),
  },
  {
    title: 'SRID',
    key: 'srid',
    width: 150,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'span',
        { class: 'font-mono-code text-xs text-slate-300' },
        sridDisplay(row),
      ),
  },
  {
    title: '状态',
    key: 'status',
    width: 100,
    render: (row) => h(StatusBadge, { kind: 'datasetStatus', value: row.status }),
  },
  {
    title: '更新时间',
    key: 'updatedAt',
    width: 180,
    render: (row) =>
      h(
        'span',
        { class: 'font-mono-code text-xs text-slate-400' },
        formatDateTime(row.updatedAt || row.createdAt),
      ),
  },
  {
    title: '操作',
    key: 'actions',
    width: 340,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 'small' }, () => [
        row.category === 'vector'
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'warning',
                disabled: row.status !== 'ready',
                title:
                  row.status === 'ready'
                    ? '按属性高度挤出生成 3D Tiles 白模'
                    : '仅 ready 状态的矢量数据集可生成白模',
                onClick: () => openExtrudeModal(row),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(CubeOutline) }),
                default: () => '生成白模',
              },
            )
          : null,
        h(
          NButton,
          { size: 'tiny', secondary: true, onClick: () => openDetail(row) },
          {
            icon: () => h(NIcon, null, { default: () => h(EyeOutline) }),
            default: () => '详情',
          },
        ),
        h(
          NButton,
          {
            size: 'tiny',
            secondary: true,
            type: 'info',
            onClick: () => goDatasetJobs(row),
          },
          {
            icon: () => h(NIcon, null, { default: () => h(PulseOutline) }),
            default: () => '任务',
          },
        ),
        h(
          NButton,
          {
            size: 'tiny',
            secondary: true,
            type: 'primary',
            disabled: row.status !== 'ready',
            title: row.status === 'ready' ? '基于该数据集发布图层' : '仅 ready 状态的数据集可发布图层',
            onClick: () => goPublishLayer(row),
          },
          {
            icon: () => h(NIcon, null, { default: () => h(LayersOutline) }),
            default: () => '发布',
          },
        ),
        h(
          NButton,
          { size: 'tiny', quaternary: true, type: 'error', onClick: () => confirmDelete(row) },
          { icon: () => h(NIcon, null, { default: () => h(TrashOutline) }) },
        ),
      ]),
  },
]

let listSeq = 0
async function fetchList() {
  const seq = ++listSeq
  const cat = category.value
  loading.value = true
  try {
    const res = await listDatasets({
      page: query.page,
      size: query.size,
      category: cat,
      status: query.status || undefined,
      q: query.q.trim() || undefined,
    })
    // 路由已切换类别 / 已有更新的筛选请求时丢弃过期响应，避免六类之间串数据
    if (seq !== listSeq || cat !== category.value) return
    items.value = res.list ?? []
    total.value = res.total ?? 0
  } catch {
    // 服务/网络异常由 http 拦截器统一展示错误详情；列表保持空态
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

let summarySeq = 0
async function loadSummary() {
  const seq = ++summarySeq
  const cat = category.value
  const [all, ready, processing, failed] = await Promise.allSettled([
    listDatasets({ page: 1, size: 1, category: cat }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'ready' }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'processing' }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'failed' }),
  ])
  // 路由已切换到其他类型时丢弃过期结果，避免串页统计
  if (seq !== summarySeq || cat !== category.value) return
  const pickTotal = (result: PromiseSettledResult<{ total?: number }>): number =>
    result.status === 'fulfilled' ? result.value.total ?? 0 : 0
  summary.all = pickTotal(all)
  summary.ready = pickTotal(ready)
  summary.processing = pickTotal(processing)
  summary.failed = pickTotal(failed)
}

function handleFilterChange() {
  query.page = 1
  void fetchList()
}

function applyStatusChip(value: StatusChipValue) {
  const nextStatus = value === 'all' ? null : value
  if (query.status === nextStatus) return
  query.status = nextStatus
  handleFilterChange()
}

function refreshAll() {
  void fetchList()
  void loadSummary()
}

async function openDetail(row: GisDataset) {
  activeDataset.value = row
  techExpandedNames.value = []
  detailDrawerShow.value = true
  detailLoading.value = true
  try {
    activeDataset.value = await getDataset(row.id)
  } catch {
    // 保留列表行，真实异常由 http 拦截器统一展示
  } finally {
    detailLoading.value = false
  }
}

function confirmDelete(row: GisDataset) {
  dialog.warning({
    title: '确认删除数据集',
    content: `确定删除数据集「${row.name}」吗？该操作将级联删除关联图层并清理对象存储中的原始/衍生文件，且不可恢复。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      await deleteDataset(row.id)
      message.success('数据集已删除')
      if (detailDrawerShow.value && activeDataset.value?.id === row.id) {
        detailDrawerShow.value = false
      }
      if (items.value.length === 1 && query.page > 1) {
        query.page -= 1
      }
      refreshAll()
    },
  })
}

function handleUploadSuccess() {
  refreshAll()
}

function openExtrudeModal(row: GisDataset) {
  if (row.category !== 'vector') return
  extrudeDataset.value = row
  extrudeModalShow.value = true
  detailDrawerShow.value = false
}

function goWorkshop(dataset: GisDataset) {
  if (dataset.status !== 'ready') return
  const tool = workshopToolFor(dataset.category)
  if (!tool) return
  void router.push({
    path: '/processing',
    query: { tool, datasetId: String(dataset.id) },
  })
}

/** 打开独立的钻孔建模向导（页面主入口，不携带数据集）。 */
function openGeologyWizard() {
  void router.push({ path: GEOLOGY_WIZARD_PATH })
}

/** 从地质模型详情进入建模向导，并携带 datasetId 以便回显数据集/质检结果。 */
function openGeologyWizardFor(dataset: GisDataset) {
  void router.push({ path: GEOLOGY_WIZARD_PATH, query: { datasetId: String(dataset.id) } })
}

function goPublishLayer(dataset: GisDataset) {
  if (dataset.status !== 'ready') return
  void router.push({ path: '/layers/new', query: { datasetId: String(dataset.id) } })
}

function goSubmitTask(dataset: GisDataset) {
  void router.push({
    path: '/jobs',
    query: { datasetId: String(dataset.id), openCreate: '1' },
  })
}

function goDatasetJobs(dataset: GisDataset) {
  void router.push({ path: '/jobs', query: { datasetId: String(dataset.id) } })
}

function handleExtrudeSubmitted(job: GisJob, source: GisDataset) {
  extrudeModalShow.value = false
  const targetId = job?.datasetId ?? null
  // 后端将任务 datasetId 指向派生的 model_3d 目标数据集；任务中心按该数据集筛选即可看到白模任务
  const datasetId = targetId !== null && targetId !== undefined ? targetId : source.id
  void router.push({ path: '/jobs', query: { datasetId: String(datasetId) } })
}

/** 支持从「数据工坊」最近任务携带 ?datasetId= 进入对应数据集页并自动打开详情/发布抽屉。 */
async function openDatasetFromQuery() {
  const raw = route.query.datasetId
  if (typeof raw !== 'string' || !raw.trim()) return
  const id = Number(raw.trim())
  if (!Number.isFinite(id)) return
  const key = `${category.value}:${raw.trim()}`
  if (lastQueryDatasetKey === key) return
  lastQueryDatasetKey = key
  detailLoading.value = true
  try {
    const dataset = await getDataset(id)
    if (dataset.category !== category.value) return
    activeDataset.value = dataset
    techExpandedNames.value = []
    detailDrawerShow.value = true
  } catch {
    // 真实异常由 http 拦截器提示；列表页仍可正常使用
  } finally {
    detailLoading.value = false
  }
}

// 六类数据类型页面共用本组件：路由切换类型时重置筛选并重新加载该类型数据
watch(category, () => {
  query.page = 1
  query.size = 10
  query.status = null
  query.q = ''
  activeDataset.value = null
  techExpandedNames.value = []
  detailDrawerShow.value = false
  uploadModalShow.value = false
  items.value = []
  total.value = 0
  summary.all = 0
  summary.ready = 0
  summary.processing = 0
  summary.failed = 0
  lastQueryDatasetKey = ''
  void fetchList().then(() => openDatasetFromQuery())
  void loadSummary()
})

watch(
  () => route.query.datasetId,
  () => {
    lastQueryDatasetKey = ''
    void fetchList().then(() => openDatasetFromQuery())
  },
)

onMounted(async () => {
  await Promise.all([fetchList(), loadSummary()])
  await openDatasetFromQuery()
})

/** 空态提示：地质模型页面引导到钻孔建模向导，而非上传弹窗。 */
const emptyStateHint = computed(() =>
  category.value === 'geology'
    ? '可切换状态或调整关键词，或点击右上角「钻孔建模」进入建模向导创建'
    : `可切换状态或调整关键词，或点击右上角「上传${pageMeta.value.menuLabel}」创建`,
)
</script>

<template>
  <div class="datasets-view space-y-4" :data-dataset-category="category">
    <!-- 数据类型页头：每个数据类型拥有独立路由与专属说明 -->
    <NCard
      size="small"
      class="hud-card overflow-hidden"
      content-style="padding: 0;"
      data-tour="datasets-hero"
    >
      <div class="relative overflow-hidden px-5 py-5 sm:px-6 sm:py-6">
        <div
          class="pointer-events-none absolute -right-20 -top-24 h-64 w-64 rounded-full opacity-40 blur-3xl"
          :class="pageMeta.accentBg"
        />
        <div
          class="pointer-events-none absolute inset-y-0 right-0 hidden select-none items-center pr-8 lg:flex"
        >
          <span
            class="font-mono-code text-[84px] font-bold leading-none tracking-tighter text-white/[0.035]"
          >
            {{ pageMeta.code }}
          </span>
        </div>

        <div class="relative flex flex-wrap items-start justify-between gap-5">
          <div class="flex min-w-0 items-start gap-4">
            <div
              class="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border"
              :class="pageIconClass"
            >
              <NIcon size="26"><component :is="pageIcon" /></NIcon>
            </div>
            <div class="min-w-0">
              <div
                class="flex flex-wrap items-center gap-2 font-mono-code text-[11px] uppercase tracking-[0.2em]"
              >
                <span :class="pageAccentText">{{ pageMeta.code }}</span>
                <span class="text-slate-600">/</span>
                <span class="normal-case tracking-normal text-slate-500">
                  /datasets/{{ pageMeta.category }}
                </span>
              </div>
              <h2 class="m-0 mt-1.5 text-xl font-semibold text-slate-100">
                {{ pageMeta.title }}
              </h2>
              <p class="m-0 mt-1.5 max-w-2xl text-xs leading-relaxed text-slate-400">
                {{ pageMeta.description }}
              </p>
              <div
                class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono-code text-[11px] text-slate-500"
              >
                <span class="text-slate-600">FILE FORMAT</span>
                <span class="text-slate-600">·</span>
                <span>{{ pageMeta.fileHint }}</span>
              </div>
            </div>
          </div>

          <NSpace align="center">
            <NButton
              v-if="category === 'geology'"
              type="primary"
              data-toolbar-upload
              data-toolbar-modeling
              data-tour="datasets-upload"
              title="进入钻孔建模向导：上传或选择地质数据集，显式选择 SRID 并校验后建模"
              @click="openGeologyWizard"
            >
              <template #icon><NIcon><PrismOutline /></NIcon></template>
              钻孔建模
            </NButton>
            <NButton
              v-else
              type="primary"
              data-toolbar-upload
              data-tour="datasets-upload"
              @click="uploadModalShow = true"
            >
              <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
              上传{{ pageMeta.menuLabel }}
            </NButton>
          </NSpace>
        </div>

        <!-- 唯一筛选栏：状态芯片 + 搜索 + 刷新（已移除与状态芯片重复的状态下拉框） -->
        <div
          class="relative mt-5 flex flex-wrap items-center gap-x-3 gap-y-2.5 border-t border-cyan-500/10 pt-4"
          data-tour="datasets-filters"
        >
          <div
            class="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label="按状态快速筛选"
            data-status-chips
          >
            <button
              v-for="chip in statusChips"
              :key="chip.value"
              type="button"
              :data-status-chip="chip.value"
              class="inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs transition-colors"
              :class="
                isChipActive(chip.value)
                  ? chip.activeClass
                  : 'border-slate-700/80 bg-transparent text-slate-400 hover:border-slate-500 hover:text-slate-200'
              "
              :aria-pressed="isChipActive(chip.value)"
              @click="applyStatusChip(chip.value)"
            >
              <span class="h-1.5 w-1.5 rounded-full" :class="chip.dotClass" />
              {{ chip.label }}
              <span class="font-mono-code tabular-nums opacity-80">{{ chipCount(chip.value) }}</span>
            </button>
          </div>
          <div class="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-2">
            <div class="w-full sm:w-64">
              <NInput
                v-model:value="query.q"
                clearable
                placeholder="按名称搜索"
                class="w-full"
                data-toolbar-search
                @keyup.enter="handleFilterChange"
                @clear="handleFilterChange"
              >
                <template #prefix>
                  <NIcon class="text-slate-400"><SearchOutline /></NIcon>
                </template>
              </NInput>
            </div>
            <NButton secondary data-toolbar-search-btn @click="handleFilterChange">
              <template #icon><NIcon><SearchOutline /></NIcon></template>
              搜索
            </NButton>
            <NButton secondary :loading="loading" data-toolbar-refresh @click="refreshAll">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              刷新
            </NButton>
          </div>
        </div>
      </div>
    </NCard>

    <!-- 数据集列表（筛选统一收敛在页头筛选栏，此处不再重复状态筛选器） -->
    <NCard size="small" class="hud-card" data-tour="datasets-list">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span class="text-sm font-medium text-slate-200">数据集列表</span>
        <span class="font-mono-code text-[11px] text-slate-500">
          {{ CATEGORY_LABELS[category] }} · 当前筛选
          <span class="tabular-nums text-slate-300">{{ total }}</span> 条
        </span>
      </div>

      <div>
        <NDataTable
          :columns="columns"
          :data="items"
          :loading="loading"
          :bordered="false"
          :scroll-x="1070"
          size="small"
        >
          <template #empty>
            <EmptyState
              :text="`暂无${pageMeta.title}`"
              :hint="emptyStateHint"
            />
          </template>
        </NDataTable>
        <div class="datasets-pagination mt-4 flex justify-end">
          <NPagination
            v-model:page="query.page"
            v-model:page-size="query.size"
            :item-count="total"
            :page-sizes="[10, 20, 50, 100]"
            show-size-picker
            show-quick-jumper
            @update:page="fetchList"
            @update:page-size="handleFilterChange"
          />
        </div>
      </div>
    </NCard>

    <DatasetUploadModal
      v-model:show="uploadModalShow"
      :category="category"
      @success="handleUploadSuccess"
    />

    <Extrude3dModal
      v-model:show="extrudeModalShow"
      :dataset="extrudeDataset"
      @submitted="handleExtrudeSubmitted"
    />

    <NDrawer v-model:show="detailDrawerShow" :width="drawerWidth" placement="right">
      <NDrawerContent
        :title="activeDataset ? `数据集详情 · ${activeDataset.name}` : '数据集详情'"
        closable
      >
        <div v-if="activeDataset" class="dataset-detail space-y-4">
          <!-- 第一层：摘要 + 快捷入口（去数据工坊 / 发布图层 / 生成白模） -->
          <section class="dataset-summary" data-detail-summary>
            <div class="flex items-start gap-3">
              <div
                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border"
                :class="activeIconClass"
              >
                <NIcon size="24"><component :is="activeCategoryIcon" /></NIcon>
              </div>
              <div class="min-w-0 flex-1">
                <h3 class="dataset-summary__name">{{ activeDataset.name }}</h3>
                <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <StatusBadge kind="datasetStatus" :value="activeDataset.status" />
                  <StatusBadge kind="category" :value="activeDataset.category" />
                  <span class="font-mono-code text-[11px] text-slate-500">#{{ activeDataset.id }}</span>
                  <span
                    v-if="activeDataset.sourceDatasetId"
                    class="text-[11px] text-slate-500"
                  >
                    · 派生自
                    <span class="font-mono-code">#{{ activeDataset.sourceDatasetId }}</span>
                  </span>
                </div>
              </div>
            </div>

            <div class="dataset-facts">
              <div class="dataset-fact">
                <span class="dataset-fact__label">SRID</span>
                <span class="dataset-fact__value font-mono-code">
                  {{ sridDisplay(activeDataset) }}
                </span>
              </div>
              <div class="dataset-fact">
                <span class="dataset-fact__label">原始文件大小</span>
                <span class="dataset-fact__value font-mono-code">
                  {{
                    activeDataset.fileSizeBytes !== null && activeDataset.fileSizeBytes !== undefined
                      ? formatBytes(activeDataset.fileSizeBytes)
                      : '-'
                  }}
                </span>
              </div>
              <div class="dataset-fact">
                <span class="dataset-fact__label">更新时间</span>
                <span class="dataset-fact__value font-mono-code">
                  {{ formatDateTime(activeDataset.updatedAt || activeDataset.createdAt) }}
                </span>
              </div>
            </div>

            <div v-if="activeActionHint" class="dataset-ready-hint" role="status" data-ready-hint>
              <NIcon size="14"><InformationCircleOutline /></NIcon>
              <span>{{ activeActionHint }}</span>
            </div>

            <div class="dataset-quick-actions">
              <NButton
                v-if="activeDataset.category === 'geology'"
                type="primary"
                :title="
                  activeIsReady
                    ? '打开钻孔建模向导，可调整插值参数重新建模或查看质检结果'
                    : '打开钻孔建模向导，完成 SRID 选择、质检与建模'
                "
                data-detail-action="geology-wizard"
                @click="openGeologyWizardFor(activeDataset)"
              >
                <template #icon><NIcon><PrismOutline /></NIcon></template>
                {{ activeGeologyWizardLabel }}
              </NButton>
              <NButton
                v-if="activeWorkshopTool"
                type="primary"
                :disabled="!activeIsReady"
                :title="activeIsReady ? '前往数据工坊，自动带入当前数据集' : activeActionHint"
                data-detail-action="workshop"
                @click="goWorkshop(activeDataset)"
              >
                <template #icon><NIcon><ConstructOutline /></NIcon></template>
                去数据工坊
              </NButton>
              <NButton
                type="primary"
                secondary
                :disabled="!activeIsReady"
                :title="activeIsReady ? '基于当前数据集发布图层' : activeActionHint"
                data-detail-action="publish"
                @click="goPublishLayer(activeDataset)"
              >
                <template #icon><NIcon><LayersOutline /></NIcon></template>
                发布图层
              </NButton>
              <NButton
                v-if="activeDataset.category === 'vector'"
                type="warning"
                secondary
                :disabled="!activeIsReady"
                :title="
                  activeIsReady
                    ? '按属性高度挤出生成 3D Tiles 白模'
                    : '仅 ready 状态的矢量数据集可生成白模'
                "
                data-detail-action="extrude"
                @click="openExtrudeModal(activeDataset)"
              >
                <template #icon><NIcon><CubeOutline /></NIcon></template>
                生成白模
              </NButton>
            </div>

            <div class="dataset-more-actions">
              <NButton
                size="small"
                type="info"
                secondary
                :title="activeIsReady ? '在任务中心选择算子提交处理任务' : '重新提交处理任务'"
                data-detail-action="submit-task"
                @click="goSubmitTask(activeDataset)"
              >
                <template #icon><NIcon><PulseOutline /></NIcon></template>
                提交处理任务
              </NButton>
              <NButton
                size="small"
                secondary
                data-detail-action="jobs"
                @click="goDatasetJobs(activeDataset)"
              >
                <template #icon><NIcon><PulseOutline /></NIcon></template>
                查看任务
              </NButton>
            </div>
          </section>

          <!-- 扩展元数据摘要（model_3d 自适应 3D Tiles / 单体模型；gravity_field 重力数据；geology 钻孔地质模型）：来自 metaJson，字段缺失显示 — -->
          <DatasetMetaDetails
            v-if="
              activeDataset.category === 'model_3d' ||
              activeDataset.category === 'gravity_field' ||
              activeDataset.category === 'geology'
            "
            :category="activeDataset.category"
            :meta-json="activeDataset.metaJson"
          />

          <!-- 第二层：基本信息（常显） -->
          <section>
            <div class="dataset-section-title">基本信息</div>
            <NDescriptions bordered :column="1" label-placement="left" size="small">
              <NDescriptionsItem label="ID">
                <span class="font-mono-code">{{ activeDataset.id }}</span>
              </NDescriptionsItem>
              <NDescriptionsItem label="类别 category">
                <StatusBadge kind="category" :value="activeDataset.category" />
              </NDescriptionsItem>
              <NDescriptionsItem label="状态">
                <StatusBadge kind="datasetStatus" :value="activeDataset.status" />
              </NDescriptionsItem>
              <NDescriptionsItem label="源数据集 sourceDatasetId">
                <template v-if="activeDataset.sourceDatasetId">
                  <span class="font-mono-code text-xs">#{{ activeDataset.sourceDatasetId }}</span>
                  <span class="ml-2 text-[11px] text-slate-400">派生来源（clip / buffer / 白模产物）</span>
                </template>
                <span v-else class="text-slate-400">-（原始数据集）</span>
              </NDescriptionsItem>
              <NDescriptionsItem label="原始文件大小 fileSizeBytes">
                <template v-if="activeDataset.fileSizeBytes !== null && activeDataset.fileSizeBytes !== undefined">
                  <span class="font-mono-code text-xs">{{ formatBytes(activeDataset.fileSizeBytes) }}</span>
                  <span class="ml-2 font-mono-code text-[11px] text-slate-400">
                    {{ activeDataset.fileSizeBytes.toLocaleString() }} 字节
                  </span>
                </template>
                <span v-else class="text-slate-400">-</span>
              </NDescriptionsItem>
              <NDescriptionsItem label="SRID">
                <span class="font-mono-code">
                  {{ sridDisplay(activeDataset) }}
                </span>
              </NDescriptionsItem>
              <NDescriptionsItem label="范围 BBOX">
                <span class="font-mono-code text-xs">{{ formatBbox(activeDataset.bbox) }}</span>
              </NDescriptionsItem>
              <NDescriptionsItem label="三维定位中心">
                <span class="font-mono-code text-xs">{{ centerCoordText }}</span>
              </NDescriptionsItem>
              <NDescriptionsItem label="创建时间">
                {{ formatDateTime(activeDataset.createdAt) }}
              </NDescriptionsItem>
              <NDescriptionsItem label="更新时间">
                {{ formatDateTime(activeDataset.updatedAt) }}
              </NDescriptionsItem>
            </NDescriptions>
          </section>

          <!-- 第三层：技术元数据（默认折叠；展开后可查看 rawKey / artifactKey / tableName / metaJson） -->
          <section>
            <NCollapse
              v-model:expanded-names="techExpandedNames"
              arrow-placement="right"
              class="dataset-tech-collapse"
              data-technical-collapse
            >
              <NCollapseItem name="technical" title="技术元数据">
                <template #header-extra>
                  <span class="hidden font-mono-code text-[10px] text-slate-500 sm:inline">
                    rawKey / artifactKey / tableName / metaJson
                  </span>
                </template>
                <div class="space-y-3" data-technical-meta>
                  <NDescriptions bordered :column="1" label-placement="left" size="small">
                    <NDescriptionsItem label="rawKey">
                      <span class="font-mono-code text-xs break-all">{{ activeDataset.rawKey || '-' }}</span>
                    </NDescriptionsItem>
                    <NDescriptionsItem label="artifactKey">
                      <div class="space-y-0.5">
                        <div class="font-mono-code text-xs break-all">
                          {{ activeDataset.artifactKey || '-' }}
                        </div>
                        <div class="text-[11px] text-slate-400">{{ activeArtifactHint }}</div>
                      </div>
                    </NDescriptionsItem>
                    <NDescriptionsItem label="PostGIS 表名 tableName">
                      <span class="font-mono-code text-xs break-all">
                        {{ activeDataset.tableName || '-' }}
                      </span>
                    </NDescriptionsItem>
                  </NDescriptions>

                  <JsonViewer
                    :title="activeMetaViewerTitle"
                    :value="activeDataset.metaJson"
                    max-height="320px"
                  />
                </div>
              </NCollapseItem>
            </NCollapse>
          </section>
        </div>
        <div v-else-if="detailLoading" class="text-sm text-slate-500">加载中...</div>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>

<style scoped>
.datasets-view {
  min-width: 0;
  max-width: 100%;
}

/* 窄屏下分页器允许自身横向滚动，避免撑破页面宽度 */
.datasets-pagination {
  max-width: 100%;
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 2px;
}

/* 新类别强调色：浅色主题下使用更深的文字色，保证白底对比度 */
.dataset-accent--gravity {
  color: #fb7185;
}

:global(html.light .dataset-accent--gravity) {
  color: #be123c;
}

/* 重力数据图标：侧栏、页头、抽屉统一青蓝色星球，不使用红色图标 */
.dataset-icon--gravity {
  color: #67e8f9;
  background: rgba(34, 211, 238, 0.13);
  border-color: rgba(34, 211, 238, 0.42);
}

:global(html.light .dataset-icon--gravity) {
  color: #0e7490;
  background: rgba(8, 145, 178, 0.1);
  border-color: rgba(8, 145, 178, 0.42);
}

.dataset-summary {
  padding: 14px;
  border: 1px solid var(--gis-border);
  border-radius: 12px;
  background: linear-gradient(180deg, var(--gis-card-elevated) 0%, var(--gis-card) 100%);
  box-shadow: 0 10px 26px -24px rgba(0, 0, 0, 0.7);
}

.dataset-summary__name {
  margin: 0;
  color: var(--gis-text);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.dataset-facts {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 0.8fr) minmax(0, 1.4fr);
  gap: 8px;
  margin-top: 12px;
}

.dataset-fact {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 7px 9px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card);
}

.dataset-fact__label {
  color: var(--gis-text-secondary);
  font-size: 10px;
  line-height: 1.3;
  letter-spacing: 0.04em;
}

.dataset-fact__value {
  color: var(--gis-text);
  font-size: 11.5px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.dataset-ready-hint {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 10px;
  padding: 7px 9px;
  border: 1px solid var(--gis-health-warn-border);
  border-radius: 8px;
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
  font-size: 11.5px;
  line-height: 1.6;
}

.dataset-ready-hint :deep(.n-icon) {
  flex: none;
  margin-top: 2px;
}

.dataset-quick-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.dataset-more-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--gis-border);
}

.dataset-section-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 8px;
  color: var(--gis-text-secondary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.dataset-section-title::before {
  content: '';
  width: 3px;
  height: 11px;
  border-radius: 2px;
  background: var(--gis-accent);
}

.dataset-tech-collapse {
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
}

.dataset-tech-collapse :deep(.n-collapse-item) {
  margin: 0;
}

.dataset-tech-collapse :deep(.n-collapse-item__header) {
  padding: 11px 12px;
  font-size: 13px;
}

.dataset-tech-collapse :deep(.n-collapse-item__content-inner) {
  padding: 0 12px 12px;
}

@media (max-width: 520px) {
  .dataset-facts {
    grid-template-columns: 1fr;
  }
}
</style>
