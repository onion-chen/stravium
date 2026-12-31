<script setup lang="ts">
import { computed } from 'vue'
import { NButton, NIcon, NModal, NTag } from 'naive-ui'
import {
  CopyOutline,
  ImageOutline,
  LockClosedOutline,
  ShieldCheckmarkOutline,
} from '@vicons/ionicons5'
import type { GeologyTexture } from '@/types/geology'
import { copyText, formatDateTime } from '@/utils/format'
import {
  formatUvScale,
  lithologyZh,
  textureTypeLabel,
} from './geologyStyleUi'
import GeologyTextureSurface from './GeologyTextureSurface.vue'

const props = withDefaults(
  defineProps<{
    show: boolean
    texture?: GeologyTexture | null
  }>(),
  { texture: null },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
}>()

const modalShow = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

const hasBinary = computed(() =>
  Boolean(props.texture?.previewUrl?.trim() || props.texture?.objectKey?.trim()),
)
const hasSvg = computed(() => Boolean(props.texture?.svgPattern?.trim()))

const sourceLabel = computed(() => {
  if (hasBinary.value && hasSvg.value) return '图片文件 + SVG 花纹（优先使用文件）'
  if (hasBinary.value) return '图片文件（previewUrl / objectKey）'
  if (hasSvg.value) return 'SVG 花纹片段（svgPattern）'
  return '无可用素材（渲染时回退为规则底色）'
})

const svgPattern = computed(() => props.texture?.svgPattern?.trim() ?? '')

function copySvg() {
  if (!svgPattern.value) return
  void copyText(svgPattern.value, 'SVG 花纹已复制')
}

function close() {
  modalShow.value = false
}
</script>

<template>
  <NModal
    v-model:show="modalShow"
    preset="card"
    class="geo-texture-viewer-modal"
    :style="{ width: 'min(800px, 95vw)', maxWidth: '95vw' }"
    :bordered="false"
    :auto-focus="false"
  >
    <template #header>
      <div class="tv-head">
        <div class="tv-head__eyebrow">
          <NIcon size="14"><ImageOutline /></NIcon>
          <span>TEXTURE VIEWER</span>
          <span class="tv-head__sep">/</span>
          <span v-if="texture">#{{ texture.id }}</span>
        </div>
        <div class="tv-head__title" data-texture-viewer-name>
          {{ texture?.name || '贴图详情' }}
        </div>
        <div v-if="texture" class="tv-head__sub">
          <code>{{ texture.code }}</code>
          <span class="tv-head__dot">·</span>
          <span>{{ textureTypeLabel(texture.textureType) }} {{ texture.textureType }}</span>
          <span class="tv-head__dot">·</span>
          <span>{{ texture.lithologyCode }}<template v-if="lithologyZh(texture.lithologyCode) !== texture.lithologyCode"> · {{ lithologyZh(texture.lithologyCode) }}</template></span>
        </div>
      </div>
    </template>

    <div
      v-if="texture"
      class="geo-texture-viewer"
      data-texture-viewer
      :data-texture-viewer-id="texture.id"
      :data-texture-viewer-code="texture.code"
      :data-texture-viewer-builtin="texture.isBuiltin ? 'true' : 'false'"
    >
      <div class="tv-preview">
        <GeologyTextureSurface
          :texture="texture"
          :alt="`${texture.name} 大图预览`"
          :tile-size="104"
        />
        <div class="tv-preview__badges">
          <span class="tv-badge">{{ textureTypeLabel(texture.textureType) }}</span>
          <span v-if="texture.isBuiltin" class="tv-badge tv-badge--builtin">
            <NIcon size="11"><LockClosedOutline /></NIcon>
            系统内置
          </span>
          <span v-else class="tv-badge">自定义</span>
        </div>
      </div>

      <div class="tv-notice" :class="{ 'is-builtin': texture.isBuiltin }">
        <NIcon size="15" class="tv-notice__icon">
          <LockClosedOutline v-if="texture.isBuiltin" />
          <ShieldCheckmarkOutline v-else />
        </NIcon>
        <span v-if="texture.isBuiltin">
          系统内置贴图禁止修改/删除。内置花纹为花纹蒙版 pattern_mask，建议在配色方案中以「底色+花纹 tinted_texture」模式引用；
          复制派生方案后仍可继续使用。
        </span>
        <span v-else>
          自定义贴图：可在贴图库中编辑元数据、替换文件或删除；删除后引用该贴图的规则会在渲染时自动回退为规则底色。
        </span>
      </div>

      <div class="tv-grid">
        <div class="tv-item">
          <span class="tv-k">贴图名称 name</span>
          <span class="tv-v">{{ texture.name }}</span>
        </div>
        <div class="tv-item">
          <span class="tv-k">贴图编码 code</span>
          <code class="tv-v tv-mono">{{ texture.code }}</code>
        </div>
        <div class="tv-item">
          <span class="tv-k">岩性编码 lithologyCode</span>
          <span class="tv-v">
            <code class="tv-mono">{{ texture.lithologyCode }}</code>
            <template v-if="lithologyZh(texture.lithologyCode) !== texture.lithologyCode">
              <span class="tv-muted"> · {{ lithologyZh(texture.lithologyCode) }}</span>
            </template>
          </span>
        </div>
        <div class="tv-item">
          <span class="tv-k">贴图类型 textureType</span>
          <span class="tv-v">
            {{ textureTypeLabel(texture.textureType) }}
            <code class="tv-mono tv-muted">{{ texture.textureType }}</code>
          </span>
        </div>
        <div class="tv-item">
          <span class="tv-k">默认 UV 缩放 defaultUvScale</span>
          <code class="tv-v tv-mono">{{ formatUvScale(texture.defaultUvScale) }}</code>
        </div>
        <div class="tv-item">
          <span class="tv-k">来源</span>
          <span class="tv-v">
            <NTag size="small" :bordered="false" :type="texture.isBuiltin ? 'info' : 'default'">
              {{ texture.isBuiltin ? '系统内置（只读）' : '自定义' }}
            </NTag>
          </span>
        </div>
        <div class="tv-item">
          <span class="tv-k">创建时间 createdAt</span>
          <span class="tv-v tv-mono tv-mono--sm">{{ formatDateTime(texture.createdAt) }}</span>
        </div>
        <div class="tv-item">
          <span class="tv-k">素材形式</span>
          <span class="tv-v">{{ sourceLabel }}</span>
        </div>
      </div>

      <div v-if="texture.objectKey || texture.previewUrl" class="tv-source">
        <div v-if="texture.objectKey" class="tv-source__row">
          <span class="tv-source__k">对象存储 Key</span>
          <code class="tv-source__v">{{ texture.objectKey }}</code>
        </div>
        <div v-if="texture.previewUrl" class="tv-source__row">
          <span class="tv-source__k">预览地址 previewUrl</span>
          <code class="tv-source__v">{{ texture.previewUrl }}</code>
        </div>
      </div>

      <div v-if="svgPattern" class="tv-svg" data-texture-viewer-svg>
        <div class="tv-svg__head">
          <div class="tv-svg__title">
            <span class="tv-svg__dot" aria-hidden="true" />
            SVG 花纹片段 svgPattern
            <span class="tv-svg__len">{{ svgPattern.length }} 字符</span>
          </div>
          <NButton size="tiny" secondary data-copy-svg @click="copySvg">
            <template #icon><NIcon><CopyOutline /></NIcon></template>
            复制 SVG
          </NButton>
        </div>
        <pre class="tv-svg__code">{{ svgPattern }}</pre>
      </div>

      <div class="tv-footer">
        <NButton data-texture-viewer-close @click="close">关闭</NButton>
      </div>
    </div>
  </NModal>
</template>

<style scoped>
.tv-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding-right: 24px;
}

.tv-head__eyebrow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.tv-head__sep {
  opacity: 0.4;
}

.tv-head__title {
  color: var(--gis-text);
  font-size: 17px;
  font-weight: 650;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

.tv-head__sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.tv-head__sub code {
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
}

.tv-head__dot {
  opacity: 0.45;
}

.geo-texture-viewer {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  max-height: min(72vh, 660px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 4px;
}

.tv-footer {
  display: flex;
  justify-content: flex-end;
  padding-top: 2px;
}

.tv-preview {
  position: relative;
  height: 224px;
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 12px;
  background-color: #ece6db;
}

.tv-preview__badges {
  position: absolute;
  top: 10px;
  left: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.tv-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 9px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  border-radius: 999px;
  background: rgba(8, 15, 29, 0.78);
  color: #e2e8f0;
  font-size: 10px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0.02em;
  backdrop-filter: blur(6px);
}

.tv-badge--builtin {
  border-color: rgba(251, 191, 36, 0.4);
  color: #fde68a;
}

.tv-notice {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 9px 11px;
  border: 1px solid var(--gis-border);
  border-radius: 9px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.65;
}

.tv-notice.is-builtin {
  border-color: var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
}

.tv-notice__icon {
  flex: none;
  margin-top: 2px;
}

.tv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0;
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
}

.tv-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 9px 11px;
  border-bottom: 1px solid var(--gis-border);
}

.tv-item:nth-child(odd) {
  border-right: 1px solid var(--gis-border);
}

.tv-item:nth-last-child(-n + 2) {
  border-bottom: none;
}

.tv-k {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}

.tv-v {
  color: var(--gis-text);
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.tv-mono {
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11.5px;
}

.tv-mono--sm {
  font-size: 11px;
}

.tv-muted {
  color: var(--gis-text-secondary);
}

.tv-source {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 11px;
  border: 1px solid var(--gis-border);
  border-radius: 9px;
  background: var(--gis-card);
}

.tv-source__row {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 10px;
  min-width: 0;
}

.tv-source__k {
  flex: none;
  width: 170px;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.6;
}

.tv-source__v {
  flex: 1 1 220px;
  min-width: 0;
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10.5px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.tv-svg {
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
}

.tv-svg__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
}

.tv-svg__title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--gis-text);
  font-size: 11px;
  font-weight: 600;
}

.tv-svg__dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--gis-accent);
  box-shadow: 0 0 7px var(--gis-accent);
}

.tv-svg__len {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  font-weight: 400;
}

.tv-svg__code {
  margin: 0;
  max-height: 170px;
  overflow: auto;
  padding: 10px 11px;
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

@media (max-width: 620px) {
  .geo-texture-viewer {
    max-height: min(68vh, 620px);
  }

  .tv-preview {
    height: 172px;
  }

  .tv-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .tv-item:nth-child(odd) {
    border-right: none;
  }

  .tv-item:nth-last-child(-n + 2) {
    border-bottom: 1px solid var(--gis-border);
  }

  .tv-item:last-child {
    border-bottom: none;
  }

  .tv-source__k {
    width: auto;
  }
}

:global(.geo-texture-viewer-modal .n-card__header) {
  padding: 14px 20px 10px;
}

:global(.geo-texture-viewer-modal .n-card__content) {
  padding: 10px 20px 14px;
}

@media (max-width: 560px) {
  :global(.geo-texture-viewer-modal .n-card__header) {
    padding: 12px 14px 8px;
  }

  :global(.geo-texture-viewer-modal .n-card__content) {
    padding: 8px 12px 12px;
  }
}
</style>
