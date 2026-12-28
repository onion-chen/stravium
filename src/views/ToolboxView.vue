<script setup lang="ts">
import { computed, onMounted, ref, watch, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NCard,
  NEmpty,
  NIcon,
  NSpin,
  NTag,
  NTooltip,
} from 'naive-ui'
import {
  ConstructOutline,
  CubeOutline,
  EarthOutline,
  GitNetworkOutline,
  HammerOutline,
  ImageOutline,
  LayersOutline,
  PlaySkipForwardOutline,
  PulseOutline,
  RefreshOutline,
  SettingsOutline,
} from '@vicons/ionicons5'
import { getDataset } from '@/api/datasets'
import { getToolboxSettings, listToolboxTools } from '@/api/toolbox'
import ToolboxJobCreateDrawer from '@/components/toolbox/ToolboxJobCreateDrawer.vue'
import ToolboxSettingsDialog from '@/components/toolbox/ToolboxSettingsDialog.vue'
import { formatBytes, formatDateTime } from '@/utils/format'
import {
  TOOLBOX_INPUT_MODE_LABELS,
  defaultToolboxToolForCategory,
  formatToolboxExtensions,
  groupToolboxTools,
  resolveToolboxToolQuery,
} from '@/utils/toolbox'
import type { ToolboxSetting, ToolboxTool } from '@/types/toolbox'

const route = useRoute()
const router = useRouter()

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
  common: ConstructOutline,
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
    await Promise.all([loadSettings(), loadTools()])
  } finally {
    refreshingAll.value = false
  }
}

function handleSettingsSaved(next: ToolboxSetting): void {
  settings.value = next
  settingsError.value = ''
}

function goJobs(): void {
  void router.push('/jobs')
}

/* ---------------------------------- 创建向导 --------------------------------- */

const createShow = ref(false)
const createTool = ref<ToolboxTool | null>(null)
const createInitialDatasetId = ref<number | null>(null)

function openCreate(tool: ToolboxTool, options: { initialDatasetId?: number | null } = {}): void {
  createTool.value = tool
  createInitialDatasetId.value = options.initialDatasetId ?? null
  createShow.value = true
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

function handleSubmitted(): void {
  createShow.value = false
  createInitialDatasetId.value = null
}

/* ---------------------------------- 生命周期 --------------------------------- */

onMounted(() => {
  void (async () => {
    await loadSettings()
    await loadTools()
    // 数据目录尚不存在时，第一次读取目录会按配置自动建好标准子目录；
    // 这里再读一次目录状态，避免页面一直显示「目录不存在」。
    if (settings.value && !settings.value.exists) await loadSettings()
  })()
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
                从栅格数据、地形、矢量、三维模型到后处理与通用加工，6 大分组共 17 类工具，每类只做一件事；选工具、挑输入、设参数，提交后可在「任务中心」查看进度和产物。
              </p>
              <div class="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-code text-[11px]">
                <span class="tb-stat"><strong>{{ tools.length || 17 }}</strong> 类工具</span>
                <span class="tb-stat"><strong>{{ toolGroups.length || 6 }}</strong> 大分组</span>
                <span class="tb-stat">一个数据目录</span>
              </div>
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <NButton secondary data-testid="toolbox-goto-jobs" @click="goJobs">
              <template #icon><NIcon><PulseOutline /></NIcon></template>
              任务中心
            </NButton>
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

    <!-- 工具卡片：六组 -->
    <NCard size="small" class="hud-card" content-style="padding: 0;" data-tour="toolbox-tools">
      <div class="flex flex-wrap items-end justify-between gap-2 px-5 pt-5 pb-1 sm:px-6">
        <div>
          <h3 class="tb-section-title m-0 text-sm font-semibold">选择工具</h3>
          <p class="tb-muted m-0 mt-1 text-[11px]">
            {{ toolGroups.length || 6 }} 组共 {{ tools.length || 17 }} 类单职责工具；点某张卡片的「开始处理」，按向导提交后可在「任务中心」查看进度。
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
        <div v-else class="space-y-5">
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
              >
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
              </article>
            </div>
          </section>
        </div>
      </div>
    </NCard>

    <!-- 设置数据目录 -->
    <ToolboxSettingsDialog v-model:show="settingsDialogShow" @saved="handleSettingsSaved" />
    <!-- 新建任务向导 -->
    <ToolboxJobCreateDrawer
      v-model:show="createShow"
      :tool="createTool"
      :initial-dataset-id="createInitialDatasetId"
      @submitted="handleSubmitted"
    />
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

/* 工具分组：中性色分组面板 + 白底卡片，用层级和留白区分，而不是靠彩色大边框 */
.tb-group {
  --tb-accent: #64748b;
  position: relative;
  padding: 18px 18px 20px;
  border-radius: 14px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(4, 10, 23, 0.42);
  box-shadow: inset 0 1px 0 rgba(125, 211, 252, 0.06);
}

html.light .tb-group {
  border-color: #dbe3ee;
  background: #f1f5f9;
  box-shadow: inset 0 1px 0 #ffffff;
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

.tb-group--common {
  --tb-accent: #6366f1;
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
  height: 2px;
  border-radius: 999px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--tb-accent) 75%, transparent),
    color-mix(in srgb, var(--tb-accent) 24%, transparent) 65%,
    transparent
  );
}

.tb-tool-card {
  position: relative;
  overflow: hidden;
  padding: 14px 14px 12px;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: var(--gis-card-elevated);
  box-shadow: 0 6px 16px -12px rgba(0, 0, 0, 0.65);
  transition: border-color 200ms ease, transform 200ms ease, box-shadow 200ms ease;
}

html.light .tb-tool-card {
  border-color: #e2e8f0;
  background: #ffffff;
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.04),
    0 6px 16px -10px rgba(15, 23, 42, 0.12);
}

.tb-tool-card::before {
  content: '';
  position: absolute;
  inset: 0 auto auto 0;
  width: 100%;
  height: 2px;
  background: linear-gradient(90deg, var(--tb-accent), transparent 78%);
  opacity: 0.8;
  transition: opacity 200ms ease;
}

.tb-tool-card::after {
  content: '';
  position: absolute;
  inset: -1px;
  padding: 2px;
  border-radius: inherit;
  pointer-events: none;
  opacity: 0;
  background: conic-gradient(
    from var(--gis-beam-angle),
    transparent 0deg,
    transparent 165deg,
    rgba(6, 182, 212, 0.35) 205deg,
    #06b6d4 245deg,
    #3b82f6 285deg,
    #8b5cf6 320deg,
    #ec4899 346deg,
    transparent 360deg
  );
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
  z-index: 3;
  transition: opacity 200ms ease;
}

.tb-tool-card:hover {
  border-color: color-mix(in srgb, var(--tb-accent) 68%, #64748b);
  transform: translateY(-2px);
  box-shadow: 0 14px 28px -16px rgba(0, 0, 0, 0.6);
}

html.light .tb-tool-card:hover {
  border-color: color-mix(in srgb, var(--tb-accent) 58%, #cbd5e1);
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.05),
    0 12px 24px -14px rgba(15, 23, 42, 0.22);
}

.tb-tool-card:hover::before {
  opacity: 0;
}

.tb-tool-card:hover::after {
  opacity: 1;
  animation: gis-border-beam 2.6s linear infinite;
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
  border-color: rgba(148, 163, 184, 0.2) !important;
}

html.light .tb-tool-foot {
  border-color: #e8edf5 !important;
}

.tb-skeleton {
  height: 190px;
  border-radius: 12px;
  border: 1px dashed var(--gis-border);
  background: linear-gradient(90deg, transparent 20%, var(--gis-accent-soft) 50%, transparent 80%);
  background-size: 200% 100%;
  animation: tb-shimmer 1.4s ease-in-out infinite;
}

@keyframes tb-shimmer {
  0% {
    background-position: 180% 0;
  }
  100% {
    background-position: -80% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tb-skeleton,
  .tb-tool-card:hover::after {
    animation: none;
  }

  .tb-tool-card,
  .tb-tool-card::before,
  .tb-tool-card::after {
    transition: none;
  }

  .tb-tool-card:hover {
    transform: none;
  }
}
</style>
