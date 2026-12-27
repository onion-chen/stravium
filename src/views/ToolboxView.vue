<script setup lang="ts">
import { computed, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch, type Component } from 'vue'
import { useRoute } from 'vue-router'
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NDescriptions,
  NDescriptionsItem,
  NDrawer,
  NDrawerContent,
  NEmpty,
  NIcon,
  NInput,
  NPagination,
  NProgress,
  NSelect,
  NSpin,
  NTag,
  NTooltip,
  type DataTableColumns,
} from 'naive-ui'
import {
  CopyOutline,
  CubeOutline,
  EarthOutline,
  EyeOutline,
  GitNetworkOutline,
  HammerOutline,
  ImageOutline,
  LayersOutline,
  PlaySkipForwardOutline,
  RefreshOutline,
  SettingsOutline,
} from '@vicons/ionicons5'
import { getDataset } from '@/api/datasets'
import {
  cancelToolboxJob,
  getToolboxJob,
  getToolboxSettings,
  listToolboxJobs,
  listToolboxTools,
  retryToolboxJob,
} from '@/api/toolbox'
import EmptyState from '@/components/EmptyState.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ToolboxJobCreateDrawer from '@/components/toolbox/ToolboxJobCreateDrawer.vue'
import ToolboxSettingsDialog from '@/components/toolbox/ToolboxSettingsDialog.vue'
import { dialog, message } from '@/utils/discrete'
import { copyText, formatBytes, formatDateTime } from '@/utils/format'
import {
  TOOLBOX_INPUT_MODE_LABELS,
  TOOLBOX_JOB_STATUS_OPTIONS,
  TOOLBOX_JOB_TYPE_LABELS,
  defaultToolboxToolForCategory,
  formatToolboxExtensions,
  groupToolboxTools,
  hasActiveToolboxJobs,
  isToolboxJobActive,
  resolveToolboxToolQuery,
} from '@/utils/toolbox'
import type { ToolboxJob, ToolboxJobStatus, ToolboxSetting, ToolboxTool } from '@/types/toolbox'

const route = useRoute()

/* ------------------------------ 工具与数据目录 ------------------------------ */

const tools = ref<ToolboxTool[]>([])
const loadingTools = ref(true)
const toolsError = ref('')
const toolGroups = computed(() => groupToolboxTools(tools.value))

const settings = ref<ToolboxSetting | null>(null)
const loadingSettings = ref(true)
const settingsError = ref('')
const settingsDialogShow = ref(false)
const refreshingAll = ref(false)

const STANDARD_DIR_LABELS: Record<string, string> = {
  inputs: '输入文件',
  tiles3d: '三维切片成果',
  postprocess: '后处理成果',
  imagery: '影像成果',
  terrain: '地形成果',
  vector: '矢量成果',
  tmp: '临时文件',
}

const standardDirItems = computed(() => {
  const map = settings.value?.standardDirs ?? {}
  return Object.entries(map).map(([key, rel]) => ({
    key,
    rel,
    label: STANDARD_DIR_LABELS[key] ?? rel,
  }))
})

const usableSpaceLabel = computed(() => {
  if (!settings.value) return '未知'
  if (settings.value.usableSpaceBytes == null) return '未知'
  return formatBytes(settings.value.usableSpaceBytes)
})

const groupIconMap: Record<string, Component> = {
  imagery: ImageOutline,
  terrain: EarthOutline,
  vector: GitNetworkOutline,
  tiles3d: CubeOutline,
  postprocess: LayersOutline,
}

function groupIcon(group: string): Component {
  return groupIconMap[group] ?? HammerOutline
}

async function loadTools(): Promise<void> {
  loadingTools.value = true
  toolsError.value = ''
  try {
    tools.value = await listToolboxTools({ silentError: true })
  } catch {
    toolsError.value = '工具列表没有加载出来，请检查网络或稍后重试。'
  } finally {
    loadingTools.value = false
  }
  if (tools.value.length) void applyDeepLink()
}

async function loadSettings(): Promise<void> {
  loadingSettings.value = true
  settingsError.value = ''
  try {
    settings.value = await getToolboxSettings({ silentError: true })
  } catch {
    settingsError.value = '数据目录信息没有读取出来，请检查网络或稍后重试。'
  } finally {
    loadingSettings.value = false
  }
}

async function refreshAll(): Promise<void> {
  if (refreshingAll.value) return
  refreshingAll.value = true
  try {
    await Promise.all([loadSettings(), loadTools(), loadJobs()])
  } finally {
    refreshingAll.value = false
  }
}

function handleSettingsSaved(next: ToolboxSetting): void {
  settings.value = next
  settingsError.value = ''
  // 数据目录变化后产物完整路径会变化，刷新当前任务列表即可。
  void loadJobs({ background: true })
}

/* --------------------------------- 工具任务 --------------------------------- */

const jobsSectionRef = ref<HTMLElement | null>(null)
const jobs = ref<ToolboxJob[]>([])
const jobsTotal = ref(0)
const jobsLoading = ref(false)
const jobsRefreshing = ref(false)
const jobsError = ref('')

interface JobsQuery {
  page: number
  size: number
  toolType: string
  status: ToolboxJobStatus | ''
  keyword: string
}

const query = reactive<JobsQuery>({
  page: 1,
  size: 10,
  toolType: '',
  status: '',
  keyword: '',
})
const keywordDraft = ref('')
let keywordTimer: ReturnType<typeof setTimeout> | null = null

const hasJobFilters = computed(() => Boolean(query.toolType || query.status || query.keyword))

const toolTypeFilterOptions = computed(() => {
  const source = tools.value.length
    ? tools.value.map((tool) => ({ label: tool.name, value: tool.toolType }))
    : Object.entries(TOOLBOX_JOB_TYPE_LABELS).map(([value, label]) => ({ label, value }))
  return [{ label: '全部工具', value: '' }, ...source]
})

let jobsSeq = 0

async function loadJobs(options: { background?: boolean } = {}): Promise<void> {
  const seq = ++jobsSeq
  if (options.background) {
    jobsRefreshing.value = true
  } else {
    jobsLoading.value = true
    jobsError.value = ''
  }
  try {
    const res = await listToolboxJobs(
      {
        page: query.page,
        size: query.size,
        toolType: query.toolType || undefined,
        status: query.status || undefined,
        keyword: query.keyword || undefined,
      },
      { silentError: true },
    )
    if (seq !== jobsSeq) return
    jobs.value = res.list
    jobsTotal.value = Number(res.total ?? 0)
    jobsError.value = ''
    // 详情抽屉打开时，用最新列表数据同步一次（若当前详情任务在列表中）。
    if (detailShow.value && detailJob.value) {
      const matched = res.list.find((job) => job.id === detailJob.value?.id)
      if (matched) detailJob.value = matched
    }
  } catch {
    if (seq !== jobsSeq) return
    if (!options.background) {
      jobsError.value = '任务列表没有加载出来，请检查网络或稍后重试。'
      jobs.value = []
      jobsTotal.value = 0
    }
  } finally {
    if (seq === jobsSeq) {
      if (options.background) jobsRefreshing.value = false
      else jobsLoading.value = false
    }
  }
}

function applyFilters(): void {
  query.page = 1
  void loadJobs()
}

function onKeywordInput(value: string): void {
  keywordDraft.value = value
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => {
    keywordTimer = null
    applyKeywordNow()
  }, 350)
}

function applyKeywordNow(): void {
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = null
  }
  const next = keywordDraft.value.trim()
  if (next === query.keyword) return
  query.keyword = next
  query.page = 1
  void loadJobs()
}

function clearFilters(): void {
  keywordDraft.value = ''
  query.keyword = ''
  query.toolType = ''
  query.status = ''
  query.page = 1
  void loadJobs()
}

function handlePageChange(page: number): void {
  query.page = page
  void loadJobs()
}

function handlePageSizeChange(size: number): void {
  query.size = size
  query.page = 1
  void loadJobs()
}

/* --------------------------------- 轮询刷新 --------------------------------- */

let pollTimer: ReturnType<typeof setInterval> | null = null
const POLL_INTERVAL_MS = 3000

async function pollTick(): Promise<void> {
  if (typeof document !== 'undefined' && document.hidden) return
  await loadJobs({ background: true })
  const current = detailJob.value
  if (detailShow.value && current && isToolboxJobActive(current)) {
    try {
      const fresh = await getToolboxJob(current.id, { silentError: true })
      if (detailShow.value && detailJob.value && detailJob.value.id === fresh.id) {
        detailJob.value = fresh
      }
    } catch {
      // 详情刷新失败时保留上一次的内容，等待下一轮
    }
  }
}

function ensurePolling(): void {
  if (pollTimer) return
  pollTimer = setInterval(() => {
    void pollTick()
  }, POLL_INTERVAL_MS)
}

function stopPolling(): void {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

watch(
  () => jobs.value.map((job) => job.status).join(','),
  () => {
    if (hasActiveToolboxJobs(jobs.value)) ensurePolling()
    else stopPolling()
  },
)

/* -------------------------------- 重试与取消 -------------------------------- */

const busyJobs = reactive<Record<number, boolean>>({})

function canRetryJob(job: ToolboxJob): boolean {
  return job.status === 'failed' || job.status === 'canceled'
}

function canCancelJob(job: ToolboxJob): boolean {
  return job.status === 'pending' || job.status === 'running'
}

async function handleRetry(job: ToolboxJob): Promise<void> {
  if (busyJobs[job.id]) return
  busyJobs[job.id] = true
  try {
    await retryToolboxJob(job.id)
    message.success('已重新提交，稍后会继续处理')
    await loadJobs({ background: true })
  } catch {
    // 全局错误提示已说明原因；刷新一次以同步最新状态
    void loadJobs({ background: true })
  } finally {
    delete busyJobs[job.id]
  }
}

function handleCancel(job: ToolboxJob): void {
  if (busyJobs[job.id]) return
  dialog.warning({
    title: '取消这个任务？',
    content: `任务「${job.taskName}」将停止执行。取消后如果需要继续，可以再点「重试」。`,
    positiveText: '取消任务',
    negativeText: '再想想',
    onPositiveClick: async () => {
      busyJobs[job.id] = true
      try {
        await cancelToolboxJob(job.id)
        message.success('任务已取消')
        await loadJobs({ background: true })
      } catch {
        void loadJobs({ background: true })
      } finally {
        delete busyJobs[job.id]
      }
    },
  })
}

async function handleCopyOutput(job: ToolboxJob): Promise<void> {
  const text = job.outputFullPath || job.outputDir
  if (!text) return
  await copyText(text, '产物位置已复制')
}

function jobPercent(job: ToolboxJob): number {
  if (job.status === 'succeeded') return 100
  const raw = Number(job.progress ?? 0)
  if (!Number.isFinite(raw)) return 0
  return Math.max(0, Math.min(100, Math.round(raw)))
}

function jobProgressStatus(job: ToolboxJob): 'default' | 'success' | 'error' | 'warning' | 'info' {
  if (job.status === 'failed') return 'error'
  if (job.status === 'succeeded') return 'success'
  if (job.status === 'canceled') return 'warning'
  return 'info'
}

/* --------------------------------- 任务详情 --------------------------------- */

const detailShow = ref(false)
const detailJob = ref<ToolboxJob | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
let detailSeq = 0

async function openDetail(job: ToolboxJob): Promise<void> {
  detailShow.value = true
  detailJob.value = job
  detailError.value = ''
  const seq = ++detailSeq
  detailLoading.value = true
  try {
    const fresh = await getToolboxJob(job.id, { silentError: true })
    if (seq !== detailSeq) return
    detailJob.value = fresh
  } catch {
    if (seq !== detailSeq) return
    detailError.value = '任务详情没有刷新成功，下面先显示列表里的信息。'
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

function parseJson(raw: string | null | undefined): unknown {
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return raw
  }
}

const detailParamsText = computed(() => {
  const job = detailJob.value
  if (!job) return ''
  const parsed = parseJson(job.paramsJson)
  if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
    // 数据目录与产物位置已单独展示，这里保留提交的输入与工具参数，便于核对。
    const hidden = new Set(['dataDir', 'outputDir'])
    const visible: Record<string, unknown> = {}
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (!hidden.has(key)) visible[key] = value
    }
    if (Object.keys(visible).length === 0) return ''
    return JSON.stringify(visible, null, 2)
  }
  if (typeof parsed === 'string' && parsed.trim() && parsed.trim() !== '{}') return parsed
  return ''
})

const detailResultText = computed(() => {
  const parsed = parseJson(detailJob.value?.resultJson)
  if (parsed == null) return ''
  if (typeof parsed === 'string') return parsed.trim() && parsed.trim() !== '{}' ? parsed : ''
  if (typeof parsed === 'object' && Object.keys(parsed as Record<string, unknown>).length === 0) {
    return ''
  }
  return JSON.stringify(parsed, null, 2)
})

/** 重投影任务的目标坐标系展示：优先使用后端解析的名称，缺省回退到 EPSG 编号。 */
const detailTargetCrsText = computed(() => {
  const parsed = parseJson(detailJob.value?.paramsJson)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return ''
  const params = parsed as Record<string, unknown>
  if (params.targetSrid == null) return ''
  const srid = String(params.targetSrid)
  const crsName = typeof params.targetCrsName === 'string' ? params.targetCrsName.trim() : ''
  return crsName ? `${crsName}（EPSG:${srid}）` : `EPSG:${srid}`
})

/* ---------------------------------- 任务表格 --------------------------------- */

const rowKey = (row: ToolboxJob): number => row.id

const rowProps = (row: ToolboxJob): Record<string, string> => ({
  'data-testid': 'toolbox-job-row',
  'data-job-id': String(row.id),
  'data-status': row.status,
})

const columns: DataTableColumns<ToolboxJob> = [
  {
    title: '任务',
    key: 'taskName',
    minWidth: 200,
    render: (row) =>
      h('div', { class: 'tb-job-main', 'data-testid': 'toolbox-job-name' }, [
        h('span', { class: 'tb-job-name', title: row.taskName }, row.taskName),
        h('span', { class: 'tb-job-sub' }, [
          h('span', { class: 'font-mono-code' }, `#${row.id}`),
          h('span', null, ' · '),
          h('span', null, row.toolName || '未知工具'),
        ]),
      ]),
  },
  {
    title: '状态',
    key: 'status',
    width: 92,
    render: (row) => h(StatusBadge, { kind: 'jobStatus', value: row.status }),
  },
  {
    title: '进度',
    key: 'progress',
    width: 150,
    render: (row) =>
      h(
        'div',
        {
          class: 'tb-progress',
          'data-testid': 'toolbox-job-progress',
          'data-progress': jobPercent(row),
        },
        [
          h(NProgress, {
            type: 'line',
            percentage: jobPercent(row),
            status: jobProgressStatus(row),
            processing: row.status === 'running',
            indicatorPlacement: 'inside',
            height: 16,
          }),
        ],
      ),
  },
  {
    title: '产物位置',
    key: 'outputDir',
    minWidth: 220,
    render: (row) => {
      if (!row.outputDir) return h('span', { class: 'tb-faint' }, '—')
      return h('div', { class: 'tb-output-cell' }, [
        h(
          'span',
          {
            class: 'tb-output-path font-mono-code',
            title: row.outputFullPath || row.outputDir,
          },
          row.outputDir,
        ),
        h(
          'span',
          { class: 'tb-copy-wrap', 'data-testid': 'toolbox-job-copy', 'data-job-id': row.id },
          [
            h(
              NButton,
              {
                size: 'tiny',
                quaternary: true,
                circle: true,
                title: '复制产物位置',
                'aria-label': '复制产物位置',
                onClick: () => void handleCopyOutput(row),
              },
              { icon: () => h(NIcon, { size: 14 }, { default: () => h(CopyOutline) }) },
            ),
          ],
        ),
      ])
    },
  },
  {
    title: '创建时间',
    key: 'createdAt',
    width: 150,
    render: (row) =>
      h('span', { class: 'tb-time font-mono-code' }, formatDateTime(row.createdAt)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 190,
    render: (row) =>
      h('div', { class: 'tb-job-actions', 'data-job-id': row.id }, [
        h(
          NButton,
          {
            size: 'tiny',
            secondary: true,
            'data-testid': 'toolbox-job-detail',
            'data-job-id': row.id,
            onClick: () => void openDetail(row),
          },
          {
            default: () => '详情',
            icon: () => h(NIcon, { size: 14 }, { default: () => h(EyeOutline) }),
          },
        ),
        canRetryJob(row)
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'warning',
                loading: Boolean(busyJobs[row.id]),
                'data-testid': 'toolbox-job-retry',
                'data-job-id': row.id,
                onClick: () => void handleRetry(row),
              },
              { default: () => '重试' },
            )
          : null,
        canCancelJob(row)
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'error',
                loading: Boolean(busyJobs[row.id]),
                'data-testid': 'toolbox-job-cancel',
                'data-job-id': row.id,
                onClick: () => handleCancel(row),
              },
              { default: () => '取消' },
            )
          : null,
      ]),
  },
]

/* ---------------------------------- 创建抽屉 --------------------------------- */

const createShow = ref(false)
const createTool = ref<ToolboxTool | null>(null)
const createInitialDatasetId = ref<number | null>(null)

function openCreate(tool: ToolboxTool, options: { initialDatasetId?: number | null } = {}): void {
  createTool.value = tool
  createInitialDatasetId.value = options.initialDatasetId ?? null
  createShow.value = true
}

function handleToolCardMove(event: PointerEvent): void {
  const el = event.currentTarget as HTMLElement | null
  if (!el) return
  const rect = el.getBoundingClientRect()
  el.style.setProperty('--card-x', `${event.clientX - rect.left}px`)
  el.style.setProperty('--card-y', `${event.clientY - rect.top}px`)
}

/* ------------------------------ 外部入口深链解析 ----------------------------- */

let lastDeepLinkKey = ''

function queryText(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (Array.isArray(value) && typeof value[0] === 'string') return value[0].trim()
  return ''
}

/**
 * 支持从数据集页、任务中心或旧 /processing 链接进入：
 * - ?tool=toolbox_xxx 或旧短名（imagery / terrain / model / extrude / reproject / simplify / contour）
 * - ?datasetId=123（工具支持数据集输入时自动带入并选中）
 * 仅带 datasetId 时，按数据集类别选择默认工具；同一组参数只处理一次，避免刷新列表时反复弹窗。
 */
async function applyDeepLink(): Promise<void> {
  if (!tools.value.length) return
  const rawTool = queryText(route.query.tool)
  const rawDataset = queryText(route.query.datasetId)
  if (!rawTool && !rawDataset) return
  const key = `${rawTool}|${rawDataset}`
  if (key === lastDeepLinkKey) return

  let toolType = resolveToolboxToolQuery(rawTool)
  const datasetId = /^\d+$/.test(rawDataset) ? Number(rawDataset) : null
  if (!toolType && datasetId != null) {
    try {
      const dataset = await getDataset(datasetId)
      toolType = defaultToolboxToolForCategory(dataset.category)
    } catch {
      return
    }
  }
  if (!toolType) return
  const tool = tools.value.find((item) => item.toolType === toolType)
  if (!tool) return

  lastDeepLinkKey = key
  openCreate(tool, { initialDatasetId: datasetId })
}

watch(
  () => [route.query.tool, route.query.datasetId],
  () => {
    lastDeepLinkKey = ''
    void applyDeepLink()
  },
)

async function handleSubmitted(): Promise<void> {
  createShow.value = false
  createInitialDatasetId.value = null
  // 新任务排在列表最前：清空筛选并回到第一页，确保提交后立刻能看到。
  keywordDraft.value = ''
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = null
  }
  query.keyword = ''
  query.toolType = ''
  query.status = ''
  query.page = 1
  await loadJobs()
  await nextTick()
  jobsSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

/* ---------------------------------- 生命周期 --------------------------------- */

onMounted(() => {
  void (async () => {
    await loadSettings()
    await Promise.all([loadTools(), loadJobs()])
    // 数据目录尚不存在时，第一次读取目录/任务会按配置自动建好标准子目录；
    // 这里再读一次目录状态，避免页面一直显示「目录不存在」。
    if (settings.value && !settings.value.exists) await loadSettings()
  })()
})

onBeforeUnmount(() => {
  stopPolling()
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = null
  }
})
</script>

<template>
  <div class="tb-page space-y-4" data-testid="toolbox-page">
    <!-- 页头：标题 + 数据工作目录 -->
    <NCard
      size="small"
      class="hud-card relative overflow-hidden"
      content-style="padding: 0;"
      data-tour="toolbox-toolbar"
      data-testid="toolbox-toolbar"
    >
      <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
      <div class="relative px-5 py-5 sm:px-6 sm:py-6">
        <div class="tb-hero-glow pointer-events-none absolute -right-16 -top-24 h-64 w-64 rounded-full" aria-hidden="true" />
        <div class="relative flex flex-wrap items-start justify-between gap-4">
          <div class="flex min-w-0 items-start gap-3.5">
            <div class="tb-hero-icon flex h-12 w-12 shrink-0 items-center justify-center rounded-xl">
              <NIcon size="26"><HammerOutline /></NIcon>
            </div>
            <div class="min-w-0">
              <div class="tb-kicker font-mono-code text-[11px] tracking-[0.18em]">
                DATA STUDIO <span class="tb-faint">/</span> <span class="tb-faint">/toolbox</span>
              </div>
              <h2 class="tb-title m-0 mt-1.5 text-xl font-semibold">数据工坊</h2>
              <p class="tb-desc m-0 mt-1.5 max-w-2xl text-xs leading-relaxed">
                栅格与影像、地形、矢量、三维模型与瓦片后处理，20 类单职责工具各管一件事；选工具、挑输入、设参数，提交后就能在下方看进度和产物。
              </p>
              <div class="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-code text-[11px]">
                <span class="tb-stat"><strong>{{ tools.length || 20 }}</strong> 类工具</span>
                <span class="tb-stat"><strong>{{ toolGroups.length || 5 }}</strong> 大分组</span>
                <span class="tb-stat">一个数据目录</span>
              </div>
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <NButton
              secondary
              data-tour="toolbox-settings-btn"
              data-testid="toolbox-settings-btn"
              @click="settingsDialogShow = true"
            >
              <template #icon><NIcon><SettingsOutline /></NIcon></template>
              数据目录设置
            </NButton>
            <NButton secondary :loading="refreshingAll" data-testid="toolbox-refresh" @click="refreshAll">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              刷新
            </NButton>
          </div>
        </div>
      </div>

      <!-- 数据工作目录概况 -->
      <div class="tb-dir-strip relative border-t px-5 py-4 sm:px-6">
        <div v-if="settingsError" data-testid="toolbox-settings-error">
          <NAlert type="error" :bordered="false" :show-icon="true">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">{{ settingsError }}</span>
              <NButton size="tiny" secondary data-testid="toolbox-settings-retry" @click="loadSettings">
                重试
              </NButton>
            </div>
          </NAlert>
        </div>
        <div
          v-else-if="loadingSettings && !settings"
          class="tb-muted flex items-center gap-2 text-xs"
          data-testid="toolbox-settings-loading"
        >
          <NSpin size="small" /> 正在读取数据目录信息…
        </div>
        <template v-else-if="settings">
          <div class="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="tb-label text-[11px] font-medium">数据工作目录</span>
                <NTag
                  v-if="settings.exists && settings.writable"
                  size="tiny"
                  :bordered="false"
                  type="success"
                  round
                  data-testid="toolbox-settings-state"
                >
                  可正常使用
                </NTag>
                <NTag
                  v-else-if="!settings.exists"
                  size="tiny"
                  :bordered="false"
                  type="error"
                  round
                  data-testid="toolbox-settings-state"
                >
                  目录不存在
                </NTag>
                <NTag
                  v-else
                  size="tiny"
                  :bordered="false"
                  type="warning"
                  round
                  data-testid="toolbox-settings-state"
                >
                  目录不可写
                </NTag>
                <NTag
                  v-if="settings.autoCreateSubdirs"
                  size="tiny"
                  :bordered="false"
                  type="info"
                  round
                >
                  自动创建标准子目录
                </NTag>
              </div>
              <div
                class="tb-dir-path mt-1.5 font-mono-code text-xs break-all"
                :title="settings.dataDir"
                data-testid="toolbox-data-dir"
              >
                {{ settings.dataDir || '未设置' }}
              </div>
              <div class="tb-muted mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px]">
                <span>
                  剩余可用空间：<strong class="tb-strong">{{ usableSpaceLabel }}</strong>
                </span>
                <span v-if="settings.updatedAt">
                  上次更新：{{ formatDateTime(settings.updatedAt) }}
                </span>
                <span v-else>沿用默认位置</span>
              </div>
            </div>
            <div class="tb-std-dirs min-w-0" data-testid="toolbox-standard-dirs">
              <div class="tb-label mb-1.5 text-[11px] font-medium">标准子目录</div>
              <div class="flex flex-wrap gap-1.5">
                <NTooltip v-for="item in standardDirItems" :key="item.key" trigger="hover">
                  <template #trigger>
                    <span class="tb-dir-chip font-mono-code text-[11px]">{{ item.rel }}</span>
                  </template>
                  {{ item.label }} · {{ item.rel }}
                </NTooltip>
              </div>
            </div>
          </div>
          <NAlert
            v-if="!settings.exists || !settings.writable"
            type="warning"
            :bordered="false"
            class="mt-3"
            :show-icon="true"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">
                当前数据目录还不能正常读写，请到「数据目录设置」检查路径和访问权限。
              </span>
              <NButton size="tiny" secondary @click="settingsDialogShow = true">去设置</NButton>
            </div>
          </NAlert>
        </template>
        <div
          v-else
          class="tb-muted flex flex-wrap items-center justify-between gap-2 text-xs"
          data-testid="toolbox-settings-error"
        >
          <span>还没有读取到数据目录信息。</span>
          <NButton size="tiny" secondary data-testid="toolbox-settings-retry" @click="loadSettings">
            重试
          </NButton>
        </div>
      </div>
    </NCard>

    <!-- 工具卡片：五组 -->
    <NCard size="small" class="hud-card" content-style="padding: 0;" data-tour="toolbox-tools">
      <div class="flex flex-wrap items-end justify-between gap-2 px-5 pt-5 pb-1 sm:px-6">
        <div>
          <h3 class="tb-section-title m-0 text-sm font-semibold">选择工具</h3>
          <p class="tb-muted m-0 mt-1 text-[11px]">
            五组共 {{ tools.length || 20 }} 类单职责工具；点某张卡片的「开始处理」，选好输入、填好参数就能提交。
          </p>
        </div>
        <span class="tb-faint font-mono-code text-[11px]">01 / DATA PROCESSING</span>
      </div>
      <div class="px-5 pb-5 pt-3 sm:px-6">
        <div v-if="toolsError" data-testid="toolbox-tools-error">
          <NAlert type="error" :bordered="false" :show-icon="true">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">{{ toolsError }}</span>
              <NButton size="tiny" secondary data-testid="toolbox-tools-retry" @click="loadTools">
                重新加载
              </NButton>
            </div>
          </NAlert>
        </div>
        <div
          v-else-if="loadingTools && tools.length === 0"
          class="grid gap-3.5 md:grid-cols-2 xl:grid-cols-3"
          data-testid="toolbox-tools-loading"
          aria-busy="true"
        >
          <div v-for="n in 8" :key="n" class="tb-skeleton" />
        </div>
        <div v-else-if="toolGroups.length === 0" class="py-8">
          <NEmpty description="暂时没有可用工具" />
        </div>
        <div v-else class="space-y-6">
          <section
            v-for="(group, index) in toolGroups"
            :key="group.group"
            class="tb-group"
            :class="`tb-group--${group.group}`"
            data-testid="toolbox-tool-group"
            :data-group="group.group"
          >
            <div class="tb-group-head mb-3 flex flex-wrap items-center gap-2.5">
              <span class="tb-group-index font-mono-code text-[11px]">
                {{ String(index + 1).padStart(2, '0') }} / {{ String(toolGroups.length).padStart(2, '0') }}
              </span>
              <span class="tb-group-icon">
                <NIcon size="16"><component :is="groupIcon(group.group)" /></NIcon>
              </span>
              <h4 class="tb-group-title m-0 text-[13px] font-semibold">{{ group.label }}</h4>
              <span class="tb-group-count text-[11px]">{{ group.tools.length }} 个工具</span>
              <span class="tb-group-line" aria-hidden="true" />
            </div>
            <div class="grid gap-3.5 md:grid-cols-2 xl:grid-cols-3">
              <article
                v-for="tool in group.tools"
                :key="tool.toolType"
                class="tb-tool-card flex flex-col"
                data-testid="toolbox-tool-card"
                :data-tool-type="tool.toolType"
                :data-tool-name="tool.name"
                @pointermove="handleToolCardMove"
              >
                <span class="tb-tool-glare" aria-hidden="true" />
                <div class="tb-tool-inner flex flex-1 flex-col">
                <div class="flex items-start gap-3">
                  <span class="tb-tool-icon">
                    <NIcon size="18"><component :is="groupIcon(group.group)" /></NIcon>
                  </span>
                  <div class="min-w-0 flex-1">
                    <h5 class="tb-tool-name m-0 text-[13px] font-semibold leading-snug">
                      {{ tool.name }}
                    </h5>
                    <div class="mt-1.5 flex flex-wrap gap-1">
                      <span
                        v-for="mode in tool.supportedInputModes"
                        :key="mode"
                        class="tb-chip"
                      >
                        {{ TOOLBOX_INPUT_MODE_LABELS[mode] || mode }}
                      </span>
                      <span v-if="tool.supportsMultiInput" class="tb-chip tb-chip--accent">
                        可多选
                      </span>
                    </div>
                  </div>
                </div>
                <p class="tb-tool-desc m-0 mt-2.5 flex-1 text-[11.5px] leading-relaxed" :title="tool.description">
                  {{ tool.description }}
                </p>
                <div class="tb-tool-ext mt-3 text-[10.5px]">
                  <span class="tb-faint">支持格式：</span>
                  <span class="font-mono-code" :title="formatToolboxExtensions(tool.acceptedExtensions)">
                    {{ formatToolboxExtensions(tool.acceptedExtensions) || '文件或文件夹' }}
                  </span>
                </div>
                <div class="tb-tool-foot mt-3.5 flex items-center justify-between gap-2 border-t pt-3">
                  <span class="tb-faint text-[10.5px]">成果存到 outputs/{{ tool.outputCategory }}/</span>
                  <NButton
                    size="small"
                    secondary
                    type="primary"
                    data-testid="toolbox-tool-open"
                    :data-tool-type="tool.toolType"
                    @click="openCreate(tool)"
                  >
                    <template #icon><NIcon><PlaySkipForwardOutline /></NIcon></template>
                    开始处理
                  </NButton>
                </div>
                </div>
              </article>
            </div>
          </section>
        </div>
      </div>
    </NCard>

    <!-- 任务列表 -->
    <section id="toolbox-jobs" ref="jobsSectionRef">
      <NCard size="small" class="hud-card" data-tour="toolbox-jobs" data-testid="toolbox-jobs">
        <div class="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h3 class="tb-section-title m-0 text-sm font-semibold">处理任务</h3>
            <p class="tb-muted m-0 mt-1 text-[11px]">
              提交后的进度、产物位置和失败原因都在这里；有任务在跑时会自动刷新。
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <NSelect
              v-model:value="query.toolType"
              :options="toolTypeFilterOptions"
              size="small"
              class="tb-filter-tool"
              data-testid="toolbox-filter-tool"
              aria-label="按工具筛选任务"
              @update:value="applyFilters"
            />
            <NSelect
              v-model:value="query.status"
              :options="TOOLBOX_JOB_STATUS_OPTIONS"
              size="small"
              class="tb-filter-status"
              data-testid="toolbox-filter-status"
              aria-label="按状态筛选任务"
              @update:value="applyFilters"
            />
            <NInput
              :value="keywordDraft"
              clearable
              size="small"
              placeholder="搜索任务名称"
              class="tb-filter-keyword"
              data-testid="toolbox-filter-keyword"
              aria-label="按任务名称搜索"
              @update:value="onKeywordInput"
              @keyup.enter="applyKeywordNow"
            />
            <NButton
              v-if="hasJobFilters"
              size="small"
              quaternary
              type="primary"
              data-testid="toolbox-filter-clear"
              @click="clearFilters"
            >
              清空筛选
            </NButton>
            <NButton
              size="small"
              secondary
              :loading="jobsLoading"
              data-testid="toolbox-jobs-refresh"
              @click="loadJobs()"
            >
              <template #icon><NIcon :class="{ 'tb-spin': jobsRefreshing }"><RefreshOutline /></NIcon></template>
              刷新
            </NButton>
          </div>
        </div>
        <div class="mt-4">
          <NAlert
            v-if="jobsError"
            type="error"
            :bordered="false"
            class="mb-3"
            :show-icon="true"
            data-testid="toolbox-jobs-error"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">{{ jobsError }}</span>
              <NButton size="tiny" secondary data-testid="toolbox-jobs-retry" @click="loadJobs()">
                重试
              </NButton>
            </div>
          </NAlert>
          <NDataTable
            :columns="columns"
            :data="jobs"
            :loading="jobsLoading"
            :bordered="false"
            :scroll-x="1060"
            :row-key="rowKey"
            :row-props="rowProps"
            size="small"
          >
            <template #empty>
              <EmptyState
                v-if="hasJobFilters"
                text="没有符合筛选条件的任务"
                hint="换个工具、状态或关键词再试试，也可以清空筛选查看全部任务"
              />
              <EmptyState
                v-else
                text="还没有处理任务"
                hint="从上方选一个工具，点「开始处理」提交第一个任务"
              />
            </template>
          </NDataTable>
          <div v-if="jobsTotal > 0" class="mt-4 flex flex-wrap items-center justify-between gap-3">
            <span class="tb-faint text-[11px]" data-testid="toolbox-jobs-total">
              共 {{ jobsTotal }} 个任务<span v-if="hasActiveToolboxJobs(jobs)"> · 列表每 3 秒自动更新</span>
            </span>
            <NPagination
              v-model:page="query.page"
              v-model:page-size="query.size"
              :item-count="jobsTotal"
              :page-sizes="[10, 20, 50]"
              show-size-picker
              @update:page="handlePageChange"
              @update:page-size="handlePageSizeChange"
            />
          </div>
        </div>
      </NCard>
    </section>

    <!-- 设置数据目录 -->
    <ToolboxSettingsDialog v-model:show="settingsDialogShow" @saved="handleSettingsSaved" />
    <!-- 新建任务 -->
    <ToolboxJobCreateDrawer
      v-model:show="createShow"
      :tool="createTool"
      :initial-dataset-id="createInitialDatasetId"
      @submitted="handleSubmitted"
    />

    <!-- 任务详情抽屉 -->
    <NDrawer v-model:show="detailShow" width="min(560px, 100vw)" placement="right">
      <NDrawerContent :title="detailJob ? `任务详情 · #${detailJob.id}` : '任务详情'" closable>
        <div v-if="detailJob" class="space-y-4" data-testid="toolbox-job-detail-drawer">
          <div class="space-y-1.5">
            <div class="tb-muted flex items-center justify-between text-xs">
              <span>执行进度</span>
              <span class="font-mono-code">{{ jobPercent(detailJob) }}%</span>
            </div>
            <NProgress
              type="line"
              :percentage="jobPercent(detailJob)"
              :status="jobProgressStatus(detailJob)"
              :processing="detailJob.status === 'running'"
            />
          </div>

          <NAlert v-if="detailError" type="warning" :bordered="false" :show-icon="true">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">{{ detailError }}</span>
              <NButton size="tiny" secondary @click="openDetail(detailJob)">重新获取</NButton>
            </div>
          </NAlert>

          <NAlert
            v-if="detailJob.status === 'failed' && detailJob.errorMessage"
            type="error"
            title="失败原因"
            data-testid="toolbox-job-detail-error"
          >
            <pre class="tb-pre m-0 text-xs whitespace-pre-wrap break-all">{{ detailJob.errorMessage }}</pre>
          </NAlert>

          <NDescriptions bordered :column="1" label-placement="left" size="small">
            <NDescriptionsItem label="任务名称">{{ detailJob.taskName }}</NDescriptionsItem>
            <NDescriptionsItem label="使用工具">{{ detailJob.toolName || detailJob.toolType }}</NDescriptionsItem>
            <NDescriptionsItem v-if="detailTargetCrsText" label="目标坐标系">
              <span data-testid="toolbox-detail-target-crs">{{ detailTargetCrsText }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="任务状态">
              <StatusBadge kind="jobStatus" :value="detailJob.status" />
            </NDescriptionsItem>
            <NDescriptionsItem label="产物目录">
              <span class="font-mono-code text-xs break-all">{{ detailJob.outputDir || '—' }}</span>
            </NDescriptionsItem>
            <NDescriptionsItem label="产物完整路径">
              <div class="flex flex-wrap items-start gap-2">
                <span class="font-mono-code text-xs break-all" data-testid="toolbox-detail-output">
                  {{ detailJob.outputFullPath || '—' }}
                </span>
                <NButton
                  v-if="detailJob.outputFullPath || detailJob.outputDir"
                  size="tiny"
                  secondary
                  data-testid="toolbox-detail-copy"
                  @click="handleCopyOutput(detailJob)"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                  复制
                </NButton>
              </div>
            </NDescriptionsItem>
            <NDescriptionsItem label="创建时间">{{ formatDateTime(detailJob.createdAt) }}</NDescriptionsItem>
            <NDescriptionsItem label="开始处理">{{ formatDateTime(detailJob.startedAt) }}</NDescriptionsItem>
            <NDescriptionsItem label="处理结束">{{ formatDateTime(detailJob.finishedAt) }}</NDescriptionsItem>
          </NDescriptions>

          <div v-if="detailParamsText" data-testid="toolbox-detail-params">
            <div class="tb-label mb-1.5 text-[11px] font-medium">提交的参数</div>
            <pre class="tb-pre m-0 max-h-64 overflow-auto rounded-lg border p-3 text-[11px] leading-relaxed">{{ detailParamsText }}</pre>
          </div>
          <div v-if="detailResultText" data-testid="toolbox-detail-result">
            <div class="tb-label mb-1.5 text-[11px] font-medium">处理结果</div>
            <pre class="tb-pre m-0 max-h-64 overflow-auto rounded-lg border p-3 text-[11px] leading-relaxed">{{ detailResultText }}</pre>
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2 border-t pt-4" style="border-color: var(--gis-border)">
            <NButton v-if="canRetryJob(detailJob)" secondary type="warning" :loading="Boolean(busyJobs[detailJob.id])" data-testid="toolbox-detail-retry" @click="handleRetry(detailJob)">
              重试任务
            </NButton>
            <NButton v-if="canCancelJob(detailJob)" secondary type="error" :loading="Boolean(busyJobs[detailJob.id])" data-testid="toolbox-detail-cancel" @click="handleCancel(detailJob)">
              取消任务
            </NButton>
            <NButton secondary @click="detailShow = false">关闭</NButton>
          </div>
        </div>
        <div v-else-if="detailLoading" class="flex items-center justify-center gap-2 py-16 text-xs">
          <NSpin size="small" /> 正在加载任务详情…
        </div>
        <div v-else class="py-16">
          <NEmpty description="没有找到这个任务的详情" />
          <div class="mt-4 flex justify-center">
            <NButton secondary @click="detailShow = false">关闭</NButton>
          </div>
        </div>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>

<style>
/* 工具箱页面样式：全部使用 --gis-* 主题 token，深浅主题自动适配。 */
.tb-faint {
  color: var(--gis-text-muted);
}

.tb-muted {
  color: var(--gis-text-secondary);
}

.tb-strong {
  color: var(--gis-text);
  font-weight: 600;
}

.tb-label {
  color: var(--gis-text-secondary);
  letter-spacing: 0.04em;
}

.tb-kicker {
  color: var(--gis-accent);
  line-height: 1.4;
}

.tb-title {
  color: var(--gis-text);
  letter-spacing: -0.01em;
}

.tb-desc {
  color: var(--gis-text-secondary);
}

.tb-stat {
  color: var(--gis-text-muted);
}

.tb-stat strong {
  color: var(--gis-accent);
  font-weight: 600;
}

.tb-section-title {
  color: var(--gis-text);
}

.tb-hero-icon {
  color: var(--gis-accent);
  background: var(--gis-accent-soft);
  border: 1px solid var(--gis-border-strong);
  box-shadow: 0 8px 22px -14px var(--gis-accent);
}

.tb-hero-glow {
  background: var(--gis-accent-soft);
  filter: blur(42px);
  opacity: 0.85;
}

.tb-dir-strip {
  border-color: var(--gis-border) !important;
  background: color-mix(in srgb, var(--gis-bg) 38%, transparent);
}

.tb-dir-path {
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.tb-dir-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 6px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  line-height: 1.5;
  cursor: default;
  transition: border-color 160ms ease, color 160ms ease;
}

.tb-dir-chip:hover {
  border-color: var(--gis-border-strong);
  color: var(--gis-text);
}

/* 工具分组 */
.tb-group {
  --tb-accent: #64748b;
}

.tb-group--imagery {
  --tb-accent: #f59e0b;
}

.tb-group--terrain {
  --tb-accent: #10b981;
}

.tb-group--vector {
  --tb-accent: #06b6d4;
}

.tb-group--tiles3d {
  --tb-accent: #0ea5e9;
}

.tb-group--postprocess {
  --tb-accent: #8b5cf6;
}

.tb-group-head {
  min-width: 0;
}

.tb-group-index {
  color: var(--tb-accent);
  letter-spacing: 0.12em;
  flex: none;
}

.tb-group-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: var(--tb-accent);
  background: color-mix(in srgb, var(--tb-accent) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--tb-accent) 32%, transparent);
  flex: none;
}

.tb-group-title {
  color: var(--gis-text);
}

.tb-group-count {
  color: var(--gis-text-muted);
  flex: none;
}

.tb-group-line {
  flex: 1;
  min-width: 32px;
  height: 1px;
  background: linear-gradient(90deg, color-mix(in srgb, var(--tb-accent) 45%, transparent), transparent);
}

.tb-tool-card {
  position: relative;
  overflow: hidden;
  padding: 14px 14px 12px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 72%, transparent);
  transition: border-color 220ms ease, transform 220ms ease, box-shadow 260ms ease;
}

.tb-tool-inner {
  position: relative;
  z-index: 2;
}

.tb-tool-glare {
  position: absolute;
  inset: 0;
  z-index: 1;
  border-radius: inherit;
  pointer-events: none;
  opacity: 0;
  background:
    radial-gradient(
      260px circle at var(--card-x, 50%) var(--card-y, 50%),
      rgba(6, 182, 212, 0.22),
      rgba(139, 92, 246, 0.16) 38%,
      rgba(236, 72, 153, 0.12) 64%,
      transparent 82%
    ),
    radial-gradient(
      340px circle at calc(var(--card-x, 50%) + 90px) calc(var(--card-y, 50%) + 60px),
      rgba(245, 158, 11, 0.14),
      transparent 68%
    );
  transition: opacity 240ms ease;
}

html.light .tb-tool-glare {
  background:
    radial-gradient(
      260px circle at var(--card-x, 50%) var(--card-y, 50%),
      rgba(6, 182, 212, 0.24),
      rgba(59, 130, 246, 0.18) 32%,
      rgba(139, 92, 246, 0.18) 56%,
      rgba(236, 72, 153, 0.14) 76%,
      transparent 90%
    ),
    radial-gradient(
      320px circle at calc(var(--card-x, 50%) + 80px) calc(var(--card-y, 50%) + 50px),
      rgba(245, 158, 11, 0.16),
      transparent 70%
    );
}

.tb-tool-card::before {
  content: '';
  position: absolute;
  inset: 0 auto auto 0;
  z-index: 3;
  width: 100%;
  height: 2px;
  background: linear-gradient(90deg, var(--tb-accent), transparent 78%);
  opacity: 0.8;
  transition: height 220ms ease, opacity 220ms ease, box-shadow 220ms ease;
}

.tb-tool-card::after {
  content: '';
  position: absolute;
  inset: -1px;
  z-index: 3;
  padding: 2px;
  border-radius: inherit;
  pointer-events: none;
  opacity: 0;
  background: linear-gradient(
    125deg,
    #06b6d4 0%,
    #3b82f6 25%,
    #8b5cf6 50%,
    #ec4899 75%,
    #f59e0b 100%
  );
  background-size: 240% 240%;
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
  transition: opacity 240ms ease;
}

.tb-tool-card:hover {
  border-color: transparent;
  transform: translateY(-3px);
  box-shadow:
    0 14px 32px -6px rgba(59, 130, 246, 0.32),
    0 8px 22px -6px rgba(168, 85, 247, 0.28),
    0 -4px 18px -6px rgba(6, 182, 212, 0.24),
    0 6px 18px -8px rgba(236, 72, 153, 0.22);
}

.tb-tool-card:hover .tb-tool-glare {
  opacity: 1;
}

.tb-tool-card:hover::before {
  height: 3px;
  opacity: 1;
  background: linear-gradient(
    90deg,
    #06b6d4 0%,
    #3b82f6 26%,
    #8b5cf6 52%,
    #ec4899 76%,
    #f59e0b 100%
  );
  background-size: 220% 100%;
  box-shadow:
    0 2px 12px rgba(59, 130, 246, 0.45),
    0 2px 16px rgba(236, 72, 153, 0.32);
  animation: tb-prism-flow 3.2s linear infinite;
}

.tb-tool-card:hover::after {
  opacity: 1;
  animation: tb-prism-flow 3.2s linear infinite;
}

@keyframes tb-prism-flow {
  0% {
    background-position: 0% 50%;
  }
  50% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0% 50%;
  }
}

.tb-tool-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  flex: none;
  color: var(--tb-accent);
  background: color-mix(in srgb, var(--tb-accent) 13%, transparent);
  border: 1px solid color-mix(in srgb, var(--tb-accent) 30%, transparent);
}

.tb-tool-name {
  color: var(--gis-text);
}

.tb-tool-desc {
  color: var(--gis-text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.tb-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid var(--gis-border);
  color: var(--gis-text-secondary);
  font-size: 10px;
  line-height: 1.6;
  white-space: nowrap;
}

.tb-chip--accent {
  color: var(--tb-accent);
  border-color: color-mix(in srgb, var(--tb-accent) 38%, transparent);
  background: color-mix(in srgb, var(--tb-accent) 9%, transparent);
}

.tb-tool-ext {
  color: var(--gis-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-tool-foot {
  border-color: var(--gis-border) !important;
}

.tb-skeleton {
  height: 190px;
  border-radius: 12px;
  border: 1px dashed var(--gis-border);
  background: linear-gradient(90deg, transparent 20%, var(--gis-accent-soft) 50%, transparent 80%);
  background-size: 200% 100%;
  animation: tb-shimmer 1.4s ease-in-out infinite;
}

/* 筛选与任务表格 */
.tb-filter-tool {
  width: 164px;
}

.tb-filter-status {
  width: 122px;
}

.tb-filter-keyword {
  width: 190px;
}

.tb-job-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.tb-job-name {
  color: var(--gis-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-job-sub {
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-progress {
  min-width: 0;
}

.tb-output-cell {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.tb-output-path {
  flex: 1;
  min-width: 0;
  display: block;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-copy-wrap {
  flex: none;
  display: inline-flex;
}

.tb-time {
  color: var(--gis-text-muted);
  font-size: 11px;
  white-space: nowrap;
}

.tb-job-actions {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
}

.tb-pre {
  color: var(--gis-text-secondary);
  background: color-mix(in srgb, var(--gis-bg) 55%, transparent);
  border-color: var(--gis-border) !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.tb-spin {
  animation: tb-rotate 0.9s linear infinite;
}

@keyframes tb-shimmer {
  0% {
    background-position: 180% 0;
  }
  100% {
    background-position: -80% 0;
  }
}

@keyframes tb-rotate {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .tb-filter-tool,
  .tb-filter-status,
  .tb-filter-keyword {
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tb-skeleton,
  .tb-spin,
  .tb-tool-card:hover::before,
  .tb-tool-card:hover::after {
    animation: none;
  }

  .tb-tool-card,
  .tb-tool-glare,
  .tb-tool-card::before,
  .tb-tool-card::after {
    transition: none;
  }

  .tb-tool-card:hover {
    transform: none;
  }
}
</style>
