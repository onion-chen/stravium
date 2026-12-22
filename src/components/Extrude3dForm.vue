<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NColorPicker,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NInputNumber,
  NSelect,
  NSpace,
  NSpin,
} from 'naive-ui'
import { CubeOutline } from '@vicons/ionicons5'
import { createJob } from '@/api/jobs'
import { getDataset } from '@/api/datasets'
import type { GisDataset, GisJob } from '@/types/domain'
import { message } from '@/utils/discrete'
import { extractMetaFields } from '@/utils/format'

/**
 * 矢量白模挤出（extrude_3dtiles）表单：
 * - 「生成白模」弹窗（Extrude3dModal）与「数据工坊」（ProcessingWizard）共用同一字段/提交契约（弹窗为完整表单，向导按步骤拆分核心与高级参数）；
 * - 字段列表来自数据集详情 metaJson；heightField 必填、baseHeightField 可选（留空不发送）。
 */
const props = withDefaults(
  defineProps<{
    dataset: GisDataset | null
    showCancel?: boolean
    submitLabel?: string
  }>(),
  {
    showCancel: false,
    submitLabel: '提交生成任务',
  },
)

const emit = defineEmits<{
  (e: 'submitted', job: GisJob, source: GisDataset): void
  (e: 'cancel'): void
  (e: 'submitting-change', value: boolean): void
}>()

const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/
const HEX_COLOR_RE = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/

const form = reactive<{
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

const errors = reactive<Record<string, string>>({})
const fields = ref<string[]>([])
const fieldsLoading = ref(false)
const submitting = ref(false)
const detailLoading = ref(false)
let initSeq = 0

const fieldOptions = computed(() => fields.value.map((field) => ({ label: field, value: field })))
const canSubmit = computed(() => Boolean(props.dataset) && !submitting.value && !detailLoading.value)
const sourceInfo = computed(() => {
  if (!props.dataset) return ''
  return `#${props.dataset.id} · ${props.dataset.name}`
})

function resetErrors() {
  for (const key of Object.keys(errors)) delete errors[key]
}

function applyDefaultName(dataset: GisDataset | null) {
  form.outputName = dataset?.name ? `${dataset.name}（白模）` : '城市建筑白模'
}

async function initializeForm() {
  const source = props.dataset
  const seq = ++initSeq
  resetErrors()
  form.heightField = ''
  form.baseHeightField = ''
  form.heightScale = 1
  form.defaultHeight = 10
  form.color = '#E2E8F0'
  fields.value = []
  fieldsLoading.value = false
  detailLoading.value = false
  if (!source) {
    applyDefaultName(null)
    return
  }
  applyDefaultName(source)
  fields.value = extractMetaFields(source.metaJson)
  fieldsLoading.value = true
  detailLoading.value = true
  try {
    // 列表行可能未携带完整 metaJson；选择/打开时按详情接口刷新字段列表
    const detail = await getDataset(source.id)
    if (seq !== initSeq || props.dataset?.id !== source.id) return
    fields.value = extractMetaFields(detail.metaJson)
  } catch {
    // 详情接口失败时保留列表行中已解析的字段列表（http 拦截器已提示真实异常）
  } finally {
    if (seq === initSeq) {
      fieldsLoading.value = false
      detailLoading.value = false
    }
  }
}

watch(
  () => props.dataset?.id,
  () => {
    void initializeForm()
  },
  { immediate: true },
)

// 修正字段后即时清除对应校验提示，避免已选择/已填写仍显示红色错误
watch(
  () => form.heightField,
  (value) => {
    if (value && FIELD_RE.test(String(value).trim())) delete errors.heightField
  },
)
watch(
  () => form.baseHeightField,
  (value) => {
    if (!value || FIELD_RE.test(String(value).trim())) delete errors.baseHeightField
  },
)
watch(
  () => form.heightScale,
  (value) => {
    if (value !== null && Number.isFinite(Number(value)) && Number(value) > 0) delete errors.heightScale
  },
)
watch(
  () => form.defaultHeight,
  (value) => {
    if (value !== null && Number.isFinite(Number(value)) && Number(value) >= 0) delete errors.defaultHeight
  },
)
watch(
  () => form.outputName,
  (value) => {
    const text = String(value ?? '').trim()
    if (text && text.length <= 160) delete errors.outputName
  },
)
watch(
  () => form.color,
  (value) => {
    if (HEX_COLOR_RE.test(String(value ?? '').trim())) delete errors.color
  },
)

function validateForm(): boolean {
  resetErrors()
  const heightField = (form.heightField || '').trim()
  const baseField = (form.baseHeightField || '').trim()
  if (!heightField) {
    errors.heightField = '请选择高度字段 heightField（必填）'
  } else if (!FIELD_RE.test(heightField)) {
    errors.heightField = 'heightField 须以字母或下划线开头，仅含字母、数字与下划线（≤64 位）'
  }
  if (baseField && !FIELD_RE.test(baseField)) {
    errors.baseHeightField = 'baseHeightField 须以字母或下划线开头，仅含字母、数字与下划线（≤64 位）'
  }
  if (form.heightScale === null || !Number.isFinite(Number(form.heightScale)) || Number(form.heightScale) <= 0) {
    errors.heightScale = '高度缩放 heightScale 必须为大于 0 的数值'
  }
  if (form.defaultHeight === null || !Number.isFinite(Number(form.defaultHeight)) || Number(form.defaultHeight) < 0) {
    errors.defaultHeight = '默认高度 defaultHeight 必须为不小于 0 的数值'
  }
  const outputName = form.outputName.trim()
  if (!outputName) {
    errors.outputName = '请输入输出数据集名称 outputName'
  } else if (outputName.length > 160) {
    errors.outputName = '输出数据集名称不能超过 160 个字符'
  }
  if (!HEX_COLOR_RE.test(form.color.trim())) {
    errors.color = '白模颜色须为 #RGB 或 #RRGGBB 格式'
  }
  return Object.keys(errors).length === 0
}

function handleCancel() {
  if (submitting.value) return
  emit('cancel')
}

async function handleSubmit() {
  const source = props.dataset
  if (!source || submitting.value) return
  await nextTick()
  if (!validateForm()) return
  const heightField = (form.heightField || '').trim()
  const baseField = (form.baseHeightField || '').trim()
  // 字段顺序与接口契约示例保持一致；可选 baseHeightField 留空时不发送，避免后端收到空字符串
  const params: Record<string, unknown> = {
    heightField,
    ...(baseField ? { baseHeightField: baseField } : {}),
    heightScale: Number(form.heightScale),
    defaultHeight: Number(form.defaultHeight),
    outputName: form.outputName.trim(),
    color: form.color.trim(),
  }

  submitting.value = true
  emit('submitting-change', true)
  try {
    const job = await createJob({
      datasetId: source.id,
      jobType: 'extrude_3dtiles',
      params,
    })
    message.success(
      `白模生成任务已提交${job?.id ? `（#${job.id}）` : ''}，完成后请到「三维模型数据集」查看并发布 3D Tiles 图层`,
    )
    emit('submitted', job, source)
  } catch {
    // 真实后端校验/网络异常由 http 拦截器统一展示；保留表单便于修正参数重试
  } finally {
    submitting.value = false
    emit('submitting-change', false)
  }
}

defineExpose({ validateForm, handleSubmit })
</script>

<template>
  <div v-if="!dataset" class="py-6 text-center text-sm text-slate-400">
    请选择 ready 状态的矢量数据集
  </div>
  <div v-else class="space-y-3">
    <NAlert type="info" :show-icon="true">
      <div class="text-xs leading-relaxed">
        将按 <code class="font-mono-code">heightField</code> 字段高度（乘以
        <code class="font-mono-code">heightScale</code>）把源矢量面挤出为白模 3D Tiles。
        后端会在同一事务中自动创建派生
        <span class="font-medium">「三维模型数据集」</span>
        （<code class="font-mono-code">model_3d</code>，状态
        <code class="font-mono-code">processing</code>）；任务完成后请前往「三维模型数据集」查看、发布为
        3D Tiles 图层，并在 2D/3D 浏览中预览。
      </div>
    </NAlert>

    <div class="flex flex-wrap items-center gap-2 rounded-md border border-cyan-500/15 bg-cyan-500/5 px-3 py-2 text-xs">
      <NIcon class="text-cyan-300"><CubeOutline /></NIcon>
      <span class="text-slate-400">源矢量数据集：</span>
      <span class="font-medium text-cyan-200">{{ sourceInfo }}</span>
      <span class="ml-auto font-mono-code text-[10px] text-slate-500">{{ dataset.category }} · {{ dataset.status }}</span>
    </div>

    <div v-if="detailLoading || fieldsLoading" class="flex items-center gap-2 text-xs text-slate-400">
      <NSpin size="small" /> 正在读取数据集字段列表（metaJson）…
    </div>

    <NForm label-placement="top" size="small">
      <NFormItem
        label="高度字段 heightField（必填，数值型属性；读取自数据集字段 / metaJson）"
        required
        :validation-status="errors.heightField ? 'error' : undefined"
        :feedback="errors.heightField"
      >
        <NSelect
          v-model:value="form.heightField"
          filterable
          tag
          clearable
          :loading="fieldsLoading"
          :options="fieldOptions"
          placeholder="请选择或输入高度字段 heightField"
          aria-label="高度字段 heightField"
        />
      </NFormItem>
      <div v-if="!fieldsLoading && fields.length === 0" class="-mt-2 mb-3 text-[11px] text-amber-300/90">
        metaJson 中未解析到字段列表：可直接输入字段名（须为合法属性名，如 height）。
      </div>

      <NFormItem
        label="基底高程字段 baseHeightField（可选，缺省按 0 处理）"
        :validation-status="errors.baseHeightField ? 'error' : undefined"
        :feedback="errors.baseHeightField"
      >
        <NSelect
          v-model:value="form.baseHeightField"
          filterable
          tag
          clearable
          :loading="fieldsLoading"
          :options="fieldOptions"
          placeholder="可选：选择或输入 baseHeightField"
          aria-label="基底高程字段 baseHeightField"
        />
      </NFormItem>

      <div class="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
        <NFormItem
          label="高度缩放 heightScale（默认 1.0）"
          :validation-status="errors.heightScale ? 'error' : undefined"
          :feedback="errors.heightScale"
        >
          <NInputNumber
            v-model:value="form.heightScale"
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
            v-model:value="form.defaultHeight"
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
          v-model:value="form.outputName"
          maxlength="160"
          show-count
          placeholder="例如：城市建筑白模"
        />
      </NFormItem>

      <NFormItem
        label="白模颜色 color（默认 #E2E8F0）"
        :validation-status="errors.color ? 'error' : undefined"
        :feedback="errors.color"
      >
        <div class="flex w-full items-center gap-2">
          <NColorPicker
            v-model:value="form.color"
            :show-alpha="false"
            :modes="['hex']"
            class="w-28"
          />
          <NInput
            v-model:value="form.color"
            placeholder="#E2E8F0"
            class="font-mono-code"
            aria-label="白模颜色 color"
          />
        </div>
      </NFormItem>
    </NForm>

    <div class="text-[11px] leading-relaxed text-slate-500">
      提交接口：<code class="font-mono-code">POST /api/v1/admin/jobs</code>（jobType =
      <code class="font-mono-code">extrude_3dtiles</code>，走 heavy 重队列）。heightScale 默认 1.0、
      defaultHeight 默认 10.0（字段为空 / 非数值 / 负值时回退），颜色默认 #E2E8F0。
    </div>

    <NSpace justify="end" class="!mt-4">
      <NButton v-if="showCancel" :disabled="submitting" @click="handleCancel">取消</NButton>
      <NButton
        type="primary"
        :loading="submitting"
        :disabled="!canSubmit"
        @click="handleSubmit"
      >
        <template #icon><NIcon><CubeOutline /></NIcon></template>
        {{ submitLabel }}
      </NButton>
    </NSpace>
  </div>
</template>
