<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NIcon,
  NInputNumber,
  NProgress,
  NSelect,
  NSpace,
  NSpin,
  NTag,
} from 'naive-ui'
import {
  ArrowBackOutline,
  ArrowForwardOutline,
  CheckmarkCircleOutline,
  CheckmarkOutline,
  CloseCircleOutline,
  CloudUploadOutline,
  ColorPaletteOutline,
  DocumentTextOutline,
  DownloadOutline,
  FlashOutline,
  FolderOpenOutline,
  InformationCircleOutline,
  LayersOutline,
  PlayOutline,
  RefreshOutline,
  ShieldCheckmarkOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import {
  downloadGeologyTemplate,
  listGeologySchemes,
  validateGeologyDataset,
  validateGeologyFile,
} from '@/api/geology'
import { getDataset, listDatasets, uploadDataset } from '@/api/datasets'
import { createJob } from '@/api/jobs'
import CrsSelect from '@/components/CrsSelect.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import GeologyWizardStepBar from '@/components/geology/GeologyWizardStepBar.vue'
import GeologyWizardIssueList from '@/components/geology/GeologyWizardIssueList.vue'
import GeologyWizardStrataTable from '@/components/geology/GeologyWizardStrataTable.vue'
import GeologyWizardSuccess from '@/components/geology/GeologyWizardSuccess.vue'
import { ApiError } from '@/types/api'
import type { CreateJobRequest, GisDataset, JobQueue, JobStatus } from '@/types/domain'
import type {
  GeologyInterpolation,
  GeologyScheme,
  GeologyTemplateFormat,
  GeologyValidateResult,
} from '@/types/geology'
import { message } from '@/utils/discrete'
import { formatBytes, formatDateTime } from '@/utils/format'
import { geologyWorkspaceTarget } from '@/utils/geologyWorkspace'
import { GEOLOGY_WORKSPACE_ROUTES } from '@/utils/gisMeta'

/**
 * v1.10 钻孔上传与地质建模向导（4 步）：
 * 1) 数据源与坐标系：上传钻孔文件（下载模板、显式 SRID、解析并质检）或选择已有地质数据集（任意状态，显式 SRID、质检已有数据集）；
 * 2) 质检结果：汇总指标、阻断性错误、非阻断告警、地层摘要表；错误未清零或结果过期时禁止下一步；
 * 3) 建模参数：interpolation / gridSize / bufferRatio / schemeId（默认租户默认方案），本地校验 + 行内错误；
 * 4) 确认并提交：上传模式先 uploadDataset（自动 probe）再 createJob(build_geology_model)，已有数据集模式直接 createJob；
 *    上传成功但任务失败时保留 datasetId，重试不重复上传；成功后展示 jobId / datasetId / heavy / pending 与后续入口。
 * 所有异步请求均带序号守卫；输入变更会取消在途质检并使旧质检结果失效（stale）。
 */
type WizardMode = 'upload' | 'existing'
type UploadPhase = 'idle' | 'uploading' | 'creating' | 'done'

interface TemplateOption {
  format: GeologyTemplateFormat
  label: string
  hint: string
}

interface InterpolationOption {
  value: GeologyInterpolation
  label: string
  hint: string
}

interface SubmittedInfo {
  jobId: number
  datasetId: number
  datasetName: string
  jobType: string
  status: JobStatus
  queue: JobQueue
  heavy: boolean
  sourceMode: WizardMode
  fileName: string
}

const MAX_UPLOAD_BYTES = 100 * 1024 * 1024
const ALLOWED_EXTENSIONS = ['.zip', '.xlsx', '.csv'] as const
const SRID_MIN = 2000
const SRID_MAX = 100000
const SRID_DEFAULT = 4490
const JOB_TYPE = 'build_geology_model'

const TEMPLATE_OPTIONS: TemplateOption[] = [
  { format: 'zip', label: 'ZIP 双表', hint: 'collar + strata' },
  { format: 'xlsx', label: 'XLSX 双表', hint: '双 Sheet' },
  { format: 'csv', label: 'CSV 单表', hint: '每行一条分层记录' },
]

const INTERPOLATION_OPTIONS: InterpolationOption[] = [
  {
    value: 'kriging',
    label: '克里金',
    hint: '地统计插值（默认）；兼顾区域趋势与局部变化，适合较规则的钻孔网。',
  },
  {
    value: 'rbf',
    label: '径向基',
    hint: '径向基函数；曲面平滑、计算快，适合布孔较稀疏或较均匀的场景。',
  },
  {
    value: 'idw',
    label: '反距离加权',
    hint: '按距离倒数加权；贴近邻近钻孔、局部细节强，孔距悬殊时可能出现“牛眼”。',
  },
]

const INTERPOLATION_LABELS: Record<string, string> = {
  kriging: '克里金',
  rbf: '径向基',
  idw: '反距离加权',
}

const SOURCE_FORMAT_LABELS: Record<string, { short: string; full: string }> = {
  zip: { short: 'ZIP 双表', full: 'ZIP 双表（collar + strata）' },
  xlsx: { short: 'XLSX 双表', full: 'XLSX 双表（collar / strata 双 Sheet）' },
  csv: { short: 'CSV 单表', full: 'CSV 单表（每行一条分层记录）' },
  collar_strata_zip: { short: 'ZIP 双表', full: 'ZIP 双表（collar + strata）' },
  xlsx_dual_sheet: { short: 'XLSX 双表', full: 'XLSX 双表（collar / strata 双 Sheet）' },
  csv_flat: { short: 'CSV 单表', full: 'CSV 单表（每行一条分层记录）' },
}

const route = useRoute()
const router = useRouter()

function parseQueryDatasetId(raw: unknown): number | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value !== 'string' || !/^\d+$/.test(value.trim())) return null
  const id = Number(value.trim())
  return Number.isSafeInteger(id) && id > 0 ? id : null
}

const linkedQueryId = parseQueryDatasetId(route.query.datasetId)

function parseQueryFolderId(raw: unknown): number | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value !== 'string' || !/^\d+$/.test(value.trim())) return null
  const id = Number(value.trim())
  return Number.isSafeInteger(id) && id > 0 ? id : null
}

/** 从数据集页「地质建模」入口带入的默认数据集文件夹（仅上传模式生效）。 */
const linkedFolderId = parseQueryFolderId(route.query.folderId)

// ---------------- 向导与数据源状态 ----------------
const step = ref(1)
const mode = ref<WizardMode>(linkedQueryId !== null ? 'existing' : 'upload')

const fileInputRef = ref<HTMLInputElement | null>(null)
const templatePanelRef = ref<HTMLElement | null>(null)
const crsWrapRef = ref<HTMLElement | null>(null)

const selectedFile = ref<File | null>(null)
const datasetName = ref('')
const nameAutoFilled = ref(true)
const dragActive = ref(false)

const fileError = ref('')
const nameError = ref('')
const sridError = ref('')
const existingDatasetError = ref('')
const validationError = ref('')
const templateError = ref('')
const templateSuccess = ref('')
const downloadingTemplate = ref<GeologyTemplateFormat | null>(null)
let templateSuccessTimer: number | null = null

const srid = ref<number | null>(SRID_DEFAULT)

// ---------------- 已有地质数据集 ----------------
const datasets = ref<GisDataset[]>([])
const datasetsLoading = ref(false)
const datasetsLoaded = ref(false)
const datasetsError = ref('')
const selectedDatasetId = ref<number | null>(linkedQueryId)
const pendingQueryDatasetId = ref<number | null>(linkedQueryId)
const linkedDatasetMissingId = ref<number | null>(null)
let datasetsSeq = 0

// ---------------- 质检状态 ----------------
const validating = ref(false)
const validationResult = ref<GeologyValidateResult | null>(null)
const validatedSignature = ref('')
let validateSeq = 0

// ---------------- 建模参数与配色方案 ----------------
const params = reactive<{
  interpolation: GeologyInterpolation
  gridSize: number | null
  bufferRatio: number | null
  schemeId: number | null
}>({
  interpolation: 'kriging',
  gridSize: 100,
  bufferRatio: 0.1,
  schemeId: null,
})
const paramsErrors = reactive<Record<string, string>>({})

const schemes = ref<GeologyScheme[]>([])
const schemesLoading = ref(false)
const schemesLoaded = ref(false)
const schemesError = ref('')
let schemesSeq = 0

// ---------------- 提交状态 ----------------
const submitting = ref(false)
const submitError = ref('')
const uploadPhase = ref<UploadPhase>('idle')
const uploadProgress = ref(0)
const uploadedDatasetId = ref<number | null>(null)
const uploadedDatasetName = ref('')
const uploadCacheKey = ref('')
const submittedInfo = ref<SubmittedInfo | null>(null)

// ---------------- 格式化与工具 ----------------
function toFinite(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function formatNum(value: unknown, digits = 2): string {
  const parsed = toFinite(value)
  if (parsed === null) return '—'
  const rounded = Number(parsed.toFixed(digits))
  return Number.isFinite(rounded) ? String(rounded) : String(parsed)
}

function formatCount(value: unknown): string {
  const parsed = toFinite(value)
  return parsed === null ? '—' : String(Math.round(parsed))
}

function formatCoord(value: unknown): string {
  return formatNum(value, 4)
}

function sourceFormatMeta(format: unknown): { short: string; full: string; raw: string } {
  const raw = typeof format === 'string' ? format.trim() : ''
  if (!raw) return { short: '—', full: '—', raw: '' }
  const known = SOURCE_FORMAT_LABELS[raw.toLowerCase()]
  if (known) return { short: known.short, full: `${known.full}（${raw}）`, raw }
  return { short: raw, full: raw, raw }
}

function interpolationText(value: string): string {
  return `${INTERPOLATION_LABELS[value] ?? value}（${value}）`
}

function fileFormatLabel(name: string): string {
  const lower = name.toLowerCase()
  if (lower.endsWith('.zip')) return 'ZIP 双表'
  if (lower.endsWith('.xlsx')) return 'XLSX 双表'
  if (lower.endsWith('.csv')) return 'CSV 单表'
  return '未知格式'
}

function errorText(err: unknown, fallback = '请求失败，请稍后重试'): string {
  if (err instanceof ApiError) return err.message || fallback
  if (err instanceof Error) return err.message || fallback
  if (typeof err === 'string' && err.trim()) return err.trim()
  return fallback
}

function isValidSrid(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= SRID_MIN && value <= SRID_MAX
}

async function scrollTop(): Promise<void> {
  await nextTick()
  window.scrollTo({ top: 0 })
  // 控制台布局（NLayout）有嵌套滚动层，真正滚动的是外层 .n-layout-scroll-container：
  // 逐级归零所有可滚动祖先，确保切换步骤后回到步骤条。
  let node: HTMLElement | null = document.querySelector<HTMLElement>('[data-geology-wizard]')?.parentElement ?? null
  while (node) {
    const overflowY = window.getComputedStyle(node).overflowY
    if ((overflowY === 'auto' || overflowY === 'scroll') && node.scrollTop !== 0) node.scrollTop = 0
    node = node.parentElement
  }
}

// ---------------- 计算属性 ----------------
const selectedDataset = computed<GisDataset | null>(() => {
  const id = selectedDatasetId.value
  if (id === null) return null
  return datasets.value.find((dataset) => dataset.id === id) ?? null
})

const selectedScheme = computed<GeologyScheme | null>(() => {
  const id = params.schemeId
  if (id === null) return null
  return schemes.value.find((scheme) => scheme.id === id) ?? null
})

const schemeOptions = computed(() =>
  schemes.value.map((scheme) => ({
    label: `${scheme.name}${scheme.isDefault ? '（默认）' : ''}${scheme.isBuiltin ? ' · 内置' : ''}`,
    value: scheme.id,
  })),
)

const resultErrors = computed(() => validationResult.value?.errors ?? [])
const resultWarnings = computed(() => validationResult.value?.warnings ?? [])

const validationPassed = computed(() => {
  const result = validationResult.value
  return result !== null && result.valid && result.errors.length === 0
})

function currentSignature(): string {
  if (mode.value === 'upload') {
    const file = selectedFile.value
    const filePart = file ? `${file.name}|${file.size}|${file.lastModified}` : ''
    return `upload|${filePart}|srid:${srid.value ?? ''}`
  }
  return `existing|${selectedDatasetId.value ?? ''}|srid:${srid.value ?? ''}`
}

const validationStale = computed(
  () => validationResult.value !== null && validatedSignature.value !== currentSignature(),
)
const validationCurrent = computed(() => validationResult.value !== null && !validationStale.value)
const validationBlocking = computed(
  () => !validationCurrent.value || validationResult.value === null || !validationPassed.value,
)

const effectiveResultSrid = computed<number | null>(() => {
  const fromResult = validationResult.value?.srid
  if (fromResult !== null && fromResult !== undefined && Number.isFinite(Number(fromResult))) {
    return Number(fromResult)
  }
  return srid.value
})

const crsDisplayName = computed(() => validationResult.value?.crsName?.trim() || '')

const summaryStats = computed(() => {
  const result = validationResult.value
  const formatMeta = sourceFormatMeta(result?.sourceFormat)
  return {
    boreholeCount: formatCount(result?.boreholeCount),
    strataRowCount: formatCount(result?.strataRowCount),
    stratumCount: formatCount(result?.stratumCount),
    formatShort: formatMeta.short,
    formatRaw: formatMeta.raw || '—',
    formatFull: formatMeta.full,
    elevationRange: `${formatNum(result?.minElevation, 2)} ~ ${formatNum(result?.maxElevation, 2)}`,
    maxDepth: formatNum(result?.maxDepth, 2),
    minX: formatCoord(result?.minX),
    maxX: formatCoord(result?.maxX),
    minY: formatCoord(result?.minY),
    maxY: formatCoord(result?.maxY),
    srid: effectiveResultSrid.value !== null ? String(effectiveResultSrid.value) : '—',
    crsName: crsDisplayName.value,
  }
})

const canProceedParams = computed(() => !schemesLoading.value && schemes.value.length > 0)

const paramsFooterHint = computed(() => {
  if (schemesLoading.value) return '正在加载配色方案，加载完成后可继续。'
  if (schemesError.value && schemes.value.length === 0) {
    return '配色方案加载失败：请点击上方「重试加载方案」，加载成功后才能继续。'
  }
  if (schemes.value.length === 0) {
    return '暂无可用配色方案：请先前往「配色贴图」创建或启用方案，再返回刷新。'
  }
  return '下一步将核对摘要并提交建模任务；params 仅发送 srid / interpolation / gridSize / bufferRatio / schemeId。'
})

const paramSummaryText = computed(() => {
  const result = validationResult.value
  const holeCount = formatCount(result?.boreholeCount)
  const strataCount = formatCount(result?.stratumCount)
  const rowCount = formatCount(result?.strataRowCount)
  const grid = formatCount(params.gridSize)
  const ratio = formatNum(params.bufferRatio, 4)
  const schemeText = selectedScheme.value
    ? `「${selectedScheme.value.name}」（#${selectedScheme.value.id}）`
    : '未选择'
  return `将基于 ${holeCount} 个钻孔与 ${strataCount} 个地层（${rowCount} 条分层记录），在 EPSG:${summaryStats.value.srid} 下以「${interpolationText(params.interpolation)}」插值生成 ${grid} × ${grid} 网格，缓冲比例 ${ratio}，并绑定配色方案 ${schemeText}；提交后进入 heavy 队列。`
})

function computeUploadCacheKey(): string {
  const file = selectedFile.value
  if (!file) return ''
  return `${file.name}|${file.size}|${file.lastModified}|${datasetName.value.trim()}|${linkedFolderId ?? ''}`
}

const canReuseUploaded = computed(
  () =>
    mode.value === 'upload' &&
    uploadedDatasetId.value !== null &&
    uploadCacheKey.value !== '' &&
    uploadCacheKey.value === computeUploadCacheKey(),
)

const uploadPhaseText = computed(() => {
  if (uploadPhase.value === 'uploading') {
    const size = selectedFile.value ? formatBytes(selectedFile.value.size) : '—'
    return `正在上传钻孔文件（${size}）并自动创建地质数据集（同时提交 probe 探测任务）…`
  }
  if (uploadPhase.value === 'creating') {
    return uploadedDatasetId.value !== null
      ? `数据集 #${uploadedDatasetId.value} 已创建（已自动提交 probe 探测任务），正在提交建模任务…`
      : '数据集已创建，正在提交建模任务…'
  }
  if (uploadPhase.value === 'done') {
    return uploadedDatasetId.value !== null
      ? `数据集 #${uploadedDatasetId.value} 已创建，建模任务已提交。`
      : '建模任务已提交。'
  }
  return '准备提交…'
})

const submitButtonText = computed(() => {
  if (submitting.value) {
    return mode.value === 'upload' && uploadPhase.value === 'uploading' ? '上传并提交中…' : '提交中…'
  }
  if (submitError.value && canReuseUploaded.value) return '重试提交任务（不重复上传）'
  return '确认提交'
})

// ---------------- 数据加载（序号守卫） ----------------
async function loadDatasets(): Promise<void> {
  const seq = ++datasetsSeq
  datasetsLoading.value = true
  datasetsError.value = ''
  try {
    const res = await listDatasets({ page: 1, size: 100, category: 'geology' })
    if (seq !== datasetsSeq) return
    const baseList = Array.isArray(res?.list) ? [...res.list] : []
    // URL 预设的数据集可能不在前 100 条内：按 ID 补查一次
    const linkedId = pendingQueryDatasetId.value
    if (linkedId !== null && !baseList.some((dataset) => dataset.id === linkedId)) {
      try {
        const detail = await getDataset(linkedId)
        if (seq !== datasetsSeq) return
        if (
          detail &&
          Number.isFinite(Number(detail.id)) &&
          (!detail.category || detail.category === 'geology')
        ) {
          baseList.unshift(detail)
        }
      } catch {
        // 链接的数据集可能已删除或无权限：忽略，后续按缺失提示处理
      }
      if (seq !== datasetsSeq) return
    }
    datasets.value = baseList
    datasetsLoaded.value = true
    if (linkedId !== null) {
      const match = baseList.find((dataset) => dataset.id === linkedId)
      if (match) {
        linkedDatasetMissingId.value = null
        if (selectedDatasetId.value === linkedId) applyDatasetSrid(match)
      } else {
        linkedDatasetMissingId.value = linkedId
        if (selectedDatasetId.value === linkedId) selectedDatasetId.value = null
      }
      pendingQueryDatasetId.value = null
    }
  } catch {
    if (seq !== datasetsSeq) return
    datasetsError.value = '暂无法读取地质数据集列表，请确认 gis-console-server 服务是否正常运行后重试。'
  } finally {
    if (seq === datasetsSeq) datasetsLoading.value = false
  }
}

async function loadSchemes(): Promise<void> {
  const seq = ++schemesSeq
  schemesLoading.value = true
  schemesError.value = ''
  try {
    const list = await listGeologySchemes()
    if (seq !== schemesSeq) return
    const safeList = (Array.isArray(list) ? list : []).filter(
      (scheme) => scheme && Number.isFinite(Number(scheme.id)),
    )
    schemes.value = safeList
    schemesLoaded.value = true
    if (safeList.length > 0) {
      const currentValid =
        params.schemeId !== null && safeList.some((scheme) => scheme.id === params.schemeId)
      if (!currentValid) {
        const preferred = safeList.find((scheme) => scheme.isDefault) ?? safeList[0]
        params.schemeId = preferred.id
        if (paramsErrors.schemeId) delete paramsErrors.schemeId
      }
    } else if (params.schemeId !== null) {
      params.schemeId = null
    }
  } catch (err) {
    if (seq !== schemesSeq) return
    schemesError.value = `暂无法读取配色方案列表：${errorText(err, '请求失败')}。请重试加载；未取得配色方案前无法继续。`
  } finally {
    if (seq === schemesSeq) schemesLoading.value = false
  }
}

// ---------------- 数据源交互 ----------------
function cancelPendingValidation(): void {
  if (!validating.value) return
  validateSeq += 1
  validating.value = false
}

function applyDatasetSrid(dataset: GisDataset): void {
  const raw = dataset.srid
  srid.value = isValidSrid(raw) ? raw : SRID_DEFAULT
  sridError.value = ''
}

function handleSridChange(): void {
  sridError.value = ''
  validationError.value = ''
  cancelPendingValidation()
}

function switchMode(next: WizardMode): void {
  if (mode.value === next || submitting.value) return
  mode.value = next
  validationError.value = ''
  existingDatasetError.value = ''
  sridError.value = ''
  cancelPendingValidation()
  if (next === 'upload') {
    srid.value = SRID_DEFAULT
  } else {
    const dataset = selectedDataset.value
    srid.value = dataset && isValidSrid(dataset.srid) ? dataset.srid : SRID_DEFAULT
  }
}

function selectExistingDataset(dataset: GisDataset): void {
  if (selectedDatasetId.value === dataset.id) return
  selectedDatasetId.value = dataset.id
  linkedDatasetMissingId.value = null
  existingDatasetError.value = ''
  validationError.value = ''
  cancelPendingValidation()
  applyDatasetSrid(dataset)
}

function deriveDatasetName(filename: string): string {
  const trimmed = filename.trim()
  const dot = trimmed.lastIndexOf('.')
  const base = (dot > 0 ? trimmed.slice(0, dot) : trimmed).trim()
  return (base || '钻孔数据').slice(0, 160)
}

function validateFileValue(file: File | null): string {
  if (!file) return '请选择钻孔文件（支持 .zip / .xlsx / .csv，单文件 ≤ 100MB）'
  const lower = file.name.toLowerCase()
  if (!ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
    return `文件格式不支持：仅接受 .zip / .xlsx / .csv（当前文件：${file.name}）`
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `文件大小超过 100MB 上限（当前 ${formatBytes(file.size)}）`
  }
  return ''
}

function validateNameValue(value: string): string {
  const name = value.trim()
  if (!name) return '请输入数据集名称'
  if (name.length > 160) return '数据集名称不能超过 160 个字符'
  return ''
}

function validateSridValue(): string {
  // CrsSelect 自定义 SRID 输入无效时不会向上 emit：通过其稳定 data-* / is-error 标记补捉
  const host = crsWrapRef.value
  const root = host?.querySelector('[data-crs-select]')
  const customInvalid =
    Boolean(root) &&
    root?.getAttribute('data-crs-custom') === 'true' &&
    Boolean(root?.querySelector('.crs-summary.is-error'))
  if (customInvalid) {
    return '坐标系 SRID 无效：自定义 SRID 须为 2000–100000 的整数，请修正或切回标准坐标系'
  }
  if (!isValidSrid(srid.value)) {
    return '请选择坐标系 SRID（2000–100000 的整数，默认 EPSG:4490）'
  }
  return ''
}

function applySelectedFile(file: File | null): void {
  selectedFile.value = file
  validationError.value = ''
  cancelPendingValidation()
  if (!file) {
    fileError.value = ''
    if (nameAutoFilled.value) datasetName.value = ''
    return
  }
  fileError.value = validateFileValue(file)
  if (nameAutoFilled.value || !datasetName.value.trim()) {
    datasetName.value = deriveDatasetName(file.name)
    nameAutoFilled.value = true
    if (nameError.value) nameError.value = validateNameValue(datasetName.value)
  }
}

function onFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files && input.files.length > 0 ? input.files[0] : null
  applySelectedFile(file)
}

function openFilePicker(): void {
  fileInputRef.value?.click()
}

function onDragOver(): void {
  dragActive.value = true
}

function onDragLeave(event: DragEvent): void {
  const current = event.currentTarget as HTMLElement | null
  const related = event.relatedTarget as Node | null
  if (!current || !related || !current.contains(related)) dragActive.value = false
}

function onDrop(event: DragEvent): void {
  dragActive.value = false
  const files = event.dataTransfer?.files
  const file = files && files.length > 0 ? files[0] : null
  if (file) applySelectedFile(file)
}

function onDatasetNameInput(event: Event): void {
  const value = (event.target as HTMLInputElement).value
  datasetName.value = value
  nameAutoFilled.value = false
  validationError.value = ''
  if (nameError.value) nameError.value = validateNameValue(value)
}

function onDatasetNameBlur(): void {
  nameError.value = validateNameValue(datasetName.value)
}

// ---------------- 质检 ----------------
function validateUploadInputs(): boolean {
  fileError.value = validateFileValue(selectedFile.value)
  nameError.value = validateNameValue(datasetName.value)
  sridError.value = validateSridValue()
  return !fileError.value && !nameError.value && !sridError.value
}

function validateExistingInputs(): boolean {
  existingDatasetError.value = ''
  sridError.value = validateSridValue()
  if (selectedDatasetId.value === null) {
    existingDatasetError.value = '请先在上方列表中选择一个地质数据集'
  } else if (!selectedDataset.value) {
    existingDatasetError.value = `数据集 #${selectedDatasetId.value} 不在当前列表中，请刷新列表后重新选择`
  } else if (!selectedDataset.value.rawKey || !String(selectedDataset.value.rawKey).trim()) {
    existingDatasetError.value = `数据集 #${selectedDataset.value.id} 缺少原始钻孔文件（rawKey 为空），无法质检；请重新上传或选择其他数据集`
  }
  return !existingDatasetError.value && !sridError.value
}

async function runValidation(): Promise<void> {
  if (validating.value) return
  validationError.value = ''
  const sourceMode = mode.value
  const sourceOk =
    sourceMode === 'upload' ? validateUploadInputs() : validateExistingInputs()
  if (!sourceOk) return
  const sridNumber = Number(srid.value)
  if (!isValidSrid(sridNumber)) return
  const file = selectedFile.value
  const datasetId = selectedDatasetId.value
  if (sourceMode === 'upload' && !file) return
  if (sourceMode === 'existing' && datasetId === null) return

  const seq = ++validateSeq
  const signatureAtStart = currentSignature()
  validating.value = true
  try {
    const result =
      sourceMode === 'upload'
        ? await validateGeologyFile(file as File, sridNumber)
        : await validateGeologyDataset(datasetId as number, sridNumber)
    if (seq !== validateSeq) return
    validationResult.value = result
    validatedSignature.value = signatureAtStart
    if (signatureAtStart === currentSignature()) {
      step.value = 2
      await scrollTop()
    }
  } catch (err) {
    if (seq !== validateSeq) return
    validationError.value = `质检失败：${errorText(err, '请检查文件格式、坐标系 SRID 或稍后重试')}`
  } finally {
    if (seq === validateSeq) validating.value = false
  }
}

// ---------------- 步骤流转 ----------------
async function prevStep(): Promise<void> {
  if (step.value <= 1 || validating.value || submitting.value) return
  if (step.value === 4) submitError.value = ''
  step.value -= 1
  await scrollTop()
}

async function nextFromValidation(): Promise<void> {
  if (validating.value || validationBlocking.value) return
  step.value = 3
  if (schemes.value.length === 0 && !schemesLoading.value) void loadSchemes()
  await scrollTop()
}

// ---------------- 建模参数 ----------------
function clearParamsErrors(): void {
  for (const key of Object.keys(paramsErrors)) delete paramsErrors[key]
}

function setInterpolation(value: GeologyInterpolation): void {
  params.interpolation = value
}

function validateParams(): boolean {
  clearParamsErrors()
  let ok = true
  if (!INTERPOLATION_OPTIONS.some((option) => option.value === params.interpolation)) {
    paramsErrors.interpolation = '请选择插值算法：kriging（默认）/ rbf / idw'
    ok = false
  }
  const grid = params.gridSize
  if (grid === null || grid === undefined || !Number.isFinite(Number(grid))) {
    paramsErrors.gridSize = '请输入网格尺寸 gridSize（10–500 的整数）'
    ok = false
  } else if (!Number.isInteger(Number(grid))) {
    paramsErrors.gridSize = 'gridSize 须为整数（10–500）'
    ok = false
  } else if (Number(grid) < 10 || Number(grid) > 500) {
    paramsErrors.gridSize = 'gridSize 须在 10–500 之间'
    ok = false
  }
  const ratio = params.bufferRatio
  if (ratio === null || ratio === undefined || !Number.isFinite(Number(ratio))) {
    paramsErrors.bufferRatio = '请输入缓冲区比例 bufferRatio（0–1 之间的小数）'
    ok = false
  } else if (Number(ratio) < 0 || Number(ratio) > 1) {
    paramsErrors.bufferRatio = 'bufferRatio 须在 0–1 之间'
    ok = false
  }
  if (schemesLoading.value) {
    paramsErrors.schemeId = '配色方案仍在加载，请稍候再试'
    ok = false
  } else if (schemesError.value && schemes.value.length === 0) {
    paramsErrors.schemeId = '配色方案加载失败，请重试加载后再继续'
    ok = false
  } else if (schemes.value.length === 0) {
    paramsErrors.schemeId = '暂无可用配色方案，请先前往「配色贴图」创建或启用方案'
    ok = false
  } else if (
    params.schemeId === null ||
    !schemes.value.some((scheme) => scheme.id === params.schemeId)
  ) {
    paramsErrors.schemeId = '请选择配色方案'
    ok = false
  }
  return ok
}

async function nextFromParams(): Promise<void> {
  if (schemesLoading.value) return
  if (!validateParams()) return
  submitError.value = ''
  step.value = 4
  await scrollTop()
}

// ---------------- 提交 ----------------
function buildJobParams(sridNumber: number): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    srid: sridNumber,
    interpolation: params.interpolation,
    gridSize: Number(params.gridSize),
    bufferRatio: Number(params.bufferRatio),
  }
  if (params.schemeId !== null) payload.schemeId = Number(params.schemeId)
  return payload
}

async function submit(): Promise<void> {
  if (submitting.value) return
  const result = validationResult.value
  if (!result || validationStale.value) {
    submitError.value = '质检结果已失效：请返回第 1 步重新质检后再提交。'
    return
  }
  if (!result.valid || result.errors.length > 0) {
    submitError.value = '质检未通过：存在阻断性错误，无法提交建模任务；请修正后重新质检。'
    return
  }
  if (!validateParams()) {
    submitError.value = ''
    step.value = 3
    await scrollTop()
    return
  }
  const sourceMode = mode.value
  const sridNumber = isValidSrid(srid.value) ? srid.value : Number(result.srid ?? 0)
  if (!isValidSrid(sridNumber)) {
    submitError.value = '坐标系 SRID 无效，请返回第 1 步重新选择坐标系。'
    return
  }
  if (sourceMode === 'existing') {
    if (!selectedDataset.value) {
      submitError.value = '未找到所选地质数据集，请返回第 1 步重新选择。'
      return
    }
  } else if (!selectedFile.value) {
    submitError.value = '未找到已选钻孔文件，请返回第 1 步重新选择文件。'
    return
  }

  const jobParams = buildJobParams(sridNumber)
  const fileForUpload = selectedFile.value
  const fileNameForSuccess = fileForUpload ? fileForUpload.name : ''
  const nameForUpload = datasetName.value.trim()
  const cacheKeyNow = computeUploadCacheKey()

  submitting.value = true
  submitError.value = ''
  uploadPhase.value = 'idle'
  let phase: 'upload' | 'job' = 'job'
  try {
    let datasetId: number
    let datasetNameForSuccess: string
    if (sourceMode === 'upload') {
      const reusable = uploadedDatasetId.value !== null && uploadCacheKey.value === cacheKeyNow
      if (reusable && uploadedDatasetId.value !== null) {
        datasetId = uploadedDatasetId.value
        datasetNameForSuccess = uploadedDatasetName.value || nameForUpload
        uploadPhase.value = 'creating'
        uploadProgress.value = 100
      } else {
        phase = 'upload'
        uploadPhase.value = 'uploading'
        uploadProgress.value = 0
        const form = new FormData()
        form.append('name', nameForUpload)
        form.append('category', 'geology')
        form.append('file', fileForUpload as File)
        const uploaded = await uploadDataset(
          form,
          (percent) => {
            if (Number.isFinite(percent)) {
              uploadProgress.value = Math.max(0, Math.min(100, Math.round(percent)))
            }
          },
          linkedFolderId,
        )
        const uploadedId = Number(uploaded?.id)
        if (!uploaded || !Number.isFinite(uploadedId) || uploadedId <= 0) {
          throw new Error('上传接口未返回有效的数据集 ID，请稍后重试')
        }
        uploadedDatasetId.value = uploadedId
        uploadedDatasetName.value =
          uploaded.name && uploaded.name.trim() ? uploaded.name.trim() : nameForUpload
        uploadCacheKey.value = cacheKeyNow
        uploadProgress.value = 100
        uploadPhase.value = 'creating'
        datasetId = uploadedId
        datasetNameForSuccess = uploadedDatasetName.value
        phase = 'job'
      }
    } else {
      const dataset = selectedDataset.value
      if (!dataset) throw new Error('未选择已有地质数据集，请返回第 1 步重新选择')
      datasetId = dataset.id
      datasetNameForSuccess = dataset.name
    }

    phase = 'job'
    const payload: CreateJobRequest = {
      datasetId,
      jobType: JOB_TYPE,
      params: jobParams,
    }
    const job = await createJob(payload)
    const jobId = Number(job?.id)
    if (!job || !Number.isFinite(jobId) || jobId <= 0) {
      throw new Error('任务接口未返回有效的任务编号，请稍后重试')
    }
    const jobDatasetRaw = job.datasetId
    const jobDatasetId =
      jobDatasetRaw !== null && jobDatasetRaw !== undefined && Number.isFinite(Number(jobDatasetRaw))
        ? Number(jobDatasetRaw)
        : datasetId
    const jobQueue: JobQueue = job.queue === 'light' ? 'light' : 'heavy'
    const jobStatus: JobStatus = job.status || 'pending'
    uploadPhase.value = 'done'
    uploadProgress.value = 100
    submittedInfo.value = {
      jobId,
      datasetId: jobDatasetId,
      datasetName: datasetNameForSuccess || '地质数据集',
      jobType: job.jobType || JOB_TYPE,
      status: jobStatus,
      queue: jobQueue,
      heavy: jobQueue === 'heavy',
      sourceMode,
      fileName: fileNameForSuccess,
    }
    await scrollTop()
    message.success(`建模任务已提交（#${jobId}），已进入 ${jobQueue} 队列，可在任务中心查看进度`)
  } catch (err) {
    if (phase === 'upload') {
      uploadPhase.value = 'idle'
      uploadProgress.value = 0
      submitError.value = `上传钻孔文件失败：${errorText(err, '请检查文件与网络后重试')}`
    } else {
      uploadPhase.value = 'done'
      uploadProgress.value = 100
      const base = `建模任务提交失败：${errorText(err, '请稍后重试')}`
      const reuseId = canReuseUploaded.value ? uploadedDatasetId.value : null
      submitError.value =
        reuseId !== null
          ? `${base}。数据集 #${reuseId} 已创建成功，点击「重试提交任务」将直接提交建模任务，不会重复上传文件。`
          : base
    }
    if (!(err instanceof ApiError)) {
      message.error(
        phase === 'upload' ? '上传钻孔文件失败，请稍后重试' : '建模任务提交失败，请稍后重试',
        { duration: 4500, closable: true },
      )
    }
  } finally {
    submitting.value = false
  }
}

// ---------------- 模板下载与导航 ----------------
async function handleDownloadTemplate(format: GeologyTemplateFormat): Promise<void> {
  if (downloadingTemplate.value) return
  const option = TEMPLATE_OPTIONS.find((item) => item.format === format)
  downloadingTemplate.value = format
  templateError.value = ''
  templateSuccess.value = ''
  if (templateSuccessTimer !== null) {
    window.clearTimeout(templateSuccessTimer)
    templateSuccessTimer = null
  }
  try {
    await downloadGeologyTemplate(format)
    templateSuccess.value = `已触发下载 ${option?.label ?? format} 模板（borehole-template.${format}）`
    templateSuccessTimer = window.setTimeout(() => {
      templateSuccess.value = ''
      templateSuccessTimer = null
    }, 5000)
  } catch (err) {
    templateError.value = `模板下载失败：${errorText(err, '请检查网络后重试')}。可稍后再次点击下载。`
  } finally {
    downloadingTemplate.value = null
  }
}

async function goTemplates(): Promise<void> {
  if (submitting.value) return
  if (submittedInfo.value) await restartWizard()
  if (step.value !== 1) step.value = 1
  if (mode.value !== 'upload') switchMode('upload')
  await nextTick()
  const target = templatePanelRef.value
  if (target && typeof target.scrollIntoView === 'function') {
    target.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}

function goJobs(): void {
  const info = submittedInfo.value
  if (!info) return
  void router.push({ path: '/jobs', query: { datasetId: String(info.datasetId) } })
}

/** 在保持当前 datasetId / folderId 上下文的前提下进入工作区其他页签。 */
function goWorkspace(path: string): void {
  void router.push(geologyWorkspaceTarget(path, route.query))
}

function goDataset(): void {
  const info = submittedInfo.value
  if (!info) return
  void router.push({
    path: GEOLOGY_WORKSPACE_ROUTES.datasets,
    query: { datasetId: String(info.datasetId) },
  })
}

// ---------------- 重置 ----------------
function clearDatasetIdQuery(): void {
  const query = { ...route.query }
  if ('datasetId' in query) {
    delete query.datasetId
    void router.replace({ path: route.path, query })
  }
}

function resetAllState(): void {
  validateSeq += 1
  validating.value = false
  datasetsSeq += 1
  schemesSeq += 1
  step.value = 1
  submittedInfo.value = null
  // 文件源
  selectedFile.value = null
  datasetName.value = ''
  nameAutoFilled.value = true
  dragActive.value = false
  fileError.value = ''
  nameError.value = ''
  sridError.value = ''
  existingDatasetError.value = ''
  validationError.value = ''
  templateError.value = ''
  templateSuccess.value = ''
  if (templateSuccessTimer !== null) {
    window.clearTimeout(templateSuccessTimer)
    templateSuccessTimer = null
  }
  if (fileInputRef.value) fileInputRef.value.value = ''
  if (downloadingTemplate.value !== null) downloadingTemplate.value = null
  // 坐标系与已有数据集
  mode.value = 'upload'
  srid.value = SRID_DEFAULT
  selectedDatasetId.value = null
  pendingQueryDatasetId.value = null
  linkedDatasetMissingId.value = null
  // 质检
  validationResult.value = null
  validatedSignature.value = ''
  // 参数
  params.interpolation = 'kriging'
  params.gridSize = 100
  params.bufferRatio = 0.1
  params.schemeId = null
  clearParamsErrors()
  // 列表
  schemes.value = []
  schemesLoaded.value = false
  schemesError.value = ''
  schemesLoading.value = false
  datasets.value = []
  datasetsLoaded.value = false
  datasetsError.value = ''
  datasetsLoading.value = false
  // 提交
  submitting.value = false
  submitError.value = ''
  uploadPhase.value = 'idle'
  uploadProgress.value = 0
  uploadedDatasetId.value = null
  uploadedDatasetName.value = ''
  uploadCacheKey.value = ''
  clearDatasetIdQuery()
}

async function restartWizard(): Promise<void> {
  if (submitting.value) return
  resetAllState()
  await scrollTop()
  void loadDatasets()
  void loadSchemes()
}

// ---------------- 监听与生命周期 ----------------
watch(srid, () => {
  if (sridError.value) sridError.value = ''
  cancelPendingValidation()
})

watch(
  () => params.gridSize,
  () => {
    if (paramsErrors.gridSize) delete paramsErrors.gridSize
  },
)
watch(
  () => params.bufferRatio,
  () => {
    if (paramsErrors.bufferRatio) delete paramsErrors.bufferRatio
  },
)
watch(
  () => params.interpolation,
  () => {
    if (paramsErrors.interpolation) delete paramsErrors.interpolation
  },
)
watch(
  () => params.schemeId,
  () => {
    if (paramsErrors.schemeId) delete paramsErrors.schemeId
  },
)

watch(
  () => route.query.datasetId,
  (raw) => {
    const id = parseQueryDatasetId(raw)
    if (id === null) return
    pendingQueryDatasetId.value = id
    linkedDatasetMissingId.value = null
    mode.value = 'existing'
    selectedDatasetId.value = id
    existingDatasetError.value = ''
    validationError.value = ''
    cancelPendingValidation()
    const match = datasets.value.find((dataset) => dataset.id === id)
    if (match) {
      applyDatasetSrid(match)
      pendingQueryDatasetId.value = null
    } else {
      void loadDatasets()
    }
  },
)

onMounted(() => {
  if (linkedQueryId !== null) {
    mode.value = 'existing'
    selectedDatasetId.value = linkedQueryId
    pendingQueryDatasetId.value = linkedQueryId
  }
  void loadSchemes()
  void loadDatasets()
})

onBeforeUnmount(() => {
  validateSeq += 1
  datasetsSeq += 1
  schemesSeq += 1
  if (templateSuccessTimer !== null) {
    window.clearTimeout(templateSuccessTimer)
    templateSuccessTimer = null
  }
})
</script>

<template>
  <div
    class="geology-wizard mx-auto w-full max-w-4xl space-y-3"
    data-geology-wizard
    :data-wizard-mode="mode"
    :data-current-step="step"
    :data-validated="validationCurrent ? 'true' : 'false'"
    :data-validating="validating ? 'true' : 'false'"
    :data-submitting="submitting ? 'true' : 'false'"
  >
    <!-- 页面 Hero -->
    <section
      class="hud-card geo-card geo-hero gis-stagger-item overflow-hidden"
      style="--stagger-index: 0"
      aria-labelledby="geo-wizard-heading"
      data-tour="geo-hero"
    >
      <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
      <div class="relative flex flex-wrap items-start justify-between gap-3">
        <div class="flex min-w-0 items-start gap-3">
          <div class="geo-hero__icon" aria-hidden="true">
            <NIcon size="25"><LayersOutline /></NIcon>
          </div>
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2 font-mono-code text-[11px] tracking-[0.18em]">
              <span class="text-amber-300">Geology Studio</span>
              <span class="text-slate-600">/</span>
              <span class="text-slate-500">/datasets/geology/modeling</span>
              <span class="geo-version-tag">v1.10</span>
            </div>
            <h2 id="geo-wizard-heading" class="geo-hero__title">钻孔上传与地质建模</h2>
            <p class="geo-hero__desc">
              上传钻孔文件或选择已有地质数据集 → 质检（错误 / 告警 / 地层摘要）→ 配置插值、网格与配色方案 → 提交
              <code class="geo-inline-code">build_geology_model</code> heavy 任务，生成可在 Three.js / Cesium 中查看的三维地质模型。
            </p>
            <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono-code text-[10px] text-slate-500">
              <span><strong class="font-medium text-amber-300">04</strong> STEPS</span>
              <span><strong class="font-medium text-amber-300">01</strong> VALIDATE</span>
              <span><strong class="font-medium text-amber-300">01</strong> HEAVY JOB</span>
              <span>模板：ZIP 双表 / XLSX 双表 / CSV 单表</span>
            </div>
          </div>
        </div>
      </div>

      <div
        class="mt-3 flex flex-wrap items-center gap-2 border-t border-cyan-500/10 pt-3"
        role="navigation"
        aria-label="地质建模快捷入口"
      >
        <NButton size="small" secondary data-header-link="templates" :disabled="submitting" @click="goTemplates">
          <template #icon><NIcon><DownloadOutline /></NIcon></template>
          模板下载
        </NButton>
        <NButton
          size="small"
          secondary
          data-header-link="styles"
          @click="goWorkspace(GEOLOGY_WORKSPACE_ROUTES.styles)"
        >
          <template #icon><NIcon><ColorPaletteOutline /></NIcon></template>
          配色贴图
        </NButton>
        <NButton
          size="small"
          secondary
          data-header-link="datasets"
          @click="goWorkspace(GEOLOGY_WORKSPACE_ROUTES.datasets)"
        >
          <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
          地质模型数据集
        </NButton>
        <span class="ml-auto hidden font-mono-code text-[10px] uppercase tracking-[0.14em] text-slate-500 sm:inline">
          upload / dataset → validate → params → build
        </span>
      </div>
    </section>

    <!-- 向导主体 -->
    <section
      class="hud-card geo-card geo-main gis-stagger-item"
      style="--stagger-index: 1"
      :aria-busy="validating || submitting ? 'true' : 'false'"
      data-tour="geo-main"
    >
      <GeologyWizardStepBar :current="step" :all-done="submittedInfo !== null" />
      <div class="geo-divider" role="presentation" />

      <Transition name="gis-panel" mode="out-in">
      <!-- 提交成功 -->
      <GeologyWizardSuccess
        v-if="submittedInfo"
        key="wizard-success"
        :job-id="submittedInfo.jobId"
        :dataset-id="submittedInfo.datasetId"
        :dataset-name="submittedInfo.datasetName"
        :job-type="submittedInfo.jobType"
        :status="submittedInfo.status"
        :queue="submittedInfo.queue"
        :heavy="submittedInfo.heavy"
        :source-mode="submittedInfo.sourceMode"
        :file-name="submittedInfo.fileName"
        @go-jobs="goJobs"
        @go-dataset="goDataset"
        @restart="restartWizard"
      />

      <!-- ================= 第 1 步：数据源与坐标系 ================= -->
      <div v-else-if="step === 1" key="wizard-step-1" class="geo-step-panel" data-wizard-step="1">
        <div class="geo-step-head">
          <div class="min-w-0">
            <div class="geo-kicker">Step 01 / 04 · 数据源</div>
            <h3 class="geo-step-title">数据源与坐标系</h3>
            <p class="geo-step-desc">
              上传钻孔文件或复用已入库的地质数据集，并显式指定钻孔坐标所属的 EPSG SRID；点击「解析并质检」/「质检已有数据集」查看质检结果。质检不会创建数据集或提交任务。
            </p>
          </div>
          <div
            class="geo-mode-switch"
            role="radiogroup"
            aria-label="数据源模式"
            data-tour="geo-mode-switch"
          >
            <button
              type="button"
              role="radio"
              :aria-checked="mode === 'upload' ? 'true' : 'false'"
              class="geo-mode-btn"
              :class="{ 'is-active': mode === 'upload' }"
              data-mode-tab="upload"
              data-mode-switch="upload"
              @click="switchMode('upload')"
            >
              <NIcon size="14"><CloudUploadOutline /></NIcon>
              上传钻孔文件
            </button>
            <button
              type="button"
              role="radio"
              :aria-checked="mode === 'existing' ? 'true' : 'false'"
              class="geo-mode-btn"
              :class="{ 'is-active': mode === 'existing' }"
              data-mode-tab="existing"
              data-mode-switch="existing"
              @click="switchMode('existing')"
            >
              <NIcon size="14"><FolderOpenOutline /></NIcon>
              选择已有地质数据集
            </button>
          </div>
        </div>

        <Transition name="gis-tab-fade" mode="out-in">
        <!-- 1A：上传钻孔文件 -->
        <div v-if="mode === 'upload'" key="mode-upload" class="mt-4 space-y-4" data-mode-panel="upload" data-upload-panel>
          <!-- 模板下载 -->
          <section
            id="geology-template-panel"
            ref="templatePanelRef"
            class="geo-subcard"
            data-template-panel
            aria-labelledby="geo-template-title"
          >
            <div class="flex flex-wrap items-start justify-between gap-2.5">
              <div class="min-w-0 flex-1 basis-[260px]">
                <h4 id="geo-template-title" class="geo-subtitle">
                  <NIcon size="15"><DocumentTextOutline /></NIcon>
                  标准钻孔模板
                  <span class="geo-code">.zip / .xlsx / .csv</span>
                </h4>
                <p class="geo-subhint">
                  支持三种格式：<strong>ZIP 双表</strong>（collar 钻孔表 + strata 分层表）、<strong>XLSX 双表</strong>（collar / strata 两个 Sheet）、<strong>CSV 单表</strong>（每行一条分层记录，含孔口信息）。模板为原始二进制文件，请保留标准表头字段名后再填写。
                </p>
              </div>
              <div class="flex flex-wrap items-center gap-2" role="group" aria-label="下载标准钻孔模板">
                <NButton
                  v-for="tpl in TEMPLATE_OPTIONS"
                  :key="tpl.format"
                  size="small"
                  secondary
                  :loading="downloadingTemplate === tpl.format"
                  :disabled="downloadingTemplate !== null && downloadingTemplate !== tpl.format"
                  :data-template-format="tpl.format"
                  :aria-label="`下载 ${tpl.label} 模板（.${tpl.format}）`"
                  @click="handleDownloadTemplate(tpl.format)"
                >
                  <template #icon><NIcon><DownloadOutline /></NIcon></template>
                  {{ tpl.label }}
                </NButton>
              </div>
            </div>
            <Transition name="gis-disclosure" mode="out-in">
              <p v-if="templateError" key="tpl-err" class="geo-inline-error mt-2" role="alert" data-template-error>
                <NIcon size="13"><WarningOutline /></NIcon><span>{{ templateError }}</span>
              </p>
              <p v-else-if="templateSuccess" key="tpl-ok" class="geo-inline-ok mt-2" role="status" data-template-success>
                <NIcon size="13"><CheckmarkCircleOutline /></NIcon><span>{{ templateSuccess }}</span>
              </p>
            </Transition>
            <div class="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10.5px] text-slate-500">
              <span>ZIP 双表：collar + strata</span>
              <span class="text-slate-600">·</span>
              <span>XLSX 双表：双 Sheet</span>
              <span class="text-slate-600">·</span>
              <span>CSV 单表：扁平分层</span>
              <span class="text-slate-600">·</span>
              <span>下载后替换示例行再上传</span>
            </div>
          </section>

          <!-- 钻孔文件 -->
          <section class="geo-subcard" aria-labelledby="geo-upload-file-label">
            <div class="geo-field-head">
              <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                <label id="geo-upload-file-label" for="geo-upload-file" class="geo-label mb-0">
                  钻孔文件 <span class="geo-req" aria-hidden="true">*</span>
                </label>
                <span class="geo-field-hint">接受 .zip / .xlsx / .csv，单文件 ≤ 100MB</span>
              </div>
              <span class="font-mono-code text-[9.5px] uppercase tracking-[0.12em] text-slate-500">file</span>
            </div>
            <input
              id="geo-upload-file"
              ref="fileInputRef"
              type="file"
              class="geo-file-native"
              accept=".zip,.xlsx,.csv"
              data-geology-file-input
              aria-label="选择钻孔文件（.zip / .xlsx / .csv）"
              @change="onFileInputChange"
            />
            <div
              class="geo-dropzone"
              :class="{
                'is-dragging': dragActive,
                'is-invalid': !!fileError,
                'has-file': !!selectedFile,
              }"
              data-dropzone
              @click="openFilePicker"
              @dragover.prevent="onDragOver"
              @dragenter.prevent="onDragOver"
              @dragleave.prevent="onDragLeave"
              @drop.prevent="onDrop"
            >
              <div class="geo-dropzone__icon" aria-hidden="true">
                <NIcon size="21"><CloudUploadOutline /></NIcon>
              </div>
              <div class="geo-dropzone__body">
                <template v-if="selectedFile">
                  <div class="geo-dropzone__title break-all">{{ selectedFile.name }}</div>
                  <div class="geo-dropzone__hint flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="geo-chip">{{ fileFormatLabel(selectedFile.name) }}</span>
                    <span>{{ formatBytes(selectedFile.size) }}</span>
                    <span class="text-slate-600">·</span>
                    <span>已选文件；点击可更换，或拖入新文件覆盖</span>
                  </div>
                </template>
                <template v-else>
                  <div class="geo-dropzone__title">点击选择钻孔文件，或将文件拖拽到此处</div>
                  <div class="geo-dropzone__hint">
                    支持 .zip（collar + strata 双表）/ .xlsx（双 Sheet）/ .csv（单表）；单文件不超过 100MB
                  </div>
                </template>
              </div>
              <NButton size="small" secondary class="shrink-0" data-pick-file @click.stop="openFilePicker">
                <template #icon><NIcon><DocumentTextOutline /></NIcon></template>
                {{ selectedFile ? '更换文件' : '选择文件' }}
              </NButton>
            </div>
            <p v-if="fileError" class="geo-inline-error mt-2" role="alert" data-field-error="file">
              <NIcon size="13"><WarningOutline /></NIcon><span>{{ fileError }}</span>
            </p>
            <p v-else class="geo-field-foot mt-2">
              质检由 <code class="geo-code">POST /api/v1/admin/geology/validate</code>（multipart：<code class="geo-code">file</code> +
              <code class="geo-code">srid</code>）完成，仅解析不创建数据集；提交建模时才上传入库（自动提交 <code class="geo-code">probe</code> 探测任务）。
            </p>
          </section>

          <!-- 数据集名称 + 坐标系 -->
          <section class="geo-subcard">
            <div class="grid grid-cols-1 gap-x-4 gap-y-4 md:grid-cols-2">
              <div class="geo-field">
                <label for="geo-dataset-name" class="geo-label">
                  数据集名称 dataset name <span class="geo-req" aria-hidden="true">*</span>
                </label>
                <input
                  id="geo-dataset-name"
                  :value="datasetName"
                  type="text"
                  class="geo-input"
                  maxlength="160"
                  autocomplete="off"
                  spellcheck="false"
                  placeholder="选取文件后自动填入文件名，可修改；例如：XX 项目钻孔数据"
                  data-geology-dataset-name
                  :aria-invalid="nameError ? 'true' : 'false'"
                  aria-describedby="geo-dataset-name-foot"
                  @input="onDatasetNameInput"
                  @blur="onDatasetNameBlur"
                />
                <p v-if="nameError" id="geo-dataset-name-foot" class="geo-inline-error" role="alert" data-field-error="name">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ nameError }}</span>
                </p>
                <div v-else id="geo-dataset-name-foot" class="flex items-start justify-between gap-2">
                  <p class="geo-field-foot">自动取自文件名（去掉扩展名），可修改；必填，最多 160 个字符。</p>
                  <span class="shrink-0 font-mono-code text-[10px] text-slate-500" data-name-counter>
                    {{ datasetName.trim().length }}/160
                  </span>
                </div>
              </div>
              <div class="geo-field">
                <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                  <span class="geo-label">坐标系 SRID <span class="geo-req" aria-hidden="true">*</span></span>
                  <span class="geo-field-hint">显式 SRID · 2000–100000 · 默认 4490</span>
                </div>
                <div ref="crsWrapRef" class="min-w-0" :data-geology-srid="srid ?? ''" :data-srid="srid ?? ''">
                  <CrsSelect v-model="srid" :allow-custom="true" label="钻孔坐标系 SRID" @change="handleSridChange" />
                </div>
                <p v-if="sridError" class="geo-inline-error" role="alert" data-field-error="srid">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ sridError }}</span>
                </p>
                <p v-else class="geo-field-foot">
                  缺省 EPSG:4490（CGCS2000 地理坐标系）；显式 SRID 用于解析钻孔坐标（collar 的 X / Y 与高程），不做隐式猜测。可搜索目录或自定义 2000–100000 的整数。
                </p>
              </div>
            </div>
          </section>
        </div>

        <!-- 1B：选择已有地质数据集 -->
        <div v-else key="mode-existing" class="mt-4 space-y-4" data-mode-panel="existing" data-existing-panel>
          <section class="geo-subcard" aria-labelledby="geo-existing-dataset-label">
            <div class="flex flex-wrap items-start justify-between gap-2">
              <div class="min-w-0 flex-1 basis-[260px]">
                <h4 id="geo-existing-dataset-label" class="geo-subtitle">
                  <NIcon size="15"><FolderOpenOutline /></NIcon>
                  选择已有地质数据集
                  <span class="geo-code">category = geology</span>
                </h4>
                <p class="geo-subhint">
                  不限制数据集状态：<strong>ready / processing / failed</strong> 均可选择（建模只读取其原始钻孔文件 rawKey）。选中后默认使用数据集记录的 SRID；未记录或无效时回退 EPSG:4490，可手动调整。
                </p>
              </div>
              <NButton
                size="tiny"
                secondary
                :loading="datasetsLoading"
                data-refresh-datasets
                aria-label="刷新地质数据集列表"
                @click="loadDatasets()"
              >
                <template #icon><NIcon><RefreshOutline /></NIcon></template>
                刷新列表
              </NButton>
            </div>

            <NAlert v-if="linkedDatasetMissingId !== null" type="warning" class="mt-3" :show-icon="true" data-linked-missing>
              <div class="text-xs leading-relaxed">
                链接指向的数据集 <code class="font-mono-code">#{{ linkedDatasetMissingId }}</code> 不在当前地质数据集列表中（可能已删除、无权限或不属于 geology 类别）；请从下方列表重新选择，或切换到「上传钻孔文件」新建数据集。
              </div>
            </NAlert>

            <NAlert v-if="datasetsError" type="warning" class="mt-3" :show-icon="true" data-datasets-error>
              <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span class="min-w-0 break-words">{{ datasetsError }}</span>
                <NButton size="tiny" secondary :loading="datasetsLoading" @click="loadDatasets()">重新加载</NButton>
              </div>
            </NAlert>

            <div
              v-if="datasetsLoading && !datasetsLoaded"
              class="flex items-center justify-center gap-2 py-9 text-[11px] text-slate-400"
              role="status"
              data-datasets-loading
            >
              <NSpin size="small" /> 正在加载地质数据集…
            </div>

            <div v-else-if="!datasetsError && datasetsLoaded && datasets.length === 0" class="geo-empty mt-3" data-datasets-empty>
              <EmptyState
                text="暂无可用的地质数据集"
                hint="切换到「上传钻孔文件」新建，或前往「地质模型数据集」上传/入库后的数据。"
              />
              <div class="flex flex-wrap justify-center gap-2 pb-1">
                <NButton size="small" type="primary" data-empty-upload @click="switchMode('upload')">
                  <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
                  上传钻孔文件
                </NButton>
                <NButton size="small" secondary @click="goWorkspace(GEOLOGY_WORKSPACE_ROUTES.datasets)">
                  <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
                  前往地质模型数据集
                </NButton>
              </div>
            </div>

            <div
              v-else-if="datasets.length > 0"
              class="geo-dataset-list mt-3"
              :class="{ 'is-refreshing': datasetsLoading }"
              role="radiogroup"
              aria-label="选择已有地质数据集"
              data-dataset-list
            >
              <button
                v-for="dataset in datasets"
                :key="dataset.id"
                type="button"
                role="radio"
                :aria-checked="selectedDatasetId === dataset.id ? 'true' : 'false'"
                :data-source-id="dataset.id"
                :data-dataset-id="dataset.id"
                :data-geology-dataset-option="dataset.id"
                :data-dataset-status="dataset.status"
                class="geo-dataset-option"
                :class="{ 'is-selected': selectedDatasetId === dataset.id }"
                @click="selectExistingDataset(dataset)"
              >
                <span class="geo-radio-dot" :class="{ 'is-selected': selectedDatasetId === dataset.id }" aria-hidden="true">
                  <NIcon v-if="selectedDatasetId === dataset.id" size="13"><CheckmarkOutline /></NIcon>
                </span>
                <span class="min-w-0 flex-1 text-left">
                  <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="geo-dataset-name">{{ dataset.name || '未命名数据集' }}</span>
                    <span class="font-mono-code text-[10.5px] text-slate-500">#{{ dataset.id }}</span>
                    <StatusBadge kind="datasetStatus" :value="dataset.status" />
                    <span v-if="!dataset.rawKey" class="geo-chip geo-chip--warn">缺少 rawKey</span>
                  </span>
                  <span class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-slate-500">
                    <span class="font-mono-code">EPSG:{{ dataset.srid ?? '—' }}</span>
                    <span v-if="dataset.crsName" class="break-all">· {{ dataset.crsName }}</span>
                    <span v-if="dataset.createdAt">· {{ formatDateTime(dataset.createdAt) }}</span>
                    <span v-if="dataset.fileSizeBytes">· {{ formatBytes(dataset.fileSizeBytes) }}</span>
                  </span>
                </span>
              </button>
            </div>

            <div
              v-if="datasetsLoaded && datasets.length > 0"
              class="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[10.5px] text-slate-500"
            >
              <span>共 {{ datasets.length }} 个地质数据集（最多展示前 100 条）；rawKey 为空的数据集无法用于建模。</span>
              <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-600">any status · rawKey required</span>
            </div>

            <p v-if="existingDatasetError" class="geo-inline-error mt-2" role="alert" data-field-error="dataset">
              <NIcon size="13"><WarningOutline /></NIcon><span>{{ existingDatasetError }}</span>
            </p>
          </section>

          <section class="geo-subcard">
            <div class="grid grid-cols-1 gap-x-4 gap-y-4 md:grid-cols-2">
              <div class="geo-field">
                <span class="geo-label">已选数据集</span>
                <div class="geo-readonly" data-selected-dataset-name>
                  <template v-if="selectedDataset">
                    <NIcon class="shrink-0 text-cyan-300"><CheckmarkCircleOutline /></NIcon>
                    <span class="min-w-0 break-all">{{ selectedDataset.name || '未命名数据集' }}</span>
                    <span class="shrink-0 font-mono-code text-[10.5px] text-slate-500">#{{ selectedDataset.id }}</span>
                  </template>
                  <template v-else>
                    <NIcon class="shrink-0 text-slate-500"><InformationCircleOutline /></NIcon>
                    <span class="text-slate-500">尚未选择数据集，请在上方列表中点选。</span>
                  </template>
                </div>
                <p v-if="selectedDataset && !selectedDataset.rawKey" class="geo-inline-error" role="alert">
                  <NIcon size="13"><WarningOutline /></NIcon>
                  <span>该数据集缺少原始钻孔文件（rawKey 为空），无法用于质检与建模。</span>
                </p>
                <p v-else class="geo-field-foot">
                  不限制状态；质检通过后将基于该数据集的原始文件建模，产物写回同一条地质数据集记录。
                </p>
              </div>
              <div class="geo-field">
                <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                  <span class="geo-label">坐标系 SRID <span class="geo-req" aria-hidden="true">*</span></span>
                  <span class="geo-field-hint">默认取数据集 SRID，缺省 4490</span>
                </div>
                <div ref="crsWrapRef" class="min-w-0" :data-geology-srid="srid ?? ''" :data-srid="srid ?? ''">
                  <CrsSelect v-model="srid" :allow-custom="true" label="钻孔坐标系 SRID" @change="handleSridChange" />
                </div>
                <p v-if="sridError" class="geo-inline-error" role="alert" data-field-error="srid">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ sridError }}</span>
                </p>
                <p v-else class="geo-field-foot">
                  选中数据集后自动填入 dataset.srid（为空或无效时回退 4490）；如数据实际坐标系不同，可在此显式调整（2000–100000 的整数）。
                </p>
              </div>
            </div>
          </section>
        </div>

        <!-- 第 1 步底部：质检错误 / 失效提示 / 操作 -->
        </Transition>

        <Transition name="gis-disclosure">
          <div v-if="validationError || (validationResult && validationStale)" class="mt-4 space-y-3">
            <NAlert v-if="validationError" type="error" :show-icon="true" data-wizard-error data-validate-error>
              <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span class="min-w-0 break-words">{{ validationError }}</span>
                <NButton size="tiny" secondary :loading="validating" @click="runValidation">重试质检</NButton>
              </div>
            </NAlert>
            <NAlert v-if="validationResult && validationStale" type="warning" :show-icon="true" data-validation-notice>
              <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span class="min-w-0 break-words">
                  数据源或坐标系已变更，上次质检结果已失效；请重新点击「{{ mode === 'upload' ? '解析并质检' : '质检已有数据集' }}」。
                </span>
                <NButton size="tiny" secondary :loading="validating" @click="runValidation">重新质检</NButton>
              </div>
            </NAlert>
          </div>
        </Transition>

        <div class="geo-actions">
          <div class="geo-actions__hint">
            <template v-if="mode === 'upload'">
              质检仅解析文件并返回错误、告警与地层摘要，不创建数据集；提交建模时才上传入库并自动提交 <code class="geo-code">probe</code> 任务。
            </template>
            <template v-else>
              质检仅读取数据集原始文件并返回错误、告警与地层摘要，不修改数据集、不提交任务；提交建模时直接以 datasetId 创建建模任务。
            </template>
          </div>
          <NSpace class="geo-actions__btns" :size="8" align="center" wrap>
            <NButton
              type="primary"
              class="kinetic-sheen"
              :loading="validating"
              :disabled="validating"
              data-validate-btn
              data-revalidate-btn
              @click="runValidation"
            >
              <template #icon><NIcon v-if="!validating"><ShieldCheckmarkOutline /></NIcon></template>
              {{ validating ? '正在质检…' : mode === 'upload' ? '解析并质检' : '质检已有数据集' }}
            </NButton>
          </NSpace>
        </div>
      </div>

      <!-- ================= 第 2 步：质检结果 ================= -->
      <div
        v-else-if="step === 2 && validationResult"
        key="wizard-step-2"
        class="geo-step-panel"
        data-wizard-step="2"
        :data-validation-status="validationPassed ? 'valid' : 'invalid'"
      >
        <div class="geo-step-head">
          <div class="min-w-0">
            <div class="geo-kicker">Step 02 / 04 · 质检</div>
            <h3 class="geo-step-title">质检结果</h3>
            <p class="geo-step-desc">
              已对
              <template v-if="mode === 'upload'">
                钻孔文件 <code>{{ selectedFile?.name ?? '—' }}</code>
              </template>
              <template v-else>
                地质数据集 <code>#{{ selectedDatasetId ?? '—' }}</code>
                <template v-if="selectedDataset?.name">（{{ selectedDataset.name }}）</template>
              </template>
              完成解析质检（显式坐标系 EPSG:{{ summaryStats.srid }}）；请确认错误、告警与地层摘要，错误清零后方可进入建模参数。
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <span
              class="geo-status-pill"
              :class="validationPassed ? 'is-ok' : 'is-bad'"
              data-validation-badge
              role="status"
            >
              <NIcon size="15">
                <CheckmarkCircleOutline v-if="validationPassed" />
                <CloseCircleOutline v-else />
              </NIcon>
              {{ validationPassed ? '质检通过' : '质检未通过' }}
            </span>
            <NTag v-if="validationStale" size="small" type="warning" :bordered="false" round data-validation-stale-tag>
              结果已过期
            </NTag>
          </div>
        </div>

        <NAlert v-if="validationStale" type="warning" :show-icon="true" class="mt-3" data-validation-stale>
          <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span class="min-w-0 break-words">数据源或坐标系在质检后已变更，当前结果已失效；请重新质检后再进入建模参数。</span>
            <NButton size="tiny" secondary :loading="validating" @click="runValidation">重新质检</NButton>
          </div>
        </NAlert>

        <NAlert v-if="validationError" type="error" :show-icon="true" class="mt-3" data-wizard-error data-validation-error>
          <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span class="min-w-0 break-words">{{ validationError }}</span>
            <NButton size="tiny" secondary :loading="validating" @click="runValidation">重试质检</NButton>
          </div>
        </NAlert>

        <NAlert
          v-if="!validationStale && !validationPassed && resultErrors.length === 0"
          type="error"
          :show-icon="true"
          class="mt-3"
          data-validation-blocked
        >
          <span class="text-xs">质检未通过：后端判定数据无效但未返回具体错误明细，请检查源文件后重新质检。</span>
        </NAlert>

        <!-- 汇总指标 -->
        <div class="geo-metrics mt-4" data-validation-summary>
          <div class="geo-metric" data-summary-boreholes>
            <span class="geo-metric__label">钻孔数</span>
            <span class="geo-metric__value is-accent">{{ summaryStats.boreholeCount }}</span>
            <span class="geo-metric__code">boreholeCount</span>
          </div>
          <div class="geo-metric" data-summary-strata-rows>
            <span class="geo-metric__label">分层记录</span>
            <span class="geo-metric__value">{{ summaryStats.strataRowCount }}</span>
            <span class="geo-metric__code">strataRowCount</span>
          </div>
          <div class="geo-metric" data-summary-strata-count>
            <span class="geo-metric__label">地层类型</span>
            <span class="geo-metric__value">{{ summaryStats.stratumCount }}</span>
            <span class="geo-metric__code">stratumCount</span>
          </div>
          <div class="geo-metric" data-summary-format>
            <span class="geo-metric__label">数据格式</span>
            <span class="geo-metric__value is-text">{{ summaryStats.formatShort }}</span>
            <span class="geo-metric__code">sourceFormat · {{ summaryStats.formatRaw }}</span>
          </div>
        </div>

        <!-- 坐标系 / 高程 / 坐标范围 / 最大孔深 -->
        <div class="geo-info-grid mt-2.5">
          <div class="geo-info-card" data-summary-crs>
            <div class="geo-info-card__label">坐标系 CRS</div>
            <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
              <span class="font-mono-code text-sm font-semibold text-cyan-300" data-summary-epsg>EPSG:{{ summaryStats.srid }}</span>
              <span class="break-all text-xs text-slate-200">{{ summaryStats.crsName || '后端未返回坐标系名称' }}</span>
            </div>
            <div class="mt-1 text-[10.5px] leading-relaxed text-slate-500">
              质检按显式 SRID {{ srid ?? '—' }} 解析；crsName 来自质检响应（原始坐标未做重投影）。
            </div>
          </div>
          <div class="geo-info-card" data-summary-elevation>
            <div class="geo-info-card__label">高程范围（m）</div>
            <div class="mt-1.5 font-mono-code text-sm font-semibold text-slate-100" data-summary-elevation-value>
              {{ summaryStats.elevationRange }}
            </div>
            <div class="mt-1 text-[10.5px] leading-relaxed text-slate-500">
              minElevation ~ maxElevation（孔口高程，单位米）
            </div>
          </div>
          <div class="geo-info-card" data-summary-depth>
            <div class="geo-info-card__label">最大孔深（m）</div>
            <div class="mt-1.5 font-mono-code text-sm font-semibold text-slate-100" data-summary-depth-value>
              {{ summaryStats.maxDepth }}
            </div>
            <div class="mt-1 text-[10.5px] leading-relaxed text-slate-500">
              maxDepth · 分层最大底深；用于约束建模深度与缓冲范围
            </div>
          </div>
          <div class="geo-info-card" data-summary-bounds>
            <div class="geo-info-card__label">坐标范围（源 SRID）</div>
            <dl class="mt-1.5 space-y-1 font-mono-code text-[11.5px]">
              <div class="flex flex-wrap items-baseline gap-x-1.5">
                <dt class="shrink-0 text-slate-500">X</dt>
                <dd class="m-0 min-w-0 break-all text-slate-200" data-bounds-x>
                  {{ summaryStats.minX }} → {{ summaryStats.maxX }}
                </dd>
              </div>
              <div class="flex flex-wrap items-baseline gap-x-1.5">
                <dt class="shrink-0 text-slate-500">Y</dt>
                <dd class="m-0 min-w-0 break-all text-slate-200" data-bounds-y>
                  {{ summaryStats.minY }} → {{ summaryStats.maxY }}
                </dd>
              </div>
            </dl>
            <div class="mt-1 text-[10.5px] leading-relaxed text-slate-500">
              minX..maxX / minY..maxY（来源 SRID 原值）
            </div>
          </div>
        </div>

        <!-- 错误与告警 -->
        <GeologyWizardIssueList v-if="resultErrors.length > 0" class="mt-4" tone="error" :issues="resultErrors" />
        <GeologyWizardIssueList v-if="resultWarnings.length > 0" class="mt-3" tone="warning" :issues="resultWarnings" />
        <div
          v-if="resultErrors.length === 0 && resultWarnings.length === 0"
          class="geo-clean mt-4"
          data-validation-clean
          role="status"
        >
          <NIcon size="15"><CheckmarkCircleOutline /></NIcon>
          <span>未发现错误或告警；数据可进入建模参数配置。</span>
        </div>

        <!-- 地层摘要 -->
        <GeologyWizardStrataTable class="mt-4" :rows="validationResult.strataSummary ?? []" />

        <div class="geo-actions">
          <div class="geo-actions__hint">
            <template v-if="validationStale">结果已过期：请重新质检或返回第 1 步调整数据源 / 坐标系。</template>
            <template v-else-if="!validationPassed">
              存在阻断性错误或后端判定无效：修正源数据后重新质检，错误清零前无法进入建模参数。
            </template>
            <template v-else>
              告警不阻断流程（共 {{ resultWarnings.length }} 条）；确认无误后进入建模参数。
            </template>
          </div>
          <NSpace class="geo-actions__btns" :size="8" align="center" wrap>
            <NButton secondary :disabled="validating" data-wizard-prev @click="prevStep">
              <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
              上一步
            </NButton>
            <NButton
              secondary
              :loading="validating"
              :disabled="validating"
              data-revalidate-btn
              data-validate-btn
              @click="runValidation"
            >
              <template #icon><NIcon v-if="!validating"><RefreshOutline /></NIcon></template>
              {{ validating ? '质检中…' : '重新质检' }}
            </NButton>
            <NButton
              type="primary"
              :disabled="validationBlocking || validating"
              data-wizard-next
              @click="nextFromValidation"
            >
              下一步：建模参数
              <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
            </NButton>
          </NSpace>
        </div>
      </div>

      <!-- ================= 第 3 步：建模参数 ================= -->
      <div
        v-else-if="step === 3"
        key="wizard-step-3"
        class="geo-step-panel"
        data-wizard-step="3"
        :data-scheme-id="params.schemeId ?? ''"
      >
        <div class="geo-step-head">
          <div class="min-w-0">
            <div class="geo-kicker">Step 03 / 04 · 参数</div>
            <h3 class="geo-step-title">建模参数</h3>
            <p class="geo-step-desc">
              选择插值算法与网格分辨率，绑定配色方案；参数将作为 <code>build_geology_model</code> 的 <code>params</code> 提交并进入 heavy 队列。默认值适用于多数场景，可按钻孔密度与出图精度调整。
            </p>
          </div>
          <div class="geo-source-pill" data-param-source-summary>
            <span class="text-slate-500">质检源</span>
            <span class="font-mono-code text-[11px] text-cyan-200">EPSG:{{ summaryStats.srid }}</span>
            <span class="text-slate-600">·</span>
            <span>{{ summaryStats.boreholeCount }} 钻孔</span>
            <span class="text-slate-600">·</span>
            <span>{{ summaryStats.stratumCount }} 地层</span>
            <span class="text-slate-600">·</span>
            <span>{{ summaryStats.formatShort }}</span>
          </div>
        </div>

        <div class="mt-4 space-y-3.5">
          <!-- 插值算法 -->
          <section class="geo-subcard">
            <div class="geo-field-head">
              <div class="min-w-0">
                <h4 class="geo-subtitle">
                  插值算法
                  <code class="geo-code">interpolation</code>
                  <span class="geo-req" aria-hidden="true">*</span>
                </h4>
                <p class="geo-subhint">决定钻孔之间地层曲面的空间插值方式；默认克里金（kriging），可切换径向基或反距离加权。</p>
              </div>
            </div>
            <div
              class="geo-radio-grid"
              role="radiogroup"
              aria-label="插值算法 interpolation"
              data-param="interpolation"
            >
              <label
                v-for="option in INTERPOLATION_OPTIONS"
                :key="option.value"
                class="geo-radio-card"
                :class="{
                  'is-selected': params.interpolation === option.value,
                  'is-invalid': !!paramsErrors.interpolation,
                }"
                :data-param-option="option.value"
                :data-selected="params.interpolation === option.value ? 'true' : 'false'"
              >
                <input
                  type="radio"
                  name="geology-interpolation"
                  class="geo-radio-input"
                  :value="option.value"
                  :checked="params.interpolation === option.value"
                  :data-interpolation-option="option.value"
                  @change="setInterpolation(option.value)"
                />
                <span class="min-w-0">
                  <span class="geo-radio-card__title">
                    {{ option.label }}
                    <code class="font-mono-code text-[10px] font-normal text-slate-500">{{ option.value }}</code>
                    <span v-if="option.value === 'kriging'" class="geo-chip geo-chip--accent">默认</span>
                  </span>
                  <span class="geo-radio-card__hint">{{ option.hint }}</span>
                </span>
              </label>
            </div>
            <p v-if="paramsErrors.interpolation" class="geo-inline-error mt-2" role="alert" data-param-error="interpolation">
              <NIcon size="13"><WarningOutline /></NIcon><span>{{ paramsErrors.interpolation }}</span>
            </p>
          </section>

          <!-- 网格尺寸 / 缓冲比例 -->
          <section class="geo-subcard">
            <div class="grid grid-cols-1 gap-x-4 gap-y-4 sm:grid-cols-2">
              <div class="geo-field">
                <label for="geo-grid-size" class="geo-label">
                  网格尺寸 gridSize <span class="geo-req" aria-hidden="true">*</span>
                </label>
                <NInputNumber
                  v-model:value="params.gridSize"
                  class="w-full"
                  :step="1"
                  :show-button="true"
                  placeholder="100"
                  :input-props="{ id: 'geo-grid-size' }"
                  :status="paramsErrors.gridSize ? 'error' : undefined"
                  data-param="gridSize"
                />
                <p v-if="paramsErrors.gridSize" class="geo-inline-error" role="alert" data-param-error="gridSize">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ paramsErrors.gridSize }}</span>
                </p>
                <p v-else class="geo-field-foot">
                  10–500 的整数，默认 100；网格越大模型越精细，计算量与产物体积也越大。
                </p>
              </div>
              <div class="geo-field">
                <label for="geo-buffer-ratio" class="geo-label">
                  缓冲区比例 bufferRatio <span class="geo-req" aria-hidden="true">*</span>
                </label>
                <NInputNumber
                  v-model:value="params.bufferRatio"
                  class="w-full"
                  :step="0.05"
                  :show-button="true"
                  placeholder="0.1"
                  :input-props="{ id: 'geo-buffer-ratio' }"
                  :status="paramsErrors.bufferRatio ? 'error' : undefined"
                  data-param="bufferRatio"
                />
                <p v-if="paramsErrors.bufferRatio" class="geo-inline-error" role="alert" data-param-error="bufferRatio">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ paramsErrors.bufferRatio }}</span>
                </p>
                <p v-else class="geo-field-foot">
                  0–1 之间的小数（步进 0.05），默认 0.1；在钻孔包络范围外扩的建模缓冲比例，0 表示不外扩。
                </p>
              </div>
            </div>
          </section>

          <!-- 配色方案 -->
          <section class="geo-subcard" data-scheme-section>
            <div class="geo-field-head">
              <div class="min-w-0 flex-1 basis-[260px]">
                <h4 class="geo-subtitle">
                  配色方案
                  <code class="geo-code">schemeId</code>
                  <span class="geo-req" aria-hidden="true">*</span>
                </h4>
                <p class="geo-subhint">
                  绑定租户配色方案：建模产物发布为 <code>geology_model</code> 图层后按方案规则着色，未命中规则的地层使用兜底色。默认选中租户默认方案（isDefault），否则取列表首项；如无可用方案需先前往配色贴图创建。
                </p>
              </div>
              <div class="flex flex-wrap items-center gap-2">
                <NTag v-if="schemesLoaded && schemes.length > 0" size="tiny" :bordered="false" type="info" round>
                  {{ schemes.length }} 个方案
                </NTag>
                <NButton
                  size="tiny"
                  secondary
                  :loading="schemesLoading"
                  data-refresh-schemes
                  aria-label="刷新配色方案列表"
                  @click="loadSchemes()"
                >
                  <template #icon><NIcon v-if="!schemesLoading"><RefreshOutline /></NIcon></template>
                  刷新方案
                </NButton>
              </div>
            </div>

            <div
              v-if="schemesLoading && !schemesLoaded"
              class="geo-scheme-loading"
              role="status"
              data-schemes-loading
            >
              <NSpin size="small" /> 正在加载配色方案列表…
            </div>

            <NAlert v-if="schemesError" type="error" :show-icon="true" class="mt-2" data-schemes-error>
              <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span class="min-w-0 break-words">{{ schemesError }}</span>
                <NButton size="tiny" secondary :loading="schemesLoading" data-retry-schemes @click="loadSchemes()">
                  重试加载方案
                </NButton>
              </div>
            </NAlert>

            <div v-if="!schemesLoading && schemesLoaded && schemes.length === 0" class="mt-2" data-schemes-empty>
              <NAlert type="warning" :show-icon="true">
                <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span class="min-w-0 break-words">
                    当前租户暂无可用配色方案，无法提交建模任务；请先前往「配色贴图」创建或启用方案后返回刷新。
                  </span>
                  <NButton
                    size="tiny"
                    secondary
                    data-goto-styles
                    @click="goWorkspace(GEOLOGY_WORKSPACE_ROUTES.styles)"
                  >
                    前往配色贴图
                  </NButton>
                </div>
              </NAlert>
            </div>

            <template v-if="schemes.length > 0">
              <div class="geo-field mt-2">
                <span class="geo-label">选择配色方案</span>
                <NSelect
                  v-model:value="params.schemeId"
                  class="w-full"
                  :options="schemeOptions"
                  :loading="schemesLoading"
                  :status="paramsErrors.schemeId ? 'error' : undefined"
                  :clearable="false"
                  placeholder="请选择配色方案"
                  aria-label="配色方案 schemeId"
                  data-param="schemeId"
                  data-scheme-select
                />
                <p v-if="paramsErrors.schemeId" class="geo-inline-error" role="alert" data-param-error="schemeId">
                  <NIcon size="13"><WarningOutline /></NIcon><span>{{ paramsErrors.schemeId }}</span>
                </p>
                <div
                  v-if="selectedScheme"
                  class="geo-scheme-detail"
                  data-selected-scheme
                  :data-selected-scheme-id="selectedScheme.id"
                >
                  <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="break-all text-xs font-semibold text-slate-100">{{ selectedScheme.name }}</span>
                    <span class="font-mono-code text-[10px] text-slate-500">#{{ selectedScheme.id }}</span>
                    <NTag v-if="selectedScheme.isDefault" size="tiny" type="success" :bordered="false" round>租户默认</NTag>
                    <NTag v-if="selectedScheme.isBuiltin" size="tiny" type="info" :bordered="false" round>内置</NTag>
                    <NTag size="tiny" :bordered="false" round>{{ selectedScheme.rules.length }} 条规则</NTag>
                  </div>
                  <p v-if="selectedScheme.description" class="m-0 mt-1 break-words text-[11px] leading-relaxed text-slate-400">
                    {{ selectedScheme.description }}
                  </p>
                </div>
                <p v-else class="geo-field-foot">尚未选择配色方案；请从下拉列表选择（已优先预选租户默认方案）。</p>
              </div>
            </template>
          </section>

          <!-- 建模摘要提示 -->
          <div class="geo-summary-hint" data-param-summary>
            <NIcon class="mt-0.5 shrink-0 text-amber-300" size="15"><InformationCircleOutline /></NIcon>
            <p class="m-0 min-w-0 text-[11px] leading-relaxed text-slate-300">{{ paramSummaryText }}</p>
          </div>
        </div>

        <div class="geo-actions">
          <div class="geo-actions__hint">{{ paramsFooterHint }}</div>
          <NSpace class="geo-actions__btns" :size="8" align="center" wrap>
            <NButton secondary :disabled="submitting" data-wizard-prev @click="prevStep">
              <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
              上一步
            </NButton>
            <NButton
              type="primary"
              :disabled="!canProceedParams"
              data-wizard-next
              @click="nextFromParams"
            >
              下一步：确认提交
              <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
            </NButton>
          </NSpace>
        </div>
      </div>

      <!-- ================= 第 4 步：确认并提交 ================= -->
      <div v-else-if="step === 4" key="wizard-step-4" class="geo-step-panel" data-wizard-step="4">
        <div class="geo-step-head">
          <div class="min-w-0">
            <div class="geo-kicker">Step 04 / 04 · 确认</div>
            <h3 class="geo-step-title">确认并提交</h3>
            <p class="geo-step-desc">
              请核对以下摘要；确认后提交 <code>build_geology_model</code> 任务并进入 heavy 队列。
              <template v-if="mode === 'upload'">
                上传模式会先创建地质数据集（自动提交 <code>probe</code> 探测任务），再以返回的 datasetId 提交建模任务。
              </template>
              <template v-else>
                已有数据集模式直接以 datasetId 提交建模任务，不重复上传文件。
              </template>
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <span class="geo-queue-pill">
              <NIcon size="14"><FlashOutline /></NIcon>
              heavy 队列
            </span>
            <span class="geo-status-pill is-ok" data-step4-validation>
              <NIcon size="14"><CheckmarkCircleOutline /></NIcon>
              质检通过
            </span>
          </div>
        </div>

        <div class="mt-4 space-y-3">
          <!-- 数据源 / 坐标系 -->
          <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
            <section class="geo-summary-block" data-summary-source>
              <div class="geo-summary-label">
                <span>数据源</span>
                <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-500">
                  {{ mode === 'upload' ? 'upload' : 'existing dataset' }}
                </span>
              </div>
              <template v-if="mode === 'upload'">
                <div class="mt-2 flex items-start gap-2">
                  <div class="geo-summary-ico" aria-hidden="true">
                    <NIcon size="17"><DocumentTextOutline /></NIcon>
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="break-all text-sm font-medium text-slate-100">
                      {{ selectedFile?.name ?? '—' }}
                    </div>
                    <div class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                      <span>上传钻孔文件 · {{ formatBytes(selectedFile?.size ?? 0) }}</span>
                      <span class="text-slate-600">·</span>
                      <span>{{ fileFormatLabel(selectedFile?.name ?? '') }}</span>
                    </div>
                    <div class="mt-1.5 break-all text-[11px] leading-relaxed text-slate-400">
                      目标数据集名称：<span class="font-medium text-slate-200">{{ datasetName.trim() || '—' }}</span>
                    </div>
                    <div
                      v-if="canReuseUploaded && uploadedDatasetId !== null"
                      class="mt-1 break-all text-[11px] leading-relaxed text-cyan-300"
                      data-reusable-dataset
                    >
                      已创建数据集 <code class="font-mono-code">#{{ uploadedDatasetId }}</code>（自动 probe 任务已提交）；重新提交将复用该数据集。
                    </div>
                  </div>
                </div>
              </template>
              <template v-else>
                <div class="mt-2 flex items-start gap-2">
                  <div class="geo-summary-ico" aria-hidden="true">
                    <NIcon size="17"><FolderOpenOutline /></NIcon>
                  </div>
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span class="break-all text-sm font-medium text-slate-100">{{ selectedDataset?.name ?? '—' }}</span>
                      <span class="font-mono-code text-[10.5px] text-slate-500">#{{ selectedDataset?.id ?? '—' }}</span>
                      <StatusBadge v-if="selectedDataset" kind="datasetStatus" :value="selectedDataset.status" />
                    </div>
                    <div class="mt-1 text-[11px] leading-relaxed text-slate-500">
                      已有地质数据集（category = geology）；直接以该 datasetId 提交建模任务，不重复上传原始文件。
                    </div>
                  </div>
                </div>
              </template>
            </section>

            <section class="geo-summary-block" data-summary-crs>
              <div class="geo-summary-label">
                <span>坐标系</span>
                <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-500">explicit srid</span>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1">
                <span class="font-mono-code text-sm font-semibold text-cyan-300">EPSG:{{ summaryStats.srid }}</span>
                <span class="break-all text-xs text-slate-200">{{ summaryStats.crsName || '未返回坐标系名称' }}</span>
              </div>
              <div class="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                显式 SRID {{ srid ?? '—' }}（2000–100000 的整数）；质检与建模均按该坐标系解析钻孔坐标，不做隐式重投影。
              </div>
            </section>
          </div>

          <!-- 质检 / 参数 -->
          <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
            <section class="geo-summary-block" data-summary-validation>
              <div class="geo-summary-label">
                <span>质检结果</span>
                <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-500">validated</span>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1">
                <span class="geo-status-pill is-ok">
                  <NIcon size="14"><CheckmarkCircleOutline /></NIcon>
                  质检通过
                </span>
                <span class="text-xs text-slate-300">
                  {{ summaryStats.boreholeCount }} 个钻孔 · {{ summaryStats.strataRowCount }} 条分层记录 · {{ summaryStats.stratumCount }} 个地层
                </span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                <span>错误 {{ resultErrors.length }} 条（阻断）</span>
                <span class="text-slate-600">·</span>
                <span>告警 {{ resultWarnings.length }} 条（不阻断）</span>
                <span class="text-slate-600">·</span>
                <span>数据格式 {{ summaryStats.formatShort }}</span>
              </div>
            </section>

            <section class="geo-summary-block" data-summary-params>
              <div class="geo-summary-label">
                <span>建模参数</span>
                <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-500">params</span>
              </div>
              <div class="mt-2 flex flex-wrap gap-1.5">
                <span class="geo-param-chip">
                  <span class="text-slate-500">插值</span>
                  <span class="font-medium text-slate-100">{{ interpolationText(params.interpolation) }}</span>
                </span>
                <span class="geo-param-chip">
                  <span class="text-slate-500">网格</span>
                  <span class="font-medium text-slate-100">{{ formatCount(params.gridSize) }} × {{ formatCount(params.gridSize) }}</span>
                  <span class="font-mono-code text-[10px] text-slate-500">gridSize</span>
                </span>
                <span class="geo-param-chip">
                  <span class="text-slate-500">缓冲比</span>
                  <span class="font-medium text-slate-100">{{ formatNum(params.bufferRatio, 4) }}</span>
                  <span class="font-mono-code text-[10px] text-slate-500">bufferRatio</span>
                </span>
                <span class="geo-param-chip">
                  <span class="text-slate-500">配色方案</span>
                  <span class="break-all font-medium text-slate-100">{{ selectedScheme?.name ?? '—' }}</span>
                  <span class="font-mono-code text-[10px] text-slate-500">#{{ params.schemeId ?? '—' }}</span>
                  <NTag v-if="selectedScheme?.isDefault" size="tiny" type="success" :bordered="false" round>默认</NTag>
                </span>
              </div>
            </section>
          </div>

          <!-- 任务说明 -->
          <section class="geo-summary-block" data-summary-job>
            <div class="geo-summary-label">
              <span>任务说明</span>
              <span class="font-mono-code text-[9.5px] uppercase tracking-[0.1em] text-slate-500">
                jobType = {{ JOB_TYPE }}
              </span>
            </div>
            <ul class="geo-job-notes">
              <li>
                <code>jobType</code> 固定为 <code>build_geology_model</code>（钻孔地质建模），提交后进入 <strong>heavy</strong>
                队列，由 gis-processor 异步构建地层曲面、钻孔柱、GLB 与 manifest；重任务耗时可能较长，请以任务中心进度为准。
              </li>
              <li v-if="mode === 'upload'">
                上传模式：先调用 <code>POST /api/v1/admin/datasets/upload</code> 创建 <code>category=geology</code> 数据集（multipart：<code>name</code> / <code>category</code> / <code>file</code>，后端自动提交 <code>probe</code> 探测任务），再以返回的 <code>datasetId</code> 提交建模任务；若上传成功而建模任务提交失败，重试将复用已创建的数据集，不会重复上传文件。
              </li>
              <li v-else>
                已有数据集模式：直接以 <code>datasetId = #{{ selectedDatasetId ?? '—' }}</code> 提交建模任务，不重新上传文件，也不会新建数据集；建模产物写回该地质数据集。
              </li>
              <li>
                建模完成后产物写回目标地质数据集（<code>category = geology</code>）；待数据集状态变为 ready 后，前往「地质模型数据集」将其发布为
                <code>geology_model</code> 图层，即可在 Three.js / Cesium 中查看地层模型与钻孔柱。
              </li>
              <li v-if="resultWarnings.length > 0">
                本次质检共 {{ resultWarnings.length }} 条告警（不阻断流程）；如涉及配色规则未命中或字段建议，可先前往「配色贴图」调整方案后重新建模。
              </li>
            </ul>
          </section>

          <!-- 上传 / 提交进度 -->
          <div
            v-if="submitting && mode === 'upload'"
            class="geo-upload-progress"
            data-upload-progress
            role="status"
            aria-live="polite"
          >
            <div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-[11px]">
              <span class="min-w-0 break-words text-slate-300">{{ uploadPhaseText }}</span>
              <span class="shrink-0 font-mono-code text-cyan-300">{{ uploadProgress }}%</span>
            </div>
            <NProgress
              class="mt-1.5"
              type="line"
              :percentage="uploadProgress"
              :height="6"
              :show-indicator="false"
              :status="uploadPhase === 'uploading' ? 'info' : 'success'"
            />
            <div
              v-if="canReuseUploaded && uploadedDatasetId !== null && uploadPhase !== 'uploading'"
              class="mt-1.5 text-[10.5px] leading-relaxed text-slate-500"
            >
              数据集 <code class="font-mono-code text-cyan-300">#{{ uploadedDatasetId }}</code> 已创建（自动 probe 任务进行中）；重试只提交建模任务。
            </div>
          </div>

          <!-- 提交错误 -->
          <Transition name="gis-disclosure">
            <NAlert v-if="submitError" type="error" :show-icon="true" data-wizard-error data-submit-error>
              <div class="space-y-1 text-xs leading-relaxed">
                <div class="break-words">{{ submitError }}</div>
                <div v-if="canReuseUploaded && uploadedDatasetId !== null" class="text-[11px] text-slate-400">
                  数据集 <code class="font-mono-code">#{{ uploadedDatasetId }}</code> 已创建成功，点击「重试提交任务（不重复上传）」将复用该数据集直接提交建模任务。
                </div>
                <div v-else class="text-[11px] text-slate-400">
                  已保留当前步骤与已填写内容；请检查网络或参数后重试，页面会停留在此步骤，不会丢失已选数据源与参数。
                </div>
              </div>
            </NAlert>
          </Transition>
        </div>

        <div class="geo-actions">
          <div class="geo-actions__hint">
            <template v-if="submitError">
              提交失败：已保留当前步骤与已上传数据集；可直接重试，不需要返回重填。
            </template>
            <template v-else>
              提交后停留本页并展示任务编号与后续入口；可随时在任务中心按 datasetId 筛选查看进度。
            </template>
          </div>
          <NSpace class="geo-actions__btns" :size="8" align="center" wrap>
            <NButton secondary :disabled="submitting" data-wizard-prev @click="prevStep">
              <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
              上一步
            </NButton>
            <NButton
              type="primary"
              class="kinetic-sheen"
              :loading="submitting"
              :disabled="submitting"
              data-wizard-submit
              @click="submit"
            >
              <template #icon><NIcon v-if="!submitting"><PlayOutline /></NIcon></template>
              {{ submitButtonText }}
            </NButton>
          </NSpace>
        </div>
      </div>
      </Transition>
    </section>

    <p class="m-0 px-1 text-center text-[10.5px] leading-relaxed text-slate-500">
      v1.10 钻孔上传与地质建模向导 · 质检 → 建模参数 → heavy 建模任务（build_geology_model）· 仅质检不会创建数据集或提交任务
    </p>
  </div>
</template>

<style scoped>
.geology-wizard {
  min-width: 0;
}

.geo-card {
  position: relative;
  border-radius: 12px;
  min-width: 0;
}

.geo-hero {
  padding: 18px 20px;
}

.geo-main {
  padding: 18px 20px 16px;
}

.geo-hero__icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  flex: none;
  border-radius: 12px;
  border: 1px solid var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
}

.geo-hero__title {
  margin: 6px 0 0;
  font-size: 19px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--gis-text);
}

.geo-hero__desc {
  margin: 6px 0 0;
  max-width: 68ch;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-version-tag {
  padding: 0 6px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  color: var(--gis-text-muted);
  font-size: 9.5px;
  line-height: 1.7;
}

.geo-inline-code,
.geo-code {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.geo-divider {
  height: 1px;
  margin: 14px 0 16px;
  background: var(--gis-border);
}

.geo-step-panel {
  min-width: 0;
}

.geo-step-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 16px;
}

.geo-kicker {
  display: flex;
  align-items: center;
  gap: 6px;
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: 0.14em;
  line-height: 1.5;
  text-transform: uppercase;
  color: var(--gis-accent);
}

.geo-kicker::before {
  content: '';
  display: inline-block;
  width: 14px;
  height: 2px;
  border-radius: 2px;
  background: var(--gis-accent);
}

.geo-step-title {
  margin: 5px 0 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--gis-text);
}

.geo-step-desc {
  margin: 5px 0 0;
  max-width: 64ch;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-step-desc code {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  overflow-wrap: anywhere;
}

/* 模式切换 */
.geo-mode-switch {
  display: inline-flex;
  flex-wrap: nowrap;
  gap: 4px;
  max-width: 100%;
  padding: 3px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.geo-mode-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 6px 11px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--gis-text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 160ms ease, border-color 160ms ease, color 160ms ease;
}

.geo-mode-btn:hover {
  color: var(--gis-text);
}

.geo-mode-btn:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.geo-mode-btn.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-weight: 600;
}

/* 子卡片 */
.geo-subcard {
  min-width: 0;
  padding: 13px 14px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.geo-subtitle {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 6px;
  margin: 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--gis-text);
}

.geo-subhint {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.68;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-subhint strong {
  color: var(--gis-text);
  font-weight: 600;
}

.geo-field-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  margin-bottom: 8px;
}

.geo-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.geo-label {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--gis-text);
}

.geo-req {
  color: var(--gis-health-bad-text);
  font-weight: 700;
}

.geo-field-hint {
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--gis-text-muted);
}

.geo-field-foot {
  margin: 0;
  min-width: 0;
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.geo-inline-error,
.geo-inline-ok {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  margin: 0;
  min-width: 0;
  font-size: 11px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.geo-inline-error {
  color: var(--gis-health-bad-text);
}

.geo-inline-ok {
  color: var(--gis-health-ok-text);
}

.geo-inline-error .n-icon,
.geo-inline-ok .n-icon {
  flex: none;
  margin-top: 1px;
}

/* 文件输入 */
.geo-file-native {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.geo-dropzone {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 12px;
  padding: 13px;
  border-radius: 10px;
  border: 1px dashed var(--gis-border-strong);
  background: var(--gis-card);
  cursor: pointer;
  transition: border-color 160ms ease, background-color 160ms ease;
}

.geo-dropzone:hover,
.geo-dropzone.is-dragging {
  border-color: var(--gis-accent);
  background: var(--gis-accent-soft);
}

.geo-dropzone.is-invalid {
  border-color: var(--gis-health-bad-border);
}

.geo-dropzone__icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  flex: none;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-accent);
}

.geo-dropzone__body {
  flex: 1 1 170px;
  min-width: 0;
}

.geo-dropzone__title {
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.geo-dropzone__hint {
  margin-top: 2px;
  font-size: 10.5px;
  line-height: 1.6;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.geo-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text-secondary);
  font-size: 10px;
  line-height: 1.65;
  white-space: nowrap;
  overflow-wrap: anywhere;
}

.geo-chip--warn {
  border-color: var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
}

.geo-chip--accent {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

/* 文本输入 */
.geo-input {
  width: 100%;
  height: 34px;
  padding: 0 11px;
  border-radius: 6px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text);
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.5;
  outline: none;
  transition: border-color 160ms ease, box-shadow 160ms ease;
}

.geo-input::placeholder {
  color: var(--gis-text-muted);
}

.geo-input:hover {
  border-color: var(--gis-border-strong);
}

.geo-input:focus {
  border-color: var(--gis-accent);
  box-shadow: 0 0 0 2px var(--gis-accent-soft);
}

.geo-input[aria-invalid='true'] {
  border-color: var(--gis-health-bad-border);
}

.geo-readonly {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 6px 10px;
  border-radius: 6px;
  border: 1px dashed var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text);
  font-size: 12.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

/* 已有数据集列表 */
.geo-dataset-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 380px;
  overflow-y: auto;
  padding-right: 2px;
}

.geo-dataset-list.is-refreshing {
  opacity: 0.65;
}

.geo-dataset-option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-text);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 160ms ease, background-color 160ms ease, box-shadow 160ms ease;
}

.geo-dataset-option:hover {
  border-color: var(--gis-border-strong);
  background: var(--gis-card-elevated);
}

.geo-dataset-option:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.geo-dataset-option.is-selected {
  border-color: var(--gis-accent);
  background: var(--gis-accent-soft);
  box-shadow: 0 0 0 1px var(--gis-accent);
}

.geo-radio-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex: none;
  border-radius: 999px;
  border: 1px solid var(--gis-border-strong);
  background: var(--gis-card);
  color: transparent;
}

.geo-radio-dot.is-selected {
  border-color: var(--gis-accent);
  background: var(--gis-accent);
  color: #06121f;
}

html.light .geo-radio-dot.is-selected {
  color: #ffffff;
}

.geo-dataset-name {
  min-width: 0;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.45;
  color: var(--gis-text);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.geo-empty {
  padding: 4px 12px 14px;
  border-radius: 10px;
  border: 1px dashed var(--gis-border);
  background: var(--gis-card);
}

/* 底部操作区 */
.geo-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--gis-border);
}

.geo-actions__hint {
  flex: 1 1 220px;
  min-width: 0;
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.geo-actions__btns {
  margin-left: auto;
}

/* 质检结果 */
.geo-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}

.geo-status-pill.is-ok {
  border-color: var(--gis-health-ok-border);
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
}

.geo-status-pill.is-bad {
  border-color: var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
}

.geo-queue-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}

.geo-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.geo-metric {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.geo-metric__label {
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--gis-text-secondary);
}

.geo-metric__value {
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 19px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -0.01em;
  color: var(--gis-text);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}

.geo-metric__value.is-accent {
  color: var(--gis-accent);
}

.geo-metric__value.is-text {
  padding: 3px 0 2px;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.45;
  letter-spacing: 0;
}

.geo-metric__code {
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 9px;
  line-height: 1.5;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.geo-info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.geo-info-card {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
}

.geo-info-card__label {
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  line-height: 1.5;
  text-transform: uppercase;
  color: var(--gis-text-muted);
}

.geo-clean {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 9px 11px;
  border-radius: 10px;
  border: 1px solid var(--gis-health-ok-border);
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
  font-size: 11.5px;
  line-height: 1.6;
}

/* 建模参数 */
.geo-source-pill {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  max-width: 100%;
  padding: 4px 8px;
  border-radius: 7px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-radio-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.geo-radio-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  cursor: pointer;
  transition: border-color 160ms ease, background-color 160ms ease, box-shadow 160ms ease;
}

.geo-radio-card:hover {
  border-color: var(--gis-border-strong);
}

.geo-radio-card.is-selected {
  border-color: var(--gis-accent);
  background: var(--gis-accent-soft);
  box-shadow: 0 0 0 1px var(--gis-accent);
}

.geo-radio-card.is-invalid {
  border-color: var(--gis-health-bad-border);
}

.geo-radio-card:focus-within {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.geo-radio-input {
  display: inline-grid;
  place-content: center;
  width: 16px;
  height: 16px;
  flex: none;
  margin: 2px 0 0;
  border-radius: 999px;
  border: 1.5px solid var(--gis-border-strong);
  background: var(--gis-card);
  appearance: none;
  -webkit-appearance: none;
  cursor: pointer;
  transition: border-color 160ms ease, background-color 160ms ease;
}

.geo-radio-input::before {
  content: '';
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: var(--gis-accent);
  transform: scale(0);
  transition: transform 140ms ease;
}

.geo-radio-input:checked {
  border-color: var(--gis-accent);
}

.geo-radio-input:checked::before {
  transform: scale(1);
}

.geo-radio-input:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.geo-radio-card__title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 6px;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--gis-text);
}

.geo-radio-card__hint {
  display: block;
  margin-top: 3px;
  font-size: 10.5px;
  line-height: 1.62;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-scheme-loading {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 0;
  font-size: 11px;
  color: var(--gis-text-secondary);
}

.geo-scheme-detail {
  padding: 9px 11px;
  border-radius: 9px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
}

.geo-summary-hint {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border-strong);
  background: var(--gis-accent-soft);
}

/* 确认提交 */
.geo-summary-block {
  min-width: 0;
  padding: 11px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.geo-summary-label {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.06em;
  line-height: 1.5;
  text-transform: uppercase;
  color: var(--gis-text-muted);
}

.geo-summary-ico {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  flex: none;
  border-radius: 9px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  color: var(--gis-accent);
}

.geo-param-chip {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 6px;
  max-width: 100%;
  padding: 4px 7px;
  border-radius: 6px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.geo-job-notes {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}

.geo-job-notes li {
  position: relative;
  padding-left: 13px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.geo-job-notes li::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 0.66em;
  width: 4px;
  height: 4px;
  border-radius: 999px;
  background: var(--gis-accent);
}

.geo-job-notes code {
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  overflow-wrap: anywhere;
}

.geo-job-notes strong {
  color: var(--gis-text);
  font-weight: 600;
}

.geo-upload-progress {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card);
}

/* 深色/浅色通用细节 */
.geo-main :deep(.n-alert) {
  max-width: 100%;
  border-radius: 10px;
}

.geo-main :deep(.n-alert__content) {
  min-width: 0;
  overflow-wrap: anywhere;
}

.geo-main :deep(.n-alert .n-alert-body) {
  min-width: 0;
}

.geo-main :deep(.n-input-number) {
  width: 100%;
}

/* 响应式 */
@media (max-width: 860px) {
  .geo-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .geo-radio-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .geo-info-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .geo-hero {
    padding: 14px 12px;
  }

  .geo-main {
    padding: 14px 12px 13px;
  }

  .geo-divider {
    margin: 12px 0 13px;
  }

  .geo-hero__icon {
    width: 40px;
    height: 40px;
    border-radius: 10px;
  }

  .geo-hero__title {
    font-size: 17px;
  }

  .geo-step-title {
    font-size: 15px;
  }

  .geo-subcard {
    padding: 11px 10px;
  }

  .geo-mode-switch {
    display: flex;
    width: 100%;
  }

  .geo-mode-btn {
    flex: 1 1 0;
    padding: 7px 4px;
    font-size: 11px;
  }

  .geo-actions__btns {
    width: 100%;
    margin-left: 0;
    justify-content: flex-end;
  }
}

@media (max-width: 400px) {
  .geo-mode-btn {
    font-size: 10.5px;
    gap: 3px;
  }

  .geo-actions__btns :deep(.n-button) {
    flex: 1 1 auto;
  }
}
</style>
