<script setup lang="ts">
import { computed, ref, watch, type CSSProperties } from 'vue'
import { NIcon } from 'naive-ui'
import { ImageOutline } from '@vicons/ionicons5'
import type { GeologyTexture } from '@/types/geology'
import { isHexColor, normalizeHexColor } from '@/utils/geology'
import { resolveGeologyTexturePreviewUrl } from '@/utils/geologyTexture'
import { DEFAULT_RULE_COLOR } from './geologyStyleUi'

/**
 * 贴图可视化底片：
 * - 仅 svgPattern（内置花纹 / 纯 SVG 自定义贴图）→ 平铺花纹（可按底色 tinted 合成）；
 * - previewUrl / objectKey → 图片铺满（tinted 时与底色 multiply 叠加模拟「底色+花纹」）；
 * - 无可用素材 → 回退纯色（规则预览）或占位提示（贴图库预览）。
 */
const props = withDefaults(
  defineProps<{
    texture?: GeologyTexture | null
    /** 规则底色 / 兜底色；贴图库预览不传，使用浅色纸面或棋盘底。 */
    color?: string | null
    /** 是否为 tinted_texture（底色 + 花纹）。 */
    tinted?: boolean
    /** SVG 花纹平铺尺寸（px）。 */
    tileSize?: number
    alt?: string
  }>(),
  {
    texture: null,
    color: null,
    tinted: false,
    tileSize: 88,
    alt: '',
  },
)

const emit = defineEmits<{ (e: 'error'): void }>()

const broken = ref(false)

watch(
  () => [props.texture?.id, props.texture?.previewUrl, props.texture?.objectKey, props.texture?.svgPattern],
  () => {
    broken.value = false
  },
)

const hasBinary = computed(() =>
  Boolean(props.texture?.previewUrl?.trim() || props.texture?.objectKey?.trim()),
)
const hasSvg = computed(() => Boolean(props.texture?.svgPattern?.trim()))
const svgOnly = computed(() => hasSvg.value && !hasBinary.value)

const baseColor = computed(() => {
  const raw = props.color?.trim()
  return raw && isHexColor(raw) ? normalizeHexColor(raw) : null
})
const tintColor = computed(() => baseColor.value ?? DEFAULT_RULE_COLOR)
const isRulePreview = computed(() => Boolean(props.color) || props.tinted)

/** 仅 svgPattern 时以 data URL 平铺；tinted 时由工具函数注入底色矩形。 */
const svgTileUrl = computed(() => {
  if (!props.texture || !svgOnly.value) return ''
  return resolveGeologyTexturePreviewUrl(
    props.texture,
    props.tinted ? tintColor.value : undefined,
  )
})

/** 二进制贴图（previewUrl 优先，其次 objectKey → /styles/...）。 */
const imageSrc = computed(() => {
  if (!props.texture || !hasBinary.value) return ''
  return resolveGeologyTexturePreviewUrl(props.texture)
})

const showImage = computed(() => Boolean(imageSrc.value) && !broken.value)
const showTile = computed(() => Boolean(svgTileUrl.value))
const hasVisual = computed(() => showImage.value || showTile.value)
const showChecker = computed(() => showImage.value && !props.tinted && !baseColor.value)
const showPlaceholder = computed(() => !hasVisual.value && !isRulePreview.value)
const showTintedImage = computed(() => showImage.value && props.tinted)

const surfaceStyle = computed<CSSProperties>(() => {
  const style: CSSProperties = {}
  if (showTile.value) {
    style.backgroundColor = props.tinted ? tintColor.value : (baseColor.value ?? '#ece6db')
    style.backgroundImage = `url("${svgTileUrl.value}")`
    style.backgroundRepeat = 'repeat'
    style.backgroundSize = `${Math.max(16, props.tileSize)}px ${Math.max(16, props.tileSize)}px`
    style.backgroundPosition = '0 0'
    return style
  }
  if (showImage.value) {
    if (props.tinted) style.backgroundColor = tintColor.value
    else if (baseColor.value) style.backgroundColor = baseColor.value
    return style
  }
  style.backgroundColor = baseColor.value ?? '#ece6db'
  return style
})

const placeholderText = computed(() => (props.texture ? '预览不可用' : '暂无预览'))

function handleError() {
  broken.value = true
  emit('error')
}
</script>

<template>
  <span
    class="geo-surface"
    :class="{ 'is-checker': showChecker, 'is-rule': isRulePreview }"
    :style="surfaceStyle"
    :role="alt ? 'img' : undefined"
    :aria-label="alt || undefined"
    :data-texture-surface="hasVisual ? 'ready' : 'empty'"
    data-testid="geo-texture-surface"
  >
    <img
      v-if="showImage"
      class="geo-surface__img"
      :class="{ 'geo-surface__img--tinted': showTintedImage }"
      :src="imageSrc"
      :alt="alt"
      draggable="false"
      loading="lazy"
      decoding="async"
      @error="handleError"
    />
    <span v-if="showPlaceholder" class="geo-surface__placeholder" aria-hidden="true">
      <NIcon size="22"><ImageOutline /></NIcon>
      <span class="geo-surface__placeholder-text">{{ placeholderText }}</span>
    </span>
  </span>
</template>

<style scoped>
.geo-surface {
  position: relative;
  display: block;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background-color: #ece6db;
}

.geo-surface.is-checker {
  background-color: #eef2f7;
  background-image: conic-gradient(#dbe3ec 25%, transparent 0 50%, #dbe3ec 0 75%, transparent 0);
  background-size: 16px 16px;
}

.geo-surface__img {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.geo-surface__img--tinted {
  mix-blend-mode: multiply;
}

.geo-surface__placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 8px;
  color: #64748b;
  font-size: 11px;
  line-height: 1.4;
  text-align: center;
  background:
    radial-gradient(circle at 50% 35%, rgba(255, 255, 255, 0.55), transparent 62%),
    #ece6db;
}

.geo-surface__placeholder-text {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
