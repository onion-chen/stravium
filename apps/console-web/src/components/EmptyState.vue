<script setup lang="ts">
withDefaults(
  defineProps<{
    text: string
    hint?: string
  }>(),
  { hint: '' },
)
</script>

<template>
  <div class="flex flex-col items-center justify-center gap-1 py-8 text-center" role="status">
    <div class="text-xs text-slate-400">{{ text }}</div>
    <div v-if="hint" class="text-[11px] text-slate-500">{{ hint }}</div>
  </div>
</template>
