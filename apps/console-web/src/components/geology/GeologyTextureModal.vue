<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch, type CSSProperties } from 'vue'
import {
  NAlert,
  NButton,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NSelect,
  NTag,
} from 'naive-ui'
import {
  CloudUploadOutline,
  DocumentTextOutline,
  ImageOutline,
  SaveOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { createGeologyTexture, updateGeologyTexture } from '@/api/geology'
import type { GeologyTexture, GeologyTextureType } from '@/types/geology'
import { formatBytes } from '@/utils/format'
import { svgToDataUrl } from '@/utils/geologyTexture'
import {
  buildLithologyChoices,
  getErrorMessage,
  inputAttrs,
  isSvgFileName,
  MAX_TEXTURE_FILE_BYTES,
  MAX_TEXTURE_LITHOLOGY_LENGTH,
  MAX_TEXTURE_NAME_LENGTH,
  TEXTURE_ACCEPT,
  TEXTURE_CODE_PATTERN,
  TEXTURE_TYPE_OPTIONS,
  textureCodeHelp,
  validateTextureFile,
} from './geologyStyleUi'
import GeologyTextureSurface from './GeologyTextureSurface.vue'

const props = withDefaults(
  defineProps<{
    show: boolean
    /** null 表示上传新建；非 null 表示编辑自定义贴图（内置贴图不会传入）。 */
    texture?: GeologyTexture | null
    /** 其他贴图已使用的岩性编码，用于补全岩性下拉选项。 */
    lithologyExtras?: string[]
  }>(),
  {
    texture: null,
    lithologyExtras: () => [],
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'saved', texture: GeologyTexture, meta: { replacedFile: boolean }): void
}>()

type FieldKey =
  | 'code'
  | 'name'
  | 'lithologyCode'
  | 'textureType'
  | 'defaultUvScale'
  | 'file'
  | 'svgPattern'

type FieldErrors = Partial<Record<FieldKey, string>>

const isEdit = computed(() => props.texture !== null)
const modalShow = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

const code = ref('')
const name = ref('')
const lithologyCode = ref<string | null>(null)
const textureType = ref<GeologyTextureType>('pattern_mask')
const defaultUvScale = ref<number | null>(1)
const svgPattern = ref('')

const localFile = ref<File | null>(null)
const localFileUrl = ref('')
const localFileIsSvg = ref(false)
const previewBroken = ref(false)
const isDragging = ref(false)

const errors = ref<FieldErrors>({})
const apiError = ref('')
const validationSummary = ref('')
const submitAttempted = ref(false)
const saving = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)
const scrollRef = ref<HTMLElement | null>(null)

let session = 0

const lithologyOptions = computed(() =>
  buildLithologyChoices([
    ...props.lithologyExtras,
    props.texture?.lithologyCode ?? null,
    lithologyCode.value,
  ]).map((item) => ({ label: item.label, value: item.value })),
)

const typeHint = computed(() =>
  textureType.value === 'color_texture'
    ? '成品彩色贴图：用于规则的「成品贴图 texture」模式，直接铺满地层表面。'
    : '灰度 / 透明花纹蒙版：用于规则的「底色+花纹 tinted_texture」模式，与规则底色叠加。',
)

/* -------------------------------------------------------------------------- */
/* 初始化 / 本地文件                                                            */
/* -------------------------------------------------------------------------- */

function revokeLocalUrl() {
  if (localFileUrl.value) {
    URL.revokeObjectURL(localFileUrl.value)
    localFileUrl.value = ''
  }
}

function setLocalFile(file: File | null) {
  revokeLocalUrl()
  localFile.value = file
  localFileIsSvg.value = false
  previewBroken.value = false
  if (file) {
    localFileUrl.value = URL.createObjectURL(file)
    localFileIsSvg.value = isSvgFileName(file.name)
  }
}

function resetFileInput() {
  if (fileInputRef.value) fileInputRef.value.value = ''
}

function clearLocalFile() {
  setLocalFile(null)
  resetFileInput()
  if (errors.value.file) {
    const next = { ...errors.value }
    delete next.file
    errors.value = next
  }
}

function initForm() {
  session += 1
  const texture = props.texture
  code.value = texture?.code ?? ''
  name.value = texture?.name ?? ''
  lithologyCode.value = texture?.lithologyCode ?? null
  textureType.value = texture?.textureType ?? 'pattern_mask'
  defaultUvScale.value = texture?.defaultUvScale ?? 1
  svgPattern.value = texture?.svgPattern ?? ''
  errors.value = {}
  apiError.value = ''
  validationSummary.value = ''
  submitAttempted.value = false
  saving.value = false
  isDragging.value = false
  setLocalFile(null)
  resetFileInput()
}

watch(
  () => [props.show, props.texture] as const,
  ([show]) => {
    if (show) initForm()
    else {
      setLocalFile(null)
      isDragging.value = false
    }
  },
)

onBeforeUnmount(() => {
  revokeLocalUrl()
})

/* -------------------------------------------------------------------------- */
/* 文件选择                                                                     */
/* -------------------------------------------------------------------------- */

function applyFile(file: File | null) {
  if (!file) {
    clearLocalFile()
    return
  }
  const fileError = validateTextureFile(file)
  if (fileError) {
    setLocalFile(null)
    resetFileInput()
    errors.value = { ...errors.value, file: fileError }
    return
  }
  setLocalFile(file)
  if (errors.value.file) {
    const next = { ...errors.value }
    delete next.file
    errors.value = next
  }
}

function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  if (!file) {
    clearLocalFile()
    return
  }
  applyFile(file)
}

function handleDrop(event: DragEvent) {
  isDragging.value = false
  const file = event.dataTransfer?.files?.[0] ?? null
  if (file) applyFile(file)
}

function handleDragLeave(event: DragEvent) {
  const current = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget as Node | null
  if (!current || !next || !current.contains(next)) isDragging.value = false
}

const dropTitle = computed(() => {
  if (localFile.value) return `已选择 ${localFile.value.name}，点击或拖拽可更换`
  if (isEdit.value) {
    return props.texture?.objectKey || props.texture?.previewUrl
      ? '点击或拖拽选择新文件（可选，留空则保留原文件）'
      : '点击或拖拽添加贴图文件（可选）'
  }
  return '点击或拖拽选择贴图文件（与 SVG 花纹至少提供一项）'
})

/* -------------------------------------------------------------------------- */
/* 预览                                                                         */
/* -------------------------------------------------------------------------- */

type PreviewKind = 'file-raster' | 'file-svg' | 'svg-text' | 'existing' | 'none'

const previewKind = computed<PreviewKind>(() => {
  if (localFile.value) return localFileIsSvg.value ? 'file-svg' : 'file-raster'
  const texture = props.texture
  if (texture) {
    const hasBinary = Boolean(texture.previewUrl?.trim() || texture.objectKey?.trim())
    if (hasBinary) return 'existing'
    return svgPattern.value.trim() ? 'svg-text' : 'none'
  }
  return svgPattern.value.trim() ? 'svg-text' : 'none'
})

const svgPreviewUrl = computed(() => {
  const text = svgPattern.value.trim()
  return text ? svgToDataUrl(text) : ''
})

const tilePreviewStyle = computed<CSSProperties>(() => {
  const url = previewKind.value === 'file-svg' ? localFileUrl.value : svgPreviewUrl.value
  if (!url) return {}
  return {
    backgroundColor: '#ece6db',
    backgroundImage: `url("${url}")`,
    backgroundRepeat: 'repeat',
    backgroundSize: '72px 72px',
    backgroundPosition: '0 0',
  }
})

const previewBadge = computed(() => {
  switch (previewKind.value) {
    case 'file-raster':
    case 'file-svg':
      return '新文件预览'
    case 'svg-text':
      return 'SVG 花纹预览'
    case 'existing':
      return '当前贴图'
    default:
      return ''
  }
})

const previewNotice = computed(() => {
  if (isEdit.value) {
    if (localFile.value) return '保存后将用新文件替换当前贴图文件，旧文件会从对象存储中清理。'
    const hasBinary = Boolean(props.texture?.previewUrl || props.texture?.objectKey)
    if (hasBinary) return '未选择新文件：将保留当前贴图文件；SVG 花纹仅作为无文件时的降级备用。'
    return '未选择新文件：仅更新元数据与 SVG 花纹。'
  }
  if (localFile.value && svgPattern.value.trim()) {
    return '同时提供了文件与 SVG 花纹：优先使用文件作为贴图素材，SVG 花纹作为降级备用。'
  }
  if (localFile.value) return '将上传该文件作为贴图素材。'
  if (svgPattern.value.trim()) return '将仅使用 SVG 花纹作为贴图素材。'
  return ''
})

function handlePreviewError() {
  previewBroken.value = true
}

/* -------------------------------------------------------------------------- */
/* 校验                                                                         */
/* -------------------------------------------------------------------------- */

interface ValidationResult {
  errors: FieldErrors
  count: number
}

function validateAll(): ValidationResult {
  const next: FieldErrors = {}
  if (!isEdit.value) {
    const value = code.value.trim()
    if (!value) next.code = '请输入贴图编码'
    else if (!TEXTURE_CODE_PATTERN.test(value)) next.code = textureCodeHelp
  }
  const trimmedName = name.value.trim()
  if (!trimmedName) {
    next.name = '请输入贴图名称'
  } else if (trimmedName.length > MAX_TEXTURE_NAME_LENGTH) {
    next.name = `贴图名称长度不能超过 ${MAX_TEXTURE_NAME_LENGTH} 个字符（当前 ${trimmedName.length}）`
  }
  const lithology = (lithologyCode.value ?? '').trim()
  if (!lithology) {
    next.lithologyCode = '请选择或输入岩性编码'
  } else if (lithology.length > MAX_TEXTURE_LITHOLOGY_LENGTH) {
    next.lithologyCode = `岩性编码长度不能超过 ${MAX_TEXTURE_LITHOLOGY_LENGTH} 个字符（当前 ${lithology.length}）`
  }
  if (textureType.value !== 'color_texture' && textureType.value !== 'pattern_mask') {
    next.textureType = '贴图类型仅支持成品贴图（color_texture）或花纹蒙版（pattern_mask）'
  }
  if (
    defaultUvScale.value === null ||
    !Number.isFinite(defaultUvScale.value) ||
    defaultUvScale.value <= 0
  ) {
    next.defaultUvScale = '默认 UV 缩放须为大于 0 的数值'
  }
  if (localFile.value) {
    const fileError = validateTextureFile(localFile.value)
    if (fileError) next.file = fileError
  }
  const svg = svgPattern.value.trim()
  if (!isEdit.value) {
    if (!localFile.value && !svg) {
      next.svgPattern = '请上传贴图文件，或填写 SVG 花纹（至少提供一项）'
    }
  } else if (!localFile.value && !svg) {
    const hasBinary = Boolean(props.texture?.previewUrl || props.texture?.objectKey)
    if (!hasBinary) {
      next.svgPattern = '至少保留贴图文件或 SVG 花纹之一，否则贴图将没有可用预览'
    }
  }
  return { errors: next, count: Object.keys(next).length }
}

function applyValidation(result: ValidationResult) {
  errors.value = result.errors
  validationSummary.value = result.count > 0 ? `请修正 ${result.count} 项校验问题后再提交。` : ''
}

watch(
  [code, name, lithologyCode, textureType, defaultUvScale, svgPattern, localFile],
  () => {
    if (!submitAttempted.value || saving.value) return
    applyValidation(validateAll())
  },
)

function scrollToFirstError() {
  const root = scrollRef.value
  if (!root) return
  const target = root.querySelector<HTMLElement>('[data-texture-field-error]')
  target?.scrollIntoView({ block: 'center' })
}

/* -------------------------------------------------------------------------- */
/* 字段更新                                                                     */
/* -------------------------------------------------------------------------- */

function handleLithologySelect(value: unknown) {
  if (typeof value === 'string') {
    const trimmed = value.trim()
    lithologyCode.value = trimmed || null
  } else {
    lithologyCode.value = null
  }
}

function handleTypeSelect(value: unknown) {
  if (value === 'color_texture' || value === 'pattern_mask') textureType.value = value
}

function handleUvScaleInput(value: unknown) {
  defaultUvScale.value = typeof value === 'number' && Number.isFinite(value) ? value : null
}

function handleSvgInput(value: unknown) {
  svgPattern.value = typeof value === 'string' ? value : ''
}

/* -------------------------------------------------------------------------- */
/* 提交                                                                         */
/* -------------------------------------------------------------------------- */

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

  const baseName = name.value.trim()
  const baseLithology = (lithologyCode.value ?? '').trim()
  const baseType = textureType.value
  const baseUvScale = defaultUvScale.value ?? 1
  const svg = svgPattern.value.trim()

  saving.value = true
  try {
    let saved: GeologyTexture
    let replacedFile = false
    if (props.texture) {
      if (localFile.value) {
        const form = new FormData()
        form.append('name', baseName)
        form.append('lithologyCode', baseLithology)
        form.append('textureType', baseType)
        form.append('defaultUvScale', String(baseUvScale))
        form.append('svgPattern', svg)
        form.append('file', localFile.value)
        saved = await updateGeologyTexture(props.texture.id, form)
        replacedFile = true
      } else {
        saved = await updateGeologyTexture(props.texture.id, {
          name: baseName,
          lithologyCode: baseLithology,
          textureType: baseType,
          defaultUvScale: baseUvScale,
          svgPattern: svg,
        })
      }
    } else {
      saved = await createGeologyTexture({
        code: code.value.trim(),
        name: baseName,
        lithologyCode: baseLithology,
        textureType: baseType,
        defaultUvScale: baseUvScale,
        svgPattern: svg || undefined,
        file: localFile.value ?? undefined,
      })
    }
    if (current !== session) return
    emit('saved', saved, { replacedFile })
  } catch (error) {
    if (current !== session) return
    apiError.value = getErrorMessage(
      error,
      isEdit.value ? '保存贴图失败，请稍后重试' : '上传贴图失败，请稍后重试',
    )
  } finally {
    if (current === session) saving.value = false
  }
}

function close() {
  if (saving.value) return
  modalShow.value = false
}

const modeLabel = computed(() => (isEdit.value ? 'EDIT' : 'CREATE'))
const codeLength = computed(() => code.value.trim().length)
const nameLength = computed(() => name.value.trim().length)
const lithologyLength = computed(() => (lithologyCode.value ?? '').trim().length)
</script>

<template>
  <NModal
    v-model:show="modalShow"
    preset="card"
    class="geo-texture-modal"
    :style="{ width: 'min(720px, 95vw)', maxWidth: '95vw' }"
    :bordered="false"
    :mask-closable="false"
    :closable="!saving"
    :close-on-esc="!saving"
    :auto-focus="false"
  >
    <template #header>
      <div class="tm-head">
        <div class="tm-head__eyebrow">
          <NIcon size="14"><ImageOutline /></NIcon>
          <span>TEXTURE LIBRARY</span>
          <span class="tm-head__sep">/</span>
          <span>{{ modeLabel }}</span>
          <span v-if="isEdit && texture" class="tm-head__id">#{{ texture.id }}</span>
        </div>
        <div class="tm-head__title">{{ isEdit ? '编辑贴图' : '上传地质贴图' }}</div>
        <div class="tm-head__sub">
          {{
            isEdit
              ? '可修改名称、岩性、类型、默认 UV 缩放与 SVG 花纹；上传新文件将替换原文件，编码不可修改。'
              : '上传岩性花纹或成品贴图，也可仅提供 SVG 花纹；编码创建后不可修改。'
          }}
        </div>
      </div>
    </template>

    <div
      class="texture-modal"
      data-texture-modal
      :data-texture-modal-mode="isEdit ? 'edit' : 'create'"
      :data-texture-modal-id="texture?.id ?? ''"
    >
      <div v-if="apiError || validationSummary" class="tm-alerts">
        <NAlert v-if="apiError" type="error" :bordered="false" data-texture-modal-error role="alert">
          <template #icon><NIcon><WarningOutline /></NIcon></template>
          <span class="break-words">提交失败：{{ apiError }}</span>
        </NAlert>
        <NAlert
          v-if="validationSummary"
          type="warning"
          :bordered="false"
          data-texture-validation-error
          data-validation-error
          role="alert"
        >
          <template #icon><NIcon><WarningOutline /></NIcon></template>
          <span>{{ validationSummary }}</span>
        </NAlert>
      </div>

      <div ref="scrollRef" class="tm-scroll">
        <!-- 预览 -->
        <div class="tm-preview-block">
          <div class="tm-preview" :class="`is-${previewKind}`">
            <template v-if="previewKind === 'file-raster'">
              <img
                v-if="!previewBroken"
                class="tm-preview__img"
                :src="localFileUrl"
                alt="新贴图文件预览"
                draggable="false"
                @error="handlePreviewError"
              />
              <div v-else class="tm-preview__empty">
                <NIcon size="24"><ImageOutline /></NIcon>
                <span>图片无法预览，请确认文件未损坏</span>
              </div>
            </template>
            <div
              v-else-if="previewKind === 'file-svg' || previewKind === 'svg-text'"
              class="tm-preview__tile"
              :style="tilePreviewStyle"
            />
            <template v-else-if="previewKind === 'existing' && texture">
              <GeologyTextureSurface :texture="texture" :alt="`${texture.name} 当前预览`" :tile-size="84" />
            </template>
            <div v-else class="tm-preview__empty">
              <NIcon size="26"><ImageOutline /></NIcon>
              <span>选择文件或填写 SVG 花纹后在此预览</span>
            </div>
            <span v-if="previewBadge" class="tm-preview__badge">{{ previewBadge }}</span>
            <span v-if="localFile" class="tm-preview__file">
              <NIcon size="13"><DocumentTextOutline /></NIcon>
              <span class="tm-preview__file-name">{{ localFile.name }}</span>
              <span class="tm-preview__file-size">{{ formatBytes(localFile.size) }}</span>
            </span>
          </div>
          <div v-if="previewNotice" class="tm-preview-note">{{ previewNotice }}</div>
        </div>

        <!-- 表单 -->
        <div class="tm-form-grid">
          <div class="field-block">
            <div class="field-head">
              <label class="field-label" for="geo-texture-code">
                贴图编码 code
                <span v-if="!isEdit" class="req">*</span>
                <span v-else class="opt">不可修改</span>
              </label>
              <span v-if="!isEdit" class="field-count" :class="{ 'is-over': codeLength > 64 }">
                {{ codeLength }}/64
              </span>
            </div>
            <NInput
              id="geo-texture-code"
              v-model:value="code"
              :disabled="isEdit || saving"
              placeholder="例如 clay_hatch"
              :status="errors.code ? 'error' : undefined"
              :input-props="inputAttrs({
                'aria-label': '贴图编码',
                'data-texture-field': 'code',
                autocomplete: 'off',
                spellcheck: false,
              })"
            />
            <div v-if="errors.code" class="field-error" data-texture-field-error="code" data-field-error="code">
              {{ errors.code }}
            </div>
            <div v-else class="field-hint">
              {{ isEdit ? '编码用于规则引用与素材唯一标识，创建后不可修改。' : textureCodeHelp }}
            </div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <label class="field-label" for="geo-texture-name">
                贴图名称 name <span class="req">*</span>
              </label>
              <span class="field-count" :class="{ 'is-over': nameLength > MAX_TEXTURE_NAME_LENGTH }">
                {{ nameLength }}/{{ MAX_TEXTURE_NAME_LENGTH }}
              </span>
            </div>
            <NInput
              id="geo-texture-name"
              v-model:value="name"
              :disabled="saving"
              placeholder="例如：粘土花纹（自定义）"
              :status="errors.name ? 'error' : undefined"
              :input-props="inputAttrs({
                'aria-label': '贴图名称',
                'data-texture-field': 'name',
                autocomplete: 'off',
              })"
            />
            <div v-if="errors.name" class="field-error" data-texture-field-error="name" data-field-error="name">
              {{ errors.name }}
            </div>
            <div v-else class="field-hint">展示在贴图库与规则贴图下拉中的名称。</div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <span class="field-label">岩性编码 lithologyCode <span class="req">*</span></span>
              <span
                class="field-count"
                :class="{ 'is-over': lithologyLength > MAX_TEXTURE_LITHOLOGY_LENGTH }"
              >
                {{ lithologyLength }}/{{ MAX_TEXTURE_LITHOLOGY_LENGTH }}
              </span>
            </div>
            <NSelect
              :value="lithologyCode"
              :options="lithologyOptions"
              filterable
              tag
              clearable
              :disabled="saving"
              placeholder="选择内置岩性或输入自定义编码后回车"
              :status="errors.lithologyCode ? 'error' : undefined"
              data-texture-field="lithologyCode"
              :input-props="{ 'aria-label': '岩性编码' }"
              :menu-props="{ style: { maxWidth: 'min(380px, 92vw)' } }"
              @update:value="handleLithologySelect"
            />
            <div
              v-if="errors.lithologyCode"
              class="field-error"
              data-texture-field-error="lithologyCode"
              data-field-error="lithologyCode"
            >
              {{ errors.lithologyCode }}
            </div>
            <div v-else class="field-hint">
              可从 19 种内置岩性编码中选择，或输入自定义编码后按回车创建；最长 64 字符。
            </div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <span class="field-label">贴图类型 textureType <span class="req">*</span></span>
            </div>
            <NSelect
              :value="textureType"
              :options="TEXTURE_TYPE_OPTIONS"
              :disabled="saving"
              :status="errors.textureType ? 'error' : undefined"
              data-texture-field="textureType"
              :input-props="{ 'aria-label': '贴图类型' }"
              :menu-props="{ style: { maxWidth: 'min(360px, 92vw)' } }"
              @update:value="handleTypeSelect"
            />
            <div
              v-if="errors.textureType"
              class="field-error"
              data-texture-field-error="textureType"
              data-field-error="textureType"
            >
              {{ errors.textureType }}
            </div>
            <div v-else class="field-hint">{{ typeHint }}</div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <span class="field-label">
                默认 UV 缩放 defaultUvScale <span class="req">*</span>
              </span>
            </div>
            <NInputNumber
              :value="defaultUvScale"
              :show-button="false"
              :disabled="saving"
              placeholder="1"
              :status="errors.defaultUvScale ? 'error' : undefined"
              :input-props="inputAttrs({
                'aria-label': '默认 UV 缩放',
                'data-texture-field': 'defaultUvScale',
                autocomplete: 'off',
              })"
              @update:value="handleUvScaleInput"
            />
            <div
              v-if="errors.defaultUvScale"
              class="field-error"
              data-texture-field-error="defaultUvScale"
              data-field-error="defaultUvScale"
            >
              {{ errors.defaultUvScale }}
            </div>
            <div v-else class="field-hint">须大于 0，默认 1；作为新规则引用该贴图时的 UV 缩放参考值。</div>
          </div>

          <div class="field-block">
            <div class="field-head">
              <span class="field-label">来源 / 状态</span>
            </div>
            <div class="tm-source-row">
              <NTag size="small" :bordered="false" :type="isEdit ? 'info' : 'success'">
                {{ isEdit ? `编辑贴图 #${texture?.id ?? ''}` : '新建自定义贴图' }}
              </NTag>
              <span class="tm-source-row__text">自定义贴图可编辑、替换文件或删除；内置贴图只读。</span>
            </div>
          </div>
        </div>

        <!-- 文件 -->
        <div class="field-block tm-file-block">
          <div class="field-head">
            <span class="field-label">
              贴图文件 file
              <span class="opt">{{ isEdit ? '可选 · 不上传则保留原文件' : '与 SVG 花纹至少提供一项' }}</span>
            </span>
            <span class="field-count">{{ MAX_TEXTURE_FILE_BYTES / 1024 / 1024 }}MB 上限</span>
          </div>

          <div
            class="tm-drop"
            :class="{
              'is-drag': isDragging,
              'is-invalid': Boolean(errors.file),
              'has-file': Boolean(localFile),
            }"
            @dragenter.prevent="isDragging = true"
            @dragover.prevent="isDragging = true"
            @dragleave="handleDragLeave"
            @drop.prevent="handleDrop"
          >
            <input
              ref="fileInputRef"
              class="tm-drop__input"
              type="file"
              :accept="TEXTURE_ACCEPT"
              :disabled="saving"
              aria-label="选择贴图文件"
              data-texture-field="file"
              @change="handleFileChange"
            />
            <NIcon size="24" class="tm-drop__icon"><CloudUploadOutline /></NIcon>
            <div class="tm-drop__title">{{ dropTitle }}</div>
            <div class="tm-drop__hint">支持 png / webp / jpg / jpeg / svg，单文件不超过 10MB，建议使用方形平铺图</div>
          </div>

          <div v-if="localFile" class="tm-file-chip" data-texture-file-chip>
            <NIcon size="15" class="tm-file-chip__icon"><DocumentTextOutline /></NIcon>
            <span class="tm-file-chip__name" :title="localFile.name">{{ localFile.name }}</span>
            <span class="tm-file-chip__meta">{{ formatBytes(localFile.size) }} · 待{{ isEdit ? '替换' : '上传' }}</span>
            <NButton
              size="tiny"
              quaternary
              :disabled="saving"
              aria-label="移除已选文件"
              data-texture-file-remove
              @click="clearLocalFile"
            >
              移除
            </NButton>
          </div>
          <div v-else-if="isEdit && (texture?.objectKey || texture?.previewUrl)" class="tm-file-chip is-existing">
            <NIcon size="15" class="tm-file-chip__icon"><DocumentTextOutline /></NIcon>
            <span class="tm-file-chip__name" :title="texture?.objectKey ?? texture?.previewUrl ?? ''">
              {{ texture?.objectKey || texture?.previewUrl }}
            </span>
            <span class="tm-file-chip__meta">当前文件</span>
          </div>
          <div v-if="errors.file" class="field-error" data-texture-field-error="file" data-field-error="file">
            {{ errors.file }}
          </div>
          <div v-else class="field-hint">
            未选择文件且不填写 SVG 花纹时，创建会被拒绝；编辑时不上传新文件则保留当前贴图文件。
          </div>
        </div>

        <!-- SVG 花纹 -->
        <div class="field-block tm-svg-block">
          <div class="field-head">
            <label class="field-label" for="geo-texture-svg">
              SVG 花纹 svgPattern
              <span class="opt">{{ isEdit ? '可选 · 留空表示清除已有 SVG 花纹' : '可选 · 原始 SVG 片段' }}</span>
            </label>
          </div>
          <NInput
            id="geo-texture-svg"
            :value="svgPattern"
            type="textarea"
            :autosize="{ minRows: 3, maxRows: 6 }"
            :disabled="saving"
            placeholder='<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">…</svg>'
            :status="errors.svgPattern ? 'error' : undefined"
            :input-props="inputAttrs({
              'aria-label': 'SVG 花纹',
              'data-texture-field': 'svgPattern',
              spellcheck: false,
            })"
            @update:value="handleSvgInput"
          />
          <div
            v-if="errors.svgPattern"
            class="field-error"
            data-texture-field-error="svgPattern"
            data-field-error="svgPattern"
          >
            {{ errors.svgPattern }}
          </div>
          <div v-else class="field-hint">
            原始 SVG 片段会以 data URL 平铺渲染（建议 width="32" height="32" + viewBox="0 0 32 32" 的小图案）；内置贴图均为花纹蒙版。
            <template v-if="isEdit && (texture?.previewUrl || texture?.objectKey)">
              当前贴图已有文件：SVG 花纹仅作为无文件时的降级备用，不会替换已有文件；如需更换画面请上传新文件。
            </template>
          </div>
        </div>
      </div>

      <div class="tm-footer">
        <div class="tm-footer__hint">
          {{ isEdit ? '保存后自动刷新贴图库，并同步到方案色块预览。' : '创建成功后将自动刷新贴图库；编码创建后不可修改。' }}
        </div>
        <div class="tm-footer__actions">
          <NButton :disabled="saving" data-texture-modal-cancel data-texture-cancel @click="close">
            取消
          </NButton>
          <NButton
            type="primary"
            :loading="saving"
            :disabled="saving"
            data-submit-texture
            data-texture-submit
            @click="handleSubmit"
          >
            <template #icon><NIcon><SaveOutline /></NIcon></template>
            {{ saving ? '提交中…' : isEdit ? '保存修改' : '上传贴图' }}
          </NButton>
        </div>
      </div>
    </div>
  </NModal>
</template>

<style scoped>
.tm-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding-right: 24px;
}

.tm-head__eyebrow {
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

.tm-head__sep {
  opacity: 0.4;
}

.tm-head__id {
  color: var(--gis-text-secondary);
  letter-spacing: 0.04em;
}

.tm-head__title {
  color: var(--gis-text);
  font-size: 17px;
  font-weight: 650;
  line-height: 1.35;
}

.tm-head__sub {
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}

.texture-modal {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.tm-alerts {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tm-alerts :deep(.n-alert-body) {
  font-size: 12px;
  line-height: 1.6;
}

.tm-scroll {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: min(62vh, 620px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 4px;
}

/* ===== 预览 ===== */
.tm-preview-block {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.tm-preview {
  position: relative;
  height: 172px;
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background-color: #eef2f7;
  background-image: conic-gradient(#dbe3ec 25%, transparent 0 50%, #dbe3ec 0 75%, transparent 0);
  background-size: 16px 16px;
}

.tm-preview.is-file-svg,
.tm-preview.is-svg-text,
.tm-preview.is-existing {
  background-image: none;
  background-color: #ece6db;
}

.tm-preview.is-none {
  background-image: none;
  background-color: var(--gis-card-elevated);
  border-style: dashed;
}

.tm-preview__img {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.tm-preview__tile {
  position: absolute;
  inset: 0;
}

.tm-preview__empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 12px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.5;
  text-align: center;
}

.tm-preview__badge {
  position: absolute;
  top: 8px;
  left: 8px;
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  border-radius: 999px;
  background: rgba(8, 15, 29, 0.78);
  color: #e2e8f0;
  font-size: 10px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0.02em;
  backdrop-filter: blur(6px);
}

.tm-preview__file {
  position: absolute;
  right: 8px;
  bottom: 8px;
  left: 8px;
  display: flex;
  align-items: center;
  gap: 5px;
  width: fit-content;
  max-width: calc(100% - 16px);
  height: 22px;
  padding: 0 8px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  border-radius: 6px;
  background: rgba(8, 15, 29, 0.8);
  color: #e2e8f0;
  font-size: 10px;
  line-height: 1;
  backdrop-filter: blur(6px);
}

.tm-preview__file-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tm-preview__file-size {
  flex: none;
  color: #94a3b8;
}

.tm-preview-note {
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.55;
}

/* ===== 表单 ===== */
.tm-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 12px;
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
  flex-wrap: wrap;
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
  overflow-wrap: anywhere;
}

.field-error {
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

.tm-source-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 4px 8px;
  border: 1px solid var(--gis-border);
  border-radius: 6px;
  background: var(--gis-card-elevated);
}

.tm-source-row__text {
  flex: 1 1 140px;
  min-width: 0;
  color: var(--gis-text-secondary);
  font-size: 10.5px;
  line-height: 1.5;
}

/* ===== 文件上传区 ===== */
.tm-file-block {
  gap: 6px;
}

.tm-drop {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 96px;
  padding: 14px 12px;
  border: 1px dashed var(--gis-border-strong);
  border-radius: 10px;
  background:
    radial-gradient(120% 120% at 50% 0%, var(--gis-accent-soft), transparent 70%),
    var(--gis-card-elevated);
  text-align: center;
  transition: border-color 160ms ease, background-color 160ms ease, box-shadow 160ms ease;
}

.tm-drop:hover,
.tm-drop.is-drag {
  border-color: var(--gis-accent);
  box-shadow: 0 0 0 2px var(--gis-accent-soft);
}

.tm-drop.is-drag {
  background-color: var(--gis-accent-soft);
}

.tm-drop.is-invalid {
  border-color: var(--gis-health-bad-border);
}

.tm-drop:focus-within {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.tm-drop__input {
  position: absolute;
  inset: 0;
  z-index: 2;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.tm-drop__input:disabled {
  cursor: not-allowed;
}

.tm-drop__icon {
  color: var(--gis-accent);
}

.tm-drop__title {
  color: var(--gis-text);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.tm-drop__hint {
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.5;
}

.tm-file-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 5px 6px 5px 9px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
  font-size: 11px;
  line-height: 1.5;
}

.tm-file-chip__icon {
  flex: none;
  color: var(--gis-accent);
}

.tm-file-chip__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--gis-text);
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tm-file-chip__meta {
  flex: none;
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  white-space: nowrap;
}

.tm-file-chip.is-existing .tm-file-chip__name {
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10.5px;
  font-weight: 400;
}

.tm-svg-block :deep(textarea) {
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
  line-height: 1.6;
}

/* ===== 底部 ===== */
.tm-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  padding-top: 9px;
  border-top: 1px solid var(--gis-border);
}

.tm-footer__hint {
  flex: 1 1 200px;
  min-width: 0;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.55;
}

.tm-footer__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

@media (max-width: 620px) {
  .tm-form-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .tm-preview {
    height: 150px;
  }

  .tm-footer__hint {
    flex-basis: 100%;
  }

  .tm-footer__actions {
    width: 100%;
  }

  .tm-footer__actions :deep(.n-button) {
    flex: 1;
  }
}

:global(.geo-texture-modal .n-card__header) {
  padding: 14px 20px 10px;
}

:global(.geo-texture-modal .n-card__content) {
  padding: 10px 20px 14px;
}

@media (max-width: 560px) {
  :global(.geo-texture-modal .n-card__header) {
    padding: 12px 14px 8px;
  }

  :global(.geo-texture-modal .n-card__content) {
    padding: 8px 12px 12px;
  }

  .tm-scroll {
    max-height: min(56vh, 560px);
  }
}
</style>
