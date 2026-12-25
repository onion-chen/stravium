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
    /** 是否由外层整体上浮与投影（避免内部卡片 hover 上浮被 overflow: hidden 裁切顶边） */
    hoverLift?: boolean
  }>(),
  {
    beam: false,
    accent: 'rgba(0, 229, 255, 0.16)',
    as: 'div',
    hoverLift: false,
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
    :class="{ 'is-active': active, 'kinetic-beam': beam, 'spotlight-card--lift': hoverLift }"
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

.spotlight-card--lift {
  transition:
    transform var(--gis-dur-base) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out);
}

.spotlight-card--lift:hover {
  transform: translateY(-2px);
  box-shadow: var(--gis-hud-glow);
}

.spotlight-card--lift:active {
  transform: translateY(0) scale(0.992);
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

  .spotlight-card--lift {
    transition: none;
  }

  .spotlight-card--lift:hover,
  .spotlight-card--lift:active {
    transform: none;
  }
}
</style>
