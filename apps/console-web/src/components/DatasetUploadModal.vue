<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NModal,
  NProgress,
  NRadioButton,
  NRadioGroup,
  NSpace,
  NUpload,
  NUploadDragger,
  type UploadFileInfo,
} from 'naive-ui'
import {
  ChevronDownOutline,
  CloudUploadOutline,
  FolderOutline,
  OptionsOutline,
} from '@vicons/ionicons5'
import { createDataset, presignDataset, uploadDataset } from '@/api/datasets'
import { ApiError } from '@/types/api'
import type { AssetCategory, JobType } from '@/types/domain'
import { message } from '@/utils/discrete'
import { formatBytes } from '@/utils/format'
import {
  CATEGORY_LABELS,
  DATASET_CATEGORY_PAGES,
  MODEL_3D_PACKAGE_EXTENSIONS,
  MODEL_3D_STANDALONE_EXTENSIONS,
  datasetAutoJobType,
  formatJobTypeShortLabel,
} from '@/utils/gisMeta'
import { uploadToPresignedUrl } from '@/utils/http'

const MAX_DIRECT_UPLOAD_BYTES = 100 * 1024 * 1024

const props = defineProps<{
  show: boolean
  category: AssetCategory
  /** 当前选中的数据集文件夹 ID；0/null 表示未分类（根目录）。 */
  folderId?: number | null
  /** 上传目标目录名称，用于弹窗内明确归属。 */
  folderName?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:show', val: boolean): void
  (e: 'success'): void
}>()

type UploadMode = 'presign' | 'direct'

/**
 * 上传弹窗：默认只露出「选择文件 + 数据集名称（自动取文件名，可修改）」。
 * 直传 / 预签名上传方式收进默认折叠的「高级选项」，默认仍沿用预签名直传链路：
 * 预签名 → PUT 对象存储 → 登记数据集；local 存储（40001）时自动降级为后端直传。
 */
const mode = ref<UploadMode>('presign')
const name = ref('')
const category = computed<AssetCategory>(() => props.category)
const pageMeta = computed(() => DATASET_CATEGORY_PAGES[props.category])
const selectedFile = ref<File | null>(null)
const fileList = ref<UploadFileInfo[]>([])
const isModel3d = computed(() => props.category === 'model_3d')
const isGeology = computed(() => props.category === 'geology')
/**
 * 自动任务提示：
 * - imagery / terrain 按所选文件是否 .zip 分流：已切好的瓦片包走入库任务，其余走原始数据处理；
 * - model_3d 按文件名后缀在 ingest_three_model / package_3dtiles 间分流；
 * - 以上类别未选文件时返回 null，由提示文案说明两种分支；其余类别沿用固定自动任务。
 */
const autoJobType = computed<JobType | null>(() => {
  const isDynamic = props.category === 'imagery' || props.category === 'terrain' || isModel3d.value
  if (isDynamic && !selectedFile.value) {
    return null
  }
  return datasetAutoJobType(props.category, selectedFile.value?.name)
})
const autoJobLabel = computed(() =>
  autoJobType.value ? formatJobTypeShortLabel(autoJobType.value) : '',
)
const modelStandaloneSuffixes = MODEL_3D_STANDALONE_EXTENSIONS.join(' / ')
const modelPackageSuffixes = MODEL_3D_PACKAGE_EXTENSIONS.join(' / ')
const uploading = ref(false)
const progress = ref(0)
const statusText = ref('')
const fallbackHint = ref('')
const errorText = ref('')
const fileError = ref('')
const advancedOpen = ref(false)
/** 记录最近一次由文件名自动生成的名称；用户手动改名后不再覆盖。 */
const autoName = ref('')

const exceedsDirectLimit = computed(() =>
  Boolean(selectedFile.value && selectedFile.value.size > MAX_DIRECT_UPLOAD_BYTES),
)

const modeHint = computed(() =>
  mode.value === 'direct' ? '普通上传（≤100MB）' : '大文件直传（默认）',
)

const canSubmit = computed(() => {
  if (!name.value.trim() || !selectedFile.value || uploading.value || fileError.value) return false
  if (mode.value === 'direct' && exceedsDirectLimit.value) return false
  return true
})

const acceptedExtensions = computed(() =>
  pageMeta.value.fileAccept
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean),
)

/** 提取文件扩展名（含点，小写）；无扩展名 / 仅以点开头时返回空字符串。 */
function fileExtensionOf(fileName: string): string {
  const lower = fileName.trim().toLowerCase()
  const dot = lower.lastIndexOf('.')
  if (dot <= 0 || dot === lower.length - 1) return ''
  return lower.slice(dot)
}

/** 显式兜底校验文件类型（拖拽可能绕过 accept 属性），避免把不支持的文件传给后端。 */
function isAcceptedFile(file: File): boolean {
  const exts = acceptedExtensions.value
  if (exts.length === 0) return true
  const lower = file.name.trim().toLowerCase()
  return exts.some((ext) => lower.endsWith(ext) && lower.length > ext.length)
}

/** 非法文件的中文提示：区分「没有扩展名」与「扩展名不在允许列表」。 */
function unsupportedFileMessage(file: File): string {
  const ext = fileExtensionOf(file.name)
  const hint = pageMeta.value.fileHint
  if (!ext) {
    return `文件名缺少扩展名，无法识别文件类型；支持的文件格式：${hint}`
  }
  return `文件类型不受支持（${ext}）；支持的文件格式：${hint}`
}

watch(
  () => props.show,
  (val) => {
    if (val) {
      resetForm()
    }
  },
)

/** 上传进行中禁止关闭（含 Esc），避免请求仍在进行时弹窗状态被重置。 */
function handleShowUpdate(val: boolean) {
  if (!val && uploading.value) return
  emit('update:show', val)
}

function resetForm() {
  mode.value = 'presign'
  name.value = ''
  autoName.value = ''
  advancedOpen.value = false
  selectedFile.value = null
  fileList.value = []
  uploading.value = false
  progress.value = 0
  statusText.value = ''
  fallbackHint.value = ''
  errorText.value = ''
  fileError.value = ''
}

/** 名称仍为空或仍为自动预填值时跟随文件名更新；用户手动输入的名称不会被覆盖。 */
function syncNameFromFile(raw: File | null) {
  if (!raw) {
    if (name.value && name.value === autoName.value) {
      name.value = ''
      autoName.value = ''
    }
    return
  }
  if (!name.value.trim() || name.value === autoName.value) {
    const baseName = raw.name.replace(/\.[^.]+$/, '')
    name.value = baseName
    autoName.value = baseName
  }
}

function handleFileChange(options: { fileList: UploadFileInfo[] }) {
  if (uploading.value) return
  const latest = options.fileList.slice(-1)
  const raw = latest[0]?.file ?? null
  fileError.value = ''
  errorText.value = ''

  if (raw && !isAcceptedFile(raw)) {
    fileList.value = []
    selectedFile.value = null
    syncNameFromFile(null)
    fileError.value = unsupportedFileMessage(raw)
    message.warning(fileError.value)
    return
  }

  fileList.value = latest
  selectedFile.value = raw
  syncNameFromFile(raw)
}

async function doDirectUpload(file: File, datasetName: string) {
  statusText.value = '正在上传文件…'
  progress.value = 0
  const fd = new FormData()
  fd.append('name', datasetName)
  fd.append('category', category.value)
  fd.append('file', file)
  await uploadDataset(
    fd,
    (pct) => {
      progress.value = pct
    },
    props.folderId,
  )
}

async function handleSubmit() {
  const file = selectedFile.value
  const trimmedName = name.value.trim()
  if (!file || !trimmedName || uploading.value) return

  if (!isAcceptedFile(file)) {
    fileError.value = unsupportedFileMessage(file)
    return
  }

  if (mode.value === 'direct' && file.size > MAX_DIRECT_UPLOAD_BYTES) {
    message.warning('普通上传仅支持 100MB 及以下的文件')
    return
  }

  uploading.value = true
  progress.value = 0
  fallbackHint.value = ''
  errorText.value = ''
  fileError.value = ''

  try {
    if (mode.value === 'direct') {
      await doDirectUpload(file, trimmedName)
      message.success('数据集上传成功，处理任务已自动提交')
      emit('update:show', false)
      emit('success')
      return
    }

    // Presigned direct upload to RustFS/S3: contentType must match PUT Content-Type header
    const contentType = file.type || 'application/octet-stream'
    statusText.value = '正在准备上传…'
    let presign
    try {
      presign = await presignDataset({
        filename: file.name,
        contentType,
      })
    } catch (err) {
      if (err instanceof ApiError && err.code === 40001) {
        if (file.size > MAX_DIRECT_UPLOAD_BYTES) {
          fallbackHint.value = '当前环境不支持大文件直传，请将文件缩小到 100MB 以内后重试。'
          statusText.value = ''
          return
        }
        fallbackHint.value = '当前环境不支持大文件直传，已自动改用普通上传。'
        mode.value = 'direct'
        await doDirectUpload(file, trimmedName)
        message.success('已自动改用普通上传，上传成功，处理任务已自动提交')
        emit('update:show', false)
        emit('success')
        return
      }
      throw err
    }

    statusText.value = '正在上传文件...'
    await uploadToPresignedUrl(
      presign.uploadUrl,
      file,
      (pct) => {
        progress.value = pct
      },
      { 'Content-Type': contentType },
    )

    statusText.value = '上传完成，正在保存数据集信息…'
    await createDataset({
      name: trimmedName,
      category: category.value,
      rawKey: presign.rawKey,
      folderId: props.folderId && props.folderId > 0 ? props.folderId : undefined,
    })

    message.success('数据集上传成功，处理任务已自动提交')
    emit('update:show', false)
    emit('success')
  } catch (err) {
    errorText.value =
      err instanceof ApiError
        ? err.traceId
          ? `${err.message}（排查编号：${err.traceId}）`
          : err.message
        : '大文件直传失败，请检查网络后重试，或改用普通上传（仅支持 100MB 以内文件）'
    progress.value = 0
    if (err instanceof ApiError) {
      if (mode.value === 'presign' && err.code !== 40001) {
        message.error(err.traceId ? `${err.message}（排查编号：${err.traceId}）` : err.message)
      }
    } else {
      message.error('大文件直传失败，请检查网络后重试，或改用普通上传（仅支持 100MB 以内文件）')
    }
    statusText.value = ''
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    :title="`上传${CATEGORY_LABELS[category]}数据集`"
    class="w-[560px] max-w-[95vw]"
    :mask-closable="!uploading"
    :closable="!uploading"
    :close-on-esc="!uploading"
    @update:show="handleShowUpdate"
  >
    <div
      data-upload-modal
      :data-upload-category="category"
      :data-upload-accept="pageMeta.fileAccept"
    >
      <!-- 固定类别 + 自动投递说明：一行上下文，不占用表单字段 -->
      <div class="upload-context">
        <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span class="upload-category-pill">{{ CATEGORY_LABELS[category] }}</span>
          <span class="text-[11px] text-slate-500">类别由当前数据集页面决定</span>
        </div>
        <div
          v-if="folderName"
          class="mt-1.5 inline-flex max-w-full items-center gap-1.5 text-[11px] text-slate-400"
          data-upload-folder
        >
          <NIcon size="13" class="shrink-0 text-cyan-400/80"><FolderOutline /></NIcon>
          <span class="shrink-0">归属文件夹</span>
          <span class="truncate font-medium text-cyan-200" :title="folderName">
            {{ folderName }}
          </span>
        </div>
        <p class="upload-context__hint">
          <template v-if="isModel3d">
            上传成功后，会按文件后缀自动提交处理任务：
            <code class="font-mono-code text-cyan-300">{{ modelStandaloneSuffixes }}</code>
            按单个三维模型入库；其余后缀（含 <code class="font-mono-code text-cyan-300">{{ modelPackageSuffixes }}</code>）打包为 3D Tiles。
            <template v-if="autoJobType">
              当前文件将自动提交「<code class="font-mono-code text-cyan-300" data-upload-auto-job>{{ autoJobLabel }}</code>」任务。
            </template>
            进度可在「任务中心」查看。
          </template>
          <template v-else-if="isGeology">
            支持 ZIP（collar 和 strata 两张表）、XLSX（两个工作表）或 CSV（单张表）的钻孔数据；上传成功后会自动提交
            <code class="font-mono-code text-cyan-300" data-upload-auto-job>{{ autoJobLabel }}</code>
            任务，解析并检查钻孔数据。请在「地质建模」中选择坐标系并完成质检后再建模。
          </template>
          <template v-else-if="category === 'imagery'">
            <template v-if="autoJobType">
              栅格数据支持原始影像或已切好的瓦片包 .zip（{z}/{x}/{y}.png|webp|jpg）。
              当前文件将自动提交「<code class="font-mono-code text-cyan-300" data-upload-auto-job>{{ autoJobLabel }}</code>」任务。
              进度可在「任务中心」查看。
            </template>
            <template v-else>
              栅格数据支持原始影像（GeoTIFF / ERDAS IMG）或已切好的瓦片包 .zip（{z}/{x}/{y}.png|webp|jpg）。
              上传成功后，已切好的瓦片包会入库，原始影像会进行栅格数据优化，并自动提交处理任务。进度可在「任务中心」查看。
            </template>
          </template>
          <template v-else-if="category === 'terrain'">
            <template v-if="autoJobType">
              地形数据支持原始 DEM 或已切好的瓦片包 .zip（含 layer.json 与 .terrain / Terrain-RGB 瓦片 png/webp）。
              当前文件将自动提交「<code class="font-mono-code text-cyan-300" data-upload-auto-job>{{ autoJobLabel }}</code>」任务。
              进度可在「任务中心」查看。
            </template>
            <template v-else>
              地形数据支持原始 DEM，或已切好的瓦片包 .zip（含 layer.json 与 .terrain / Terrain-RGB 瓦片 png/webp）。
              上传成功后，已切好的瓦片包会入库，原始 DEM 会进行地形切片，并自动提交处理任务。进度可在「任务中心」查看。
            </template>
          </template>
          <template v-else>
            上传成功后会自动提交「<code class="font-mono-code text-cyan-300" data-upload-auto-job>{{ autoJobLabel }}</code>」处理任务，进度可在「任务中心」查看。
          </template>
        </p>
      </div>

      <NForm label-placement="top" size="medium">
        <NFormItem label="选择数据文件" required>
          <NUpload
            class="w-full"
            :default-upload="false"
            :file-list="fileList"
            :show-file-list="false"
            :accept="pageMeta.fileAccept"
            :disabled="uploading"
            @change="handleFileChange"
          >
            <NUploadDragger>
              <div class="py-3">
                <NIcon size="36" class="text-cyan-400/80"><CloudUploadOutline /></NIcon>
                <div class="mt-2 text-sm text-slate-200">点击或拖拽文件到此区域</div>
                <div class="mt-1 text-xs text-slate-400">
                  支持 {{ pageMeta.fileHint }}
                </div>
                <div v-if="isGeology" class="mt-1 text-[11px] text-slate-500">
                  ZIP 需包含 collar 和 strata 两张表；XLSX 需包含两个工作表；CSV 为单张表
                </div>
                <div v-if="selectedFile" class="mt-2 text-xs text-cyan-300 font-mono-code font-medium">
                  已选择：{{ selectedFile.name }}（{{ formatBytes(selectedFile.size) }}）
                </div>
              </div>
            </NUploadDragger>
          </NUpload>
        </NFormItem>

        <NFormItem label="数据集名称" required feedback="默认取文件名，可修改">
          <NInput
            v-model:value="name"
            :placeholder="pageMeta.namePlaceholder"
            :disabled="uploading"
            :maxlength="160"
            data-upload-name
          />
        </NFormItem>
      </NForm>

      <!-- 校验与上传反馈：始终可见，不随高级选项折叠 -->
      <NAlert v-if="fileError" type="error" class="mt-3" :show-icon="true" data-upload-file-error>
        <span class="text-xs">{{ fileError }}</span>
      </NAlert>
      <NAlert v-if="fallbackHint" type="warning" class="mt-3" :show-icon="true" data-upload-fallback>
        <span class="text-xs">{{ fallbackHint }}</span>
      </NAlert>
      <NAlert
        v-if="mode === 'direct' && exceedsDirectLimit"
        type="error"
        class="mt-3"
        :show-icon="true"
        data-upload-limit
      >
        <span class="text-xs">文件超过 100MB，请切换为「大文件直传」方式上传。</span>
      </NAlert>
      <NAlert v-if="errorText" type="error" class="mt-3" :show-icon="true" data-upload-error>
        <span class="text-xs break-all">{{ errorText }}</span>
      </NAlert>

      <div v-if="uploading || progress > 0" class="upload-progress mt-4 space-y-1.5" data-upload-progress>
        <div class="text-xs text-cyan-300 font-mono-code">{{ statusText || '正在上传…' }}</div>
        <NProgress
          type="line"
          :percentage="progress"
          :processing="uploading && progress < 100"
          indicator-placement="inside"
        />
      </div>

      <!-- 高级选项（默认折叠）：上传方式等低频设置 -->
      <div class="upload-advanced mt-4">
        <button
          type="button"
          class="upload-advanced-toggle"
          :aria-expanded="advancedOpen ? 'true' : 'false'"
          aria-controls="upload-advanced-panel"
          data-upload-advanced-toggle
          @click="advancedOpen = !advancedOpen"
        >
          <NIcon class="text-slate-400"><OptionsOutline /></NIcon>
          <span class="font-medium text-slate-200">高级选项</span>
          <span class="ml-1 text-[11px] text-slate-500">上传方式：{{ modeHint }}</span>
          <NIcon class="ml-auto text-slate-500 transition-transform" :class="{ 'rotate-180': advancedOpen }">
            <ChevronDownOutline />
          </NIcon>
        </button>

        <div
          v-if="advancedOpen"
          id="upload-advanced-panel"
          class="upload-advanced-panel mt-2"
          data-upload-advanced-panel
        >
          <div class="mb-1.5 text-xs text-slate-300">上传方式</div>
          <NRadioGroup v-model:value="mode" :disabled="uploading">
            <NRadioButton value="presign">大文件直传</NRadioButton>
            <NRadioButton value="direct">普通上传（≤100MB）</NRadioButton>
          </NRadioGroup>
          <p class="upload-advanced-hint">
            超过 100MB 的文件请使用大文件直传；100MB 及以下的文件可用普通上传。
          </p>
        </div>
      </div>
    </div>

    <template #footer>
      <NSpace justify="end">
        <NButton :disabled="uploading" @click="emit('update:show', false)">取消</NButton>
        <NButton
          type="primary"
          :disabled="!canSubmit"
          :loading="uploading"
          data-upload-submit
          @click="handleSubmit"
        >
          {{ uploading ? '上传中…' : '开始上传' }}
        </NButton>
      </NSpace>
    </template>
  </NModal>
</template>

<style scoped>
.upload-context {
  margin-bottom: 14px;
  padding: 9px 11px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
}

.upload-category-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border: 1px solid var(--gis-border-strong);
  border-radius: 6px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.upload-context__hint {
  margin: 5px 0 0;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.65;
}

.upload-advanced-toggle {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  transition: border-color 160ms ease, background-color 160ms ease;
}

.upload-advanced-toggle:hover {
  border-color: var(--gis-border-strong);
}

.upload-advanced-toggle:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.upload-advanced-panel {
  padding: 10px 12px;
  border: 1px solid var(--gis-border);
  border-left: 2px solid var(--gis-accent-soft);
  border-radius: 0 8px 8px 0;
  background: var(--gis-card-elevated);
}

.upload-advanced-hint {
  margin: 8px 0 0;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.65;
}
</style>
