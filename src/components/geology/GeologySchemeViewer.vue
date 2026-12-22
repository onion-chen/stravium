<script setup lang="ts">
import { computed } from 'vue'
import {
  NButton,
  NDrawer,
  NDrawerContent,
  NIcon,
  NTag,
} from 'naive-ui'
import {
  InformationCircleOutline,
  LayersOutline,
  LockClosedOutline,
  StarOutline,
} from '@vicons/ionicons5'
import type { GeologyFillMode, GeologyRule, GeologyScheme, GeologyTexture } from '@/types/geology'
import { formatDateTime } from '@/utils/format'
import { fillModeLabel, formatDecimal, formatUvScale, lithologyZh } from './geologyStyleUi'
import GeologyRuleSwatch from './GeologyRuleSwatch.vue'
import GeologySchemePreview from './GeologySchemePreview.vue'

const props = withDefaults(
  defineProps<{
    show: boolean
    scheme: GeologyScheme | null
    texturesById?: Map<number, GeologyTexture>
  }>(),
  {
    texturesById: () => new Map<number, GeologyTexture>(),
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
}>()

const drawerShow = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

interface RuleDisplay {
  texture: GeologyTexture | null
  textureState: 'solid' | 'ok' | 'missing'
  mismatch: boolean
  textureText: string
}

const ruleDisplays = computed<RuleDisplay[]>(() => {
  if (!props.scheme) return []
  return props.scheme.rules.map((rule) => buildRuleDisplay(rule))
})

function buildRuleDisplay(rule: GeologyRule): RuleDisplay {
  const texture =
    rule.textureId !== null && Number.isFinite(rule.textureId)
      ? props.texturesById.get(rule.textureId) ?? null
      : null
  let state: RuleDisplay['textureState'] = 'solid'
  if (rule.fillMode !== 'solid') {
    state = texture ? 'ok' : 'missing'
  }
  let mismatch = false
  if (texture && rule.fillMode === 'texture' && texture.textureType !== 'color_texture') {
    mismatch = true
  }
  if (texture && rule.fillMode === 'tinted_texture' && texture.textureType !== 'pattern_mask') {
    mismatch = true
  }
  let textureText = ''
  if (rule.fillMode === 'solid') {
    textureText = '纯色模式不使用贴图'
  } else if (rule.textureId === null) {
    textureText = '未配置（回退纯色）'
  } else if (!texture) {
    textureText = `#${rule.textureId} 不存在或无权访问`
  } else {
    textureText = `${texture.name} · ${texture.code}`
  }
  return { texture, textureState: state, mismatch, textureText }
}

function displayFor(index: number): RuleDisplay {
  return ruleDisplays.value[index] as RuleDisplay
}

function modeTagType(mode: GeologyFillMode): 'default' | 'info' | 'success' {
  if (mode === 'texture') return 'info'
  if (mode === 'tinted_texture') return 'success'
  return 'default'
}

const modeSummary = computed(() => {
  const rules = props.scheme?.rules ?? []
  if (rules.length === 0) return '暂无规则'
  const counts: Record<GeologyFillMode, number> = { solid: 0, texture: 0, tinted_texture: 0 }
  for (const rule of rules) counts[rule.fillMode] += 1
  const parts: string[] = []
  if (counts.solid > 0) parts.push(`纯色 ${counts.solid}`)
  if (counts.texture > 0) parts.push(`成品贴图 ${counts.texture}`)
  if (counts.tinted_texture > 0) parts.push(`底色+花纹 ${counts.tinted_texture}`)
  return parts.join(' · ')
})

function close() {
  drawerShow.value = false
}
</script>

<template>
  <NDrawer v-model:show="drawerShow" placement="right" width="min(760px, 95vw)" :auto-focus="true">
    <NDrawerContent
      title="配色方案详情"
      closable
      :native-scrollbar="false"
      body-content-style="padding: 14px 20px 22px;"
    >
      <div
        v-if="scheme"
        class="geo-scheme-viewer"
        data-scheme-viewer
        :data-scheme-viewer-id="scheme.id"
        :data-scheme-viewer-builtin="scheme.isBuiltin ? 'true' : 'false'"
        :data-scheme-viewer-default="scheme.isDefault ? 'true' : 'false'"
      >
        <div class="viewer-head">
          <div class="viewer-eyebrow">
            <span class="viewer-eyebrow__dot" aria-hidden="true" />
            <span>SCHEME · #{{ scheme.id }}</span>
            <span class="viewer-eyebrow__sep">/</span>
            <span>{{ scheme.isBuiltin ? 'BUILTIN' : 'CUSTOM' }}</span>
          </div>
          <h3 class="viewer-name" data-scheme-viewer-name>{{ scheme.name }}</h3>
          <div class="viewer-tags">
            <NTag v-if="scheme.isBuiltin" size="small" type="info" :bordered="false">
              <template #icon><NIcon><LockClosedOutline /></NIcon></template>
              系统内置
            </NTag>
            <NTag v-else size="small" :bordered="false">自定义</NTag>
            <NTag v-if="scheme.isDefault" size="small" type="success" :bordered="false">
              <template #icon><NIcon><StarOutline /></NIcon></template>
              默认
            </NTag>
            <NTag size="small" :bordered="false">
              <template #icon><NIcon><LayersOutline /></NIcon></template>
              {{ scheme.rules.length }} 条规则
            </NTag>
          </div>
          <p class="viewer-desc">{{ scheme.description || '该方案暂无描述。' }}</p>
          <div class="viewer-meta">
            <span class="viewer-meta__item">
              <span class="viewer-meta__k">创建</span>
              <span class="viewer-meta__v">{{ formatDateTime(scheme.createdAt) }}</span>
            </span>
            <span class="viewer-meta__item">
              <span class="viewer-meta__k">更新</span>
              <span class="viewer-meta__v">{{ formatDateTime(scheme.updatedAt || scheme.createdAt) }}</span>
            </span>
          </div>
          <div class="viewer-notice" :class="{ 'is-builtin': scheme.isBuiltin }">
            <NIcon size="15" class="viewer-notice__icon">
              <LockClosedOutline v-if="scheme.isBuiltin" />
              <InformationCircleOutline v-else />
            </NIcon>
            <span v-if="scheme.isBuiltin">
              系统内置方案只读：可查看或复制派生，禁止直接修改 / 删除；复制派生出的自定义方案可自由编辑。
            </span>
            <span v-else>
              自定义方案：可在方案列表中编辑、复制派生、设为默认或删除；此视图仅展示当前已保存的配置。
            </span>
          </div>
        </div>

        <div class="viewer-section">
          <div class="viewer-section__head">
            <span class="viewer-section__title">规则色块总览</span>
            <span class="viewer-section__sub">{{ modeSummary }}</span>
          </div>
          <div class="viewer-preview-card">
            <GeologySchemePreview :rules="scheme.rules" :textures-by-id="texturesById" :max="40" />
          </div>
        </div>

        <div class="viewer-section">
          <div class="viewer-section__head">
            <span class="viewer-section__title">匹配规则（{{ scheme.rules.length }}）</span>
            <span class="viewer-section__sub">优先级：地层编码 → 岩性编码 → 关键词 → 兜底纯色</span>
          </div>

          <div v-if="scheme.rules.length === 0" class="viewer-rules-empty" data-viewer-rules-empty>
            该方案尚未配置规则，渲染时将使用兜底调色板。
          </div>
          <ol v-else class="viewer-rules">
            <li
              v-for="(rule, index) in scheme.rules"
              :key="index"
              class="viewer-rule"
              data-rule-row
              data-viewer-rule-row
              :data-rule-index="index"
              :data-rule-mode="rule.fillMode"
              :data-rule-color="rule.color"
              :data-rule-texture-id="rule.textureId ?? ''"
            >
              <div class="viewer-rule__swatch">
                <GeologyRuleSwatch
                  :rule="rule"
                  :texture="displayFor(index).texture"
                  size="lg"
                  :tile-size="62"
                />
              </div>
              <div class="viewer-rule__content">
                <div class="viewer-rule__head">
                  <span class="viewer-rule__index">#{{ String(index + 1).padStart(2, '0') }}</span>
                  <NTag size="tiny" :bordered="false" :type="modeTagType(rule.fillMode)">
                    {{ fillModeLabel(rule.fillMode) }}
                  </NTag>
                  <NTag
                    v-if="displayFor(index).textureState === 'missing'"
                    size="tiny"
                    type="warning"
                    :bordered="false"
                  >
                    缺贴图 · 回退纯色
                  </NTag>
                  <NTag
                    v-if="displayFor(index).mismatch"
                    size="tiny"
                    type="warning"
                    :bordered="false"
                  >
                    贴图类型不匹配
                  </NTag>
                </div>

                <div class="viewer-rule__match">
                  <span v-if="rule.stratumCode" class="match-chip" data-viewer-match="stratum">
                    <span class="match-chip__k">地层</span>
                    <span class="match-chip__v">{{ rule.stratumCode }}</span>
                  </span>
                  <span v-if="rule.lithologyCode" class="match-chip" data-viewer-match="lithology">
                    <span class="match-chip__k">岩性</span>
                    <span class="match-chip__v">
                      {{ rule.lithologyCode }}
                      <template v-if="lithologyZh(rule.lithologyCode) !== rule.lithologyCode">
                        · {{ lithologyZh(rule.lithologyCode) }}
                      </template>
                    </span>
                  </span>
                  <span v-if="rule.matchKeywords.length > 0" class="match-chip" data-viewer-match="keywords">
                    <span class="match-chip__k">关键词</span>
                    <span class="match-chip__v">{{ rule.matchKeywords.join('、') }}</span>
                  </span>
                  <span
                    v-if="!rule.stratumCode && !rule.lithologyCode && rule.matchKeywords.length === 0"
                    class="match-chip is-empty"
                  >
                    <span class="match-chip__k">匹配</span>
                    <span class="match-chip__v">兜底规则（未设置条件）</span>
                  </span>
                </div>

                <div class="viewer-rule__props">
                  <span class="prop-chip">
                    <span
                      class="prop-chip__dot"
                      :style="{ backgroundColor: rule.color || '#C8A97E' }"
                      aria-hidden="true"
                    />
                    <span class="prop-chip__k">颜色</span>
                    <code class="prop-chip__v">{{ rule.color }}</code>
                  </span>
                  <span class="prop-chip">
                    <span class="prop-chip__k">贴图</span>
                    <span class="prop-chip__v">{{ displayFor(index).textureText }}</span>
                  </span>
                  <span class="prop-chip">
                    <span class="prop-chip__k">UV</span>
                    <code class="prop-chip__v">{{ formatUvScale(rule.uvScale) }}</code>
                  </span>
                  <span class="prop-chip">
                    <span class="prop-chip__k">不透明度</span>
                    <code class="prop-chip__v">{{ formatDecimal(rule.opacity, 2) }}</code>
                  </span>
                  <span class="prop-chip">
                    <span class="prop-chip__k">粗糙度</span>
                    <code class="prop-chip__v">{{ formatDecimal(rule.roughness, 2) }}</code>
                  </span>
                </div>
              </div>
            </li>
          </ol>
        </div>

        <div class="viewer-footer">
          <NButton data-scheme-viewer-close @click="close">关闭</NButton>
        </div>
      </div>
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.geo-scheme-viewer {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
  --geo-soft: var(--gis-card-elevated);
}

.viewer-head {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background:
    radial-gradient(120% 120% at 100% 0%, rgba(34, 211, 238, 0.09), transparent 55%),
    var(--gis-card-elevated);
}

.viewer-eyebrow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.viewer-eyebrow__dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--gis-accent);
  box-shadow: 0 0 8px var(--gis-accent);
}

.viewer-eyebrow__sep {
  opacity: 0.45;
}

.viewer-name {
  margin: 0;
  color: var(--gis-text);
  font-size: 18px;
  font-weight: 650;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

.viewer-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.viewer-desc {
  margin: 2px 0 0;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.viewer-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding-top: 8px;
  border-top: 1px dashed var(--gis-border);
  font-size: 11px;
}

.viewer-meta__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.viewer-meta__k {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  letter-spacing: 0.04em;
}

.viewer-meta__v {
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
}

.viewer-notice {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 8px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card);
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.65;
}

.viewer-notice.is-builtin {
  border-color: var(--gis-health-warn-border);
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
}

.viewer-notice__icon {
  flex: none;
  margin-top: 2px;
}

.viewer-footer {
  display: flex;
  justify-content: flex-end;
  padding-top: 2px;
}

.viewer-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.viewer-section__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 12px;
}

.viewer-section__title {
  color: var(--gis-text);
  font-size: 13px;
  font-weight: 600;
}

.viewer-section__sub {
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}

.viewer-preview-card {
  padding: 12px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
}

.viewer-rules {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.viewer-rules-empty {
  padding: 18px 14px;
  border: 1px dashed var(--gis-border);
  border-radius: 10px;
  color: var(--gis-text-muted);
  font-size: 12px;
  line-height: 1.6;
  text-align: center;
}

.viewer-rule {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
  padding: 11px 12px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card);
  transition: border-color 160ms ease, background-color 160ms ease;
}

.viewer-rule:hover {
  border-color: var(--gis-border-strong);
  background: var(--gis-card-elevated);
}

.viewer-rule__swatch {
  flex: none;
  padding-top: 1px;
}

.viewer-rule__content {
  display: flex;
  flex: 1 1 220px;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}

.viewer-rule__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.viewer-rule__index {
  margin-right: 1px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
  font-weight: 600;
}

.viewer-rule__match {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.match-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  padding: 3px 7px;
  border: 1px solid var(--gis-border);
  border-radius: 6px;
  background: var(--gis-card-elevated);
  font-size: 11px;
  line-height: 1.5;
}

.match-chip__k {
  flex: none;
  color: var(--gis-text-muted);
  font-size: 10px;
}

.match-chip__v {
  min-width: 0;
  color: var(--gis-text);
  font-weight: 500;
  overflow-wrap: anywhere;
}

.match-chip.is-empty .match-chip__v {
  color: var(--gis-text-muted);
  font-weight: 400;
}

.viewer-rule__props {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.prop-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  padding: 2px 7px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card);
  font-size: 10.5px;
  line-height: 1.6;
}

.prop-chip__dot {
  flex: none;
  width: 9px;
  height: 9px;
  border-radius: 2px;
  border: 1px solid rgba(15, 23, 42, 0.25);
}

.prop-chip__k {
  flex: none;
  color: var(--gis-text-muted);
}

.prop-chip__v {
  min-width: 0;
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

@media (max-width: 520px) {
  .viewer-rule {
    gap: 9px;
    padding: 10px;
  }

  .viewer-rule__swatch :deep(.geo-rule-swatch) {
    width: 46px;
    height: 32px;
  }

  .viewer-rule__content {
    flex-basis: 160px;
  }
}
</style>
