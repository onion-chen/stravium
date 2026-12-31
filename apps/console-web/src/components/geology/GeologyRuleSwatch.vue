<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { GeologyFillMode, GeologyTexture } from '@/types/geology'
import { ruleTextureState, safeRuleColor, fillModeLabel } from './geologyStyleUi'
import GeologyTextureSurface from './GeologyTextureSurface.vue'

/**
 * 单条规则的样式色块：纯色 / 成品贴图 / 底色+花纹。
 * 贴图缺失、贴图无可用素材或图片加载失败时回退为规则纯色，并显示「!」告警角标。
 */
const props = withDefaults(
  defineProps<{
    rule: {
      fillMode: GeologyFillMode
      color: string
      textureId: number | null
    }
    texture?: GeologyTexture | null
    size?: 'xs' | 'sm' | 'md' | 'lg'
    /** SVG 花纹平铺尺寸；不传时按色块尺寸自动匹配。 */
    tileSize?: number
  }>(),
  {
    texture: null,
    size: 'md',
    tileSize: 0,
  },
)

const loadFailed = ref(false)

watch(
  () => [props.texture?.id, props.texture?.previewUrl, props.texture?.objectKey, props.texture?.svgPattern],
  () => {
    loadFailed.value = false
  },
)

const usesTexture = computed(() => props.rule.fillMode !== 'solid')
const computedState = computed(() => ruleTextureState(props.rule, props.texture))
const textureState = computed(() => {
  if (computedState.value === 'solid') return 'solid'
  if (computedState.value === 'missing' || loadFailed.value) return 'missing'
  return 'ok'
})
const missing = computed(() => textureState.value === 'missing')
const safeColor = computed(() => safeRuleColor(props.rule.color))

const resolvedTileSize = computed(() => {
  if (props.tileSize > 0) return props.tileSize
  switch (props.size) {
    case 'xs':
      return 26
    case 'sm':
      return 34
    case 'lg':
      return 58
    default:
      return 44
  }
})

const title = computed(() => {
  const parts = [fillModeLabel(props.rule.fillMode), safeColor.value]
  if (usesTexture.value) {
    parts.push(
      props.texture
        ? `贴图 ${props.texture.name}（${props.texture.code}）`
        : props.rule.textureId !== null
          ? `贴图 #${props.rule.textureId} 不可用，回退纯色`
          : '未配置贴图，回退纯色',
    )
  }
  return parts.join(' · ')
})
</script>

<template>
  <span
    class="geo-rule-swatch"
    :class="[`geo-rule-swatch--${size}`, { 'is-missing': missing }]"
    :title="title"
    data-rule-swatch
    :data-swatch-fill-mode="rule.fillMode"
    :data-swatch-texture-state="textureState"
    :data-swatch-color="rule.color"
  >
    <template v-if="usesTexture && texture">
      <GeologyTextureSurface
        :texture="texture"
        :color="safeColor"
        :tinted="rule.fillMode === 'tinted_texture'"
        :tile-size="resolvedTileSize"
        alt=""
        @error="loadFailed = true"
      />
    </template>
    <span v-else class="geo-rule-swatch__solid" :style="{ backgroundColor: safeColor }" />
    <span v-if="missing" class="geo-rule-swatch__warn" aria-hidden="true">!</span>
  </span>
</template>

<style scoped>
.geo-rule-swatch {
  position: relative;
  display: inline-block;
  flex: none;
  overflow: hidden;
  vertical-align: middle;
  border-radius: 5px;
  border: 1px solid rgba(15, 23, 42, 0.18);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.14);
  background-color: var(--gis-card-elevated);
  line-height: 0;
}

:global(html.light) .geo-rule-swatch {
  border-color: rgba(15, 23, 42, 0.14);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.55);
}

.geo-rule-swatch--xs {
  width: 20px;
  height: 14px;
  border-radius: 4px;
}

.geo-rule-swatch--sm {
  width: 30px;
  height: 20px;
}

.geo-rule-swatch--md {
  width: 38px;
  height: 26px;
}

.geo-rule-swatch--lg {
  width: 56px;
  height: 38px;
  border-radius: 6px;
}

.geo-rule-swatch__solid {
  display: block;
  width: 100%;
  height: 100%;
}

.geo-rule-swatch.is-missing {
  border-style: dashed;
  border-color: rgba(245, 158, 11, 0.75);
}

.geo-rule-swatch__warn {
  position: absolute;
  top: 1px;
  right: 1px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 12px;
  height: 12px;
  border-radius: 999px;
  background: #f59e0b;
  color: #1f1300;
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9px;
  font-weight: 700;
  line-height: 1;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.35);
}
</style>
