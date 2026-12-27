<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NColorPicker,
  NDrawer,
  NDrawerContent,
  NEmpty,
  NIcon,
  NInput,
  NInputNumber,
  NRadio,
  NRadioGroup,
  NSelect,
  NSwitch,
  NTag,
  type SelectOption,
} from 'naive-ui'
import { CloseOutline, FolderOpenOutline } from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { createToolboxJob } from '@/api/toolbox'
import CrsSelect from '@/components/CrsSelect.vue'
import ToolboxFilePicker from '@/components/toolbox/ToolboxFilePicker.vue'
import {
  isToolboxParamVisible,
  toolboxParamFieldsFor,
  toolboxParamOptions,
  type ToolboxParamField,
} from '@/config/toolboxParams'
import type { GisDataset } from '@/types/domain'
import type {
  ToolboxFileEntry,
  ToolboxInputMode,
  ToolboxJob,
  ToolboxJobCreateRequest,
  ToolboxTool,
} from '@/types/toolbox'
import { message } from '@/utils/discrete'
import {
  TOOLBOX_DATASET_CATEGORY_LABELS,
  TOOLBOX_INPUT_MODE_LABELS,
  formatToolboxExtensions,
  toolboxDatasetCategories,
  toolboxOutputPreview,
  validateToolboxOutputSubdir,
  validateToolboxTaskName,
} from '@/utils/toolbox'

const props = defineProps<{
  show: boolean
  tool: ToolboxTool | null
  /** 从数据集页等入口带入的初始数据集；仅在工具支持数据集输入时生效。 */
  initialDatasetId?: number | null
}>()

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'submitted', job: ToolboxJob): void
}>()

/* --------------------------------- 表单状态 --------------------------------- */

const inputMode = ref<ToolboxInputMode>('workspace')
const taskName = ref('')
const outputSubdir = ref('')
const registerAsDataset = ref(false)
const selectedInputs = ref<ToolboxFileEntry[]>([])
const selectedDatasetId = ref<number | null>(null)
const paramValues = reactive<Record<string, unknown>>({})
const fieldErrors = reactive<Record<string, string>>({})
const submitError = ref('')
const submitting = ref(false)
const pickerShow = ref(false)
const fieldPickerShow = ref(false)
const fieldPickerKey = ref<string | null>(null)
const crsSelectRef = ref<
  InstanceType<typeof CrsSelect> | InstanceType<typeof CrsSelect>[] | null
>(null)

const allFields = computed(() => toolboxParamFieldsFor(props.tool?.toolType))
const visibleFields = computed(() =>
  allFields.value.filter((field) => isToolboxParamVisible(field, paramValues)),
)
const outputPreview = computed(() =>
  toolboxOutputPreview(props.tool?.outputCategory ?? '', outputSubdir.value),
)
const acceptedExtensionsText = computed(() =>
  formatToolboxExtensions(props.tool?.acceptedExtensions ?? []),
)
const fieldPickerField = computed(
  () => allFields.value.find((field) => field.key === fieldPickerKey.value) ?? null,
)
const fieldPickerExtensions = computed(
  () => fieldPickerField.value?.fileExtensions ?? ['geojson', 'json'],
)

/* --------------------------------- 平台数据集 -------------------------------- */

const datasets = ref<GisDataset[]>([])
const datasetsLoading = ref(false)
const datasetsError = ref('')
const datasetsLoaded = ref(false)

const datasetOptions = computed(() => {
  const toolType = props.tool?.toolType ?? ''
  const allowed = toolboxDatasetCategories(toolType)
  const kind = String(paramValues.dataKind ?? 'vector')
  return datasets.value
    .filter((ds) => {
      if (toolType === 'toolbox_format_convert') {
        // 格式转换按数据类型匹配：矢量→矢量数据集，栅格→栅格数据集。
        return ds.category === (kind === 'raster' ? 'imagery' : 'vector')
      }
      if (allowed.length === 0) return true
      return allowed.includes(ds.category)
    })
    .map((ds) => ({
      label: `${ds.name}（${TOOLBOX_DATASET_CATEGORY_LABELS[ds.category] ?? ds.category}，#${ds.id}）`,
      value: ds.id,
    }))
})

function alignFormatConvertKindToDataset(dataset: GisDataset | undefined): void {
  if (!dataset || props.tool?.toolType !== 'toolbox_format_convert') return
  const nextKind = dataset.category === 'imagery' ? 'raster' : 'vector'
  if (paramValues.dataKind !== nextKind) {
    paramValues.dataKind = nextKind
    paramValues.targetFormat = nextKind === 'raster' ? 'geotiff' : 'gpkg'
  }
}

async function loadDatasets(force = false): Promise<void> {
  if (datasetsLoading.value) return
  if (datasetsLoaded.value && !force) return
  datasetsLoading.value = true
  datasetsError.value = ''
  try {
    const res = await listDatasets({ status: 'ready', page: 1, size: 100 }, { silentError: true })
    const list = res.list ?? []
    datasets.value = list
    datasetsLoaded.value = true
    if (selectedDatasetId.value != null) {
      const selected = list.find((ds) => ds.id === selectedDatasetId.value)
      alignFormatConvertKindToDataset(selected)
      if (!datasetOptions.value.some((option) => option.value === selectedDatasetId.value)) {
        selectedDatasetId.value = null
      }
    }
  } catch {
    datasetsError.value = '可用数据集没有加载出来，请稍后重试。'
  } finally {
    datasetsLoading.value = false
  }
}

function handleDatasetChange(value: unknown): void {
  selectedDatasetId.value = typeof value === 'number' ? value : null
  if (selectedDatasetId.value != null) {
    alignFormatConvertKindToDataset(
      datasets.value.find((dataset) => dataset.id === selectedDatasetId.value),
    )
  }
  delete fieldErrors.inputs
  submitError.value = ''
}

function handleTaskNameInput(value: string): void {
  taskName.value = value
  delete fieldErrors.taskName
  submitError.value = ''
}

function handleOutputSubdirInput(value: string): void {
  outputSubdir.value = value
  delete fieldErrors.outputSubdir
  submitError.value = ''
}

/* --------------------------------- 字段辅助方法 ------------------------------- */

function clearFieldErrors(): void {
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key]
}

function textValue(key: string): string {
  const raw = paramValues[key]
  if (raw == null) return ''
  return typeof raw === 'string' ? raw : String(raw)
}

function numberValue(key: string): number | null {
  const raw = paramValues[key]
  if (raw == null || raw === '') return null
  const num = Number(raw)
  return Number.isFinite(num) ? num : null
}

function selectValue(field: ToolboxParamField): string | null {
  const raw = paramValues[field.key]
  if (raw == null || raw === '') return null
  return typeof raw === 'string' ? raw : String(raw)
}

function colorValue(key: string): string {
  const raw = paramValues[key]
  return typeof raw === 'string' && raw ? raw : '#E2E8F0'
}

function optionsFor(field: ToolboxParamField): SelectOption[] {
  return toolboxParamOptions(field, paramValues) as SelectOption[]
}

function setParamValue(field: ToolboxParamField, value: unknown): void {
  if (field.control === 'switch') {
    paramValues[field.key] = Boolean(value)
  } else if (field.control === 'number') {
    paramValues[field.key] = value == null || value === '' ? null : value
  } else {
    paramValues[field.key] = value == null ? '' : value
  }
  delete fieldErrors[field.key]
  submitError.value = ''
  if (field.onChange) {
    field.onChange(value, paramValues)
    // 联动字段的错误提示可能已过期（如切换数据类型后的目标格式）。
    delete fieldErrors.targetFormat
  }
}

/* --------------------------------- 校验与提交 -------------------------------- */

function validateParamField(
  field: ToolboxParamField,
  raw: unknown,
  values: Record<string, unknown>,
): string | null {
  if (field.control === 'switch') return null
  const empty = raw == null || (typeof raw === 'string' && raw.trim() === '')
  if (empty) {
    if (field.optional) return null
    return field.control === 'select' ? `请选择${field.label}` : `请填写${field.label}`
  }
  if (field.control === 'number') {
    const num = typeof raw === 'number' ? raw : Number(raw)
    if (!Number.isFinite(num)) return `${field.label}需要填写数字`
    if (field.integer && !Number.isInteger(num)) return `${field.label}需要填写整数`
    if (field.min != null && num < field.min) return `${field.label}不能小于 ${field.min}`
    if (field.max != null && num > field.max) return `${field.label}不能大于 ${field.max}`
  }
  if (field.control === 'color') {
    if (!/^#[0-9a-fA-F]{6}$/.test(String(raw))) return '请选择有效的颜色'
  }
  return field.validate ? field.validate(raw, values) : null
}

function buildParams(): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const field of visibleFields.value) {
    const raw = paramValues[field.key]
    if (field.control === 'switch') {
      out[field.key] = Boolean(raw)
      continue
    }
    const empty = raw == null || (typeof raw === 'string' && raw.trim() === '')
    if (empty) {
      // 可选字段留空不提交；必填字段的空值已在上一步校验中拦截。
      continue
    }
    if (field.control === 'number') {
      out[field.key] = Number(raw)
    } else if (
      field.control === 'text' ||
      field.control === 'color' ||
      field.control === 'file'
    ) {
      out[field.key] = String(raw).trim()
    } else {
      out[field.key] = raw
    }
  }
  return out
}

async function handleSubmit(): Promise<void> {
  const tool = props.tool
  if (!tool || submitting.value) return
  submitError.value = ''
  clearFieldErrors()
  let valid = true

  const taskNameError = validateToolboxTaskName(taskName.value)
  if (taskNameError) {
    fieldErrors.taskName = taskNameError
    valid = false
  }

  if (inputMode.value === 'workspace') {
    if (selectedInputs.value.length === 0) {
      fieldErrors.inputs = '请先选择数据目录里的输入文件或文件夹'
      valid = false
    } else if (!tool.supportsMultiInput && selectedInputs.value.length > 1) {
      fieldErrors.inputs = '当前工具一次只能选择一个输入项'
      valid = false
    }
  } else if (selectedDatasetId.value == null) {
    fieldErrors.inputs = '请选择一个平台数据集'
    valid = false
  }

  const subdirError = validateToolboxOutputSubdir(outputSubdir.value)
  if (subdirError) {
    fieldErrors.outputSubdir = subdirError
    valid = false
  }

  for (const field of visibleFields.value) {
    let messageText = validateParamField(field, paramValues[field.key], paramValues)
    if (!messageText && field.control === 'crs') {
      const instance = Array.isArray(crsSelectRef.value)
        ? crsSelectRef.value[0]
        : crsSelectRef.value
      const state = instance?.getState()
      if (state && !state.valid) {
        messageText = '请输入 2000–100000 之间的坐标系编号，或切回选择标准坐标系'
      }
    }
    if (messageText) {
      fieldErrors[field.key] = messageText
      valid = false
    }
  }

  if (!valid) {
    submitError.value = '有些内容还需要检查，请按红色提示补充或修改后再提交。'
    return
  }

  const payload: ToolboxJobCreateRequest = {
    toolType: tool.toolType,
    taskName: taskName.value.trim() || undefined,
    inputMode: inputMode.value,
    outputSubdir: outputSubdir.value.trim() || undefined,
    registerAsDataset: registerAsDataset.value,
    params: buildParams(),
  }
  if (inputMode.value === 'workspace') {
    if (tool.supportsMultiInput) {
      payload.inputPaths = selectedInputs.value.map((entry) => entry.relativePath)
    } else {
      payload.inputPath = selectedInputs.value[0]?.relativePath
    }
  } else {
    payload.datasetId = selectedDatasetId.value ?? undefined
  }

  submitting.value = true
  try {
    const job = await createToolboxJob(payload)
    message.success(`任务「${job.taskName || tool.name}」已提交，可在下方任务列表查看进度`)
    emit('submitted', job)
    emit('update:show', false)
    resetForm()
  } catch {
    // 具体失败原因已由全局提示展示；这里给出留在表单里的补救提示。
    submitError.value = '提交失败：请检查上面填写的内容，或稍后再试（详细原因见页面提示）。'
  } finally {
    submitting.value = false
  }
}

/* --------------------------------- 输入与弹窗 -------------------------------- */

async function loadDatasetsIfNeeded(): Promise<void> {
  if (!props.show || inputMode.value !== 'dataset') return
  if (!props.tool?.supportedInputModes.includes('dataset')) return
  await loadDatasets()
}

function handleModeChange(value: unknown): void {
  if (value !== 'workspace' && value !== 'dataset') return
  inputMode.value = value
  delete fieldErrors.inputs
  submitError.value = ''
  void loadDatasetsIfNeeded()
}

function openPicker(): void {
  pickerShow.value = true
}

function onPicked(entries: ToolboxFileEntry[]): void {
  if (!props.tool) return
  if (props.tool.supportsMultiInput) {
    const merged = new Map(selectedInputs.value.map((entry) => [entry.relativePath, entry]))
    for (const entry of entries) merged.set(entry.relativePath, entry)
    selectedInputs.value = Array.from(merged.values())
  } else {
    selectedInputs.value = entries.slice(0, 1)
  }
  delete fieldErrors.inputs
  submitError.value = ''
}

function openFieldPicker(key: string): void {
  fieldPickerKey.value = key
  fieldPickerShow.value = true
}

function onFieldFilePicked(entries: ToolboxFileEntry[]): void {
  const key = fieldPickerKey.value
  const entry = entries[0]
  if (!key || !entry) return
  paramValues[key] = entry.relativePath
  delete fieldErrors[key]
  submitError.value = ''
  fieldPickerShow.value = false
}

function removeSelected(path: string): void {
  selectedInputs.value = selectedInputs.value.filter((entry) => entry.relativePath !== path)
}

function clearSelected(): void {
  selectedInputs.value = []
}

function handleDrawerUpdate(value: boolean): void {
  if (submitting.value && !value) return
  emit('update:show', value)
}

function close(): void {
  if (submitting.value) return
  emit('update:show', false)
}

/* --------------------------------- 初始化与联动 ------------------------------ */

function resetForm(): void {
  const tool = props.tool
  taskName.value = ''
  outputSubdir.value = ''
  registerAsDataset.value = false
  selectedInputs.value = []
  const modes = tool?.supportedInputModes ?? []
  const initialDataset =
    props.initialDatasetId != null && modes.includes('dataset') ? props.initialDatasetId : null
  selectedDatasetId.value = initialDataset
  pickerShow.value = false
  fieldPickerShow.value = false
  fieldPickerKey.value = null
  submitError.value = ''
  clearFieldErrors()

  inputMode.value =
    initialDataset != null
      ? 'dataset'
      : modes.includes('workspace')
        ? 'workspace'
        : (modes[0] ?? 'workspace')

  for (const key of Object.keys(paramValues)) delete paramValues[key]
  const defaults = tool?.defaultParams ?? {}
  for (const [key, value] of Object.entries(defaults)) {
    paramValues[key] =
      value && typeof value === 'object' ? JSON.parse(JSON.stringify(value)) : value
  }

  datasetsLoaded.value = false
  datasetsError.value = ''
}

watch(
  () => props.show,
  (visible) => {
    if (visible) resetForm()
  },
)

watch(
  () => props.tool?.toolType,
  () => {
    if (props.show) resetForm()
  },
)

watch(
  () => props.initialDatasetId,
  (value, previous) => {
    if (!props.show || value === previous) return
    resetForm()
    void loadDatasetsIfNeeded()
  },
)

watch(
  () => [props.show, inputMode.value, props.tool?.toolType] as const,
  () => {
    void loadDatasetsIfNeeded()
  },
)

watch(
  () => paramValues.dataKind,
  () => {
    if (inputMode.value !== 'dataset' || selectedDatasetId.value == null) return
    // 数据集列表尚未返回时下拉选项为空，不能在这个阶段把深链带入的数据集清掉；
    // 列表加载完成后 loadDatasets 会按数据类型复核一次。
    if (datasetsLoading.value || !datasetsLoaded.value) return
    const stillAvailable = datasetOptions.value.some(
      (option) => option.value === selectedDatasetId.value,
    )
    if (!stillAvailable) selectedDatasetId.value = null
  },
)
</script>

<template>
  <NDrawer
    :show="show"
    width="min(620px, 100vw)"
    placement="right"
    @update:show="handleDrawerUpdate"
  >
    <NDrawerContent
      :title="tool ? `开始处理 · ${tool.name}` : '开始处理'"
      :closable="!submitting"
      :mask-closable="!submitting"
      data-testid="toolbox-create-drawer"
    >
      <div v-if="tool" class="tbf-wrap">
        <!-- 工具简介 -->
        <div class="tbf-intro">
          <div class="flex flex-wrap items-center gap-1.5">
            <NTag size="tiny" :bordered="false" type="info" round>{{ tool.groupLabel }}</NTag>
            <NTag
              v-for="mode in tool.supportedInputModes"
              :key="mode"
              size="tiny"
              :bordered="false"
              round
            >
              {{ TOOLBOX_INPUT_MODE_LABELS[mode] || mode }}
            </NTag>
            <NTag v-if="tool.supportsMultiInput" size="tiny" :bordered="false" type="success" round>
              可多选
            </NTag>
          </div>
          <p class="tbf-intro-desc">{{ tool.description }}</p>
        </div>

        <NAlert
          v-if="submitError"
          type="error"
          :bordered="false"
          :show-icon="true"
          class="mb-4"
          data-testid="toolbox-submit-error"
        >
          <span class="text-xs">{{ submitError }}</span>
        </NAlert>

        <form class="tbf-form" novalidate @submit.prevent="handleSubmit">
          <!-- 1. 任务名称 -->
          <section class="tbf-section">
            <h4 class="tbf-section-title">
              <span class="tbf-step">1</span>
              任务名称
            </h4>
            <div class="tbf-field">
              <div class="tbf-field-label">任务名称（可选）</div>
              <NInput
                :value="taskName"
                :maxlength="160"
                show-count
                clearable
                placeholder="留空则使用工具名称，例如「建筑白模切片」"
                data-testid="toolbox-task-name"
                aria-label="任务名称"
                @update:value="handleTaskNameInput"
              />
              <div v-if="fieldErrors.taskName" class="tbf-field-error" role="alert">
                {{ fieldErrors.taskName }}
              </div>
            </div>
          </section>

          <!-- 2. 输入数据 -->
          <section class="tbf-section">
            <h4 class="tbf-section-title">
              <span class="tbf-step">2</span>
              输入数据
            </h4>
            <div class="tbf-field">
              <div class="tbf-field-label">输入来源</div>
              <NRadioGroup
                :value="inputMode"
                data-testid="toolbox-input-mode"
                aria-label="输入来源"
                @update:value="handleModeChange"
              >
                <NRadio
                  v-for="mode in tool.supportedInputModes"
                  :key="mode"
                  :value="mode"
                  :data-testid="`toolbox-input-mode-${mode}`"
                >
                  {{ TOOLBOX_INPUT_MODE_LABELS[mode] || mode }}
                </NRadio>
              </NRadioGroup>
              <div class="tbf-field-hint">
                {{
                  inputMode === 'workspace'
                    ? '从数据工作目录里挑一个文件或文件夹；也可以直接选文件夹。'
                    : '直接使用平台里已经就绪的数据集。'
                }}
              </div>
            </div>

            <!-- 数据目录输入 -->
            <div v-if="inputMode === 'workspace'" class="tbf-field">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="tbf-field-label">
                  选择文件或文件夹 <span class="tbf-required">*</span>
                </div>
                <NButton
                  size="small"
                  secondary
                  type="primary"
                  data-testid="toolbox-pick-input"
                  :disabled="submitting"
                  @click="openPicker"
                >
                  <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
                  {{ selectedInputs.length ? '继续选择' : '选择输入' }}
                </NButton>
              </div>

              <div
                v-if="selectedInputs.length"
                class="tbf-selected-list"
                data-testid="toolbox-selected-input"
              >
                <div
                  v-for="entry in selectedInputs"
                  :key="entry.relativePath"
                  class="tbf-selected-item"
                  :data-path="entry.relativePath"
                >
                  <span class="tbf-selected-path font-mono-code" :title="entry.relativePath">
                    {{ entry.relativePath }}
                  </span>
                  <NTag v-if="entry.directory" size="tiny" :bordered="false" round>文件夹</NTag>
                  <NButton
                    size="tiny"
                    quaternary
                    circle
                    :disabled="submitting"
                    aria-label="移除这个输入"
                    title="移除"
                    data-testid="toolbox-selected-remove"
                    @click="removeSelected(entry.relativePath)"
                  >
                    <template #icon><NIcon><CloseOutline /></NIcon></template>
                  </NButton>
                </div>
              </div>
              <div v-else class="tbf-empty-hint">
                {{
                  tool.supportsMultiInput
                    ? '还没有选择输入；可以一次选多个文件或文件夹。'
                    : '还没有选择输入；文件或文件夹都可以。'
                }}
              </div>

              <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span class="tbf-field-hint">
                  支持格式：{{ acceptedExtensionsText || '文件或文件夹' }}；文件夹也可以直接作为输入。
                </span>
                <NButton
                  v-if="selectedInputs.length > 1"
                  size="tiny"
                  quaternary
                  type="primary"
                  :disabled="submitting"
                  data-testid="toolbox-selected-clear"
                  @click="clearSelected"
                >
                  清空已选
                </NButton>
              </div>
              <div v-if="fieldErrors.inputs" class="tbf-field-error" role="alert">
                {{ fieldErrors.inputs }}
              </div>
            </div>

            <!-- 平台数据集输入 -->
            <div v-else class="tbf-field">
              <div class="tbf-field-label">
                选择平台数据集 <span class="tbf-required">*</span>
              </div>
              <NSelect
                :value="selectedDatasetId"
                :options="datasetOptions"
                filterable
                clearable
                :loading="datasetsLoading"
                placeholder="搜索并选择已就绪的数据集"
                data-testid="toolbox-dataset-select"
                aria-label="选择平台数据集"
                @update:value="handleDatasetChange"
              />
              <div v-if="datasetsError" class="tbf-field-error flex flex-wrap items-center gap-2">
                <span>{{ datasetsError }}</span>
                <NButton
                  size="tiny"
                  secondary
                  data-testid="toolbox-datasets-retry"
                  @click="loadDatasets(true)"
                >
                  重试
                </NButton>
              </div>
              <div
                v-else-if="!datasetsLoading && datasetOptions.length === 0"
                class="tbf-empty-hint"
              >
                {{
                  datasets.length === 0
                    ? '平台里还没有已就绪的数据集，可以先上传并等它处理完成。'
                    : '没有符合当前工具类型要求的已就绪数据集。'
                }}
              </div>
              <div v-else class="tbf-field-hint">
                只列出已处理完成且类型匹配的数据集；一个任务使用一个数据集。
              </div>
              <div v-if="fieldErrors.inputs" class="tbf-field-error" role="alert">
                {{ fieldErrors.inputs }}
              </div>
            </div>
          </section>

          <!-- 3. 输出位置 -->
          <section class="tbf-section">
            <h4 class="tbf-section-title">
              <span class="tbf-step">3</span>
              输出位置
            </h4>
            <div class="tbf-field">
              <div class="tbf-field-label">输出子目录名（可选）</div>
              <NInput
                :value="outputSubdir"
                :maxlength="200"
                clearable
                placeholder="留空自动按时间生成，例如 园区白模_2026"
                data-testid="toolbox-output-subdir"
                aria-label="输出子目录名"
                @update:value="handleOutputSubdirInput"
              />
              <div class="tbf-field-hint">
                成果会存放在
                <span class="font-mono-code tbf-path">{{ outputPreview }}</span>
                ；同一位置已有内容时请换一个名字。
              </div>
              <div v-if="fieldErrors.outputSubdir" class="tbf-field-error" role="alert">
                {{ fieldErrors.outputSubdir }}
              </div>
            </div>
            <div class="tbf-switch-row">
              <div class="min-w-0">
                <div class="tbf-field-label">同时登记为平台数据集</div>
                <div class="tbf-field-hint">
                  完成后自动生成一条数据集记录，方便直接预览或发布图层。
                </div>
              </div>
              <NSwitch
                :value="registerAsDataset"
                data-testid="toolbox-register-dataset"
                aria-label="同时登记为平台数据集"
                @update:value="(value) => (registerAsDataset = value)"
              />
            </div>
          </section>

          <!-- 4. 处理参数 -->
          <section class="tbf-section">
            <h4 class="tbf-section-title">
              <span class="tbf-step">4</span>
              处理参数
            </h4>
            <p class="tbf-form-note">
              带 <span class="tbf-required">*</span> 的为必填项，其余可以沿用默认值。
            </p>

            <template v-for="field in visibleFields" :key="field.key">
              <!-- 开关 -->
              <div v-if="field.control === 'switch'" class="tbf-switch-row" :data-param="field.key">
                <div class="min-w-0">
                  <div class="tbf-field-label">{{ field.label }}</div>
                  <div v-if="field.hint" class="tbf-field-hint">{{ field.hint }}</div>
                </div>
                <NSwitch
                  :value="Boolean(paramValues[field.key])"
                  :disabled="submitting"
                  :data-testid="`toolbox-param-${field.key}`"
                  :aria-label="field.label"
                  @update:value="(value) => setParamValue(field, value)"
                />
              </div>

              <!-- 文本框 / 数字 / 下拉 / 颜色 -->
              <div v-else class="tbf-field" :data-param="field.key">
                <div class="tbf-field-label">
                  {{ field.label }} <span v-if="!field.optional" class="tbf-required">*</span>
                </div>

                <NInput
                  v-if="field.control === 'text'"
                  :value="textValue(field.key)"
                  :placeholder="field.placeholder"
                  :disabled="submitting"
                  :data-testid="`toolbox-param-${field.key}`"
                  :aria-label="field.label"
                  @update:value="(value) => setParamValue(field, value)"
                />
                <div v-else-if="field.control === 'file'" class="tbf-file-row">
                  <NInput
                    :value="textValue(field.key)"
                    :placeholder="field.placeholder"
                    :disabled="submitting"
                    :data-testid="`toolbox-param-${field.key}`"
                    :aria-label="field.label"
                    @update:value="(value) => setParamValue(field, value)"
                  />
                  <NButton
                    size="medium"
                    secondary
                    type="primary"
                    :disabled="submitting"
                    :data-testid="`toolbox-param-${field.key}-pick`"
                    @click="openFieldPicker(field.key)"
                  >
                    <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
                    选择文件
                  </NButton>
                </div>
                <CrsSelect
                  v-else-if="field.control === 'crs'"
                  ref="crsSelectRef"
                  :model-value="numberValue(field.key)"
                  :label="field.label"
                  :disabled="submitting"
                  hint="仅当标准坐标系目录未收录所需坐标系时使用；自定义时填写 EPSG 编号（2000–100000）。"
                  @update:model-value="(value) => setParamValue(field, value)"
                />
                <NInputNumber
                  v-else-if="field.control === 'number'"
                  :value="numberValue(field.key)"
                  :min="field.min"
                  :max="field.max"
                  :step="field.step ?? 1"
                  :precision="field.integer ? 0 : undefined"
                  :placeholder="field.placeholder"
                  :disabled="submitting"
                  :data-testid="`toolbox-param-${field.key}`"
                  :aria-label="field.label"
                  @update:value="(value) => setParamValue(field, value)"
                />
                <NSelect
                  v-else-if="field.control === 'select'"
                  :value="selectValue(field)"
                  :options="optionsFor(field)"
                  :placeholder="field.placeholder || `请选择${field.label}`"
                  :disabled="submitting"
                  :data-testid="`toolbox-param-${field.key}`"
                  :aria-label="field.label"
                  @update:value="(value) => setParamValue(field, value)"
                />
                <NColorPicker
                  v-else-if="field.control === 'color'"
                  :value="colorValue(field.key)"
                  :modes="['hex']"
                  :show-alpha="false"
                  :disabled="submitting"
                  :data-testid="`toolbox-param-${field.key}`"
                  :aria-label="field.label"
                  @update:value="(value) => setParamValue(field, value)"
                />

                <div v-if="field.hint" class="tbf-field-hint">{{ field.hint }}</div>
                <div v-if="fieldErrors[field.key]" class="tbf-field-error" role="alert">
                  {{ fieldErrors[field.key] }}
                </div>
              </div>
            </template>
          </section>

          <div class="tbf-actions">
            <NButton secondary :disabled="submitting" data-testid="toolbox-cancel" @click="close">
              取消
            </NButton>
            <NButton
              type="primary"
              attr-type="submit"
              :loading="submitting"
              data-testid="toolbox-submit"
            >
              {{ submitting ? '正在提交…' : '提交任务' }}
            </NButton>
          </div>
        </form>
      </div>

      <div v-else class="py-16">
        <NEmpty description="请先选择一个工具" />
      </div>
    </NDrawerContent>
  </NDrawer>

  <ToolboxFilePicker
    v-model:show="pickerShow"
    :title="
      tool?.supportsMultiInput
        ? '选择输入文件或文件夹（可多选）'
        : '选择输入文件或文件夹'
    "
    select-mode="any"
    :multiple="Boolean(tool?.supportsMultiInput)"
    :accepted-extensions="tool?.acceptedExtensions ?? []"
    initial-path=""
    @confirm="onPicked"
  />
  <ToolboxFilePicker
    v-model:show="fieldPickerShow"
    :title="fieldPickerField ? `选择${fieldPickerField.label}` : '选择文件'"
    select-mode="file"
    :multiple="false"
    :accepted-extensions="fieldPickerExtensions"
    @confirm="onFieldFilePicked"
  />
</template>

<style>
/* 创建抽屉样式：全部使用 --gis-* 主题 token，兼容深浅主题；前缀 tbf- 避免与其他组件冲突。 */
.tbf-wrap {
  min-width: 0;
}

.tbf-intro {
  padding: 12px 14px;
  margin-bottom: 16px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 38%, transparent);
}

.tbf-intro-desc {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.75;
  color: var(--gis-text-secondary);
}

.tbf-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.tbf-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 55%, transparent);
  min-width: 0;
}

.tbf-section-title {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--gis-text);
  line-height: 1.5;
}

.tbf-step {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex: none;
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  font-weight: 600;
  color: var(--gis-accent);
  background: var(--gis-accent-soft);
  border: 1px solid var(--gis-border-strong);
}

.tbf-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.tbf-field .n-input,
.tbf-field .n-input-number,
.tbf-field .n-select,
.tbf-field .n-color-picker {
  width: 100%;
  max-width: 100%;
}

.tbf-file-row {
  display: flex;
  align-items: stretch;
  gap: 8px;
  min-width: 0;
}

.tbf-file-row .n-input {
  flex: 1;
  min-width: 0;
}

.tbf-file-row .n-button {
  flex: none;
}

.tbf-field-label {
  font-size: 12px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--gis-text);
}

.tbf-field-hint {
  margin: 0;
  font-size: 11px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.tbf-field-error {
  font-size: 11px;
  line-height: 1.6;
  color: #f87171;
  overflow-wrap: anywhere;
}

html.light .tbf-field-error {
  color: #dc2626;
}

.tbf-required {
  color: #f87171;
}

html.light .tbf-required {
  color: #dc2626;
}

.tbf-path {
  color: var(--gis-accent);
  overflow-wrap: anywhere;
}

.tbf-empty-hint {
  padding: 12px;
  border-radius: 10px;
  border: 1px dashed var(--gis-border);
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
  text-align: center;
}

.tbf-selected-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 180px;
  overflow-y: auto;
}

.tbf-selected-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border-radius: 9px;
  border: 1px solid var(--gis-border);
  background: var(--gis-accent-soft);
  min-width: 0;
}

.tbf-selected-path {
  flex: 1;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.tbf-switch-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 32%, transparent);
}

.tbf-switch-row .n-switch {
  flex: none;
  margin-top: 1px;
}

.tbf-form-note {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
}

.tbf-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 2px 4px;
  border-top: 1px solid var(--gis-border);
}

@media (max-width: 480px) {
  .tbf-section {
    padding: 12px;
  }
}
</style>
