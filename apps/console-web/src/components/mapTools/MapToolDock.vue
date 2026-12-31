<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  NButton,
  NIcon,
  NInputNumber,
  NSlider,
  NSwitch,
  NTooltip,
} from 'naive-ui'
import {
  AnalyticsOutline,
  CloseOutline,
  CopyOutline,
  EyeOffOutline,
  EyeOutline,
  LocateOutline,
  PauseOutline,
  PlayOutline,
  SunnyOutline,
  TrashOutline,
  WaterOutline,
} from '@vicons/ionicons5'
import type {
  AreaUnit,
  DistanceMode,
  DistanceUnit,
  FloodOptions,
  LosOptions,
  MapToolEngineMode,
  MapToolId,
  MapToolResultItem,
  ShadowOptions,
} from '@/types/mapTools'
import { MAP_TOOL_LABELS, formatMinutesToTime } from '@/utils/mapTools/formatters'

const props = withDefaults(
  defineProps<{
    mode: MapToolEngineMode
    activeTool: MapToolId | null
    hint?: string
    results?: MapToolResultItem[]
    distanceUnit: DistanceUnit
    areaUnit: AreaUnit
    distanceMode?: DistanceMode
    losOptions?: LosOptions
    shadowOptions?: ShadowOptions
    floodOptions?: FloodOptions
    hasActiveFlood?: boolean
    hasTerrain?: boolean
    depthTestEnabled?: boolean
    /** 避让左侧地质模型面板或右侧状态栏时调整停靠位置 */
    positionClass?: string
  }>(),
  {
    hint: '',
    results: () => [],
    distanceMode: 'straight',
    losOptions: () => ({ observerHeight: 1.8, sampleCount: 80 }),
    shadowOptions: () => ({ date: '', minutes: 600, playing: false }),
    floodOptions: () => ({ minHeight: 0, maxHeight: 50, currentHeight: 0, speed: 2, playing: false }),
    hasActiveFlood: false,
    hasTerrain: false,
    depthTestEnabled: true,
    positionClass: 'top-3 right-3',
  },
)

const emit = defineEmits<{
  (e: 'select-tool', tool: MapToolId): void
  (e: 'cancel-tool'): void
  (e: 'update:distanceUnit', value: DistanceUnit): void
  (e: 'update:areaUnit', value: AreaUnit): void
  (e: 'update:distanceMode', value: DistanceMode): void
  (e: 'update:losOptions', value: LosOptions): void
  (e: 'update:shadowOptions', value: ShadowOptions): void
  (e: 'update:floodOptions', value: FloodOptions): void
  (e: 'update:depthTestEnabled', value: boolean): void
  (e: 'toggle-visible', id: string, visible: boolean): void
  (e: 'focus-result', id: string): void
  (e: 'remove-result', id: string): void
  (e: 'clear-all'): void
  (e: 'open-profile', id: string): void
  (e: 'copy-result', item: MapToolResultItem): void
}>()

const expanded = ref(false)
const expandedResultIds = ref<Set<string>>(new Set())

const basicTools = computed<Array<{ id: MapToolId; label: string; desc: string }>>(() => {
  const list: Array<{ id: MapToolId; label: string; desc: string }> = [
    { id: 'distance', label: '测距', desc: '测量折线总长度' },
    { id: 'area', label: '测面', desc: '测量多边形面积与周长' },
  ]
  if (props.mode === '3d') {
    list.push({ id: 'triangle', label: '三角测量', desc: '测量斜距、水平距与高差' })
  }
  list.push({ id: 'coord', label: '坐标拾取', desc: props.mode === '3d' ? '拾取经纬度与高程' : '拾取经纬度与投影坐标' })
  return list
})

const analysisTools = computed<Array<{ id: MapToolId; label: string; desc: string }>>(() => {
  if (props.mode !== '3d') return []
  return [
    { id: 'los', label: '通视分析', desc: '检查观察点与目标点之间是否遮挡' },
    { id: 'profile', label: '地形剖面', desc: '绘制折线查看高程起伏剖面图' },
    { id: 'shadow', label: '日照阴影', desc: '模拟不同日期与时段的采光遮挡' },
    { id: 'flood', label: '淹没模拟', desc: '模拟水位抬升与淹没范围估算' },
  ]
})

function handleToolClick(id: MapToolId) {
  if (props.activeTool === id) {
    emit('cancel-tool')
  } else {
    emit('select-tool', id)
    // Auto-collapse drawer for canvas-drawing tools so the panel doesn't block clicks.
    if (id !== 'shadow' && id !== 'flood') {
      expanded.value = false
    }
  }
}

function handleDockKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && expanded.value && !props.activeTool) {
    expanded.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleDockKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleDockKeydown)
})

function toggleDetail(id: string) {
  const next = new Set(expandedResultIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedResultIds.value = next
}

function updateObserverHeight(val: number | null) {
  emit('update:losOptions', {
    ...props.losOptions,
    observerHeight: val === null ? 1.8 : Math.max(0, Math.min(200, val)),
  })
}

function updateShadowMinutes(val: number) {
  emit('update:shadowOptions', { ...props.shadowOptions, minutes: val })
}

function updateShadowDate(evt: Event) {
  const input = evt.target as HTMLInputElement
  emit('update:shadowOptions', { ...props.shadowOptions, date: input.value })
}

function toggleShadowPlay() {
  emit('update:shadowOptions', {
    ...props.shadowOptions,
    playing: !props.shadowOptions.playing,
  })
}

function updateFloodCurrent(val: number) {
  emit('update:floodOptions', { ...props.floodOptions, currentHeight: val })
}

function updateFloodSpeed(val: number | null) {
  emit('update:floodOptions', {
    ...props.floodOptions,
    speed: val === null ? 2 : Math.max(0.5, Math.min(20, val)),
  })
}

function toggleFloodPlay() {
  emit('update:floodOptions', {
    ...props.floodOptions,
    playing: !props.floodOptions.playing,
  })
}
</script>

<template>
  <div
    class="gis-tool-dock pointer-events-none absolute z-20 flex flex-col items-end gap-2"
    :class="positionClass"
  >
    <!-- 触发胶囊按钮 -->
    <div class="pointer-events-auto flex items-center gap-1.5">
      <div
        v-if="activeTool"
        class="gis-tool-active-pill flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs shadow-lg backdrop-blur"
      >
        <span class="font-medium">{{ MAP_TOOL_LABELS[activeTool] }}</span>
        <button
          type="button"
          class="gis-tool-exit-btn rounded px-1 text-[11px]"
          title="退出当前工具 (Esc)"
          @click="emit('cancel-tool')"
        >退出</button>
      </div>
      <NTooltip placement="left">
        <template #trigger>
          <button
            type="button"
            class="gis-tool-trigger"
            :class="{ 'is-active': expanded || Boolean(activeTool) }"
            aria-label="量测与分析工具箱"
            @click="expanded = !expanded"
          >
            <svg
              width="17"
              height="17"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
            >
              <path d="M8.5 7V5.2C8.5 4.54 9.04 4 9.7 4h4.6c.66 0 1.2.54 1.2 1.2V7" />
              <rect x="3" y="7" width="18" height="12.5" rx="2" />
              <path d="M3 12h18" />
              <rect x="10" y="10.4" width="4" height="3.2" rx="0.8" fill="currentColor" fill-opacity="0.18" />
            </svg>
          </button>
        </template>
        {{ mode === '3d' ? '三维量测与分析工具箱' : '地图量测工具箱' }}
      </NTooltip>
    </div>

    <!-- 展开的工具箱浮窗 -->
    <div
      v-if="expanded"
      class="gis-tool-panel pointer-events-auto flex max-h-[min(74vh,620px)] w-[292px] max-w-[calc(100vw-32px)] flex-col overflow-hidden rounded-lg border shadow-2xl backdrop-blur"
    >
      <div class="gis-tool-panel-head flex items-center justify-between px-3 py-2">
        <div class="flex items-center gap-1.5 text-xs font-semibold">
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="M8.5 7V5.2C8.5 4.54 9.04 4 9.7 4h4.6c.66 0 1.2.54 1.2 1.2V7" />
            <rect x="3" y="7" width="18" height="12.5" rx="2" />
            <path d="M3 12h18" />
            <rect x="10" y="10.4" width="4" height="3.2" rx="0.8" fill="currentColor" fill-opacity="0.18" />
          </svg>
          <span>{{ mode === '3d' ? '三维量测与分析' : '地图量测工具' }}</span>
        </div>
        <NButton text size="tiny" title="收起" @click="expanded = false">
          <template #icon><NIcon><CloseOutline /></NIcon></template>
        </NButton>
      </div>

      <div class="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-2.5">
        <!-- 基础量测 -->
        <section>
          <div class="gis-tool-sec-title mb-1.5">基础量测</div>
          <div class="grid grid-cols-2 gap-1.5">
            <NTooltip v-for="t in basicTools" :key="t.id" placement="top" :delay="400">
              <template #trigger>
                <button
                  type="button"
                  class="gis-tool-btn"
                  :class="{ 'is-active': activeTool === t.id }"
                  @click="handleToolClick(t.id)"
                >
                  {{ t.label }}
                </button>
              </template>
              {{ t.desc }}
            </NTooltip>
          </div>
        </section>

        <!-- 三维分析 -->
        <section v-if="analysisTools.length">
          <div class="gis-tool-sec-title mb-1.5">三维分析</div>
          <div class="grid grid-cols-2 gap-1.5">
            <NTooltip v-for="t in analysisTools" :key="t.id" placement="top" :delay="400">
              <template #trigger>
                <button
                  type="button"
                  class="gis-tool-btn flex items-center justify-center gap-1"
                  :class="{ 'is-active': activeTool === t.id }"
                  @click="handleToolClick(t.id)"
                >
                  <NIcon v-if="t.id === 'los' || t.id === 'profile'" size="13"><AnalyticsOutline /></NIcon>
                  <NIcon v-else-if="t.id === 'shadow'" size="13"><SunnyOutline /></NIcon>
                  <NIcon v-else-if="t.id === 'flood'" size="13"><WaterOutline /></NIcon>
                  <span>{{ t.label }}</span>
                </button>
              </template>
              {{ t.desc }}
            </NTooltip>
          </div>
        </section>

        <!-- 深度检测开关（仅 3D） -->
        <section v-if="mode === '3d'" class="gis-tool-param rounded border px-2.5 py-2">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="font-medium">地形遮挡检测</span>
            <NSwitch
              size="small"
              :value="depthTestEnabled"
              @update:value="(v: boolean) => emit('update:depthTestEnabled', v)"
            />
          </div>
          <div class="gis-tool-muted mt-1 text-[10px] leading-relaxed">
            开启后按地形真实遮挡；关闭后图形不会被地表挡住。
          </div>
        </section>

        <!-- 操作提示 -->
        <div v-if="hint" class="gis-tool-hint rounded border px-2.5 py-1.5 text-[11px] leading-relaxed">
          {{ hint }}
        </div>

        <!-- 测距参数 -->
        <section v-if="activeTool === 'distance'" class="gis-tool-param space-y-2 rounded border p-2">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="gis-tool-muted shrink-0">距离单位</span>
            <div class="grid grid-cols-3 gap-1">
              <button
                v-for="opt in [
                  { value: 'auto', label: '自动' },
                  { value: 'm', label: '米' },
                  { value: 'km', label: '千米' },
                ]"
                :key="opt.value"
                type="button"
                class="gis-tool-chip"
                :class="{ 'is-active': distanceUnit === opt.value }"
                @click="emit('update:distanceUnit', opt.value as DistanceUnit)"
              >{{ opt.label }}</button>
            </div>
          </div>
          <div v-if="mode === '3d'" class="flex items-center justify-between gap-2 text-[11px]">
            <span class="gis-tool-muted shrink-0">量测方式</span>
            <div class="grid grid-cols-2 gap-1">
              <button
                v-for="opt in [
                  { value: 'straight', label: '直线' },
                  { value: 'ground', label: '贴地' },
                ]"
                :key="opt.value"
                type="button"
                class="gis-tool-chip"
                :class="{ 'is-active': distanceMode === opt.value }"
                @click="emit('update:distanceMode', opt.value as DistanceMode)"
              >{{ opt.label }}</button>
            </div>
          </div>
        </section>

        <!-- 测面参数 -->
        <section v-if="activeTool === 'area'" class="gis-tool-param space-y-1.5 rounded border p-2">
          <div class="gis-tool-muted text-[11px]">面积单位</div>
          <div class="grid grid-cols-5 gap-1">
            <button
              v-for="opt in [
                { value: 'auto', label: '自动' },
                { value: 'm2', label: 'm²' },
                { value: 'km2', label: 'km²' },
                { value: 'mu', label: '亩' },
                { value: 'ha', label: '公顷' },
              ]"
              :key="opt.value"
              type="button"
              class="gis-tool-chip"
              :class="{ 'is-active': areaUnit === opt.value }"
              @click="emit('update:areaUnit', opt.value as AreaUnit)"
            >{{ opt.label }}</button>
          </div>
        </section>

        <!-- 通视分析参数 -->
        <section v-if="activeTool === 'los'" class="gis-tool-param space-y-2 rounded border p-2">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="gis-tool-muted shrink-0">观察高度 (m)</span>
            <NInputNumber
              :value="losOptions.observerHeight"
              :min="0"
              :max="200"
              :step="0.5"
              size="small"
              class="w-28"
              @update:value="updateObserverHeight"
            />
          </div>
          <div v-if="!hasTerrain" class="text-[11px] leading-relaxed text-amber-400">
            当前未加载地形图层，分析结果仅针对场景中已加载的三维模型。
          </div>
        </section>

        <!-- 剖面提示 -->
        <div
          v-if="activeTool === 'profile' && !hasTerrain"
          class="gis-tool-param rounded border p-2 text-[11px] leading-relaxed text-amber-400"
        >
          当前未加载地形图层，剖面采样仅反映已加载三维模型的表面起伏。
        </div>

        <!-- 日照阴影参数 -->
        <section v-if="activeTool === 'shadow'" class="gis-tool-param space-y-2 rounded border p-2">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="gis-tool-muted">日期</span>
            <input
              type="date"
              :value="shadowOptions.date"
              class="gis-tool-date rounded border px-2 py-0.5 text-xs"
              @change="updateShadowDate"
            />
          </div>
          <div class="space-y-1">
            <div class="flex items-center justify-between text-[11px]">
              <span class="gis-tool-muted">时间</span>
              <span class="font-mono-code font-medium">{{ formatMinutesToTime(shadowOptions.minutes) }}</span>
            </div>
            <NSlider
              :value="shadowOptions.minutes"
              :min="360"
              :max="1080"
              :step="5"
              :format-tooltip="formatMinutesToTime"
              @update:value="updateShadowMinutes"
            />
          </div>
          <div class="flex justify-end">
            <NButton size="tiny" secondary @click="toggleShadowPlay">
              <template #icon>
                <NIcon>
                  <PauseOutline v-if="shadowOptions.playing" />
                  <PlayOutline v-else />
                </NIcon>
              </template>
              {{ shadowOptions.playing ? '暂停播放' : '自动播放' }}
            </NButton>
          </div>
        </section>

        <!-- 淹没模拟参数 -->
        <section
          v-if="hasActiveFlood || activeTool === 'flood'"
          class="gis-tool-param space-y-2 rounded border p-2"
        >
          <div v-if="!hasActiveFlood" class="gis-tool-muted text-[11px]">
            先在场景中绘制淹没区域并右键完成，即可调节水位动画。
          </div>
          <template v-else>
            <div class="space-y-1">
              <div class="flex items-center justify-between text-[11px]">
                <span class="gis-tool-muted">当前水位</span>
                <span class="font-mono-code font-medium">{{ floodOptions.currentHeight.toFixed(1) }} m</span>
              </div>
              <NSlider
                :value="floodOptions.currentHeight"
                :min="floodOptions.minHeight"
                :max="floodOptions.maxHeight"
                :step="0.5"
                @update:value="updateFloodCurrent"
              />
              <div class="gis-tool-muted flex justify-between font-mono-code text-[10px]">
                <span>{{ floodOptions.minHeight.toFixed(0) }}m</span>
                <span>{{ floodOptions.maxHeight.toFixed(0) }}m</span>
              </div>
            </div>
            <div class="flex items-center justify-between gap-2 text-[11px]">
              <span class="gis-tool-muted shrink-0">上涨速度 (m/s)</span>
              <NInputNumber
                :value="floodOptions.speed"
                :min="0.5"
                :max="20"
                :step="0.5"
                size="tiny"
                class="w-24"
                @update:value="updateFloodSpeed"
              />
              <NButton size="tiny" secondary @click="toggleFloodPlay">
                <template #icon>
                  <NIcon>
                    <PauseOutline v-if="floodOptions.playing" />
                    <PlayOutline v-else />
                  </NIcon>
                </template>
                {{ floodOptions.playing ? '暂停' : '涨水' }}
              </NButton>
            </div>
          </template>
        </section>

        <!-- 结果列表 -->
        <section>
          <div class="mb-1.5 flex items-center justify-between">
            <span class="gis-tool-sec-title">分析记录（{{ results.length }}）</span>
            <NButton
              v-if="results.length"
              text
              size="tiny"
              type="error"
              @click="emit('clear-all')"
            >
              清空全部
            </NButton>
          </div>
          <div v-if="!results.length" class="gis-tool-muted py-3 text-center text-[11px]">
            暂无记录，选择上方工具开始操作
          </div>
          <div v-else class="space-y-1.5">
            <div
              v-for="item in results"
              :key="item.id"
              class="gis-tool-result rounded border px-2.5 py-2 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <button
                  type="button"
                  class="min-w-0 flex-1 cursor-pointer truncate border-0 bg-transparent p-0 text-left font-medium text-inherit hover:underline"
                  @click="toggleDetail(item.id)"
                >
                  {{ item.title }}
                </button>
                <span class="gis-tool-summary shrink-0 font-mono-code text-[11px]">
                  {{ item.summary }}
                </span>
              </div>

              <div
                v-if="expandedResultIds.has(item.id)"
                class="gis-tool-details mt-1.5 space-y-0.5 border-t border-dashed pt-1.5 text-[11px]"
              >
                <div
                  v-for="(d, idx) in item.details"
                  :key="idx"
                  class="flex items-center justify-between gap-2"
                >
                  <span class="gis-tool-muted shrink-0">{{ d.label }}</span>
                  <span class="truncate font-mono-code">{{ d.value }}</span>
                </div>
              </div>

              <div class="mt-1.5 flex items-center justify-end gap-1">
                <NButton
                  v-if="item.tool === 'profile'"
                  text
                  size="tiny"
                  title="查看剖面图"
                  @click="emit('open-profile', item.id)"
                >
                  剖面图
                </NButton>
                <NButton
                  text
                  size="tiny"
                  title="定位到该结果"
                  @click="emit('focus-result', item.id)"
                >
                  <template #icon><NIcon><LocateOutline /></NIcon></template>
                </NButton>
                <NButton
                  text
                  size="tiny"
                  :title="item.visible ? '隐藏' : '显示'"
                  @click="emit('toggle-visible', item.id, !item.visible)"
                >
                  <template #icon>
                    <NIcon>
                      <EyeOutline v-if="item.visible" />
                      <EyeOffOutline v-else />
                    </NIcon>
                  </template>
                </NButton>
                <NButton
                  text
                  size="tiny"
                  title="复制结果"
                  @click="emit('copy-result', item)"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
                <NButton
                  text
                  size="tiny"
                  type="error"
                  title="删除"
                  @click="emit('remove-result', item.id)"
                >
                  <template #icon><NIcon><TrashOutline /></NIcon></template>
                </NButton>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.gis-tool-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 7px;
  border: 1px solid rgba(34, 211, 238, 0.42);
  background: #0b1120;
  color: #67e8f9;
  box-shadow: 0 8px 20px -8px rgba(0, 0, 0, 0.65);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease, transform 0.15s ease;
}
.gis-tool-trigger:hover {
  border-color: #22d3ee;
  background: #111d35;
  color: #a5f3fc;
}
.gis-tool-trigger.is-active {
  border-color: #22d3ee;
  background: #0891b2;
  color: #ffffff;
}
html.light .gis-tool-trigger {
  border-color: rgba(14, 116, 144, 0.35);
  background: #ffffff;
  color: #0e7490;
  box-shadow: 0 4px 12px -4px rgba(15, 23, 42, 0.2);
}
html.light .gis-tool-trigger:hover {
  border-color: #0e7490;
  background: #f0f9ff;
  color: #0e7490;
}
html.light .gis-tool-trigger.is-active {
  border-color: #0e7490;
  background: #0e7490;
  color: #ffffff;
}
.gis-tool-active-pill {
  border-color: rgba(34, 211, 238, 0.45);
  background: rgba(11, 17, 32, 0.92);
  color: #67e8f9;
}
html.light .gis-tool-active-pill {
  border-color: rgba(14, 116, 144, 0.4);
  background: rgba(255, 255, 255, 0.95);
  color: #0e7490;
}
.gis-tool-exit-btn {
  border: none;
  line-height: 1.4;
  background: rgba(248, 113, 113, 0.2);
  color: #fca5a5;
  cursor: pointer;
}
.gis-tool-exit-btn:hover {
  background: rgba(248, 113, 113, 0.35);
}
html.light .gis-tool-exit-btn {
  background: rgba(239, 68, 68, 0.14);
  color: #b91c1c;
}
html.light .gis-tool-exit-btn:hover {
  background: rgba(239, 68, 68, 0.24);
}
.gis-tool-chip {
  height: 26px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  background: rgba(15, 23, 42, 0.72);
  color: #cbd5e1;
  font-size: 11px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}
.gis-tool-chip:hover {
  border-color: rgba(34, 211, 238, 0.65);
  color: #67e8f9;
}
.gis-tool-chip.is-active {
  border-color: #22d3ee;
  background: rgba(34, 211, 238, 0.2);
  color: #ecfeff;
  font-weight: 600;
}
html.light .gis-tool-chip {
  background: #ffffff;
  border-color: rgba(100, 116, 139, 0.28);
  color: #334155;
}
html.light .gis-tool-chip:hover {
  border-color: rgba(14, 116, 144, 0.65);
  color: #0e7490;
}
html.light .gis-tool-chip.is-active {
  border-color: #0e7490;
  background: rgba(14, 116, 144, 0.12);
  color: #0e7490;
}
.gis-tool-panel {
  border-color: rgba(34, 211, 238, 0.3);
  background: rgba(9, 16, 30, 0.94);
  color: #cbd5e1;
}
html.light .gis-tool-panel {
  border-color: rgba(14, 116, 144, 0.28);
  background: rgba(255, 255, 255, 0.96);
  color: #334155;
}
.gis-tool-panel-head {
  border-bottom: 1px solid rgba(148, 163, 184, 0.22);
  color: #67e8f9;
}
html.light .gis-tool-panel-head {
  color: #0e7490;
}
.gis-tool-sec-title {
  font-size: 11px;
  font-weight: 600;
  color: #94a3b8;
}
html.light .gis-tool-sec-title {
  color: #64748b;
}
.gis-tool-btn {
  height: 30px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.26);
  background: rgba(15, 23, 42, 0.72);
  color: #e2e8f0;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}
.gis-tool-btn:hover {
  border-color: rgba(34, 211, 238, 0.65);
  color: #67e8f9;
}
.gis-tool-btn.is-active {
  border-color: #22d3ee;
  background: rgba(34, 211, 238, 0.2);
  color: #ecfeff;
  font-weight: 600;
}
html.light .gis-tool-btn {
  background: rgba(241, 245, 249, 0.9);
  border-color: rgba(100, 116, 139, 0.25);
  color: #1e293b;
}
html.light .gis-tool-btn:hover {
  border-color: rgba(14, 116, 144, 0.65);
  color: #0e7490;
}
html.light .gis-tool-btn.is-active {
  border-color: #0e7490;
  background: rgba(14, 116, 144, 0.14);
  color: #0e7490;
}
.gis-tool-hint {
  border-color: rgba(34, 211, 238, 0.3);
  background: rgba(34, 211, 238, 0.1);
  color: #a5f3fc;
}
html.light .gis-tool-hint {
  border-color: rgba(14, 116, 144, 0.28);
  background: rgba(14, 116, 144, 0.08);
  color: #0e7490;
}
.gis-tool-param {
  border-color: rgba(148, 163, 184, 0.22);
  background: rgba(15, 23, 42, 0.5);
}
html.light .gis-tool-param {
  background: rgba(248, 250, 252, 0.9);
}
.gis-tool-muted {
  color: #94a3b8;
}
html.light .gis-tool-muted {
  color: #64748b;
}
.gis-tool-date {
  border-color: rgba(148, 163, 184, 0.32);
  background: rgba(15, 23, 42, 0.85);
  color: #e2e8f0;
}
html.light .gis-tool-date {
  background: #ffffff;
  color: #0f172a;
}
.gis-tool-result {
  border-color: rgba(148, 163, 184, 0.2);
  background: rgba(15, 23, 42, 0.6);
}
html.light .gis-tool-result {
  background: rgba(248, 250, 252, 0.9);
}
.gis-tool-summary {
  color: #67e8f9;
}
html.light .gis-tool-summary {
  color: #0e7490;
}
.gis-tool-details {
  border-color: rgba(148, 163, 184, 0.22);
}
</style>
