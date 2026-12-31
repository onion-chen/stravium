<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NButton, NCheckbox, NIcon, NSpin } from 'naive-ui'
import {
  ChevronForwardOutline,
  FileTrayOutline,
  FolderOpenOutline,
  FolderOutline,
  LayersOutline,
} from '@vicons/ionicons5'
import type { ApiKeyServiceTreeResponse } from '@/types/domain'
import {
  flattenScopeRows,
  isPublicScopeLayer,
  toggleScopeFolder,
  toggleScopeLayer,
  type ApiKeyScopeSelection,
} from '@/utils/apiKeyScope'

const props = withDefaults(
  defineProps<{
    tree: ApiKeyServiceTreeResponse | null
    folderIds: number[]
    layerIds: number[]
    loading?: boolean
    error?: string
    disabled?: boolean
  }>(),
  { loading: false, error: '', disabled: false },
)

const emit = defineEmits<{
  (e: 'change', selection: ApiKeyScopeSelection): void
  (e: 'retry'): void
}>()

const SERVICE_TYPE_SHORT_LABELS: Record<string, string> = {
  wms_wmts: 'WMS/WMTS',
  wfs: 'WFS',
  mvt: 'MVT',
  terrain: '地形',
  '3dtiles': '3D Tiles',
  three_model: 'Three.js',
  gravity_field: '重力数据',
  geology_model: '地质模型',
}

const collapsedIds = ref<Set<number>>(new Set())
const selection = computed<ApiKeyScopeSelection>(() => ({
  folderIds: props.folderIds,
  layerIds: props.layerIds,
}))
const rows = computed(() => flattenScopeRows(props.tree, selection.value, collapsedIds.value))
const uncategorized = computed(() => props.tree?.uncategorizedLayers || [])
const explicitLayerIds = computed(() => new Set(props.layerIds))
const isEmpty = computed(
  () => !props.tree || (rows.value.length === 0 && uncategorized.value.length === 0),
)

watch(
  () => props.tree,
  () => {
    collapsedIds.value = new Set()
  },
)

function serviceTypeLabel(serviceType: string): string {
  return SERVICE_TYPE_SHORT_LABELS[serviceType] || serviceType || '数据服务'
}

function indentStyle(depth: number) {
  return { paddingLeft: `${8 + Math.min(Math.max(depth, 0), 7) * 18}px` }
}

function toggleCollapse(folderId: number) {
  if (props.disabled) return
  const next = new Set(collapsedIds.value)
  if (next.has(folderId)) next.delete(folderId)
  else next.add(folderId)
  collapsedIds.value = next
}

function applySelection(next: ApiKeyScopeSelection) {
  const unchanged =
    next.folderIds.length === props.folderIds.length &&
    next.layerIds.length === props.layerIds.length &&
    next.folderIds.every((id, index) => id === props.folderIds[index]) &&
    next.layerIds.every((id, index) => id === props.layerIds[index])
  if (!unchanged) emit('change', next)
}

function toggleFolder(folderId: number) {
  if (props.disabled) return
  applySelection(toggleScopeFolder(props.tree, selection.value, folderId))
}

function toggleLayer(layerId: number) {
  if (props.disabled) return
  applySelection(toggleScopeLayer(props.tree, selection.value, layerId))
}
</script>

<template>
  <div class="ai-scope" data-scope-tree-wrap>
    <div v-if="loading" class="ai-scope-state" data-scope-tree-loading role="status">
      <NSpin size="small" />
      <span>正在加载服务目录…</span>
    </div>

    <div v-else-if="error" class="ai-scope-state is-error" data-scope-tree-error role="alert">
      <div class="ai-scope-state__text">
        <div class="ai-scope-state__title">服务目录没有加载出来</div>
        <div class="ai-scope-state__desc">{{ error }}</div>
      </div>
      <NButton
        size="tiny"
        secondary
        type="primary"
        :disabled="disabled"
        data-scope-tree-retry
        @click="emit('retry')"
      >
        重试
      </NButton>
    </div>

    <div v-else-if="isEmpty" class="ai-scope-state" data-scope-tree-empty>
      <NIcon size="18"><FileTrayOutline /></NIcon>
      <div class="ai-scope-state__text">
        <div class="ai-scope-state__title">还没有可授权的已发布服务</div>
        <div class="ai-scope-state__desc">
          可以先选择「全部服务」，或者发布服务后再来指定范围。
        </div>
      </div>
    </div>

    <div
      v-else
      class="ai-scope-list"
      role="group"
      aria-label="已发布服务目录"
      data-scope-tree
    >
      <template v-for="row in rows" :key="row.key">
        <div
          v-if="row.kind === 'folder'"
          class="ai-scope-row is-folder"
          :class="{ 'is-checked': row.checked, 'is-covered': row.covered }"
          :style="indentStyle(row.depth)"
          :data-scope-folder="row.folder.id"
          :title="
            row.covered
              ? '已由上级文件夹授权；如需单独调整，请先取消上级文件夹'
              : undefined
          "
        >
          <button
            v-if="row.hasChildren"
            type="button"
            class="ai-scope-toggle"
            :aria-label="row.collapsed ? `展开 ${row.folder.name}` : `收起 ${row.folder.name}`"
            :aria-expanded="!row.collapsed"
            :disabled="disabled"
            data-scope-toggle
            @click="toggleCollapse(row.folder.id)"
          >
            <NIcon size="12" class="ai-scope-chevron" :class="{ 'is-expanded': !row.collapsed }">
              <ChevronForwardOutline />
            </NIcon>
          </button>
          <span v-else class="ai-scope-toggle-spacer" aria-hidden="true" />

          <NCheckbox
            :checked="row.checked"
            :indeterminate="row.indeterminate"
            :disabled="disabled || row.covered"
            :title="
              row.covered
                ? '已由上级文件夹授权；如需单独调整，请先取消上级文件夹'
                : undefined
            "
            :aria-label="`选择文件夹 ${row.folder.name}`"
            data-scope-check
            @update:checked="toggleFolder(row.folder.id)"
          />

          <NIcon size="15" class="ai-scope-icon is-folder">
            <FolderOpenOutline v-if="row.hasChildren && !row.collapsed" />
            <FolderOutline v-else />
          </NIcon>

          <button
            type="button"
            class="ai-scope-name"
            :disabled="disabled || row.covered"
            :title="row.folder.name"
            @click="toggleFolder(row.folder.id)"
          >
            {{ row.folder.name }}
          </button>

          <span
            class="ai-scope-count"
            :title="`文件夹下共有 ${row.layerCount} 个服务（含子文件夹）；勾选后也包含以后新增的服务`"
            data-scope-folder-count
          >
            {{ row.layerCount }}
          </span>
          <span v-if="row.covered" class="sr-only">
            已由上级文件夹授权；如需单独调整，请先取消上级文件夹
          </span>
        </div>

        <div
          v-else
          class="ai-scope-row is-layer"
          :class="{ 'is-checked': row.checked, 'is-covered': row.covered, 'is-public': row.isPublic }"
          :style="indentStyle(row.depth)"
          :data-scope-layer="row.layer.id"
          :title="
            row.isPublic
              ? '公开服务默认放行，无需手动勾选'
              : row.covered
                ? '已由文件夹授权；如需单独取消，请先取消对应的文件夹'
                : undefined
          "
        >
          <span class="ai-scope-toggle-spacer" aria-hidden="true" />
          <NCheckbox
            :checked="row.isPublic ? true : row.checked"
            :disabled="disabled || row.isPublic || row.covered"
            :title="
              row.isPublic
                ? '公开服务默认放行，无需手动勾选'
                : row.covered
                  ? '已由文件夹授权；如需单独取消，请先取消对应的文件夹'
                  : undefined
            "
            :aria-label="
              row.isPublic
                ? `${row.layer.name}（公开服务，默认放行）`
                : `选择服务 ${row.layer.name}`
            "
            data-scope-check
            @update:checked="toggleLayer(row.layer.id)"
          />
          <NIcon size="14" class="ai-scope-icon is-layer"><LayersOutline /></NIcon>
          <button
            type="button"
            class="ai-scope-name"
            :disabled="disabled || row.isPublic || row.covered"
            :title="
              row.isPublic
                ? '公开服务默认放行，无需手动勾选'
                : row.layer.name
            "
            @click="toggleLayer(row.layer.id)"
          >
            {{ row.layer.name }}
          </button>
          <span v-if="row.isPublic" class="ai-scope-public">公开 · 默认放行</span>
          <span class="ai-scope-tag" :title="`${row.layer.name} · ${serviceTypeLabel(String(row.layer.serviceType))}`">
            {{ serviceTypeLabel(String(row.layer.serviceType)) }}
          </span>
          <span v-if="row.layer.enabled === false" class="ai-scope-off">已停用</span>
          <span v-if="row.covered" class="sr-only">
            已由文件夹授权；如需单独取消，请先取消对应的文件夹
          </span>
        </div>
      </template>

      <template v-if="uncategorized.length > 0">
        <div class="ai-scope-divider" role="separator" data-scope-uncategorized>
          <span>未分类服务</span>
          <span class="ai-scope-divider__count">{{ uncategorized.length }}</span>
        </div>

        <div
          v-for="layer in uncategorized"
          :key="`uncategorized-${layer.id}`"
          class="ai-scope-row is-layer"
          :class="{
            'is-checked': isPublicScopeLayer(layer) || explicitLayerIds.has(layer.id),
            'is-public': isPublicScopeLayer(layer),
          }"
          :style="indentStyle(0)"
          :data-scope-layer="layer.id"
          :title="isPublicScopeLayer(layer) ? '公开服务默认放行，无需手动勾选' : undefined"
        >
          <span class="ai-scope-toggle-spacer" aria-hidden="true" />
          <NCheckbox
            :checked="isPublicScopeLayer(layer) ? true : explicitLayerIds.has(layer.id)"
            :disabled="disabled || isPublicScopeLayer(layer)"
            :title="isPublicScopeLayer(layer) ? '公开服务默认放行，无需手动勾选' : undefined"
            :aria-label="
              isPublicScopeLayer(layer)
                ? `${layer.name}（公开服务，默认放行）`
                : `选择服务 ${layer.name}`
            "
            data-scope-check
            @update:checked="toggleLayer(layer.id)"
          />
          <NIcon size="14" class="ai-scope-icon is-layer"><LayersOutline /></NIcon>
          <button
            type="button"
            class="ai-scope-name"
            :disabled="disabled || isPublicScopeLayer(layer)"
            :title="
              isPublicScopeLayer(layer)
                ? '公开服务默认放行，无需手动勾选'
                : layer.name
            "
            @click="toggleLayer(layer.id)"
          >
            {{ layer.name }}
          </button>
          <span v-if="isPublicScopeLayer(layer)" class="ai-scope-public">公开 · 默认放行</span>
          <span class="ai-scope-tag" :title="`${layer.name} · ${serviceTypeLabel(String(layer.serviceType))}`">
            {{ serviceTypeLabel(String(layer.serviceType)) }}
          </span>
          <span v-if="layer.enabled === false" class="ai-scope-off">已停用</span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.ai-scope {
  width: 100%;
  min-width: 0;
}

.ai-scope-list {
  max-height: 280px;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
  scrollbar-width: thin;
}

.ai-scope-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding-top: 3px;
  padding-bottom: 3px;
  padding-right: 6px;
  border-radius: 7px;
  color: var(--gis-text-secondary);
  font-size: 12.5px;
  line-height: 1.4;
  transition:
    background-color 140ms ease,
    color 140ms ease;
}

.ai-scope-row:hover {
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.ai-scope-row.is-folder {
  color: var(--gis-text);
  font-weight: 500;
}

.ai-scope-row.is-covered .ai-scope-name,
.ai-scope-row.is-public .ai-scope-name {
  cursor: default;
}

.ai-scope-public {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--gis-health-ok-border);
  border-radius: 999px;
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.4;
  white-space: nowrap;
}

.ai-scope-row :deep(.n-checkbox) {
  flex: none;
}

.ai-scope-toggle,
.ai-scope-toggle-spacer {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 22px;
}

.ai-scope-toggle {
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-muted);
  cursor: pointer;
}

.ai-scope-toggle:hover {
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.ai-scope-toggle:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.ai-scope-chevron {
  transition: transform 180ms var(--gis-ease-out);
}

.ai-scope-chevron.is-expanded {
  transform: rotate(90deg);
}

.ai-scope-icon {
  flex: none;
  color: var(--gis-text-muted);
}

.ai-scope-icon.is-folder {
  color: var(--gis-accent);
}

.ai-scope-name {
  min-width: 0;
  flex: 1;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  line-height: 1.5;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.ai-scope-name:disabled {
  cursor: default;
}

.ai-scope-name:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
  border-radius: 4px;
}

.ai-scope-count {
  flex: none;
  min-width: 22px;
  padding: 0 5px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card);
  color: var(--gis-text-muted);
  font-family: 'JetBrains Mono', 'Cascadia Code', ui-monospace, monospace;
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  font-weight: 500;
  line-height: 18px;
  text-align: center;
}

.ai-scope-row.is-checked .ai-scope-count {
  border-color: var(--gis-border-strong);
  color: var(--gis-accent);
}

.ai-scope-tag {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card);
  color: var(--gis-text-muted);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
  white-space: nowrap;
}

.ai-scope-off {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--gis-health-warn-border);
  border-radius: 999px;
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
  font-size: 10px;
  font-weight: 500;
  line-height: 1.5;
  white-space: nowrap;
}

.ai-scope-divider {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 6px 2px;
  padding: 8px 4px 4px;
  border-top: 1px dashed var(--gis-border);
  color: var(--gis-text-muted);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
}

.ai-scope-divider__count {
  min-width: 20px;
  padding: 0 5px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card);
  font-family: 'JetBrains Mono', 'Cascadia Code', ui-monospace, monospace;
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  line-height: 17px;
  text-align: center;
}

.ai-scope-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 108px;
  padding: 16px 14px;
  border: 1px dashed var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-muted);
  font-size: 12px;
  line-height: 1.6;
}

.ai-scope-state__text {
  min-width: 0;
}

.ai-scope-state__title {
  color: var(--gis-text-secondary);
  font-weight: 500;
}

.ai-scope-state__desc {
  margin-top: 2px;
  color: var(--gis-text-muted);
  font-size: 11.5px;
}

.ai-scope-state.is-error {
  justify-content: space-between;
  border-style: solid;
  border-color: var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
  text-align: left;
}

.ai-scope-state.is-error .ai-scope-state__title,
.ai-scope-state.is-error .ai-scope-state__desc {
  color: var(--gis-health-bad-text);
}

@media (prefers-reduced-motion: reduce) {
  .ai-scope-row,
  .ai-scope-chevron {
    transition: none;
  }
}
</style>
