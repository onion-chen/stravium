<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    value: number | null | undefined
    duration?: number
  }>(),
  {
    duration: 560,
  },
)

const displayText = ref('—')
let currentNum = 0
let rafId = 0

function cancelRaf() {
  if (rafId) {
    window.cancelAnimationFrame(rafId)
    rafId = 0
  }
}

function easeOutExpo(t: number): number {
  return t === 1 ? 1 : 1 - Math.pow(2, -10 * t)
}

function animateTo(next: number | null | undefined) {
  cancelRaf()
  if (typeof next !== 'number' || !Number.isFinite(next)) {
    displayText.value = '—'
    return
  }

  const prefersReduced =
    typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

  if (prefersReduced || props.duration <= 0) {
    currentNum = next
    displayText.value = String(Math.round(next))
    return
  }

  const from = currentNum
  const delta = next - from
  if (delta === 0) {
    displayText.value = String(Math.round(next))
    return
  }

  const start = performance.now()
  const step = (now: number) => {
    const progress = Math.min(1, (now - start) / props.duration)
    const val = from + delta * easeOutExpo(progress)
    currentNum = val
    displayText.value = String(Math.round(val))
    if (progress < 1) {
      rafId = window.requestAnimationFrame(step)
    } else {
      currentNum = next
      displayText.value = String(Math.round(next))
      rafId = 0
    }
  }
  rafId = window.requestAnimationFrame(step)
}

watch(
  () => props.value,
  (val) => animateTo(val),
  { immediate: true },
)

onBeforeUnmount(() => {
  cancelRaf()
})
</script>

<template>
  <span class="tabular-nums">{{ displayText }}</span>
</template>
