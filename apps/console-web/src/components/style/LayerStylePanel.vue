<script setup lang="ts">
import { computed, h, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NColorPicker,
  NFormItem,
  NGrid,
  NGridItem,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NPopover,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSlider,
  NSwitch,
  NTag,
} from 'naive-ui'
import {
  AddOutline,
  BookmarkOutline,
  ChevronDownOutline,
  SparklesOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { getDatasetFieldStats } from '@/api/datasets'
import {
  createStyleTemplate,
  deleteStyleTemplate,
  listStyleTemplates,
} from '@/api/styleTemplates'
import { ApiError } from '@/types/api'
import type {
  GisDataset,
  GisStyleTemplateView,
  GisSymbolOverride,
  RuleFilterOperator,
  StyleTemplateGeometryType,
} from '@/types/domain'
import { message } from '@/utils/discrete'
import { extractMetaFields } from '@/utils/format'
import LayerStylePreview from './LayerStylePreview.vue'
import {
  applyStylePreset,
  CATEGORY_PALETTE,
  COLOR_RAMP_OPTIONS,
  COLOR_RAMPS,
  defaultLabelPlacement,
  detectGeometryType,
  extractMetaFieldInfos,
  FILL_PATTERN_OPTIONS,
  GRADUATED_METHOD_OPTIONS,
  isNumericFieldType,
  LABEL_PLACEMENT_OPTIONS,
  LINE_CAP_OPTIONS,
  LINE_DASH_OPTIONS,
  LINE_JOIN_OPTIONS,
  makeSymbolForColor,
  POINT_SHAPE_OPTIONS,
  RASTER_COLORIZER_MODE_OPTIONS,
  RASTER_SCALING_OPTIONS,
  resolveGisStyleConfig,
  RULE_FILTER_OPERATOR_OPTIONS,
  sampleColorRamp,
  setSymbolMainColor,
  STYLE_PRESETS,
  STYLE_RENDER_MODE_OPTIONS,
  symbolMainColor,
  toGisStylePayload,
  type ResolvedGisStyleConfig,
  type ResolvedGraduatedBreak,
  type ResolvedStyleRule,
  type StylePreset,
} from '@/utils/gisStyle'

const props = withDefaults(
  defineProps<{
    config: ResolvedGisStyleConfig
    dataset: GisDataset | null
    raster?: boolean
  }>(),
  { raster: false },
)

const style = props.config
const geometryType = computed(() =>
  detectGeometryType(props.dataset?.metaJson, props.dataset?.category),
)

const rasterOpacity = computed(() =>
  Math.min(1, Math.max(0, Number(style.raster.opacity) || 0)),
)

const fieldOptions = computed(() => {
  const names = new Set<string>(extractMetaFields(props.dataset?.metaJson))
  const restored = [style.label.field, style.categorized.field, style.graduated.field]
  for (const field of restored) {
    const text = (field || '').trim()
    if (text) names.add(text)
  }
  return Array.from(names).map((field) => ({ label: field, value: field }))
})

const fieldInfos = computed(() => extractMetaFieldInfos(props.dataset?.metaJson))
const hasFieldTypeInfo = computed(() => fieldInfos.value.some((item) => item.type))
const numericFieldOptions = computed(() => {
  if (!hasFieldTypeInfo.value) return fieldOptions.value
  const names = fieldInfos.value
    .filter((item) => isNumericFieldType(item.type))
    .map((item) => item.name)
  const restored = style.graduated.field.trim()
  if (restored && !names.includes(restored) && isNumericFieldType(
    fieldInfos.value.find((item) => item.name === restored)?.type,
  )) {
    names.push(restored)
  }
  return names.map((name) => ({ label: name, value: name }))
})
const hasNumericFields = computed(() => {
  if (!hasFieldTypeInfo.value) return true
  return fieldInfos.value.some((item) => isNumericFieldType(item.type))
})
const nonNumericFieldNames = computed(() =>
  fieldInfos.value
    .filter((item) => item.type && !isNumericFieldType(item.type))
    .map((item) => item.name),
)

const activeStyleTab = ref<'symbol' | 'label'>('symbol')
const activeGeometry = ref<'point' | 'line' | 'polygon'>('point')
const templatePopoverOpen = ref(false)
const detailsOpen = ref({
  point: false,
  line: false,
  polygon: false,
  label: false,
})

const GEOMETRY_TAB_OPTIONS: Array<{ value: 'point' | 'line' | 'polygon'; label: string }> = [
  { value: 'point', label: '点符号' },
  { value: 'line', label: '线符号' },
  { value: 'polygon', label: '面符号' },
]

watch(
  () => [props.dataset?.id, geometryType.value] as const,
  () => {
    const kind = geometryType.value
    if (kind === 'point' || kind === 'line' || kind === 'polygon') {
      activeGeometry.value = kind
    } else {
      activeGeometry.value = 'point'
    }
  },
  { immediate: true },
)

function toggleDetails(key: 'point' | 'line' | 'polygon' | 'label') {
  detailsOpen.value[key] = !detailsOpen.value[key]
}

function handleApplyPreset(preset: StylePreset) {
  const applied = applyStylePreset(style, preset.id)
  if (!applied) return
  if (preset.focusGroup === 'label') {
    activeStyleTab.value = 'label'
    if (!style.label.field.trim() && fieldOptions.value.length > 0) {
      style.label.field = String(fieldOptions.value[0]?.value || '')
    }
    if (geometryType.value) {
      style.label.placement = defaultLabelPlacement(geometryType.value)
    }
  } else {
    activeStyleTab.value = 'symbol'
    activeGeometry.value = preset.focusGroup
  }
  templatePopoverOpen.value = false
  message.success(`已套用「${preset.name}」样式`)
}

/* ----------------------------- 样式模板库 ----------------------------- */

const templates = ref<GisStyleTemplateView[]>([])
const templatesLoading = ref(false)
const saveTemplateOpen = ref(false)
const saveTemplateName = ref('')
const saveTemplateDesc = ref('')
const saveTemplateError = ref('')
const saveTemplateLoading = ref(false)
const deletingTemplateId = ref<number | null>(null)

async function loadTemplates() {
  templatesLoading.value = true
  try {
    const list = await listStyleTemplates(
      { category: props.raster ? 'imagery' : 'vector' },
      { silentError: true },
    )
    templates.value = Array.isArray(list) ? list : []
  } catch {
    templates.value = []
  } finally {
    templatesLoading.value = false
  }
}

watch(
  () => props.raster,
  () => {
    void loadTemplates()
  },
  { immediate: true },
)

function handleApplyTemplate(tpl: GisStyleTemplateView) {
  try {
    const raw = JSON.parse(tpl.styleJson)
    const resolved = resolveGisStyleConfig(raw)
    Object.assign(style, resolved)
    templatePopoverOpen.value = false
    message.success(`已套用模板「${tpl.name}」`)
  } catch {
    message.error('这个模板暂时无法读取，请稍后重试')
  }
}

function openSaveTemplateModal() {
  saveTemplateName.value = ''
  saveTemplateDesc.value = ''
  saveTemplateError.value = ''
  saveTemplateOpen.value = true
}

async function submitSaveTemplate() {
  if (saveTemplateLoading.value) return
  const name = saveTemplateName.value.trim()
  if (!name) {
    saveTemplateError.value = '请输入模板名称'
    return
  }
  if (name.length > 120) {
    saveTemplateError.value = '模板名称最多 120 个字'
    return
  }
  saveTemplateLoading.value = true
  saveTemplateError.value = ''
  try {
    const geom: StyleTemplateGeometryType = props.raster
      ? 'raster'
      : geometryType.value ?? 'mixed'
    await createStyleTemplate({
      name,
      description: saveTemplateDesc.value.trim() || undefined,
      category: props.raster ? 'imagery' : 'vector',
      geometryType: geom,
      style: toGisStylePayload(style),
    })
    message.success('已保存为自定义样式模板')
    saveTemplateOpen.value = false
    await loadTemplates()
  } catch (err) {
    saveTemplateError.value =
      err instanceof ApiError ? err.message : '保存模板失败，请稍后重试'
  } finally {
    saveTemplateLoading.value = false
  }
}

async function handleDeleteTemplate(tpl: GisStyleTemplateView) {
  if (tpl.isBuiltin || deletingTemplateId.value !== null) return
  deletingTemplateId.value = tpl.id
  try {
    await deleteStyleTemplate(tpl.id)
    message.success(`已删除模板「${tpl.name}」`)
    templates.value = templates.value.filter((item) => item.id !== tpl.id)
  } catch {
    // 全局拦截器已提示错误
  } finally {
    deletingTemplateId.value = null
  }
}

/* ----------------------------- 影像伪彩色色带 ----------------------------- */

const rasterColorizerEnabled = computed({
  get: () => style.raster.colorizer !== null,
  set: (enabled: boolean) => {
    if (enabled) {
      if (!style.raster.colorizer) {
        const colors = sampleColorRamp('viridis', 5)
        style.raster.colorizer = {
          mode: 'linear',
          defaultColor: '#000000',
          defaultOpacity: 0,
          stops: colors.map((color, idx) => ({
            value: idx * 25,
            color,
            opacity: 1,
            label: '',
          })),
        }
      }
    } else {
      style.raster.colorizer = null
    }
  },
})

const rasterRampPreset = ref('viridis')

function applyRasterRampPreset(rampId: string) {
  rasterRampPreset.value = rampId
  const cz = style.raster.colorizer
  if (!cz) return
  const count = Math.max(2, cz.stops.length)
  const colors = sampleColorRamp(rampId, count)
  cz.stops.forEach((stop, idx) => {
    stop.color = colors[idx] || stop.color
  })
}

function addRasterColorStop() {
  const cz = style.raster.colorizer
  if (!cz || cz.stops.length >= 64) return
  const last = cz.stops[cz.stops.length - 1]
  cz.stops.push({
    value: last ? Number((last.value + 10).toFixed(2)) : 0,
    color: CATEGORY_PALETTE[cz.stops.length % CATEGORY_PALETTE.length],
    opacity: 1,
    label: '',
  })
}

function removeRasterColorStop(index: number) {
  const cz = style.raster.colorizer
  if (!cz || cz.stops.length <= 2) {
    message.warning('伪彩色色带至少需要保留 2 个颜色断点')
    return
  }
  cz.stops.splice(index, 1)
}

/* ----------------------------- 规则渲染 ----------------------------- */

function addRuleItem() {
  const rules = style.ruleBased.rules
  if (rules.length >= 64) {
    message.warning('最多添加 64 条规则')
    return
  }
  const index = rules.length
  rules.push({
    name: `规则 ${index + 1}`,
    enabled: true,
    filterField: fieldOptions.value[0]?.value ? String(fieldOptions.value[0].value) : '',
    filterOperator: 'eq',
    filterValue: '',
    minZoom: null,
    maxZoom: null,
    symbol: makeSymbolForColor(geometryType.value, CATEGORY_PALETTE[index % CATEGORY_PALETTE.length]),
  })
}

function removeRuleItem(index: number) {
  style.ruleBased.rules.splice(index, 1)
}

function ruleFilterValueText(rule: ResolvedStyleRule): string {
  if (Array.isArray(rule.filterValue)) return rule.filterValue.join(', ')
  return rule.filterValue === undefined || rule.filterValue === null ? '' : String(rule.filterValue)
}

function updateRuleFilterValue(rule: ResolvedStyleRule, raw: string) {
  if (rule.filterOperator === 'in') {
    rule.filterValue = raw
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 50)
  } else {
    rule.filterValue = raw
  }
}

function updateRuleOperator(rule: ResolvedStyleRule, op: RuleFilterOperator) {
  rule.filterOperator = op
  if (op === 'in' && !Array.isArray(rule.filterValue)) {
    const text = String(rule.filterValue ?? '').trim()
    rule.filterValue = text ? text.split(',').map((s) => s.trim()).filter(Boolean) : []
  } else if (op !== 'in' && Array.isArray(rule.filterValue)) {
    rule.filterValue = rule.filterValue.join(', ')
  }
}

/* ----------------------------- 分类渲染 ----------------------------- */

const classifying = ref(false)
const classifyError = ref('')
const classifyHint = ref('')

function handleCategoryFieldChange(value: string) {
  const next = value.trim()
  if (next === style.categorized.field) return
  style.categorized.field = next
  style.categorized.items = []
  classifyError.value = ''
  classifyHint.value = ''
}

function ensureDatasetForStats(): GisDataset | null {
  const ds = props.dataset
  if (!ds) {
    message.warning('请先在基础配置中选择关联数据集')
    return null
  }
  return ds
}

async function handleClassify() {
  if (classifying.value) return
  const field = style.categorized.field.trim()
  if (!field) {
    message.warning('请先选择要分类的字段')
    return
  }
  const ds = ensureDatasetForStats()
  if (!ds) return
  classifying.value = true
  classifyError.value = ''
  classifyHint.value = ''
  try {
    const stats = await getDatasetFieldStats(
      ds.id,
      { field, mode: 'distinct', limit: 100 },
      { silentError: true },
    )
    const existing = new Map(
      style.categorized.items.map((item) => [String(item.value), item] as const),
    )
    const items = (stats.distinctValues || []).map((entry, index) => {
      const previous = existing.get(String(entry.value))
      const color = CATEGORY_PALETTE[index % CATEGORY_PALETTE.length]
      const previousSymbol = previous?.symbol
      return {
        value: entry.value,
        label: previous?.label || String(entry.value),
        symbol:
          previousSymbol && Object.keys(previousSymbol).length > 0
            ? { ...previousSymbol }
            : makeSymbolForColor(geometryType.value, color),
      }
    })
    style.categorized.items = items
    if (items.length === 0) {
      classifyHint.value = `字段「${field}」没有可用取值，请换一个字段试试。`
    } else if (stats.truncated) {
      classifyHint.value = `字段「${field}」的取值较多，这里列出了前 ${items.length} 个，其余会归到「其他」样式。`
    } else {
      classifyHint.value = `已按字段「${field}」生成 ${items.length} 条分类图例（共 ${stats.totalCount} 个要素，${stats.nullCount} 条未填写）。`
    }
  } catch (err) {
    classifyError.value =
      err instanceof ApiError ? err.message : '读取字段取值失败，请稍后重试'
  } finally {
    classifying.value = false
  }
}

function addCategoryItem() {
  const items = style.categorized.items
  if (items.length >= 100) {
    message.warning('最多添加 100 项分类图例')
    return
  }
  const index = items.length
  items.push({
    value: `新分类 ${index + 1}`,
    label: `新分类 ${index + 1}`,
    symbol: makeSymbolForColor(geometryType.value, CATEGORY_PALETTE[index % CATEGORY_PALETTE.length]),
  })
}

function removeCategoryItem(index: number) {
  style.categorized.items.splice(index, 1)
}

/* ----------------------------- 分级渲染 ----------------------------- */

const classCount = ref(5)
const graduatedAlgorithm = ref<'equal_interval' | 'quantile'>('equal_interval')
const graduating = ref(false)
const graduateError = ref('')
const graduateHint = ref('')

watch(
  () => style.graduated.method,
  (method) => {
    if (method === 'equal_interval' || method === 'quantile') {
      graduatedAlgorithm.value = method
    }
  },
  { immediate: true },
)

watch(
  () => style.graduated.breaks.length,
  (len) => {
    if (len >= 2 && len <= 20) classCount.value = len
  },
  { immediate: true },
)

function handleGraduatedFieldChange(value: string) {
  const next = value.trim()
  if (next === style.graduated.field) return
  style.graduated.field = next
  style.graduated.breaks = []
  graduateError.value = ''
  graduateHint.value = ''
}

function formatStatValue(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)))
}

async function handleAutoGraduate() {
  if (graduating.value) return
  const field = style.graduated.field.trim()
  if (!field) {
    message.warning('请先选择要分级的数值字段')
    return
  }
  const ds = ensureDatasetForStats()
  if (!ds) return
  if (hasFieldTypeInfo.value && !hasNumericFields.value) {
    message.warning('当前数据集没有数值字段，无法分级')
    return
  }
  const count = Math.min(20, Math.max(2, Math.round(Number(classCount.value) || 5)))
  classCount.value = count
  graduating.value = true
  graduateError.value = ''
  graduateHint.value = ''
  try {
    const stats = await getDatasetFieldStats(
      ds.id,
      { field, mode: 'range', classes: count },
      { silentError: true },
    )
    const algorithm = graduatedAlgorithm.value
    const rawBreaks = algorithm === 'quantile' ? stats.quantileBreaks : stats.equalIntervalBreaks
    const edges = (Array.isArray(rawBreaks) ? rawBreaks : [])
      .filter((n) => typeof n === 'number' && Number.isFinite(n))
      .slice(0, count + 1)
    if (edges.length < 2) {
      graduateError.value = '这个字段没有足够的数值来分级，请换一个数值字段试试'
      return
    }
    const colors = sampleColorRamp(style.graduated.colorRamp, edges.length - 1)
    const breaks: ResolvedGraduatedBreak[] = []
    for (let i = 0; i < edges.length - 1; i += 1) {
      const min = edges[i]
      const max = edges[i + 1]
      breaks.push({
        min,
        max,
        label: `${formatStatValue(min)} ~ ${formatStatValue(max)}`,
        symbol: makeSymbolForColor(geometryType.value, colors[i] || '#3B82F6'),
      })
    }
    style.graduated.breaks = breaks
    style.graduated.method = algorithm
    graduateHint.value = `已按${algorithm === 'quantile' ? '分位数' : '等间距'}生成 ${breaks.length} 个区间（最小 ${formatStatValue(stats.min)}，最大 ${formatStatValue(stats.max)}，平均 ${formatStatValue(stats.avg)}）。`
  } catch (err) {
    graduateError.value =
      err instanceof ApiError ? err.message : '读取字段数值失败，请稍后重试'
  } finally {
    graduating.value = false
  }
}

function rampGradient(rampId: string): string {
  const stops = COLOR_RAMPS[rampId] || COLOR_RAMPS.blue
  return `linear-gradient(90deg, ${stops.join(', ')})`
}

/** 色带下拉项渲染：只显示纯渐变色条并铺满整行（不叠加文字，参考 ArcGIS 配色方案选择）。 */
function renderRampLabel(option: unknown) {
  const item = (option || {}) as { label?: unknown; value?: unknown }
  const rampId = String(item.value ?? '')
  return h('div', {
    'aria-label': String(item.label ?? rampId),
    style: `display:block;flex:1 1 auto;width:100%;min-width:0;height:22px;border-radius:4px;border:1px solid rgba(148,163,184,0.45);background:${rampGradient(rampId)};`,
  })
}

function handleRampChange(value: string) {
  style.graduated.colorRamp = value
  const breaks = style.graduated.breaks
  if (breaks.length === 0) return
  const colors = sampleColorRamp(value, breaks.length)
  breaks.forEach((item, index) => {
    if (!item.symbol) item.symbol = {}
    setSymbolMainColor(item.symbol, geometryType.value, colors[index] || '#3B82F6')
  })
}

function updateBreakRange(br: ResolvedGraduatedBreak, key: 'min' | 'max', value: number | null) {
  br[key] = typeof value === 'number' && Number.isFinite(value) ? value : null
  style.graduated.method = 'manual'
}

function addGraduatedBreak() {
  const breaks = style.graduated.breaks
  if (breaks.length >= 32) {
    message.warning('最多添加 32 个分级区间')
    return
  }
  const last = breaks[breaks.length - 1]
  const color = CATEGORY_PALETTE[breaks.length % CATEGORY_PALETTE.length]
  breaks.push({
    min: last?.max ?? null,
    max: null,
    label: '',
    symbol: makeSymbolForColor(geometryType.value, color),
  })
}

function removeGraduatedBreak(index: number) {
  style.graduated.breaks.splice(index, 1)
}

/* ----------------------------- 图例颜色辅助 ----------------------------- */

function colorOfSymbol(symbol: GisSymbolOverride | undefined): string {
  return symbolMainColor(symbol, geometryType.value, style)
}

function setSymbolColor(target: { symbol: GisSymbolOverride }, value: string) {
  if (!target.symbol) target.symbol = {}
  setSymbolMainColor(target.symbol, geometryType.value, value)
}

function otherColor(kind: 'categorized' | 'graduated' | 'rule_based'): string {
  const target =
    kind === 'categorized'
      ? style.categorized.otherSymbol
      : kind === 'rule_based'
        ? style.ruleBased.otherSymbol
        : style.graduated.otherSymbol
  return symbolMainColor(target, geometryType.value, style)
}

function setOtherColor(kind: 'categorized' | 'graduated' | 'rule_based', value: string) {
  const target =
    kind === 'categorized'
      ? style.categorized.otherSymbol
      : kind === 'rule_based'
        ? style.ruleBased.otherSymbol
        : style.graduated.otherSymbol
  setSymbolMainColor(target, geometryType.value, value)
}
</script>

<template>
  <div class="layer-style-panel" data-layer-style-panel :data-style-raster="raster ? 'true' : 'false'">
    <!-- 影像图层：不透明度、重采样、模板库与单波段伪彩色色带 -->
    <template v-if="raster">
      <LayerStylePreview :config="style" :geometry-type="null" :raster="true" :raster-opacity="rasterOpacity" />
      <div class="style-template-bar">
        <NPopover
          v-model:show="templatePopoverOpen"
          trigger="click"
          placement="bottom-start"
          :width="320"
          :show-arrow="false"
        >
          <template #trigger>
            <NButton size="small" secondary data-style-template-trigger>
              <template #icon><NIcon><ChevronDownOutline /></NIcon></template>
              影像模板{{ templates.length > 0 ? ` (${templates.length})` : '' }}
            </NButton>
          </template>
          <div class="style-popover-body">
            <div v-if="templates.length > 0" class="style-preset-list">
              <div
                v-for="tpl in templates"
                :key="tpl.id"
                class="style-template-row"
              >
                <button
                  type="button"
                  class="style-preset-btn"
                  :title="tpl.description || tpl.name"
                  @click="handleApplyTemplate(tpl)"
                >
                  <span class="flex items-center gap-1.5">
                    <span class="style-preset-name">{{ tpl.name }}</span>
                    <NTag v-if="tpl.isBuiltin" size="tiny" :bordered="false" type="info">内置</NTag>
                  </span>
                  <span v-if="tpl.description" class="style-preset-desc">{{ tpl.description }}</span>
                </button>
                <NButton
                  v-if="!tpl.isBuiltin"
                  quaternary
                  size="tiny"
                  type="error"
                  :loading="deletingTemplateId === tpl.id"
                  aria-label="删除自定义模板"
                  @click="handleDeleteTemplate(tpl)"
                >
                  <template #icon><NIcon><TrashOutline /></NIcon></template>
                </NButton>
              </div>
            </div>
            <div v-else class="style-inline-hint">
              {{ templatesLoading ? '正在加载模板…' : '暂无影像模板，可将当前配色存为模板复用。' }}
            </div>
          </div>
        </NPopover>
        <NButton size="small" secondary @click="openSaveTemplateModal">
          <template #icon><NIcon><BookmarkOutline /></NIcon></template>
          存为模板
        </NButton>
      </div>

      <NGrid :cols="2" :x-gap="10" :y-gap="8">
        <NGridItem>
          <NFormItem :label="`不透明度 (${Math.round(rasterOpacity * 100)}%)`" :show-feedback="false">
            <NSlider v-model:value="style.raster.opacity" :min="0" :max="1" :step="0.05" />
          </NFormItem>
        </NGridItem>
        <NGridItem>
          <NFormItem label="重采样方式" :show-feedback="false">
            <NSelect
              v-model:value="style.raster.scaling"
              :options="[...RASTER_SCALING_OPTIONS]"
              placeholder="请选择重采样方式"
              data-style-raster-scaling
            />
          </NFormItem>
        </NGridItem>
      </NGrid>
      <div class="style-inline-hint style-inline-hint--tight">
        最近邻保留原始像素边界，双线性更平滑，兰索斯更锐利。
      </div>

      <div class="style-group mt-1" data-style-raster-colorizer>
        <div class="style-group-toggle">
          <span class="style-group-title">单波段伪彩色色带</span>
          <span class="style-group-desc">适合高程、坡度或指数等单波段数据</span>
          <NSwitch v-model:value="rasterColorizerEnabled" class="ml-auto" />
        </div>
        <div v-if="style.raster.colorizer" class="style-group-body">
          <NGrid :cols="2" :x-gap="10" :y-gap="8" class="mb-2">
            <NGridItem>
              <NFormItem label="着色方式" :show-feedback="false">
                <NSelect
                  v-model:value="style.raster.colorizer.mode"
                  :options="[...RASTER_COLORIZER_MODE_OPTIONS]"
                />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="快速应用色带" :show-feedback="false">
                <NSelect
                  :value="rasterRampPreset"
                  :options="[...COLOR_RAMP_OPTIONS]"
                  :render-label="renderRampLabel"
                  :menu-props="{ class: 'style-ramp-select-menu' }"
                  @update:value="(val) => applyRasterRampPreset(String(val))"
                />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="无数据默认颜色" :show-feedback="false">
                <NColorPicker
                  v-model:value="style.raster.colorizer.defaultColor"
                  :show-alpha="false"
                  :modes="['hex']"
                />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem
                :label="`默认颜色透明度 (${Math.round(style.raster.colorizer.defaultOpacity * 100)}%)`"
                :show-feedback="false"
              >
                <NSlider
                  v-model:value="style.raster.colorizer.defaultOpacity"
                  :min="0"
                  :max="1"
                  :step="0.05"
                />
              </NFormItem>
            </NGridItem>
          </NGrid>
          <div class="style-stop-head">
            <span>颜色</span>
            <span>数值</span>
            <span>透明度</span>
            <span>图例名称</span>
            <span />
          </div>
          <div class="style-scroll-list">
            <div
              v-for="(stop, idx) in style.raster.colorizer.stops"
              :key="`stop-${idx}`"
              class="style-stop-row"
            >
              <NColorPicker
                v-model:value="stop.color"
                :show-alpha="false"
                :modes="['hex']"
              />
              <NInputNumber
                v-model:value="stop.value"
                :show-button="false"
                placeholder="数值"
              />
              <NInputNumber
                v-model:value="stop.opacity"
                :min="0"
                :max="1"
                :step="0.1"
                :show-button="false"
              />
              <NInput v-model:value="stop.label" placeholder="名称" />
              <NButton
                quaternary
                size="small"
                type="error"
                aria-label="删除该断点"
                @click="removeRasterColorStop(idx)"
              >
                <template #icon><NIcon><TrashOutline /></NIcon></template>
              </NButton>
            </div>
          </div>
          <div class="mt-2 mb-1 flex items-center justify-between gap-2">
            <NButton
              size="small"
              secondary
              :disabled="style.raster.colorizer.stops.length >= 64"
              @click="addRasterColorStop"
            >
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加断点
            </NButton>
            <span class="style-inline-hint style-inline-hint--tight">数值须从小到大递增，2–64 项</span>
          </div>
        </div>
      </div>
    </template>

    <template v-else>
      <!-- 顶部单行工具栏：二级分段 + 样式模板 -->
      <div class="style-toolbar">
        <div class="style-subtabs" role="tablist" aria-label="矢量样式分区">
          <button
            type="button"
            role="tab"
            class="style-subtab"
            :class="{ 'is-active': activeStyleTab === 'symbol' }"
            :aria-selected="activeStyleTab === 'symbol' ? 'true' : 'false'"
            data-style-subtab="symbol"
            @click="activeStyleTab = 'symbol'"
          >
            符号样式
          </button>
          <button
            type="button"
            role="tab"
            class="style-subtab"
            :class="{ 'is-active': activeStyleTab === 'label' }"
            :aria-selected="activeStyleTab === 'label' ? 'true' : 'false'"
            data-style-subtab="label"
            @click="activeStyleTab = 'label'"
          >
            <span>文字标注</span>
            <span
              class="style-subtab-status"
              :class="{ 'is-enabled': style.label.enabled }"
            >
              {{ style.label.enabled ? '开' : '关' }}
            </span>
          </button>
        </div>

        <div class="flex items-center gap-1.5 shrink-0">
          <NPopover
            v-model:show="templatePopoverOpen"
            trigger="click"
            placement="bottom-end"
            :width="320"
            :show-arrow="false"
          >
            <template #trigger>
              <NButton size="small" secondary data-style-template-trigger>
                <template #icon><NIcon><ChevronDownOutline /></NIcon></template>
                {{ templates.length > 0 ? `模板 (${templates.length})` : `预设 (${STYLE_PRESETS.length})` }}
              </NButton>
            </template>
            <div class="style-popover-body">
              <div v-if="templates.length > 0" class="style-preset-list">
                <div v-for="tpl in templates" :key="tpl.id" class="style-template-row">
                  <button
                    type="button"
                    class="style-preset-btn"
                    :data-style-template="tpl.id"
                    :title="tpl.description || tpl.name"
                    @click="handleApplyTemplate(tpl)"
                  >
                    <span class="flex items-center gap-1.5">
                      <span class="style-preset-name">{{ tpl.name }}</span>
                      <NTag v-if="tpl.isBuiltin" size="tiny" :bordered="false" type="info">内置</NTag>
                    </span>
                    <span v-if="tpl.description" class="style-preset-desc">{{ tpl.description }}</span>
                  </button>
                  <NButton
                    v-if="!tpl.isBuiltin"
                    quaternary
                    size="tiny"
                    type="error"
                    :loading="deletingTemplateId === tpl.id"
                    aria-label="删除自定义模板"
                    @click="handleDeleteTemplate(tpl)"
                  >
                    <template #icon><NIcon><TrashOutline /></NIcon></template>
                  </NButton>
                </div>
              </div>
              <div v-else class="style-preset-list">
                <button
                  v-for="preset in STYLE_PRESETS"
                  :key="preset.id"
                  type="button"
                  class="style-preset-btn"
                  :data-style-preset="preset.id"
                  :title="preset.description"
                  @click="handleApplyPreset(preset)"
                >
                  <span class="style-preset-name">{{ preset.name }}</span>
                  <span class="style-preset-desc">{{ preset.description }}</span>
                </button>
              </div>
            </div>
          </NPopover>
          <NButton size="small" secondary title="存为模板" @click="openSaveTemplateModal">
            <template #icon><NIcon><BookmarkOutline /></NIcon></template>
            存为模板
          </NButton>
        </div>
      </div>

      <!-- 仅在单一符号模式下展示紧凑预览（分类/分级/规则直接查看下方列表与右侧实时地图） -->
      <LayerStylePreview
        v-if="activeStyleTab === 'symbol' && style.renderMode === 'single'"
        :config="style"
        :geometry-type="geometryType"
      />

      <!-- 符号样式分区 -->
      <div v-show="activeStyleTab === 'symbol'" class="style-tab-pane">
        <NFormItem label="渲染方式" :show-feedback="false" class="mb-2">
          <NRadioGroup
            v-model:value="style.renderMode"
            size="small"
            aria-label="渲染方式"
            data-style-render-mode
          >
            <NRadioButton
              v-for="option in STYLE_RENDER_MODE_OPTIONS"
              :key="option.value"
              :value="option.value"
            >
              {{ option.label }}
            </NRadioButton>
          </NRadioGroup>
        </NFormItem>

        <!-- 单一符号：点 / 线 / 面分段切换 -->
        <div v-if="style.renderMode === 'single'" class="style-render-section">
          <div class="style-geom-tabs" role="tablist" aria-label="几何符号类型">
            <button
              v-for="geom in GEOMETRY_TAB_OPTIONS"
              :key="geom.value"
              type="button"
              role="tab"
              class="style-geom-tab"
              :class="{ 'is-active': activeGeometry === geom.value }"
              :aria-selected="activeGeometry === geom.value ? 'true' : 'false'"
              :data-style-geom-tab="geom.value"
              @click="activeGeometry = geom.value"
            >
              {{ geom.label }}
              <span
                v-if="geometryType === geom.value"
                class="style-geom-dot"
                title="当前数据集几何类型"
              />
            </button>
          </div>

          <!-- 点符号 -->
          <div v-if="activeGeometry === 'point'" data-style-group="point">
            <NGrid :cols="2" :x-gap="10" :y-gap="8">
              <NGridItem>
                <NFormItem label="形状" :show-feedback="false">
                  <NSelect v-model:value="style.point.shape" :options="[...POINT_SHAPE_OPTIONS]" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="大小 (2–64)" :show-feedback="false">
                  <NInputNumber v-model:value="style.point.size" :min="2" :max="64" :step="1" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="填充颜色" :show-feedback="false">
                  <NColorPicker v-model:value="style.point.fillColor" :show-alpha="false" :modes="['hex']" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem :label="`填充透明度 (${Math.round(style.point.fillOpacity * 100)}%)`" :show-feedback="false">
                  <NSlider v-model:value="style.point.fillOpacity" :min="0" :max="1" :step="0.05" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="描边颜色" :show-feedback="false">
                  <NColorPicker v-model:value="style.point.strokeColor" :show-alpha="false" :modes="['hex']" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="描边宽度 (0–10)" :show-feedback="false">
                  <NInputNumber v-model:value="style.point.strokeWidth" :min="0" :max="10" :step="0.5" class="w-full" />
                </NFormItem>
              </NGridItem>
            </NGrid>

            <button
              type="button"
              class="style-details-toggle"
              :aria-expanded="detailsOpen.point ? 'true' : 'false'"
              @click="toggleDetails('point')"
            >
              <span>更多点符号细节</span>
              <span class="style-details-meta">描边透明 · 重叠 · 旋转</span>
              <NIcon class="ml-auto transition-transform" :class="{ 'rotate-180': detailsOpen.point }">
                <ChevronDownOutline />
              </NIcon>
            </button>
            <div v-show="detailsOpen.point" class="style-details-body">
              <NGrid :cols="2" :x-gap="10" :y-gap="8">
                <NGridItem>
                  <NFormItem :label="`描边透明度 (${Math.round(style.point.strokeOpacity * 100)}%)`" :show-feedback="false">
                    <NSlider v-model:value="style.point.strokeOpacity" :min="0" :max="1" :step="0.05" />
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="重叠显示" :show-feedback="false">
                    <div class="flex items-center gap-2">
                      <NSwitch v-model:value="style.point.allowOverlap" />
                      <span class="style-inline-hint style-inline-hint--tight">
                        {{ style.point.allowOverlap ? '允许压盖' : '尽量错开' }}
                      </span>
                    </div>
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="固定旋转角度 (-360–360)" :show-feedback="false">
                    <NInputNumber
                      v-model:value="style.point.rotation"
                      :min="-360"
                      :max="360"
                      :step="5"
                      class="w-full"
                    />
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="按字段旋转（可选）" :show-feedback="false">
                    <NSelect
                      filterable
                      tag
                      clearable
                      placeholder="选择角度字段"
                      :options="numericFieldOptions"
                      :value="style.point.rotationField || null"
                      @update:value="(value) => (style.point.rotationField = value ? String(value) : '')"
                    />
                  </NFormItem>
                </NGridItem>
              </NGrid>
            </div>
          </div>

          <!-- 线符号 -->
          <div v-else-if="activeGeometry === 'line'" data-style-group="line">
            <NGrid :cols="2" :x-gap="10" :y-gap="8">
              <NGridItem>
                <NFormItem label="线条颜色" :show-feedback="false">
                  <NColorPicker v-model:value="style.line.color" :show-alpha="false" :modes="['hex']" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="线宽 (0–20)" :show-feedback="false">
                  <NInputNumber v-model:value="style.line.width" :min="0" :max="20" :step="0.5" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem :label="`透明度 (${Math.round(style.line.opacity * 100)}%)`" :show-feedback="false">
                  <NSlider v-model:value="style.line.opacity" :min="0" :max="1" :step="0.05" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="线型" :show-feedback="false">
                  <NSelect v-model:value="style.line.dashStyle" :options="[...LINE_DASH_OPTIONS]" />
                </NFormItem>
              </NGridItem>
            </NGrid>

            <button
              type="button"
              class="style-details-toggle"
              :aria-expanded="detailsOpen.line ? 'true' : 'false'"
              @click="toggleDetails('line')"
            >
              <span>更多线符号细节</span>
              <span class="style-details-meta">端点 · 拐角 · 外轮廓</span>
              <NIcon class="ml-auto transition-transform" :class="{ 'rotate-180': detailsOpen.line }">
                <ChevronDownOutline />
              </NIcon>
            </button>
            <div v-show="detailsOpen.line" class="style-details-body">
              <NGrid :cols="2" :x-gap="10" :y-gap="8">
                <NGridItem>
                  <NFormItem label="线端样式" :show-feedback="false">
                    <NSelect v-model:value="style.line.lineCap" :options="[...LINE_CAP_OPTIONS]" />
                  </NFormItem>
                </NGridItem>
                <NGridItem>
                  <NFormItem label="拐角样式" :show-feedback="false">
                    <NSelect v-model:value="style.line.lineJoin" :options="[...LINE_JOIN_OPTIONS]" />
                  </NFormItem>
                </NGridItem>
                <NGridItem span="2">
                  <NFormItem label="道路双层外轮廓" :show-feedback="false">
                    <div class="flex items-center gap-2">
                      <NSwitch v-model:value="style.line.casingEnabled" />
                      <span class="style-inline-hint style-inline-hint--tight">
                        {{ style.line.casingEnabled ? '在线条外侧加一层描边，适合道路' : '关闭时只显示单层线条' }}
                      </span>
                    </div>
                  </NFormItem>
                </NGridItem>
                <template v-if="style.line.casingEnabled">
                  <NGridItem>
                    <NFormItem label="外轮廓颜色" :show-feedback="false">
                      <NColorPicker v-model:value="style.line.casingColor" :show-alpha="false" :modes="['hex']" />
                    </NFormItem>
                  </NGridItem>
                  <NGridItem>
                    <NFormItem label="外轮廓宽度 (0–10)" :show-feedback="false">
                      <NInputNumber v-model:value="style.line.casingWidth" :min="0" :max="10" :step="0.5" class="w-full" />
                    </NFormItem>
                  </NGridItem>
                </template>
              </NGrid>
            </div>
          </div>

          <!-- 面符号 -->
          <div v-else data-style-group="polygon">
            <NGrid :cols="2" :x-gap="10" :y-gap="8">
              <NGridItem>
                <NFormItem label="填充颜色" :show-feedback="false">
                  <NColorPicker v-model:value="style.polygon.fillColor" :show-alpha="false" :modes="['hex']" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem :label="`填充透明度 (${Math.round(style.polygon.fillOpacity * 100)}%)`" :show-feedback="false">
                  <NSlider v-model:value="style.polygon.fillOpacity" :min="0" :max="1" :step="0.05" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="边界颜色" :show-feedback="false">
                  <NColorPicker v-model:value="style.polygon.strokeColor" :show-alpha="false" :modes="['hex']" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="边界宽度 (0–20)" :show-feedback="false">
                  <NInputNumber v-model:value="style.polygon.strokeWidth" :min="0" :max="20" :step="0.5" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem :label="`边界透明度 (${Math.round(style.polygon.strokeOpacity * 100)}%)`" :show-feedback="false">
                  <NSlider v-model:value="style.polygon.strokeOpacity" :min="0" :max="1" :step="0.05" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="边界线型" :show-feedback="false">
                  <NSelect v-model:value="style.polygon.strokeDashStyle" :options="[...LINE_DASH_OPTIONS]" />
                </NFormItem>
              </NGridItem>
            </NGrid>

            <button
              type="button"
              class="style-details-toggle"
              :aria-expanded="detailsOpen.polygon ? 'true' : 'false'"
              @click="toggleDetails('polygon')"
            >
              <span>更多面符号细节</span>
              <span class="style-details-meta">填充图案 · 间距 · 线宽</span>
              <NIcon class="ml-auto transition-transform" :class="{ 'rotate-180': detailsOpen.polygon }">
                <ChevronDownOutline />
              </NIcon>
            </button>
            <div v-show="detailsOpen.polygon" class="style-details-body">
              <NGrid :cols="2" :x-gap="10" :y-gap="8">
                <NGridItem>
                  <NFormItem label="填充图案" :show-feedback="false">
                    <NSelect v-model:value="style.polygon.fillPattern" :options="[...FILL_PATTERN_OPTIONS]" />
                  </NFormItem>
                </NGridItem>
                <template v-if="style.polygon.fillPattern !== 'solid'">
                  <NGridItem>
                    <NFormItem label="图案颜色（留空跟随边界）" :show-feedback="false">
                      <NColorPicker
                        :show-alpha="false"
                        :modes="['hex']"
                        :value="style.polygon.patternColor || style.polygon.strokeColor"
                        @update:value="(color) => (style.polygon.patternColor = String(color))"
                      />
                    </NFormItem>
                  </NGridItem>
                  <NGridItem>
                    <NFormItem label="图案间距 (4–32)" :show-feedback="false">
                      <NInputNumber
                        v-model:value="style.polygon.patternSpacing"
                        :min="4"
                        :max="32"
                        :step="1"
                        class="w-full"
                      />
                    </NFormItem>
                  </NGridItem>
                  <NGridItem>
                    <NFormItem label="图案线宽 / 点径 (0.5–6)" :show-feedback="false">
                      <NInputNumber
                        v-model:value="style.polygon.patternStrokeWidth"
                        :min="0.5"
                        :max="6"
                        :step="0.5"
                        class="w-full"
                      />
                    </NFormItem>
                  </NGridItem>
                </template>
              </NGrid>
            </div>
          </div>
        </div>

        <!-- 分类渲染 -->
        <div v-else-if="style.renderMode === 'categorized'" class="style-render-section" data-style-categorized>
          <NFormItem label="分类字段" :show-feedback="false" class="mb-2">
            <div class="flex w-full flex-wrap items-start gap-2">
              <NSelect
                class="min-w-0 flex-1"
                filterable
                tag
                clearable
                placeholder="选择或输入分类字段"
                :options="fieldOptions"
                :value="style.categorized.field || null"
                @update:value="(value) => handleCategoryFieldChange(value ? String(value) : '')"
              />
              <NButton
                type="primary"
                secondary
                :loading="classifying"
                data-style-classify
                @click="handleClassify"
              >
                <template #icon><NIcon><SparklesOutline /></NIcon></template>
                生成图例
              </NButton>
            </div>
          </NFormItem>
          <NAlert v-if="classifyError" type="error" :bordered="false" class="mb-2 text-xs">
            {{ classifyError }}
          </NAlert>
          <div v-else-if="classifyHint" class="style-inline-hint mb-2">{{ classifyHint }}</div>

          <div class="mb-1.5 flex items-center justify-between gap-2">
            <span class="style-inline-hint style-inline-hint--tight">
              共 {{ style.categorized.items.length }} 项（最多 100 项）
            </span>
            <NButton size="tiny" secondary :disabled="style.categorized.items.length >= 100" @click="addCategoryItem">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加图例
            </NButton>
          </div>
          <div class="style-legend-head">
            <span>颜色</span>
            <span>字段取值</span>
            <span>图例名称</span>
            <span />
          </div>
          <div v-if="style.categorized.items.length === 0" class="style-empty-tip">
            选择字段后点击「生成图例」，会自动读取字段取值并生成配色。
          </div>
          <div v-else class="style-scroll-list">
            <div
              v-for="(item, index) in style.categorized.items"
              :key="`cat-${index}-${String(item.value)}`"
              class="style-legend-row"
            >
              <NColorPicker
                size="small"
                :show-alpha="false"
                :modes="['hex']"
                :value="colorOfSymbol(item.symbol)"
                @update:value="(color) => setSymbolColor(item, String(color))"
              />
              <NInput
                size="small"
                :value="String(item.value)"
                placeholder="字段取值"
                @update:value="(value) => (item.value = value)"
              />
              <NInput
                v-model:value="item.label"
                size="small"
                placeholder="图例名称"
                @focus="() => { if (!item.label) item.label = String(item.value) }"
              />
              <NButton
                quaternary
                size="tiny"
                type="error"
                aria-label="删除该图例"
                @click="removeCategoryItem(index)"
              >
                <template #icon><NIcon><TrashOutline /></NIcon></template>
              </NButton>
            </div>
          </div>
          <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
            <NButton size="small" secondary :disabled="style.categorized.items.length >= 100" @click="addCategoryItem">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加图例
            </NButton>
            <span class="style-inline-hint style-inline-hint--tight">最多 100 项</span>
          </div>

          <div class="style-other-box">
            <div class="flex items-center gap-2">
              <span class="style-other-title">未匹配到的要素</span>
              <NSwitch v-model:value="style.categorized.showOther" />
              <span class="style-inline-hint style-inline-hint--tight">
                {{ style.categorized.showOther ? '使用「其他」样式显示' : '保持默认符号' }}
              </span>
            </div>
            <div v-if="style.categorized.showOther" class="style-other-body">
              <NColorPicker
                :show-alpha="false"
                :modes="['hex']"
                :value="otherColor('categorized')"
                @update:value="(color) => setOtherColor('categorized', String(color))"
              />
              <NInput v-model:value="style.categorized.otherLabel" placeholder="其他" />
            </div>
          </div>
        </div>

        <!-- 规则渲染 -->
        <div v-else-if="style.renderMode === 'rule_based'" class="style-render-section" data-style-rule-based>
          <div class="mb-2 flex items-center justify-between gap-2">
            <span class="style-inline-hint style-inline-hint--tight">
              按从上到下顺序匹配，命中第一条启用规则生效；共 {{ style.ruleBased.rules.length }} 条
            </span>
            <NButton size="tiny" secondary :disabled="style.ruleBased.rules.length >= 64" @click="addRuleItem">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加规则
            </NButton>
          </div>
          <div v-if="style.ruleBased.rules.length === 0" class="style-empty-tip">
            还没有规则，点击下方「添加规则」开始配置。
          </div>
          <div v-else class="style-scroll-list">
            <div
              v-for="(rule, index) in style.ruleBased.rules"
              :key="`rule-${index}`"
              class="style-rule-card"
            >
              <div class="flex items-center gap-2">
                <NSwitch v-model:value="rule.enabled" size="small" />
                <NColorPicker
                  class="w-20"
                  :show-alpha="false"
                  :modes="['hex']"
                  :value="colorOfSymbol(rule.symbol)"
                  @update:value="(color) => setSymbolColor(rule, String(color))"
                />
                <NInput v-model:value="rule.name" size="small" placeholder="规则名称" class="min-w-0 flex-1" />
                <NButton
                  quaternary
                  size="small"
                  type="error"
                  aria-label="删除该规则"
                  @click="removeRuleItem(index)"
                >
                  <template #icon><NIcon><TrashOutline /></NIcon></template>
                </NButton>
              </div>
              <NGrid :cols="3" :x-gap="6" class="mt-2">
                <NGridItem>
                  <NSelect
                    size="small"
                    filterable
                    tag
                    clearable
                    placeholder="字段（可选）"
                    :options="fieldOptions"
                    :value="rule.filterField || null"
                    @update:value="(val) => (rule.filterField = val ? String(val) : '')"
                  />
                </NGridItem>
                <NGridItem>
                  <NSelect
                    size="small"
                    :value="rule.filterOperator"
                    :options="[...RULE_FILTER_OPERATOR_OPTIONS]"
                    @update:value="(val) => updateRuleOperator(rule, val as RuleFilterOperator)"
                  />
                </NGridItem>
                <NGridItem>
                  <NInput
                    size="small"
                    :value="ruleFilterValueText(rule)"
                    :placeholder="rule.filterOperator === 'in' ? '用逗号分隔多个值' : '匹配值'"
                    @update:value="(val) => updateRuleFilterValue(rule, val)"
                  />
                </NGridItem>
              </NGrid>
              <NGrid :cols="2" :x-gap="6" class="mt-1.5">
                <NGridItem>
                  <NInputNumber
                    size="small"
                    :value="rule.minZoom"
                    :min="0"
                    :max="22"
                    :show-button="false"
                    placeholder="最小显示层级"
                    class="w-full"
                    @update:value="(val) => (rule.minZoom = typeof val === 'number' ? val : null)"
                  />
                </NGridItem>
                <NGridItem>
                  <NInputNumber
                    size="small"
                    :value="rule.maxZoom"
                    :min="0"
                    :max="22"
                    :show-button="false"
                    placeholder="最大显示层级"
                    class="w-full"
                    @update:value="(val) => (rule.maxZoom = typeof val === 'number' ? val : null)"
                  />
                </NGridItem>
              </NGrid>
            </div>
          </div>

          <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
            <NButton size="small" secondary :disabled="style.ruleBased.rules.length >= 64" @click="addRuleItem">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加规则
            </NButton>
            <span class="style-inline-hint style-inline-hint--tight">最多 64 条规则</span>
          </div>

          <div class="style-other-box">
            <div class="flex items-center gap-2">
              <span class="style-other-title">未命中任何规则的要素</span>
              <NSwitch v-model:value="style.ruleBased.showOther" />
              <span class="style-inline-hint style-inline-hint--tight">
                {{ style.ruleBased.showOther ? '使用「其他」样式显示' : '保持默认或隐藏' }}
              </span>
            </div>
            <div v-if="style.ruleBased.showOther" class="style-other-body">
              <NColorPicker
                :show-alpha="false"
                :modes="['hex']"
                :value="otherColor('rule_based')"
                @update:value="(color) => setOtherColor('rule_based', String(color))"
              />
              <NInput v-model:value="style.ruleBased.otherLabel" placeholder="其他" />
            </div>
          </div>
        </div>

        <!-- 分级渲染 -->
        <div v-else class="style-render-section" data-style-graduated>
          <NFormItem label="数值字段" :show-feedback="false" class="mb-2">
            <div class="flex w-full flex-wrap items-start gap-2">
              <NSelect
                class="min-w-0 flex-1"
                filterable
                tag
                clearable
                :placeholder="hasNumericFields ? '选择或输入数值字段' : '当前数据集没有数值字段'"
                :options="numericFieldOptions"
                :value="style.graduated.field || null"
                @update:value="(value) => handleGraduatedFieldChange(value ? String(value) : '')"
              >
                <template #empty>当前数据集没有数值字段，请改用「分类渲染」</template>
              </NSelect>
              <NButton
                type="primary"
                secondary
                :loading="graduating"
                :disabled="hasFieldTypeInfo && !hasNumericFields"
                data-style-graduate
                @click="handleAutoGraduate"
              >
                <template #icon><NIcon><SparklesOutline /></NIcon></template>
                生成区间
              </NButton>
            </div>
          </NFormItem>
          <div v-if="hasFieldTypeInfo && !hasNumericFields" class="style-inline-hint mb-2">
            <template v-if="nonNumericFieldNames.length > 0">
              当前数据集只有文本或其他非数值字段（{{ nonNumericFieldNames.join('、') }}），无法分级；请改用「分类渲染」或选择包含数值字段的数据集。
            </template>
            <template v-else>
              当前数据集没有数值字段，无法分级；请改用「分类渲染」或选择包含数值字段的数据集。
            </template>
          </div>

          <NGrid :cols="2" :x-gap="10" :y-gap="8" class="mb-2">
            <NGridItem>
              <NFormItem label="分级数量 (2–20)" :show-feedback="false">
                <NInputNumber v-model:value="classCount" :min="2" :max="20" :step="1" class="w-full" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="分级算法" :show-feedback="false">
                <NSelect v-model:value="graduatedAlgorithm" :options="[...GRADUATED_METHOD_OPTIONS]" />
              </NFormItem>
            </NGridItem>
          </NGrid>

          <NFormItem label="色带" :show-feedback="false" class="mb-2">
            <NSelect
              class="w-full"
              :value="style.graduated.colorRamp"
              :options="[...COLOR_RAMP_OPTIONS]"
              :render-label="renderRampLabel"
              :menu-props="{ class: 'style-ramp-select-menu' }"
              placeholder="请选择色带"
              data-style-ramp-select
              @update:value="(value) => handleRampChange(String(value))"
            />
          </NFormItem>

          <NAlert v-if="graduateError" type="error" :bordered="false" class="mb-2 text-xs">
            {{ graduateError }}
          </NAlert>
          <div v-else-if="graduateHint" class="style-inline-hint mb-2">{{ graduateHint }}</div>

          <div
            v-if="style.graduated.breaks.length > 0"
            class="style-ramp-band"
            data-style-ramp-band
            aria-label="当前分级色带"
          >
            <span
              v-for="(item, index) in style.graduated.breaks"
              :key="`band-${index}`"
              class="style-ramp-band-seg"
              :style="{ background: colorOfSymbol(item.symbol) }"
              :title="item.label || `第 ${index + 1} 级`"
            />
          </div>

          <div class="mb-1.5 flex items-center justify-between gap-2">
            <span class="style-inline-hint style-inline-hint--tight">
              共 {{ style.graduated.breaks.length }} 个区间（最多 32 个）
            </span>
            <NButton size="tiny" secondary :disabled="style.graduated.breaks.length >= 32" @click="addGraduatedBreak">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加区间
            </NButton>
          </div>
          <div class="style-grad-head">
            <span>颜色</span>
            <span>最小值</span>
            <span>最大值</span>
            <span>区间名称</span>
            <span />
          </div>
          <div v-if="style.graduated.breaks.length === 0" class="style-empty-tip">
            选择数值字段后点击「生成区间」，会按所选算法和色带生成分级区间。
          </div>
          <div v-else class="style-scroll-list">
            <div
              v-for="(item, index) in style.graduated.breaks"
              :key="`grad-${index}`"
              class="style-grad-row"
            >
              <NColorPicker
                size="small"
                :show-alpha="false"
                :modes="['hex']"
                :value="colorOfSymbol(item.symbol)"
                @update:value="(color) => setSymbolColor(item, String(color))"
              />
              <NInputNumber
                size="small"
                :value="item.min"
                :show-button="false"
                placeholder="最小"
                @update:value="(value) => updateBreakRange(item, 'min', value)"
              />
              <NInputNumber
                size="small"
                :value="item.max"
                :show-button="false"
                placeholder="最大"
                @update:value="(value) => updateBreakRange(item, 'max', value)"
              />
              <NInput v-model:value="item.label" size="small" placeholder="区间名称" />
              <NButton
                quaternary
                size="tiny"
                type="error"
                aria-label="删除该区间"
                @click="removeGraduatedBreak(index)"
              >
                <template #icon><NIcon><TrashOutline /></NIcon></template>
              </NButton>
            </div>
          </div>
          <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
            <NButton size="small" secondary :disabled="style.graduated.breaks.length >= 32" @click="addGraduatedBreak">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加区间
            </NButton>
            <span class="style-inline-hint style-inline-hint--tight">区间可手动微调，最多 32 个</span>
          </div>

          <div class="style-other-box">
            <div class="flex items-center gap-2">
              <span class="style-other-title">未落入区间的要素</span>
              <NSwitch v-model:value="style.graduated.showOther" />
              <span class="style-inline-hint style-inline-hint--tight">
                {{ style.graduated.showOther ? '使用「其他」样式显示' : '保持默认符号' }}
              </span>
            </div>
            <div v-if="style.graduated.showOther" class="style-other-body">
              <NColorPicker
                :show-alpha="false"
                :modes="['hex']"
                :value="otherColor('graduated')"
                @update:value="(color) => setOtherColor('graduated', String(color))"
              />
              <NInput v-model:value="style.graduated.otherLabel" placeholder="其他" />
            </div>
          </div>
        </div>
      </div>

      <!-- 文字标注分区 -->
      <div
        v-show="activeStyleTab === 'label'"
        class="style-render-section"
        data-style-label-group
      >
        <div class="flex items-center justify-between gap-2 mb-2">
          <div class="flex items-center gap-2">
            <span class="style-other-title">启用文字标注</span>
            <NSwitch v-model:value="style.label.enabled" />
          </div>
          <span class="style-inline-hint style-inline-hint--tight">
            {{ style.label.enabled ? '保存后在地图上显示要素名称' : '关闭时不显示文字' }}
          </span>
        </div>

        <template v-if="style.label.enabled">
          <NGrid :cols="2" :x-gap="10" :y-gap="8">
            <NGridItem span="2">
              <NFormItem label="标注字段" :show-feedback="false">
                <NSelect
                  filterable
                  tag
                  clearable
                  placeholder="选择或输入标注字段"
                  :options="fieldOptions"
                  :value="style.label.field || null"
                  @update:value="(value) => (style.label.field = value ? String(value) : '')"
                />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="字号 (8–48)" :show-feedback="false">
                <NInputNumber v-model:value="style.label.size" :min="8" :max="48" :step="1" class="w-full" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="文字颜色" :show-feedback="false">
                <NColorPicker v-model:value="style.label.color" :show-alpha="false" :modes="['hex']" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem :label="`文字透明度 (${Math.round(style.label.opacity * 100)}%)`" :show-feedback="false">
                <NSlider v-model:value="style.label.opacity" :min="0" :max="1" :step="0.05" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="放置方式" :show-feedback="false">
                <NSelect v-model:value="style.label.placement" :options="[...LABEL_PLACEMENT_OPTIONS]" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="光晕颜色" :show-feedback="false">
                <NColorPicker v-model:value="style.label.haloColor" :show-alpha="false" :modes="['hex']" />
              </NFormItem>
            </NGridItem>
            <NGridItem>
              <NFormItem label="光晕宽度 (0–8)" :show-feedback="false">
                <NInputNumber v-model:value="style.label.haloRadius" :min="0" :max="8" :step="0.5" class="w-full" />
              </NFormItem>
            </NGridItem>
          </NGrid>

          <button
            type="button"
            class="style-details-toggle"
            :aria-expanded="detailsOpen.label ? 'true' : 'false'"
            @click="toggleDetails('label')"
          >
            <span>更多标注细节</span>
            <span class="style-details-meta">偏移 · 层级 · 换行 · 旋转</span>
            <NIcon class="ml-auto transition-transform" :class="{ 'rotate-180': detailsOpen.label }">
              <ChevronDownOutline />
            </NIcon>
          </button>
          <div v-show="detailsOpen.label" class="style-details-body">
            <NGrid :cols="2" :x-gap="10" :y-gap="8">
              <NGridItem>
                <NFormItem label="水平偏移 (-50–50)" :show-feedback="false">
                  <NInputNumber v-model:value="style.label.offsetX" :min="-50" :max="50" :step="1" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="垂直偏移 (-50–50)" :show-feedback="false">
                  <NInputNumber v-model:value="style.label.offsetY" :min="-50" :max="50" :step="1" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="防重叠间距 (0–200)" :show-feedback="false">
                  <NInputNumber v-model:value="style.label.minDistance" :min="0" :max="200" :step="1" class="w-full" />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="允许文字压盖" :show-feedback="false">
                  <div class="flex items-center gap-2">
                    <NSwitch v-model:value="style.label.allowOverlap" />
                    <span class="style-inline-hint style-inline-hint--tight">
                      {{ style.label.allowOverlap ? '允许重叠' : '自动错开' }}
                    </span>
                  </div>
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="最小显示层级 (0–22)" :show-feedback="false">
                  <NInputNumber
                    :value="style.label.minZoom"
                    :min="0"
                    :max="22"
                    :show-button="false"
                    placeholder="不限"
                    class="w-full"
                    @update:value="(value) => (style.label.minZoom = typeof value === 'number' ? value : null)"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="最大显示层级 (0–22)" :show-feedback="false">
                  <NInputNumber
                    :value="style.label.maxZoom"
                    :min="0"
                    :max="22"
                    :show-button="false"
                    placeholder="不限"
                    class="w-full"
                    @update:value="(value) => (style.label.maxZoom = typeof value === 'number' ? value : null)"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem span="2">
                <NFormItem label="标注拼接模板（可选，如 {name} ({code})）" :show-feedback="false">
                  <NInput
                    v-model:value="style.label.template"
                    maxlength="120"
                    placeholder="留空则直接显示上方标注字段的值"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="自动换行宽度 (0–400)" :show-feedback="false">
                  <NInputNumber
                    v-model:value="style.label.wrapWidth"
                    :min="0"
                    :max="400"
                    :step="10"
                    class="w-full"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="字符间距 (0–20)" :show-feedback="false">
                  <NInputNumber
                    v-model:value="style.label.characterSpacing"
                    :min="0"
                    :max="20"
                    :step="0.5"
                    class="w-full"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="沿线重复间距 (0–1000)" :show-feedback="false">
                  <NInputNumber
                    v-model:value="style.label.repeatDistance"
                    :min="0"
                    :max="1000"
                    :step="50"
                    class="w-full"
                  />
                </NFormItem>
              </NGridItem>
              <NGridItem>
                <NFormItem label="标注旋转角度 (-360–360)" :show-feedback="false">
                  <NInputNumber
                    v-model:value="style.label.rotation"
                    :min="-360"
                    :max="360"
                    :step="5"
                    class="w-full"
                  />
                </NFormItem>
              </NGridItem>
            </NGrid>
            <div class="style-inline-hint mt-2">
              缩放层级留空表示不限制；自动换行与沿线重复填 0 表示不启用。
            </div>
          </div>
        </template>
      </div>
    </template>

    <NModal
      v-model:show="saveTemplateOpen"
      preset="card"
      title="存为样式模板"
      style="width: min(440px, 92vw)"
      :mask-closable="!saveTemplateLoading"
    >
      <NAlert v-if="saveTemplateError" type="error" :bordered="false" class="mb-3 text-xs">
        {{ saveTemplateError }}
      </NAlert>
      <NFormItem label="模板名称">
        <NInput
          v-model:value="saveTemplateName"
          maxlength="120"
          placeholder="例如：省道橙色双线"
        />
      </NFormItem>
      <NFormItem label="用途说明（可选）">
        <NInput
          v-model:value="saveTemplateDesc"
          type="textarea"
          :rows="2"
          maxlength="500"
          placeholder="简单描述适合哪类地图场景"
        />
      </NFormItem>
      <template #footer>
        <div class="flex justify-end gap-2">
          <NButton :disabled="saveTemplateLoading" @click="saveTemplateOpen = false">取消</NButton>
          <NButton type="primary" :loading="saveTemplateLoading" @click="submitSaveTemplate">
            保存模板
          </NButton>
        </div>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
.layer-style-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.style-section-cap {
  margin-bottom: 6px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--gis-text-secondary);
}

.style-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.style-template-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.style-popover-body {
  max-height: 280px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: var(--gis-border-strong) transparent;
}

.style-subtabs {
  display: inline-grid;
  grid-template-columns: repeat(2, auto);
  gap: 3px;
  padding: 2px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
}

.style-subtab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--gis-text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 150ms ease, background 150ms ease, color 150ms ease;
}

.style-subtab:hover {
  color: var(--gis-text);
  background: var(--gis-accent-soft);
}

.style-subtab:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.style-subtab.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.style-subtab-status {
  font-size: 10px;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--gis-text-muted);
  background: rgba(148, 163, 184, 0.14);
}

.style-subtab-status.is-enabled {
  color: var(--gis-health-ok-text, #10b981);
  background: var(--gis-health-ok-bg, rgba(16, 185, 129, 0.14));
}

.style-tab-pane {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.style-geom-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 10px;
  padding: 3px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
}

.style-geom-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--gis-text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 150ms ease, background 150ms ease, color 150ms ease;
}

.style-geom-tab:hover {
  color: var(--gis-text);
  background: var(--gis-accent-soft);
}

.style-geom-tab:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.style-geom-tab.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-weight: 600;
}

.style-geom-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--gis-accent);
}

.style-details-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  margin-top: 10px;
  padding: 7px 10px;
  border: 1px dashed var(--gis-border);
  border-radius: 8px;
  background: transparent;
  color: var(--gis-text);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
  transition: border-color 150ms ease, background 150ms ease;
}

.style-details-toggle:hover {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
}

.style-details-toggle:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.style-details-meta {
  font-size: 10.5px;
  font-weight: 400;
  color: var(--gis-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.style-details-body {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--gis-border);
}

.style-scroll-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.style-preset-list {
  display: grid;
  gap: 6px;
}

.style-preset-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--gis-border);
  border-radius: 7px;
  background: transparent;
  color: var(--gis-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 150ms ease, background 150ms ease;
}

.style-preset-btn:hover {
  border-color: var(--gis-accent);
  background: var(--gis-accent-soft);
}

.style-preset-btn:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.style-preset-name {
  font-size: 12px;
  font-weight: 600;
}

.style-preset-desc {
  font-size: 10.5px;
  line-height: 1.35;
  color: var(--gis-text-secondary);
}

.style-groups {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.style-group {
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.16);
  overflow: hidden;
}

.style-group-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  background: transparent;
  color: var(--gis-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.style-group-toggle:hover {
  background: var(--gis-accent-soft);
}

.style-group-title {
  font-size: 12.5px;
  font-weight: 600;
  flex: none;
}

.style-group-desc {
  font-size: 10.5px;
  color: var(--gis-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.style-group-body {
  padding: 8px 10px 4px;
  border-top: 1px solid var(--gis-border);
}

.style-render-section {
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  padding: 10px;
  background: rgba(15, 23, 42, 0.16);
}

.style-inline-hint {
  font-size: 11px;
  line-height: 1.5;
  color: var(--gis-text-secondary);
}

.style-inline-hint--tight {
  line-height: 1.35;
}

.style-empty-tip {
  padding: 10px;
  border: 1px dashed var(--gis-border);
  border-radius: 8px;
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  text-align: center;
}

.style-legend-head,
.style-legend-row {
  display: grid;
  grid-template-columns: 74px minmax(0, 1fr) minmax(0, 1fr) 26px;
  gap: 5px;
  align-items: center;
}

.style-grad-head,
.style-grad-row {
  display: grid;
  grid-template-columns: 74px minmax(0, 0.8fr) minmax(0, 0.8fr) minmax(0, 1fr) 26px;
  gap: 5px;
  align-items: center;
}

.style-legend-head,
.style-grad-head {
  margin-bottom: 4px;
  font-size: 10.5px;
  color: var(--gis-text-secondary);
}

.style-legend-row,
.style-grad-row {
  margin-bottom: 0;
}

.style-ramp-band {
  display: flex;
  height: 12px;
  margin-bottom: 10px;
  border-radius: 6px;
  overflow: hidden;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.18);
}

.style-ramp-band-seg {
  flex: 1;
  min-width: 0;
}

.style-other-box {
  margin-top: 10px;
  padding: 8px 10px;
  border: 1px dashed var(--gis-border);
  border-radius: 8px;
}

.style-other-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--gis-text);
}

.style-other-body {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 6px;
  margin-top: 8px;
}

.style-template-row {
  display: flex;
  align-items: center;
  gap: 4px;
}

.style-template-row .style-preset-btn {
  min-width: 0;
  flex: 1;
}

.style-stop-head,
.style-stop-row {
  display: grid;
  grid-template-columns: 76px minmax(0, 0.8fr) 62px minmax(0, 1fr) 28px;
  gap: 6px;
  align-items: center;
}

.style-stop-head {
  margin-bottom: 4px;
  font-size: 10.5px;
  color: var(--gis-text-secondary);
}

.style-stop-row {
  margin-bottom: 6px;
}

.style-rule-card {
  margin-bottom: 8px;
  padding: 8px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
}
</style>
