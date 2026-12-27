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
  { label: '等待中 (pending)', value: 'pending' },
  { label: '运行中 (running)', value: 'running' },
  { label: '成功 (succeeded)', value: 'succeeded' },
  { label: '失败 (failed)', value: 'failed' },
  { label: '已取消 (canceled)', value: 'canceled' },
]

const queueOptions = [
  { label: '轻量队列 (light)', value: 'light' },
  { label: '重计算队列 (heavy)', value: 'heavy' },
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
    title: '队列',
    key: 'queue',
    width: 72,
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
    title: '重试',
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
        message.warning('参数 JSON 必须为对象格式 {}')
        return
      }
      parsedParams = parsed as Record<string, unknown>
    } catch {
      advancedOpen.value = true
      message.warning('参数 JSON 格式有误，请检查语法')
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
  message.success(`任务 #${row.id} 已重新入队`)
  await fetchList()
}

function confirmCancel(row: GisJob) {
  dialog.warning({
    title: '确认取消任务',
    content: `确定取消任务 #${row.id}（${jobTypeLabel(row.jobType)}）吗？运行中的任务将尝试中断。`,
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
            查看处理进度和结果，失败或已取消的任务可以重试，等待中或运行中的任务可以取消。需要发起新任务时，推荐前往「数据工坊」选择工具并按步骤提交。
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
            推荐：数据工坊 · 6 大组 20 类工具 · 选工具 → 选输入 → 填参数并提交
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
            placeholder="筛选队列"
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
            text="暂无任务数据"
            hint="可调整筛选条件，或点击右上角「新建任务」前往数据工坊发起处理"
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
          高级自定义入口：适合需要手写 JSON 参数等高级场景；常规新建任务推荐使用「数据工坊」，选工具、选输入、填参数并提交即可，无需手写 JSON。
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
            <span class="font-medium">矢量挤出白模（extrude_3dtiles）</span>：仅适用于 ready
            状态的 vector 数据集；后端会自动创建派生「三维模型数据集」并生成 3D Tiles 白模。
            <code class="font-mono-code">heightField</code> 必填，
            <code class="font-mono-code">baseHeightField</code> 可选；
            <code class="font-mono-code">heightScale</code> 默认 1.0、
            <code class="font-mono-code">defaultHeight</code> 默认 10.0、
            <code class="font-mono-code">color</code> 默认 #E2E8F0。任务完成后到「三维模型数据集」查看并发布为
            3D Tiles 图层，再在 2D/3D 浏览中切换 Cesium 预览。
          </div>
        </NAlert>

        <NAlert v-if="isImageryTilesJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">影像瓦片切片（build_imagery_tiles）</span>：仅适用于 ready
            状态的 imagery 数据集；后端会自动创建派生影像数据集并输出 Web Mercator XYZ 瓦片。
            <code class="font-mono-code">minZoom</code> 0–22 默认 0，
            <code class="font-mono-code">maxZoom</code> 0–22 默认 14 且不小于 minZoom；
            <code class="font-mono-code">format</code> 可选 png / webp / jpg（默认 png），
            <code class="font-mono-code">tileSize</code> 可选 256 / 512（默认 256），
            <code class="font-mono-code">resampling</code> 可选 bilinear / nearest / cubic（默认 bilinear），
            <code class="font-mono-code">outputName</code> 可选。完成后到「栅格影像数据集」查看并发布。
          </div>
        </NAlert>

        <NAlert v-if="isPackage3DTilesJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">打包 3D Tiles（package_3dtiles）</span>：适用于上传后的
            model_3d 数据集——支持 3D Tiles ZIP 包（根目录含
            <code class="font-mono-code">tileset.json</code>）或单
            <code class="font-mono-code">.glb</code> / <code class="font-mono-code">.gltf</code>
            自动封装为 3D Tiles；控制面按 rawKey 后缀分流，
            <code class="font-mono-code">.zip</code>、<code class="font-mono-code">.3ds</code>
            等非单体模型后缀会进入本算子（上传成功时已自动投递，通常无需手动新建）。参数为
            <code class="font-mono-code">{}</code>；Worker 校验并打包
            <code class="font-mono-code">tileset.json</code> 与模型文件至
            <code class="font-mono-code">gis-models</code>（<code class="font-mono-code">models/{datasetId}/</code>），
            将 <code class="font-mono-code">tileCount</code> / <code class="font-mono-code">fileFormats</code> /
            <code class="font-mono-code">geometricError</code> 等 3D Tiles 元数据写入数据集；完成后到「三维模型数据集」查看
            「3D Tiles 元数据」并发布为 <code class="font-mono-code">3dtiles</code> 1.0 / 1.1 服务，在 Cesium 中预览。
            <code class="font-mono-code">heavy</code> 队列；各后缀的 Worker 解析支持以 gis-processor 为准。
          </div>
        </NAlert>

        <NAlert v-if="isConvertModelJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">三维模型格式转换（convert_model_3d）</span>：仅适用于含 rawKey 的
            model_3d 数据集；后端会自动创建派生三维模型数据集并转换格式。
            <code class="font-mono-code">targetFormat</code> 可选 glb / gltf / obj / 3dtiles；
            <code class="font-mono-code">upAxis</code> 可选 Y / Z，
            <code class="font-mono-code">scale</code> 默认 1.0，
            <code class="font-mono-code">draco</code> 默认 false，
            <code class="font-mono-code">outputName</code> 可选。完成后到「三维模型数据集」查看：转换为 glb / gltf /
            obj 时查看「单体模型元数据」并发布为 <code class="font-mono-code">three_model</code> 服务（Three.js
            预览）；转换为 3dtiles 时查看「3D Tiles 元数据」并发布为 <code class="font-mono-code">3dtiles</code>
            服务（Cesium 预览）。
          </div>
        </NAlert>

        <NAlert v-if="isReprojectJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">坐标系重投影（reproject）</span>：适用于 ready 状态的 vector 或 imagery
            数据集；将源数据重投影到目标 EPSG 坐标系。
            <code class="font-mono-code">targetSrid</code> 须为 2000–100000 的整数（默认 4490，即 EPSG:4490），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（EPSG:{targetSrid}）」）。
            后端会自动创建与源同类别的派生数据集（vector → vector，imagery → imagery）；任务完成后到对应类别数据集页（矢量数据集
            或栅格影像数据集）查看并发布。<code class="font-mono-code">heavy</code> 队列。
          </div>
        </NAlert>

        <NAlert v-if="isSimplifyJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">矢量抽稀简化（simplify）</span>：仅适用于 ready 状态的 vector 数据集；按容差抽稀几何节点。
            <code class="font-mono-code">tolerance</code> 必须大于 0（默认 0.0001，步进 0.0001），
            <code class="font-mono-code">preserveTopology</code> 为布尔开关（默认 true，保留拓扑），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（抽稀）」）。
            后端会自动创建派生矢量数据集；任务完成后到「矢量数据集」查看并发布。<code class="font-mono-code">heavy</code> 队列。
          </div>
        </NAlert>

        <NAlert v-if="isContourJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">DEM 等高线提取（contour）</span>：仅适用于 ready 状态的 terrain 数据集；按等高距从 DEM 提取等高线。
            <code class="font-mono-code">interval</code> 必须大于 0（单位米，默认 50.0，步进 5），
            <code class="font-mono-code">elevationField</code> 须匹配
            <code class="font-mono-code">/^[A-Za-z_][A-Za-z0-9_]{0,63}$/</code>（默认 elevation），
            <code class="font-mono-code">outputName</code> 可选（默认「源名称（等高线）」）。
            后端会从 terrain 数据集派生矢量（vector）数据集；任务完成后到「矢量数据集」查看并发布。<code class="font-mono-code">heavy</code> 队列。
          </div>
        </NAlert>

        <NAlert v-if="isIngestThreeModelJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">Three.js 模型入库（ingest_three_model）</span>：适用于上传后的
            model_3d 单体模型数据集（控制面按 rawKey 后缀自动分流：<code class="font-mono-code">.glb</code> /
            <code class="font-mono-code">.gltf</code> / <code class="font-mono-code">.obj</code> /
            <code class="font-mono-code">.fbx</code> / <code class="font-mono-code">.stl</code> /
            <code class="font-mono-code">.ply</code> → <code class="font-mono-code">ingest_three_model</code>；
            其余后缀如 <code class="font-mono-code">.zip</code> / <code class="font-mono-code">.3ds</code> →
            <code class="font-mono-code">package_3dtiles</code>；上传成功时已自动投递对应任务，通常无需手动新建）。参数为
            <code class="font-mono-code">{}</code>；Worker 会安全解析 GLB / GLTF / OBJ / FBX / STL / PLY / ZIP，
            提取包围盒、网格数、顶点数、三角面数与动画列表写入数据集元数据，并将单体模型产物上传到
            <code class="font-mono-code">gis-models</code>（<code class="font-mono-code">three/{datasetId}/</code>）；
            完成后到「三维模型数据集」查看「单体模型元数据」并发布为 <code class="font-mono-code">three_model</code> 1.0
            服务，在 Three.js 预览工作台体验交互与动画。<code class="font-mono-code">heavy</code>
            队列；真实入库依赖 gis-processor v1.7。
          </div>
        </NAlert>

        <NAlert v-if="isIngestGravityFieldJobType" type="warning" class="mb-4" :show-icon="true">
          <div class="text-xs leading-relaxed">
            <span class="font-medium">重力数据入库（ingest_gravity_field）</span>：仅适用于上传后的
            gravity_field 数据集（上传成功时已自动投递同类型入库任务）。参数为
            <code class="font-mono-code">{}</code>；Worker 解析 NetCDF / GeoTIFF / 球谐系数 / CSV / JSON / ZIP，
            按历元生成 <code class="font-mono-code">frames/{index:04d}.f32</code>（小端 Float32，北到南行优先）与
            <code class="font-mono-code">manifest.json</code>（含物理量、单位、网格、值域、时变与历元信息）；
            完成后到「重力数据集」查看「重力数据元数据」，并发布为 <code class="font-mono-code">gravity_field</code> 1.0 服务，
            在 Cesium 中查看色带、3D 起伏、点查与时间轴。<code class="font-mono-code">heavy</code> 队列；真实入库依赖 gis-processor v1.7。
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
            <span class="font-medium">钻孔地质建模（build_geology_model）</span>：仅适用于含
            <code class="font-mono-code">rawKey</code> 的 <code class="font-mono-code">geology</code>
            数据集（不要求 ready）；直接对源数据集建模，不创建派生数据集。
            参数：<code class="font-mono-code">srid</code> 必填整数（2000–100000，需显式指定，模板默认 4490），
            <code class="font-mono-code">interpolation</code> 可选 kriging / rbf / idw（默认 kriging），
            <code class="font-mono-code">gridSize</code> 可选 10–500 的整数（默认 100），
            <code class="font-mono-code">bufferRatio</code> 可选 0–1 的数值（默认 0.1），
            <code class="font-mono-code">schemeId</code> 可选正整数（绑定配色方案，缺省使用默认方案）。
            提交后数据集状态置为 <code class="font-mono-code">processing</code>；任务完成后产物写入
            <code class="font-mono-code">geology/{datasetId}</code>（manifest.json / boreholes.json /
            model.glb / strata/*.glb / surfaces.bin），并将数据集标记为
            <code class="font-mono-code">ready</code>，可在「地质模型数据集」查看「地质模型元数据」。
            属于 <code class="font-mono-code">heavy</code> 队列；推荐在「数据集管理 → 地质模型」的「地质建模」页签完成上传、质检与建模。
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
            当前任务默认路由至
            <NTag size="tiny" :type="expectedQueue === 'light' ? 'info' : 'warning'" :bordered="false">
              {{ expectedQueue }}
            </NTag>
            队列（<code>probe</code> → <code>light</code>，其余计算/入库/打包/建模任务 → <code>heavy</code>）。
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
            <span class="ml-1 hidden text-[11px] text-slate-500 sm:inline">任务参数 params（JSON），已按任务类型预填默认模板</span>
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
              <NFormItem label="任务参数 params（JSON 对象）">
                <NInput
                  v-model:value="createForm.paramsText"
                  type="textarea"
                  :rows="6"
                  class="font-mono-code"
                  placeholder="{}"
                />
              </NFormItem>
              <div class="studio-hint pb-1">
                已按「数据集 + 任务类型」填入默认模板，无需修改可直接提交；如需自定义请保持合法 JSON
                对象格式，留空等同于 <code class="font-mono-code">{}</code>。
              </div>
            </div>
            <div v-else key="jobs-adv-closed" class="studio-hint mt-1">
              已按当前任务类型填入默认参数模板，可直接提交；展开「高级选项」可查看或编辑 JSON。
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
            <NDescriptionsItem label="队列">
              <StatusBadge kind="jobQueue" :value="activeJob.queue" />
            </NDescriptionsItem>
            <NDescriptionsItem label="状态">
              <StatusBadge kind="jobStatus" :value="activeJob.status" />
            </NDescriptionsItem>
            <NDescriptionsItem label="workerId">
              <span class="font-mono-code text-xs">{{ activeJob.workerId || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="leaseUntil">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.leaseUntil) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="retryCount">
              {{ activeJob.retryCount ?? 0 }}
            </NDescriptionsItem>
            <NDescriptionsItem label="traceId">
              <span class="font-mono-code text-xs break-all">{{ activeJob.traceId || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="幂等键 idempotencyKey">
              <span class="font-mono-code text-xs break-all">{{ activeJob.idempotencyKey || '-' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="开始执行 startedAt">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.startedAt) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="完成时间 finishedAt">
              <span class="font-mono-code text-xs">{{ formatDateTime(activeJob.finishedAt) }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="创建时间">
              {{ formatDateTime(activeJob.createdAt) }}
            </NDescriptionsItem>
            <NDescriptionsItem label="更新时间">
              {{ formatDateTime(activeJob.updatedAt) }}
            </NDescriptionsItem>
          </NDescriptions>

          <JsonViewer title="任务参数 paramsJson" :value="activeJob.paramsJson" max-height="240px" />
        </div>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>
