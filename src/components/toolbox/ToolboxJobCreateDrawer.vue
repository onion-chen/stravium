<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NColorPicker,
  NEmpty,
  NIcon,
  NInput,
  NInputNumber,
  NModal,
  NRadio,
  NRadioGroup,
  NSelect,
  NSwitch,
  NTag,
  type SelectOption,
} from 'naive-ui'
import {
  ArrowBackOutline,
  ArrowForwardOutline,
  CheckmarkOutline,
  CloseOutline,
  FolderOpenOutline,
} from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { createToolboxJob, inspectToolboxRasterCrs } from '@/api/toolbox'
import CrsSelect from '@/components/CrsSelect.vue'
import ToolboxFilePicker from '@/components/toolbox/ToolboxFilePicker.vue'
import {
  describeToolboxColorValue,
  isToolboxParamVisible,
  normalizeToolboxHexColor,
  serializeToolboxParamValue,
  toolboxColorChoice,
  toolboxColorPresetChoice,
  toolboxColorPresetValue,
  toolboxParamFieldsFor,
  toolboxParamOptions,
  TOOLBOX_COLOR_CUSTOM_CHOICE,
  TOOLBOX_COLOR_OFF_CHOICE,
  type ToolboxParamField,
} from '@/config/toolboxParams'
import type { GisDataset } from '@/types/domain'
import type {
  ToolboxCrsInspectView,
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

/* --------------------------------- 步骤定义 --------------------------------- */

interface WizardStepDef {
  index: number
  title: string
  short: string
  description: string
}

const WIZARD_STEPS: WizardStepDef[] = [
  { index: 1, title: '选择输入', short: '选输入', description: '选文件或平台数据集' },
  { index: 2, title: '处理参数', short: '设参数', description: '按需调整工具参数' },
  { index: 3, title: '输出与命名', short: '定输出', description: '任务名称与存放位置' },
  { index: 4, title: '确认提交', short: '确认', description: '核对信息后开始处理' },
]

const currentStep = ref(1)
/** 步骤切换方向：决定进入动画从哪一侧滑入，符合前进/后退的空间直觉。 */
const navDirection = ref<'forward' | 'backward'>('forward')

watch(currentStep, (next, prev) => {
  if (next !== prev) navDirection.value = next < prev ? 'backward' : 'forward'
})

const wizardSteps = computed(() =>
  WIZARD_STEPS.map((item) => ({
    ...item,
    state:
      item.index < currentStep.value
        ? 'done'
        : item.index === currentStep.value
          ? 'current'
          : 'upcoming',
  })),
)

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
const formRef = ref<HTMLFormElement | null>(null)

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

/* ------------------------------ 输入与多选提示 ------------------------------ */

const isImageryTiles = computed(() => props.tool?.toolType === 'toolbox_imagery_tiles')
const workspaceModeHint = computed(() => {
  if (inputMode.value !== 'workspace') return '直接使用平台里已经就绪的数据集。'
  if (isImageryTiles.value) return '从数据工作目录里挑一幅或多幅栅格数据；选多幅时会合并成一套切片。'
  if (props.tool?.supportsMultiInput) return '从数据工作目录里挑一个或多个文件或文件夹；选多项时会一起处理。'
  return '从数据工作目录里挑一个文件或文件夹；也可以直接选文件夹。'
})
const workspaceInputLabel = computed(() =>
  isImageryTiles.value ? '选择栅格数据' : '选择文件或文件夹',
)
const workspaceEmptyHint = computed(() => {
  if (isImageryTiles.value) return '还没有选择输入；可以一次选多幅栅格数据。'
  if (props.tool?.supportsMultiInput) return '还没有选择输入；可以一次选多个文件或文件夹。'
  return '还没有选择输入；文件或文件夹都可以。'
})
const inputPickerTitle = computed(() => {
  const multi = Boolean(props.tool?.supportsMultiInput)
  if (isImageryTiles.value) return multi ? '选择栅格数据（可多选）' : '选择栅格数据'
  return multi ? '选择输入文件或文件夹（可多选）' : '选择输入文件或文件夹'
})

/* ------------------------------ 颜色快捷项与自定义 ------------------------------ */

const CUSTOM_DEFAULT_COLOR = '#808080'
const customColorMemory = reactive<Record<string, string>>({})

/** 颜色字段是否按「不启用 / 黑色 / 白色 + 自定义颜色」方式展示。 */
function usesColorPresets(field: ToolboxParamField): boolean {
  return field.control === 'color' && (field.colorPresets?.length ?? 0) > 0
}

function isCustomColorSelected(field: ToolboxParamField): boolean {
  return toolboxColorChoice(field, paramValues[field.key]) === TOOLBOX_COLOR_CUSTOM_CHOICE
}

/** 自定义颜色选择器的值：始终是有效的 6 位颜色；不启用时不会渲染选择器。 */
function customColorPickerValue(field: ToolboxParamField): string {
  return (
    normalizeToolboxHexColor(paramValues[field.key]) ||
    customColorMemory[field.key] ||
    CUSTOM_DEFAULT_COLOR
  )
}

function handleColorChoiceChange(field: ToolboxParamField, value: unknown): void {
  const choice = String(value ?? '')
  if (choice === TOOLBOX_COLOR_OFF_CHOICE) {
    // 不启用：清空颜色，提交时不带颜色参数，避免把空值当成已启用。
    setParamValue(field, '')
    return
  }
  if (choice === TOOLBOX_COLOR_CUSTOM_CHOICE) {
    const current = normalizeToolboxHexColor(paramValues[field.key])
    const presetValues = (field.colorPresets ?? []).map((preset) =>
      toolboxColorPresetValue(preset.value),
    )
    if (current && !presetValues.includes(current)) {
      customColorMemory[field.key] = current
      setParamValue(field, current)
      return
    }
    setParamValue(field, customColorMemory[field.key] || CUSTOM_DEFAULT_COLOR)
    return
  }
  setParamValue(field, normalizeToolboxHexColor(choice) || choice)
}

function handleCustomColorChange(field: ToolboxParamField, value: unknown): void {
  const hex = normalizeToolboxHexColor(value)
  if (!hex) return
  customColorMemory[field.key] = hex
  setParamValue(field, hex)
}

/* --------------------------------- 平台数据集 -------------------------------- */

const datasets = ref<GisDataset[]>([])
const datasetsLoading = ref(false)
const datasetsError = ref('')
const datasetsLoaded = ref(false)

const datasetOptions = computed(() => {
  const toolType = props.tool?.toolType ?? ''
  const allowed = toolboxDatasetCategories(toolType)
  return datasets.value
    .filter((ds) => {
      if (toolType === 'toolbox_format_convert') {
        // 第 1 步同时展示已就绪的矢量和栅格数据集；选中后自动同步数据类型与目标格式。
        return ds.category === 'vector' || ds.category === 'imagery'
      }
      if (allowed.length === 0) return true
      return allowed.includes(ds.category)
    })
    .map((ds) => ({
      label: `${ds.name}（${TOOLBOX_DATASET_CATEGORY_LABELS[ds.category] ?? ds.category}，#${ds.id}）`,
      value: ds.id,
    }))
})

const selectedDataset = computed(() =>
  selectedDatasetId.value == null
    ? null
    : (datasets.value.find((ds) => ds.id === selectedDatasetId.value) ?? null),
)

/* ------------------------------ 影像原始坐标系探测 ------------------------------ */

const crsInspect = ref<ToolboxCrsInspectView | null>(null)
const crsInspectLoading = ref(false)
const crsInspectError = ref('')
let crsInspectSeq = 0

/** 原始坐标系探测结果：工作目录走接口探测，平台数据集直接读取已记录的 srid / crsName。 */
const crsInspectResult = computed<ToolboxCrsInspectView | null>(() => {
  if (!isImageryTiles.value) return null
  if (inputMode.value === 'workspace') return crsInspect.value
  const dataset = selectedDataset.value
  if (!dataset) return null
  if (dataset.srid != null) {
    return {
      status: 'detected',
      detectedSrid: dataset.srid,
      detectedCrsName: dataset.crsName?.trim() || null,
      needsManualSrid: false,
      message: '',
      files: [],
    }
  }
  return {
    status: 'missing',
    detectedSrid: null,
    detectedCrsName: null,
    needsManualSrid: true,
    message: '',
    files: [],
  }
})

const crsNeedsManual = computed(() => {
  const result = crsInspectResult.value
  if (!result) return false
  return result.needsManualSrid || result.status === 'missing'
})

function formatCrsLabel(srid: number | null, crsName: string | null | undefined): string {
  const code = srid != null ? `EPSG:${srid}` : ''
  const name = (crsName ?? '').trim()
  if (code && name) return `${code}（${name}）`
  return code || name || '未知坐标系'
}

interface CrsStatusView {
  status: ToolboxCrsInspectView['status'] | 'pending' | 'error'
  tone: 'success' | 'warning' | 'info'
  text: string
  extra: string
}

const crsStatus = computed<CrsStatusView | null>(() => {
  if (!isImageryTiles.value) return null
  if (inputMode.value === 'workspace') {
    if (crsInspectLoading.value) {
      return { status: 'pending', tone: 'info', text: '正在读取原始坐标系信息…', extra: '' }
    }
    if (crsInspectError.value) {
      return { status: 'error', tone: 'info', text: crsInspectError.value, extra: '' }
    }
  }
  const result = crsInspectResult.value
  if (!result) return null
  if (result.status === 'detected') {
    return {
      status: 'detected',
      tone: 'success',
      text: `已识别原始坐标系：${formatCrsLabel(result.detectedSrid, result.detectedCrsName)}`,
      extra: '',
    }
  }
  if (result.status === 'missing') {
    const lacksGeoTransform = result.files.some((file) => !file.hasGeoTransform)
    return {
      status: 'missing',
      tone: 'warning',
      text: '未检测到坐标系信息，请手动选择或输入原始坐标系。',
      extra: lacksGeoTransform ? '部分文件没有地理定位信息，如需配准请先配准后再切片。' : '',
    }
  }
  if (result.status === 'mixed') {
    return {
      status: 'mixed',
      tone: 'warning',
      text: '所选多幅影像原始坐标系不一致，建议确认后再合并切片。',
      extra: '',
    }
  }
  return {
    status: 'unsupported',
    tone: 'info',
    text: '当前格式暂不支持预读取坐标系，如有需要可手动指定。',
    extra: '',
  }
})

async function runWorkspaceCrsInspect(): Promise<void> {
  if (!props.show || !isImageryTiles.value || inputMode.value !== 'workspace') return
  const paths = selectedInputs.value.map((entry) => entry.relativePath)
  const seq = ++crsInspectSeq
  crsInspectError.value = ''
  if (paths.length === 0) {
    crsInspect.value = null
    crsInspectLoading.value = false
    return
  }
  crsInspectLoading.value = true
  try {
    const result = await inspectToolboxRasterCrs(paths, { silentError: true })
    if (seq !== crsInspectSeq) return
    crsInspect.value = result
  } catch {
    if (seq !== crsInspectSeq) return
    crsInspect.value = null
    crsInspectError.value = '原始坐标系信息没有读取出来，可在下方直接手动选择或输入原始坐标系。'
  } finally {
    if (seq === crsInspectSeq) crsInspectLoading.value = false
  }
}

function resetCrsInspect(): void {
  crsInspectSeq += 1
  crsInspect.value = null
  crsInspectLoading.value = false
  crsInspectError.value = ''
}

async function focusSourceSridField(): Promise<void> {
  await nextTick()
  const fieldEl = formRef.value?.querySelector<HTMLElement>('[data-param="sourceSrid"]')
  if (!fieldEl) return
  fieldEl.scrollIntoView({ block: 'center', behavior: 'smooth' })
  fieldEl.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true })
}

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

function selectValue(field: ToolboxParamField): string | number | null {
  const raw = paramValues[field.key]
  if (raw == null || raw === '') return null
  if (field.numericValue) {
    const num = Number(raw)
    return Number.isFinite(num) ? num : null
  }
  return typeof raw === 'string' ? raw : String(raw)
}

function colorValue(key: string): string {
  const raw = paramValues[key]
  return typeof raw === 'string' && raw ? raw : '#E2E8F0'
}

function optionsFor(field: ToolboxParamField): SelectOption[] {
  return toolboxParamOptions(field, paramValues) as SelectOption[]
}

function isWideField(field: ToolboxParamField): boolean {
  return (
    field.control === 'switch' ||
    field.control === 'file' ||
    field.control === 'crs' ||
    usesColorPresets(field)
  )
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

/* --------------------------------- 确认页摘要 -------------------------------- */

interface ParamSummaryItem {
  key: string
  label: string
  display: string
  color?: string
}

const paramSummaryItems = computed<ParamSummaryItem[]>(() =>
  visibleFields.value.map((field) => {
    const raw = paramValues[field.key]
    if (isImageryTiles.value && field.key === 'sourceSrid') {
      const empty = raw == null || (typeof raw === 'string' && raw.trim() === '')
      if (!empty) {
        return {
          key: field.key,
          label: field.label,
          display: `手动指定：EPSG:${raw}`,
        }
      }
      const result = crsInspectResult.value
      if (result?.status === 'detected') {
        return {
          key: field.key,
          label: field.label,
          display: `已识别：${formatCrsLabel(result.detectedSrid, result.detectedCrsName)}`,
        }
      }
      return {
        key: field.key,
        label: field.label,
        display: '未指定（按影像自带的坐标系处理）',
      }
    }
    if (usesColorPresets(field)) {
      const described = describeToolboxColorValue(field, raw)
      return {
        key: field.key,
        label: field.label,
        display: described.display,
        color: described.color,
      }
    }
    if (field.control === 'switch') {
      return {
        key: field.key,
        label: field.label,
        display: raw ? '开启' : '关闭',
      }
    }
    const empty = raw == null || (typeof raw === 'string' && raw.trim() === '')
    if (empty) {
      return {
        key: field.key,
        label: field.label,
        display: field.optional ? '未填写（沿用默认）' : '未填写',
      }
    }
    if (field.control === 'select') {
      const matched = toolboxParamOptions(field, paramValues).find(
        (opt) => String(opt.value) === String(raw),
      )
      return {
        key: field.key,
        label: field.label,
        display: matched ? matched.label : String(raw),
      }
    }
    if (field.control === 'color') {
      const hex = String(raw).toUpperCase()
      return {
        key: field.key,
        label: field.label,
        display: hex,
        color: hex,
      }
    }
    if (field.control === 'crs') {
      return {
        key: field.key,
        label: field.label,
        display: `EPSG:${raw}`,
      }
    }
    return {
      key: field.key,
      label: field.label,
      display: String(raw).trim(),
    }
  }),
)

const displayTaskName = computed(() => {
  const trimmed = taskName.value.trim()
  if (trimmed) return trimmed
  return props.tool ? `${props.tool.name}（默认）` : '沿用工具名称'
})

/* --------------------------------- 分步校验与跳转 ------------------------------ */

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
  if (field.control === 'select' && field.numericValue && !Number.isFinite(Number(raw))) {
    return `请选择${field.label}`
  }
  if (field.control === 'color') {
    if (!/^#[0-9a-fA-F]{6}$/.test(String(raw))) return '请选择有效的颜色'
  }
  return field.validate ? field.validate(raw, values) : null
}

function validateStep1(): boolean {
  delete fieldErrors.inputs
  const tool = props.tool
  if (!tool) return false
  if (inputMode.value === 'workspace') {
    if (selectedInputs.value.length === 0) {
      fieldErrors.inputs = '请先选择数据目录里的输入文件或文件夹'
      return false
    }
    if (!tool.supportsMultiInput && selectedInputs.value.length > 1) {
      fieldErrors.inputs = '当前工具一次只能选择一个输入项'
      return false
    }
    return true
  }
  if (selectedDatasetId.value == null) {
    fieldErrors.inputs = '请选择一个平台数据集'
    return false
  }
  return true
}

function validateStep2(): boolean {
  for (const field of allFields.value) {
    delete fieldErrors[field.key]
  }
  let valid = true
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
  if (isImageryTiles.value && crsNeedsManual.value) {
    const rawSrid = paramValues.sourceSrid
    const empty = rawSrid == null || (typeof rawSrid === 'string' && rawSrid.trim() === '')
    if (empty && !fieldErrors.sourceSrid) {
      fieldErrors.sourceSrid = '未检测到坐标系信息，请手动选择或输入原始坐标系'
      valid = false
    }
  }
  if (isImageryTiles.value && fieldErrors.sourceSrid) {
    void focusSourceSridField()
  }
  return valid
}

function validateStep3(): boolean {
  delete fieldErrors.taskName
  delete fieldErrors.outputSubdir
  let valid = true
  const taskNameError = validateToolboxTaskName(taskName.value)
  if (taskNameError) {
    fieldErrors.taskName = taskNameError
    valid = false
  }
  const subdirError = validateToolboxOutputSubdir(outputSubdir.value)
  if (subdirError) {
    fieldErrors.outputSubdir = subdirError
    valid = false
  }
  return valid
}

function validateStep(step: number): boolean {
  if (step === 1) return validateStep1()
  if (step === 2) return validateStep2()
  if (step === 3) return validateStep3()
  return true
}

function goPrev(): void {
  if (submitting.value || currentStep.value <= 1) return
  submitError.value = ''
  currentStep.value -= 1
}

function goNext(): void {
  if (submitting.value || currentStep.value >= 4) return
  submitError.value = ''
  if (!validateStep(currentStep.value)) return
  currentStep.value += 1
}

function goToStep(target: number): void {
  if (submitting.value || target === currentStep.value || target < 1 || target > 4) return
  submitError.value = ''
  if (target < currentStep.value) {
    currentStep.value = target
    return
  }
  // 向前跳步时依次校验前置步骤
  for (let s = currentStep.value; s < target; s += 1) {
    if (!validateStep(s)) {
      currentStep.value = s
      return
    }
  }
  currentStep.value = target
}

/* --------------------------------- 提交任务 --------------------------------- */

function buildParams(): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const field of visibleFields.value) {
    const value = serializeToolboxParamValue(field, paramValues[field.key])
    if (value === undefined) continue
    out[field.key] = value
  }
  return out
}

async function handleSubmit(): Promise<void> {
  const tool = props.tool
  if (!tool || submitting.value) return
  submitError.value = ''

  if (!validateStep1()) {
    currentStep.value = 1
    submitError.value = '请先完成输入数据的选择。'
    return
  }
  if (!validateStep2()) {
    currentStep.value = 2
    submitError.value = '有些参数还需要检查，请按红色提示修改后再提交。'
    return
  }
  if (!validateStep3()) {
    currentStep.value = 3
    submitError.value = '任务名称或输出位置有误，请按红色提示修改后再提交。'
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
    message.success(`任务「${job.taskName || tool.name}」已提交，可在「任务中心」查看进度`)
    emit('submitted', job)
    emit('update:show', false)
    resetForm()
  } catch {
    // 具体失败原因已由全局提示展示；这里给出留在表单里的补救提示。
    submitError.value = '提交失败：请检查填写的内容，或稍后再试（详细原因见页面提示）。'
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

function handleModalUpdate(value: boolean): void {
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
  currentStep.value = 1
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
  resetCrsInspect()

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
    // 格式转换已同时展示矢量与栅格数据集；切换数据类型时仅复核是否仍匹配。
    if (datasetsLoading.value || !datasetsLoaded.value) return
    const selected = datasets.value.find((ds) => ds.id === selectedDatasetId.value)
    if (!selected) {
      selectedDatasetId.value = null
      return
    }
    if (props.tool?.toolType === 'toolbox_format_convert') {
      const expected = paramValues.dataKind === 'raster' ? 'imagery' : 'vector'
      if (selected.category !== expected) selectedDatasetId.value = null
    }
  },
)

watch(
  () => selectedInputs.value.map((entry) => entry.relativePath),
  () => {
    if (!props.show || !isImageryTiles.value || inputMode.value !== 'workspace') return
    void runWorkspaceCrsInspect()
  },
)

watch(
  () => [props.show, inputMode.value, props.tool?.toolType] as const,
  () => {
    resetCrsInspect()
    if (!props.show || !isImageryTiles.value || inputMode.value !== 'workspace') return
    void runWorkspaceCrsInspect()
  },
)

watch(
  () => [currentStep.value, crsNeedsManual.value] as const,
  ([step, needsManual]) => {
    if (step === 2 && needsManual) void focusSourceSridField()
  },
)
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    class="tbf-modal"
    :title="tool ? `开始处理 · ${tool.name}` : '开始处理'"
    :style="{ width: 'min(680px, calc(100vw - 24px))' }"
    content-style="max-height: calc(100vh - 230px); overflow-y: auto;"
    :bordered="false"
    :mask-closable="!submitting"
    :closable="!submitting"
    :close-on-esc="!submitting"
    @update:show="handleModalUpdate"
  >
    <div v-if="tool" class="tbf-wrap" data-testid="toolbox-create-drawer">
      <!-- 工具简介（紧凑） -->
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

      <!-- 4 步进度条 -->
      <nav class="tbf-stepbar" aria-label="创建处理任务步骤">
        <ol class="tbf-stepbar__list">
          <li
            v-for="item in wizardSteps"
            :key="item.index"
            class="tbf-stepbar__item"
            :class="`is-${item.state}`"
            :data-step-index="item.index"
            :data-step-state="item.state"
            :aria-current="item.state === 'current' ? 'step' : undefined"
          >
            <button
              type="button"
              class="tbf-stepbar__btn"
              :disabled="submitting || item.index > currentStep"
              @click="goToStep(item.index)"
            >
              <span class="tbf-stepbar__marker" aria-hidden="true">
                <NIcon v-if="item.state === 'done'" size="14"><CheckmarkOutline /></NIcon>
                <span v-else>{{ String(item.index).padStart(2, '0') }}</span>
              </span>
              <span class="tbf-stepbar__text">
                <span class="tbf-stepbar__title">
                  <span class="tbf-stepbar__title-full">{{ item.title }}</span>
                  <span class="tbf-stepbar__title-short">{{ item.short }}</span>
                </span>
                <span class="tbf-stepbar__desc">{{ item.description }}</span>
              </span>
            </button>
          </li>
        </ol>
      </nav>

      <NAlert
        v-if="submitError"
        type="error"
        :bordered="false"
        :show-icon="true"
        class="mb-3"
        data-testid="toolbox-submit-error"
      >
        <span class="text-xs">{{ submitError }}</span>
      </NAlert>

      <form
        ref="formRef"
        class="tbf-form"
        :class="`tbf-form--${navDirection}`"
        novalidate
        @submit.prevent="currentStep < 4 ? goNext() : handleSubmit()"
      >
        <div :key="currentStep" class="tbf-step-stage">
        <!-- 第 1 步：选择输入 -->
        <section v-if="currentStep === 1" class="tbf-section" data-testid="toolbox-step-1">
          <div class="tbf-step-head">
            <h4 class="tbf-section-title">选择要处理的数据</h4>
            <p class="tbf-form-note">先决定从哪里挑选输入数据，选好后点「下一步」。</p>
          </div>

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
              {{ workspaceModeHint }}
            </div>
          </div>

          <!-- 数据目录输入 -->
          <div v-if="inputMode === 'workspace'" class="tbf-field">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="tbf-field-label">
                {{ workspaceInputLabel }} <span class="tbf-required">*</span>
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
              {{ workspaceEmptyHint }}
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

        <!-- 第 2 步：处理参数 -->
        <section v-else-if="currentStep === 2" class="tbf-section" data-testid="toolbox-step-2">
          <div class="tbf-step-head">
            <h4 class="tbf-section-title">调整处理参数</h4>
            <p class="tbf-form-note">
              带 <span class="tbf-required">*</span> 的为必填项，其余可以沿用默认值。
            </p>
          </div>

          <NAlert
            v-if="crsStatus"
            :type="crsStatus.tone"
            :bordered="false"
            :show-icon="true"
            class="tbf-crs-status"
            :class="`is-${crsStatus.status}`"
            data-testid="toolbox-crs-inspect"
            :data-status="crsStatus.status"
          >
            <div class="text-xs">{{ crsStatus.text }}</div>
            <div v-if="crsStatus.extra" class="tbf-crs-status-extra">{{ crsStatus.extra }}</div>
          </NAlert>

          <div v-if="visibleFields.length === 0" class="tbf-empty-hint">
            当前工具无需额外参数，直接点击下一步即可。
          </div>

          <div v-else class="tbf-param-grid">
            <template v-for="field in visibleFields" :key="field.key">
              <!-- 开关 -->
              <div
                v-if="field.control === 'switch'"
                class="tbf-switch-row tbf-span-full"
                :data-param="field.key"
              >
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

              <!-- 文本框 / 数字 / 下拉 / 颜色 / 文件 / 坐标系 -->
              <div
                v-else
                class="tbf-field"
                :class="{
                  'tbf-span-full': isWideField(field),
                  'is-attention': isImageryTiles && crsNeedsManual && field.key === 'sourceSrid',
                }"
                :data-param="field.key"
              >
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
                <div v-else-if="usesColorPresets(field)" class="tbf-color-control">
                  <NRadioGroup
                    class="tbf-color-options"
                    :value="toolboxColorChoice(field, paramValues[field.key])"
                    :disabled="submitting"
                    :data-testid="`toolbox-param-${field.key}`"
                    :aria-label="field.label"
                    @update:value="(value) => handleColorChoiceChange(field, value)"
                  >
                    <NRadio
                      v-for="preset in field.colorPresets ?? []"
                      :key="`preset-${String(preset.value)}`"
                      :value="toolboxColorPresetChoice(preset.value)"
                      :data-testid="`toolbox-param-${field.key}-${preset.value === '' ? 'off' : String(preset.value).replace('#', '').toLowerCase()}`"
                    >
                      <span class="tbf-color-option">
                        <span
                          v-if="preset.value !== ''"
                          class="tbf-color-swatch"
                          :style="{ backgroundColor: String(preset.value) }"
                          aria-hidden="true"
                        />
                        {{ preset.label }}
                      </span>
                    </NRadio>
                    <NRadio
                      :value="TOOLBOX_COLOR_CUSTOM_CHOICE"
                      :data-testid="`toolbox-param-${field.key}-custom`"
                    >
                      自定义颜色
                    </NRadio>
                  </NRadioGroup>
                  <NColorPicker
                    v-if="isCustomColorSelected(field)"
                    class="tbf-color-custom-picker"
                    :value="customColorPickerValue(field)"
                    :modes="['hex']"
                    :show-alpha="false"
                    :disabled="submitting"
                    :data-testid="`toolbox-param-${field.key}-picker`"
                    :aria-label="`${field.label}自定义颜色`"
                    @update:value="(value) => handleCustomColorChange(field, value)"
                  />
                </div>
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
          </div>
        </section>

        <!-- 第 3 步：输出与命名 -->
        <section v-else-if="currentStep === 3" class="tbf-section" data-testid="toolbox-step-3">
          <div class="tbf-step-head">
            <h4 class="tbf-section-title">设置名称与输出位置</h4>
            <p class="tbf-form-note">以下两项都可以留空，系统会自动起名并按时间生成保存位置。</p>
          </div>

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

        <!-- 第 4 步：确认提交 -->
        <section v-else class="tbf-summary-stack" data-testid="toolbox-step-4">
          <div class="tbf-step-head">
            <h4 class="tbf-section-title">核对配置并提交</h4>
            <p class="tbf-form-note">确认无误后点击「确认提交」；需要调整可以点每块右上角的「修改」。</p>
          </div>

          <!-- 摘要 1：输入数据 -->
          <div class="tbf-summary-card">
            <div class="tbf-summary-head">
              <span class="tbf-summary-title">输入数据</span>
              <NButton size="tiny" quaternary type="primary" @click="goToStep(1)">修改</NButton>
            </div>
            <div class="tbf-summary-row">
              <span class="tbf-summary-label">输入来源</span>
              <span class="tbf-summary-value">
                {{ TOOLBOX_INPUT_MODE_LABELS[inputMode] || inputMode }}
              </span>
            </div>
            <div v-if="inputMode === 'workspace'" class="tbf-summary-row">
              <span class="tbf-summary-label">已选文件</span>
              <div class="tbf-summary-value tbf-summary-paths">
                <div
                  v-for="entry in selectedInputs"
                  :key="entry.relativePath"
                  class="font-mono-code text-xs"
                >
                  {{ entry.relativePath }}
                </div>
              </div>
            </div>
            <div v-else class="tbf-summary-row">
              <span class="tbf-summary-label">平台数据集</span>
              <span class="tbf-summary-value">
                {{
                  selectedDataset
                    ? `${selectedDataset.name}（${TOOLBOX_DATASET_CATEGORY_LABELS[selectedDataset.category] ?? selectedDataset.category}，#${selectedDataset.id}）`
                    : `数据集 #${selectedDatasetId}`
                }}
              </span>
            </div>
          </div>

          <!-- 摘要 2：处理参数 -->
          <div class="tbf-summary-card">
            <div class="tbf-summary-head">
              <span class="tbf-summary-title">处理参数</span>
              <NButton size="tiny" quaternary type="primary" @click="goToStep(2)">修改</NButton>
            </div>
            <div v-if="paramSummaryItems.length === 0" class="tbf-field-hint">
              无需额外参数，按默认方式处理。
            </div>
            <div v-else class="tbf-summary-grid">
              <div
                v-for="item in paramSummaryItems"
                :key="item.key"
                class="tbf-summary-kv"
              >
                <span class="tbf-summary-label">{{ item.label }}</span>
                <span class="tbf-summary-value">
                  <span
                    v-if="item.color"
                    class="tbf-color-swatch"
                    :style="{ backgroundColor: item.color }"
                    aria-hidden="true"
                  />
                  {{ item.display }}
                </span>
              </div>
            </div>
          </div>

          <!-- 摘要 3：输出与命名 -->
          <div class="tbf-summary-card">
            <div class="tbf-summary-head">
              <span class="tbf-summary-title">输出与命名</span>
              <NButton size="tiny" quaternary type="primary" @click="goToStep(3)">修改</NButton>
            </div>
            <div class="tbf-summary-row">
              <span class="tbf-summary-label">任务名称</span>
              <span class="tbf-summary-value">{{ displayTaskName }}</span>
            </div>
            <div class="tbf-summary-row">
              <span class="tbf-summary-label">存放位置</span>
              <span class="tbf-summary-value font-mono-code tbf-path">{{ outputPreview }}</span>
            </div>
            <div class="tbf-summary-row">
              <span class="tbf-summary-label">登记为数据集</span>
              <span class="tbf-summary-value">{{ registerAsDataset ? '是，完成后自动登记' : '否' }}</span>
            </div>
          </div>
        </section>
        </div>
      </form>
    </div>

    <div v-else class="py-12">
      <NEmpty description="请先选择一个工具" />
    </div>

    <template #footer>
      <div v-if="tool" class="tbf-footer">
        <span class="tbf-footer-step">第 {{ currentStep }} / 4 步</span>
        <div class="tbf-footer-actions">
          <NButton secondary :disabled="submitting" data-testid="toolbox-cancel" @click="close">
            取消
          </NButton>
          <NButton
            v-if="currentStep > 1"
            secondary
            :disabled="submitting"
            data-testid="toolbox-step-prev"
            @click="goPrev"
          >
            <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
            上一步
          </NButton>
          <NButton
            v-if="currentStep < 4"
            type="primary"
            data-testid="toolbox-step-next"
            @click="goNext"
          >
            下一步
            <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
          </NButton>
          <NButton
            v-else
            type="primary"
            :loading="submitting"
            data-testid="toolbox-submit"
            @click="handleSubmit"
          >
            {{ submitting ? '正在提交…' : '确认提交' }}
          </NButton>
        </div>
      </div>
    </template>
  </NModal>

  <ToolboxFilePicker
    v-model:show="pickerShow"
    :title="inputPickerTitle"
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
/* 创建任务分步向导弹窗样式：全部使用 --gis-* 主题 token，兼容深浅主题；前缀 tbf-。 */
.tbf-wrap {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.tbf-intro {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 38%, transparent);
}

.tbf-intro-desc {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
}

/* 4 步进度条（对齐 GeologyWizardStepBar 视觉语言） */
.tbf-stepbar {
  width: 100%;
  min-width: 0;
  padding: 2px 0;
}

.tbf-stepbar__list {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.tbf-stepbar__item {
  position: relative;
  min-width: 0;
}

.tbf-stepbar__item:not(:last-child)::after {
  content: '';
  position: absolute;
  top: 15px;
  left: calc(50% + 19px);
  width: calc(100% - 38px);
  height: 2px;
  border-radius: 2px;
  background: var(--gis-border);
  z-index: 0;
  transition: background-color 200ms ease;
}

.tbf-stepbar__item.is-done:not(:last-child)::after {
  background: var(--gis-health-ok-border);
}

.tbf-stepbar__item.is-current:not(:last-child)::after {
  background: linear-gradient(90deg, var(--gis-accent), var(--gis-border));
}

.tbf-stepbar__btn {
  position: relative;
  z-index: 1;
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 2px 4px;
  border: 0;
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: center;
  cursor: pointer;
}

.tbf-stepbar__btn:disabled {
  cursor: default;
}

.tbf-stepbar__marker {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex: none;
  border-radius: 999px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  transition: background-color 180ms ease, border-color 180ms ease, color 180ms ease,
    box-shadow 180ms ease;
}

.tbf-stepbar__item.is-current .tbf-stepbar__marker {
  border-color: var(--gis-accent);
  background: var(--gis-accent);
  color: #06121f;
  box-shadow: 0 0 0 4px var(--gis-accent-soft);
}

html.light .tbf-stepbar__item.is-current .tbf-stepbar__marker {
  color: #ffffff;
}

.tbf-stepbar__item.is-done .tbf-stepbar__marker {
  border-color: var(--gis-health-ok-border);
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
}

.tbf-stepbar__text {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  min-width: 0;
  max-width: 100%;
}

.tbf-stepbar__title {
  max-width: 100%;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--gis-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tbf-stepbar__item.is-current .tbf-stepbar__title {
  color: var(--gis-text);
  font-weight: 600;
}

.tbf-stepbar__item.is-done .tbf-stepbar__title {
  color: var(--gis-text);
}

.tbf-stepbar__title-short {
  display: none;
}

.tbf-stepbar__desc {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10.5px;
  line-height: 1.45;
  color: var(--gis-text-muted);
}

.tbf-stepbar__item.is-current .tbf-stepbar__desc {
  color: var(--gis-text-secondary);
}

/* 单步表单区域 */
.tbf-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.tbf-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 55%, transparent);
  min-width: 0;
}

.tbf-step-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.tbf-section-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--gis-text);
  line-height: 1.45;
}

.tbf-crs-status {
  border-radius: 10px;
}

.tbf-crs-status-extra {
  margin-top: 4px;
  font-size: 11.5px;
  line-height: 1.6;
  opacity: 0.92;
}

.tbf-field.is-attention {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
}

.tbf-param-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 16px;
  min-width: 0;
}

.tbf-span-full {
  grid-column: 1 / -1;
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

.tbf-color-control {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}

.tbf-color-options {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  min-width: 0;
}

.tbf-color-options .n-radio {
  margin-right: 0;
}

.tbf-color-option {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.tbf-field .tbf-color-custom-picker {
  width: 180px;
  max-width: 100%;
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
  line-height: 1.6;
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
  padding: 16px 12px;
  border-radius: 10px;
  border: 1px dashed var(--gis-border);
  font-size: 12px;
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
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
}

/* 第 4 步：确认摘要 */
.tbf-summary-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.tbf-summary-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 55%, transparent);
  min-width: 0;
}

.tbf-summary-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--gis-border);
}

.tbf-summary-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--gis-text);
}

.tbf-summary-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  line-height: 1.55;
  min-width: 0;
}

.tbf-summary-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  min-width: 0;
}

.tbf-summary-kv {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.tbf-summary-label {
  flex: none;
  font-size: 11.5px;
  color: var(--gis-text-secondary);
}

.tbf-summary-value {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--gis-text);
  overflow-wrap: anywhere;
  min-width: 0;
}

.tbf-summary-paths {
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  text-align: right;
}

.tbf-color-swatch {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  border: 1px solid var(--gis-border-strong);
  flex: none;
}

/* 弹窗底部操作栏 */
.tbf-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.tbf-footer-step {
  font-size: 12px;
  color: var(--gis-text-secondary);
  font-variant-numeric: tabular-nums;
}

.tbf-footer-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

/* 弹窗光晕与边框旋转光效：与卡片悬停光束同一套 conic 流光语言 */
.n-modal.tbf-modal {
  --tbf-beam-halo-base: rgba(34, 211, 238, 0.3);
  --tbf-border-base: rgba(125, 211, 252, 0.2);
  isolation: isolate;
}

html.light .n-modal.tbf-modal {
  --tbf-beam-halo-base: rgba(37, 99, 235, 0.2);
  --tbf-border-base: rgba(37, 99, 235, 0.16);
}

/* 流光渐变必须直接声明在伪元素上：--gis-beam-angle 的逐帧旋转才会被重新求值 */
.n-modal.tbf-modal::before,
.n-modal.tbf-modal::after {
  --tbf-edge-base: var(--tbf-beam-halo-base);
  background:
    conic-gradient(
      from var(--gis-beam-angle),
      transparent 0deg,
      transparent 200deg,
      rgba(0, 229, 255, 0.12) 228deg,
      rgba(34, 211, 238, 0.7) 275deg,
      #22d3ee 305deg,
      #3b82f6 330deg,
      #818cf8 350deg,
      transparent 360deg
    ),
    linear-gradient(var(--tbf-edge-base), var(--tbf-edge-base));
}

html.light .n-modal.tbf-modal::before,
html.light .n-modal.tbf-modal::after {
  background:
    conic-gradient(
      from var(--gis-beam-angle),
      transparent 0deg,
      transparent 200deg,
      rgba(6, 182, 212, 0.14) 228deg,
      rgba(6, 182, 212, 0.72) 275deg,
      #06b6d4 305deg,
      #2563eb 330deg,
      #4f46e5 350deg,
      transparent 360deg
    ),
    linear-gradient(var(--tbf-edge-base), var(--tbf-edge-base));
}

/* 外圈柔光晕：模糊的旋转流光环，沿卡片边缘向外晕开 */
.n-modal.tbf-modal::before {
  content: '';
  position: absolute;
  inset: -5px;
  padding: 5px;
  border-radius: 17px;
  filter: blur(11px);
  opacity: 0.62;
  pointer-events: none;
  z-index: -1;
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
  animation:
    gis-border-beam 4.6s linear infinite,
    tbf-modal-halo-breathe 3.6s ease-in-out infinite;
}

/* 边框旋转光弧：1.5px 描边只露出流光弧段 */
.n-modal.tbf-modal::after {
  --tbf-edge-base: var(--tbf-border-base);
  content: '';
  position: absolute;
  inset: -1px;
  padding: 2px;
  border-radius: 13px;
  pointer-events: none;
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
  z-index: 4;
  animation: gis-border-beam 4.6s linear infinite;
}

@keyframes tbf-modal-halo-breathe {
  0%,
  100% {
    opacity: 0.46;
  }
  50% {
    opacity: 0.7;
  }
}

/* 弹窗出入场：面板从下方轻微上浮并放大，关闭时更快回落 */
.n-modal.tbf-modal {
  transform-origin: center center !important;
}

.n-modal.tbf-modal.fade-in-scale-up-transition-enter-active {
  transition:
    opacity 220ms var(--gis-ease-out),
    transform 260ms var(--gis-ease-spring);
  will-change: opacity, transform;
}

.n-modal.tbf-modal.fade-in-scale-up-transition-leave-active {
  transition:
    opacity 150ms var(--gis-ease-in-out),
    transform 180ms var(--gis-ease-in-out);
  will-change: opacity, transform;
}

.n-modal.tbf-modal.fade-in-scale-up-transition-enter-from {
  opacity: 0;
  transform: translate3d(0, 14px, 0) scale(0.975);
}

.n-modal.tbf-modal.fade-in-scale-up-transition-leave-to {
  opacity: 0;
  transform: translate3d(0, 8px, 0) scale(0.985);
}

/* 向导步骤切换：按前进/后退方向轻微横向滑入，避免高度骤变造成的跳动 */
.tbf-step-stage {
  min-width: 0;
  animation: tbf-step-in 220ms var(--gis-ease-out) both;
}

.tbf-form--backward .tbf-step-stage {
  animation-name: tbf-step-in-backward;
}

@keyframes tbf-step-in {
  from {
    opacity: 0;
    transform: translate3d(12px, 0, 0);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

@keyframes tbf-step-in-backward {
  from {
    opacity: 0;
    transform: translate3d(-12px, 0, 0);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

/* 确认页摘要卡片依次轻落，顺序呼应阅读顺序（输入 → 参数 → 输出） */
.tbf-step-stage .tbf-summary-stack > .tbf-summary-card {
  animation: tbf-card-in 240ms var(--gis-ease-out) both;
}

.tbf-step-stage .tbf-summary-stack > .tbf-summary-card:nth-child(2) {
  animation-delay: 45ms;
}

.tbf-step-stage .tbf-summary-stack > .tbf-summary-card:nth-child(3) {
  animation-delay: 90ms;
}

@keyframes tbf-card-in {
  from {
    opacity: 0;
    transform: translate3d(0, 8px, 0);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

@media (max-width: 640px) {
  .tbf-stepbar__item:not(:last-child)::after {
    top: 12px;
    left: calc(50% + 16px);
    width: calc(100% - 32px);
  }

  .tbf-stepbar__marker {
    width: 24px;
    height: 24px;
    font-size: 9.5px;
  }

  .tbf-stepbar__title-full {
    display: none;
  }

  .tbf-stepbar__title-short {
    display: inline;
  }

  .tbf-stepbar__title {
    font-size: 11px;
  }

  .tbf-stepbar__desc {
    display: none;
  }

  .tbf-param-grid,
  .tbf-summary-grid {
    grid-template-columns: 1fr;
  }

  .tbf-section {
    padding: 13px;
  }

  .tbf-summary-row {
    flex-direction: column;
    gap: 2px;
  }

  .tbf-summary-paths {
    align-items: flex-start;
    text-align: left;
  }
}

@media (prefers-reduced-motion: reduce) {
  .tbf-step-stage,
  .tbf-step-stage .tbf-summary-stack > .tbf-summary-card {
    animation: none;
  }

  .n-modal.tbf-modal::before,
  .n-modal.tbf-modal::after {
    animation: none;
  }

  .n-modal.tbf-modal::before {
    opacity: 0.42;
  }

  .n-modal.tbf-modal.fade-in-scale-up-transition-enter-active,
  .n-modal.tbf-modal.fade-in-scale-up-transition-leave-active {
    transition: opacity 120ms linear;
  }

  .n-modal.tbf-modal.fade-in-scale-up-transition-enter-from,
  .n-modal.tbf-modal.fade-in-scale-up-transition-leave-to {
    opacity: 0;
    transform: none;
  }
}
</style>
