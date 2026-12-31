<script setup lang="ts">
import { computed } from 'vue'
import type { GeologyTexture } from '@/types/geology'
import {
  fillModeLabel,
  ruleMatchSummary,
  type PreviewableRule,
} from './geologyStyleUi'
import GeologyRuleSwatch from './GeologyRuleSwatch.vue'

/** 方案规则色块条：按规则顺序展示前 `max` 条，其余折叠为 +N。 */
const props = withDefaults(
  defineProps<{
    rules: PreviewableRule[]
    texturesById?: Map<number, GeologyTexture>
    max?: number
    size?: 'sm' | 'md' | 'lg'
  }>(),
  {
    texturesById: () => new Map<number, GeologyTexture>(),
    max: 24,
    size: 'md',
  },
)

const safeMax = computed(() => Math.max(1, props.max))
const visibleRules = computed(() => props.rules.slice(0, safeMax.value))
const hiddenCount = computed(() => Math.max(0, props.rules.length - visibleRules.value.length))

function textureFor(rule: PreviewableRule): GeologyTexture | null {
  if (rule.textureId === null || !Number.isFinite(rule.textureId)) return null
  return props.texturesById.get(rule.textureId) ?? null
}

function swatchTitle(rule: PreviewableRule, index: number): string {
  const texture = textureFor(rule)
  const pieces = [
    `#${index + 1}`,
    ruleMatchSummary(rule),
    fillModeLabel(rule.fillMode),
    `颜色 ${rule.color || '未填写'}`,
  ]
  if (rule.fillMode !== 'solid') {
    pieces.push(texture ? `贴图 ${texture.name}（${texture.code}）` : '贴图缺失，回退纯色')
  }
  return pieces.join(' · ')
}
</script>

<template>
  <div
    class="geo-scheme-preview"
    data-scheme-preview
    :data-preview-rule-count="rules.length"
    role="list"
    aria-label="规则样式预览"
  >
    <span
      v-for="(rule, index) in visibleRules"
      :key="index"
      class="geo-scheme-preview__item"
      role="listitem"
      :data-preview-index="index"
      :data-preview-fill-mode="rule.fillMode"
      :title="swatchTitle(rule, index)"
    >
      <GeologyRuleSwatch :rule="rule" :texture="textureFor(rule)" :size="size" />
    </span>
    <span
      v-if="hiddenCount > 0"
      class="geo-scheme-preview__more"
      :class="`geo-scheme-preview__more--${size}`"
      :title="`另有 ${hiddenCount} 条规则，查看详情可浏览全部`"
      >+{{ hiddenCount }}</span
    >
    <span v-if="rules.length === 0" class="geo-scheme-preview__empty">暂无规则色块</span>
  </div>
</template>

<style scoped>
.geo-scheme-preview {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.geo-scheme-preview__item {
  display: inline-flex;
  line-height: 0;
}

.geo-scheme-preview__more {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  padding: 0 8px;
  border: 1px dashed var(--gis-border-strong);
  border-radius: 5px;
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  line-height: 1;
}

.geo-scheme-preview__more--sm {
  height: 20px;
  font-size: 9px;
}

.geo-scheme-preview__more--lg {
  height: 38px;
  font-size: 11px;
}

.geo-scheme-preview__empty {
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}
</style>
