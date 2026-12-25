<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useIntervalFn } from '@vueuse/core'
import { NButton, NCard, NIcon, NProgress, NSpace, NSpin, NTag } from 'naive-ui'
import {
  ArrowForwardOutline,
  ConstructOutline,
  CubeOutline,
  EarthOutline,
  GitNetworkOutline,
  GlobeOutline,
  ImageOutline,
  MapOutline,
  PrismOutline,
  PulseOutline,
  RefreshOutline,
  TimeOutline,
} from '@vicons/ionicons5'
import { getDataset } from '@/api/datasets'
import { listJobs } from '@/api/jobs'
import EmptyState from '@/components/EmptyState.vue'
import ProcessingWizard from '@/components/ProcessingWizard.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import SpotlightCard from '@/components/kinetic/SpotlightCard.vue'
import type { AssetCategory, GisJob, JobType } from '@/types/domain'
import { formatDateTime } from '@/utils/format'
import {
  DATASET_CATEGORY_PAGES,
  JOB_DATASET_CATEGORY,
  JOB_TYPE_LABELS,
  PROCESSING_JOB_TYPES,
} from '@/utils/gisMeta'
import {
  isStudioToolKey,
  STUDIO_TOOL_GROUPS,
  STUDIO_TOOLS,
  studioToolsOfGroup,
  type StudioToolKey,
} from '@/utils/studioTools'

/**
 * 数据工坊（/processing）：
 * - 首页按「数据加工 / 空间分析」两组展示 7 张简洁工具卡 + 紧凑的最近任务（5 条）；
 * - 点击工具卡进入 ProcessingWizard 的 3 步向导（一次只做一件事）；
 * - 所有工具统一调用 POST /api/v1/admin/jobs，最近任务仍只展示加工类算子。
 */
const route = useRoute()
const router = useRouter()

function resolveQueryTool(value: unknown): StudioToolKey | null {
  return typeof value === 'string' && isStudioToolKey(value) ? value : null
}

const activeToolKey = ref<StudioToolKey | null>(resolveQueryTool(route.query.tool))
const activeTool = computed(() =>
  activeToolKey.value ? (STUDIO_TOOLS.find((tool) => tool.key === activeToolKey.value) ?? null) : null,
)
const toolGroups = STUDIO_TOOL_GROUPS.map((group) => ({
  ...group,
  items: studioToolsOfGroup(group.key),
}))
const initialDatasetId = computed<number | null>(() => {
  const raw = route.query.datasetId
  if (typeof raw !== 'string' || !/^\d+$/.test(raw.trim())) return null
  return Number(raw.trim())
})

function startTool(key: StudioToolKey) {
  activeToolKey.value = key
  void router.replace({ query: { ...route.query, tool: key } })
  window.scrollTo({ top: 0 })
}

function exitWizard() {
  activeToolKey.value = null
  const query = { ...route.query }
  delete query.tool
  delete query.datasetId
  void router.replace({ query })
  window.scrollTo({ top: 0 })
}

watch(
  () => route.query.tool,
  (value) => {
    const next = resolveQueryTool(value)
    if (next !== activeToolKey.value) activeToolKey.value = next
  },
)

// ---------------- 最近任务（首页紧凑区，默认 5 条） ----------------
const recentJobs = ref<GisJob[]>([])
const pendingLocalJobs = ref<GisJob[]>([])
const recentLoading = ref(false)
const recentLoaded = ref(false)
const recentError = ref('')
const lastSubmittedJobId = ref<number | null>(null)

const processingJobTypeSet = new Set<string>(PROCESSING_JOB_TYPES)
function isProcessingJob(job: GisJob): boolean {
  return processingJobTypeSet.has(job.jobType)
}

const recentTop5 = computed(() => recentJobs.value.slice(0, 5))
const hasActiveRecentJobs = computed(() =>
  recentJobs.value.some((job) => job.status === 'pending' || job.status === 'running'),
)

function mergeRecentJobs(apiList: GisJob[]) {
  const apiIds = new Set(apiList.map((job) => job.id))
  pendingLocalJobs.value = pendingLocalJobs.value.filter((job) => !apiIds.has(job.id))
  const combined = [...apiList, ...pendingLocalJobs.value].filter(isProcessingJob)
  const seen = new Set<number>()
  recentJobs.value = combined
    .filter((job) => {
      if (job.id === null || job.id === undefined) return true
      if (seen.has(job.id)) return false
      seen.add(job.id)
      return true
    })
    .sort((a, b) => Number(b.id ?? 0) - Number(a.id ?? 0))
    .slice(0, 20)
}

async function fetchRecentJobs(silent = false) {
  if (!silent) recentLoading.value = true
  recentError.value = ''
  try {
    // 后端列表不支持按 jobType 过滤：取最近 100 条后在本地筛出数据工坊算子，再保留最近 20 条（首页展示 5 条）
    const res = await listJobs({ page: 1, size: 100 })
    const list = (res.list ?? []).filter(isProcessingJob)
    mergeRecentJobs(list)
    recentLoaded.value = true
  } catch {
    recentError.value = '暂无法获取最近任务，请确认 gis-console-server 服务是否正常运行。'
  } finally {
    recentLoading.value = false
  }
}

function handleWizardSubmitted(job: GisJob) {
  if (job) {
    lastSubmittedJobId.value = job.id ?? null
    if (isProcessingJob(job)) {
      pendingLocalJobs.value = [job, ...pendingLocalJobs.value.filter((item) => item.id !== job.id)]
      mergeRecentJobs(recentJobs.value)
    }
  }
  void fetchRecentJobs(true)
}

const { pause: pauseRecentPolling, resume: resumeRecentPolling } = useIntervalFn(
  () => {
    void fetchRecentJobs(true)
  },
  3000,
  { immediate: false },
)

const hadActiveRecentJobs = ref(false)
watch(
  hasActiveRecentJobs,
  (active) => {
    if (active) {
      hadActiveRecentJobs.value = true
      resumeRecentPolling()
    } else {
      pauseRecentPolling()
      if (hadActiveRecentJobs.value) {
        hadActiveRecentJobs.value = false
        void fetchRecentJobs(true)
      }
    }
  },
  { immediate: true },
)

function progressStatus(status: GisJob['status']): 'success' | 'error' | 'warning' | 'default' {
  if (status === 'succeeded') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'canceled') return 'warning'
  return 'default'
}

function jobLabel(job: GisJob): string {
  return JOB_TYPE_LABELS[job.jobType as JobType] ?? job.jobType
}

function jobIcon(job: GisJob) {
  if (job.jobType === 'reproject') return GlobeOutline
  if (job.jobType === 'simplify') return GitNetworkOutline
  if (job.jobType === 'contour') return MapOutline
  const category: AssetCategory | undefined = JOB_DATASET_CATEGORY[job.jobType as JobType]
  if (category === 'imagery') return ImageOutline
  if (category === 'terrain') return EarthOutline
  if (category === 'geology') return PrismOutline
  if (job.jobType === 'extrude_3dtiles') return PrismOutline
  return CubeOutline
}

function jobIconClass(job: GisJob): string {
  if (job.jobType === 'reproject') return 'border-sky-400/30 bg-sky-500/10 text-sky-300'
  if (job.jobType === 'simplify') return 'border-violet-400/30 bg-violet-500/10 text-violet-300'
  if (job.jobType === 'contour') return 'border-rose-400/30 bg-rose-500/10 text-rose-300'
  const category: AssetCategory | undefined = JOB_DATASET_CATEGORY[job.jobType as JobType]
  if (category === 'imagery') return 'border-amber-400/30 bg-amber-500/10 text-amber-300'
  if (category === 'terrain') return 'border-emerald-400/30 bg-emerald-500/10 text-emerald-300'
  if (category === 'geology') return 'border-orange-400/30 bg-orange-500/10 text-orange-300'
  if (job.jobType === 'extrude_3dtiles') return 'border-cyan-400/30 bg-cyan-500/10 text-cyan-300'
  return 'border-indigo-400/30 bg-indigo-500/10 text-indigo-300'
}

function jobCategoryLabel(job: GisJob): string {
  // reproject 的派生类别与源数据集一致（矢量或影像），无法从固定映射得出，这里只标算子类别
  if (job.jobType === 'reproject') return '重投影'
  const category: AssetCategory | undefined = JOB_DATASET_CATEGORY[job.jobType as JobType]
  if (!category) return '加工任务'
  if (category === 'imagery') return '栅格影像'
  if (category === 'terrain') return '栅格地形'
  if (category === 'vector') return '矢量'
  if (category === 'geology') return '地质模型'
  if (category === 'gravity_field') return '重力数据'
  return '三维模型'
}

function goJob(row: GisJob) {
  void router.push({
    path: '/jobs',
    query: row.datasetId !== null && row.datasetId !== undefined ? { datasetId: String(row.datasetId) } : {},
  })
}

async function goDataset(row: GisJob) {
  const category: AssetCategory | undefined = JOB_DATASET_CATEGORY[row.jobType as JobType]
  // geology / build_geology_model 会命中 /datasets/geology，并携带 datasetId 自动打开详情抽屉。
  if (category && DATASET_CATEGORY_PAGES[category]) {
    void router.push({
      path: DATASET_CATEGORY_PAGES[category].route,
      query: row.datasetId !== null && row.datasetId !== undefined ? { datasetId: String(row.datasetId) } : {},
    })
    return
  }
  // reproject 等「派生类别 = 源类别」的算子没有固定映射：按派生数据集的实际 category 动态解析
  if (row.datasetId !== null && row.datasetId !== undefined) {
    const datasetId = String(row.datasetId)
    try {
      const dataset = await getDataset(row.datasetId)
      const resolved = dataset?.category
      if (resolved && DATASET_CATEGORY_PAGES[resolved]) {
        void router.push({
          path: DATASET_CATEGORY_PAGES[resolved].route,
          query: { datasetId },
        })
        return
      }
    } catch {
      // 派生数据集详情读取失败：回退任务中心，并按该派生数据集筛选
    }
    void router.push({ path: '/jobs', query: { datasetId } })
    return
  }
  goJob(row)
}

function goPublish(row: GisJob) {
  if (row.datasetId === null || row.datasetId === undefined) return
  void router.push({ path: '/layers/new', query: { datasetId: String(row.datasetId) } })
}

onMounted(() => {
  void fetchRecentJobs()
})
</script>

<template>
  <div class="space-y-4">
    <Transition name="gis-panel" mode="out-in">
      <!-- 聚焦向导视图 -->
      <ProcessingWizard
        v-if="activeTool"
        :key="activeTool.key"
        :tool-key="activeTool.key"
        :initial-dataset-id="initialDatasetId"
        @submitted="handleWizardSubmitted"
        @back="exitWizard"
      />

      <!-- 工坊首页：紧凑 Hero + 工具列表 + 最近任务 -->
      <div v-else key="studio-home" class="space-y-4">
        <NCard
          size="small"
          class="hud-card gis-stagger-item overflow-hidden relative"
          style="--stagger-index: 0"
          content-style="padding: 0;"
          data-tour="processing-hero"
        >
          <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
      <div class="relative overflow-hidden px-5 py-5 sm:px-6 sm:py-6">
        <div class="pointer-events-none absolute -right-16 -top-24 h-64 w-64 rounded-full bg-cyan-500/15 opacity-50 blur-3xl" />
        <div class="pointer-events-none absolute inset-y-0 right-0 hidden select-none items-center pr-8 lg:flex">
          <span class="font-mono-code text-[72px] font-bold leading-none tracking-tighter text-white/[0.035]">
            STUDIO
          </span>
        </div>

        <div class="relative flex flex-wrap items-start justify-between gap-4">
          <div class="flex min-w-0 items-start gap-3.5">
            <div class="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-cyan-400/35 bg-cyan-500/15 text-cyan-300">
              <NIcon size="26"><ConstructOutline /></NIcon>
            </div>
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2 font-mono-code text-[11px] tracking-[0.18em]">
                <span class="text-cyan-300">Data Studio</span>
                <span class="text-slate-600">/</span>
                <span class="text-slate-500">/processing</span>
              </div>
              <h2 class="m-0 mt-1.5 text-xl font-semibold text-slate-100">数据工坊</h2>
              <p class="m-0 mt-1.5 max-w-2xl text-xs leading-relaxed text-slate-400">
                选一个工具，跟着 3 步向导完成一次数据加工或空间分析：选择源数据 → 配置参数 → 确认并提交。一次只做一件事。
              </p>
              <div class="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-code text-[11px] text-slate-500">
                <span><strong class="font-medium text-cyan-300">07</strong> TOOLS</span>
                <span><strong class="font-medium text-cyan-300">04</strong> 加工 · <strong class="font-medium text-cyan-300">03</strong> 分析</span>
                <span><strong class="font-medium text-cyan-300">3</strong> STEPS</span>
                <span>HEAVY QUEUE</span>
              </div>
            </div>
          </div>

          <NSpace align="center">
            <NButton secondary data-tour="processing-jobs-link" @click="router.push('/jobs')">
              <template #icon><NIcon><PulseOutline /></NIcon></template>
              任务中心
            </NButton>
          </NSpace>
        </div>
      </div>
    </NCard>

    <!-- 工具列表首页 -->
      <div class="flex flex-wrap items-end justify-between gap-2 px-0.5">
        <div>
          <h3 class="m-0 text-sm font-semibold text-slate-100">选择加工工具</h3>
          <p class="m-0 mt-1 text-[11px] text-slate-400">
            数据加工与空间分析两组工具：点击工具卡片或「开始」，进入 3 步向导；首页不直接铺开表单。
          </p>
        </div>
        <span class="font-mono-code text-[10px] uppercase tracking-wider text-slate-500">PICK A TOOL · START</span>
      </div>

      <div class="space-y-5" data-tool-grid data-tour="processing-tool-grid">
        <section
          v-for="group in toolGroups"
          :key="group.key"
          class="space-y-2.5"
          :data-tool-group="group.key"
          :aria-label="group.title"
        >
          <div class="flex flex-wrap items-end justify-between gap-x-3 gap-y-1 px-0.5">
            <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              <span
                class="inline-block h-3.5 w-1 shrink-0 rounded-full"
                :class="group.key === 'analysis' ? 'bg-violet-400' : 'bg-cyan-400'"
              />
              <h4 class="m-0 text-sm font-semibold text-slate-100" :data-group-title="group.key">
                {{ group.title }}
              </h4>
              <span class="font-mono-code text-[10px] uppercase tracking-[0.16em] text-slate-500">
                {{ group.english }}
              </span>
              <NTag size="tiny" :bordered="false" type="info" round>{{ group.items.length }} 个工具</NTag>
            </div>
            <p class="m-0 text-[11px] leading-relaxed text-slate-400">{{ group.hint }}</p>
          </div>

          <div
            class="grid grid-cols-1 gap-3 md:grid-cols-2"
            :class="group.key === 'analysis' ? 'xl:grid-cols-3' : 'xl:grid-cols-4'"
            :data-tool-grid-group="group.key"
          >
            <SpotlightCard
              v-for="(item, idx) in group.items"
              :key="item.key"
              hover-lift
              class="gis-stagger-item h-full"
              :style="{ '--stagger-index': idx }"
              :accent="group.key === 'analysis' ? 'rgba(139, 92, 246, 0.16)' : 'rgba(0, 229, 255, 0.16)'"
            >
              <div
                class="studio-tool-card h-full"
                :data-tool-card="item.key"
                @click="startTool(item.key)"
              >
                <div
                  class="flex h-11 w-11 items-center justify-center rounded-xl border"
                  :class="[item.accentBg, item.accentBorder, item.accentText]"
                >
                  <NIcon size="24"><component :is="item.icon" /></NIcon>
                </div>
                <h4 class="m-0 mt-3 text-sm font-semibold text-slate-100">{{ item.title }}</h4>
                <p class="m-0 mt-1.5 min-h-[36px] text-[11px] leading-relaxed text-slate-400">{{ item.description }}</p>

                <div class="mt-3 flex min-h-[46px] flex-wrap content-start items-center gap-1.5">
                  <span class="studio-io-tag">
                    <span class="studio-io-prefix">输入</span>{{ item.input }}
                  </span>
                  <NIcon size="12" class="text-slate-600"><ArrowForwardOutline /></NIcon>
                  <span class="studio-io-tag studio-io-tag--out">
                    <span class="studio-io-prefix">输出</span>{{ item.output }}
                  </span>
                </div>

                <div class="mt-auto flex justify-end border-t border-cyan-500/10 pt-3">
                  <NButton
                    size="small"
                    type="primary"
                    secondary
                    class="kinetic-sheen"
                    :data-start-tool="item.key"
                    @click.stop="startTool(item.key)"
                  >
                    开始
                    <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
                  </NButton>
                </div>
              </div>
            </SpotlightCard>
          </div>
        </section>
      </div>

      <!-- 最近任务：紧凑展示最近 5 条 -->
      <NCard
        size="small"
        class="hud-card gis-stagger-item"
        style="--stagger-index: 2"
        data-section="recent-processing"
        data-tour="processing-recent"
      >
        <template #header>
          <div class="flex flex-wrap items-center gap-2">
            <NIcon class="text-cyan-300"><TimeOutline /></NIcon>
            <span class="text-sm font-semibold text-slate-100">最近任务</span>
            <span class="font-mono-code text-[10px] uppercase tracking-wider text-slate-500">RECENT TASKS</span>
            <NTag v-if="hasActiveRecentJobs" size="tiny" type="info" round :bordered="false">
              <span class="inline-flex items-center">
                <span class="sonar-dot mr-1.5 text-sky-400" style="width: 6px; height: 6px" aria-hidden="true" />
                活动任务每 3s 自动轮询中
              </span>
            </NTag>
          </div>
        </template>
        <template #header-extra>
          <NSpace align="center" :size="8">
            <NButton size="tiny" secondary :loading="recentLoading" aria-label="刷新最近任务" @click="fetchRecentJobs()">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
            </NButton>
            <NButton size="tiny" secondary data-view-all-jobs @click="router.push('/jobs')">
              查看全部任务
              <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
            </NButton>
          </NSpace>
        </template>

        <div v-if="recentError" class="mb-2">
          <div class="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-400/25 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            <span>{{ recentError }}</span>
            <NButton size="tiny" secondary @click="fetchRecentJobs()">重试</NButton>
          </div>
        </div>

        <div v-if="!recentLoaded && recentLoading" class="flex justify-center py-6">
          <NSpin size="small" />
        </div>
        <div v-else-if="recentTop5.length === 0" data-recent-empty>
          <EmptyState text="暂无任务记录" hint="从上方选择一个工具开始第一次加工，提交后的任务会显示在这里（最近 5 条）" />
        </div>
        <div v-else class="divide-y divide-cyan-500/10">
          <div
            v-for="(job, idx) in recentTop5"
            :key="job.id"
            class="studio-recent-row gis-stagger-item"
            :class="{ 'is-last-submitted': job.id === lastSubmittedJobId }"
            :style="{ '--stagger-index': idx }"
            :data-recent-row="job.id"
          >
            <div class="flex min-w-0 flex-1 items-start gap-2.5">
              <div
                class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border"
                :class="jobIconClass(job)"
              >
                <NIcon size="17"><component :is="jobIcon(job)" /></NIcon>
              </div>
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <span class="font-mono-code text-xs font-semibold text-cyan-300">#{{ job.id }}</span>
                  <span class="truncate text-xs font-medium text-slate-200">{{ jobLabel(job) }}</span>
                  <span class="rounded border border-cyan-500/15 px-1 font-mono-code text-[10px] text-slate-500">{{ job.jobType }}</span>
                </div>
                <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                  <span>{{ formatDateTime(job.createdAt) }}</span>
                  <span class="text-slate-600">·</span>
                  <span>{{ jobCategoryLabel(job) }} · 数据集 <code class="font-mono-code">#{{ job.datasetId ?? '-' }}</code></span>
                </div>
              </div>
            </div>

            <div class="flex w-[128px] shrink-0 flex-col gap-1">
              <div class="flex items-center justify-between gap-2">
                <StatusBadge kind="jobStatus" :value="job.status" />
                <span class="font-mono-code text-[10px] text-slate-500">{{ job.progress ?? 0 }}%</span>
              </div>
              <NProgress
                type="line"
                :percentage="Math.max(0, Math.min(100, Number(job.progress ?? 0)))"
                :height="4"
                :status="progressStatus(job.status)"
                :show-indicator="false"
              />
            </div>

            <NSpace :size="4" align="center" class="shrink-0" wrap>
              <NButton size="tiny" secondary @click="goJob(job)">查看任务</NButton>
              <NButton size="tiny" secondary type="info" @click="goDataset(job)">查看数据集</NButton>
              <NButton v-if="job.status === 'succeeded'" size="tiny" type="primary" @click="goPublish(job)">去发布</NButton>
            </NSpace>
          </div>
        </div>

        <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
          <span>仅展示最近 5 条加工任务；完整记录与重试/取消请前往任务中心。</span>
          <button
            type="button"
            class="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-[11px] text-cyan-300 underline-offset-2 hover:underline"
            @click="router.push('/jobs')"
          >
            查看全部任务
            <NIcon size="12"><ArrowForwardOutline /></NIcon>
          </button>
        </div>
      </NCard>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
/* 空间分析工具/任务使用 violet 强调色；浅色主题下加深以保证可读性 */
:global(html.light .text-violet-300) {
  color: #6d28d9;
}

:global(html.light .bg-violet-400) {
  background-color: #7c3aed;
}
</style>
