<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDebounceFn, useIntervalFn } from '@vueuse/core'
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NDescriptions,
  NDescriptionsItem,
  NDrawer,
  NDrawerContent,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NModal,
  NPagination,
  NProgress,
  NSelect,
  NSpace,
  NTag,
  type DataTableColumns,
  type SelectGroupOption,
} from 'naive-ui'
import {
  AddOutline,
  ChevronDownOutline,
  CloseCircleOutline,
  EyeOutline,
  OptionsOutline,
  PlaySkipForwardOutline,
  RefreshOutline,
  SearchOutline,
} from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { cancelJob, createJob, getJob, listJobs, retryJob } from '@/api/jobs'
import { listToolboxTools } from '@/api/toolbox'
import EmptyState from '@/components/EmptyState.vue'
import JsonViewer from '@/components/JsonViewer.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { GisDataset, GisJob, JobQueue, JobStatus, JobType } from '@/types/domain'
import type { ToolboxTool } from '@/types/toolbox'
import { dialog, message } from '@/utils/discrete'
import { formatDateTime } from '@/utils/format'
import {
  ALL_JOB_TYPES,
  CATEGORY_JOB_TYPES,
  CATEGORY_LABELS,
  GEOLOGY_WORKSPACE_ROUTES,
  JOB_TYPE_LABELS,
  formatJobTypeShortLabel,
  jobQueueOf,
} from '@/utils/gisMeta'
import {
  groupToolboxTools,
  TOOLBOX_JOB_TYPE_LABELS,
  toolboxJobTypeLabel,
} from '@/utils/toolbox'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const items = ref<GisJob[]>([])
const total = ref(0)
const datasets = ref<GisDataset[]>([])
const toolboxTools = ref<ToolboxTool[]>([])

const detailDrawerShow = ref(false)
const activeJob = ref<GisJob | null>(null)

const createModalShow = ref(false)
const creating = ref(false)
// 原始 JSON 参数编辑器默认折叠，仅作为「高级自定义任务」里的高级选项按需展开
const advancedOpen = ref(false)

const query = reactive<{
  page: number
  size: number
  jobType: string | null
  status: JobStatus | null
  queue: JobQueue | null
  datasetId: number | null
  keyword: string
}>({
  page: 1,
  size: 10,
  jobType: null,
  status: null,
  queue: null,
  datasetId: null,
  keyword: '',
})

const hasFilters = computed(() =>
  Boolean(
    query.jobType ||
      query.status ||
      query.queue ||
      query.datasetId !== null ||
      query.keyword.trim(),
  ),
)

const filterJobTypeOptions = computed<SelectGroupOption[]>(() => {
  const groups: SelectGroupOption[] = []
  if (toolboxTools.value.length > 0) {
    for (const group of groupToolboxTools(toolboxTools.value)) {
      groups.push({
        type: 'group',
        label: group.label,
        key: `toolbox-${group.group}`,
        children: group.tools.map((tool) => ({
          label: tool.name,
          value: tool.toolType,
        })),
      })
    }
  } else {
    groups.push({
      type: 'group',
      label: '数据工坊工具',
      key: 'toolbox-fallback',
      children: Object.entries(TOOLBOX_JOB_TYPE_LABELS).map(([value, label]) => ({
        label,
        value,
      })),
    })
  }
  groups.push({
    type: 'group',
    label: '基础入库与平台任务',
    key: 'platform-jobs',
    children: ALL_JOB_TYPES.map((jt) => ({
      label: jobTypeShortLabel(jt),
      value: jt,
    })),
  })
  return groups
})

const createForm = reactive<{
  datasetId: number | null
  jobType: JobType
  paramsText: string
}>({
  datasetId: null,
  jobType: 'probe',
  paramsText: '{}',
})

const statusOptions = [
  { label: '等待中', value: 'pending' },
  { label: '运行中', value: 'running' },
  { label: '成功', value: 'succeeded' },
  { label: '失败', value: 'failed' },
  { label: '已取消', value: 'canceled' },
]

const queueOptions = [
  { label: '轻量处理', value: 'light' },
  { label: '后台处理', value: 'heavy' },
]

const datasetMap = computed(() => {
  const map = new Map<number, GisDataset>()
  for (const d of datasets.value) {
    map.set(d.id, d)
  }
  return map
})

const datasetOptions = computed(() =>
  datasets.value.map((d) => ({
    label: `#${d.id} · ${d.name} (${CATEGORY_LABELS[d.category] || d.category})`,
    value: d.id,
  })),
)

const selectedCreateDataset = computed(() =>
  createForm.datasetId !== null ? datasetMap.value.get(createForm.datasetId) ?? null : null,
)

const jobTypeOptions = computed(() => {
  const list = selectedCreateDataset.value
    ? CATEGORY_JOB_TYPES[selectedCreateDataset.value.category]
    : ALL_JOB_TYPES
  return list.map((jt) => ({
    label: JOB_TYPE_LABELS[jt],
    value: jt,
  }))
})

const expectedQueue = computed<JobQueue>(() => jobQueueOf(createForm.jobType))
const isExtrudeJobType = computed(() => createForm.jobType === 'extrude_3dtiles')
const isImageryTilesJobType = computed(() => createForm.jobType === 'build_imagery_tiles')
const isPackage3DTilesJobType = computed(() => createForm.jobType === 'package_3dtiles')
const isConvertModelJobType = computed(() => createForm.jobType === 'convert_model_3d')
const isReprojectJobType = computed(() => createForm.jobType === 'reproject')
const isSimplifyJobType = computed(() => createForm.jobType === 'simplify')
const isContourJobType = computed(() => createForm.jobType === 'contour')
const isIngestThreeModelJobType = computed(() => createForm.jobType === 'ingest_three_model')
const isIngestGravityFieldJobType = computed(() => createForm.jobType === 'ingest_gravity_field')
const isBuildGeologyModelJobType = computed(() => createForm.jobType === 'build_geology_model')

const hasActiveJobs = computed(() =>
  items.value.some((job) => job.status === 'pending' || job.status === 'running'),
)

const { pause: pausePolling, resume: resumePolling, isActive: isPolling } = useIntervalFn(
  () => {
    void fetchList(true)
  },
  3000,
  { immediate: false },
)

watch(hasActiveJobs, (active) => {
  if (active) {
    resumePolling()
  } else {
    pausePolling()
  }
})

function formatDatasetLabel(datasetId: number | null): string {
  if (datasetId === null) return '-'
  const ds = datasetMap.value.get(datasetId)
  return ds ? `${ds.name} (#${datasetId})` : `#${datasetId}`
}

function jobTypeShortLabel(jobType: string): string {
  return formatJobTypeShortLabel(jobType, toolboxJobTypeLabel(jobType))
}

function formatJobName(row: GisJob): string {
  const typeLabel = jobTypeShortLabel(row.jobType)
  const rawName = typeof row.taskName === 'string' ? row.taskName.trim() : ''
  if (rawName) {
    return rawName.includes(typeLabel) ? rawName : `${rawName} · ${typeLabel}`
  }
  if (row.datasetId !== null) {
    const ds = datasetMap.value.get(row.datasetId)
    const base = ds ? ds.name : `#${row.datasetId}`
    return `${base} · ${typeLabel}`
  }
  return typeLabel
}

function jobTypeLabel(jobType: string): string {
  return jobTypeShortLabel(jobType)
}

const columns: DataTableColumns<GisJob> = [
  {
    title: 'ID',
    key: 'id',
    width: 70,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, `#${row.id}`),
  },
  {
    title: '任务名称',
    key: 'taskName',
    minWidth: 200,
    ellipsis: { tooltip: true },
    render: (row) => formatJobName(row),
  },
  {
    title: '任务类型',
    key: 'jobType',
    width: 160,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'span',
        { class: 'text-xs font-medium text-cyan-300', 'data-job-type': row.jobType },
        jobTypeLabel(row.jobType),
      ),
  },
  {
    title: '处理类型',
    key: 'queue',
    width: 92,
    render: (row) => h(StatusBadge, { kind: 'jobQueue', value: row.queue }),
  },
  {
    title: '状态',
    key: 'status',
    width: 80,
    render: (row) => h(StatusBadge, { kind: 'jobStatus', value: row.status }),
  },
  {
    title: '进度',
    key: 'progress',
    width: 135,
    render: (row) =>
      h(NProgress, {
        type: 'line',
        percentage: Number(row.progress ?? 0),
        status: row.status === 'failed' ? 'error' : row.status === 'succeeded' ? 'success' : 'info',
        processing: row.status === 'running',
        indicatorPlacement: 'inside',
        height: 16,
      }),
  },
  {
    title: '重试次数',
    key: 'retryCount',
    width: 60,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, row.retryCount ?? 0),
  },
  {
    title: '更新时间',
    key: 'updatedAt',
    width: 160,
    render: (row) =>
      h('span', { class: 'font-mono-code text-xs text-slate-400' }, formatDateTime(row.updatedAt || row.createdAt)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 155,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 'small' }, () => [
        h(
          NButton,
          { size: 'tiny', secondary: true, onClick: () => openDetail(row) },
          {
            icon: () => h(NIcon, null, { default: () => h(EyeOutline) }),
            default: () => '详情',
          },
        ),
        row.status === 'failed' || row.status === 'canceled'
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'primary',
                onClick: () => handleRetry(row),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(PlaySkipForwardOutline) }),
                default: () => '重试',
              },
            )
          : null,
        row.status === 'pending' || row.status === 'running'
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'error',
                onClick: () => confirmCancel(row),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(CloseCircleOutline) }),
                default: () => '取消',
              },
            )
          : null,
      ]),
  },
]

async function loadDatasetsForSelect() {
  try {
    const res = await listDatasets({ page: 1, size: 100 })
    datasets.value = res.list ?? []
  } catch {
    // ignore
  }
}

async function loadToolboxToolsForFilter() {
  try {
    toolboxTools.value = await listToolboxTools({ silentError: true })
  } catch {
    // 工具目录加载失败时回退到静态 TOOLBOX_JOB_TYPE_LABELS
  }
}

async function fetchList(silent = false) {
  if (!silent) loading.value = true
  try {
    const res = await listJobs({
      page: query.page,
      size: query.size,
      jobType: query.jobType || undefined,
      status: query.status || undefined,
      queue: query.queue || undefined,
      datasetId: query.datasetId ?? undefined,
      keyword: query.keyword.trim() || undefined,
    })
    items.value = res.list ?? []
    total.value = res.total ?? 0
  } catch {
    // 服务/网络异常由 http 拦截器统一展示错误详情；列表保持空态
  } finally {
    if (!silent) loading.value = false
  }
}

function handleFilterChange() {
  query.page = 1
  void fetchList()
}

const debouncedSearch = useDebounceFn(() => {
  query.page = 1
  void fetchList()
}, 300)

function clearFilters() {
  query.jobType = null
  query.status = null
  query.queue = null
  query.datasetId = null
  query.keyword = ''
  query.page = 1
  void fetchList()
}

async function openDetail(row: GisJob) {
  activeJob.value = row
  detailDrawerShow.value = true
  try {
    activeJob.value = await getJob(row.id)
  } catch {
    // keep list row
  }
}

function handleCreateDatasetChange(datasetId: number | null) {
  const ds = datasetId !== null ? datasetMap.value.get(datasetId) : null
  const allowed = ds ? CATEGORY_JOB_TYPES[ds.category] : ALL_JOB_TYPES
  createForm.jobType = allowed[0]
  applyJobTypeTemplate(createForm.jobType)
}

function openCreateModal() {
  advancedOpen.value = false
  createForm.datasetId = query.datasetId ?? (datasets.value[0]?.id ?? null)
  handleCreateDatasetChange(createForm.datasetId)
  createModalShow.value = true
}

/** 主入口：新建任务优先前往数据工坊，在统一工作台选工具、选输入、填参数并提交（无需手写 JSON） */
function goProcessing() {
  void router.push('/toolbox')
}

function goStudioFromModal() {
  createModalShow.value = false
  goProcessing()
}

/** 地质建模优先入口：数据集管理 → 地质模型 → 地质建模 */
function goGeologyModeling() {
  createModalShow.value = false
  void router.push(GEOLOGY_WORKSPACE_ROUTES.modeling)
}

function applyJobTypeTemplate(type: JobType) {
  if (type === 'buffer') {
    createForm.paramsText = JSON.stringify({ distance: 500, unit: 'meters' }, null, 2)
  } else if (type === 'clip') {
    createForm.paramsText = JSON.stringify({ bbox: [116.0, 39.5, 117.0, 40.5] }, null, 2)
  } else if (type === 'build_imagery_tiles') {
    createForm.paramsText = JSON.stringify(
      {
        minZoom: 0,
        maxZoom: 14,
        format: 'png',
        tileSize: 256,
        resampling: 'bilinear',
      },
      null,
      2,
    )
  } else if (type === 'convert_model_3d') {
    createForm.paramsText = JSON.stringify(
      {
        targetFormat: 'glb',
        upAxis: 'Y',
        scale: 1.0,
        draco: false,
      },
      null,
      2,
    )
  } else if (type === 'build_terrain') {
    createForm.paramsText = JSON.stringify(
      {
        format: 'terrain_rgb',
        minZoom: 0,
        maxZoom: 10,
      },
      null,
      2,
    )
  } else if (type === 'extrude_3dtiles') {
    createForm.paramsText = JSON.stringify(
      {
        heightField: 'height',
        baseHeightField: 'base_z',
        heightScale: 1.0,
        defaultHeight: 10.0,
        outputName: '城市建筑白模',
        color: '#E2E8F0',
      },
      null,
      2,
    )
  } else if (type === 'reproject') {
    createForm.paramsText = JSON.stringify(
      {
        targetSrid: 4490,
      },
      null,
      2,
    )
  } else if (type === 'simplify') {
    createForm.paramsText = JSON.stringify(
      {
        tolerance: 0.0001,
        preserveTopology: true,
      },
      null,
      2,
    )
  } else if (type === 'contour') {
    createForm.paramsText = JSON.stringify(
      {
        interval: 50,
        elevationField: 'elevation',
      },
      null,
      2,
    )
  } else if (type === 'build_geology_model') {
    // schemeId 可选（正整数，绑定配色方案）；未指定时使用默认方案，模板中省略
    createForm.paramsText = JSON.stringify(
      {
        srid: 4490,
        interpolation: 'kriging',
        gridSize: 100,
        bufferRatio: 0.1,
      },
      null,
      2,
    )
  } else {
    createForm.paramsText = '{}'
  }
}

async function handleCreateJob() {
  if (createForm.datasetId === null) {
    message.warning('请选择数据集')
    return
  }
  let parsedParams: Record<string, unknown> | undefined
  const trimmed = createForm.paramsText.trim()
  if (trimmed) {
    try {
      const parsed = JSON.parse(trimmed)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        advancedOpen.value = true
        message.warning('参数需为 JSON 对象，例如 {}')
        return
      }
      parsedParams = parsed as Record<string, unknown>
    } catch {
      advancedOpen.value = true
      message.warning('参数不是有效的 JSON，请检查格式')
      return
    }
  }

  creating.value = true
  try {
    await createJob({
      datasetId: createForm.datasetId,
      jobType: createForm.jobType,
      params: parsedParams,
    })
    message.success('任务已提交')
    createModalShow.value = false
    query.page = 1
    await fetchList()
  } finally {
    creating.value = false
  }
}

async function handleRetry(row: GisJob) {
  await retryJob(row.id)
  message.success(`任务 #${row.id} 已重新排队`)
  await fetchList()
}

function confirmCancel(row: GisJob) {
  dialog.warning({
    title: '确认取消任务',
    content: `确定取消任务 #${row.id}（${jobTypeLabel(row.jobType)}）吗？运行中的任务会被中断。`,
    positiveText: '确认取消',
    negativeText: '返回',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      await cancelJob(row.id)
      message.success(`任务 #${row.id} 已取消`)
      await fetchList()
    },
  })
}

onMounted(async () => {
  await Promise.all([loadDatasetsForSelect(), loadToolboxToolsForFilter()])
  const dsParam = route.query.datasetId
  if (typeof dsParam === 'string' && dsParam.trim()) {
    const num = Number(dsParam)
    if (Number.isFinite(num)) {
      query.datasetId = num
    }
  }
  await fetchList()
  if (route.query.openCreate === '1') {
    openCreateModal()
  }
})
</script>

<template>
  <div class="space-y-4">
    <NCard size="small" class="hud-card gis-stagger-item relative overflow-hidden" style="--stagger-index: 0" data-tour="jobs-hero">
      <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="m-0 text-base font-semibold text-slate-100">任务中心</h2>
            <NTag v-if="isPolling" type="info" size="tiny" round :bordered="false">
              <span class="inline-flex items-center">
                <span class="sonar-dot mr-1.5 text-sky-400" style="width: 6px; height: 6px" aria-hidden="true" />
                有任务运行中，每 3 秒自动刷新
              </span>
            </NTag>
          </div>
          <p class="m-0 mt-1 max-w-2xl text-xs leading-relaxed text-slate-400">
            查看处理进度和结果。失败或已取消的任务可以重试，等待中或运行中的任务可以取消。需要新建任务时，建议前往「数据工坊」选择工具并按步骤提交。
          </p>
        </div>

        <div class="flex flex-col items-start gap-1.5 sm:items-end">
          <NSpace align="center" :wrap="true">
            <NButton type="primary" class="kinetic-sheen" data-create-job data-tour="jobs-create" @click="goProcessing">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              新建任务
            </NButton>
            <NButton secondary data-create-advanced @click="openCreateModal">
              <template #icon><NIcon><OptionsOutline /></NIcon></template>
              高级自定义任务
            </NButton>
          </NSpace>
          <span class="font-mono-code text-[10px] tracking-wide text-slate-500">
            常用入口：数据工坊 · 6 大组 17 类工具 · 选工具 → 选输入 → 填参数并提交
          </span>
        </div>
      </div>

      <div
        class="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-cyan-500/10 pt-3"
        data-tour="jobs-filters"
      >
        <NSpace wrap>
          <NSelect
            v-model:value="query.jobType"
            clearable
            filterable
            placeholder="筛选工具类型"
            :options="filterJobTypeOptions"
            class="w-56"
            data-testid="jobs-filter-type"
            @update:value="handleFilterChange"
          />
          <NSelect
            v-model:value="query.status"
            clearable
            placeholder="筛选状态"
            :options="statusOptions"
            class="w-44"
            @update:value="handleFilterChange"
          />
          <NSelect
            v-model:value="query.queue"
            clearable
            placeholder="筛选处理类型"
            :options="queueOptions"
            class="w-44"
            @update:value="handleFilterChange"
          />
          <NInput
            v-model:value="query.keyword"
            clearable
            placeholder="搜索任务名称、数据集或 ID"
            class="w-60"
            data-testid="jobs-filter-keyword"
            @input="debouncedSearch"
            @keyup.enter="handleFilterChange"
            @clear="handleFilterChange"
          >
            <template #prefix>
              <NIcon><SearchOutline /></NIcon>
            </template>
          </NInput>
        </NSpace>
        <NSpace size="small">
          <NButton v-if="hasFilters" quaternary type="primary" @click="clearFilters">
            清空筛选
          </NButton>
          <NButton secondary :loading="loading" @click="fetchList(false)">
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
        </NSpace>
      </div>
    </NCard>

    <NCard size="small" class="hud-card gis-stagger-item" style="--stagger-index: 1" data-tour="jobs-list">
      <NDataTable
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        :scroll-x="1120"
        size="small"
      >
        <template #empty>
          <EmptyState
            text="暂无任务"
            hint="可调整筛选条件，或点击右上角「新建任务」前往数据工坊提交处理"
          />
        </template>
      </NDataTable>
      <div class="flex justify-end mt-4">
        <NPagination
          v-model:page="query.page"
          v-model:page-size="query.size"
          :item-count="total"
          :page-sizes="[10, 20, 50, 100]"
          show-size-picker
          show-quick-jumper
          @update:page="fetchList(false)"
          @update:page-size="handleFilterChange"
        />
      </div>
    </NCard>

    <!-- 高级自定义任务 Modal（低频入口：仅高级场景才需手写 JSON 参数） -->
    <NModal
      v-model:show="createModalShow"
      preset="card"
      title="高级自定义任务"
      class="w-[540px] max-w-[95vw]"
      content-style="max-height: 62vh; overflow-y: auto;"
    >
      <NForm label-placement="top">
        <div class="mb-3 rounded-lg border border-cyan-500/15 bg-cyan-500/[0.05] px-3 py-2 text-[11px] leading-relaxed text-slate-400">
          仅适用于需要手动填写 JSON 参数的场景；日常任务请使用「数据工坊」，按步骤选择工具并提交。
        </div>

        <NFormItem label="目标数据集" required>
          <NSelect
            v-model:value="createForm.datasetId"
            filterable
            placeholder="请选择数据集"
            :options="datasetOptions"
            @update:value="handleCreateDatasetChange"
          />
        </NFormItem>

        <NFormItem label="任务类型（已按数据集类别推荐）" required>
          <NSelect
            v-model:value="createForm.jobType"
            :options="jobTypeOptions"
            @update:value="applyJobTypeTemplate"
          />
        </NFormItem>

        <NAlert v-if="isExtrudeJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">矢量挤出白模</span>：仅适用于就绪状态的矢量数据集，会生成派生的三维模型数据集和 3D Tiles 白模。
            <code class="font-mono-code">heightField</code> 必填，
            <code class="font-mono-code">baseHeightField</code> 可选；
            <code class="font-mono-code">heightScale</code> 默认 1.0、
            <code class="font-mono-code">defaultHeight</code> 默认 10.0、
            <code class="font-mono-code">color</code> 默认 #E2E8F0。完成后到「三维模型」查看并发布为
            3D Tiles 图层，在 Cesium 中预览。
          </div>
        </NAlert>

        <NAlert v-if="isImageryTilesJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">影像瓦片切片</span>：仅适用于就绪状态的栅格数据集，会生成派生的栅格数据集和 Web Mercator XYZ 瓦片。
            <code class="font-mono-code">minZoom</code> 0–22，默认 0；
            <code class="font-mono-code">maxZoom</code> 0–22，默认 14，且不小于 minZoom；
            <code class="font-mono-code">format</code> 可选 png / webp / jpg（默认 png）；
            <code class="font-mono-code">tileSize</code> 可选 256 / 512（默认 256）；
            <code class="font-mono-code">resampling</code> 可选 bilinear / nearest / cubic（默认 bilinear）；
            <code class="font-mono-code">outputName</code> 可选。完成后到「栅格数据」查看并发布。
          </div>
        </NAlert>

        <NAlert v-if="isPackage3DTilesJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">打包 3D Tiles</span>：适用于已上传的三维模型数据集，支持根目录含
            <code class="font-mono-code">tileset.json</code> 的 3D Tiles ZIP 包，或将单个
            <code class="font-mono-code">.glb</code> / <code class="font-mono-code">.gltf</code>
            文件封装为 3D Tiles。上传成功时已自动提交该任务，通常无需手动创建；参数为
            <code class="font-mono-code">{}</code>。完成后到「三维模型」查看 3D Tiles 元数据并发布 3D Tiles 服务，在 Cesium 中预览。
          </div>
        </NAlert>

        <NAlert v-if="isConvertModelJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">三维模型格式转换</span>：仅适用于含原始文件的三维模型数据集，会生成派生的三维模型数据集并转换格式。
            <code class="font-mono-code">targetFormat</code> 可选 glb / gltf / obj / 3dtiles；
            <code class="font-mono-code">upAxis</code> 可选 Y / Z，
            <code class="font-mono-code">scale</code> 默认 1.0，
            <code class="font-mono-code">draco</code> 默认 false，
            <code class="font-mono-code">outputName</code> 可选。转换为 glb / gltf / obj 后到「三维模型」查看单体模型元数据，在 Three.js 中预览；转换为 3D Tiles 后查看 3D Tiles 元数据，在 Cesium 中预览。
          </div>
        </NAlert>

        <NAlert v-if="isReprojectJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">坐标系重投影</span>：适用于就绪状态的矢量或栅格数据集，将源数据重投影到目标 EPSG 坐标系。
            <code class="font-mono-code">targetSrid</code> 须为 2000–100000 的整数（默认 4490，即 EPSG:4490），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（EPSG:{targetSrid}）」）。
            任务会生成同类别派生数据集，完成后到对应数据集页查看并发布。
          </div>
        </NAlert>

        <NAlert v-if="isSimplifyJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">矢量抽稀简化</span>：仅适用于就绪状态的矢量数据集，按容差抽稀几何节点。
            <code class="font-mono-code">tolerance</code> 须大于 0（默认 0.0001，步进 0.0001），
            <code class="font-mono-code">preserveTopology</code> 为布尔值（默认 true，保留拓扑），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（抽稀）」）。
            任务会生成派生矢量数据集，完成后到「矢量数据」查看并发布。
          </div>
        </NAlert>

        <NAlert v-if="isContourJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">DEM 等高线提取</span>：仅适用于就绪状态的地形数据集，按等高距从 DEM 提取等高线。
            <code class="font-mono-code">interval</code> 须大于 0（单位米，默认 50.0，步进 5），
            <code class="font-mono-code">elevationField</code> 须匹配
            <code class="font-mono-code">/^[A-Za-z_][A-Za-z0-9_]{0,63}$/</code>（默认 elevation），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（等高线）」）。
            任务会生成派生矢量数据集，完成后到「矢量数据」查看并发布。
          </div>
        </NAlert>

        <NAlert v-if="isIngestThreeModelJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">Three.js 模型入库</span>：适用于已上传的三维单体模型数据集，支持
            <code class="font-mono-code">.glb</code> / <code class="font-mono-code">.gltf</code> /
            <code class="font-mono-code">.obj</code> / <code class="font-mono-code">.fbx</code> /
            <code class="font-mono-code">.stl</code> / <code class="font-mono-code">.ply</code> 等格式。上传成功时已自动提交，通常无需手动创建；参数为
            <code class="font-mono-code">{}</code>。完成后到「三维模型」查看单体模型元数据，在 Three.js 中预览模型与动画。
          </div>
        </NAlert>

        <NAlert v-if="isIngestGravityFieldJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">重力数据入库</span>：仅适用于已上传的重力数据集，上传成功时已自动提交同类型任务。参数为
            <code class="font-mono-code">{}</code>；支持 NetCDF / GeoTIFF / 球谐系数 / CSV / JSON / ZIP，
            按历元生成数据文件与元数据。完成后到「重力数据」查看元数据并发布为重力数据服务，
            在 Cesium 中查看色带、3D 起伏、点查与时间轴。
          </div>
        </NAlert>

        <NAlert
          v-if="isBuildGeologyModelJobType"
          type="warning"
          class="mb-4"
          :show-icon="true"
          data-geology-model-hint
        >
          <div class="text-xs leading-relaxed">
            <span class="font-medium">钻孔地质建模</span>：仅适用于含原始文件的地质数据集，直接对源数据集建模，不创建派生数据集。
            参数：<code class="font-mono-code">srid</code> 必填整数（2000–100000，模板默认 4490），
            <code class="font-mono-code">interpolation</code> 可选 kriging / rbf / idw（默认 kriging），
            <code class="font-mono-code">gridSize</code> 可选 10–500 的整数（默认 100），
            <code class="font-mono-code">bufferRatio</code> 可选 0–1 的数值（默认 0.1），
            <code class="font-mono-code">schemeId</code> 可选正整数（绑定配色方案，未选时使用默认方案）。
            提交后数据集状态变为处理中，完成后变为就绪，可在「地质模型」查看元数据。
            推荐在「数据集管理 → 地质模型」的「地质建模」页签完成上传、质检与建模。
            <div class="mt-1.5">
              <NButton
                size="tiny"
                secondary
                type="warning"
                data-go-geology-modeling
                @click="goGeologyModeling"
              >
                进入地质建模
              </NButton>
            </div>
          </div>
        </NAlert>

        <NAlert type="info" class="mb-4" :show-icon="true">
          <div class="text-xs">
            当前任务会在
            <NTag size="tiny" :type="expectedQueue === 'light' ? 'info' : 'warning'" :bordered="false">
              {{ expectedQueue === 'light' ? '轻量处理' : '后台处理' }}
            </NTag>
            中执行。
          </div>
        </NAlert>

        <!-- 高级选项默认折叠：已自动填入默认模板，展开后才显示原始 JSON 编辑器 -->
        <div class="studio-advanced mt-1">
          <button
            type="button"
            class="studio-advanced-toggle"
            aria-label="高级选项"
            :aria-expanded="advancedOpen ? 'true' : 'false'"
            aria-controls="jobs-advanced-panel"
            data-advanced-toggle
            @click="advancedOpen = !advancedOpen"
          >
            <NIcon class="text-slate-400"><OptionsOutline /></NIcon>
            <span class="font-medium text-slate-200">高级选项</span>
            <span class="ml-1 hidden text-[11px] text-slate-500 sm:inline">任务参数（JSON），已按任务类型预填默认模板</span>
            <NIcon class="ml-auto shrink-0 text-slate-500 transition-transform" :class="{ 'rotate-180': advancedOpen }">
              <ChevronDownOutline />
            </NIcon>
          </button>

          <Transition name="gis-disclosure" mode="out-in">
            <div
              v-if="advancedOpen"
              id="jobs-advanced-panel"
              key="jobs-adv-open"
              class="studio-advanced-panel mt-2"
              data-advanced-panel
            >
              <NFormItem label="任务参数（JSON 对象）">
                <NInput
                  v-model:value="createForm.paramsText"
                  type="textarea"
                  :rows="6"
                  class="font-mono-code"
                  placeholder="{}"
                />
              </NFormItem>
              <div class="studio-hint pb-1">
                已按「数据集 + 任务类型」填入默认模板，可直接提交；如需自定义，请保持 JSON 对象格式，留空等同于 <code class="font-mono-code">{}</code>。
              </div>
            </div>
            <div v-else key="jobs-adv-closed" class="studio-hint mt-1">
              已按当前任务类型填入默认参数，可直接提交；展开「高级选项」可查看或编辑 JSON。
            </div>
          </Transition>
        </div>
      </NForm>

      <template #footer>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <NButton secondary @click="goStudioFromModal">去数据工坊</NButton>
          <NSpace justify="end">
            <NButton @click="createModalShow = false">取消</NButton>
            <NButton type="primary" :loading="creating" @click="handleCreateJob">提交任务</NButton>
          </NSpace>
        </div>
      </template>
    </NModal>

    <!-- Job Detail Drawer -->
    <NDrawer v-model:show="detailDrawerShow" width="min(520px, 100vw)" placement="right">
      <NDrawerContent :title="activeJob ? `任务详情 · #${activeJob.id}` : '任务详情'" closable>
        <div v-if="activeJob" class="space-y-4">
          <div class="space-y-1.5">
            <div class="flex items-center justify-between text-xs text-slate-500">
              <span>执行进度</span>
              <span class="font-mono-code">{{ activeJob.progress ?? 0 }}%</span>
            </div>
            <NProgress
              type="line"
              :percentage="Number(activeJob.progress ?? 0)"
              :status="
                activeJob.status === 'failed'
                  ? 'error'
                  : activeJob.status === 'succeeded'
                    ? 'success'
                    : 'info'
              "
              :processing="activeJob.status === 'running'"
            />
          </div>

          <NAlert
            v-if="activeJob.status === 'failed' && activeJob.errorMessage"
            type="error"
            title="失败原因"
          >
            <pre class="m-0 text-xs font-mono-code whitespace-pre-wrap break-all">{{
              activeJob.errorMessage
            }}</pre>
          </NAlert>

          <NDescriptions bordered :column="1" label-placement="left" size="small">
            <NDescriptionsItem label="任务 ID">
              <span class="font-mono-code">{{ activeJob.id }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="任务名称">
              {{ formatJobName(activeJob) }}
            </NDescriptionsItem>
            <NDescriptionsItem label="关联数据集">
              {{ activeJob.datasetId !== null ? formatDatasetLabel(activeJob.datasetId) : '未关联数据集' }}
            </NDescriptionsItem>
            <NDescriptionsItem v-if="activeJob.outputDir" label="输出目录">
              <span class="font-mono-code text-xs break-all">{{ activeJob.outputDir }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="类型">
              <span>{{ jobTypeLabel(activeJob.jobType) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="处理类型">
              <StatusBadge kind="jobQueue" :value="activeJob.queue" />
            </NDescriptionsItem>
            <NDescriptionsItem label="状态">
              <StatusBadge kind="jobStatus" :value="activeJob.status" />
            </NDescriptionsItem>
            <NDescriptionsItem label="执行节点">
              <span class="font-mono-code text-xs">{{ activeJob.workerId || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="占用有效期至">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.leaseUntil) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="重试次数">
              {{ activeJob.retryCount ?? 0 }}
            </NDescriptionsItem>
            <NDescriptionsItem label="排查编号">
              <span class="font-mono-code text-xs break-all">{{ activeJob.traceId || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="请求编号">
              <span class="font-mono-code text-xs break-all">{{ activeJob.idempotencyKey || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="开始时间">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.startedAt) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="完成时间">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.finishedAt) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="创建时间">
              {{ formatDateTime(activeJob.createdAt) }}
            </NDescriptionsItem>
            <NDescriptionsItem label="更新时间">
              {{ formatDateTime(activeJob.updatedAt) }}
            </NDescriptionsItem>
          </NDescriptions>

          <JsonViewer title="任务参数" :value="activeJob.paramsJson" max-height="240px" />
        </div>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>
