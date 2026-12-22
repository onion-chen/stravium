<script setup lang="ts">
import { ref } from 'vue'
import { NModal } from 'naive-ui'
import Extrude3dForm from '@/components/Extrude3dForm.vue'
import type { GisDataset, GisJob } from '@/types/domain'

/**
 * 「生成白模」弹窗：表单主体为可复用的 Extrude3dForm（数据工坊 /processing 的「矢量生成白模」向导复用同一字段/校验/载荷契约）。
 */
defineProps<{
  show: boolean
  dataset: GisDataset | null
}>()

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'submitted', job: GisJob, source: GisDataset): void
}>()

const submitting = ref(false)

function handleSubmitted(job: GisJob, source: GisDataset) {
  emit('update:show', false)
  emit('submitted', job, source)
}

function handleSubmittingChange(value: boolean) {
  submitting.value = value
}
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    title="生成白模（矢量挤出 3D Tiles）"
    class="w-[660px] max-w-[95vw]"
    :mask-closable="!submitting"
    :closable="!submitting"
    @update:show="(value: boolean) => emit('update:show', value)"
  >
    <template #header-extra>
      <span class="font-mono-code text-[11px] text-cyan-400/90">extrude_3dtiles</span>
    </template>

    <Extrude3dForm
      v-if="show"
      :key="dataset?.id ?? 'no-dataset'"
      :dataset="dataset"
      show-cancel
      @submitted="handleSubmitted"
      @cancel="emit('update:show', false)"
      @submitting-change="handleSubmittingChange"
    />
  </NModal>
</template>
