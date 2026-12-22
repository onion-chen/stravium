<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NCard,
  NColorPicker,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NInputNumber,
  NSelect,
  NSpace,
  NSpin,
  NStep,
  NSteps,
  NSwitch,
  NTag,
} from 'naive-ui'
import {
  ArrowBackOutline,
  ArrowForwardOutline,
  CheckmarkCircleOutline,
  CheckmarkOutline,
  ChevronDownOutline,
  CloudUploadOutline,
  InformationCircleOutline,
  OptionsOutline,
  PlayOutline,
  RefreshOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { getDataset, listDatasets } from '@/api/datasets'
import { createJob } from '@/api/jobs'
import EmptyState from '@/components/EmptyState.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { AssetCategory, CreateJobRequest, GisDataset, GisJob } from '@/types/domain'
import { message } from '@/utils/discrete'
import { extractMetaFields } from '@/utils/format'
import { CATEGORY_LABELS, JOB_TYPE_LABELS } from '@/utils/gisMeta'
import {
  STUDIO_TOOLS,
  studioToolOf,
  type StudioToolKey,
  type StudioToolUploadLink,
} from '@/utils/studioTools'

/**
 * 数据工坊 3 步向导：选择源数据 → 配置参数（核心参数 + 默认折叠的高级选项）→ 确认并提交。
 * 七个工具（数据加工 4 个 + 空间分析 3 个）共用同一套流程与提交入口，全部调用既有 POST /api/v1/admin/jobs。
 */
const props = defineProps<{
  toolKey: StudioToolKey
  initialDatasetId?: number | null
}>()

const emit = defineEmits<{
  (e: 'submitted', job: GisJob): void
  (e: 'back'): void
}>()

const router = useRouter()
const tool = computed(() => studioToolOf(props.toolKey) ?? STUDIO_TOOLS[0])

// ---------------- 向导步骤与源数据 ----------------
const step = ref(0)
const advancedOpen = ref(false)
const sourceId = ref<number | null>(null)
const datasets = ref<GisDataset[]>([])
const datasetsLoading = ref(false)
const datasetsError = ref('')
const datasetsLoaded = ref(false)
const sourceError = ref('')
let datasetsSeq = 0

const selectedSource = computed<GisDataset | null>(
  () => datasets.value.find((dataset) => dataset.id === sourceId.value) ?? null,
)

async function loadDatasets(silent = false) {
  const seq = ++datasetsSeq
  if (!silent) datasetsLoading.value = true
  datasetsError.value = ''
  const categories = tool.value.categories
  try {
    // 一个工具可能对应多个源类别（如 reproject 同时支持 vector + imagery）：并行拉取后合并，仅保留 ready
    const results = await Promise.all(
      categories.map((category) =>
        listDatasets({
          category,
          status: 'ready',
          page: 1,
          size: 100,
        }),
      ),
    )
    if (seq !== datasetsSeq) return
    const seen = new Set<number>()
    const merged: GisDataset[] = []
    for (const res of results) {
      for (const dataset of res.list ?? []) {
        if (dataset.status !== 'ready') continue
        if (!categories.includes(dataset.category)) continue
        if (seen.has(dataset.id)) continue
        seen.add(dataset.id)
        merged.push(dataset)
      }
    }
    datasets.value = merged
    datasetsLoaded.value = true
    if (sourceId.value !== null && !datasets.value.some((dataset) => dataset.id === sourceId.value)) {
      sourceId.value = null
    }
  } catch {
    if (seq !== datasetsSeq) return
    datasetsError.value = '暂无法读取源数据列表，请确认 gis-console-server 服务是否正常运行。'
  } finally {
    if (seq === datasetsSeq) datasetsLoading.value = false
  }
}

function goUpload(link?: StudioToolUploadLink) {
  void router.push(link ? link.route : tool.value.uploadRoute)
}

function selectSource(dataset: GisDataset) {
  if (sourceId.value === dataset.id) return
  sourceId.value = dataset.id
  sourceError.value = ''
  advancedOpen.value = false
  clearErrors()
  resetParamsForSource()
}

function resetParamsForSource() {
  imageryForm.minZoom = 0
  imageryForm.maxZoom = 14
  imageryForm.format = 'png'
  imageryForm.outputName = ''
  imageryForm.tileSize = 256
  imageryForm.resampling = 'bilinear'

  terrainForm.format = 'terrain_rgb'
  terrainForm.minZoom = 0
  terrainForm.maxZoom = 10

  modelForm.targetFormat = 'glb'
  modelForm.upAxis = 'Y'
  modelForm.outputName = ''
  modelForm.scale = 1
  modelForm.draco = false

  extrudeForm.heightField = ''
  extrudeForm.baseHeightField = ''
  extrudeForm.heightScale = 1
  extrudeForm.defaultHeight = 10
  extrudeForm.outputName = selectedSource.value ? `${selectedSource.value.name}（白模）` : ''
  extrudeForm.color = '#E2E8F0'
  extrudeFields.value = []
  extrudeFieldsLoading.value = false
  fieldsSeq += 1

  reprojectForm.targetSrid = 4490
  reprojectForm.outputName = ''

  simplifyForm.tolerance = 0.0001
  simplifyForm.preserveTopology = true
  simplifyForm.outputName = ''

  contourForm.interval = 50
  contourForm.elevationField = 'elevation'
  contourForm.outputName = ''
}

async function scrollTop() {
  await nextTick()
  window.scrollTo({ top: 0 })
}

function goBackToList() {
  emit('back')
}

// ---------------- 表单状态 ----------------
type ImageryFormat = 'png' | 'webp' | 'jpg'
type TileSize = 256 | 512
type Resampling = 'bilinear' | 'nearest' | 'cubic'
type TerrainFormat = 'terrain_rgb' | 'quantized_mesh'
type ModelTargetFormat = 'glb' | 'gltf' | 'obj' | '3dtiles'
type UpAxis = 'Y' | 'Z'

const imageryForm = reactive<{
  minZoom: number | null
  maxZoom: number | null
  format: ImageryFormat
  outputName: string
  tileSize: TileSize
  resampling: Resampling
}>({
  minZoom: 0,
  maxZoom: 14,
  format: 'png',
  outputName: '',
  tileSize: 256,
  resampling: 'bilinear',
})

const terrainForm = reactive<{
  format: TerrainFormat
  minZoom: number | null
  maxZoom: number | null
}>({
  format: 'terrain_rgb',
  minZoom: 0,
  maxZoom: 10,
})

const modelForm = reactive<{
  targetFormat: ModelTargetFormat
  upAxis: UpAxis
  outputName: string
  scale: number | null
  draco: boolean
}>({
  targetFormat: 'glb',
  upAxis: 'Y',
  outputName: '',
  scale: 1,
  draco: false,
})

const extrudeForm = reactive<{
  heightField: string | null
  baseHeightField: string | null
  heightScale: number | null
  defaultHeight: number | null
  outputName: string
  color: string
}>({
  heightField: '',
  baseHeightField: '',
  heightScale: 1,
  defaultHeight: 10,
  outputName: '',
  color: '#E2E8F0',
})

// 空间分析 · 坐标系重投影：targetSrid 显式发送（默认 4490），outputName 留空省略
const reprojectForm = reactive<{
  targetSrid: number | null
  outputName: string
}>({
  targetSrid: 4490,
  outputName: '',
})

// 空间分析 · 矢量抽稀简化：tolerance / preserveTopology 显式发送默认值，outputName 留空省略
const simplifyForm = reactive<{
  tolerance: number | null
  preserveTopology: boolean
  outputName: string
}>({
  tolerance: 0.0001,
  preserveTopology: true,
  outputName: '',
})

// 空间分析 · DEM 等高线提取：interval / elevationField 显式发送默认值，outputName 留空省略
const contourForm = reactive<{
  interval: number | null
  elevationField: string
  outputName: string
}>({
  interval: 50,
  elevationField: 'elevation',
  outputName: '',
})

const errors = reactive<Record<string, string>>({})
function clearErrors() {
  for (const key of Object.keys(errors)) delete errors[key]
}

// 修正字段后即时清除对应校验提示
function clearErrorOnChange(getter: () => unknown, ...keys: string[]) {
  watch(getter, () => {
    for (const key of keys) if (errors[key]) delete errors[key]
  })
}
clearErrorOnChange(() => [imageryForm.minZoom, imageryForm.maxZoom], 'minZoom', 'maxZoom')
clearErrorOnChange(() => imageryForm.format, 'format')
clearErrorOnChange(() => imageryForm.outputName, 'outputName')
clearErrorOnChange(() => imageryForm.tileSize, 'tileSize')
clearErrorOnChange(() => imageryForm.resampling, 'resampling')
clearErrorOnChange(() => terrainForm.format, 'format')
clearErrorOnChange(() => [terrainForm.minZoom, terrainForm.maxZoom], 'minZoom', 'maxZoom')
clearErrorOnChange(() => modelForm.targetFormat, 'targetFormat')
clearErrorOnChange(() => modelForm.upAxis, 'upAxis')
clearErrorOnChange(() => modelForm.outputName, 'outputName')
clearErrorOnChange(() => modelForm.scale, 'scale')
clearErrorOnChange(() => extrudeForm.heightField, 'heightField')
clearErrorOnChange(() => extrudeForm.baseHeightField, 'baseHeightField')
clearErrorOnChange(() => extrudeForm.heightScale, 'heightScale')
clearErrorOnChange(() => extrudeForm.defaultHeight, 'defaultHeight')
clearErrorOnChange(() => extrudeForm.outputName, 'outputName')
clearErrorOnChange(() => extrudeForm.color, 'color')
clearErrorOnChange(() => reprojectForm.targetSrid, 'targetSrid')
clearErrorOnChange(() => reprojectForm.outputName, 'outputName')
clearErrorOnChange(() => simplifyForm.tolerance, 'tolerance')
clearErrorOnChange(() => simplifyForm.outputName, 'outputName')
clearErrorOnChange(() => contourForm.interval, 'interval')
clearErrorOnChange(() => contourForm.elevationField, 'elevationField')
clearErrorOnChange(() => contourForm.outputName, 'outputName')

// ---------------- 选项与辅助 ----------------
const imageryFormatOptions = [
  { label: 'png', value: 'png' },
  { label: 'webp', value: 'webp' },
  { label: 'jpg', value: 'jpg' },
]
const imageryTileSizeOptions = [
  { label: '256', value: 256 },
  { label: '512', value: 512 },
]
const imageryResamplingOptions = [
  { label: 'bilinear', value: 'bilinear' },
  { label: 'nearest', value: 'nearest' },
  { label: 'cubic', value: 'cubic' },
]
const terrainFormatOptions = [
  { label: 'Terrain-RGB（terrain_rgb，推荐）', value: 'terrain_rgb' },
  { label: 'Quantized-Mesh（quantized_mesh）', value: 'quantized_mesh' },
]
const modelTargetFormatOptions = [
  { label: 'glb', value: 'glb' },
  { label: 'gltf', value: 'gltf' },
  { label: 'obj', value: 'obj' },
  { label: '3dtiles', value: '3dtiles' },
]
const modelUpAxisOptions = [
  { label: 'Y', value: 'Y' },
  { label: 'Z', value: 'Z' },
]

const imageryOutputPlaceholder = computed(() => {
  const source = selectedSource.value
  return source ? `留空默认：${source.name}（影像切片）` : '可选：留空由后端按源数据集命名'
})
const modelOutputPlaceholder = computed(() => {
  const source = selectedSource.value
  return source
    ? `留空默认：${source.name}（${modelForm.targetFormat.toUpperCase()}）`
    : '可选：留空由后端按源数据集命名'
})

// 空间分析工具：目标 EPSG、默认输出名称与可选上传入口
const reprojectSridEffective = computed(() => {
  const raw = reprojectForm.targetSrid
  if (raw === null || raw === undefined) return 4490
  const num = Number(raw)
  return Number.isFinite(num) ? num : 4490
})
const reprojectDefaultOutputName = computed(() => {
  const source = selectedSource.value
  return `${source ? source.name : '源名称'}（EPSG:${reprojectSridEffective.value}）`
})
const reprojectOutputPlaceholder = computed(() => {
  const source = selectedSource.value
  return source
    ? `留空默认：${source.name}（EPSG:${reprojectSridEffective.value}）`
    : `可选：留空默认「源名称（EPSG:${reprojectSridEffective.value}）」`
})
const simplifyOutputPlaceholder = computed(() => {
  const source = selectedSource.value
  return source ? `留空默认：${source.name}（抽稀）` : '可选：留空默认「源名称（抽稀）」'
})
const contourOutputPlaceholder = computed(() => {
  const source = selectedSource.value
  return source ? `留空默认：${source.name}（等高线）` : '可选：留空默认「源名称（等高线）」'
})

const uploadLinks = computed(() => tool.value.uploadLinks)
const uploadTargetsLabel = computed(() => uploadLinks.value.map((link) => `「${link.label}」`).join('或'))
const selectedCategory = computed<AssetCategory>(
  () => selectedSource.value?.category ?? tool.value.category,
)
const selectedCategoryLabel = computed(() => CATEGORY_LABELS[selectedCategory.value])

const advancedHint = computed(() => {
  switch (tool.value.key) {
    case 'imagery':
      return '瓦片尺寸 tileSize、重采样 resampling'
    case 'model':
      return '缩放 scale、Draco 压缩 draco'
    case 'extrude':
      return '基底高程字段 baseHeightField、白模颜色 color'
    case 'reproject':
    case 'simplify':
    case 'contour':
      return '无额外高级参数'
    default:
      return '当前工具无额外高级参数'
  }
})

// 白模字段：进入第 2 步时按数据集详情 metaJson 刷新可选高度字段
const extrudeFields = ref<string[]>([])
const extrudeFieldsLoading = ref(false)
let fieldsSeq = 0
const heightFieldOptions = computed(() => extrudeFields.value.map((field) => ({ label: field, value: field })))
const baseHeightFieldOptions = computed(() => extrudeFields.value.map((field) => ({ label: field, value: field })))

async function loadExtrudeFields() {
  const dataset = selectedSource.value
  if (!dataset || tool.value.key !== 'extrude') return
  const seq = ++fieldsSeq
  extrudeFieldsLoading.value = true
  extrudeFields.value = extractMetaFields(dataset.metaJson)
  try {
    const detail = await getDataset(dataset.id)
    if (seq !== fieldsSeq || selectedSource.value?.id !== dataset.id) return
    const parsed = extractMetaFields(detail.metaJson)
    if (parsed.length > 0) extrudeFields.value = parsed
  } catch {
    // 详情接口失败时保留列表行已解析字段；仍可手动输入字段名
  } finally {
    if (seq === fieldsSeq) extrudeFieldsLoading.value = false
  }
}

// ---------------- 校验 ----------------
const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/
const HEX_COLOR_RE = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/

function zoomError(value: number | null, name: string): string | null {
  if (value === null || !Number.isInteger(Number(value)) || Number(value) < 0 || Number(value) > 22) {
    return `${name} 必须为 0–22 的整数`
  }
  return null
}

function validateImagery(): boolean {
  let ok = true
  const minErr = zoomError(imageryForm.minZoom, 'minZoom')
  const maxErr = zoomError(imageryForm.maxZoom, 'maxZoom')
  if (minErr) {
    errors.minZoom = minErr
    ok = false
  }
  if (maxErr) {
    errors.maxZoom = maxErr
    ok = false
  }
  if (!errors.minZoom && !errors.maxZoom && Number(imageryForm.minZoom) > Number(imageryForm.maxZoom)) {
    errors.maxZoom = 'minZoom 不能大于 maxZoom'
    ok = false
  }
  if (!['png', 'webp', 'jpg'].includes(imageryForm.format)) {
    errors.format = 'format 仅支持 png / webp / jpg'
    ok = false
  }
  if (![256, 512].includes(Number(imageryForm.tileSize))) {
    errors.tileSize = 'tileSize 仅支持 256 或 512'
    ok = false
  }
  if (!['bilinear', 'nearest', 'cubic'].includes(imageryForm.resampling)) {
    errors.resampling = 'resampling 仅支持 bilinear / nearest / cubic'
    ok = false
  }
  if (imageryForm.outputName.trim().length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  return ok
}

function validateTerrain(): boolean {
  let ok = true
  if (!['terrain_rgb', 'quantized_mesh'].includes(terrainForm.format)) {
    errors.format = 'format 仅支持 terrain_rgb / quantized_mesh'
    ok = false
  }
  const minErr = zoomError(terrainForm.minZoom, 'minZoom')
  const maxErr = zoomError(terrainForm.maxZoom, 'maxZoom')
  if (minErr) {
    errors.minZoom = minErr
    ok = false
  }
  if (maxErr) {
    errors.maxZoom = maxErr
    ok = false
  }
  if (!errors.minZoom && !errors.maxZoom && Number(terrainForm.minZoom) > Number(terrainForm.maxZoom)) {
    errors.maxZoom = 'minZoom 不能大于 maxZoom'
    ok = false
  }
  return ok
}

function validateModel(): boolean {
  let ok = true
  if (!['glb', 'gltf', 'obj', '3dtiles'].includes(modelForm.targetFormat)) {
    errors.targetFormat = 'targetFormat 仅支持 glb / gltf / obj / 3dtiles'
    ok = false
  }
  if (!['Y', 'Z'].includes(modelForm.upAxis)) {
    errors.upAxis = 'upAxis 仅支持 Y 或 Z'
    ok = false
  }
  if (modelForm.outputName.trim().length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  if (
    modelForm.scale === null ||
    !Number.isFinite(Number(modelForm.scale)) ||
    Number(modelForm.scale) <= 0
  ) {
    errors.scale = '缩放 scale 必须为大于 0 的数值'
    ok = false
  }
  return ok
}

function validateExtrude(): boolean {
  let ok = true
  const heightField = (extrudeForm.heightField || '').trim()
  const baseField = (extrudeForm.baseHeightField || '').trim()
  if (!heightField) {
    errors.heightField = '请选择或输入高度字段 heightField（必填）'
    ok = false
  } else if (!FIELD_RE.test(heightField)) {
    errors.heightField = 'heightField 须以字母或下划线开头，仅含字母、数字与下划线（≤64 位）'
    ok = false
  }
  if (baseField && !FIELD_RE.test(baseField)) {
    errors.baseHeightField = 'baseHeightField 须以字母或下划线开头，仅含字母、数字与下划线（≤64 位）'
    ok = false
  }
  if (
    extrudeForm.heightScale === null ||
    !Number.isFinite(Number(extrudeForm.heightScale)) ||
    Number(extrudeForm.heightScale) <= 0
  ) {
    errors.heightScale = '高度缩放 heightScale 必须为大于 0 的数值'
    ok = false
  }
  if (
    extrudeForm.defaultHeight === null ||
    !Number.isFinite(Number(extrudeForm.defaultHeight)) ||
    Number(extrudeForm.defaultHeight) < 0
  ) {
    errors.defaultHeight = '默认高度 defaultHeight 必须为不小于 0 的数值'
    ok = false
  }
  const outputName = extrudeForm.outputName.trim()
  if (!outputName) {
    errors.outputName = '请输入输出数据集名称 outputName'
    ok = false
  } else if (outputName.length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  if (!HEX_COLOR_RE.test(extrudeForm.color.trim())) {
    errors.color = '白模颜色须为 #RGB 或 #RRGGBB 格式'
    ok = false
  }
  return ok
}

function validateReproject(): boolean {
  let ok = true
  const srid = reprojectForm.targetSrid
  const sridNum = srid === null || srid === undefined ? Number.NaN : Number(srid)
  if (!Number.isFinite(sridNum) || !Number.isInteger(sridNum) || sridNum < 2000 || sridNum > 100000) {
    errors.targetSrid = 'targetSrid 必须为 2000–100000 的整数（EPSG 代码）'
    ok = false
  }
  if (reprojectForm.outputName.trim().length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  return ok
}

function validateSimplify(): boolean {
  let ok = true
  const tolerance = simplifyForm.tolerance
  const toleranceNum = tolerance === null || tolerance === undefined ? Number.NaN : Number(tolerance)
  if (!Number.isFinite(toleranceNum) || toleranceNum <= 0) {
    errors.tolerance = '抽稀容差 tolerance 必须为大于 0 的数值'
    ok = false
  }
  if (simplifyForm.outputName.trim().length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  return ok
}

function validateContour(): boolean {
  let ok = true
  const interval = contourForm.interval
  const intervalNum = interval === null || interval === undefined ? Number.NaN : Number(interval)
  if (!Number.isFinite(intervalNum) || intervalNum <= 0) {
    errors.interval = '等高距 interval 必须为大于 0 的数值'
    ok = false
  }
  const elevationField = contourForm.elevationField.trim()
  if (!elevationField) {
    errors.elevationField = '请输入高程字段 elevationField（必填）'
    ok = false
  } else if (!FIELD_RE.test(elevationField)) {
    errors.elevationField = 'elevationField 须以字母或下划线开头，仅含字母、数字与下划线（≤64 位）'
    ok = false
  }
  if (contourForm.outputName.trim().length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
    ok = false
  }
  return ok
}

function validateCurrent(): boolean {
  clearErrors()
  switch (tool.value.key) {
    case 'imagery':
      return validateImagery()
    case 'terrain':
      return validateTerrain()
    case 'model':
      return validateModel()
    case 'extrude':
      return validateExtrude()
    case 'reproject':
      return validateReproject()
    case 'simplify':
      return validateSimplify()
    default:
      return validateContour()
  }
}

// ---------------- 步骤流转 ----------------
async function nextFromSource() {
  if (sourceId.value === null || !selectedSource.value) {
    sourceError.value = `请先选择一个 ready 的${tool.value.sourceLabel}数据集`
    return
  }
  sourceError.value = ''
  clearErrors()
  step.value = 1
  advancedOpen.value = false
  if (tool.value.key === 'extrude') await loadExtrudeFields()
  await scrollTop()
}

async function nextFromParams() {
  if (!selectedSource.value) {
    step.value = 0
    sourceError.value = '源数据不可用，请重新选择'
    return
  }
  if (!validateCurrent()) return
  step.value = 2
  await scrollTop()
}

async function prevStep() {
  if (step.value <= 0 || submitting.value) return
  clearErrors()
  step.value -= 1
  await scrollTop()
}

// ---------------- 载荷、摘要与提交 ----------------
const submitting = ref(false)
const submitError = ref('')

interface SubmittedInfo {
  job: GisJob
  sourceName: string
  outputName: string
  outputNote: string
  outputGuide: string
}
const submittedInfo = ref<SubmittedInfo | null>(null)

function computeOutputName(): string {
  const source = selectedSource.value
  if (!source) return ''
  if (tool.value.key === 'imagery') {
    return imageryForm.outputName.trim() || `${source.name}（影像切片）`
  }
  if (tool.value.key === 'model') {
    return modelForm.outputName.trim() || `${source.name}（${modelForm.targetFormat.toUpperCase()}）`
  }
  if (tool.value.key === 'extrude') {
    return extrudeForm.outputName.trim() || `${source.name}（白模）`
  }
  if (tool.value.key === 'reproject') {
    return reprojectForm.outputName.trim() || `${source.name}（EPSG:${reprojectSridEffective.value}）`
  }
  if (tool.value.key === 'simplify') {
    return simplifyForm.outputName.trim() || `${source.name}（抽稀）`
  }
  if (tool.value.key === 'contour') {
    return contourForm.outputName.trim() || `${source.name}（等高线）`
  }
  return source.name
}

function computeOutputNote(): string {
  if (tool.value.key === 'terrain') {
    return '地形瓦片就地写回源数据集，不创建派生数据集（输出名称沿用源数据集）'
  }
  if (tool.value.key === 'reproject') {
    const label = CATEGORY_LABELS[selectedSource.value?.category ?? tool.value.category]
    return `后端将自动创建派生${label}数据集（与源同类别），目标坐标系 EPSG:${reprojectSridEffective.value}；完成后到「${label}数据集」查看并发布`
  }
  if (tool.value.key === 'simplify') {
    return '后端将自动创建派生矢量数据集，完成后到「矢量数据集」查看并发布'
  }
  if (tool.value.key === 'contour') {
    return '后端将自动从地形 DEM 派生矢量数据集（等高线要素），完成后到「矢量数据集」查看并发布'
  }
  return '后端将自动创建派生数据集，任务 datasetId 指向该目标数据集；完成后可在对应数据集页查看并发布'
}

function computeOutputGuide(): string {
  if (tool.value.key === 'reproject') {
    const label = CATEGORY_LABELS[selectedSource.value?.category ?? tool.value.category]
    return `${label}数据集`
  }
  return tool.value.outputGuide
}

function formatNumberText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—'
  return String(Number(value))
}

const summaryParams = computed<{ label: string; code: string; value: string }[]>(() => {
  if (tool.value.key === 'imagery') {
    return [
      { label: '层级范围', code: 'minZoom / maxZoom', value: `${imageryForm.minZoom ?? '—'} → ${imageryForm.maxZoom ?? '—'}` },
      { label: '输出格式', code: 'format', value: imageryForm.format },
      { label: '瓦片尺寸', code: 'tileSize', value: String(imageryForm.tileSize) },
      { label: '重采样', code: 'resampling', value: imageryForm.resampling },
    ]
  }
  if (tool.value.key === 'terrain') {
    return [
      {
        label: '目标格式',
        code: 'format',
        value: terrainForm.format === 'quantized_mesh' ? 'Quantized-Mesh（quantized_mesh）' : 'Terrain-RGB（terrain_rgb）',
      },
      { label: '层级范围', code: 'minZoom / maxZoom', value: `${terrainForm.minZoom ?? '—'} → ${terrainForm.maxZoom ?? '—'}` },
    ]
  }
  if (tool.value.key === 'model') {
    return [
      { label: '目标格式', code: 'targetFormat', value: modelForm.targetFormat },
      { label: '上轴', code: 'upAxis', value: modelForm.upAxis },
      { label: '缩放', code: 'scale', value: String(modelForm.scale ?? '—') },
      { label: 'Draco 压缩', code: 'draco', value: modelForm.draco ? '开启' : '关闭' },
    ]
  }
  if (tool.value.key === 'reproject') {
    return [
      { label: '目标坐标系', code: 'targetSrid', value: `EPSG:${reprojectSridEffective.value}` },
    ]
  }
  if (tool.value.key === 'simplify') {
    return [
      { label: '抽稀容差', code: 'tolerance', value: formatNumberText(simplifyForm.tolerance) },
      { label: '保留拓扑', code: 'preserveTopology', value: simplifyForm.preserveTopology ? '开启' : '关闭' },
    ]
  }
  if (tool.value.key === 'contour') {
    return [
      { label: '等高距', code: 'interval', value: `${formatNumberText(contourForm.interval)} 米` },
      { label: '高程字段', code: 'elevationField', value: contourForm.elevationField.trim() || '—' },
    ]
  }
  const extrudeBase = (extrudeForm.baseHeightField || '').trim()
  const extrudeParams = [
    { label: '高度字段', code: 'heightField', value: (extrudeForm.heightField || '').trim() || '—' },
    ...(extrudeBase ? [{ label: '基底高程字段', code: 'baseHeightField', value: extrudeBase }] : []),
    { label: '高度缩放', code: 'heightScale', value: String(extrudeForm.heightScale ?? '—') },
    { label: '默认高度', code: 'defaultHeight', value: `${extrudeForm.defaultHeight ?? '—'} 米` },
    { label: '白模颜色', code: 'color', value: extrudeForm.color.trim() || '#E2E8F0' },
  ]
  return extrudeParams
})

const outputNameEffective = computed(() => computeOutputName())
const outputNoteEffective = computed(() => computeOutputNote())

function buildPayload(): CreateJobRequest | null {
  const source = selectedSource.value
  if (!source) return null
  if (tool.value.key === 'imagery') {
    const outputName = imageryForm.outputName.trim()
    return {
      datasetId: source.id,
      jobType: 'build_imagery_tiles',
      params: {
        minZoom: Number(imageryForm.minZoom),
        maxZoom: Number(imageryForm.maxZoom),
        format: imageryForm.format,
        tileSize: Number(imageryForm.tileSize),
        resampling: imageryForm.resampling,
        ...(outputName ? { outputName } : {}),
      },
    }
  }
  if (tool.value.key === 'terrain') {
    return {
      datasetId: source.id,
      jobType: 'build_terrain',
      params: {
        format: terrainForm.format,
        minZoom: Number(terrainForm.minZoom),
        maxZoom: Number(terrainForm.maxZoom),
      },
    }
  }
  if (tool.value.key === 'model') {
    const outputName = modelForm.outputName.trim()
    return {
      datasetId: source.id,
      jobType: 'convert_model_3d',
      params: {
        targetFormat: modelForm.targetFormat,
        upAxis: modelForm.upAxis,
        scale: Number(modelForm.scale),
        draco: Boolean(modelForm.draco),
        ...(outputName ? { outputName } : {}),
      },
    }
  }
  if (tool.value.key === 'reproject') {
    const outputName = reprojectForm.outputName.trim()
    return {
      datasetId: source.id,
      jobType: 'reproject',
      params: {
        targetSrid: Number(reprojectForm.targetSrid),
        ...(outputName ? { outputName } : {}),
      },
    }
  }
  if (tool.value.key === 'simplify') {
    const outputName = simplifyForm.outputName.trim()
    return {
      datasetId: source.id,
      jobType: 'simplify',
      params: {
        tolerance: Number(simplifyForm.tolerance),
        preserveTopology: Boolean(simplifyForm.preserveTopology),
        ...(outputName ? { outputName } : {}),
      },
    }
  }
  if (tool.value.key === 'contour') {
    const outputName = contourForm.outputName.trim()
    return {
      datasetId: source.id,
      jobType: 'contour',
      params: {
        interval: Number(contourForm.interval),
        elevationField: contourForm.elevationField.trim(),
        ...(outputName ? { outputName } : {}),
      },
    }
  }
  const baseField = (extrudeForm.baseHeightField || '').trim()
  return {
    datasetId: source.id,
    jobType: 'extrude_3dtiles',
    params: {
      heightField: (extrudeForm.heightField || '').trim(),
      ...(baseField ? { baseHeightField: baseField } : {}),
      heightScale: Number(extrudeForm.heightScale),
      defaultHeight: Number(extrudeForm.defaultHeight),
      outputName: extrudeForm.outputName.trim(),
      color: extrudeForm.color.trim(),
    },
  }
}

function successMessage(job: GisJob): string {
  const id = job?.id ? `（#${job.id}）` : ''
  switch (tool.value.key) {
    case 'imagery':
      return `影像瓦片切片任务已提交${id}，已创建派生影像数据集，完成后请到「栅格影像数据集」查看并发布`
    case 'terrain':
      return `地形切片任务已提交${id}，完成后请到「栅格地形数据集」查看并发布 Terrain 图层`
    case 'model':
      return `三维模型格式转换任务已提交${id}，已创建派生三维模型数据集，完成后请到「三维模型数据集」查看并发布`
    case 'reproject':
      return `坐标系重投影任务已提交${id}，已创建派生数据集，完成后请到对应数据集页查看并发布`
    case 'simplify':
      return `矢量抽稀简化任务已提交${id}，已创建派生矢量数据集，完成后请到「矢量数据集」查看并发布`
    case 'contour':
      return `DEM 等高线提取任务已提交${id}，已创建派生矢量数据集，完成后请到「矢量数据集」查看并发布`
    default:
      return `白模生成任务已提交${id}，完成后请到「三维模型数据集」查看并发布 3D Tiles 图层`
  }
}

async function submit() {
  if (submitting.value) return
  if (!selectedSource.value) {
    step.value = 0
    sourceError.value = '源数据不可用，请重新选择'
    return
  }
  if (!validateCurrent()) return
  const payload = buildPayload()
  if (!payload) return
  const snapshot: SubmittedInfo = {
    job: { id: 0 } as GisJob,
    sourceName: selectedSource.value.name,
    outputName: computeOutputName(),
    outputNote: computeOutputNote(),
    outputGuide: computeOutputGuide(),
  }
  submitting.value = true
  submitError.value = ''
  try {
    const job = await createJob(payload)
    submittedInfo.value = { ...snapshot, job }
    message.success(successMessage(job))
    emit('submitted', job)
    await scrollTop()
  } catch {
    submitError.value = '提交失败：请检查参数或稍后重试（服务端校验/网络异常详情见页面提示）。'
  } finally {
    submitting.value = false
  }
}

async function restartTool() {
  submittedInfo.value = null
  step.value = 0
  sourceId.value = null
  sourceError.value = ''
  submitError.value = ''
  advancedOpen.value = false
  clearErrors()
  resetParamsForSource()
  void loadDatasets(true)
  await scrollTop()
}

function goTask() {
  const job = submittedInfo.value?.job
  if (!job) return
  void router.push({
    path: '/jobs',
    query: job.datasetId !== null && job.datasetId !== undefined ? { datasetId: String(job.datasetId) } : {},
  })
}

onMounted(async () => {
  await loadDatasets()
  const initialId = props.initialDatasetId
  if (initialId !== null && initialId !== undefined && sourceId.value === null) {
    const matched = datasets.value.find((dataset) => dataset.id === initialId)
    if (matched) selectSource(matched)
  }
})
</script>

<template>
  <div class="mx-auto w-full max-w-3xl space-y-3" data-studio-wizard :data-tool="tool.key">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <NButton secondary size="small" data-back-tools @click="goBackToList">
        <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
        返回工具列表
      </NButton>
      <span class="font-mono-code text-[11px] tracking-[0.16em] text-slate-500">
        Data Studio <span class="text-slate-600">/</span> {{ tool.english }}
      </span>
    </div>

    <NCard size="small" class="hud-card studio-wizard-card" content-style="padding: 22px 24px;">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="flex min-w-0 items-start gap-3">
          <div
            class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border"
            :class="[tool.accentBg, tool.accentBorder, tool.accentText]"
          >
            <NIcon size="24"><component :is="tool.icon" /></NIcon>
          </div>
          <div class="min-w-0">
            <h2 class="m-0 text-lg font-semibold text-slate-100">{{ tool.title }}</h2>
            <p class="m-0 mt-1 text-xs leading-relaxed text-slate-400">{{ tool.description }}</p>
          </div>
        </div>
        <div class="flex flex-col items-end gap-1">
          <NTag size="small" :bordered="false" type="info" class="font-mono-code">{{ tool.jobType }}</NTag>
          <span class="font-mono-code text-[10px] text-slate-500">heavy 队列 · 3 步完成</span>
        </div>
      </div>

      <div class="mt-5" data-wizard-steps>
        <NSteps
          :current="submittedInfo ? 3 : step + 1"
          :status="submittedInfo ? 'finish' : 'process'"
          size="small"
        >
          <NStep title="选择源数据" description="仅显示 ready 数据" />
          <NStep title="配置参数" description="核心参数 + 高级选项" />
          <NStep title="确认并提交" description="核对摘要后提交任务" />
        </NSteps>
      </div>

      <!-- 提交成功 -->
      <div v-if="submittedInfo" class="mt-6" data-wizard-success>
        <div class="mx-auto max-w-xl rounded-xl border border-emerald-400/25 bg-emerald-500/[0.06] px-5 py-6 text-center sm:px-8">
          <div class="mx-auto flex h-14 w-14 items-center justify-center rounded-full border border-emerald-400/40 bg-emerald-500/15 text-emerald-300">
            <NIcon size="32"><CheckmarkCircleOutline /></NIcon>
          </div>
          <h3 class="m-0 mt-3 text-base font-semibold text-slate-100">任务已提交</h3>
          <p class="m-0 mt-1.5 text-xs leading-relaxed text-slate-400">
            {{ tool.title }}任务已进入 heavy 队列，可随时查看进度；完成后到「{{ submittedInfo.outputGuide }}」查看并发布图层。
          </p>

          <div class="studio-success-meta mx-auto mt-4 space-y-2 rounded-lg border border-cyan-500/15 bg-[#0b1426]/40 p-3 text-left text-xs">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-slate-500">任务编号</span>
              <span class="font-mono-code text-sm font-semibold text-cyan-200">#{{ submittedInfo.job.id }}</span>
            </div>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-slate-500">处理方式</span>
              <span class="text-slate-200">{{ tool.title }} <code class="font-mono-code text-[11px] text-slate-400">{{ tool.jobType }}</code></span>
            </div>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-slate-500">输出数据集</span>
              <span class="text-slate-200">{{ submittedInfo.outputName }}</span>
            </div>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-slate-500">当前状态</span>
              <StatusBadge kind="jobStatus" :value="submittedInfo.job.status" />
            </div>
          </div>

          <div class="mt-5 flex flex-wrap justify-center gap-2">
            <NButton type="primary" @click="goTask">
              <template #icon><NIcon><PlayOutline /></NIcon></template>
              查看任务进度
            </NButton>
            <NButton secondary @click="goBackToList">
              <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
              返回工坊
            </NButton>
            <NButton secondary @click="restartTool">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              再处理一个
            </NButton>
          </div>
          <p class="m-0 mt-3 text-[11px] leading-relaxed text-slate-500">
            需要调整参数或处理其他数据？点击「再处理一个」重新选择源数据；也可以返回工坊选择其他工具。
          </p>
        </div>
      </div>

      <template v-else>
        <!-- 第 1 步：选择源数据 -->
        <div v-if="step === 0" class="mt-5" data-wizard-step="1">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 class="m-0 text-sm font-semibold text-slate-100">选择源数据</h3>
              <p class="m-0 mt-1 text-[11px] leading-relaxed text-slate-400">
                仅展示当前工具支持且状态为 ready 的{{ tool.sourceLabel }}数据集；选中后进入参数配置。
              </p>
            </div>
            <NButton size="tiny" secondary :loading="datasetsLoading" @click="loadDatasets()">
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              刷新列表
            </NButton>
          </div>

          <NAlert v-if="datasetsError" type="warning" class="mt-3">
            <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span>{{ datasetsError }}</span>
              <NButton size="tiny" secondary @click="loadDatasets()">重新加载</NButton>
            </div>
          </NAlert>

          <div v-else-if="datasetsLoading && !datasetsLoaded" class="flex justify-center py-10">
            <NSpin size="small" />
          </div>

          <div v-else-if="datasetsLoaded && datasets.length === 0" class="mt-3 rounded-xl border border-dashed border-cyan-500/20 px-4 py-5 text-center" data-empty-source>
            <EmptyState
              :text="`暂无可用的 ready ${tool.sourceLabel}数据集`"
              hint="请先上传并等待处理完成，再回到数据工坊选择这个工具。"
            />
            <div class="flex flex-wrap justify-center gap-2 pb-2">
              <template v-if="uploadLinks.length > 1">
                <NButton
                  v-for="(link, index) in uploadLinks"
                  :key="link.category"
                  :type="index === 0 ? 'primary' : 'default'"
                  :secondary="index > 0"
                  :data-upload-link="link.category"
                  @click="goUpload(link)"
                >
                  <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
                  去上传{{ link.label }}
                </NButton>
              </template>
              <NButton v-else type="primary" data-upload-link @click="goUpload(uploadLinks[0])">
                <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
                去上传数据集
              </NButton>
            </div>
            <p class="m-0 mt-2 text-[11px] text-slate-500">
              将前往{{ uploadTargetsLabel }}页面，上传后完成入库/处理即可变为 ready。
            </p>
          </div>

          <div v-else class="mt-3 space-y-2" role="radiogroup" aria-label="选择源数据">
            <button
              v-for="dataset in datasets"
              :key="dataset.id"
              type="button"
              role="radio"
              :aria-checked="sourceId === dataset.id ? 'true' : 'false'"
              :data-source-id="dataset.id"
              class="studio-source-option"
              :class="{ 'is-selected': sourceId === dataset.id }"
              @click="selectSource(dataset)"
            >
              <div class="flex min-w-0 items-start gap-3">
                <div
                  class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border"
                  :class="[tool.accentBg, tool.accentBorder, tool.accentText]"
                >
                  <NIcon size="19"><component :is="tool.icon" /></NIcon>
                </div>
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="text-sm font-medium text-slate-100">{{ dataset.name }}</span>
                    <span class="font-mono-code text-[11px] text-slate-500">#{{ dataset.id }}</span>
                    <NTag v-if="dataset.sourceDatasetId" size="tiny" :bordered="false" type="info">派生数据集</NTag>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-500">
                    <span>{{ CATEGORY_LABELS[dataset.category] }} · ready</span>
                    <span class="text-slate-600">·</span>
                    <span>可被「{{ tool.title }}」读取</span>
                  </div>
                </div>
              </div>
              <span class="studio-radio-dot" :class="{ 'is-selected': sourceId === dataset.id }">
                <NIcon v-if="sourceId === dataset.id" size="13"><CheckmarkOutline /></NIcon>
              </span>
            </button>
          </div>

          <NAlert v-if="sourceError" type="error" class="mt-3" :show-icon="true">
            <span class="text-xs">{{ sourceError }}</span>
          </NAlert>

          <div v-if="datasets.length > 0" class="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-500">
            <span>没找到需要的{{ tool.sourceLabel }}数据？</span>
            <span
              v-for="(link, index) in uploadLinks"
              :key="link.category"
              class="inline-flex items-center gap-1.5"
            >
              <span v-if="index > 0" class="text-slate-600">/</span>
              <button
                type="button"
                class="cursor-pointer border-0 bg-transparent p-0 text-cyan-300 underline underline-offset-2"
                :data-upload-link="link.category"
                @click="goUpload(link)"
              >
                去「{{ link.label }}」上传
              </button>
            </span>
          </div>
        </div>

        <!-- 第 2 步：配置参数 -->
        <div v-else-if="step === 1" class="mt-5" data-wizard-step="2">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 class="m-0 text-sm font-semibold text-slate-100">配置参数</h3>
              <p class="m-0 mt-1 text-[11px] leading-relaxed text-slate-400">
                先填写核心参数；低频设置已收进下方「高级选项」，默认值通常可直接使用。
              </p>
            </div>
            <div class="studio-source-pill">
              <span class="text-slate-500">源数据</span>
              <span class="font-mono-code text-[11px] text-cyan-200">#{{ selectedSource?.id }} · {{ selectedSource?.name }}</span>
            </div>
          </div>

          <NForm class="mt-3" label-placement="top" size="small">
            <!-- 影像瓦片切片：核心参数 -->
            <template v-if="tool.key === 'imagery'">
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="最小层级 minZoom（0–22，默认 0）"
                  :validation-status="errors.minZoom ? 'error' : undefined"
                  :feedback="errors.minZoom"
                >
                  <NInputNumber
                    v-model:value="imageryForm.minZoom"
                    :min="0"
                    :max="22"
                    :step="1"
                    :precision="0"
                    class="w-full"
                    placeholder="0"
                  />
                </NFormItem>
                <NFormItem
                  label="最大层级 maxZoom（0–22，默认 14）"
                  :validation-status="errors.maxZoom ? 'error' : undefined"
                  :feedback="errors.maxZoom"
                >
                  <NInputNumber
                    v-model:value="imageryForm.maxZoom"
                    :min="0"
                    :max="22"
                    :step="1"
                    :precision="0"
                    class="w-full"
                    placeholder="14"
                  />
                </NFormItem>
              </div>
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="输出格式 format（默认 png）"
                  :validation-status="errors.format ? 'error' : undefined"
                  :feedback="errors.format"
                >
                  <NSelect v-model:value="imageryForm.format" :options="imageryFormatOptions" />
                </NFormItem>
                <NFormItem
                  label="输出数据集名称 outputName（可选）"
                  :validation-status="errors.outputName ? 'error' : undefined"
                  :feedback="errors.outputName"
                >
                  <NInput
                    v-model:value="imageryForm.outputName"
                    maxlength="160"
                    show-count
                    :placeholder="imageryOutputPlaceholder"
                  />
                </NFormItem>
              </div>
              <div class="studio-hint">
                层级范围为 0–22 的整数，且 minZoom 不能大于 maxZoom；format 可选 png / webp / jpg。输出名称留空时由后端命名为「源名称（影像切片）」。
              </div>
            </template>

            <!-- 地形切片：核心参数 -->
            <template v-else-if="tool.key === 'terrain'">
              <NFormItem
                label="目标格式 format（Quantized-Mesh / Terrain-RGB）"
                required
                :validation-status="errors.format ? 'error' : undefined"
                :feedback="errors.format"
              >
                <NSelect v-model:value="terrainForm.format" :options="terrainFormatOptions" />
              </NFormItem>
              <NAlert v-if="terrainForm.format === 'quantized_mesh'" type="warning" class="mb-3" :show-icon="true">
                <div class="text-[11px] leading-relaxed">
                  当前 <code class="font-mono-code">gis-processor</code> 镜像尚未集成 Quantized-Mesh 生成工具，选择
                  <code class="font-mono-code">quantized_mesh</code> 后任务可能失败并提示暂不可用；当前可直接使用
                  <code class="font-mono-code">terrain_rgb</code>（Terrain-RGB PNG 瓦片 + layer.json）。
                </div>
              </NAlert>
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="最小层级 minZoom（0–22，默认 0）"
                  :validation-status="errors.minZoom ? 'error' : undefined"
                  :feedback="errors.minZoom"
                >
                  <NInputNumber
                    v-model:value="terrainForm.minZoom"
                    :min="0"
                    :max="22"
                    :step="1"
                    :precision="0"
                    class="w-full"
                    placeholder="0"
                  />
                </NFormItem>
                <NFormItem
                  label="最大层级 maxZoom（0–22，默认 10）"
                  :validation-status="errors.maxZoom ? 'error' : undefined"
                  :feedback="errors.maxZoom"
                >
                  <NInputNumber
                    v-model:value="terrainForm.maxZoom"
                    :min="0"
                    :max="22"
                    :step="1"
                    :precision="0"
                    class="w-full"
                    placeholder="10"
                  />
                </NFormItem>
              </div>
              <div class="studio-hint">
                地形瓦片直接写回源地形数据集（不创建派生数据集）。Terrain-RGB 为当前推荐且可用的格式；层级范围 0–22、minZoom ≤ maxZoom。
              </div>
            </template>

            <!-- 三维模型格式转换：核心参数 -->
            <template v-else-if="tool.key === 'model'">
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="目标格式 targetFormat（glb / gltf / obj / 3dtiles）"
                  required
                  :validation-status="errors.targetFormat ? 'error' : undefined"
                  :feedback="errors.targetFormat"
                >
                  <NSelect v-model:value="modelForm.targetFormat" :options="modelTargetFormatOptions" />
                </NFormItem>
                <NFormItem
                  label="上轴 upAxis（Y / Z，默认 Y）"
                  :validation-status="errors.upAxis ? 'error' : undefined"
                  :feedback="errors.upAxis"
                >
                  <NSelect v-model:value="modelForm.upAxis" :options="modelUpAxisOptions" />
                </NFormItem>
              </div>
              <NFormItem
                label="输出数据集名称 outputName（可选，派生三维模型数据集名）"
                :validation-status="errors.outputName ? 'error' : undefined"
                :feedback="errors.outputName"
              >
                <NInput
                  v-model:value="modelForm.outputName"
                  maxlength="160"
                  show-count
                  :placeholder="modelOutputPlaceholder"
                />
              </NFormItem>
              <div class="studio-hint">
                targetFormat 默认 glb；upAxis 默认 Y（可选 Z）。输出名称留空时由后端命名为「源名称（目标格式大写）」。源模型数据集缺少 rawKey 时后端会拒绝转换。
              </div>
            </template>

            <!-- 矢量生成白模：核心参数 -->
            <template v-else-if="tool.key === 'extrude'">
              <div v-if="extrudeFieldsLoading" class="mb-2 flex items-center gap-2 text-[11px] text-slate-400">
                <NSpin size="small" /> 正在读取数据集字段列表（metaJson）…
              </div>
              <NFormItem
                label="高度字段 heightField（必填，数值型属性）"
                required
                :validation-status="errors.heightField ? 'error' : undefined"
                :feedback="errors.heightField"
              >
                <NSelect
                  v-model:value="extrudeForm.heightField"
                  filterable
                  tag
                  clearable
                  :loading="extrudeFieldsLoading"
                  :options="heightFieldOptions"
                  placeholder="请选择或输入高度字段 heightField"
                />
              </NFormItem>
              <div v-if="!extrudeFieldsLoading && extrudeFields.length === 0" class="-mt-2 mb-3 text-[11px] text-amber-300/90">
                metaJson 中未解析到字段列表：可直接输入字段名（须为合法属性名，如 height）。
              </div>
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="高度缩放 heightScale（默认 1.0）"
                  :validation-status="errors.heightScale ? 'error' : undefined"
                  :feedback="errors.heightScale"
                >
                  <NInputNumber
                    v-model:value="extrudeForm.heightScale"
                    :min="0.01"
                    :max="1000"
                    :step="0.1"
                    :precision="2"
                    class="w-full"
                    placeholder="1.0"
                  />
                </NFormItem>
                <NFormItem
                  label="默认高度 defaultHeight（米，默认 10.0）"
                  :validation-status="errors.defaultHeight ? 'error' : undefined"
                  :feedback="errors.defaultHeight"
                >
                  <NInputNumber
                    v-model:value="extrudeForm.defaultHeight"
                    :min="0"
                    :max="10000"
                    :step="0.5"
                    :precision="2"
                    class="w-full"
                    placeholder="10.0"
                  />
                </NFormItem>
              </div>
              <NFormItem
                label="输出数据集名称 outputName（派生 model_3d 数据集名）"
                :validation-status="errors.outputName ? 'error' : undefined"
                :feedback="errors.outputName"
              >
                <NInput
                  v-model:value="extrudeForm.outputName"
                  maxlength="160"
                  show-count
                  placeholder="例如：城市建筑白模"
                />
              </NFormItem>
              <div class="studio-hint">
                heightField 为必填的数值型属性；heightScale 默认 1.0、defaultHeight 默认 10.0（米）。字段列表读取自数据集详情的 metaJson，可按名称搜索或直接输入。
              </div>
            </template>

            <!-- 坐标系重投影：核心参数（targetSrid + outputName，共 2 项） -->
            <template v-else-if="tool.key === 'reproject'">
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="目标坐标系 targetSrid（2000–100000，默认 4490）"
                  required
                  :validation-status="errors.targetSrid ? 'error' : undefined"
                  :feedback="errors.targetSrid"
                >
                  <NInputNumber
                    v-model:value="reprojectForm.targetSrid"
                    :step="1"
                    class="w-full"
                    placeholder="4490"
                    data-param="targetSrid"
                  />
                </NFormItem>
                <NFormItem
                  label="输出数据集名称 outputName（可选）"
                  :validation-status="errors.outputName ? 'error' : undefined"
                  :feedback="errors.outputName"
                >
                  <NInput
                    v-model:value="reprojectForm.outputName"
                    maxlength="160"
                    show-count
                    :placeholder="reprojectOutputPlaceholder"
                    data-param="outputName"
                  />
                </NFormItem>
              </div>
              <div class="studio-hint">
                targetSrid 须为 2000–100000 的整数，默认 4490（EPSG:4490）；输出名称留空时由后端命名为「源名称（EPSG:{targetSrid}）」，当前默认「{{ reprojectDefaultOutputName }}」。派生数据集与源数据集同类别（矢量 → 矢量，影像 → 影像），提交后自动注入源/目标 ID 并进入 heavy 队列。
              </div>
            </template>

            <!-- 矢量抽稀简化：核心参数（tolerance + preserveTopology + outputName，共 3 项） -->
            <template v-else-if="tool.key === 'simplify'">
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="抽稀容差 tolerance（大于 0，默认 0.0001）"
                  required
                  :validation-status="errors.tolerance ? 'error' : undefined"
                  :feedback="errors.tolerance"
                >
                  <NInputNumber
                    v-model:value="simplifyForm.tolerance"
                    :step="0.0001"
                    :precision="6"
                    class="w-full"
                    placeholder="0.0001"
                    data-param="tolerance"
                  />
                </NFormItem>
                <NFormItem label="保留拓扑 preserveTopology（默认开启）">
                  <div class="flex min-h-[34px] flex-wrap items-center gap-2">
                    <NSwitch v-model:value="simplifyForm.preserveTopology" data-param="preserveTopology">
                      <template #checked>开启</template>
                      <template #unchecked>关闭</template>
                    </NSwitch>
                    <span class="text-[11px] text-slate-500">
                      {{ simplifyForm.preserveTopology ? '开启：抽稀时保留拓扑关系，避免自相交' : '关闭：不保留拓扑，可能产生几何自相交' }}
                    </span>
                  </div>
                </NFormItem>
              </div>
              <NFormItem
                label="输出数据集名称 outputName（可选）"
                :validation-status="errors.outputName ? 'error' : undefined"
                :feedback="errors.outputName"
              >
                <NInput
                  v-model:value="simplifyForm.outputName"
                  maxlength="160"
                  show-count
                  :placeholder="simplifyOutputPlaceholder"
                  data-param="outputName"
                />
              </NFormItem>
              <div class="studio-hint">
                tolerance 须为大于 0 的有限数值，默认 0.0001（步进 0.0001，最多 6 位小数）；preserveTopology 默认开启，关闭后可能产生自相交。输出名称留空时由后端命名为「源名称（抽稀）」，派生 vector 数据集。
              </div>
            </template>

            <!-- DEM 等高线提取：核心参数（interval + elevationField + outputName，共 3 项） -->
            <template v-else-if="tool.key === 'contour'">
              <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                <NFormItem
                  label="等高距 interval（米，大于 0，默认 50.0）"
                  required
                  :validation-status="errors.interval ? 'error' : undefined"
                  :feedback="errors.interval"
                >
                  <NInputNumber
                    v-model:value="contourForm.interval"
                    :step="5"
                    :precision="2"
                    class="w-full"
                    placeholder="50"
                    data-param="interval"
                  />
                </NFormItem>
                <NFormItem
                  label="高程字段 elevationField（默认 elevation）"
                  required
                  :validation-status="errors.elevationField ? 'error' : undefined"
                  :feedback="errors.elevationField"
                >
                  <NInput
                    v-model:value="contourForm.elevationField"
                    placeholder="elevation"
                    data-param="elevationField"
                  />
                </NFormItem>
              </div>
              <NFormItem
                label="输出数据集名称 outputName（可选）"
                :validation-status="errors.outputName ? 'error' : undefined"
                :feedback="errors.outputName"
              >
                <NInput
                  v-model:value="contourForm.outputName"
                  maxlength="160"
                  show-count
                  :placeholder="contourOutputPlaceholder"
                  data-param="outputName"
                />
              </NFormItem>
              <div class="studio-hint">
                interval 须为大于 0 的数值（单位米，默认 50.0，步进 5，最多 2 位小数）；elevationField 默认 elevation，须以字母或下划线开头、仅含字母/数字/下划线且不超过 64 位，可选用地形数据集 metaJson 中的高程字段名（如 elevation）。输出名称留空时由后端命名为「源名称（等高线）」，后端将从地形 DEM 派生 vector 等高线数据集。
              </div>
            </template>

            <!-- 高级选项（默认折叠） -->
            <div class="studio-advanced mt-3">
              <button
                type="button"
                class="studio-advanced-toggle"
                :aria-expanded="advancedOpen ? 'true' : 'false'"
                aria-controls="studio-advanced-panel"
                data-advanced-toggle
                @click="advancedOpen = !advancedOpen"
              >
                <NIcon class="text-slate-400"><OptionsOutline /></NIcon>
                <span class="font-medium text-slate-200">高级选项</span>
                <span class="ml-1 text-[11px] text-slate-500">{{ advancedHint }}</span>
                <NIcon class="ml-auto text-slate-500 transition-transform" :class="{ 'rotate-180': advancedOpen }">
                  <ChevronDownOutline />
                </NIcon>
              </button>

              <div v-if="advancedOpen" id="studio-advanced-panel" class="studio-advanced-panel mt-2" data-advanced-panel>
                <template v-if="tool.key === 'imagery'">
                  <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                    <NFormItem
                      label="瓦片尺寸 tileSize（默认 256）"
                      :validation-status="errors.tileSize ? 'error' : undefined"
                      :feedback="errors.tileSize"
                    >
                      <NSelect v-model:value="imageryForm.tileSize" :options="imageryTileSizeOptions" />
                    </NFormItem>
                    <NFormItem
                      label="重采样 resampling（默认 bilinear）"
                      :validation-status="errors.resampling ? 'error' : undefined"
                      :feedback="errors.resampling"
                    >
                      <NSelect v-model:value="imageryForm.resampling" :options="imageryResamplingOptions" />
                    </NFormItem>
                  </div>
                  <div class="studio-hint">
                    tileSize：256（兼容性好，默认）/ 512（更清晰、体积更大）；resampling：bilinear（双线性，平滑，默认）/ nearest（最近邻，保留原始像元）/ cubic（三次卷积，更锐利）。
                  </div>
                </template>

                <template v-else-if="tool.key === 'terrain'">
                  <NAlert type="info" :bordered="false" :show-icon="true">
                    <div class="text-[11px] leading-relaxed">
                      当前地形切片工具没有额外高级参数：只需选择目标格式与层级范围。稍后可在任务中心或数据集页查看产物与发布图层。
                    </div>
                  </NAlert>
                </template>

                <template v-else-if="tool.key === 'model'">
                  <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                    <NFormItem
                      label="缩放 scale（默认 1.0）"
                      :validation-status="errors.scale ? 'error' : undefined"
                      :feedback="errors.scale"
                    >
                      <NInputNumber
                        v-model:value="modelForm.scale"
                        :min="0.01"
                        :max="1000"
                        :step="0.1"
                        :precision="2"
                        class="w-full"
                        placeholder="1.0"
                      />
                    </NFormItem>
                    <NFormItem label="Draco 压缩 draco（默认关闭）">
                      <div class="flex h-[34px] items-center gap-2">
                        <NSwitch v-model:value="modelForm.draco">
                          <template #checked>开启</template>
                          <template #unchecked>关闭</template>
                        </NSwitch>
                        <span class="text-[11px] text-slate-500">{{ modelForm.draco ? '开启 Draco 网格压缩' : '不启用 Draco' }}</span>
                      </div>
                    </NFormItem>
                  </div>
                  <div class="studio-hint">
                    scale 必须大于 0（默认 1.0）；draco 为布尔开关（默认关闭），用于压缩网格体积。通常保持默认值即可。
                  </div>
                </template>

                <template v-else-if="tool.key === 'extrude'">
                  <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                    <NFormItem
                      label="基底高程字段 baseHeightField（可选，缺省按 0 处理）"
                      :validation-status="errors.baseHeightField ? 'error' : undefined"
                      :feedback="errors.baseHeightField"
                    >
                      <NSelect
                        v-model:value="extrudeForm.baseHeightField"
                        filterable
                        tag
                        clearable
                        :loading="extrudeFieldsLoading"
                        :options="baseHeightFieldOptions"
                        placeholder="可选：选择或输入 baseHeightField"
                      />
                    </NFormItem>
                    <NFormItem
                      label="白模颜色 color（默认 #E2E8F0）"
                      :validation-status="errors.color ? 'error' : undefined"
                      :feedback="errors.color"
                    >
                      <div class="flex w-full items-center gap-2">
                        <NColorPicker
                          v-model:value="extrudeForm.color"
                          :show-alpha="false"
                          :modes="['hex']"
                          class="w-24"
                        />
                        <NInput
                          v-model:value="extrudeForm.color"
                          placeholder="#E2E8F0"
                          class="font-mono-code"
                          aria-label="白模颜色 color"
                        />
                      </div>
                    </NFormItem>
                  </div>
                  <div class="studio-hint">
                    baseHeightField 可选，留空不发送（后端按 0 处理）；color 支持 #RGB 或 #RRGGBB，默认 #E2E8F0。
                  </div>
                </template>

                <template v-else-if="tool.key === 'reproject' || tool.key === 'simplify' || tool.key === 'contour'">
                  <NAlert type="info" :bordered="false" :show-icon="true">
                    <div class="text-[11px] leading-relaxed">
                      当前工具没有额外高级参数：核心参数与输出名称已覆盖后端全部可调项，保持默认值即可直接提交。提交后可在任务中心或对应数据集页查看产物并发布图层。
                    </div>
                  </NAlert>
                </template>
              </div>
            </div>
          </NForm>
        </div>

        <!-- 第 3 步：确认并提交 -->
        <div v-else class="mt-5" data-wizard-step="3">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 class="m-0 text-sm font-semibold text-slate-100">确认并提交</h3>
              <p class="m-0 mt-1 text-[11px] leading-relaxed text-slate-400">
                请核对以下摘要，确认后将调用 <code class="font-mono-code">POST /api/v1/admin/jobs</code> 提交任务。
              </p>
            </div>
            <span class="font-mono-code text-[10px] text-slate-500">源数据 → 处理方式 → 关键参数 → 输出数据集名称</span>
          </div>

          <div class="mt-3 space-y-3">
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div class="studio-summary-block" data-summary-source>
                <div class="studio-summary-label">源数据</div>
                <div class="mt-2 flex items-start gap-2">
                  <div
                    class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border"
                    :class="[tool.accentBg, tool.accentBorder, tool.accentText]"
                  >
                    <NIcon size="17"><component :is="tool.icon" /></NIcon>
                  </div>
                  <div class="min-w-0">
                    <div class="break-words text-sm font-medium text-slate-100">{{ selectedSource?.name }}</div>
                    <div class="mt-0.5 font-mono-code text-[11px] text-slate-500">
                      #{{ selectedSource?.id }} · {{ selectedCategoryLabel }} · ready
                    </div>
                  </div>
                </div>
              </div>
              <div class="studio-summary-block" data-summary-method>
                <div class="studio-summary-label">处理方式</div>
                <div class="mt-2">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="text-sm font-medium text-slate-100">{{ tool.title }}</span>
                    <NTag size="tiny" :bordered="false" type="info" class="font-mono-code">{{ tool.jobType }}</NTag>
                  </div>
                  <div class="mt-1 text-[11px] text-slate-500">
                    {{ JOB_TYPE_LABELS[tool.jobType] }} · heavy 队列
                  </div>
                </div>
              </div>
            </div>

            <div class="studio-summary-block" data-summary-params>
              <div class="studio-summary-label">关键参数</div>
              <div class="mt-2 flex flex-wrap gap-1.5">
                <span v-for="param in summaryParams" :key="param.code" class="studio-param-chip">
                  <span class="text-slate-500">{{ param.label }} <code class="font-mono-code">{{ param.code }}</code></span>
                  <span class="font-medium text-slate-100">{{ param.value }}</span>
                </span>
              </div>
            </div>

            <div class="studio-summary-output" data-summary-output>
              <div class="flex flex-wrap items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="studio-summary-label">输出数据集名称</div>
                  <div class="mt-1.5 break-words text-base font-semibold text-cyan-200">{{ outputNameEffective }}</div>
                  <div class="mt-1 text-[11px] leading-relaxed text-slate-500">{{ outputNoteEffective }}</div>
                </div>
                <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-cyan-400/30 bg-cyan-500/10 text-cyan-300">
                  <NIcon size="19"><InformationCircleOutline /></NIcon>
                </div>
              </div>
            </div>
          </div>

          <NAlert v-if="tool.key === 'terrain' && terrainForm.format === 'quantized_mesh'" type="warning" class="mt-3" :show-icon="true">
            <div class="text-[11px] leading-relaxed">
              当前镜像尚未集成 Quantized-Mesh 生成工具，提交后任务可能失败；如非必要，建议返回上一步改用 Terrain-RGB。
            </div>
          </NAlert>
          <NAlert v-if="submitError" type="error" class="mt-3" :show-icon="true">
            <span class="text-xs">{{ submitError }}</span>
          </NAlert>
          <div class="studio-hint mt-3">
            提交后停留本页并展示「查看任务进度 / 返回工坊 / 再处理一个」引导；本次任务也会立即出现在「最近任务」列表中。
          </div>
        </div>

        <!-- 向导底部操作 -->
        <div class="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-cyan-500/10 pt-4">
          <span class="font-mono-code text-[10px] text-slate-500">
            jobType = {{ tool.jobType }} · heavy 队列 · 统一入口 POST /api/v1/admin/jobs
          </span>
          <NSpace :size="8">
            <NButton v-if="step > 0" secondary :disabled="submitting" @click="prevStep">
              <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
              上一步
            </NButton>
            <NButton v-if="step === 0" type="primary" @click="nextFromSource">
              下一步：配置参数
              <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
            </NButton>
            <NButton v-else-if="step === 1" type="primary" @click="nextFromParams">
              下一步：确认信息
              <template #icon><NIcon><ArrowForwardOutline /></NIcon></template>
            </NButton>
            <NButton v-else type="primary" :loading="submitting" :disabled="submitting" @click="submit">
              <template #icon><NIcon><PlayOutline /></NIcon></template>
              确认并提交
            </NButton>
          </NSpace>
        </div>
      </template>
    </NCard>

    <p class="m-0 text-center text-[11px] text-slate-500">
      数据工坊 · 一次只做一件事：选择工具 → 选择源数据 → 配置参数 → 确认提交；随时可返回工具列表切换其他工具。
    </p>
  </div>
</template>

<style scoped>
/* 空间分析 · 矢量抽稀简化使用 violet 作为强调色；浅色主题下加深以保证可读性 */
:global(html.light .text-violet-300) {
  color: #6d28d9;
}
</style>
