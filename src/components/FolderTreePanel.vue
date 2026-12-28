<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  NButton,
  NCard,
  NIcon,
  NInput,
  NModal,
  NSpace,
  type InputInst,
} from 'naive-ui'
import {
  AddOutline,
  FileTrayOutline,
  FolderOpenOutline,
  FolderOutline,
  InformationCircleOutline,
  RefreshOutline,
} from '@vicons/ionicons5'
import {
  createFolder,
  deleteFolder,
  updateFolder,
  type UpdateFolderRequest,
} from '@/api/folders'
import FolderMoveModal from '@/components/FolderMoveModal.vue'
import FolderTreeItem from '@/components/FolderTreeItem.vue'
import { ApiError } from '@/types/api'
import type {
  FolderScope,
  GisFolderTreeNodeView,
  GisFolderTreeResponse,
} from '@/types/domain'
import { dialog, message } from '@/utils/discrete'
import {
  FOLDER_SCOPE_LABELS,
  UNCATEGORIZED_FOLDER_ID,
  findFolderPath,
} from '@/utils/folders'

type FolderNodeAction = 'create-child' | 'rename' | 'move' | 'delete'

const props = withDefaults(
  defineProps<{
    scope: FolderScope
    /** null=全部，0=未分类，正整数=具体文件夹。 */
    selectedFolderId: number | null
    tree: GisFolderTreeResponse | null
    loading?: boolean
    error?: string
  }>(),
  { loading: false, error: '' },
)

const emit = defineEmits<{
  (e: 'update:selectedFolderId', value: number | null): void
  (e: 'changed'): void
  (e: 'retry'): void
}>()

const meta = computed(() => FOLDER_SCOPE_LABELS[props.scope])
const collapsedIds = ref<Set<number>>(new Set())

const nameInputRef = ref<InputInst | null>(null)
const nameModalShow = ref(false)
const nameModalMode = ref<'create' | 'rename'>('create')
const nameValue = ref('')
const nameError = ref('')
const nameSaving = ref(false)
const nameParent = ref<GisFolderTreeNodeView | null>(null)
const nameTarget = ref<GisFolderTreeNodeView | null>(null)

const moveModalShow = ref(false)
const moveTarget = ref<GisFolderTreeNodeView | null>(null)
const folderMoving = ref(false)

const nameModalTitle = computed(() => {
  if (nameModalMode.value === 'rename') return '重命名文件夹'
  return nameParent.value ? '新建子文件夹' : '新建文件夹'
})

const nameModalDescription = computed(() => {
  if (nameModalMode.value === 'rename') {
    return `只修改文件夹「${nameTarget.value?.name ?? ''}」的名称，里面的内容不会移动。`
  }
  if (nameParent.value) {
    return `将在「${nameParent.value.name}」里新建子文件夹，最多可嵌套 8 层。`
  }
  return `将在「${meta.value.panelTitle}」的最上层新建一个文件夹。`
})

const moveDescription = computed(() =>
  moveTarget.value
    ? `把文件夹「${moveTarget.value.name}」移到新的位置，里面的内容不会改变。`
    : '',
)

/** 自动展开选中文件夹的所有祖先，保证当前路径在树中可见。 */
function expandAncestors(folderId: number) {
  const path = findFolderPath(props.tree?.tree, folderId)
  if (path.length <= 1) return
  const next = new Set(collapsedIds.value)
  let changed = false
  for (const node of path.slice(0, -1)) {
    if (next.delete(node.id)) changed = true
  }
  if (changed) collapsedIds.value = next
}

function handleSelectFolder(id: number | null) {
  if (props.selectedFolderId === id) return
  if (typeof id === 'number' && id > 0) expandAncestors(id)
  emit('update:selectedFolderId', id)
}

function handleToggleFolder(id: number) {
  const next = new Set(collapsedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsedIds.value = next
}

function clearNameError() {
  if (nameError.value) nameError.value = ''
}

function openCreateRoot() {
  nameModalMode.value = 'create'
  nameParent.value = null
  nameTarget.value = null
  nameValue.value = ''
  nameError.value = ''
  nameModalShow.value = true
  void nextTick(() => nameInputRef.value?.focus())
}

function openCreateChild(parent: GisFolderTreeNodeView) {
  nameModalMode.value = 'create'
  nameParent.value = parent
  nameTarget.value = null
  nameValue.value = ''
  nameError.value = ''
  // 展开父目录，创建完成后能立即看到新子目录
  const next = new Set(collapsedIds.value)
  next.delete(parent.id)
  collapsedIds.value = next
  nameModalShow.value = true
  void nextTick(() => nameInputRef.value?.focus())
}

function openRename(node: GisFolderTreeNodeView) {
  nameModalMode.value = 'rename'
  nameParent.value = null
  nameTarget.value = node
  nameValue.value = node.name
  nameError.value = ''
  nameModalShow.value = true
  void nextTick(() => nameInputRef.value?.focus())
}

function openMove(node: GisFolderTreeNodeView) {
  moveTarget.value = node
  moveModalShow.value = true
}

function validateFolderName(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return '请输入文件夹名称'
  if (trimmed.length > 120) return '文件夹名称最多 120 个字'
  if (/[\\/]/.test(trimmed)) return '文件夹名称不能包含 / 或 \\'
  return ''
}

function handleNameModalShow(value: boolean) {
  if (!value && nameSaving.value) return
  nameModalShow.value = value
}

async function submitFolderName() {
  if (nameSaving.value) return
  nameError.value = validateFolderName(nameValue.value)
  if (nameError.value) return
  const trimmed = nameValue.value.trim()
  nameSaving.value = true
  try {
    if (nameModalMode.value === 'create') {
      const created = await createFolder({
        scope: props.scope,
        parentId: nameParent.value?.id ?? null,
        name: trimmed,
      })
      message.success('文件夹已创建')
      nameModalShow.value = false
      emit('changed')
      if (created?.id) {
        expandAncestors(created.id)
        emit('update:selectedFolderId', created.id)
      }
    } else if (nameTarget.value) {
      const targetId = nameTarget.value.id
      await updateFolder(targetId, { name: trimmed }, props.scope)
      message.success('文件夹已重命名')
      nameModalShow.value = false
      emit('changed')
    }
  } catch (err) {
    // 40901（同级重名）等业务错误直接回显后端 message，便于用户修改名称重试
    nameError.value =
      err instanceof ApiError ? err.message : '保存文件夹失败，请稍后重试'
  } finally {
    nameSaving.value = false
  }
}

async function handleMoveConfirm(targetFolderId: number | null) {
  const node = moveTarget.value
  if (!node || folderMoving.value) return
  folderMoving.value = true
  try {
    const payload: UpdateFolderRequest =
      targetFolderId === null ? { moveToRoot: true } : { parentId: targetFolderId }
    await updateFolder(node.id, payload, props.scope)
    message.success(
      targetFolderId === null ? '文件夹已移回最上层' : '文件夹已移动',
    )
    moveModalShow.value = false
    emit('changed')
  } catch (err) {
    message.error(
      err instanceof ApiError ? err.message : '移动文件夹失败，请稍后重试',
    )
  } finally {
    folderMoving.value = false
  }
}

function handleDeleteNode(node: GisFolderTreeNodeView) {
  dialog.warning({
    title: '确认删除文件夹',
    content: `确定删除文件夹「${node.name}」吗？只有空文件夹才能删除；里面还有子文件夹或${meta.value.itemLabel}时无法删除。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      try {
        await deleteFolder(node.id, { silentError: true }, props.scope)
        message.success('文件夹已删除')
        const next = new Set(collapsedIds.value)
        next.delete(node.id)
        collapsedIds.value = next
        if (props.selectedFolderId === node.id) {
          emit('update:selectedFolderId', null)
        }
        emit('changed')
      } catch (err) {
        if (err instanceof ApiError && err.code === 40901) {
          // 后端 40901：非空目录拦截，原样展示后端提示，不乐观移除节点
          dialog.warning({
            title: '无法删除文件夹',
            content:
              err.message ||
              `文件夹里还有子文件夹或${meta.value.itemLabel}，请先移走后再删除。`,
            positiveText: '知道了',
          })
        } else {
          message.error(
            err instanceof ApiError ? err.message : '删除文件夹失败，请稍后重试',
          )
        }
      }
    },
  })
}

function handleNodeAction(key: FolderNodeAction, node: GisFolderTreeNodeView) {
  if (key === 'create-child') openCreateChild(node)
  else if (key === 'rename') openRename(node)
  else if (key === 'move') openMove(node)
  else if (key === 'delete') handleDeleteNode(node)
}

watch(
  () => [props.selectedFolderId, props.tree] as const,
  ([selection]) => {
    if (selection !== null && selection > 0) expandAncestors(selection)
  },
  { immediate: true },
)

watch(
  () => props.tree,
  (tree) => {
    // 刷新后若当前选中的目录已不存在（例如被其他页面删除），自动回退到「全部」
    if (
      tree &&
      props.selectedFolderId !== null &&
      props.selectedFolderId > 0 &&
      findFolderPath(tree.tree, props.selectedFolderId).length === 0
    ) {
      emit('update:selectedFolderId', null)
    }
  },
)
</script>

<template>
  <NCard
    size="small"
    class="hud-card folder-panel"
    data-folder-panel
    :data-folder-scope="scope"
  >
    <div class="folder-panel__header">
      <div class="min-w-0">
        <div class="folder-panel__title">
          <NIcon size="16"><FolderOpenOutline /></NIcon>
          <span>{{ meta.panelTitle }}</span>
        </div>
        <div class="folder-panel__subtitle">
          共 <span class="tabular-nums">{{ tree?.totalCount ?? 0 }}</span> 项{{ meta.itemLabel }}
        </div>
      </div>
      <NButton
        size="tiny"
        secondary
        type="primary"
        data-folder-create-root
        @click="openCreateRoot"
      >
        <template #icon><NIcon><AddOutline /></NIcon></template>
        新建
      </NButton>
    </div>

    <div v-if="error" class="folder-panel__error" role="alert">
      <span>{{ error }}</span>
      <NButton size="tiny" text type="primary" @click="emit('retry')">重试</NButton>
    </div>

    <template v-else>
      <div class="folder-panel__tree" role="tree" :aria-label="meta.panelTitle">
        <div class="folder-panel__fixed" role="none">
          <button
            type="button"
            class="folder-entry"
            :class="{ 'is-active': selectedFolderId === null }"
            role="treeitem"
            :aria-selected="selectedFolderId === null"
            data-folder-entry="all"
            @click="handleSelectFolder(null)"
          >
            <NIcon size="15" class="folder-entry__icon"><FolderOutline /></NIcon>
            <span class="folder-entry__name">全部</span>
            <span class="folder-entry__count">{{ tree?.totalCount ?? 0 }}</span>
          </button>
          <button
            type="button"
            class="folder-entry"
            :class="{ 'is-active': selectedFolderId === UNCATEGORIZED_FOLDER_ID }"
            role="treeitem"
            :aria-selected="selectedFolderId === UNCATEGORIZED_FOLDER_ID"
            data-folder-entry="uncategorized"
            @click="handleSelectFolder(UNCATEGORIZED_FOLDER_ID)"
          >
            <NIcon size="15" class="folder-entry__icon"><FileTrayOutline /></NIcon>
            <span class="folder-entry__name">未分类</span>
            <span class="folder-entry__count">{{ tree?.uncategorizedCount ?? 0 }}</span>
          </button>
        </div>

        <div class="folder-panel__divider" aria-hidden="true" />

        <div class="folder-panel__scroll">
          <div v-if="loading && !tree" class="folder-panel__placeholder">正在加载文件夹...</div>
          <ul
            v-else-if="tree && tree.tree.length > 0"
            class="folder-tree"
            role="group"
            aria-label="文件夹目录"
          >
            <FolderTreeItem
              v-for="node in tree.tree"
              :key="node.id"
              :node="node"
              :selected-folder-id="selectedFolderId"
              :collapsed-ids="collapsedIds"
              @select="handleSelectFolder"
              @toggle="handleToggleFolder"
              @action="handleNodeAction"
            />
          </ul>
          <div v-else class="folder-panel__placeholder">
            还没有文件夹，点击右上角「新建」创建一个
          </div>
          <div v-if="loading && tree" class="folder-panel__refreshing">
            <NIcon size="12" class="animate-spin"><RefreshOutline /></NIcon>
            正在更新...
          </div>
        </div>
      </div>

      <div class="folder-panel__hint">
        <NIcon size="12"><InformationCircleOutline /></NIcon>
        <span>只有空文件夹才能删除；移动或改名不会改变里面的内容。</span>
      </div>
    </template>

    <NModal
      :show="nameModalShow"
      preset="card"
      :title="nameModalTitle"
      class="w-[440px] max-w-[94vw]"
      :mask-closable="!nameSaving"
      :closable="!nameSaving"
      :close-on-esc="!nameSaving"
      @update:show="handleNameModalShow"
    >
      <div data-folder-name-modal class="space-y-3">
        <p class="m-0 text-xs leading-relaxed text-slate-400">
          {{ nameModalDescription }}
        </p>
        <div>
          <label class="mb-1.5 block text-xs font-medium text-slate-300">
            文件夹名称
          </label>
          <NInput
            ref="nameInputRef"
            v-model:value="nameValue"
            :maxlength="120"
            show-count
            clearable
            placeholder="请输入文件夹名称"
            :disabled="nameSaving"
            :status="nameError ? 'error' : undefined"
            data-folder-name-input
            @input="clearNameError"
            @keyup.enter="submitFolderName"
          />
          <div
            v-if="nameError"
            class="mt-1.5 text-xs text-rose-300"
            role="alert"
            data-folder-name-error
          >
            {{ nameError }}
          </div>
          <div v-else class="mt-1.5 text-[11px] text-slate-500">
            名称最多 120 个字，不能包含 / 或 \
          </div>
        </div>
      </div>
      <template #footer>
        <NSpace justify="end">
          <NButton :disabled="nameSaving" @click="nameModalShow = false">取消</NButton>
          <NButton
            type="primary"
            :loading="nameSaving"
            data-folder-name-submit
            @click="submitFolderName"
          >
            保存
          </NButton>
        </NSpace>
      </template>
    </NModal>

    <FolderMoveModal
      :show="moveModalShow"
      :tree="tree"
      title="移动文件夹"
      :description="moveDescription"
      :initial-folder-id="moveTarget?.parentId ?? null"
      :exclude-folder-id="moveTarget?.id ?? null"
      root-label="根目录"
      :loading="folderMoving"
      disable-same-target
      @update:show="moveModalShow = $event"
      @confirm="handleMoveConfirm"
    />
  </NCard>
</template>

<style scoped>
.folder-panel {
  min-width: 0;
}

.folder-panel__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.folder-panel__title {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--gis-text);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
}

.folder-panel__title .n-icon {
  color: var(--gis-accent);
}

.folder-panel__subtitle {
  margin-top: 3px;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.4;
}

.folder-panel__tree {
  margin-top: 10px;
}

.folder-panel__fixed {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.folder-entry {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-height: 32px;
  padding: 4px 6px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--gis-text-secondary);
  font-size: 12.5px;
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    border-color 140ms ease,
    color 140ms ease;
}

.folder-entry:hover {
  background: rgba(34, 211, 238, 0.07);
  color: var(--gis-text);
}

.folder-entry.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.folder-entry:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: -2px;
}

.folder-entry__icon {
  flex: none;
  color: var(--gis-text-muted);
}

.folder-entry.is-active .folder-entry__icon {
  color: var(--gis-accent);
}

.folder-entry__name {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.folder-entry__count {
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

.folder-entry.is-active .folder-entry__count {
  border-color: var(--gis-border-strong);
  color: var(--gis-accent);
}

.folder-panel__divider {
  height: 1px;
  margin: 8px 2px;
  background: var(--gis-border);
}

.folder-panel__scroll {
  max-height: 430px;
  overflow-x: hidden;
  overflow-y: auto;
  padding-right: 2px;
  scrollbar-width: thin;
}

.folder-tree {
  margin: 0;
  padding: 0;
  list-style: none;
}

.folder-panel__placeholder {
  padding: 14px 8px;
  color: var(--gis-text-muted);
  font-size: 11.5px;
  line-height: 1.6;
  text-align: center;
}

.folder-panel__refreshing {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 6px 0 2px;
  color: var(--gis-text-muted);
  font-size: 10.5px;
}

.folder-panel__hint {
  display: flex;
  align-items: flex-start;
  gap: 5px;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed var(--gis-border);
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.55;
}

.folder-panel__hint .n-icon {
  flex: none;
  margin-top: 1px;
}

.folder-panel__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 12px;
  padding: 10px;
  border: 1px solid var(--gis-health-bad-border);
  border-radius: 8px;
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
  font-size: 11.5px;
  line-height: 1.55;
}

@media (prefers-reduced-motion: reduce) {
  .folder-entry {
    transition: none;
  }
}
</style>
