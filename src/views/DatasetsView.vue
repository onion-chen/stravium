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
  NDropdown,
  NIcon,
  NInput,
  NPagination,
  NSpace,
  NSwitch,
  type DataTableRowKey,
  type DataTableColumns,
  type DropdownOption,
} from 'naive-ui'
import {
  ChevronDownOutline,
  ChevronForwardOutline,
  CloudUploadOutline,
  ConstructOutline,
  CubeOutline,
  DownloadOutline,
  EarthOutline,
  EyeOutline,
  FolderOpenOutline,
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
import {
  deleteDataset,
  downloadDatasetBlob,
  getDataset,
  getDatasetDownloadUrl,
  listDatasets,
  moveDatasets,
} from '@/api/datasets'
import { fetchFolderTree } from '@/api/folders'
import DatasetMetaDetails from '@/components/DatasetMetaDetails.vue'
import DatasetUploadModal from '@/components/DatasetUploadModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import Extrude3dModal from '@/components/Extrude3dModal.vue'
import FolderMoveModal from '@/components/FolderMoveModal.vue'
import FolderTreePanel from '@/components/FolderTreePanel.vue'
import JsonViewer from '@/components/JsonViewer.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import KineticNumber from '@/components/kinetic/KineticNumber.vue'
import type {
  AssetCategory,
  DatasetDownloadType,
  DatasetStatus,
  GisDataset,
  GisFolderTreeResponse,
  GisJob,
} from '@/types/domain'
import { ApiError } from '@/types/api'
import { dialog, message } from '@/utils/discrete'
import {
  datasetCanDownload,
  datasetCanDownloadRaw,
  datasetHasSingleFileArtifact,
  detectDownloadBlobError,
  inferDatasetDownloadFilename,
  isDirectDownloadUrl,
  probeDirectDownload,
  triggerBlobDownload,
  triggerDirectDownload,
} from '@/utils/datasetDownload'
import { parseModel3dMeta } from '@/utils/datasetMeta'
import { formatBbox, formatBytes, formatDateTime } from '@/utils/format'
import {
  buildFolderBreadcrumbs,
  findFolderPath,
  selectedFolderName,
} from '@/utils/folders'
import {
  CATEGORY_LABELS,
  DATASET_CATEGORY_PAGES,
  GEOLOGY_WORKSPACE_ROUTES,
} from '@/utils/gisMeta'

type StatusChipValue = 'all' | DatasetStatus
type StatusSummary = { all: number; ready: number; processing: number; failed: number }

const route = useRoute()
const router = useRouter()

/**
 * ready 数据集前往「数据工坊」时按类别直达对应的单职责工具：
 * /toolbox?tool=<工具编码>&datasetId=<数据集 ID>，由数据工坊自动打开该工具的任务抽屉并回显数据集。
 * gravity_field 暂无对应的数据工坊工具，不配置映射（详情中隐藏「去数据工坊」入口）。
 * geology 使用地质模型工作区内的地质建模页签（/datasets/geology/modeling），不在此映射中。
 */
const WORKSHOP_TOOL_BY_CATEGORY: Partial<Record<AssetCategory, string>> = {
  imagery: 'toolbox_imagery_tiles',
  terrain: 'toolbox_terrain_tiles',
  model_3d: 'toolbox_model_to_3dtiles',
  vector: 'toolbox_white_model_3dtiles',
}

function workshopToolFor(cat: AssetCategory): string | null {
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
/** 逻辑文件夹目录（dataset 作用域，跨资产类别共用）。 */
const folderTree = ref<GisFolderTreeResponse | null>(null)
const folderLoading = ref(false)
const folderError = ref('')
/** null=全部，0=未分类，正整数=具体文件夹。 */
const selectedFolderId = ref<number | null>(null)
const includeSubfolders = ref(false)
const checkedRowKeys = ref<DataTableRowKey[]>([])
const batchMoveModalShow = ref(false)
const batchMoving = ref(false)
/** 地质模型不走上传统上传弹窗，页面主入口跳转到地质建模。 */
const GEOLOGY_WIZARD_PATH = GEOLOGY_WORKSPACE_ROUTES.modeling

const detailDrawerShow = ref(false)
const detailLoading = ref(false)
const activeDataset = ref<GisDataset | null>(null)
/** 「技术元数据」默认折叠；每次打开详情都重新收起。 */
const techExpandedNames = ref<string[]>([])
const extrudeModalShow = ref(false)
const extrudeDataset = ref<GisDataset | null>(null)

const summary = reactive<StatusSummary>({ all: 0, ready: 0, processing: 0, failed: 0 })
let lastQueryDatasetKey = ''
let folderSeq = 0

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

const folderBreadcrumbs = computed(() =>
  buildFolderBreadcrumbs(folderTree.value, selectedFolderId.value),
)

/** 「包含子目录」仅在选中具体文件夹时可用；全部/未分类下固定关闭。 */
const includeSubfoldersDisabled = computed(
  () => selectedFolderId.value === null || selectedFolderId.value === 0,
)

/** 上传默认归属当前选中的 dataset 文件夹；全部/未分类时落入未分类根目录。 */
const uploadFolderId = computed<number | null>(() =>
  selectedFolderId.value !== null && selectedFolderId.value > 0
    ? selectedFolderId.value
    : null,
)

const uploadFolderName = computed(() => {
  const selection = selectedFolderId.value
  if (selection === null || selection === 0) return '未分类'
  return selectedFolderName(folderTree.value, selection) || `文件夹 #${selection}`
})

const selectedDatasetIds = computed<number[]>(() =>
  checkedRowKeys.value
    .map((key) => Number(key))
    .filter((id) => Number.isFinite(id)),
)

const batchMoveDescription = computed(
  () =>
    `把已选的 ${selectedDatasetIds.value.length} 个数据集移到目标文件夹，原文件不受影响。`,
)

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

/** 地质模型详情抽屉的建模入口文案：就绪后偏向「重新建模」，未就绪时直接引导去建模。 */
const activeGeologyWizardLabel = computed(() =>
  activeDataset.value?.status === 'ready' ? '重新建模' : '前往地质建模',
)

/** 仅当类别存在对应的数据工坊工具时才展示「去数据工坊」。 */
const activeWorkshopTool = computed<string | null>(() =>
  activeDataset.value ? workshopToolFor(activeDataset.value.category) : null,
)

/** 非 ready 数据集禁用「去数据工坊 / 发布图层 / 生成白模」，并给出可见原因。 */
const activeActionHint = computed(() => {
  const ds = activeDataset.value
  if (!ds || ds.status === 'ready') return ''
  if (ds.category === 'geology') {
    return ds.status === 'processing'
      ? '地质模型构建中（processing），完成后可发布图层；可打开「地质建模」查看进度或调整参数。'
      : '地质模型构建失败（failed），请打开「地质建模」重新建模，或通过「提交处理任务」重新处理。'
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

/* ---------------- 数据集文件下载（v1.15） ---------------- */

/** 正在下载的任务键：`${datasetId}:${raw|artifact}`；同数据集同类型防重复点击。 */
const downloading = reactive<Record<string, boolean>>({})

function downloadKey(id: number, type: DatasetDownloadType): string {
  return `${id}:${type}`
}

function isDownloading(id: number, type: DatasetDownloadType): boolean {
  return Boolean(downloading[downloadKey(id, type)])
}

function isAnyDownloading(id: number): boolean {
  return isDownloading(id, 'raw') || isDownloading(id, 'artifact')
}

function downloadErrorText(err: unknown, fallback = '下载失败，请稍后重试'): string {
  if (err instanceof ApiError && err.message) return err.message
  if (err instanceof Error && err.message) return err.message
  return fallback
}

const downloadOptionIcon = () => h(NIcon, null, { default: () => h(DownloadOutline) })

/** 单文件处理结果可选「原始文件 / 处理结果」，普通数据集只有原始文件。 */
function downloadMenuOptions(dataset: GisDataset): DropdownOption[] {
  const busy = isAnyDownloading(dataset.id)
  return [
    {
      key: 'raw',
      label: '下载原始文件',
      icon: downloadOptionIcon,
      disabled: busy || !datasetCanDownloadRaw(dataset),
    },
    {
      key: 'artifact',
      label: '下载处理结果',
      icon: downloadOptionIcon,
      disabled: busy || !datasetHasSingleFileArtifact(dataset),
    },
  ]
}

function downloadButtonTitle(dataset: GisDataset): string {
  if (!datasetCanDownload(dataset)) return '该数据集暂无可下载的文件'
  if (datasetHasSingleFileArtifact(dataset)) return '下载原始文件或处理结果'
  return datasetCanDownloadRaw(dataset) ? '下载原始文件' : '下载处理结果'
}

/** download-url 返回 4xx 时不再回退（错误已明确）；网络异常、5xx 或限流可回退代理下载。 */
function shouldFallbackToBlob(err: unknown): boolean {
  if (err instanceof ApiError) {
    const status = err.httpStatus
    return status === undefined || status === null || status >= 500 || status === 408 || status === 429
  }
  return true
}

function handleDownloadSelect(dataset: GisDataset, key: string | number): void {
  if (key === 'raw' || key === 'artifact') void handleDownload(dataset, key)
}

function handleDetailDownloadSelect(key: string | number): void {
  if (activeDataset.value) handleDownloadSelect(activeDataset.value, key)
}

/**
 * 下载数据集文件：
 * 1) 先取 download-url：presigned 且为合法 http(s) 直链时，先 Range 探活；可访问则锚点直链下载；
 * 2) proxy、直链无效/不可达、download-url 网络或 5xx/408/429 异常时，回退 `/download` 流式 Blob 保存；
 *    download-url 明确返回 4xx 时直接提示后端错误，不再回退。
 * 两条路径共享 loading，失败时给出一次明确提示，成功后提示已开始下载。
 */
async function handleDownload(dataset: GisDataset, type: DatasetDownloadType): Promise<void> {
  const key = downloadKey(dataset.id, type)
  if (isAnyDownloading(dataset.id)) return
  if (type === 'raw' && !datasetCanDownloadRaw(dataset)) return
  if (type === 'artifact' && !datasetHasSingleFileArtifact(dataset)) return

  downloading[key] = true
  let firstError: unknown = null
  let fallbackAllowed = true
  let filename = inferDatasetDownloadFilename(dataset, type)
  try {
    try {
      const info = await getDatasetDownloadUrl(dataset.id, type)
      const serverFilename = typeof info?.filename === 'string' ? info.filename.trim() : ''
      if (serverFilename) filename = serverFilename
      if (info?.mode === 'presigned' && isDirectDownloadUrl(info.downloadUrl)) {
        // 直链可用性先探活（Range 0-0）；对象缺失 / 过期 / 无 CORS 时回退代理 Blob，
        // 避免浏览器直接跳到对象存储错误页而丢失控制台。
        if (await probeDirectDownload(info.downloadUrl)) {
          triggerDirectDownload(info.downloadUrl, filename)
          message.success('已开始下载')
          return
        }
      }
    } catch (err) {
      // 保留首次（download-url）错误：它通常比代理下载的状态码错误更具体
      firstError = err instanceof ApiError ? err : null
      fallbackAllowed = shouldFallbackToBlob(err)
    }

    if (!fallbackAllowed) {
      message.error(downloadErrorText(firstError))
      return
    }

    try {
      const blob = await downloadDatasetBlob(dataset.id, type)
      if (!(blob instanceof Blob) || blob.size === 0) {
        throw new Error('下载文件为空，请稍后重试')
      }
      const blobErrorMessage = await detectDownloadBlobError(blob)
      if (blobErrorMessage) throw new Error(blobErrorMessage)
      triggerBlobDownload(blob, filename)
      message.success('已开始下载')
    } catch (fallbackError) {
      message.error(downloadErrorText(firstError ?? fallbackError))
    }
  } finally {
    delete downloading[key]
  }
}

const activeHasSingleFileArtifact = computed(() =>
  activeDataset.value ? datasetHasSingleFileArtifact(activeDataset.value) : false,
)
const activeCanDownload = computed(() =>
  activeDataset.value ? datasetCanDownload(activeDataset.value) : false,
)
const activeIsDownloading = computed(() =>
  activeDataset.value ? isAnyDownloading(activeDataset.value.id) : false,
)
const activeDownloadTitle = computed(() =>
  activeDataset.value ? downloadButtonTitle(activeDataset.value) : '下载数据集文件',
)
const detailDownloadOptions = computed<DropdownOption[]>(() =>
  activeDataset.value ? downloadMenuOptions(activeDataset.value) : [],
)

function renderDatasetDownloadAction(row: GisDataset) {
  const hasArtifact = datasetHasSingleFileArtifact(row)
  const canDownload = datasetCanDownload(row)
  const loading = isAnyDownloading(row.id)
  const button = h(
    NButton,
    {
      size: 'tiny',
      secondary: true,
      loading,
      disabled: !canDownload || loading,
      title: downloadButtonTitle(row),
      'data-dataset-download': String(row.id),
      'data-download-has-artifact': hasArtifact ? 'true' : 'false',
      onClick: hasArtifact ? undefined : () => void handleDownload(row, 'raw'),
    },
    {
      icon: () => h(NIcon, null, { default: () => h(DownloadOutline) }),
      default: () =>
        hasArtifact
          ? h('span', { class: 'inline-flex items-center gap-0.5' }, [
              '下载',
              h(NIcon, { size: 11 }, { default: () => h(ChevronDownOutline) }),
            ])
          : '下载',
    },
  )
  if (!hasArtifact) return button
  return h(
    NDropdown,
    {
      trigger: 'click',
      placement: 'bottom-end',
      options: downloadMenuOptions(row),
      onSelect: (key: string | number) => handleDownloadSelect(row, key),
    },
    { default: () => button },
  )
}

const columns: DataTableColumns<GisDataset> = [
  {
    type: 'selection',
    width: 42,
    fixed: 'left',
  },
  {
    title: 'ID',
    key: 'id',
    width: 68,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, `#${row.id}`),
  },
  {
    title: '数据集名称',
    key: 'name',
    minWidth: 180,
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
    title: '所属目录',
    key: 'folderName',
    width: 100,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'span',
        {
          class: row.folderName ? 'text-xs text-slate-300' : 'text-xs text-slate-500',
          'data-dataset-folder': row.folderName || '未分类',
        },
        row.folderName || '未分类',
      ),
  },
  {
    title: '状态',
    key: 'status',
    width: 88,
    render: (row) => h(StatusBadge, { kind: 'datasetStatus', value: row.status }),
  },
  {
    title: 'SRID',
    key: 'srid',
    width: 140,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'span',
        { class: 'font-mono-code text-xs text-slate-300' },
        sridDisplay(row),
      ),
  },
  {
    title: '更新时间',
    key: 'updatedAt',
    width: 164,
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
    width: 432,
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
        renderDatasetDownloadAction(row),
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

/** 目录筛选参数：folderId=0 必须显式传递（未分类）；全部目录缺省不传。 */
function currentFolderParams(): { folderId?: number; includeSubfolders?: boolean } {
  const selection = selectedFolderId.value
  if (selection === null) return {}
  if (selection === 0) return { folderId: 0 }
  return { folderId: selection, includeSubfolders: includeSubfolders.value }
}

function datasetRowKey(row: GisDataset): number {
  return row.id
}

let listSeq = 0
async function fetchList() {
  const seq = ++listSeq
  const cat = category.value
  const folderParams = currentFolderParams()
  const folderKey = JSON.stringify(folderParams)
  checkedRowKeys.value = []
  loading.value = true
  try {
    const res = await listDatasets({
      page: query.page,
      size: query.size,
      category: cat,
      status: query.status || undefined,
      q: query.q.trim() || undefined,
      ...folderParams,
    })
    // 路由已切换类别 / 目录 / 已有更新的筛选请求时丢弃过期响应，避免六类之间串数据
    if (
      seq !== listSeq ||
      cat !== category.value ||
      folderKey !== JSON.stringify(currentFolderParams())
    ) {
      return
    }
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
  const folderParams = currentFolderParams()
  const folderKey = JSON.stringify(folderParams)
  const [all, ready, processing, failed] = await Promise.allSettled([
    listDatasets({ page: 1, size: 1, category: cat, ...folderParams }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'ready', ...folderParams }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'processing', ...folderParams }),
    listDatasets({ page: 1, size: 1, category: cat, status: 'failed', ...folderParams }),
  ])
  // 路由已切换类别或目录时丢弃过期结果，避免串页统计
  if (
    seq !== summarySeq ||
    cat !== category.value ||
    folderKey !== JSON.stringify(currentFolderParams())
  ) {
    return
  }
  const pickTotal = (result: PromiseSettledResult<{ total?: number }>): number =>
    result.status === 'fulfilled' ? result.value.total ?? 0 : 0
  summary.all = pickTotal(all)
  summary.ready = pickTotal(ready)
  summary.processing = pickTotal(processing)
  summary.failed = pickTotal(failed)
}

async function loadFolders() {
  const seq = ++folderSeq
  folderLoading.value = true
  folderError.value = ''
  try {
    const res = await fetchFolderTree('dataset')
    if (seq !== folderSeq) return
    folderTree.value = res
  } catch {
    if (seq !== folderSeq) return
    // 具体错误由 http 拦截器提示；目录面板展示可重试状态，不阻塞列表
    folderError.value = '目录加载失败，请稍后重试'
  } finally {
    if (seq === folderSeq) folderLoading.value = false
  }
}

function handleFilterChange() {
  query.page = 1
  checkedRowKeys.value = []
  void fetchList()
}

function handleFolderSelect(id: number | null) {
  if (selectedFolderId.value === id) return
  selectedFolderId.value = id
  // 每次切换目录都将「包含子目录」复位为默认关闭
  includeSubfolders.value = false
  query.page = 1
  checkedRowKeys.value = []
  void fetchList()
  void loadSummary()
}

function handleIncludeSubfoldersChange(value: boolean) {
  if (includeSubfoldersDisabled.value) return
  if (includeSubfolders.value === value) return
  includeSubfolders.value = value
  query.page = 1
  checkedRowKeys.value = []
  void fetchList()
  void loadSummary()
}

async function handleFoldersChanged() {
  await loadFolders()
  const selection = selectedFolderId.value
  if (
    selection !== null &&
    selection > 0 &&
    findFolderPath(folderTree.value?.tree, selection).length === 0
  ) {
    // 当前目录已被删除或移出可见树：回退「全部」
    selectedFolderId.value = null
    includeSubfolders.value = false
    query.page = 1
  }
  // 目录 mutate 后重新拉取列表与状态统计（子目录移动可能影响 includeSubfolders 结果）
  void fetchList()
  void loadSummary()
}

function handleCheckedRowKeysChange(keys: DataTableRowKey[]) {
  checkedRowKeys.value = keys
}

function openBatchMove() {
  if (selectedDatasetIds.value.length === 0) return
  batchMoveModalShow.value = true
}

async function handleBatchMoveConfirm(targetFolderId: number | null) {
  const ids = selectedDatasetIds.value
  if (ids.length === 0 || batchMoving.value) {
    batchMoveModalShow.value = false
    return
  }
  batchMoving.value = true
  try {
    const res = await moveDatasets(ids, targetFolderId)
    message.success(`已移动 ${res?.moved ?? ids.length} 个数据集`)
    batchMoveModalShow.value = false
    checkedRowKeys.value = []
    await Promise.all([loadFolders(), fetchList(), loadSummary()])
    if (items.value.length === 0 && query.page > 1) {
      // 整页数据集被移走后回退到最后一个有效页（当前目录已无数据则回第 1 页）
      query.page = Math.max(1, Math.ceil(total.value / query.size))
      await fetchList()
    }
  } catch {
    // 错误提示由 http 拦截器统一展示；保留弹窗供用户重试或取消
  } finally {
    batchMoving.value = false
  }
}

function refreshAll() {
  void fetchList()
  void loadSummary()
  void loadFolders()
}

function applyStatusChip(value: StatusChipValue) {
  const nextStatus = value === 'all' ? null : value
  if (query.status === nextStatus) return
  query.status = nextStatus
  handleFilterChange()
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
    path: '/toolbox',
    query: { tool, datasetId: String(dataset.id) },
  })
}

/** 打开地质模型工作区内的地质建模页签（页面主入口，不携带数据集）。 */
function openGeologyWizard() {
  void router.push({
    path: GEOLOGY_WIZARD_PATH,
    query: uploadFolderId.value ? { folderId: String(uploadFolderId.value) } : undefined,
  })
}

/** 从地质模型详情进入同一工作区的建模向导，并携带 datasetId 以便回显数据集/质检结果。 */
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
  batchMoveModalShow.value = false
  checkedRowKeys.value = []
  selectedFolderId.value = null
  includeSubfolders.value = false
  folderTree.value = null
  folderError.value = ''
  items.value = []
  total.value = 0
  summary.all = 0
  summary.ready = 0
  summary.processing = 0
  summary.failed = 0
  lastQueryDatasetKey = ''
  void fetchList().then(() => openDatasetFromQuery())
  void loadSummary()
  void loadFolders()
})

watch(
  () => route.query.datasetId,
  () => {
    lastQueryDatasetKey = ''
    void fetchList().then(() => openDatasetFromQuery())
  },
)

onMounted(async () => {
  await Promise.all([fetchList(), loadSummary(), loadFolders()])
  await openDatasetFromQuery()
})

/** 空态提示：地质模型页面引导到地质建模，而非上传弹窗。 */
const emptyStateHint = computed(() => {
  if (selectedFolderId.value !== null) {
    const includeHint = selectedFolderId.value > 0 ? '、开启「包含子目录」' : ''
    return `当前文件夹暂无${pageMeta.value.title}；可切换文件夹${includeHint}或调整筛选条件后重试`
  }
  return category.value === 'geology'
    ? '可切换状态或调整关键词，或点击右上角「地质建模」创建地质模型'
    : `可切换状态或调整关键词，或点击右上角「上传${pageMeta.value.menuLabel}」创建`
})
</script>

<template>
  <div class="datasets-view space-y-4" :data-dataset-category="category">
    <!-- 数据类型页头：每个数据类型拥有独立路由与专属说明 -->
    <NCard
      size="small"
      class="hud-card gis-stagger-item overflow-hidden relative"
      style="--stagger-index: 0"
      content-style="padding: 0;"
      data-tour="datasets-hero"
    >
      <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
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
              class="kinetic-sheen"
              data-toolbar-upload
              data-toolbar-modeling
              data-tour="datasets-upload"
              title="进入地质建模：上传或选择地质数据集，显式选择 SRID 并校验后建模"
              @click="openGeologyWizard"
            >
              <template #icon><NIcon><PrismOutline /></NIcon></template>
              地质建模
            </NButton>
            <NButton
              v-else
              type="primary"
              class="kinetic-sheen"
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
              class="inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs transition-all duration-150 active:scale-[0.98]"
              :class="
                isChipActive(chip.value)
                  ? chip.activeClass
                  : 'border-slate-700/80 bg-transparent text-slate-400 hover:border-slate-500 hover:text-slate-200'
              "
              :aria-pressed="isChipActive(chip.value)"
              @click="applyStatusChip(chip.value)"
            >
              <span
                class="h-1.5 w-1.5 rounded-full"
                :class="[
                  chip.dotClass,
                  chip.value === 'processing' && summary.processing > 0 ? 'sonar-dot text-sky-400' : '',
                ]"
                :style="chip.value === 'processing' && summary.processing > 0 ? 'width: 6px; height: 6px' : undefined"
              />
              {{ chip.label }}
              <span class="font-mono-code tabular-nums opacity-80">
                <KineticNumber :value="chipCount(chip.value)" />
              </span>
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

    <!-- 逻辑文件夹目录（左）+ 数据集列表（右） -->
    <div class="datasets-layout">
      <div class="gis-stagger-item min-w-0" style="--stagger-index: 1">
        <FolderTreePanel
          scope="dataset"
          :selected-folder-id="selectedFolderId"
          :tree="folderTree"
          :loading="folderLoading"
          :error="folderError"
          @update:selected-folder-id="handleFolderSelect"
          @changed="handleFoldersChanged"
          @retry="loadFolders"
        />
      </div>

      <!-- 数据集列表（筛选统一收敛在页头筛选栏，此处不再重复状态筛选器） -->
      <NCard
        size="small"
        class="hud-card gis-stagger-item min-w-0"
        style="--stagger-index: 2"
        data-tour="datasets-list"
      >
        <div class="mb-3 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-sm font-medium text-slate-200">数据集列表</span>
              <Transition name="gis-disclosure">
                <span
                  v-if="checkedRowKeys.length > 0"
                  class="font-mono-code text-[11px] text-cyan-300"
                  data-selection-count
                >
                  已选 <span class="tabular-nums">{{ checkedRowKeys.length }}</span> 项
                </span>
              </Transition>
              <NButton
                size="tiny"
                secondary
                type="info"
                :disabled="checkedRowKeys.length === 0"
                data-batch-move
                @click="openBatchMove"
              >
                <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
                批量移动到文件夹
              </NButton>
            </div>
            <span class="font-mono-code text-[11px] text-slate-500">
              {{ CATEGORY_LABELS[category] }} · 当前筛选
              <span class="tabular-nums text-slate-300">{{ total }}</span> 条
            </span>
          </div>

          <div class="datasets-scope-bar">
            <nav class="datasets-breadcrumb" aria-label="当前目录" data-folder-breadcrumb>
              <template v-for="(crumb, index) in folderBreadcrumbs" :key="crumb.key">
                <NIcon v-if="index > 0" size="12" class="datasets-crumb-sep">
                  <ChevronForwardOutline />
                </NIcon>
                <button
                  type="button"
                  class="datasets-crumb"
                  :class="{ 'is-current': crumb.current }"
                  :aria-current="crumb.current ? 'page' : undefined"
                  :title="crumb.label"
                  :data-folder-crumb="crumb.targetFolderId === null ? 'all' : crumb.targetFolderId"
                  @click="handleFolderSelect(crumb.targetFolderId)"
                >
                  {{ crumb.label }}
                </button>
              </template>
            </nav>
            <div class="flex shrink-0 items-center gap-2">
              <span
                class="text-[11px] text-slate-500"
                :class="{ 'opacity-60': includeSubfoldersDisabled }"
              >
                包含子目录
              </span>
              <NSwitch
                :value="includeSubfolders"
                :disabled="includeSubfoldersDisabled"
                size="small"
                aria-label="包含子目录"
                data-include-subfolders
                @update:value="handleIncludeSubfoldersChange"
              />
            </div>
          </div>
        </div>

        <div>
          <NDataTable
            :columns="columns"
            :data="items"
            :loading="loading"
            :bordered="false"
            :scroll-x="1244"
            :row-key="datasetRowKey"
            :checked-row-keys="checkedRowKeys"
            size="small"
            @update:checked-row-keys="handleCheckedRowKeysChange"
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
    </div>

    <DatasetUploadModal
      v-model:show="uploadModalShow"
      :category="category"
      :folder-id="uploadFolderId"
      :folder-name="uploadFolderName"
      @success="handleUploadSuccess"
    />

    <FolderMoveModal
      :show="batchMoveModalShow"
      :tree="folderTree"
      title="批量移动数据集"
      :description="batchMoveDescription"
      root-label="根目录（未分类）"
      :loading="batchMoving"
      @update:show="batchMoveModalShow = $event"
      @confirm="handleBatchMoveConfirm"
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

            <Transition name="gis-disclosure">
              <div v-if="activeActionHint" class="dataset-ready-hint" role="status" data-ready-hint>
                <NIcon size="14"><InformationCircleOutline /></NIcon>
                <span>{{ activeActionHint }}</span>
              </div>
            </Transition>

            <div class="dataset-quick-actions">
              <NButton
                v-if="activeDataset.category === 'geology'"
                type="primary"
                :title="
                  activeIsReady
                    ? '打开地质建模，可调整插值参数重新建模或查看质检结果'
                    : '打开地质建模，完成 SRID 选择、质检与建模'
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
              <NDropdown
                v-if="activeHasSingleFileArtifact"
                trigger="click"
                placement="bottom-start"
                :options="detailDownloadOptions"
                @select="handleDetailDownloadSelect"
              >
                <NButton
                  secondary
                  :loading="activeIsDownloading"
                  :disabled="!activeCanDownload || activeIsDownloading"
                  :title="activeDownloadTitle"
                  data-detail-action="download"
                  data-download-has-artifact="true"
                >
                  <template #icon><NIcon><DownloadOutline /></NIcon></template>
                  下载
                  <NIcon size="12" class="ml-0.5"><ChevronDownOutline /></NIcon>
                </NButton>
              </NDropdown>
              <NButton
                v-else
                secondary
                :loading="activeIsDownloading"
                :disabled="!activeCanDownload || activeIsDownloading"
                :title="activeDownloadTitle"
                data-detail-action="download"
                data-download-has-artifact="false"
                @click="handleDownload(activeDataset, 'raw')"
              >
                <template #icon><NIcon><DownloadOutline /></NIcon></template>
                下载
              </NButton>
            </div>

            <div class="dataset-more-actions">
              <NButton
                size="small"
                type="info"
                secondary
                :title="activeIsReady ? '在任务中心选择任务类型提交处理任务' : '重新提交处理任务'"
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
              <NDescriptionsItem label="所属文件夹">
                <span class="text-xs text-slate-200">
                  {{ activeDataset.folderName || '未分类' }}
                </span>
                <span
                  v-if="activeDataset.folderId"
                  class="ml-2 font-mono-code text-[11px] text-slate-500"
                >
                  #{{ activeDataset.folderId }}
                </span>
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

.datasets-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@media (min-width: 1280px) {
  .datasets-layout {
    grid-template-columns: 274px minmax(0, 1fr);
  }
}

.datasets-scope-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  padding-top: 9px;
  border-top: 1px dashed var(--gis-border);
}

.datasets-breadcrumb {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
  color: var(--gis-text-muted);
}

.datasets-crumb-sep {
  flex: none;
  color: var(--gis-text-muted);
  opacity: 0.7;
}

.datasets-crumb {
  max-width: 180px;
  overflow: hidden;
  padding: 2px 5px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    color 140ms ease;
}

.datasets-crumb:hover {
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.datasets-crumb:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.datasets-crumb.is-current {
  color: var(--gis-text);
  font-weight: 600;
  cursor: default;
}

.datasets-crumb.is-current:hover {
  background: transparent;
  color: var(--gis-text);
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
  transition:
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    background-color var(--gis-dur-fast) var(--gis-ease-out);
}

.dataset-fact:hover {
  border-color: var(--gis-border-strong);
  background: var(--gis-card-elevated);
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

@media (prefers-reduced-motion: reduce) {
  .dataset-fact,
  .datasets-crumb {
    transition: none;
  }
}
</style>
