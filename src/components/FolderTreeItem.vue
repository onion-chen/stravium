<script setup lang="ts">
import { computed } from 'vue'
import {
  NButton,
  NDropdown,
  NIcon,
  type DropdownOption,
} from 'naive-ui'
import {
  ChevronForwardOutline,
  EllipsisHorizontalOutline,
  FolderOpenOutline,
  FolderOutline,
} from '@vicons/ionicons5'
import type { GisFolderTreeNodeView } from '@/types/domain'

defineOptions({ name: 'FolderTreeItem' })

const props = withDefaults(
  defineProps<{
    node: GisFolderTreeNodeView
    depth?: number
    selectedFolderId: number | null
    collapsedIds: Set<number>
  }>(),
  { depth: 1 },
)

const emit = defineEmits<{
  (e: 'select', id: number): void
  (e: 'toggle', id: number): void
  (
    e: 'action',
    key: 'create-child' | 'rename' | 'move' | 'delete',
    node: GisFolderTreeNodeView,
  ): void
}>()

const hasChildren = computed(() => (props.node.children?.length ?? 0) > 0)
const expanded = computed(() => !props.collapsedIds.has(props.node.id))
const isActive = computed(() => props.selectedFolderId === props.node.id)
const rowIndent = computed(() => `${6 + Math.min(Math.max(props.depth - 1, 0), 7) * 13}px`)

const menuOptions: DropdownOption[] = [
  { label: '新建子文件夹', key: 'create-child' },
  { label: '重命名', key: 'rename' },
  { label: '移动到…', key: 'move' },
  { type: 'divider', key: 'divider-1' },
  { label: '删除', key: 'delete' },
]

function handleActionSelect(key: string) {
  if (
    key === 'create-child' ||
    key === 'rename' ||
    key === 'move' ||
    key === 'delete'
  ) {
    emit('action', key, props.node)
  }
}
</script>

<template>
  <li
    class="folder-tree-node"
    role="none"
    :data-folder-node="node.id"
    :data-folder-depth="depth"
  >
    <div
      class="folder-tree-row"
      :class="{ 'is-active': isActive }"
      :style="{ paddingLeft: rowIndent }"
      role="treeitem"
      :aria-selected="isActive"
      :aria-expanded="hasChildren ? expanded : undefined"
      :aria-label="`${node.name}，含子文件夹共 ${node.totalItemCount} 项`"
      tabindex="0"
      @click="emit('select', node.id)"
      @keydown.enter.stop.prevent="emit('select', node.id)"
      @keydown.space.stop.prevent="emit('select', node.id)"
    >
      <button
        v-if="hasChildren"
        type="button"
        class="folder-tree-toggle"
        :aria-label="expanded ? `收起 ${node.name}` : `展开 ${node.name}`"
        :aria-expanded="expanded"
        @click.stop="emit('toggle', node.id)"
        @keydown.stop
      >
        <NIcon size="12" class="folder-tree-chevron" :class="{ 'is-expanded': expanded }">
          <ChevronForwardOutline />
        </NIcon>
      </button>
      <span v-else class="folder-tree-toggle-spacer" aria-hidden="true" />

      <NIcon size="15" class="folder-tree-icon">
        <FolderOpenOutline v-if="hasChildren && expanded" />
        <FolderOutline v-else />
      </NIcon>
      <span class="folder-tree-name" :title="node.name">{{ node.name }}</span>

      <span
        class="folder-tree-count"
        :title="`当前文件夹 ${node.itemCount} 项 · 含子文件夹共 ${node.totalItemCount} 项`"
        data-folder-count
      >
        {{ node.totalItemCount }}
      </span>

      <NDropdown
        trigger="click"
        placement="bottom-end"
        :options="menuOptions"
        @select="handleActionSelect"
      >
        <NButton
          quaternary
          circle
          size="tiny"
          class="folder-tree-actions"
          :title="`文件夹「${node.name}」操作`"
          :aria-label="`文件夹「${node.name}」操作`"
          @click.stop
          @keydown.stop
        >
          <template #icon>
            <NIcon size="15"><EllipsisHorizontalOutline /></NIcon>
          </template>
        </NButton>
      </NDropdown>
    </div>

    <Transition name="gis-disclosure">
      <ul
        v-if="hasChildren && expanded"
        class="folder-tree-children"
        role="group"
      >
        <FolderTreeItem
          v-for="child in node.children"
          :key="child.id"
          :node="child"
          :depth="depth + 1"
          :selected-folder-id="selectedFolderId"
          :collapsed-ids="collapsedIds"
          @select="emit('select', $event)"
          @toggle="emit('toggle', $event)"
          @action="(key, target) => emit('action', key, target)"
        />
      </ul>
    </Transition>
  </li>
</template>

<style scoped>
.folder-tree-node {
  list-style: none;
}

.folder-tree-children {
  margin: 0;
  padding: 0;
  list-style: none;
}

.folder-tree-row {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 32px;
  padding-top: 4px;
  padding-bottom: 4px;
  padding-right: 4px;
  border: 1px solid transparent;
  border-radius: 7px;
  color: var(--gis-text-secondary);
  font-size: 12.5px;
  line-height: 1.4;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    border-color 140ms ease,
    color 140ms ease;
}

.folder-tree-row:hover {
  background: rgba(34, 211, 238, 0.07);
  color: var(--gis-text);
}

.folder-tree-row.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.folder-tree-row:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: -2px;
}

.folder-tree-toggle,
.folder-tree-toggle-spacer {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 20px;
}

.folder-tree-toggle {
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-muted);
  cursor: pointer;
}

.folder-tree-toggle:hover {
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.folder-tree-toggle:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.folder-tree-icon {
  flex: none;
  color: var(--gis-text-muted);
}

.folder-tree-row.is-active .folder-tree-icon {
  color: var(--gis-accent);
}

.folder-tree-name {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.folder-tree-count {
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

.folder-tree-row.is-active .folder-tree-count {
  border-color: var(--gis-border-strong);
  color: var(--gis-accent);
}

.folder-tree-actions {
  flex: none;
  color: var(--gis-text-muted);
  opacity: 0.55;
  transition: opacity 140ms ease;
}

.folder-tree-row:hover .folder-tree-actions,
.folder-tree-row:focus-within .folder-tree-actions,
.folder-tree-row.is-active .folder-tree-actions {
  opacity: 1;
}

.folder-tree-chevron {
  transition: transform 180ms var(--gis-ease-out);
}

.folder-tree-chevron.is-expanded {
  transform: rotate(90deg);
}

@media (prefers-reduced-motion: reduce) {
  .folder-tree-row,
  .folder-tree-actions,
  .folder-tree-chevron {
    transition: none;
  }
}
</style>
