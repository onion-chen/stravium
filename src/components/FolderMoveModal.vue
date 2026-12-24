<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NIcon,
  NModal,
  NSelect,
  NSpace,
} from 'naive-ui'
import { InformationCircleOutline } from '@vicons/ionicons5'
import type { GisFolderTreeResponse } from '@/types/domain'
import { buildFolderSelectOptions, UNCATEGORIZED_FOLDER_ID } from '@/utils/folders'

const props = withDefaults(
  defineProps<{
    show: boolean
    tree: GisFolderTreeResponse | null
    title?: string
    description?: string
    /** 当前所在文件夹；null 表示根目录/未分类。 */
    initialFolderId?: number | null
    /** 移动文件夹时排除自身及子孙目录，避免选择非法目标。 */
    excludeFolderId?: number | null
    rootLabel?: string
    loading?: boolean
    /** 批量移动时即使目标与初始值相同也允许提交；文件夹移动默认禁用相同目标。 */
    disableSameTarget?: boolean
    confirmText?: string
  }>(),
  {
    title: '移动文件夹',
    description: '',
    initialFolderId: null,
    excludeFolderId: null,
    rootLabel: '根目录（未分类）',
    loading: false,
    disableSameTarget: false,
    confirmText: '确认移动',
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'confirm', targetFolderId: number | null): void
}>()

const targetId = ref<number>(UNCATEGORIZED_FOLDER_ID)

const options = computed(() => [
  { label: props.rootLabel, value: UNCATEGORIZED_FOLDER_ID },
  ...buildFolderSelectOptions(props.tree, props.excludeFolderId).map((item) => ({
    label: item.label,
    value: item.value,
  })),
])

const sameTarget = computed(
  () => (props.initialFolderId ?? UNCATEGORIZED_FOLDER_ID) === targetId.value,
)

const confirmDisabled = computed(
  () => props.loading || (props.disableSameTarget && sameTarget.value),
)

function resetTarget() {
  const preferred = props.initialFolderId ?? UNCATEGORIZED_FOLDER_ID
  const available = options.value.some((item) => item.value === preferred)
  targetId.value = available ? preferred : UNCATEGORIZED_FOLDER_ID
}

watch(
  () => props.show,
  (show) => {
    if (show) resetTarget()
  },
)

watch(
  () => [props.initialFolderId, props.excludeFolderId, props.tree] as const,
  () => {
    if (!props.show) return
    if (!options.value.some((item) => item.value === targetId.value)) {
      resetTarget()
    }
  },
)

function handleShowUpdate(value: boolean) {
  if (!value && props.loading) return
  emit('update:show', value)
}

function handleConfirm() {
  if (confirmDisabled.value) return
  emit(
    'confirm',
    targetId.value === UNCATEGORIZED_FOLDER_ID ? null : targetId.value,
  )
}
</script>

<template>
  <NModal
    :show="show"
    preset="card"
    :title="title"
    class="w-[480px] max-w-[94vw]"
    :mask-closable="!loading"
    :closable="!loading"
    :close-on-esc="!loading"
    @update:show="handleShowUpdate"
  >
    <div data-folder-move-modal class="space-y-3">
      <p v-if="description" class="m-0 text-sm leading-relaxed text-slate-300">
        {{ description }}
      </p>
      <NSelect
        v-model:value="targetId"
        :options="options"
        :disabled="loading"
        filterable
        placeholder="选择目标文件夹"
        data-folder-move-target
      />
      <NAlert type="info" :bordered="false" :show-icon="false">
        <div class="flex items-start gap-1.5 text-xs leading-relaxed">
          <NIcon size="14" class="mt-0.5 shrink-0"><InformationCircleOutline /></NIcon>
          <span>只改变数据所在的文件夹，不会改动或删除原文件；选择「{{ rootLabel }}」可放回最上层。</span>
        </div>
      </NAlert>
    </div>
    <template #footer>
      <NSpace justify="end">
        <NButton :disabled="loading" @click="emit('update:show', false)">取消</NButton>
        <NButton
          type="primary"
          :loading="loading"
          :disabled="confirmDisabled"
          data-folder-move-confirm
          @click="handleConfirm"
        >
          {{ confirmText }}
        </NButton>
      </NSpace>
    </template>
  </NModal>
</template>
