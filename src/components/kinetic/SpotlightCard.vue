<script setup lang="ts">
import { computed, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    /** 是否开启环绕流光边框（常用于高亮/下一步推荐卡） */
    beam?: boolean
    /** 聚光灯主色调（CSS 颜色，如 rgba(0, 229, 255, 0.16)） */
    accent?: string
    /** 渲染容器标签 */
    as?: string
  }>(),
  {
    beam: false,
    accent: 'rgba(0, 229, 255, 0.16)',
    as: 'div',
  },
)

const rootRef = ref<HTMLElement | null>(null)
const spotX = ref('50%')
const spotY = ref('50%')
const active = ref(false)

function handlePointerMove(event: PointerEvent) {
  const el = rootRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  spotX.value = `${event.clientX - rect.left}px`
  spotY.value = `${event.clientY - rect.top}px`
  active.value = true
}

function handlePointerLeave() {
  active.value = false
}

const cssVars = computed(() => ({
  '--spot-x': spotX.value,
  '--spot-y': spotY.value,
  '--spot-color': props.accent,
}))
</script>

<template>
  <component
    :is="as"
    ref="rootRef"
    class="spotlight-card"
    :class="{ 'is-active': active, 'kinetic-beam': beam }"
    :style="cssVars"
    @pointermove="handlePointerMove"
    @pointerleave="handlePointerLeave"
  >
    <span class="spotlight-card__glow" aria-hidden="true" />
    <div class="spotlight-card__content">
      <slot />
    </div>
  </component>
</template>

<style scoped>
.spotlight-card {
  position: relative;
  overflow: hidden;
  border-radius: 12px;
}

.spotlight-card.kinetic-beam::after {
  inset: 0;
  padding: 1.5px;
}

.spotlight-card__glow {
  position: absolute;
  inset: 0;
  pointer-events: none;
  opacity: 0;
  border-radius: inherit;
  background: radial-gradient(
    320px circle at var(--spot-x, 50%) var(--spot-y, 50%),
    var(--spot-color, rgba(0, 229, 255, 0.16)),
    transparent 65%
  );
  transition: opacity 260ms var(--gis-ease-out);
  z-index: 1;
}

.spotlight-card.is-active .spotlight-card__glow,
.spotlight-card:focus-within .spotlight-card__glow {
  opacity: 1;
}

.spotlight-card__content {
  position: relative;
  z-index: 2;
  height: 100%;
  display: flex;
  flex-direction: column;
}

html.light .spotlight-card__glow {
  background: radial-gradient(
    320px circle at var(--spot-x, 50%) var(--spot-y, 50%),
    rgba(37, 99, 235, 0.11),
    rgba(6, 182, 212, 0.05) 38%,
    transparent 68%
  );
}

@media (prefers-reduced-motion: reduce) {
  .spotlight-card__glow {
    display: none;
  }
}
</style>
