<script setup lang="ts">
import { computed } from 'vue'
import { NButton, NIcon } from 'naive-ui'
import { CopyOutline } from '@vicons/ionicons5'
import { copyText, prettyJson } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    value?: unknown
    maxHeight?: string
    title?: string
  }>(),
  {
    value: () => ({}),
    maxHeight: '280px',
    title: '',
  },
)

const formatted = computed(() => prettyJson(props.value))

function handleCopy() {
  copyText(formatted.value, 'JSON 已复制')
}
</script>

<template>
  <div class="rounded-lg border border-cyan-500/20 bg-[#070d19] text-slate-100 overflow-hidden">
    <div
      class="flex items-center justify-between px-3 py-1.5 bg-[#0f1a2e] border-b border-cyan-500/15 text-xs text-slate-300"
    >
      <span class="font-medium font-mono-code text-cyan-300/90">{{ title || 'JSON' }}</span>
      <NButton size="tiny" quaternary class="!text-slate-300 hover:!text-cyan-300" @click="handleCopy">
        <template #icon>
          <NIcon><CopyOutline /></NIcon>
        </template>
        复制
      </NButton>
    </div>
    <pre
      class="m-0 p-3 text-xs leading-relaxed font-mono-code text-cyan-100/90 overflow-auto whitespace-pre-wrap break-all"
      :style="{ maxHeight }"
    >{{ formatted }}</pre>
  </div>
</template>
