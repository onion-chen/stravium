<script setup lang="ts">
import { computed, h, type VNodeChild } from 'vue'
import {
  NButton,
  NColorPicker,
  NFormItem,
  NIcon,
  NInputNumber,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSlider,
  NSpace,
  NSwitch,
} from 'naive-ui'
import { AddOutline, TrashOutline } from '@vicons/ionicons5'
import type { GisDataset, GisWhiteModelStyleConfig } from '@/types/domain'
import { extractMetaFields } from '@/utils/format'
import { message } from '@/utils/discrete'
import { COLOR_RAMPS, COLOR_RAMP_OPTIONS } from '@/utils/gisStyle'
import {
  WHITE_MODEL_MIN_STOPS,
  applyRampToWhiteModelStops,
  buildWhiteModelGradientCss,
  distributeWhiteModelStopHeights,
  extractWhiteModelMetaHints,
} from '@/utils/whiteModelStyle'

const props = defineProps<{
  config: GisWhiteModelStyleConfig
  dataset: GisDataset | null
}>()

const style = props.config

const metaHints = computed(() => extractWhiteModelMetaHints(props.dataset?.metaJson ?? null))

const fieldOptions = computed(() => {
  const fromMeta = extractMetaFields(props.dataset?.metaJson ?? null)
  const list = new Set<string>(fromMeta)
  if (metaHints.value.heightField) list.add(metaHints.value.heightField)
  if (style.heightField) list.add(style.heightField)
  return Array.from(list).map((name) => ({ label: name, value: name }))
})

const rampOptions = COLOR_RAMP_OPTIONS.map((item) => ({
  label: item.label,
  value: item.value,
}))

function rampGradient(rampId: string, reverse: boolean): string {
  const stops = COLOR_RAMPS[rampId] || COLOR_RAMPS.viridis
  const ordered = reverse ? [...stops].reverse() : stops
  return `linear-gradient(to right, ${ordered.join(', ')})`
}

function renderRampLabel(option: { value?: string | number }): VNodeChild {
  const rampId = String(option.value ?? 'viridis')
  return h('div', {
    class: 'wm-ramp-option',
    style: { background: rampGradient(rampId, Boolean(style.reverseRamp)) },
  })
}

const previewGradientCss = computed(() => buildWhiteModelGradientCss(style))

const rangeSummary = computed(() => {
  if (!metaHints.value.hasRange) return ''
  return `${metaHints.value.minHeight} m ~ ${metaHints.value.maxHeight} m`
})

const opacityPercent = computed({
  get: () => Math.round((Number(style.opacity) || 1) * 100),
  set: (value: number) => {
    const safe = Number.isFinite(value) ? Math.min(100, Math.max(5, value)) : 100
    style.opacity = Number((safe / 100).toFixed(2))
  },
})

function handleRampChange(rampId: string) {
  style.colorRamp = rampId
  style.stops = applyRampToWhiteModelStops(style.stops, rampId, Boolean(style.reverseRamp))
}

function handleReverseChange(reverse: boolean) {
  style.reverseRamp = reverse
  style.stops = applyRampToWhiteModelStops(style.stops, style.colorRamp, reverse)
}

function handleDistributeHeights() {
  const minH = metaHints.value.minHeight
  const maxH = metaHints.value.maxHeight
  const heights = distributeWhiteModelStopHeights(style.stops.length, minH, maxH)
  style.stops = style.stops.map((stop, idx) => ({
    height: heights[idx] ?? stop.height,
    color: stop.color,
  }))
}

function handleAddStop() {
  const last = style.stops[style.stops.length - 1]
  const prev = style.stops[style.stops.length - 2]
  const step = last && prev && last.height > prev.height ? last.height - prev.height : 20
  const nextHeight = Number(((last ? last.height : 0) + step).toFixed(1))
  const nextStops = [...style.stops, { height: nextHeight, color: last?.color || '#3B82F6' }]
  style.stops = applyRampToWhiteModelStops(nextStops, style.colorRamp, Boolean(style.reverseRamp))
}

function handleRemoveStop(index: number) {
  if (style.stops.length <= WHITE_MODEL_MIN_STOPS) {
    message.warning('按高度色带着色时至少需要保留 2 个高度分段')
    return
  }
  const nextStops = style.stops.filter((_, idx) => idx !== index)
  style.stops = applyRampToWhiteModelStops(nextStops, style.colorRamp, Boolean(style.reverseRamp))
}
</script>

<template>
  <div class="wm-style-panel">
    <NFormItem label="着色方式" :show-feedback="false" class="mb-3">
      <NRadioGroup v-model:value="style.colorMode" size="small">
        <NRadioButton value="solid">单色</NRadioButton>
        <NRadioButton value="height_ramp">按高度色带</NRadioButton>
      </NRadioGroup>
    </NFormItem>

    <template v-if="style.colorMode === 'solid'">
      <NFormItem label="建筑颜色" :show-feedback="false" class="mb-3">
        <div class="w-full max-w-[220px]">
          <NColorPicker
            v-model:value="style.solidColor"
            :modes="['hex']"
            :show-alpha="false"
            size="small"
          />
        </div>
      </NFormItem>
    </template>

    <template v-else>
      <div class="wm-section">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <NFormItem label="高度字段" :show-feedback="false">
            <NSelect
              v-model:value="style.heightField"
              :options="fieldOptions"
              filterable
              tag
              placeholder="选择或输入高度字段"
              size="small"
            />
          </NFormItem>

          <NFormItem label="高度倍率" :show-feedback="false">
            <NInputNumber
              v-model:value="style.heightScale"
              :min="0.01"
              :max="1000"
              :step="0.1"
              size="small"
              class="w-full"
            />
          </NFormItem>
        </div>

        <div v-if="rangeSummary" class="mt-2 text-xs text-slate-400">
          当前建筑高度范围：{{ rangeSummary }}
        </div>
      </div>

      <div class="wm-section">
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span class="wm-section-title">色带与高度分段</span>
          <NSpace align="center" :size="10">
            <div class="flex items-center gap-1.5 text-xs text-slate-300">
              <span>反转色带</span>
              <NSwitch
                :value="style.reverseRamp"
                size="small"
                @update:value="handleReverseChange"
              />
            </div>
            <NButton size="tiny" quaternary type="primary" @click="handleDistributeHeights">
              按高度范围均分
            </NButton>
          </NSpace>
        </div>

        <NFormItem label="快速应用色带" :show-feedback="false" class="mb-2">
          <NSelect
            :value="style.colorRamp"
            :options="rampOptions"
            :render-label="renderRampLabel"
            size="small"
            placeholder="请选择色带"
            @update:value="handleRampChange"
          />
        </NFormItem>

        <div
          class="wm-gradient-bar"
          :style="{ background: previewGradientCss }"
          aria-label="当前高度色带预览"
        />
        <div class="mb-3 mt-1 flex items-center justify-between text-[11px] text-slate-400">
          <span>{{ style.stops[0]?.height ?? 0 }} m</span>
          <span>{{ style.stops[style.stops.length - 1]?.height ?? 0 }} m</span>
        </div>

        <div class="space-y-2">
          <div
            v-for="(stop, index) in style.stops"
            :key="index"
            class="wm-stop-row"
          >
            <span class="text-xs text-slate-400 w-5 shrink-0">{{ index + 1 }}</span>
            <NInputNumber
              v-model:value="stop.height"
              :step="1"
              size="small"
              class="flex-1 min-w-0"
              placeholder="高度（米）"
            >
              <template #suffix>m</template>
            </NInputNumber>
            <div class="w-24 shrink-0">
              <NColorPicker
                v-model:value="stop.color"
                :modes="['hex']"
                :show-alpha="false"
                size="small"
              />
            </div>
            <NButton
              size="tiny"
              quaternary
              type="error"
              :disabled="style.stops.length <= WHITE_MODEL_MIN_STOPS"
              aria-label="删除分段"
              @click="handleRemoveStop(index)"
            >
              <template #icon>
                <NIcon><TrashOutline /></NIcon>
              </template>
            </NButton>
          </div>
        </div>

        <NButton size="small" dashed block class="mt-2.5" @click="handleAddStop">
          <template #icon>
            <NIcon><AddOutline /></NIcon>
          </template>
          添加高度分段
        </NButton>
      </div>

      <NFormItem label="缺失高度默认色" :show-feedback="false" class="mb-3">
        <div class="w-full max-w-[220px]">
          <NColorPicker
            v-model:value="style.defaultColor"
            :modes="['hex']"
            :show-alpha="false"
            size="small"
          />
        </div>
      </NFormItem>
    </template>

    <NFormItem :label="`不透明度（${opacityPercent}%）`" :show-feedback="false">
      <NSlider v-model:value="opacityPercent" :min="5" :max="100" :step="1" class="w-full" />
    </NFormItem>
  </div>
</template>

<style scoped>
.wm-style-panel {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wm-section {
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
  background: rgba(15, 23, 42, 0.2);
}

.wm-section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-text-secondary, #cbd5e1);
}

.wm-ramp-option {
  width: 100%;
  height: 16px;
  border-radius: 4px;
  border: 1px solid rgba(148, 163, 184, 0.28);
}

.wm-gradient-bar {
  width: 100%;
  height: 12px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.3);
}

.wm-stop-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
</style>
