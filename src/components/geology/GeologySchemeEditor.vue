<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  NAlert,
  NAutoComplete,
  NButton,
  NColorPicker,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NSwitch,
} from 'naive-ui'
import {
  AddOutline,
  ArrowDownOutline,
  ArrowUpOutline,
  LayersOutline,
  SaveOutline,
  TrashOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { createGeologyScheme, updateGeologyScheme } from '@/api/geology'
import type {
  GeologyFillMode,
  GeologyRule,
  GeologyScheme,
  GeologySchemePayload,
  GeologyTexture,
} from '@/types/geology'
import { makeGeologyTextureMap, normalizeHexColor } from '@/utils/geology'
import {
  buildLithologyChoices,
  DEFAULT_RULE_COLOR,
  DEFAULT_RULE_OPACITY,
  DEFAULT_RULE_ROUGHNESS,
  DEFAULT_RULE_UV_SCALE,
  draftRuleToPreviewRule,
  FILL_MODES,
  FILL_MODE_OPTIONS,
  fillModeLabel,
  getErrorMessage,
  inputAttrs,
  isValidHexColor,
  MAX_SCHEME_DESCRIPTION_LENGTH,
  MAX_SCHEME_NAME_LENGTH,
  parseKeywords,
  recommendedTextureType,
  ruleMatchSummary,
  safeRuleColor,
  textureHasVisual,
  textureTypeLabel,
  type RuleDraft,
  type RuleErrors,
} from './geologyStyleUi'
import GeologyRuleSwatch from './GeologyRuleSwatch.vue'
import GeologySchemePreview from './GeologySchemePreview.vue'

const props = withDefaults(
  defineProps<{
    show: boolean
    /** null 表示新建；非 null 表示编辑（内置方案不会传入）。 */
    scheme?: GeologyScheme | null
    textures?: GeologyTexture[]
  }>(),
  {
    scheme: null,
    textures: () => [],
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'saved', scheme: GeologyScheme): void
}>()

const COLOR_SWATCHES = [
  '#C8A97E',
  '#B88652',
  '#C99E67',
  '#D6B97A',
  '#E6CA7A',
  '#DFB958',
  '#A89B8C',
  '#DEC26A',
  '#5C5346',
  '#8A7E72',
  '#6D7782',
  '#C68D55',
  '#A3734E',
  '#7BA2BE',
  '#8BA9B5',
  '#C27B74',
  '#4A5568',
  '#9E82A1',
  '#2D3748',
]

const isEdit = computed(() => props.scheme !== null)
const editorMode = computed(() => (isEdit.value ? 'edit' : 'create'))

const name = ref('')
const description = ref('')
const isDefault = ref(false)
const rules = ref<RuleDraft[]>([])
const errors = ref<{ name?: string; description?: string }>({})
const ruleErrors = ref<Record<number, RuleErrors>>({})
const apiError = ref('')
const validationSummary = ref('')
const submitAttempted = ref(false)
const saving = ref(false)
const scrollRef = ref<HTMLElement | null>(null)

let uidSeed = 1
let session = 0

const modalShow = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

const texturesById = computed(() => makeGeologyTextureMap(props.textures))

const lithologyAutoOptions = computed(() =>
  buildLithologyChoices([
    ...props.textures.map((texture) => texture.lithologyCode),
    ...rules.value.map((rule) => rule.lithologyCode),
  ]).map((item) => ({ label: item.label, value: item.value })),
)

/* -------------------------------------------------------------------------- */
/* 初始化 / 草稿                                                                */
/* -------------------------------------------------------------------------- */

function createBlankRule(): RuleDraft {
  return {
    uid: uidSeed++,
    stratumCode: '',
    lithologyCode: '',
    keywordsText: '',
    fillMode: 'solid',
    color: DEFAULT_RULE_COLOR,
    textureId: null,
    uvScale: DEFAULT_RULE_UV_SCALE,
    opacity: DEFAULT_RULE_OPACITY,
    roughness: DEFAULT_RULE_ROUGHNESS,
  }
}

function ruleToDraft(rule: GeologyRule): RuleDraft {
  return {
    uid: uidSeed++,
    stratumCode: rule.stratumCode ?? '',
    lithologyCode: rule.lithologyCode ?? '',
    keywordsText: rule.matchKeywords.join(', '),
    fillMode: FILL_MODES.includes(rule.fillMode) ? rule.fillMode : 'solid',
    color: rule.color || DEFAULT_RULE_COLOR,
    textureId: rule.textureId ?? null,
    uvScale: Number.isFinite(rule.uvScale) ? rule.uvScale : DEFAULT_RULE_UV_SCALE,
    opacity: Number.isFinite(rule.opacity) ? rule.opacity : DEFAULT_RULE_OPACITY,
    roughness: Number.isFinite(rule.roughness) ? rule.roughness : DEFAULT_RULE_ROUGHNESS,
  }
}

function initForm() {
  session += 1
  const scheme = props.scheme
  name.value = scheme?.name ?? ''
  description.value = scheme?.description ?? ''
  isDefault.value = scheme?.isDefault ?? false
  rules.value = scheme ? scheme.rules.map(ruleToDraft) : []
  errors.value = {}
  ruleErrors.value = {}
  apiError.value = ''
  validationSummary.value = ''
  submitAttempted.value = false
  saving.value = false
}

watch(
  () => [props.show, props.scheme] as const,
  ([show]) => {
    if (show) initForm()
  },
)

/* -------------------------------------------------------------------------- */
/* 校验                                                                        */
/* -------------------------------------------------------------------------- */

interface ValidationResult {
  errors: { name?: string; description?: string }
  ruleErrors: Record<number, RuleErrors>
  count: number
}

function validateAll(): ValidationResult {
  const nextErrors: { name?: string; description?: string } = {}
  const trimmedName = name.value.trim()
  if (!trimmedName) {
    nextErrors.name = '请输入方案名称'
  } else if (trimmedName.length > MAX_SCHEME_NAME_LENGTH) {
    nextErrors.name = `方案名称长度不能超过 ${MAX_SCHEME_NAME_LENGTH} 个字符（当前 ${trimmedName.length}）`
  }
  if (description.value.trim().length > MAX_SCHEME_DESCRIPTION_LENGTH) {
    nextErrors.description = `方案说明长度不能超过 ${MAX_SCHEME_DESCRIPTION_LENGTH} 个字符（当前 ${description.value.trim().length}）`
  }

  const nextRuleErrors: Record<number, RuleErrors> = {}
  let count = 0
  if (nextErrors.name) count += 1
  if (nextErrors.description) count += 1

  for (const rule of rules.value) {
    const map: RuleErrors = {}
    const stratumCode = rule.stratumCode.trim()
    const lithologyCode = rule.lithologyCode.trim()
    const keywords = parseKeywords(rule.keywordsText)
    if (!stratumCode && !lithologyCode && keywords.length === 0) {
      map.match = '至少填写地层编码、岩性编码或匹配关键词之一'
    }
    if (!FILL_MODES.includes(rule.fillMode)) {
      map.fillMode = '填充模式无效，请选择纯色 / 成品贴图 / 底色+花纹'
    }
    if (!isValidHexColor(rule.color)) {
      map.color = '颜色必填，须为 #RGB 或 #RRGGBB 格式的十六进制色值（如 #C8A97E）'
    }
    if (
      rule.textureId !== null &&
      (typeof rule.textureId !== 'number' || !Number.isFinite(rule.textureId) || rule.textureId <= 0)
    ) {
      map.textureId = '贴图 ID 无效，请重新选择贴图或清空'
    }
    if (rule.uvScale === null || !Number.isFinite(rule.uvScale) || rule.uvScale <= 0) {
      map.uvScale = 'UV 缩放须为大于 0 的数值'
    }
    if (
      rule.opacity === null ||
      !Number.isFinite(rule.opacity) ||
      rule.opacity < 0 ||
      rule.opacity > 1
    ) {
      map.opacity = '不透明度须在 0–1 范围内'
    }
    if (
      rule.roughness === null ||
      !Number.isFinite(rule.roughness) ||
      rule.roughness < 0 ||
      rule.roughness > 1
    ) {
      map.roughness = '粗糙度须在 0–1 范围内'
    }
    const fieldCount = Object.keys(map).length
    if (fieldCount > 0) {
      nextRuleErrors[rule.uid] = map
      count += fieldCount
    }
  }
  return { errors: nextErrors, ruleErrors: nextRuleErrors, count }
}

function applyValidation(result: ValidationResult) {
  errors.value = result.errors
  ruleErrors.value = result.ruleErrors
  validationSummary.value = result.count > 0 ? `请修正 ${result.count} 项校验问题后再保存。` : ''
}

/** 首次提交后实时校验：用户修正字段时错误提示即时消失。 */
watch(
  [name, description, rules],
  () => {
    if (!submitAttempted.value || saving.value) return
    applyValidation(validateAll())
  },
  { deep: true },
)

function scrollToFirstError() {
  const root = scrollRef.value
  if (!root) return
  const target = root.querySelector<HTMLElement>('[data-rule-error], [data-scheme-field-error]')
  target?.scrollIntoView({ block: 'center' })
}

/* -------------------------------------------------------------------------- */
/* 规则操作                                                                     */
/* -------------------------------------------------------------------------- */

function addRule() {
  rules.value.push(createBlankRule())
  void nextTick(() => {
    const rows = scrollRef.value?.querySelectorAll<HTMLElement>('[data-rule-row]')
    rows?.[rows.length - 1]?.scrollIntoView({ block: 'nearest' })
  })
}

function removeRule(rule: RuleDraft) {
  const index = rules.value.findIndex((item) => item.uid === rule.uid)
  if (index < 0) return
  rules.value.splice(index, 1)
}

function moveRule(index: number, delta: -1 | 1) {
  const target = index + delta
  if (target < 0 || target >= rules.value.length) return
  const next = [...rules.value]
  const [moved] = next.splice(index, 1)
  if (!moved) return
  next.splice(target, 0, moved)
  rules.value = next
}

function handleFillModeSelect(rule: RuleDraft, value: unknown) {
  if (value === 'solid' || value === 'texture' || value === 'tinted_texture') {
    rule.fillMode = value
  }
}

function handleTextureSelect(rule: RuleDraft, value: unknown) {
  rule.textureId = typeof value === 'number' && Number.isFinite(value) ? value : null
}

function handleLithologyInput(rule: RuleDraft, value: unknown) {
  rule.lithologyCode = typeof value === 'string' ? value : ''
}

function handleKeywordsInput(rule: RuleDraft, value: unknown) {
  rule.keywordsText = typeof value === 'string' ? value : ''
}

function handleNumberInput(
  rule: RuleDraft,
  key: 'uvScale' | 'opacity' | 'roughness',
  value: unknown,
) {
  rule[key] = typeof value === 'number' && Number.isFinite(value) ? value : null
}

function handleColorInput(rule: RuleDraft, value: unknown) {
  rule.color = typeof value === 'string' ? value : ''
}

function handlePickerColor(rule: RuleDraft, value: unknown) {
  if (typeof value !== 'string') return
  const trimmed = value.trim()
  if (!trimmed) return
  if (isValidHexColor(trimmed)) {
    rule.color = normalizeHexColor(trimmed, DEFAULT_RULE_COLOR)
    return
  }
  // NColorPicker 在部分浏览器可能回传 8 位 hex（含 alpha），这里去掉 alpha 保留 RGB。
  const withAlpha = /^#([0-9a-fA-F]{6})[0-9a-fA-F]{2}$/.exec(trimmed)
  if (withAlpha?.[1]) {
    rule.color = `#${withAlpha[1]}`.toUpperCase()
  }
}

function handleColorBlur(rule: RuleDraft) {
  if (isValidHexColor(rule.color)) {
    rule.color = normalizeHexColor(rule.color, DEFAULT_RULE_COLOR)
  }
}

function pickerColor(rule: RuleDraft): string {
  return isValidHexColor(rule.color) ? normalizeHexColor(rule.color) : safeRuleColor(rule.color)
}

function textureFor(rule: RuleDraft): GeologyTexture | null {
  if (rule.textureId === null) return null
  return texturesById.value.get(rule.textureId) ?? null
}

function draftPreview(rule: RuleDraft) {
  return draftRuleToPreviewRule(rule)
}

function draftTitle(rule: RuleDraft): string {
  const preview = draftRuleToPreviewRule(rule)
  if (!preview.stratumCode && !preview.lithologyCode && preview.matchKeywords.length === 0) {
    return '未设置匹配条件'
  }
  return ruleMatchSummary(preview)
}

function draftSubtitle(rule: RuleDraft): string {
  const parts = [fillModeLabel(rule.fillMode), safeRuleColor(rule.color)]
  if (rule.fillMode !== 'solid') {
    const texture = textureFor(rule)
    if (texture) parts.push(`贴图 ${texture.name}`)
    else if (rule.textureId !== null) parts.push(`贴图 #${rule.textureId} 不可用`)
    else parts.push('未配置贴图 · 回退纯色')
  }
  return parts.join(' · ')
}

function textureOptionsFor(fillMode: GeologyFillMode, currentId: number | null) {
  const recommended = recommendedTextureType(fillMode)
  const sorted = [...props.textures].sort((a, b) => {
    if (recommended) {
      const aScore = a.textureType === recommended ? 0 : 1
      const bScore = b.textureType === recommended ? 0 : 1
      if (aScore !== bScore) return aScore - bScore
    }
    return a.id - b.id
  })
  const options: Array<{ label: string; value: number }> = sorted.map((texture) => ({
    label: `${recommended && texture.textureType === recommended ? '推荐 · ' : ''}${texture.name} · ${texture.code}`,
    value: texture.id,
  }))
  if (
    currentId !== null &&
    !props.textures.some((texture) => texture.id === currentId) &&
    !options.some((option) => option.value === currentId)
  ) {
    options.push({
      label: `#${currentId} · 贴图不存在或不可访问（请重新选择）`,
      value: currentId,
    })
  }
  return options
}

function texturePlaceholder(rule: RuleDraft): string {
  if (rule.fillMode === 'solid') return '纯色模式无需贴图'
  const recommended = recommendedTextureType(rule.fillMode)
  return recommended ? `推荐${textureTypeLabel(recommended)}` : ''
}

interface TextureHint {
  text: string
  tone: 'info' | 'warn' | 'error'
}

function textureHint(rule: RuleDraft): TextureHint {
  if (rule.fillMode === 'solid') {
    return rule.textureId !== null
      ? { text: '纯色模式下不使用贴图；切回贴图模式可继续使用当前选择。', tone: 'info' }
      : { text: '', tone: 'info' }
  }
  if (rule.textureId === null) {
    return {
      text: '未选择贴图：保存后渲染会自动回退为规则底色，不会报错。',
      tone: 'warn',
    }
  }
  const texture = texturesById.value.get(rule.textureId)
  if (!texture) {
    return {
      text: `贴图 #${rule.textureId} 不存在或不可访问，保存可能失败；请重新选择。`,
      tone: 'error',
    }
  }
  if (!textureHasVisual(texture)) {
    return {
      text: '所选贴图无可用文件 / SVG 花纹，渲染时会回退为规则底色。',
      tone: 'warn',
    }
  }
  const recommended = recommendedTextureType(rule.fillMode)
  if (recommended && texture.textureType !== recommended) {
    return {
      text: `当前为${textureTypeLabel(texture.textureType)}，与「${fillModeLabel(rule.fillMode)}」推荐的${textureTypeLabel(recommended)}不一致；仍可使用，请确认效果。`,
      tone: 'warn',
    }
  }
  return { text: '', tone: 'info' }
}

/* -------------------------------------------------------------------------- */
/* 提交                                                                        */
/* -------------------------------------------------------------------------- */

function buildPayload(): GeologySchemePayload {
  const payloadRules: GeologyRule[] = rules.value.map((rule) => ({
    stratumCode: rule.stratumCode.trim() || null,
    lithologyCode: rule.lithologyCode.trim() || null,
    matchKeywords: parseKeywords(rule.keywordsText),
    fillMode: rule.fillMode,
    color: normalizeHexColor(rule.color.trim(), DEFAULT_RULE_COLOR),
    textureId: rule.fillMode === 'solid' ? null : (rule.textureId ?? null),
    uvScale: rule.uvScale ?? DEFAULT_RULE_UV_SCALE,
    opacity: rule.opacity ?? DEFAULT_RULE_OPACITY,
    roughness: rule.roughness ?? DEFAULT_RULE_ROUGHNESS,
  }))
  return {
    name: name.value.trim(),
    description: description.value.trim(),
    isDefault: isDefault.value,
    rules: payloadRules,
  }
}

async function handleSubmit() {
  if (saving.value) return
  const current = session
  submitAttempted.value = true
  apiError.value = ''
  const result = validateAll()
  applyValidation(result)
  if (result.count > 0) {
    await nextTick()
    scrollToFirstError()
    return
  }

  saving.value = true
  try {
    const payload = buildPayload()
    const saved = props.scheme
      ? await updateGeologyScheme(props.scheme.id, payload)
      : await createGeologyScheme(payload)
    if (current !== session) return
    emit('saved', saved)
  } catch (error) {
    if (current !== session) return
    apiError.value = getErrorMessage(error, '保存配色方案失败，请稍后重试')
  } finally {
    if (current === session) saving.value = false
  }
}

function close() {
  if (saving.value) return
  modalShow.value = false
}

const modeLabel = computed(() => (isEdit.value ? 'EDIT' : 'NEW'))
</script>

<template>
  <NModal
    v-model:show="modalShow"
    preset="card"
    class="geo-editor-modal"
    :style="{ width: 'min(980px, 95vw)', maxWidth: '95vw' }"
    :bordered="false"
    :mask-closable="false"
    :closable="!saving"
    :close-on-esc="!saving"
    :auto-focus="false"
  >
    <template #header>
      <div class="editor-head">
        <div class="editor-head__eyebrow">
          <NIcon size="14"><LayersOutline /></NIcon>
          <span>SCHEME EDITOR</span>
          <span class="editor-head__sep">/</span>
          <span>{{ modeLabel }}</span>
          <span v-if="isEdit && scheme" class="editor-head__id">#{{ scheme.id }}</span>
        </div>
        <div class="editor-head__title">{{ isEdit ? '编辑配色方案' : '新建配色方案' }}</div>
        <div class="editor-head__sub">
          {{
            isEdit
              ? '调整名称、说明、默认状态与匹配规则；保存后立即生效，并保留当前所在页签。'
              : '填写名称并添加匹配规则；至少填写一种匹配条件，颜色必填。创建后可随时编辑或复制派生。'
          }}
        </div>
      </div>
    </template>

    <div
      class="scheme-editor"
      data-scheme-editor
      :data-scheme-editor-mode="editorMode"
      :data-scheme-editor-id="scheme?.id ?? ''"
      :data-rule-count="rules.length"
    >
      <div v-if="apiError || validationSummary" class="editor-alerts">
        <NAlert
          v-if="apiError"
          type="error"
          :bordered="false"
          data-scheme-editor-error
          role="alert"
        >
          <template #icon><NIcon><WarningOutline /></NIcon></template>
          <span class="break-words">保存失败：{{ apiError }}</span>
        </NAlert>
        <NAlert
          v-if="validationSummary"
          type="warning"
          :bordered="false"
          data-scheme-validation-error
          data-validation-error
          role="alert"
        >
          <template #icon><NIcon><WarningOutline /></NIcon></template>
          <span>{{ validationSummary }}</span>
        </NAlert>
      </div>

      <div ref="scrollRef" class="editor-scroll">
        <!-- 基础信息 -->
        <section class="editor-section">
          <div class="editor-section__head">
            <div class="editor-section__title">基础信息</div>
            <div class="editor-section__hint">
              名称必填（不超过 128 字符），说明不超过 1000 字符；默认方案将作为新建地质图层的首选配色。
            </div>
          </div>

          <div class="editor-form-grid">
            <div class="field-block">
              <div class="field-head">
                <label class="field-label" for="geo-scheme-name">
                  方案名称 <span class="req">*</span>
                </label>
                <span
                  class="field-count"
                  :class="{ 'is-over': name.trim().length > MAX_SCHEME_NAME_LENGTH }"
                >
                  {{ name.trim().length }}/{{ MAX_SCHEME_NAME_LENGTH }}
                </span>
              </div>
              <NInput
                id="geo-scheme-name"
                v-model:value="name"
                placeholder="例如：场地工程地质配色方案"
                clearable
                :disabled="saving"
                :status="errors.name ? 'error' : undefined"
                :input-props="inputAttrs({
                  'aria-label': '方案名称',
                  'data-scheme-field': 'name',
                  autocomplete: 'off',
                })"
              />
              <div
                v-if="errors.name"
                class="field-error"
                data-scheme-field-error="name"
                data-field-error="name"
              >
                {{ errors.name }}
              </div>
              <div v-else class="field-hint">用于方案列表、图层绑定与默认方案展示。</div>
            </div>

            <div class="field-block">
              <div class="field-head">
                <span class="field-label">设为默认方案</span>
              </div>
              <div class="default-switch-row">
                <NSwitch
                  v-model:value="isDefault"
                  :disabled="saving"
                  data-scheme-field="isDefault"
                  aria-label="设为默认方案"
                />
                <span class="default-switch-row__text">
                  {{ isDefault ? '保存后成为租户默认配色方案' : '不设为默认，仅保存为普通配色方案' }}
                </span>
              </div>
              <div class="field-hint">
                同一租户仅保留一个默认方案；开启后，其他方案的默认标记会被自动取消。
              </div>
            </div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <label class="field-label" for="geo-scheme-desc">方案说明</label>
              <span
                class="field-count"
                :class="{ 'is-over': description.trim().length > MAX_SCHEME_DESCRIPTION_LENGTH }"
              >
                {{ description.trim().length }}/{{ MAX_SCHEME_DESCRIPTION_LENGTH }}
              </span>
            </div>
            <NInput
              id="geo-scheme-desc"
              v-model:value="description"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 4 }"
              placeholder="说明方案适用场景、配色依据或岩性覆盖范围（可选）"
              :disabled="saving"
              :status="errors.description ? 'error' : undefined"
              :input-props="inputAttrs({
                'aria-label': '方案说明',
                'data-scheme-field': 'description',
              })"
            />
            <div
              v-if="errors.description"
              class="field-error"
              data-scheme-field-error="description"
              data-field-error="description"
            >
              {{ errors.description }}
            </div>
          </div>
        </section>

        <!-- 匹配规则 -->
        <section class="editor-section">
          <div class="editor-rules-head">
            <div class="editor-rules-head__lead">
              <div class="editor-section__title">
                匹配规则
                <span class="editor-rules-count" data-rules-count>{{ rules.length }}</span>
                <span class="editor-rules-head__unit">条</span>
              </div>
              <div class="editor-section__hint">
                匹配优先级：地层编码 stratumCode → 岩性编码 lithologyCode → 关键词 matchKeywords →
                兜底纯色；同一优先级按规则顺序取第一条命中。每条规则至少填写一种匹配条件，颜色必填。
              </div>
            </div>
            <NButton
              size="small"
              secondary
              type="primary"
              data-add-rule
              :disabled="saving"
              @click="addRule"
            >
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加规则
            </NButton>
          </div>

          <div v-if="rules.length === 0" class="rules-empty" data-rules-empty>
            <div class="rules-empty__icon" aria-hidden="true">
              <NIcon size="26"><LayersOutline /></NIcon>
            </div>
            <div class="rules-empty__title">尚未添加匹配规则</div>
            <div class="rules-empty__text">
              没有规则时，该方案不会命中任何地层，渲染将回退到兜底调色板；建议至少添加一条规则。也可以在保存后再补充。
            </div>
            <NButton
              size="small"
              secondary
              type="primary"
              data-add-rule-empty
              :disabled="saving"
              @click="addRule"
            >
              <template #icon><NIcon><AddOutline /></NIcon></template>
              添加第一条规则
            </NButton>
          </div>

          <div v-else class="rules-list" data-rules-list>
            <div
              v-for="(rule, index) in rules"
              :key="rule.uid"
              class="rule-card"
              :class="{ 'has-error': Boolean(ruleErrors[rule.uid]) }"
              data-rule-row
              :data-rule-index="index"
              :data-rule-uid="rule.uid"
              :data-rule-mode="rule.fillMode"
            >
              <!-- 规则头：序号 / 预览 / 摘要 / 排序与删除 -->
              <div class="rule-card__head">
                <div class="rule-card__head-left">
                  <span class="rule-card__index">#{{ String(index + 1).padStart(2, '0') }}</span>
                  <GeologyRuleSwatch
                    :rule="draftPreview(rule)"
                    :texture="textureFor(rule)"
                    size="sm"
                    :tile-size="36"
                    data-rule-preview
                  />
                  <div class="rule-card__summary">
                    <div class="rule-card__summary-title" :title="draftTitle(rule)">
                      {{ draftTitle(rule) }}
                    </div>
                    <div class="rule-card__summary-sub" :title="draftSubtitle(rule)">
                      {{ draftSubtitle(rule) }}
                    </div>
                  </div>
                </div>
                <div class="rule-card__tools">
                  <NButton
                    size="tiny"
                    quaternary
                    circle
                    :disabled="index === 0 || saving"
                    :aria-label="`上移第 ${index + 1} 条规则`"
                    title="上移"
                    data-rule-action="up"
                    @click="moveRule(index, -1)"
                  >
                    <template #icon><NIcon><ArrowUpOutline /></NIcon></template>
                  </NButton>
                  <NButton
                    size="tiny"
                    quaternary
                    circle
                    :disabled="index === rules.length - 1 || saving"
                    :aria-label="`下移第 ${index + 1} 条规则`"
                    title="下移"
                    data-rule-action="down"
                    @click="moveRule(index, 1)"
                  >
                    <template #icon><NIcon><ArrowDownOutline /></NIcon></template>
                  </NButton>
                  <NButton
                    size="tiny"
                    quaternary
                    circle
                    type="error"
                    :disabled="saving"
                    :aria-label="`删除第 ${index + 1} 条规则`"
                    title="删除规则"
                    data-rule-action="delete"
                    @click="removeRule(rule)"
                  >
                    <template #icon><NIcon><TrashOutline /></NIcon></template>
                  </NButton>
                </div>
              </div>

              <!-- 匹配条件 -->
              <div class="rule-fields">
                <div class="rule-field f-stratum">
                  <label class="rule-label">地层编码 <span class="opt">可选</span></label>
                  <NInput
                    v-model:value="rule.stratumCode"
                    size="small"
                    placeholder="如 Q4ml"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.match ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'stratumCode',
                      'aria-label': `第 ${index + 1} 条规则的地层编码`,
                      autocomplete: 'off',
                    })"
                  />
                </div>
                <div class="rule-field f-lithology">
                  <label class="rule-label">岩性编码 <span class="opt">可选</span></label>
                  <NAutoComplete
                    :value="rule.lithologyCode"
                    :options="lithologyAutoOptions"
                    size="small"
                    placeholder="选择或输入，如 clay"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.match ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'lithologyCode',
                      'aria-label': `第 ${index + 1} 条规则的岩性编码`,
                      autocomplete: 'off',
                    })"
                    :menu-props="{ style: { maxWidth: 'min(360px, 92vw)' } }"
                    @update:value="handleLithologyInput(rule, $event)"
                  />
                </div>
                <div class="rule-field f-keywords">
                  <label class="rule-label">
                    匹配关键词 <span class="opt">可选 · 英文 / 中文逗号或顿号分隔</span>
                  </label>
                  <NInput
                    :value="rule.keywordsText"
                    size="small"
                    placeholder="如 粘土, 黏土, 粉质粘土"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.match ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'keywords',
                      'aria-label': `第 ${index + 1} 条规则的匹配关键词`,
                      autocomplete: 'off',
                    })"
                    @update:value="handleKeywordsInput(rule, $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.match"
                    class="field-error"
                    data-rule-error="match"
                    :data-field-error="`rule-${index + 1}-match`"
                  >
                    {{ ruleErrors[rule.uid]?.match }}
                  </div>
                  <div
                    v-else-if="parseKeywords(rule.keywordsText).length > 0"
                    class="rule-keyword-preview"
                  >
                    <span
                      v-for="keyword in parseKeywords(rule.keywordsText)"
                      :key="keyword"
                      class="keyword-chip"
                      >{{ keyword }}</span
                    >
                  </div>
                </div>
              </div>

              <!-- 样式 -->
              <div class="rule-fields rule-fields--style">
                <div class="rule-field f-mode">
                  <label class="rule-label">填充模式 <span class="req">*</span></label>
                  <NSelect
                    :value="rule.fillMode"
                    :options="FILL_MODE_OPTIONS"
                    size="small"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.fillMode ? 'error' : undefined"
                    data-rule-field="fillMode"
                    data-rule-fill-mode
                    :input-props="{ 'aria-label': `第 ${index + 1} 条规则的填充模式` }"
                    @update:value="handleFillModeSelect(rule, $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.fillMode"
                    class="field-error"
                    data-rule-error="fillMode"
                    :data-field-error="`rule-${index + 1}-fillMode`"
                  >
                    {{ ruleErrors[rule.uid]?.fillMode }}
                  </div>
                </div>

                <div class="rule-field f-texture">
                  <label class="rule-label">
                    关联贴图 <span class="opt">可选 · {{ texturePlaceholder(rule) }}</span>
                  </label>
                  <NSelect
                    :value="rule.textureId"
                    :options="textureOptionsFor(rule.fillMode, rule.textureId)"
                    size="small"
                    filterable
                    clearable
                    :disabled="saving || rule.fillMode === 'solid'"
                    :placeholder="rule.fillMode === 'solid' ? '纯色模式不使用贴图' : '选择贴图（可选）'"
                    :status="ruleErrors[rule.uid]?.textureId ? 'error' : undefined"
                    data-rule-field="textureId"
                    data-rule-texture-select
                    :reset-menu-on-options-change="false"
                    :menu-props="{ style: { maxWidth: 'min(440px, 92vw)' } }"
                    :input-props="{ 'aria-label': `第 ${index + 1} 条规则的关联贴图` }"
                    @update:value="handleTextureSelect(rule, $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.textureId"
                    class="field-error"
                    data-rule-error="textureId"
                    :data-field-error="`rule-${index + 1}-textureId`"
                  >
                    {{ ruleErrors[rule.uid]?.textureId }}
                  </div>
                  <div
                    v-else-if="textureHint(rule).text"
                    class="rule-hint"
                    :class="`is-${textureHint(rule).tone}`"
                    data-rule-texture-hint
                  >
                    {{ textureHint(rule).text }}
                  </div>
                </div>

                <div class="rule-field f-color">
                  <label class="rule-label">
                    颜色 <span class="req">*</span>
                    <span class="opt">底色 / 兜底色</span>
                  </label>
                  <div class="color-field">
                    <div class="color-picker-wrap">
                      <NColorPicker
                        :value="pickerColor(rule)"
                        :modes="['hex']"
                        :show-alpha="false"
                        :swatches="COLOR_SWATCHES"
                        :disabled="saving"
                        size="small"
                        data-rule-color-picker
                        :aria-label="`第 ${index + 1} 条规则的颜色选择器`"
                        @update:value="handlePickerColor(rule, $event)"
                      />
                    </div>
                    <NInput
                      :value="rule.color"
                      size="small"
                      placeholder="#C8A97E"
                      :disabled="saving"
                      :status="ruleErrors[rule.uid]?.color ? 'error' : undefined"
                      :input-props="inputAttrs({
                        'data-rule-field': 'color',
                        'aria-label': `第 ${index + 1} 条规则的颜色 Hex`,
                        autocomplete: 'off',
                        spellcheck: false,
                      })"
                      @update:value="handleColorInput(rule, $event)"
                      @blur="handleColorBlur(rule)"
                    />
                  </div>
                  <div
                    v-if="ruleErrors[rule.uid]?.color"
                    class="field-error"
                    data-rule-error="color"
                    :data-field-error="`rule-${index + 1}-color`"
                  >
                    {{ ruleErrors[rule.uid]?.color }}
                  </div>
                </div>

                <div class="rule-field f-num">
                  <label class="rule-label">UV 缩放 <span class="req">*</span></label>
                  <NInputNumber
                    :value="rule.uvScale"
                    size="small"
                    :show-button="false"
                    placeholder="1"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.uvScale ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'uvScale',
                      'aria-label': `第 ${index + 1} 条规则的 UV 缩放`,
                      autocomplete: 'off',
                    })"
                    @update:value="handleNumberInput(rule, 'uvScale', $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.uvScale"
                    class="field-error"
                    data-rule-error="uvScale"
                    :data-field-error="`rule-${index + 1}-uvScale`"
                  >
                    {{ ruleErrors[rule.uid]?.uvScale }}
                  </div>
                </div>

                <div class="rule-field f-num">
                  <label class="rule-label">不透明度 <span class="req">*</span></label>
                  <NInputNumber
                    :value="rule.opacity"
                    size="small"
                    :show-button="false"
                    placeholder="0–1"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.opacity ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'opacity',
                      'aria-label': `第 ${index + 1} 条规则的不透明度`,
                      autocomplete: 'off',
                    })"
                    @update:value="handleNumberInput(rule, 'opacity', $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.opacity"
                    class="field-error"
                    data-rule-error="opacity"
                    :data-field-error="`rule-${index + 1}-opacity`"
                  >
                    {{ ruleErrors[rule.uid]?.opacity }}
                  </div>
                </div>

                <div class="rule-field f-num">
                  <label class="rule-label">粗糙度 <span class="req">*</span></label>
                  <NInputNumber
                    :value="rule.roughness"
                    size="small"
                    :show-button="false"
                    placeholder="0–1"
                    :disabled="saving"
                    :status="ruleErrors[rule.uid]?.roughness ? 'error' : undefined"
                    :input-props="inputAttrs({
                      'data-rule-field': 'roughness',
                      'aria-label': `第 ${index + 1} 条规则的粗糙度`,
                      autocomplete: 'off',
                    })"
                    @update:value="handleNumberInput(rule, 'roughness', $event)"
                  />
                  <div
                    v-if="ruleErrors[rule.uid]?.roughness"
                    class="field-error"
                    data-rule-error="roughness"
                    :data-field-error="`rule-${index + 1}-roughness`"
                  >
                    {{ ruleErrors[rule.uid]?.roughness }}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 规则色块预览（底部汇总） -->
        <section v-if="rules.length > 0" class="editor-section editor-section--preview">
          <div class="editor-section__head">
            <div class="editor-section__title">规则色块预览</div>
            <div class="editor-section__hint">
              实时预览当前草稿：纯色 / 成品贴图 / 底色+花纹；贴图缺失、无可用素材或加载失败时显示「!」并回退为规则底色。
            </div>
          </div>
          <div class="editor-preview-card">
            <GeologySchemePreview
              :rules="rules.map(draftPreview)"
              :textures-by-id="texturesById"
              :max="48"
            />
          </div>
        </section>
      </div>

      <div class="editor-footer">
        <div class="editor-footer__hint">
          {{ rules.length }} 条规则{{ isDefault ? ' · 保存后设为默认方案' : '' }}
          <span class="editor-footer__dot">·</span>
          匹配优先级：地层 → 岩性 → 关键词
        </div>
        <div class="editor-footer__actions">
          <NButton
            :disabled="saving"
            data-scheme-editor-cancel
            data-scheme-cancel
            @click="close"
          >
            取消
          </NButton>
          <NButton
            type="primary"
            :loading="saving"
            :disabled="saving"
            data-submit-scheme
            data-scheme-save
            @click="handleSubmit"
          >
            <template #icon><NIcon><SaveOutline /></NIcon></template>
            {{ saving ? '保存中…' : isEdit ? '保存修改' : '创建方案' }}
          </NButton>
        </div>
      </div>
    </div>
  </NModal>
</template>

<style scoped>
/* ===== Modal 内部结构 ===== */
.editor-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding-right: 24px;
}

.editor-head__eyebrow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.editor-head__sep {
  opacity: 0.4;
}

.editor-head__id {
  color: var(--gis-text-secondary);
  letter-spacing: 0.04em;
}

.editor-head__title {
  color: var(--gis-text);
  font-size: 17px;
  font-weight: 650;
  line-height: 1.35;
}

.editor-head__sub {
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}

.scheme-editor {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.editor-alerts {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.editor-alerts :deep(.n-alert-body) {
  font-size: 12px;
  line-height: 1.6;
}

.editor-scroll {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: min(64vh, 680px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 4px;
}

/* ===== 区块 ===== */
.editor-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  padding: 12px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
}

.editor-section__head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.editor-section__title {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--gis-text);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.5;
}

.editor-section__hint {
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.65;
}

.editor-form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(220px, 0.8fr);
  gap: 12px;
  align-items: start;
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.field-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 18px;
}

.field-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--gis-text);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.5;
}

.req {
  color: var(--gis-health-bad-text);
  font-weight: 700;
}

.opt {
  color: var(--gis-text-muted);
  font-size: 10px;
  font-weight: 400;
}

.field-count {
  flex: none;
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  line-height: 1.4;
}

.field-count.is-over {
  color: var(--gis-health-bad-text);
  font-weight: 600;
}

.field-hint {
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.55;
}

.field-error {
  position: relative;
  display: flex;
  align-items: flex-start;
  gap: 4px;
  color: var(--gis-health-bad-text);
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.field-error::before {
  content: '!';
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 12px;
  height: 12px;
  margin-top: 2px;
  border-radius: 999px;
  background: var(--gis-health-bad);
  color: #fff;
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9px;
  font-weight: 700;
  line-height: 1;
}

.default-switch-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid var(--gis-border);
  border-radius: 6px;
  background: var(--gis-card-elevated);
}

.default-switch-row__text {
  min-width: 0;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.45;
}

/* ===== 规则区 ===== */
.editor-rules-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
}

.editor-rules-head__lead {
  flex: 1 1 300px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.editor-rules-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 18px;
  padding: 0 6px;
  border: 1px solid var(--gis-border-strong);
  border-radius: 999px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
}

.editor-rules-head__unit {
  color: var(--gis-text-muted);
  font-size: 10px;
  font-weight: 400;
}

.rules-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 22px 14px;
  border: 1px dashed var(--gis-border-strong);
  border-radius: 10px;
  background: var(--gis-card-elevated);
  text-align: center;
}

.rules-empty__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 46px;
  height: 46px;
  margin-bottom: 2px;
  border: 1px solid var(--gis-border);
  border-radius: 12px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.rules-empty__title {
  color: var(--gis-text);
  font-size: 13px;
  font-weight: 600;
}

.rules-empty__text {
  max-width: 460px;
  margin-bottom: 4px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.7;
}

.rules-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.rule-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 8px 10px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 9px;
  background: var(--gis-card-elevated);
  transition: border-color 160ms ease, box-shadow 160ms ease;
}

.rule-card:focus-within {
  border-color: var(--gis-border-strong);
  box-shadow: 0 0 0 1px var(--gis-accent-soft);
}

.rule-card.has-error {
  border-color: var(--gis-health-bad-border);
  box-shadow: inset 2px 0 0 var(--gis-health-bad);
}

.rule-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.rule-card__head-left {
  display: flex;
  flex: 1;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.rule-card__index {
  flex: none;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
}

.rule-card__summary {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.rule-card__summary-title {
  overflow: hidden;
  color: var(--gis-text);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rule-card__summary-sub {
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rule-card__tools {
  display: flex;
  flex: none;
  align-items: center;
  gap: 0;
  margin-right: -4px;
}

.rule-fields {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}

.rule-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.f-stratum {
  flex: 1 1 116px;
}

.f-lithology {
  flex: 1 1 132px;
}

.f-keywords {
  flex: 2.2 1 210px;
}

.f-mode {
  flex: 1.5 1 148px;
}

.f-texture {
  flex: 2 1 188px;
}

.f-color {
  flex: 1.25 1 148px;
}

.f-num {
  flex: 0.62 1 72px;
}

.rule-label {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.01em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rule-label .opt {
  overflow: hidden;
  font-weight: 400;
  text-overflow: ellipsis;
}

.rule-keyword-preview {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
  padding-top: 1px;
}

.keyword-chip {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 0 5px;
  border: 1px solid var(--gis-border);
  border-radius: 4px;
  background: var(--gis-card);
  color: var(--gis-text-secondary);
  font-size: 9.5px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.rule-hint {
  font-size: 10px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.rule-hint.is-info {
  color: var(--gis-text-muted);
}

.rule-hint.is-warn {
  color: var(--gis-health-warn-text);
}

.rule-hint.is-error {
  color: var(--gis-health-bad-text);
  font-weight: 500;
}

/* 颜色：紧凑色块选择器 + Hex 输入框 */
.color-field {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.color-picker-wrap {
  flex: none;
  width: 36px;
  min-width: 36px;
}

.color-picker-wrap :deep(.n-color-picker) {
  width: 36px;
  border-radius: 6px;
}

.color-picker-wrap :deep(.n-color-picker__fill) {
  left: 3px;
  right: 3px;
  top: 3px;
  bottom: 3px;
}

.color-picker-wrap :deep(.n-color-picker__value) {
  display: none;
}

.color-field :deep(.n-input) {
  flex: 1;
  min-width: 0;
}

/* 底部预览 */
.editor-section--preview {
  gap: 8px;
}

.editor-preview-card {
  padding: 10px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
}

/* ===== 底部操作栏 ===== */
.editor-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  padding-top: 9px;
  border-top: 1px solid var(--gis-border);
}

.editor-footer__hint {
  flex: 1 1 200px;
  min-width: 0;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.55;
}

.editor-footer__dot {
  margin: 0 4px;
  opacity: 0.5;
}

.editor-footer__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

/* ===== 响应式 ===== */
@media (max-width: 720px) {
  .editor-form-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 560px) {
  .editor-section {
    padding: 10px;
  }

  .rule-card {
    padding: 8px;
  }

  .f-stratum,
  .f-lithology {
    flex: 1 1 calc(50% - 4px);
  }

  .f-keywords {
    flex: 1 1 100%;
  }

  .f-mode {
    flex: 1 1 118px;
  }

  .f-texture {
    flex: 1 1 100%;
  }

  .f-color {
    flex: 1 1 150px;
  }

  .f-num {
    flex: 1 1 70px;
  }

  .editor-footer__hint {
    flex-basis: 100%;
  }

  .editor-footer__actions {
    width: 100%;
  }

  .editor-footer__actions :deep(.n-button) {
    flex: 1;
  }
}

:global(.geo-editor-modal .n-card__header) {
  padding: 14px 20px 10px;
}

:global(.geo-editor-modal .n-card__content) {
  padding: 10px 20px 14px;
}

@media (max-width: 560px) {
  :global(.geo-editor-modal .n-card__header) {
    padding: 12px 14px 8px;
  }

  :global(.geo-editor-modal .n-card__content) {
    padding: 8px 12px 12px;
  }

  .editor-scroll {
    max-height: min(58vh, 600px);
  }
}
</style>
