<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NIcon } from 'naive-ui'
import {
  ChevronForwardOutline,
  FileTrayOutline,
  FolderOpenOutline,
  FolderOutline,
} from '@vicons/ionicons5'
import type { GisFolderTreeNodeView, GisFolderTreeResponse } from '@/types/domain'
import { findFolderPath } from '@/utils/folders'

/**
 * 旧版图层浏览左侧「数据集目录」只读树（保留给历史逻辑；新版图层预览已改为图层目录下拉与目录树分组）：
 * - 固定「全部」「未分类」入口，其余为数据集逻辑文件夹（scope=dataset）；
 * - 选中某个文件夹时由父页面按「该文件夹及子文件夹内的数据集」筛选图层；
 * - 计数表示当前目录下可浏览的图层数量（含子目录），与展示的图层列表口径一致。
 */
interface DirectoryRow {
  key: string
  kind: 'all' | 'uncategorized' | 'folder'
  id: number | null
  label: string
  depth: number
  count: number
  hasChildren: boolean
  collapsed: boolean
}

const props = withDefaults(
  defineProps<{
    tree: GisFolderTreeResponse | null
    totalCount: number
    uncategorizedCount: number
    /** 每个文件夹及其子目录内的可浏览图层数。 */
    folderCounts: Record<number, number>
    /** null=全部，0=未分类，正整数=具体文件夹。 */
    selectedFolderId: number | null
    loading?: boolean
    error?: string
  }>(),
  { loading: false, error: '' },
)

const emit = defineEmits<{
  (e: 'select', value: number | null): void
  (e: 'retry'): void
}>()

const expanded = ref(true)
const collapsedIds = ref<Set<number>>(new Set())

const selectedLabel = computed(() => {
  if (props.selectedFolderId === null) return '全部'
  if (props.selectedFolderId === 0) return '未分类'
  const path = findFolderPath(props.tree?.tree, props.selectedFolderId)
  return path.length > 0 ? path.map((node) => node.name).join(' / ') : ''
})

const rows = computed<DirectoryRow[]>(() => {
  const result: DirectoryRow[] = [
    {
      key: 'all',
      kind: 'all',
      id: null,
      label: '全部',
      depth: 0,
      count: props.totalCount,
      hasChildren: false,
      collapsed: false,
    },
    {
      key: 'uncategorized',
      kind: 'uncategorized',
      id: 0,
      label: '未分类',
      depth: 0,
      count: props.uncategorizedCount,
      hasChildren: false,
      collapsed: false,
    },
  ]

  const walk = (nodes: GisFolderTreeNodeView[], depth: number) => {
    for (const node of nodes) {
      const hasChildren = Array.isArray(node.children) && node.children.length > 0
      const collapsed = collapsedIds.value.has(node.id)
      result.push({
        key: `folder-${node.id}`,
        kind: 'folder',
        id: node.id,
        label: node.name,
        depth,
        count: props.folderCounts[node.id] ?? 0,
        hasChildren,
        collapsed,
      })
      if (hasChildren && !collapsed) {
        walk(node.children, depth + 1)
      }
    }
  }
  if (props.tree) walk(props.tree.tree, 0)
  return result
})

/** 外部选中某个深层文件夹时，自动展开其祖先，确保当前目录在树中可见。 */
watch(
  [() => props.selectedFolderId, () => props.tree] as const,
  ([selected, tree]) => {
    if (selected === null || selected <= 0) return
    const path = findFolderPath(tree?.tree, selected)
    if (path.length <= 1) return
    const next = new Set(collapsedIds.value)
    let changed = false
    for (const node of path.slice(0, -1)) {
      if (next.delete(node.id)) changed = true
    }
    if (changed) collapsedIds.value = next
  },
  { immediate: true },
)

function toggleExpanded() {
  expanded.value = !expanded.value
}

function toggleFolder(folderId: number | null) {
  if (folderId === null) return
  const next = new Set(collapsedIds.value)
  if (next.has(folderId)) next.delete(folderId)
  else next.add(folderId)
  collapsedIds.value = next
}

function selectRow(row: DirectoryRow) {
  if (props.selectedFolderId === row.id) return
  emit('select', row.id)
}

function rowAriaLabel(row: DirectoryRow): string {
  if (row.kind === 'all') return `全部图层，共 ${row.count} 个`
  if (row.kind === 'uncategorized') return `未分类，共 ${row.count} 个图层`
  return `${row.label}，含子目录共 ${row.count} 个图层`
}
</script>

<template>
  <section class="browse-dataset" data-dataset-directory aria-label="数据集目录">
    <div class="browse-dataset__header">
      <button
        type="button"
        class="browse-dataset__toggle"
        :aria-expanded="expanded ? 'true' : 'false'"
        aria-controls="browse-dataset-body"
        @click="toggleExpanded"
      >
        <NIcon
          size="12"
          class="browse-dataset__chevron"
          :class="{ 'is-expanded': expanded }"
          aria-hidden="true"
        >
          <ChevronForwardOutline />
        </NIcon>
        <NIcon size="15" class="browse-dataset__title-icon" aria-hidden="true">
          <FolderOpenOutline />
        </NIcon>
        <span class="browse-dataset__title">数据集目录</span>
      </button>
      <span
        v-if="expanded"
        class="browse-dataset__current"
        :title="selectedLabel ? `当前目录：${selectedLabel}` : undefined"
      >
        {{ selectedLabel || '全部' }}
      </span>
    </div>

    <div v-show="expanded" id="browse-dataset-body" class="browse-dataset__body">
      <div v-if="error" class="browse-dataset__error" role="alert">
        <span class="min-w-0 flex-1">{{ error }}</span>
        <button type="button" class="browse-dataset__retry" @click="emit('retry')">
          重试
        </button>
      </div>

      <div
        v-if="loading && !tree"
        class="browse-dataset__placeholder"
        role="status"
        aria-live="polite"
      >
        正在加载数据集目录…
      </div>

      <template v-else-if="tree">
        <nav class="browse-dataset__scroll" aria-label="按数据集目录筛选图层">
          <ul class="browse-dataset__list">
            <li
              v-for="row in rows"
              :key="row.key"
              class="browse-dataset__row"
              :class="{ 'is-active': selectedFolderId === row.id }"
              :style="{ paddingLeft: `${row.depth * 14}px` }"
              :data-directory-entry="row.kind"
              :data-directory-folder-id="row.kind === 'folder' ? row.id : undefined"
            >
              <button
                v-if="row.kind === 'folder' && row.hasChildren"
                type="button"
                class="browse-dataset__caret"
                :aria-label="`${row.collapsed ? '展开' : '收起'}文件夹 ${row.label}`"
                :aria-expanded="row.collapsed ? 'false' : 'true'"
                @click="toggleFolder(row.id)"
              >
                <NIcon
                  size="11"
                  class="browse-dataset__chevron"
                  :class="{ 'is-expanded': !row.collapsed }"
                  aria-hidden="true"
                >
                  <ChevronForwardOutline />
                </NIcon>
              </button>
              <span v-else class="browse-dataset__caret-spacer" aria-hidden="true" />

              <button
                type="button"
                class="browse-dataset__entry"
                :aria-current="selectedFolderId === row.id ? 'true' : undefined"
                :aria-label="rowAriaLabel(row)"
                :title="rowAriaLabel(row)"
                @click="selectRow(row)"
              >
                <NIcon size="14" class="browse-dataset__entry-icon" aria-hidden="true">
                  <FileTrayOutline v-if="row.kind === 'uncategorized'" />
                  <FolderOpenOutline
                    v-else-if="row.kind === 'folder' && row.hasChildren && !row.collapsed"
                  />
                  <FolderOutline v-else />
                </NIcon>
                <span class="browse-dataset__entry-name">{{ row.label }}</span>
                <span class="browse-dataset__entry-count" data-directory-count>
                  {{ row.count }}
                </span>
              </button>
            </li>
          </ul>
        </nav>
        <div v-if="loading" class="browse-dataset__refreshing" role="status">正在更新…</div>
        <div v-else-if="tree.tree.length === 0" class="browse-dataset__note">
          还没有数据集文件夹，图层都归在「未分类」里。
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.browse-dataset {
  flex: none;
  min-width: 0;
  border-bottom: 1px solid var(--gis-border);
}

.browse-dataset__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px 6px;
  min-width: 0;
}

.browse-dataset__toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: var(--gis-text);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
  border-radius: 5px;
}

.browse-dataset__toggle:hover {
  color: var(--gis-accent);
}

.browse-dataset__toggle:focus-visible,
.browse-dataset__caret:focus-visible,
.browse-dataset__entry:focus-visible,
.browse-dataset__retry:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: -2px;
}

.browse-dataset__title-icon {
  flex: none;
  color: var(--gis-accent);
}

.browse-dataset__chevron {
  flex: none;
  transition: transform 150ms ease;
}

.browse-dataset__chevron.is-expanded {
  transform: rotate(90deg);
}

.browse-dataset__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.browse-dataset__current {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.4;
}

.browse-dataset__body {
  padding: 0 8px 8px;
}

.browse-dataset__scroll {
  max-height: 188px;
  overflow-x: hidden;
  overflow-y: auto;
  padding-right: 2px;
  scrollbar-width: thin;
}

.browse-dataset__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.browse-dataset__row {
  display: flex;
  align-items: center;
  gap: 1px;
  min-width: 0;
  min-height: 28px;
  border-radius: 7px;
  transition: background-color 140ms ease;
}

.browse-dataset__row:hover {
  background: var(--gis-accent-soft);
}

.browse-dataset__row.is-active {
  background: var(--gis-accent-soft);
  box-shadow: inset 2px 0 0 var(--gis-accent);
}

.browse-dataset__caret,
.browse-dataset__caret-spacer {
  flex: none;
  width: 20px;
  height: 24px;
}

.browse-dataset__caret {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-muted);
  cursor: pointer;
}

.browse-dataset__caret:hover {
  color: var(--gis-text);
}

.browse-dataset__entry {
  display: flex;
  flex: 1;
  align-items: center;
  gap: 6px;
  min-width: 0;
  min-height: 28px;
  padding: 3px 6px 3px 2px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
}

.browse-dataset__entry:hover,
.browse-dataset__row.is-active .browse-dataset__entry {
  color: var(--gis-text);
}

.browse-dataset__entry-icon {
  flex: none;
  color: var(--gis-text-muted);
}

.browse-dataset__row.is-active .browse-dataset__entry-icon {
  color: var(--gis-accent);
}

.browse-dataset__entry-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.browse-dataset__entry-count {
  flex: none;
  min-width: 21px;
  padding: 0 5px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-muted);
  font-family: 'JetBrains Mono', 'Cascadia Code', ui-monospace, monospace;
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  line-height: 18px;
  text-align: center;
}

.browse-dataset__row.is-active .browse-dataset__entry-count {
  border-color: var(--gis-border-strong);
  color: var(--gis-accent);
}

.browse-dataset__placeholder,
.browse-dataset__note,
.browse-dataset__refreshing {
  padding: 6px 4px 2px;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.55;
}

.browse-dataset__placeholder {
  padding: 10px 4px;
  text-align: center;
}

.browse-dataset__refreshing {
  padding-top: 5px;
  text-align: right;
}

.browse-dataset__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  padding: 6px 8px;
  border: 1px solid rgba(251, 113, 133, 0.32);
  border-radius: 7px;
  background: rgba(244, 63, 94, 0.08);
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.browse-dataset__retry {
  flex: none;
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: var(--gis-accent);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.browse-dataset__retry:hover {
  text-decoration: underline;
}

@media (max-width: 767px) {
  .browse-dataset__scroll {
    max-height: 96px;
  }
}
</style>
