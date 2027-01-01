<script setup lang="ts">
import { computed, onMounted, ref, watch, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NEmpty,
  NIcon,
  NInput,
  NPopover,
  NSpin,
  NTooltip,
} from 'naive-ui'
import {
  AnalyticsOutline,
  AppsOutline,
  ArchiveOutline,
  ArrowForwardOutline,
  BusinessOutline,
  CompassOutline,
  ConstructOutline,
  ContractOutline,
  CubeOutline,
  EarthOutline,
  FolderOpenOutline,
  GitMergeOutline,
  GitNetworkOutline,
  GlobeOutline,
  GridOutline,
  HammerOutline,
  ImageOutline,
  LayersOutline,
  MapOutline,
  PulseOutline,
  RefreshOutline,
  RepeatOutline,
  SearchOutline,
  SettingsOutline,
  SparklesOutline,
  SwapHorizontalOutline,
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

const activeGroup = ref<string>('all')
const searchKeyword = ref('')

const normalizedKeyword = computed(() => searchKeyword.value.trim().toLowerCase())

const filteredGroups = computed(() => {
  const kw = normalizedKeyword.value
  return toolGroups.value
    .filter((group) => activeGroup.value === 'all' || group.group === activeGroup.value)
    .map((group) => {
      if (!kw) return group
      const matched = group.tools.filter((tool) => {
        const haystacks = [
          tool.name,
          tool.description,
          group.label,
          ...(tool.acceptedExtensions ?? []),
        ]
        return haystacks.some((text) => (text ?? '').toLowerCase().includes(kw))
      })
      return { ...group, tools: matched }
    })
    .filter((group) => group.tools.length > 0)
})

const hasActiveFilter = computed(() => activeGroup.value !== 'all' || Boolean(normalizedKeyword.value))

function resetFilters(): void {
  activeGroup.value = 'all'
  searchKeyword.value = ''
}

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
  if (!settings.value || settings.value.usableSpaceBytes == null) return '未知'
  return formatBytes(settings.value.usableSpaceBytes)
})

const dirStatusMeta = computed(() => {
  if (!settings.value) return { label: '未读取', tone: 'muted' as const }
  if (settings.value.exists && settings.value.writable) {
    return { label: '可正常使用', tone: 'ok' as const }
  }
  if (!settings.value.exists) return { label: '目录不存在', tone: 'error' as const }
  return { label: '目录不可写', tone: 'warn' as const }
})

/* ---------------------------------- 图标映射 --------------------------------- */

const groupIconMap: Record<string, Component> = {
  imagery: ImageOutline,
  terrain: EarthOutline,
  vector: GitNetworkOutline,
  tiles3d: CubeOutline,
  postprocess: LayersOutline,
  common: ConstructOutline,
}

const toolIconMap: Record<string, Component> = {
  toolbox_imagery_tiles: GridOutline,
  toolbox_terrain_tiles: EarthOutline,
  toolbox_terrain_mosaic: AppsOutline,
  toolbox_dem_contour: AnalyticsOutline,
  toolbox_vector_tiles: MapOutline,
  toolbox_vector_simplify: GitNetworkOutline,
  toolbox_white_model_3dtiles: BusinessOutline,
  toolbox_model_to_3dtiles: CubeOutline,
  toolbox_model_convert: SwapHorizontalOutline,
  toolbox_pointcloud_3dtiles: SparklesOutline,
  toolbox_osgb_3dtiles: GlobeOutline,
  toolbox_3dtiles_transform: CompassOutline,
  toolbox_3dtiles_merge: GitMergeOutline,
  toolbox_3dtiles_compress: ContractOutline,
  toolbox_reproject: GlobeOutline,
  toolbox_format_convert: RepeatOutline,
  toolbox_tiles_package: ArchiveOutline,
}

function groupIcon(group: string): Component {
  return groupIconMap[group] ?? HammerOutline
}

function toolIcon(tool: ToolboxTool): Component {
  return toolIconMap[tool.toolType] ?? groupIcon(tool.group)
}

function inputModesText(tool: ToolboxTool): string {
  const labels = (tool.supportedInputModes ?? []).map(
    (mode) => TOOLBOX_INPUT_MODE_LABELS[mode] || mode,
  )
  return labels.join(' · ')
}

function formatExtBadges(extensions: string[] | undefined): { visible: string[]; extra: number } {
  const normalized = (extensions ?? [])
    .map((ext) => ext.replace(/^\./, '').trim().toUpperCase())
    .filter(Boolean)
  const unique = Array.from(new Set(normalized))
  const maxVisible = 3
  if (unique.length <= maxVisible) {
    return { visible: unique, extra: 0 }
  }
  return {
    visible: unique.slice(0, maxVisible),
    extra: unique.length - maxVisible,
  }
}

/* ---------------------------------- 数据加载 --------------------------------- */

async function loadTools(): Promise<void> {
  loadingTools.value = true
  toolsError.value = ''
  try {
    tools.value = await listToolboxTools({ silentError: true })
  } catch {
    toolsError.value = '工具列表加载失败，请检查网络后重试。'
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
    settingsError.value = '数据目录信息加载失败，请检查网络后重试。'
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
    if (settings.value && !settings.value.exists) await loadSettings()
  })()
})
</script>

<template>
  <div class="tb-page space-y-5" data-testid="toolbox-page">
    <!-- 顶部工作台页头与单行数据目录状态条 -->
    <header
      class="tb-header"
      data-tour="toolbox-toolbar"
      data-testid="toolbox-toolbar"
    >
      <div class="flex flex-wrap items-start justify-between gap-4 px-5 py-4 sm:px-6">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2.5">
            <h2 class="tb-title m-0 text-xl font-semibold tracking-tight">数据工坊</h2>
            <span v-if="tools.length > 0" class="tb-count-pill">
              {{ tools.length }} 类工具
            </span>
          </div>
          <p class="tb-subtitle m-0 mt-1 text-xs leading-relaxed">
            选择工具，指定输入文件或平台数据集，调整参数后提交处理任务
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <NButton secondary size="small" data-testid="toolbox-goto-jobs" @click="goJobs">
            <template #icon><NIcon><PulseOutline /></NIcon></template>
            任务中心
          </NButton>
          <NButton
            secondary
            size="small"
            data-tour="toolbox-settings-btn"
            data-testid="toolbox-settings-btn"
            @click="settingsDialogShow = true"
          >
            <template #icon><NIcon><SettingsOutline /></NIcon></template>
            目录设置
          </NButton>
          <NButton
            secondary
            size="small"
            :loading="refreshingAll"
            data-testid="toolbox-refresh"
            @click="refreshAll"
          >
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
        </div>
      </div>

      <!-- 单行紧凑数据目录状态条 -->
      <div class="tb-dir-bar px-5 py-2.5 sm:px-6">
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
          <NSpin size="small" />
          <span>正在读取工作目录…</span>
        </div>
        <template v-else-if="settings">
          <div class="flex flex-wrap items-center justify-between gap-x-5 gap-y-2 text-xs">
            <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5">
              <span
                class="tb-status-pill"
                :class="`tb-status-pill--${dirStatusMeta.tone}`"
                data-testid="toolbox-settings-state"
              >
                <span class="tb-status-dot" aria-hidden="true" />
                {{ dirStatusMeta.label }}
              </span>
              <div class="tb-dir-path-wrap min-w-0" :title="settings.dataDir">
                <NIcon size="14" class="tb-faint shrink-0"><FolderOpenOutline /></NIcon>
                <span class="tb-dir-path font-mono-code" data-testid="toolbox-data-dir">
                  {{ settings.dataDir || '未设置工作目录' }}
                </span>
              </div>
              <span class="tb-sep hidden sm:inline" aria-hidden="true" />
              <span class="tb-muted shrink-0">
                可用 <strong class="tb-strong tabular-nums">{{ usableSpaceLabel }}</strong>
              </span>
              <span v-if="settings.updatedAt" class="tb-faint hidden shrink-0 lg:inline">
                更新于 {{ formatDateTime(settings.updatedAt) }}
              </span>
            </div>

            <NPopover
              v-if="standardDirItems.length > 0"
              trigger="hover"
              placement="bottom-end"
              :show-arrow="true"
            >
              <template #trigger>
                <button
                  type="button"
                  class="tb-subdirs-trigger shrink-0"
                  data-testid="toolbox-standard-dirs"
                >
                  <NIcon size="13"><FolderOpenOutline /></NIcon>
                  <span>标准子目录（{{ standardDirItems.length }}）</span>
                </button>
              </template>
              <div class="tb-subdirs-popover">
                <div class="tb-label mb-2 text-[11px] font-medium">工作目录结构</div>
                <div class="space-y-1.5">
                  <div
                    v-for="item in standardDirItems"
                    :key="item.key"
                    class="flex items-center justify-between gap-4 text-xs"
                  >
                    <span class="tb-muted">{{ item.label }}</span>
                    <code class="tb-dir-code font-mono-code">{{ item.rel }}</code>
                  </div>
                </div>
              </div>
            </NPopover>
          </div>

          <NAlert
            v-if="!settings.exists || !settings.writable"
            type="warning"
            :bordered="false"
            class="mt-2.5"
            :show-icon="true"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">
                当前工作目录还不能正常读写，请到「目录设置」检查路径和访问权限。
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
          <span>尚未读取到数据目录信息，请重试。</span>
          <NButton size="tiny" secondary data-testid="toolbox-settings-retry" @click="loadSettings">
            重试
          </NButton>
        </div>
      </div>
    </header>

    <!-- 分组切换与即时搜索 -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="工具分组筛选">
        <button
          type="button"
          role="tab"
          :aria-selected="activeGroup === 'all'"
          class="tb-filter-tab"
          :class="{ 'is-active': activeGroup === 'all' }"
          @click="activeGroup = 'all'"
        >
          全部
          <span class="tb-filter-count tabular-nums">{{ tools.length }}</span>
        </button>
        <button
          v-for="group in toolGroups"
          :key="group.group"
          type="button"
          role="tab"
          :aria-selected="activeGroup === group.group"
          class="tb-filter-tab"
          :class="[`tb-accent--${group.group}`, { 'is-active': activeGroup === group.group }]"
          @click="activeGroup = group.group"
        >
          <span class="tb-filter-dot" aria-hidden="true" />
          {{ group.label }}
          <span class="tb-filter-count tabular-nums">{{ group.tools.length }}</span>
        </button>
      </div>

      <div class="w-full sm:w-72">
        <NInput
          v-model:value="searchKeyword"
          clearable
          size="small"
          placeholder="搜索工具名称、用途或格式（如 tif、shp）"
          data-testid="toolbox-search-input"
        >
          <template #prefix>
            <NIcon><SearchOutline /></NIcon>
          </template>
        </NInput>
      </div>
    </div>

    <!-- 开放式工具卡片画布 -->
    <main data-tour="toolbox-tools">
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
        class="grid gap-4 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
        data-testid="toolbox-tools-loading"
        aria-busy="true"
      >
        <div v-for="n in 8" :key="n" class="tb-skeleton" />
      </div>

      <div v-else-if="toolGroups.length === 0" class="tb-empty-panel py-14">
        <NEmpty description="暂时没有可用工具，请稍后刷新重试" />
      </div>

      <div v-else-if="filteredGroups.length === 0" class="tb-empty-panel py-14">
        <NEmpty description="没有找到符合条件的工具">
          <template #extra>
            <NButton v-if="hasActiveFilter" size="small" secondary @click="resetFilters">
              清空筛选条件
            </NButton>
          </template>
        </NEmpty>
      </div>

      <div v-else class="space-y-7">
        <section
          v-for="group in filteredGroups"
          :key="group.group"
          class="tb-section"
          :class="`tb-accent--${group.group}`"
          data-testid="toolbox-tool-group"
          :data-group="group.group"
        >
          <div class="mb-3.5 flex items-center gap-2.5">
            <span class="tb-section-bar" aria-hidden="true" />
            <NIcon size="16" class="tb-section-icon"><component :is="groupIcon(group.group)" /></NIcon>
            <h3 class="tb-section-title m-0 text-[15px] font-semibold">{{ group.label }}</h3>
            <span class="tb-section-count tabular-nums">{{ group.tools.length }}</span>
            <span class="tb-section-rule" aria-hidden="true" />
          </div>

          <div class="grid gap-4 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            <article
              v-for="tool in group.tools"
              :key="tool.toolType"
              class="tb-card group flex cursor-pointer flex-col"
              role="button"
              tabindex="0"
              data-testid="toolbox-tool-card"
              :data-tool-type="tool.toolType"
              :data-tool-name="tool.name"
              @click="openCreate(tool)"
              @keydown.enter.prevent="openCreate(tool)"
              @keydown.space.prevent="openCreate(tool)"
            >
              <div class="flex items-start gap-3">
                <span class="tb-card-icon shrink-0">
                  <NIcon size="19"><component :is="toolIcon(tool)" /></NIcon>
                </span>
                <div class="min-w-0 flex-1">
                  <div class="flex items-start justify-between gap-2">
                    <h4 class="tb-card-title m-0 text-[14px] font-semibold leading-snug">
                      {{ tool.name }}
                    </h4>
                    <span v-if="tool.supportsMultiInput" class="tb-multi-tag shrink-0">可多选</span>
                  </div>
                  <div class="tb-card-source mt-1 text-[11.5px]">
                    {{ inputModesText(tool) }}
                  </div>
                </div>
              </div>

              <p class="tb-card-desc m-0 mt-3 flex-1 text-[12.5px] leading-relaxed" :title="tool.description">
                {{ tool.description }}
              </p>

              <div class="tb-card-foot mt-4 flex items-center justify-between gap-2 pt-3">
                <NTooltip trigger="hover" :disabled="!tool.acceptedExtensions?.length">
                  <template #trigger>
                    <div class="flex min-w-0 flex-wrap items-center gap-1">
                      <template v-if="formatExtBadges(tool.acceptedExtensions).visible.length > 0">
                        <span
                          v-for="ext in formatExtBadges(tool.acceptedExtensions).visible"
                          :key="ext"
                          class="tb-ext-pill font-mono-code"
                        >
                          {{ ext }}
                        </span>
                        <span
                          v-if="formatExtBadges(tool.acceptedExtensions).extra > 0"
                          class="tb-ext-more font-mono-code"
                        >
                          +{{ formatExtBadges(tool.acceptedExtensions).extra }}
                        </span>
                      </template>
                      <span v-else class="tb-ext-more">文件或文件夹</span>
                    </div>
                  </template>
                  支持格式：{{ formatToolboxExtensions(tool.acceptedExtensions) }}
                </NTooltip>

                <button
                  type="button"
                  class="tb-card-action shrink-0"
                  data-testid="toolbox-tool-open"
                  :data-tool-type="tool.toolType"
                  @click.stop="openCreate(tool)"
                >
                  <span>开始处理</span>
                  <NIcon size="13" class="tb-card-arrow"><ArrowForwardOutline /></NIcon>
                </button>
              </div>
            </article>
          </div>
        </section>
      </div>
    </main>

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
/* 领域强调色：按语义分配（青/绿/靛/紫/玫 + 中性灰），拉开组间色相距离；
   通用工具用中性灰，避免与警告状态（琥珀色）撞色。
   浅色模式用 700/800 级深色，保证白字实底按钮与白底/浅灰底文字对比度均 ≥ 4.5；
   深色模式用 400 级亮色，保证深底上的文字与图标可读。 */
.tb-page {
  --tb-accent: var(--gis-accent);
  --tb-on-accent: #ffffff;
  padding-bottom: 12px;
}

html:not(.light) .tb-page {
  --tb-on-accent: #04121f;
}

/* 栅格与影像处理：航测青 */
.tb-accent--imagery {
  --tb-accent: #155e75;
}
/* 地形数据处理：林冠绿 */
.tb-accent--terrain {
  --tb-accent: #065f46;
}
/* 矢量数据处理：坐标靛 */
.tb-accent--vector {
  --tb-accent: #4338ca;
}
/* 三维数据与模型切片：轨道紫 */
.tb-accent--tiles3d {
  --tb-accent: #a21caf;
}
/* 瓦片与模型后处理：精修玫 */
.tb-accent--postprocess {
  --tb-accent: #be123c;
}
/* 通用工具：星岩灰（中性，不占用状态色相） */
.tb-accent--common {
  --tb-accent: #475569;
}

html:not(.light) .tb-accent--imagery {
  --tb-accent: #22d3ee;
}
html:not(.light) .tb-accent--terrain {
  --tb-accent: #34d399;
}
html:not(.light) .tb-accent--vector {
  --tb-accent: #818cf8;
}
html:not(.light) .tb-accent--tiles3d {
  --tb-accent: #e879f9;
}
html:not(.light) .tb-accent--postprocess {
  --tb-accent: #fb7185;
}
html:not(.light) .tb-accent--common {
  --tb-accent: #94a3b8;
}

.tb-title {
  color: var(--gis-text);
}

.tb-subtitle,
.tb-muted {
  color: var(--gis-text-secondary);
}

.tb-faint {
  color: var(--gis-text-muted);
}

.tb-strong {
  color: var(--gis-text);
  font-weight: 600;
}

.tb-label {
  color: var(--gis-text-secondary);
}

/* 顶部工作台页头 */
.tb-header {
  border-radius: 14px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: var(--gis-card);
  overflow: hidden;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

html.light .tb-header {
  border-color: #e2e8f0;
  background: #ffffff;
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.04),
    0 4px 12px -8px rgba(15, 23, 42, 0.08);
}

.tb-count-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  color: var(--gis-accent);
  background: var(--gis-accent-soft);
}

.tb-dir-bar {
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  background: rgba(2, 6, 23, 0.22);
}

html.light .tb-dir-bar {
  border-top-color: #eef2f6;
  background: #f8fafc;
}

.tb-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  flex: none;
}

.tb-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
}

.tb-status-pill--ok {
  color: #34d399;
  background: rgba(16, 185, 129, 0.14);
}
.tb-status-pill--warn {
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.14);
}
.tb-status-pill--error {
  color: #fb7185;
  background: rgba(244, 63, 94, 0.14);
}
.tb-status-pill--muted {
  color: var(--gis-text-muted);
  background: rgba(148, 163, 184, 0.14);
}

html.light .tb-status-pill--ok {
  color: #047857;
  background: #ecfdf5;
}
html.light .tb-status-pill--warn {
  color: #b45309;
  background: #fffbeb;
}
html.light .tb-status-pill--error {
  color: #be123c;
  background: #fff1f2;
}

.tb-dir-path-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: min(460px, 100%);
}

.tb-dir-path {
  color: var(--gis-text);
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-sep {
  width: 1px;
  height: 12px;
  background: rgba(148, 163, 184, 0.35);
}

.tb-subdirs-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 7px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: transparent;
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  cursor: pointer;
  transition: border-color 160ms ease, color 160ms ease, background-color 160ms ease;
}

.tb-subdirs-trigger:hover {
  color: var(--gis-text);
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
}

html.light .tb-subdirs-trigger {
  border-color: #cbd5e1;
  background: #ffffff;
}

.tb-subdirs-popover {
  min-width: 240px;
  padding: 2px 0;
}

.tb-dir-code {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  color: var(--gis-text);
  background: rgba(148, 163, 184, 0.14);
}

/* 分组筛选胶囊 */
.tb-filter-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: var(--gis-card);
  color: var(--gis-text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 160ms ease;
}

.tb-filter-tab:hover {
  color: var(--gis-text);
  border-color: color-mix(in srgb, var(--tb-accent) 45%, rgba(148, 163, 184, 0.3));
}

.tb-filter-tab.is-active {
  color: var(--tb-on-accent);
  border-color: var(--tb-accent);
  background: var(--tb-accent);
}

html.light .tb-filter-tab {
  border-color: #e2e8f0;
  background: #ffffff;
}

html.light .tb-filter-tab.is-active {
  color: var(--tb-on-accent);
  border-color: var(--tb-accent);
  background: var(--tb-accent);
}

.tb-filter-tab.is-active .tb-filter-dot {
  background: var(--tb-on-accent);
}

.tb-filter-tab.is-active .tb-filter-count {
  color: color-mix(in srgb, var(--tb-on-accent) 82%, transparent);
}

.tb-filter-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--tb-accent);
}

.tb-filter-count {
  font-size: 11px;
  color: var(--gis-text-muted);
}

/* 分组 Panel 容器 */
.tb-section {
  position: relative;
  padding: 18px 18px 20px;
  border-radius: 14px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(4, 10, 23, 0.42);
  box-shadow: inset 0 1px 0 rgba(125, 211, 252, 0.06);
}

html.light .tb-section {
  border-color: #dbe3ee;
  background: #f1f5f9;
  box-shadow: inset 0 1px 0 #ffffff;
}

.tb-section-bar {
  width: 3px;
  height: 15px;
  border-radius: 999px;
  background: var(--tb-accent);
  flex: none;
}

.tb-section-icon {
  color: var(--tb-accent);
  flex: none;
}

.tb-section-title {
  color: var(--gis-text);
}

.tb-section-count {
  font-size: 11.5px;
  font-weight: 500;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--tb-accent);
  background: color-mix(in srgb, var(--tb-accent) 12%, transparent);
}

.tb-section-rule {
  flex: 1;
  height: 1px;
  background: rgba(148, 163, 184, 0.18);
}

html.light .tb-section-rule {
  background: #e2e8f0;
}

/* 工具卡片：顶部细色条 + 悬停边框环绕灯条 */
.tb-card {
  position: relative;
  overflow: hidden;
  padding: 16px 16px 14px;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: var(--gis-card);
  box-shadow: 0 2px 8px -4px rgba(0, 0, 0, 0.35);
  transition:
    transform 180ms cubic-bezier(0.22, 1, 0.36, 1),
    border-color 180ms ease,
    box-shadow 180ms ease;
  outline: none;
}

.tb-card::before {
  content: '';
  position: absolute;
  inset: 0 auto auto 0;
  width: 100%;
  height: 2px;
  background: linear-gradient(90deg, var(--tb-accent), transparent 78%);
  opacity: 0.85;
  transition: opacity 200ms ease;
  pointer-events: none;
}

.tb-card::after {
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
    transparent 150deg,
    color-mix(in srgb, var(--tb-accent) 28%, transparent) 200deg,
    color-mix(in srgb, var(--tb-accent) 82%, #ffffff) 245deg,
    var(--tb-accent) 270deg,
    color-mix(in srgb, var(--tb-accent) 30%, transparent) 325deg,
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

html.light .tb-card {
  border-color: #e2e8f0;
  background: #ffffff;
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.04),
    0 3px 10px -6px rgba(15, 23, 42, 0.08);
}

.tb-card:hover {
  transform: translateY(-2px);
  border-color: color-mix(in srgb, var(--tb-accent) 68%, #64748b);
  box-shadow: 0 14px 28px -16px rgba(0, 0, 0, 0.6);
}

.tb-card:hover::before {
  opacity: 0;
}

.tb-card:hover::after {
  opacity: 1;
  animation: gis-border-beam 2.6s linear infinite;
}

html.light .tb-card:hover {
  border-color: color-mix(in srgb, var(--tb-accent) 58%, #cbd5e1);
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.05),
    0 12px 24px -14px rgba(15, 23, 42, 0.22);
}

.tb-card:focus-visible {
  border-color: var(--tb-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--tb-accent) 26%, transparent);
}

.tb-card-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border-radius: 10px;
  color: var(--tb-accent);
  background: color-mix(in srgb, var(--tb-accent) 12%, transparent);
  border: 1px solid color-mix(in srgb, var(--tb-accent) 22%, transparent);
  transition: transform 180ms ease, background-color 180ms ease;
}

.tb-card:hover .tb-card-icon {
  transform: scale(1.04);
  background: color-mix(in srgb, var(--tb-accent) 18%, transparent);
}

.tb-card-title {
  color: var(--gis-text);
}

.tb-card-source {
  color: var(--gis-text-muted);
}

.tb-multi-tag {
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 500;
  color: var(--tb-accent);
  background: color-mix(in srgb, var(--tb-accent) 12%, transparent);
}

.tb-card-desc {
  color: var(--gis-text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 2.6em;
}

.tb-card-foot {
  border-top: 1px solid rgba(148, 163, 184, 0.14);
}

html.light .tb-card-foot {
  border-top-color: #f1f5f9;
}

.tb-ext-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.02em;
  color: var(--gis-text-secondary);
  background: rgba(148, 163, 184, 0.12);
}

html.light .tb-ext-pill {
  color: #475569;
  background: #f1f5f9;
}

.tb-ext-more {
  font-size: 10.5px;
  color: var(--gis-text-muted);
  padding: 0 2px;
}

.tb-card-action {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px 6px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--tb-accent);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 160ms ease, color 160ms ease;
}

.tb-card-action:hover,
.tb-card:hover .tb-card-action {
  background: color-mix(in srgb, var(--tb-accent) 12%, transparent);
}

.tb-card-arrow {
  transition: transform 160ms ease;
}

.tb-card:hover .tb-card-arrow {
  transform: translateX(2px);
}

.tb-empty-panel {
  border-radius: 14px;
  border: 1px dashed rgba(148, 163, 184, 0.3);
  background: var(--gis-card);
}

html.light .tb-empty-panel {
  border-color: #cbd5e1;
  background: #ffffff;
}

.tb-skeleton {
  height: 164px;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.16);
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
  .tb-card:hover::after {
    animation: none;
  }
  .tb-card,
  .tb-card::before,
  .tb-card::after,
  .tb-card-icon,
  .tb-card-arrow,
  .tb-filter-tab,
  .tb-subdirs-trigger,
  .tb-card-action {
    transition: none;
  }
  .tb-card:hover,
  .tb-card:hover .tb-card-icon,
  .tb-card:hover .tb-card-arrow {
    transform: none;
  }
}
</style>
