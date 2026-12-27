<script setup lang="ts">
import { computed, h, onMounted, ref, type Component } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import {
  NButton,
  NCard,
  NDataTable,
  NIcon,
  NProgress,
  NSkeleton,
  type DataTableColumns,
} from 'naive-ui'
import {
  AddOutline,
  AlertCircleOutline,
  ArrowForwardOutline,
  CloudUploadOutline,
  CompassOutline,
  ConstructOutline,
  LayersOutline,
  PulseOutline,
  RefreshOutline,
} from '@vicons/ionicons5'
import {
  OVERVIEW_CATEGORIES,
  emptyOverviewSnapshot,
  fetchOverview,
  type OverviewCategory,
  type OverviewRecentJob,
  type OverviewSnapshot,
} from '@/api/overview'
import EmptyState from '@/components/EmptyState.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import KineticNumber from '@/components/kinetic/KineticNumber.vue'
import SpotlightCard from '@/components/kinetic/SpotlightCard.vue'
import { serviceStateLabel, useServiceHealth } from '@/composables/useServiceHealth'
import { useAuthStore } from '@/stores/auth'
import { formatDateTime } from '@/utils/format'
import { formatJobTypeShortLabel } from '@/utils/gisMeta'
import { toolboxJobTypeLabel } from '@/utils/toolbox'

/**
 * 工作台概览（/）：
 * - 首屏突出「上传数据 → 数据工坊 → 发布图层 → 图层预览」4 步快速引导，并结合当前数据给出「建议下一步」；
 * - 将原先 3 张指标卡 + 3 张服务卡 + 快捷入口合并为「核心指标（含服务连通性）」单卡；
 * - 指标、六类资产分布、最近任务统一来自单次 GET /api/v1/admin/overview 聚合请求（不再并发调用
 *   datasets / jobs / layers 列表接口）；服务连通性仍由 /api/v1/ping 探针提供；
 * - 保留骨架屏、刷新、错误/重试与空态：请求失败时指标显示 “—”，分区缺失/畸形时仅降级受影响分区。
 */
type QuickStepKey = 'upload' | 'processing' | 'publish' | 'preview'

interface QuickStep {
  key: QuickStepKey
  index: string
  title: string
  desc: string
  meta: string
  to: string
  icon: Component
}

const QUICK_STEPS: QuickStep[] = [
  {
    key: 'upload',
    index: '01',
    title: '上传数据',
    desc: '上传矢量数据、栅格数据、地形数据、三维模型（含 3D Tiles 与单体模型）、重力数据，或在地质模型工作区中完成地质建模。',
    meta: '进入数据集管理',
    to: '/datasets/vector',
    icon: CloudUploadOutline,
  },
  {
    key: 'processing',
    index: '02',
    title: '数据工坊',
    desc: '栅格与影像处理、地形处理、矢量加工、三维切片、瓦片后处理与通用工具，共 6 大组 17 类单职责工具；选工具、选输入、填参数并提交。',
    meta: '6 大组 17 类工具',
    to: '/toolbox',
    icon: ConstructOutline,
  },
  {
    key: 'publish',
    index: '03',
    title: '发布图层',
    desc: '把就绪数据集发布为 WMS/WMTS、WFS、MVT、Terrain、3D Tiles、Three.js 模型、重力数据或地质模型服务。',
    meta: '新建图层',
    to: '/layers/new',
    icon: LayersOutline,
  },
  {
    key: 'preview',
    index: '04',
    title: '图层预览',
    desc: '在控制台内按数据类型或目录查找图层，叠加预览并切换 OpenLayers / Cesium / Three.js，支持要素查询与地质样式展示。',
    meta: '控制台内打开',
    to: '/layers/preview',
    icon: CompassOutline,
  },
]

const router = useRouter()
const authStore = useAuthStore()
const userName = computed(() => authStore.user?.username || '管理员')

const loading = ref(false)
/** 至少完成过一次请求（成功或失败）：失败后展示 “—”，重试时不再回到整页骨架屏 */
const loaded = ref(false)
const lastLoadedAt = ref<number | null>(null)
const requestError = ref<string | null>(null)
let overviewSeq = 0

const {
  services: serviceItems,
  onlineCount,
  probing: healthProbing,
  lastCheckedLabel,
  refreshServiceHealth,
} = useServiceHealth()

/** 单次 overview 请求的容错快照：缺失分区为 null，UI 以 “—” / 降级文案呈现。 */
const overview = ref<OverviewSnapshot>(emptyOverviewSnapshot())

const datasetStats = computed(() => overview.value.datasets)
const jobStats = computed(() => overview.value.jobs)
const layerStats = computed(() => overview.value.layers)
const recentJobs = computed<OverviewRecentJob[]>(() => overview.value.recentJobs ?? [])
const categoryStats = computed(() => overview.value.datasets?.byCategory ?? null)

/** 六类资产展示顺序与语义色标（与深空科技风色板对齐）。 */
const CATEGORY_META: {
  key: OverviewCategory
  label: string
  tone: string
  barClass: string
  hint?: string
}[] = [
  { key: 'vector', label: '矢量', tone: 'text-blue-600 dark:text-cyan-300', barClass: 'bg-cyan-400' },
  { key: 'imagery', label: '栅格数据', tone: 'text-cyan-600 dark:text-amber-300', barClass: 'bg-amber-400' },
  { key: 'terrain', label: '地形数据', tone: 'text-emerald-600 dark:text-emerald-300', barClass: 'bg-emerald-400' },
  { key: 'model_3d', label: '3D 模型', tone: 'text-violet-600 dark:text-sky-300', barClass: 'bg-sky-400', hint: '3D Tiles 与单体模型' },
  { key: 'gravity_field', label: '重力数据', tone: 'text-amber-600 dark:text-rose-300', barClass: 'bg-rose-400' },
  { key: 'geology', label: '地质模型', tone: 'text-rose-600 dark:text-indigo-300', barClass: 'bg-indigo-400', hint: '钻孔插值 · 地层 GLB' },
]

function categorySharePercent(key: OverviewCategory): number {
  const stats = categoryStats.value
  if (!stats) return 0
  const val = stats[key]
  if (typeof val !== 'number' || !Number.isFinite(val) || val <= 0) return 0
  const sum = OVERVIEW_CATEGORIES.reduce((acc, k) => {
    const item = stats[k]
    return acc + (typeof item === 'number' && Number.isFinite(item) && item > 0 ? item : 0)
  }, 0)
  return sum > 0 ? (val / sum) * 100 : 0
}

const showInitialSkeleton = computed(() => loading.value && !loaded.value)

/** 只读展示：数值缺失（未加载/请求失败/分区畸形）一律显示 “—”，避免误报为 0。 */
function displayCount(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : '—'
}

function categoryCount(key: OverviewCategory): number | null {
  return categoryStats.value?.[key] ?? null
}

/** 逐项缺失清单：仅用于提示哪些分区被降级，不影响其他分区正常展示。 */
const failedParts = computed<string[]>(() => {
  const parts: string[] = []
  const ds = overview.value.datasets
  if (!ds || ds.total === null || ds.ready === null || ds.processing === null || ds.failed === null) {
    parts.push('数据集')
  }
  if (ds) {
    const categories = ds.byCategory
    // 旧后端未返回的 geology 已在 normalizeOverview 中按 0 兼容，不会在此触发降级。
    if (categories === null || OVERVIEW_CATEGORIES.some((key) => categories[key] === null)) {
      parts.push('数据集分类')
    }
  }
  const jobs = overview.value.jobs
  if (!jobs || jobs.active === null || jobs.failed === null) parts.push('任务统计')
  const layers = overview.value.layers
  if (!layers || layers.total === null || layers.publicCount === null) parts.push('图层统计')
  if (overview.value.recentJobs === null) parts.push('最近任务')
  return parts
})

/** 首次加载中的骨架屏阶段不展示失败告警；至少完成一次请求后才反映失败/降级。 */
const hasFailures = computed(() => loaded.value && failedParts.value.length > 0)
const recentJobsFailed = computed(() => loaded.value && overview.value.recentJobs === null)

const nextStepKey = computed<QuickStepKey | null>(() => {
  if (!loaded.value || requestError.value !== null) return null
  const ds = overview.value.datasets
  const ls = overview.value.layers
  if (!ds || ds.total === null || ds.ready === null || !ls || ls.total === null) return null
  if (ds.total === 0) return 'upload'
  if (ds.ready === 0) return 'processing'
  if (ls.total === 0) return 'publish'
  return 'preview'
})

const quickStartHint = computed(() => {
  if (showInitialSkeleton.value) return '正在同步平台数据状态…'
  const step = nextStepKey.value
  if (!loaded.value || step === null) return '按顺序完成四步，从原始数据到可预览的图层。'
  switch (step) {
    case 'upload':
      return '还没有数据集，从上传第一份空间数据开始。'
    case 'processing': {
      const active = jobStats.value?.active ?? null
      return active !== null && active > 0
        ? `有 ${active} 个任务处理中，可去数据工坊继续加工或查看进度。`
        : '尚无就绪数据集，去数据工坊选工具、选输入、填参数并提交。'
    }
    case 'publish':
      return `已有 ${datasetStats.value?.ready ?? 0} 个就绪数据集，可以发布第一个图层了。`
    case 'preview':
      return `已有 ${layerStats.value?.total ?? 0} 个图层发布，去图层预览查看效果。`
    default:
      return '按顺序完成四步，从原始数据到可预览的图层。'
  }
})

const lastLoadedLabel = computed(() =>
  lastLoadedAt.value
    ? new Date(lastLoadedAt.value).toLocaleTimeString('zh-CN', {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
    : '',
)

type ServiceTone = 'ok' | 'warn' | 'bad' | 'checking'

const serviceSummary = computed<{ text: string; tone: ServiceTone }>(() => {
  if (serviceItems.value.every((item) => item.state === 'checking')) {
    return { text: '探测中…', tone: 'checking' }
  }
  if (onlineCount.value === 3) return { text: '3/3 在线', tone: 'ok' }
  if (onlineCount.value === 0) return { text: '0/3 在线 · 全部离线', tone: 'bad' }
  return { text: `${onlineCount.value}/3 在线 · 部分离线`, tone: 'warn' }
})

const serviceErrors = computed(() => serviceItems.value.filter((item) => item.error))

function recentJobTypeLabel(jobType: string): string {
  return formatJobTypeShortLabel(jobType, toolboxJobTypeLabel(jobType))
}

function formatRecentJobName(row: OverviewRecentJob): string {
  const typeLabel = recentJobTypeLabel(row.jobType)
  const rawName = typeof row.taskName === 'string' ? row.taskName.trim() : ''
  if (rawName) {
    return rawName.includes(typeLabel) ? rawName : `${rawName} · ${typeLabel}`
  }
  if (row.datasetId !== null) {
    return `#${row.datasetId} · ${typeLabel}`
  }
  return typeLabel
}

const jobColumns: DataTableColumns<OverviewRecentJob> = [
  {
    title: 'ID',
    key: 'id',
    width: 80,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, `#${row.id}`),
  },
  {
    title: '任务名称',
    key: 'taskName',
    minWidth: 180,
    ellipsis: { tooltip: true },
    render: (row) => h('span', { class: 'text-xs text-slate-200' }, formatRecentJobName(row)),
  },
  {
    title: '任务类型',
    key: 'jobType',
    width: 150,
    render: (row) => h('span', { class: 'text-xs font-medium text-cyan-300' }, recentJobTypeLabel(row.jobType)),
  },
  {
    title: '队列',
    key: 'queue',
    width: 90,
    render: (row) => h(StatusBadge, { kind: 'jobQueue', value: row.queue }),
  },
  {
    title: '状态',
    key: 'status',
    width: 100,
    render: (row) => h(StatusBadge, { kind: 'jobStatus', value: row.status }),
  },
  {
    title: '进度',
    key: 'progress',
    width: 160,
    render: (row) =>
      h(NProgress, {
        type: 'line',
        percentage: Number(row.progress ?? 0),
        status: row.status === 'failed' ? 'error' : row.status === 'succeeded' ? 'success' : 'info',
        indicatorPlacement: 'inside',
        height: 16,
      }),
  },
  {
    title: '创建时间',
    key: 'createdAt',
    width: 170,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, formatDateTime(row.createdAt)),
  },
]

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message
  return '概览数据请求失败'
}

/**
 * 加载工作台概览：单次 GET /api/v1/admin/overview（不再并发调用列表接口）。
 * - 自增 seq 丢弃过期响应（快速连点刷新时旧请求晚到不会覆盖新结果，也不会提前结束 loading）；
 * - 请求失败：清空为全降级快照（全部指标 “—”、最近任务显示失败提示），保留重试入口；
 * - 请求成功但分区缺失/畸形：由 normalizeOverview 逐分区降级，不影响其他分区。
 */
async function loadOverview() {
  const seq = ++overviewSeq
  loading.value = true
  try {
    const snapshot = await fetchOverview()
    if (seq !== overviewSeq) return
    overview.value = snapshot
    requestError.value = null
    lastLoadedAt.value = Date.now()
  } catch (err) {
    if (seq !== overviewSeq) return
    overview.value = emptyOverviewSnapshot()
    requestError.value = errorText(err)
  } finally {
    if (seq === overviewSeq) {
      loaded.value = true
      loading.value = false
    }
  }
}

async function refreshAll() {
  await Promise.allSettled([loadOverview(), refreshServiceHealth()])
}

onMounted(() => {
  void loadOverview()
  void refreshServiceHealth()
})
</script>

<template>
  <div class="dash-page space-y-4">
    <!-- 欢迎语 + 全局操作 -->
    <header class="dash-hero gis-stagger-item" style="--stagger-index: 0" data-tour="dashboard-hero">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2 mb-1">
          <span class="dash-kicker font-mono-code">
            <span
              class="sonar-dot"
              :class="
                serviceSummary.tone === 'ok'
                  ? 'text-emerald-400'
                  : serviceSummary.tone === 'warn'
                    ? 'text-amber-400'
                    : serviceSummary.tone === 'bad'
                      ? 'text-rose-400'
                      : 'text-cyan-400'
              "
              style="width: 6px; height: 6px"
              aria-hidden="true"
            />
            Workbench · Telemetry Overview
          </span>
        </div>
        <h2 class="m-0 text-2xl font-bold font-display tracking-tight gis-gradient-title">
          欢迎回来，{{ userName }}
        </h2>
        <p class="m-0 mt-1 max-w-2xl text-xs leading-relaxed text-slate-400">
          从上传数据到图层预览，四步完成一次空间数据上线；下方同步汇总资产、任务与服务状态。
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <NButton secondary :loading="loading || healthProbing" @click="refreshAll">
          <template #icon><NIcon><RefreshOutline /></NIcon></template>
          刷新数据
        </NButton>
        <NButton type="primary" class="kinetic-sheen" @click="router.push('/datasets/vector')">
          <template #icon><NIcon><AddOutline /></NIcon></template>
          上传数据集
        </NButton>
      </div>
    </header>

    <!-- 4 步快速引导 -->
    <section
      class="hud-card dash-panel gis-stagger-item"
      style="--stagger-index: 1"
      aria-labelledby="dash-quick-title"
      data-section="quick-start"
      data-tour="dashboard-quick"
    >
      <div class="dash-section-head">
        <div class="dash-section-title">
          <span class="dash-section-bar" aria-hidden="true" />
          <h3 id="dash-quick-title" class="m-0 text-sm font-semibold tracking-wide text-slate-100">
            快速开始
          </h3>
          <span class="hidden sm:inline font-mono-code text-[11px] uppercase text-slate-500">
            // QUICK START · 4 STEPS
          </span>
        </div>
        <p class="dash-quick__hint" role="status">{{ quickStartHint }}</p>
      </div>

      <ol class="dash-steps">
        <li
          v-for="(step, idx) in QUICK_STEPS"
          :key="step.key"
          class="dash-steps__item gis-stagger-item"
          :style="{ '--stagger-index': idx }"
        >
          <SpotlightCard
            :beam="nextStepKey === step.key"
            hover-lift
            class="w-full"
            :accent="
              step.key === 'processing'
                ? 'rgba(251, 191, 36, 0.16)'
                : step.key === 'publish'
                  ? 'rgba(129, 140, 248, 0.18)'
                  : step.key === 'preview'
                    ? 'rgba(52, 211, 153, 0.16)'
                    : 'rgba(0, 229, 255, 0.18)'
            "
          >
            <RouterLink
              :to="step.to"
              class="dash-step"
              :class="[`dash-step--${step.key}`, { 'is-next': nextStepKey === step.key }]"
              :data-quick-step="step.key"
              :title="`${step.title}：${step.meta}`"
            >
              <span class="dash-step__top">
                <span class="dash-step__index font-mono-code" aria-hidden="true">{{ step.index }}</span>
                <span v-if="nextStepKey === step.key" class="dash-step__next">建议下一步</span>
                <span class="dash-step__icon" aria-hidden="true">
                  <NIcon size="20"><component :is="step.icon" /></NIcon>
                </span>
              </span>
              <span class="dash-step__title font-display">{{ step.title }}</span>
              <span class="dash-step__desc">{{ step.desc }}</span>
              <span class="dash-step__foot">
                <span class="dash-step__meta font-mono-code">{{ step.meta }}</span>
                <span class="dash-step__go" aria-hidden="true">
                  <NIcon size="15">
                    <ArrowForwardOutline />
                  </NIcon>
                </span>
              </span>
            </RouterLink>
          </SpotlightCard>
        </li>
      </ol>
    </section>

    <!-- 核心指标 + 服务连通性（合并为单卡） -->
    <section
      class="hud-card dash-panel gis-stagger-item"
      style="--stagger-index: 2"
      aria-labelledby="dash-overview-title"
      :aria-busy="showInitialSkeleton"
      data-section="core-metrics"
      data-tour="dashboard-metrics"
    >
      <div class="dash-section-head">
        <div class="dash-section-title">
          <span class="dash-section-bar" aria-hidden="true" />
          <h3 id="dash-overview-title" class="m-0 text-sm font-semibold tracking-wide text-slate-100">
            核心指标
          </h3>
          <span class="hidden sm:inline font-mono-code text-[11px] uppercase text-slate-500">
            // CORE METRICS
          </span>
        </div>
        <div class="flex items-center gap-2 font-mono-code text-[11px] text-slate-500">
          <span v-if="showInitialSkeleton">正在加载…</span>
          <span v-else-if="loading">刷新中…</span>
          <span v-else-if="requestError">同步失败</span>
          <span v-else-if="lastLoadedLabel">最近更新 {{ lastLoadedLabel }}</span>
        </div>
      </div>

      <Transition name="gis-disclosure">
        <div v-if="hasFailures" class="dash-alert" role="alert" data-state="degraded">
          <NIcon size="16" class="shrink-0"><AlertCircleOutline /></NIcon>
          <span class="min-w-0 flex-1">
            <template v-if="requestError">
              概览数据加载失败（{{ requestError }}），相关指标暂以 “—” 显示。
            </template>
            <template v-else>
              部分数据暂不可用（{{ failedParts.join('、') }}），相关指标暂以 “—” 显示。
            </template>
          </span>
          <NButton size="tiny" secondary :loading="loading" @click="loadOverview()">重试</NButton>
        </div>
      </Transition>

      <div class="dash-metrics">
        <SpotlightCard
          as="article"
          class="dash-metric gis-stagger-item"
          style="--stagger-index: 0"
          data-metric="datasets"
          accent="rgba(0, 229, 255, 0.16)"
        >
          <div class="dash-metric__head">
            <span class="dash-metric__label">
              数据集
              <span class="dash-metric__label-sub">总数 / 就绪</span>
            </span>
            <span class="dash-metric__icon is-cyan" aria-hidden="true">
              <NIcon size="16"><CloudUploadOutline /></NIcon>
            </span>
          </div>
          <div class="dash-metric__value font-display tabular-nums">
            <span v-if="showInitialSkeleton" class="dash-metric__skeleton">
              <NSkeleton :width="88" :height="28" />
            </span>
            <template v-else>
              <span :class="datasetStats?.total == null ? 'text-slate-500' : 'text-slate-50'">
                <KineticNumber :value="datasetStats?.total" />
              </span>
              <span class="dash-metric__slash">/</span>
              <span :class="datasetStats?.ready == null ? 'text-slate-500' : 'text-emerald-400'">
                <KineticNumber :value="datasetStats?.ready" />
              </span>
            </template>
          </div>
          <div v-if="showInitialSkeleton" class="dash-metric__extra">
            <NSkeleton :width="168" :height="12" />
          </div>
          <template v-else>
            <div
              v-if="categoryStats !== null"
              class="dash-asset-bar"
              role="presentation"
              aria-hidden="true"
            >
              <span
                v-for="cat in CATEGORY_META"
                :key="cat.key"
                class="dash-asset-bar__seg"
                :class="cat.barClass"
                :style="{ width: `${categorySharePercent(cat.key)}%` }"
              />
            </div>
            <div
              v-if="categoryStats === null"
              class="dash-metric__extra text-rose-300"
              data-metric-breakdown="unavailable"
            >
              分类统计暂不可用
            </div>
            <div v-else class="dash-metric__extra" data-metric-breakdown="categories">
              <template v-for="(cat, index) in CATEGORY_META" :key="cat.key">
                <span v-if="index > 0" class="dash-metric__sep" aria-hidden="true">·</span>
                <span :title="cat.hint ? `${cat.label}：${cat.hint}` : cat.label">
                  {{ cat.label }}
                  <strong :class="cat.tone">{{ displayCount(categoryCount(cat.key)) }}</strong>
                </span>
              </template>
            </div>
            <div class="dash-metric__extra dash-metric__extra--note">
              <span>3D 模型含 3D Tiles 与单体模型</span>
              <span class="dash-metric__sep" aria-hidden="true">·</span>
              <span>地质模型含钻孔插值与地层 GLB</span>
              <span class="dash-metric__sep" aria-hidden="true">·</span>
              <span :class="datasetStats?.processing == null ? 'text-slate-500' : ''">
                处理中 {{ displayCount(datasetStats?.processing) }}
              </span>
              <span class="dash-metric__sep" aria-hidden="true">·</span>
              <span
                :class="
                  datasetStats?.failed == null
                    ? 'text-slate-500'
                    : datasetStats.failed > 0
                      ? 'dash-metric__warn'
                      : ''
                "
              >
                失败 {{ displayCount(datasetStats?.failed) }}
              </span>
            </div>
          </template>
          <div class="dash-metric__foot">
            <RouterLink to="/datasets/vector" class="dash-metric__link">管理数据集 →</RouterLink>
          </div>
        </SpotlightCard>

        <SpotlightCard
          as="article"
          class="dash-metric gis-stagger-item"
          style="--stagger-index: 1"
          data-metric="jobs"
          accent="rgba(251, 191, 36, 0.14)"
        >
          <div class="dash-metric__head">
            <span class="dash-metric__label">
              异步任务
              <span class="dash-metric__label-sub">处理中 / 失败</span>
            </span>
            <span class="dash-metric__icon is-amber" aria-hidden="true">
              <NIcon size="16"><PulseOutline /></NIcon>
            </span>
          </div>
          <div class="dash-metric__value font-display tabular-nums">
            <span v-if="showInitialSkeleton" class="dash-metric__skeleton">
              <NSkeleton :width="88" :height="28" />
            </span>
            <template v-else>
              <span :class="jobStats?.active == null ? 'text-slate-500' : 'text-sky-400'">
                <KineticNumber :value="jobStats?.active" />
              </span>
              <span class="dash-metric__slash">/</span>
              <span
                :class="
                  jobStats?.failed == null
                    ? 'text-slate-500'
                    : jobStats.failed > 0
                      ? 'text-rose-400'
                      : 'text-slate-400'
                "
              >
                <KineticNumber :value="jobStats?.failed" />
              </span>
            </template>
          </div>
          <div v-if="showInitialSkeleton" class="dash-metric__extra">
            <NSkeleton :width="190" :height="12" />
          </div>
          <div v-else class="dash-metric__extra">
            <span>含 pending 与 running 队列任务</span>
            <span v-if="jobStats?.failed != null && jobStats.failed > 0" class="dash-metric__warn">
              · 有失败任务待处理
            </span>
          </div>
          <div class="dash-metric__foot">
            <RouterLink to="/jobs" class="dash-metric__link">任务中心 →</RouterLink>
          </div>
        </SpotlightCard>

        <SpotlightCard
          as="article"
          class="dash-metric gis-stagger-item"
          style="--stagger-index: 2"
          data-metric="layers"
          accent="rgba(129, 140, 248, 0.16)"
        >
          <div class="dash-metric__head">
            <span class="dash-metric__label">已发布图层</span>
            <span class="dash-metric__icon is-indigo" aria-hidden="true">
              <NIcon size="16"><LayersOutline /></NIcon>
            </span>
          </div>
          <div class="dash-metric__value font-display tabular-nums">
            <span v-if="showInitialSkeleton" class="dash-metric__skeleton">
              <NSkeleton :width="64" :height="28" />
            </span>
            <span v-else :class="layerStats?.total == null ? 'text-slate-500' : 'text-indigo-300'">
              <KineticNumber :value="layerStats?.total" />
            </span>
          </div>
          <div v-if="showInitialSkeleton" class="dash-metric__extra">
            <NSkeleton :width="200" :height="12" />
          </div>
          <div v-else class="dash-metric__extra">
            <span>
              公开服务
              <strong :class="layerStats?.publicCount == null ? 'text-slate-500' : 'text-emerald-300'">
                {{ displayCount(layerStats?.publicCount) }}
              </strong>
            </span>
            <span class="dash-metric__sep" aria-hidden="true">·</span>
            <span>含 WMS/WMTS、WFS、MVT、Terrain、3D Tiles、Three.js 模型、重力数据、地质模型</span>
          </div>
          <div class="dash-metric__foot">
            <RouterLink to="/layers" class="dash-metric__link">图层管理 →</RouterLink>
          </div>
        </SpotlightCard>
      </div>

      <div class="dash-services" data-section="service-health" aria-label="服务连通性">
        <div class="dash-services__head">
          <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span class="text-xs font-semibold tracking-wide text-slate-200">服务连通性</span>
            <span class="dash-service-summary font-mono-code" :class="`is-${serviceSummary.tone}`">
              <span class="dash-service-summary__dot" aria-hidden="true" />
              {{ serviceSummary.text }}
            </span>
          </div>
          <div class="flex shrink-0 items-center gap-2.5">
            <span class="font-mono-code text-[11px] text-slate-500">
              {{ healthProbing ? '探测中…' : `最近探测 ${lastCheckedLabel}` }}
            </span>
            <NButton size="tiny" secondary :loading="healthProbing" @click="refreshServiceHealth()">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              重新探测
            </NButton>
          </div>
        </div>

        <div class="dash-services__grid">
          <button
            v-for="(item, idx) in serviceItems"
            :key="item.key"
            type="button"
            class="dash-service gis-stagger-item"
            :style="{ '--stagger-index': idx }"
            :aria-label="`${item.label}（${item.role}）${serviceStateLabel(item.state)}${item.state === 'offline' ? '' : `，延迟 ${item.latencyLabel}`}，点击重新探测`"
            :aria-busy="healthProbing"
            :title="
              item.error
                ? `${item.endpoint} · ${item.error}`
                : `${item.endpoint} · 点击重新探测 /api/v1/ping`
            "
            @click="refreshServiceHealth()"
          >
            <span class="min-w-0">
              <span class="dash-service__name">{{ item.label }}</span>
              <span class="dash-service__role">{{ item.role }}</span>
            </span>
            <span class="health-state shrink-0" :class="`is-${item.state}`">
              <span
                class="health-state__dot"
                :class="{ 'sonar-dot': item.state === 'online' }"
                aria-hidden="true"
              />
              {{ serviceStateLabel(item.state) }}
              <span class="dash-service__latency font-mono-code">
                {{ item.state === 'offline' ? '—' : item.latencyLabel }}
              </span>
            </span>
          </button>
        </div>

        <Transition name="gis-disclosure">
          <div v-if="serviceErrors.length" class="dash-service-errors" role="status">
            <NIcon size="14" class="shrink-0"><AlertCircleOutline /></NIcon>
            <span v-for="item in serviceErrors" :key="item.key" class="dash-service-errors__item">
              <strong>{{ item.label }}</strong>：{{ item.error }}
            </span>
          </div>
        </Transition>
      </div>
    </section>

    <!-- 最近异步处理任务 -->
    <NCard size="small" class="hud-card gis-stagger-item" style="--stagger-index: 3" data-section="recent-jobs">
      <template #header>
        <div class="flex items-center gap-2.5">
          <span class="dash-section-bar" aria-hidden="true" />
          <span class="text-sm font-semibold tracking-wide text-slate-100">最近异步处理任务</span>
          <span class="hidden sm:inline font-mono-code text-[11px] uppercase text-slate-500">
            // RECENT JOBS
          </span>
        </div>
      </template>
      <template #header-extra>
        <NButton text type="primary" size="small" @click="router.push('/jobs')">
          查看全部任务 →
        </NButton>
      </template>

      <Transition name="gis-disclosure" mode="out-in">
        <div v-if="recentJobsFailed" key="recent-jobs-error" class="dash-alert" role="alert">
          <NIcon size="16" class="shrink-0"><AlertCircleOutline /></NIcon>
          <span class="min-w-0 flex-1">最近任务加载失败，请重试或稍后刷新。</span>
          <NButton size="tiny" secondary :loading="loading" @click="loadOverview()">重试</NButton>
        </div>

        <NDataTable
          v-else
          key="recent-jobs-table"
          :columns="jobColumns"
          :data="recentJobs"
          :loading="loading"
          :bordered="false"
          size="small"
          :scroll-x="820"
        >
          <template #empty>
            <div class="dash-table-empty">
              <EmptyState text="暂无任务记录" hint="在数据工坊提交处理任务后，这里会展示最近进度" />
              <NButton size="small" secondary type="primary" @click="router.push('/toolbox')">
                去数据工坊 →
              </NButton>
            </div>
          </template>
        </NDataTable>
      </Transition>
    </NCard>
  </div>
</template>

<style scoped>
.dash-hero {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px 16px;
}

.dash-kicker {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 10.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: rgba(0, 229, 255, 0.88);
}

html.light .dash-kicker {
  color: #2563eb;
}

.dash-asset-bar {
  display: flex;
  align-items: stretch;
  gap: 2px;
  height: 4px;
  width: 100%;
  margin-top: 8px;
  border-radius: 999px;
  overflow: hidden;
  background: rgba(148, 163, 184, 0.14);
}

.dash-asset-bar__seg {
  display: block;
  height: 100%;
  min-width: 0;
  border-radius: 999px;
  transition: width 520ms var(--gis-ease-spring);
}

.dash-panel {
  border-radius: 12px;
  padding: 18px 20px 16px;
}

.dash-section-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  margin-bottom: 14px;
}

.dash-section-title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.dash-section-bar {
  display: inline-block;
  width: 4px;
  height: 16px;
  flex: none;
  border-radius: 999px;
  background: #22d3ee;
  box-shadow: 0 0 10px rgba(34, 211, 238, 0.7);
}

html.light .dash-section-bar {
  background: linear-gradient(180deg, #2563eb 0%, #06b6d4 100%);
  box-shadow: 0 0 10px rgba(37, 99, 235, 0.35);
}

/* ---------- 4 步快速引导 ---------- */
.dash-quick__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
}

.dash-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.dash-steps__item {
  display: flex;
  min-width: 0;
}

.dash-step {
  --step-accent: var(--gis-accent);
  --step-soft: var(--gis-accent-soft);
  --step-border: var(--gis-border-strong);
  --step-on-accent: #06121f;
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  min-height: 178px;
  padding: 14px 14px 12px;
  border: 1px solid var(--gis-border);
  border-radius: 12px;
  background: var(--gis-card-elevated);
  color: var(--gis-text);
  text-decoration: none;
  transition:
    border-color var(--gis-dur-base) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out),
    transform var(--gis-dur-base) var(--gis-ease-out),
    background var(--gis-dur-base) var(--gis-ease-out);
}

.dash-step:hover {
  border-color: var(--step-accent);
}

.dash-step:active {
  border-color: var(--step-accent);
}

.dash-step:focus-visible {
  outline: 2px solid var(--step-accent);
  outline-offset: 2px;
}

.dash-step.is-next {
  border-color: var(--step-accent);
  background: linear-gradient(155deg, var(--step-soft) 0%, var(--gis-card-elevated) 68%);
  box-shadow:
    0 0 0 1px var(--step-accent),
    var(--gis-hud-glow);
}

html.light .dash-step.is-next {
  border-color: var(--step-accent);
  background: linear-gradient(155deg, rgba(239, 246, 255, 0.96) 0%, rgba(255, 255, 255, 0.95) 68%);
  box-shadow:
    inset 0 1px 0 #ffffff,
    0 12px 28px -12px rgba(37, 99, 235, 0.25);
}

.dash-step__top {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.dash-step__index {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: var(--gis-text-muted);
}

.dash-step.is-next .dash-step__index {
  color: var(--step-accent);
}

.dash-step__next {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--step-accent);
  color: var(--step-on-accent);
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.dash-step__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  margin-left: auto;
  flex: none;
  border-radius: 9px;
  border: 1px solid var(--step-border);
  background: var(--step-soft);
  color: var(--step-accent);
  transition: transform var(--gis-dur-base) var(--gis-ease-out);
}

.dash-step:hover .dash-step__icon {
  transform: scale(1.06);
}

.dash-step__title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.01em;
  color: var(--gis-text);
}

.dash-step__desc {
  font-size: 12px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
}

.dash-step__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 8px;
}

.dash-step__meta {
  font-size: 11px;
  color: var(--gis-text-muted);
}

.dash-step.is-next .dash-step__meta {
  color: var(--step-accent);
}

.dash-step__go {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--gis-text-muted);
  transition:
    transform var(--gis-dur-base) var(--gis-ease-out),
    color var(--gis-dur-base) var(--gis-ease-out);
}

.dash-step:hover .dash-step__go {
  color: var(--step-accent);
  transform: translateX(3px);
}

.dash-step--upload {
  --step-accent: #22d3ee;
  --step-soft: rgba(34, 211, 238, 0.13);
  --step-border: rgba(34, 211, 238, 0.4);
  --step-on-accent: #06121f;
}

.dash-step--processing {
  --step-accent: #fbbf24;
  --step-soft: rgba(245, 158, 11, 0.13);
  --step-border: rgba(251, 191, 36, 0.42);
  --step-on-accent: #1a1203;
}

.dash-step--publish {
  --step-accent: #a5b4fc;
  --step-soft: rgba(129, 140, 248, 0.14);
  --step-border: rgba(129, 140, 248, 0.42);
  --step-on-accent: #0b1020;
}

.dash-step--preview {
  --step-accent: #34d399;
  --step-soft: rgba(16, 185, 129, 0.13);
  --step-border: rgba(52, 211, 153, 0.4);
  --step-on-accent: #041b14;
}

html.light .dash-step--upload {
  --step-accent: #2563eb;
  --step-soft: #eff6ff;
  --step-border: #bfdbfe;
  --step-on-accent: #ffffff;
}

html.light .dash-step--processing {
  --step-accent: #d97706;
  --step-soft: #fffbeb;
  --step-border: #fde68a;
  --step-on-accent: #ffffff;
}

html.light .dash-step--publish {
  --step-accent: #7c3aed;
  --step-soft: #f5f3ff;
  --step-border: #ddd6fe;
  --step-on-accent: #ffffff;
}

html.light .dash-step--preview {
  --step-accent: #059669;
  --step-soft: #ecfdf5;
  --step-border: #a7f3d0;
  --step-on-accent: #ffffff;
}

/* ---------- 核心指标 ---------- */
.dash-alert {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 9px 12px;
  border-radius: 9px;
  border: 1px solid var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
  font-size: 12px;
  line-height: 1.55;
}

.dash-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px;
}

.dash-metric {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 13px 14px 12px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
  transition:
    border-color var(--gis-dur-base) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out);
}

.dash-metric:hover {
  border-color: var(--gis-border-strong);
  box-shadow: var(--gis-hud-glow);
}

.dash-metric__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dash-metric__label {
  font-size: 12px;
  font-weight: 600;
  color: var(--gis-text-secondary);
  letter-spacing: 0.01em;
}

.dash-metric__label-sub {
  margin-left: 5px;
  font-weight: 400;
  font-size: 11px;
  color: var(--gis-text-muted);
}

.dash-metric__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex: none;
  border-radius: 8px;
  border: 1px solid transparent;
}

.dash-metric__icon.is-cyan {
  color: #22d3ee;
  background: rgba(34, 211, 238, 0.12);
  border-color: rgba(34, 211, 238, 0.32);
}

.dash-metric__icon.is-amber {
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.12);
  border-color: rgba(251, 191, 36, 0.34);
}

.dash-metric__icon.is-indigo {
  color: #a5b4fc;
  background: rgba(129, 140, 248, 0.13);
  border-color: rgba(129, 140, 248, 0.34);
}

html.light .dash-metric__icon.is-cyan {
  color: #2563eb;
  background: #eff6ff;
  border-color: #bfdbfe;
}

html.light .dash-metric__icon.is-amber {
  color: #d97706;
  background: #fffbeb;
  border-color: #fde68a;
}

html.light .dash-metric__icon.is-indigo {
  color: #7c3aed;
  background: #f5f3ff;
  border-color: #ddd6fe;
}

.dash-metric__value {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-height: 40px;
  margin-top: 8px;
  font-size: 30px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--gis-text);
}

.dash-metric__skeleton {
  display: inline-flex;
  align-items: center;
  height: 33px;
}

.dash-metric__slash {
  margin: 0 1px;
  font-size: 18px;
  font-weight: 500;
  color: var(--gis-text-muted);
}

.dash-metric__extra {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 5px;
  margin-top: 8px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
}

.dash-metric__extra strong {
  font-weight: 600;
}

.dash-metric__extra--note {
  margin-top: 4px;
  font-size: 10.5px;
  color: var(--gis-text-muted);
}

.dash-metric__sep {
  color: var(--gis-text-muted);
}

.dash-metric__warn {
  color: #fb7185;
}

html.light .dash-metric__warn {
  color: #be123c;
}

.dash-metric__foot {
  margin-top: auto;
  padding-top: 10px;
}

.dash-metric__link {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
  color: var(--gis-accent);
  text-decoration: none;
  transition: color 160ms ease;
}

.dash-metric__link:hover {
  color: var(--gis-text);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.dash-metric__link:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

html.light .dash-metric__link {
  color: #2563eb;
}

html.light .dash-metric__link:hover {
  color: #1d4ed8;
}

/* ---------- 服务连通性（核心指标卡底部紧凑条） ---------- */
.dash-services {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--gis-border);
}

.dash-services__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 10px;
}

.dash-service-summary {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}

.dash-service-summary__dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 6px currentColor;
}

.dash-service-summary.is-ok {
  color: var(--gis-health-ok-text);
  background: var(--gis-health-ok-bg);
  border-color: var(--gis-health-ok-border);
}

.dash-service-summary.is-warn {
  color: var(--gis-health-warn-text);
  background: var(--gis-health-warn-bg);
  border-color: var(--gis-health-warn-border);
}

.dash-service-summary.is-bad {
  color: var(--gis-health-bad-text);
  background: var(--gis-health-bad-bg);
  border-color: var(--gis-health-bad-border);
}

.dash-service-summary.is-checking {
  color: var(--gis-text-secondary);
  background: var(--gis-card);
  border-color: var(--gis-border);
}

.dash-services__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}

.dash-service {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
  padding: 7px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card);
  color: var(--gis-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    background var(--gis-dur-fast) var(--gis-ease-out),
    box-shadow var(--gis-dur-fast) var(--gis-ease-out),
    transform 140ms var(--gis-ease-out);
}

.dash-service:hover {
  border-color: var(--gis-border-strong);
  background: var(--gis-card-elevated);
  box-shadow: var(--gis-hud-glow);
}

.dash-service:active {
  transform: scale(0.99);
}

.dash-service:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.dash-service[aria-busy='true'] {
  cursor: progress;
}

.dash-service__name {
  font-size: 12px;
  font-weight: 600;
  color: var(--gis-text);
}

.dash-service__role {
  margin-left: 5px;
  font-size: 11px;
  color: var(--gis-text-muted);
}

.dash-service__latency {
  margin-left: 2px;
  font-weight: 500;
  color: var(--gis-text-muted);
}

.dash-service-errors {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 4px 10px;
  margin-top: 8px;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
  font-size: 11px;
  line-height: 1.55;
}

.dash-service-errors__item {
  min-width: 0;
  overflow-wrap: anywhere;
}

/* ---------- 最近任务空态 ---------- */
.dash-table-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding-bottom: 8px;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1180px) {
  .dash-steps {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 740px) {
  .dash-steps {
    grid-template-columns: 1fr;
  }

  .dash-step {
    min-height: 0;
  }
}

@media (max-width: 640px) {
  .dash-panel {
    padding: 14px 14px 12px;
  }

  .dash-services__grid {
    grid-template-columns: 1fr;
  }

  .dash-metric__value {
    font-size: 26px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .dash-step,
  .dash-step__icon,
  .dash-step__go,
  .dash-metric,
  .dash-service {
    transition: none;
  }

  .dash-step:hover,
  .dash-step:active,
  .dash-service:active,
  .dash-step:hover .dash-step__icon,
  .dash-step:hover .dash-step__go {
    transform: none;
  }
}
</style>
