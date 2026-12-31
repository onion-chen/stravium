<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { NAlert, NButton, NIcon, NInputNumber, NSelect, NSpin } from 'naive-ui'
import { RefreshOutline, SettingsOutline } from '@vicons/ionicons5'
import { fetchCrsCatalog } from '@/api/crs'
import type { CrsOption } from '@/types/domain'

const props = withDefaults(
  defineProps<{
    modelValue: number | null
    /** 是否允许「高级自定义 SRID」兜底入口 */
    allowCustom?: boolean
    disabled?: boolean
    label?: string
    /** 自定义 SRID 模式的补充说明；不传时沿用地质建模场景的说明。 */
    hint?: string
  }>(),
  {
    allowCustom: true,
    disabled: false,
    label: '坐标系 SRID',
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: number | null): void
  (e: 'change', value: number | null, option: CrsOption | null): void
}>()

/** 目录接口不可用时的最小常用兜底（仍以服务端目录为优先）。 */
const FALLBACK_OPTIONS: CrsOption[] = [
  {
    srid: 4490,
    code: 'EPSG:4490',
    name: 'CGCS2000 地理坐标系',
    englishName: 'CGCS2000',
    type: 'geographic',
    group: 'cgcs2000_geo',
    groupLabel: '中国国家标准（CGCS2000 地理坐标）',
    unit: 'degree',
    zone: null,
    areaOfUse: '中国全域',
    recommended: true,
  },
  {
    srid: 4326,
    code: 'EPSG:4326',
    name: 'WGS 84 地理坐标系',
    englishName: 'WGS 84',
    type: 'geographic',
    group: 'common',
    groupLabel: '国际与 Web 常用',
    unit: 'degree',
    zone: null,
    areaOfUse: '全球',
    recommended: true,
  },
  {
    srid: 3857,
    code: 'EPSG:3857',
    name: 'WGS 84 / Web 墨卡托投影',
    englishName: 'WGS 84 / Pseudo-Mercator',
    type: 'projected',
    group: 'common',
    groupLabel: '国际与 Web 常用',
    unit: 'metre',
    zone: null,
    areaOfUse: '全球 Web 地图切片',
    recommended: true,
  },
]

const loading = ref(false)
const loadError = ref('')
const options = ref<CrsOption[]>([])
const usingFallback = ref(false)
const customMode = ref(false)
const customDraft = ref<number | null>(null)

function optionLabel(item: CrsOption): string {
  const parts = [`${item.name}（${item.code}）`]
  if (item.zone) parts.push(item.zone)
  else if (item.areaOfUse) parts.push(item.areaOfUse)
  if (item.recommended) parts.push('★ 推荐')
  return parts.join(' · ')
}

const selectOptions = computed(() => {
  const groups = new Map<string, Array<{ label: string; value: number }>>()
  for (const item of options.value) {
    const key = item.groupLabel || '其他坐标系'
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push({ label: optionLabel(item), value: item.srid })
  }
  const result: Array<{
    type: 'group'
    key: string
    label: string
    children: Array<{ label: string; value: number }>
  }> = []
  for (const [key, children] of groups) {
    result.push({ type: 'group', key, label: key, children })
  }
  // 已选值不在目录中（如历史数据）时补一个选项，避免 NSelect 显示裸数字
  const current = props.modelValue
  if (
    current !== null &&
    Number.isFinite(current) &&
    !options.value.some((item) => item.srid === current)
  ) {
    result.unshift({
      type: 'group',
      key: '__current__',
      label: '当前值',
      children: [{ label: `EPSG:${current}（目录外）`, value: current }],
    })
  }
  return result
})

const selectedOption = computed<CrsOption | null>(
  () => options.value.find((item) => item.srid === props.modelValue) ?? null,
)

const selectedSummary = computed(() => {
  if (customMode.value) {
    return customDraft.value && customDraft.value >= 2000 && customDraft.value <= 100000
      ? `自定义 EPSG:${customDraft.value}`
      : '自定义 SRID 需为 2000–100000 的整数'
  }
  const option = selectedOption.value
  if (!option) return props.modelValue ? `EPSG:${props.modelValue}` : '尚未选择坐标系'
  const detail = option.zone || option.areaOfUse
  return `${option.code} · ${option.name}${detail ? ` · ${detail}` : ''}`
})

const customValid = computed(
  () =>
    customDraft.value !== null &&
    Number.isInteger(customDraft.value) &&
    customDraft.value >= 2000 &&
    customDraft.value <= 100000,
)

async function loadCatalog() {
  loading.value = true
  loadError.value = ''
  usingFallback.value = false
  try {
    const list = await fetchCrsCatalog()
    if (list.length > 0) {
      options.value = list
    } else {
      options.value = FALLBACK_OPTIONS
      usingFallback.value = true
    }
  } catch {
    options.value = FALLBACK_OPTIONS
    usingFallback.value = true
    loadError.value = '坐标系目录暂时不可用，已加载常用兜底坐标系。'
  } finally {
    loading.value = false
    syncFromModel(props.modelValue)
  }
}

function syncFromModel(value: number | null) {
  if (value !== null && Number.isFinite(value)) {
    const known = options.value.some((item) => item.srid === value)
    if (!known) {
      customMode.value = true
      customDraft.value = value
      return
    }
    customMode.value = false
    customDraft.value = value
  } else {
    customMode.value = false
    customDraft.value = null
  }
}

function handleSelect(value: number | null) {
  const option = options.value.find((item) => item.srid === value) ?? null
  emit('update:modelValue', value)
  emit('change', value, option)
}

function enterCustomMode() {
  customMode.value = true
  customDraft.value =
    props.modelValue !== null && Number.isFinite(props.modelValue) ? props.modelValue : 4490
  if (customValid.value) {
    emit('update:modelValue', customDraft.value)
    emit('change', customDraft.value, null)
  }
}

function exitCustomMode() {
  customMode.value = false
  const fallback = options.value.find((item) => item.srid === 4490) ?? options.value[0] ?? null
  const next = fallback ? fallback.srid : null
  emit('update:modelValue', next)
  emit('change', next, fallback)
}

function handleCustomInput(value: number | null) {
  customDraft.value = value
  if (customValid.value) {
    emit('update:modelValue', value)
    emit('change', value, null)
  }
}

watch(
  () => props.modelValue,
  (value) => {
    if (customMode.value) {
      if (value !== null && value !== customDraft.value) {
        // 外部改为标准目录值：退出自定义模式
        const known = options.value.some((item) => item.srid === value)
        if (known) {
          customMode.value = false
          customDraft.value = value
        }
      }
      return
    }
    if (value !== null && options.value.length > 0) {
      const known = options.value.some((item) => item.srid === value)
      if (!known) {
        customMode.value = true
        customDraft.value = value
      }
    }
  },
)

onMounted(() => {
  void loadCatalog()
})

defineExpose({
  reload: loadCatalog,
  getState: () => ({
    value: props.modelValue,
    loading: loading.value,
    usingFallback: usingFallback.value,
    customMode: customMode.value,
    customDraft: customDraft.value,
    valid: !customMode.value || customValid.value,
    count: options.value.length,
  }),
})
</script>

<template>
  <div class="crs-select" data-crs-select :data-crs-srid="modelValue ?? ''" :data-crs-custom="customMode ? 'true' : 'false'">
    <div v-if="loading" class="crs-loading" data-crs-loading>
      <NSpin size="small" />
      <span>正在加载标准坐标系目录…</span>
    </div>

    <template v-else-if="!customMode">
      <div class="flex items-center gap-2">
        <NSelect
          class="min-w-0 flex-1"
          :value="modelValue"
          :options="selectOptions"
          :disabled="disabled"
          filterable
          clearable
          :placeholder="`搜索或选择${label}（名称 / EPSG / 城市 / 分带）`"
          :menu-props="{ style: { maxWidth: '680px' } }"
          data-crs-select-input
          @update:value="handleSelect"
        />
        <NButton
          v-if="allowCustom"
          size="small"
          secondary
          :disabled="disabled"
          data-crs-enter-custom
          title="高级：手动输入 2000–100000 的 EPSG SRID"
          @click="enterCustomMode"
        >
          <template #icon><NIcon><SettingsOutline /></NIcon></template>
          自定义
        </NButton>
      </div>
      <div class="crs-summary" data-crs-summary>
        {{ selectedSummary }}
      </div>
      <div v-if="usingFallback" class="crs-hint" data-crs-fallback>
        <span>{{ loadError || '目录接口无数据，已使用常用兜底坐标系。' }}</span>
        <NButton size="tiny" quaternary :loading="loading" @click="loadCatalog">
          <template #icon><NIcon><RefreshOutline /></NIcon></template>
          重试目录
        </NButton>
      </div>
    </template>

    <template v-else>
      <div class="flex items-center gap-2">
        <NInputNumber
          class="min-w-0 flex-1"
          :value="customDraft"
          :min="2000"
          :max="100000"
          :step="1"
          :precision="0"
          :show-button="false"
          :disabled="disabled"
          placeholder="输入 EPSG SRID（2000–100000），例如 4490"
          data-crs-custom-input
          @update:value="handleCustomInput"
        />
        <NButton size="small" secondary :disabled="disabled" data-crs-exit-custom @click="exitCustomMode">
          选择标准坐标系
        </NButton>
      </div>
      <div class="crs-summary" :class="{ 'is-error': !customValid }" data-crs-custom-summary>
        {{ selectedSummary }}
      </div>
      <div class="crs-hint">
        {{
          hint ||
          '高级入口：仅当目录未收录所需坐标系时使用；srid 必须为 2000–100000 的整数，建模/质检时将按该坐标系解析钻孔坐标。'
        }}
      </div>
    </template>

    <NAlert v-if="loadError && !usingFallback" type="warning" :bordered="false" class="mt-1">
      {{ loadError }}
    </NAlert>
  </div>
</template>

<style scoped>
.crs-select {
  width: 100%;
}
.crs-loading {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  color: var(--gis-text-secondary);
  font-size: 12px;
}
.crs-summary {
  margin-top: 5px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  word-break: break-word;
}
.crs-summary.is-error {
  color: var(--gis-health-bad-text);
}
.crs-hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  margin-top: 4px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.55;
}
</style>
