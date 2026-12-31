<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { NAlert, NButton, NCheckbox, NIcon, NInput, NModal, NSpin, NTag } from 'naive-ui'
import {
  ArrowBackOutline,
  CloseOutline,
  CreateOutline,
  DocumentOutline,
  FolderOpenOutline,
  FolderOutline,
  RefreshOutline,
} from '@vicons/ionicons5'
import { browseToolboxFiles, createToolboxFolder } from '@/api/toolbox'
import EmptyState from '@/components/EmptyState.vue'
import { ApiError } from '@/types/api'
import type { ToolboxBrowse, ToolboxFileEntry } from '@/types/toolbox'
import { message } from '@/utils/discrete'
import { formatBytes, formatDateTime } from '@/utils/format'

const props = withDefaults(
  defineProps<{
    show: boolean
    title?: string
    selectMode?: 'file' | 'folder' | 'any'
    multiple?: boolean
    acceptedExtensions?: string[]
    initialPath?: string
  }>(),
  {
    title: '选择数据目录中的文件或文件夹',
    selectMode: 'any',
    multiple: false,
    acceptedExtensions: () => [],
    initialPath: '',
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'confirm', entries: ToolboxFileEntry[]): void
}>()

const showModel = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

/* --------------------------------- 浏览状态 --------------------------------- */

const browse = ref<ToolboxBrowse | null>(null)
const currentPath = ref('')
const loading = ref(false)
const error = ref('')
const selected = reactive(new Map<string, ToolboxFileEntry>())
let loadSeq = 0

const allowedExtensions = computed(() =>
  props.acceptedExtensions
    .map((ext) => String(ext).trim().toLowerCase().replace(/^\./, ''))
    .filter(Boolean),
)
const canSelectFile = computed(() => props.selectMode !== 'folder')
const canSelectFolder = computed(() => props.selectMode !== 'file')
const onlyDirs = computed(() => props.selectMode === 'folder')

const entries = computed(() => browse.value?.entries ?? [])
const dataDir = computed(() => browse.value?.dataDir ?? '')

const crumbs = computed(() => {
  const parts = currentPath.value.split('/').filter(Boolean)
  const list: { name: string; path: string }[] = [{ name: '数据目录', path: '' }]
  let acc = ''
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part
    list.push({ name: part, path: acc })
  }
  return list
})

const upPath = computed(() => {
  const parts = currentPath.value.split('/').filter(Boolean)
  parts.pop()
  return parts.join('/')
})
const upDisabled = computed(() => loading.value || currentPath.value === '')

const currentFolderEntry = computed<ToolboxFileEntry | null>(() => {
  if (!currentPath.value) return null
  const parts = currentPath.value.split('/').filter(Boolean)
  return {
    name: parts[parts.length - 1] ?? currentPath.value,
    relativePath: currentPath.value,
    directory: true,
    sizeBytes: 0,
    lastModified: null,
    extension: '',
  }
})

const currentFolderSelected = computed(
  () => currentPath.value !== '' && selected.has(currentPath.value),
)
const selectedEntries = computed(() => Array.from(selected.values()))

/* --------------------------------- 文件判断 --------------------------------- */

function normalizePath(raw: string | undefined): string {
  return String(raw ?? '')
    .trim()
    .replace(/\\/g, '/')
    .replace(/^\/+|\/+$/g, '')
}

function isFileAllowed(entry: ToolboxFileEntry): boolean {
  if (allowedExtensions.value.length === 0) return true
  return allowedExtensions.value.includes(String(entry.extension || '').toLowerCase())
}

/** 行是否不可选（文件夹始终可以进入，因此永远不为禁用态）。 */
function isRowDisabled(entry: ToolboxFileEntry): boolean {
  if (entry.directory) return false
  return !canSelectFile.value || !isFileAllowed(entry)
}

/** 多选复选框是否禁用；文件夹仅在允许选文件夹时可勾选。 */
function isSelectionDisabled(entry: ToolboxFileEntry): boolean {
  if (entry.directory) return !canSelectFolder.value
  return !canSelectFile.value || !isFileAllowed(entry)
}

/* --------------------------------- 浏览与选择 -------------------------------- */

async function load(path: string): Promise<void> {
  const seq = ++loadSeq
  const target = normalizePath(path)
  currentPath.value = target
  loading.value = true
  error.value = ''
  mkdirOpen.value = false
  mkdirError.value = ''
  try {
    const res = await browseToolboxFiles(
      { path: target, onlyDirs: onlyDirs.value },
      { silentError: true },
    )
    if (seq !== loadSeq) return
    browse.value = res
    currentPath.value = res.currentPath ?? target
  } catch (caught) {
    if (seq !== loadSeq) return
    browse.value = null
    error.value =
      caught instanceof ApiError && caught.message
        ? caught.message
        : '这个文件夹没有打开成功，请稍后重试。'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function resetAndLoad(): void {
  selected.clear()
  browse.value = null
  error.value = ''
  loading.value = false
  mkdirOpen.value = false
  mkdirName.value = ''
  mkdirError.value = ''
  creatingDir.value = false
  void load(props.initialPath)
}

watch(
  () => props.show,
  (visible) => {
    if (visible) resetAndLoad()
  },
)

function navigateTo(path: string): void {
  void load(path)
}

function refresh(): void {
  if (loading.value) return
  void load(currentPath.value)
}

function toggleCheckbox(entry: ToolboxFileEntry, checked: boolean): void {
  if (isSelectionDisabled(entry)) return
  if (checked) {
    if (!props.multiple) selected.clear()
    selected.set(entry.relativePath, { ...entry })
  } else {
    selected.delete(entry.relativePath)
  }
}

function toggleSelection(entry: ToolboxFileEntry): void {
  if (isSelectionDisabled(entry)) return
  if (selected.has(entry.relativePath)) {
    selected.delete(entry.relativePath)
    return
  }
  if (!props.multiple) selected.clear()
  selected.set(entry.relativePath, { ...entry })
}

function handleRowClick(entry: ToolboxFileEntry): void {
  if (loading.value) return
  if (entry.directory) {
    navigateTo(entry.relativePath)
    return
  }
  if (!canSelectFile.value || !isFileAllowed(entry)) return
  toggleSelection(entry)
}

function selectCurrentFolder(): void {
  const entry = currentFolderEntry.value
  if (!entry) return
  if (props.multiple) {
    if (selected.has(entry.relativePath)) selected.delete(entry.relativePath)
    else selected.set(entry.relativePath, entry)
  } else {
    selected.clear()
    selected.set(entry.relativePath, entry)
  }
}

function removeSelected(path: string): void {
  selected.delete(path)
}

function clearSelected(): void {
  selected.clear()
}

function confirmSelection(): void {
  if (selected.size === 0 || loading.value || creatingDir.value) return
  emit('confirm', Array.from(selected.values()))
  emit('update:show', false)
}

function cancel(): void {
  if (creatingDir.value) return
  emit('update:show', false)
}

/* --------------------------------- 新建文件夹 -------------------------------- */

const mkdirOpen = ref(false)
const mkdirName = ref('')
const mkdirError = ref('')
const creatingDir = ref(false)

function openMkdir(): void {
  mkdirOpen.value = true
  mkdirName.value = ''
  mkdirError.value = ''
}

function cancelMkdir(): void {
  if (creatingDir.value) return
  mkdirOpen.value = false
  mkdirName.value = ''
  mkdirError.value = ''
}

function onMkdirNameInput(value: string): void {
  mkdirName.value = value
  mkdirError.value = ''
}

function validateFolderName(raw: string): string | null {
  const name = raw.trim()
  if (!name) return '请填写文件夹名称'
  if (name === '.' || name === '..') return '文件夹名称不能是 . 或 ..'
  if (/[\\/:*?"<>|\u0000-\u001f]/.test(name)) {
    return '文件夹名称不能包含 \\ / : * ? " < > | 等特殊字符'
  }
  const full = currentPath.value ? `${currentPath.value}/${name}` : name
  if (full.length > 400) return '文件夹路径太长了，请换一个短一些的名字'
  return null
}

async function handleMkdir(): Promise<void> {
  if (creatingDir.value) return
  const validation = validateFolderName(mkdirName.value)
  mkdirError.value = validation ?? ''
  if (validation) return
  const name = mkdirName.value.trim()
  const full = currentPath.value ? `${currentPath.value}/${name}` : name
  const parent = currentPath.value
  creatingDir.value = true
  try {
    await createToolboxFolder(full, { silentError: true })
    message.success(`文件夹「${name}」已创建`)
    mkdirOpen.value = false
    mkdirName.value = ''
    mkdirError.value = ''
    await load(parent)
  } catch (caught) {
    mkdirError.value =
      caught instanceof ApiError && caught.message
        ? caught.message
        : '新建文件夹失败，请换个名字或检查磁盘权限后重试。'
  } finally {
    creatingDir.value = false
  }
}
</script>

<template>
  <NModal
    v-model:show="showModel"
    preset="card"
    :title="title"
    :style="{ width: 'min(720px, calc(100vw - 24px))' }"
    content-style="max-height: calc(100vh - 150px); overflow-y: auto;"
    :bordered="false"
    :mask-closable="!creatingDir"
    :closable="!creatingDir"
    :close-on-esc="!creatingDir"
  >
    <div class="tfp-root" data-testid="toolbox-file-picker">
      <!-- 数据目录 + 工具栏 -->
      <div class="tfp-topline">
        <div class="tfp-dirline">
          <NIcon size="14"><FolderOpenOutline /></NIcon>
          <span class="tfp-dir-label">数据目录</span>
          <span class="tfp-dir-path font-mono-code" :title="dataDir">
            {{ dataDir || '读取中…' }}
          </span>
        </div>
        <div class="tfp-toolbar">
          <NButton
            size="small"
            secondary
            :disabled="upDisabled"
            data-testid="toolbox-file-up"
            @click="navigateTo(upPath)"
          >
            <template #icon><NIcon><ArrowBackOutline /></NIcon></template>
            上一级
          </NButton>
          <NButton
            size="small"
            secondary
            :loading="loading"
            data-testid="toolbox-file-refresh"
            @click="refresh"
          >
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
          <NButton
            size="small"
            secondary
            type="primary"
            :disabled="loading || creatingDir"
            data-testid="toolbox-file-mkdir"
            @click="openMkdir"
          >
            <template #icon><NIcon><CreateOutline /></NIcon></template>
            新建文件夹
          </NButton>
        </div>
      </div>

      <!-- 面包屑 -->
      <nav
        class="tfp-crumbs"
        aria-label="当前文件夹路径"
        data-testid="toolbox-file-crumb"
        :data-path="currentPath"
      >
        <template v-for="(crumb, index) in crumbs" :key="crumb.path">
          <span v-if="index > 0" class="tfp-crumb-sep" aria-hidden="true">/</span>
          <button
            type="button"
            class="tfp-crumb"
            :class="{ 'is-current': index === crumbs.length - 1 }"
            :disabled="loading"
            :aria-current="index === crumbs.length - 1 ? 'location' : undefined"
            :title="crumb.path || '数据目录'"
            @click="navigateTo(crumb.path)"
          >
            {{ crumb.name }}
          </button>
        </template>
      </nav>

      <!-- 新建文件夹（内联表单） -->
      <div v-if="mkdirOpen" class="tfp-mkdir" data-testid="toolbox-file-mkdir-form">
        <div class="tfp-mkdir-line">
          <NInput
            :value="mkdirName"
            size="small"
            placeholder="新文件夹名称，例如 园区白模"
            :maxlength="120"
            :disabled="creatingDir"
            data-testid="toolbox-file-mkdir-input"
            aria-label="新文件夹名称"
            @update:value="onMkdirNameInput"
            @keyup.enter="handleMkdir"
          />
          <NButton
            size="small"
            type="primary"
            :loading="creatingDir"
            data-testid="toolbox-file-mkdir-confirm"
            @click="handleMkdir"
          >
            创建
          </NButton>
          <NButton
            size="small"
            secondary
            :disabled="creatingDir"
            data-testid="toolbox-file-mkdir-cancel"
            @click="cancelMkdir"
          >
            取消
          </NButton>
        </div>
        <div class="tfp-hint">
          会在当前文件夹里创建：
          <span class="font-mono-code tfp-path"
            >{{ currentPath ? `${currentPath}/` : '' }}{{ mkdirName.trim() || '新文件夹' }}</span
          >
        </div>
        <div
          v-if="mkdirError"
          class="tfp-error"
          role="alert"
          data-testid="toolbox-file-mkdir-error"
        >
          {{ mkdirError }}
        </div>
      </div>

      <!-- 文件列表 -->
      <div class="tfp-body">
        <div v-if="error" data-testid="toolbox-file-error">
          <NAlert type="error" :bordered="false" :show-icon="true">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs">{{ error }}</span>
              <NButton
                size="tiny"
                secondary
                data-testid="toolbox-file-error-retry"
                @click="load(currentPath)"
              >
                重试
              </NButton>
            </div>
          </NAlert>
        </div>

        <div v-else-if="loading" class="tfp-loading" role="status">
          <NSpin size="small" />
          <span>正在打开文件夹…</span>
        </div>

        <template v-else>
          <NAlert
            v-if="browse?.truncated"
            type="warning"
            :bordered="false"
            :show-icon="true"
            class="mb-2"
            data-testid="toolbox-file-truncated"
          >
            <span class="text-xs">
              这个文件夹里的内容比较多，只显示了前面一部分；可以新建子文件夹分类存放，或换一个文件夹。
            </span>
          </NAlert>

          <div v-if="entries.length === 0" class="tfp-empty">
            <EmptyState
              :text="onlyDirs ? '这里还没有子文件夹' : '这个文件夹还是空的'"
              :hint="
                onlyDirs
                  ? '可以回到上一级选择其他文件夹，或直接选当前文件夹'
                  : '如果还没放输入文件，可以先把文件复制到这里，再点「刷新」'
              "
            />
          </div>

          <div v-else class="tfp-list" role="list">
            <div
              v-for="entry in entries"
              :key="entry.relativePath"
              class="tfp-row"
              :class="{
                'is-selected': selected.has(entry.relativePath),
                'is-disabled': isRowDisabled(entry),
                'is-dir': entry.directory,
              }"
              role="listitem"
              data-testid="toolbox-file-entry"
              :data-path="entry.relativePath"
              :data-dir="entry.directory ? 'true' : 'false'"
              :data-selected="selected.has(entry.relativePath) ? 'true' : 'false'"
              :data-disabled="isRowDisabled(entry) ? 'true' : 'false'"
              :tabindex="loading ? -1 : 0"
              :aria-label="
                entry.directory
                  ? `打开文件夹 ${entry.name}`
                  : isRowDisabled(entry)
                    ? `文件 ${entry.name}，当前工具不支持`
                    : `${selected.has(entry.relativePath) ? '取消选择' : '选择'}文件 ${entry.name}`
              "
              @click="handleRowClick(entry)"
              @keydown.enter.prevent="handleRowClick(entry)"
              @keydown.space.prevent="handleRowClick(entry)"
            >
              <span v-if="multiple" class="tfp-check" @click.stop>
                <NCheckbox
                  :checked="selected.has(entry.relativePath)"
                  :disabled="isSelectionDisabled(entry)"
                  :aria-label="`勾选 ${entry.name}`"
                  @update:checked="(checked) => toggleCheckbox(entry, checked)"
                />
              </span>

              <span class="tfp-entry-icon" :class="{ 'is-dir': entry.directory }">
                <NIcon size="18">
                  <component :is="entry.directory ? FolderOutline : DocumentOutline" />
                </NIcon>
              </span>

              <span class="tfp-entry-main">
                <span class="tfp-entry-name" :title="entry.name">{{ entry.name }}</span>
                <span class="tfp-entry-meta">
                  <template v-if="entry.directory">文件夹</template>
                  <template v-else>
                    <span v-if="entry.extension" class="font-mono-code">
                      .{{ entry.extension }}
                    </span>
                    <span>{{ formatBytes(entry.sizeBytes) }}</span>
                    <span v-if="entry.lastModified">{{ formatDateTime(entry.lastModified) }}</span>
                  </template>
                </span>
              </span>

              <span class="tfp-entry-side">
                <NTag
                  v-if="!entry.directory && isRowDisabled(entry)"
                  size="tiny"
                  :bordered="false"
                  type="warning"
                  round
                >
                  {{
                    canSelectFile
                      ? '格式不支持'
                      : selectMode === 'folder'
                        ? '只选文件夹'
                        : '格式不支持'
                  }}
                </NTag>
                <NTag
                  v-if="selected.has(entry.relativePath)"
                  size="tiny"
                  :bordered="false"
                  type="success"
                  round
                >
                  已选
                </NTag>
                <span v-if="entry.directory" class="tfp-enter-hint" aria-hidden="true">进入 ›</span>
              </span>
            </div>
          </div>
        </template>
      </div>

      <!-- 底部：已选摘要与操作 -->
      <div class="tfp-footer">
        <div class="tfp-footer-main">
          <div v-if="selectedEntries.length === 0" class="tfp-hint">
            {{
              multiple
                ? '勾选一个或多个文件/文件夹；点文件夹名称可以进入继续挑选。'
                : canSelectFolder
                  ? '点文件即可选中；进入文件夹后可以点「选择当前文件夹」。'
                  : '点文件即可选中。'
            }}
          </div>
          <div v-else class="tfp-chosen" data-testid="toolbox-selected-summary">
            <div class="tfp-chosen-head">
              <span class="tfp-chosen-count">已选 {{ selectedEntries.length }} 项</span>
              <span class="tfp-hint">确认后会把这些作为工具的输入。</span>
            </div>
            <div class="tfp-chosen-chips">
              <span
                v-for="item in selectedEntries"
                :key="item.relativePath"
                class="tfp-chosen-chip"
                :title="item.relativePath"
              >
                <NIcon size="13">
                  <component :is="item.directory ? FolderOutline : DocumentOutline" />
                </NIcon>
                <span class="font-mono-code tfp-chosen-path">{{ item.relativePath }}</span>
                <button
                  type="button"
                  class="tfp-chip-remove"
                  :aria-label="`移除 ${item.name}`"
                  title="移除"
                  @click="removeSelected(item.relativePath)"
                >
                  <NIcon size="12"><CloseOutline /></NIcon>
                </button>
              </span>
            </div>
          </div>
        </div>

        <div class="tfp-footer-actions">
          <NButton
            v-if="canSelectFolder && currentPath !== ''"
            size="small"
            secondary
            :type="currentFolderSelected ? 'primary' : 'default'"
            :disabled="loading"
            data-testid="toolbox-file-select-current"
            @click="selectCurrentFolder"
          >
            {{
              multiple
                ? currentFolderSelected
                  ? '取消选择当前文件夹'
                  : '选择当前文件夹'
                : currentFolderSelected
                  ? '已选当前文件夹'
                  : '选择当前文件夹'
            }}
          </NButton>
          <NButton
            v-if="selectedEntries.length > 0"
            size="small"
            quaternary
            data-testid="toolbox-file-clear"
            @click="clearSelected"
          >
            清空已选
          </NButton>
          <NButton size="small" secondary :disabled="creatingDir" @click="cancel">取消</NButton>
          <NButton
            size="small"
            type="primary"
            :disabled="selectedEntries.length === 0 || loading || creatingDir"
            data-testid="toolbox-file-confirm"
            @click="confirmSelection"
          >
            {{
              multiple && selectedEntries.length > 0
                ? `确定选择（${selectedEntries.length}）`
                : '确定选择'
            }}
          </NButton>
        </div>
      </div>
    </div>
  </NModal>
</template>

<style>
/* 文件选择器样式：前缀 tfp-，全部使用 --gis-* 主题 token，深浅主题自动适配。 */
.tfp-root {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.tfp-topline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tfp-dirline {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1 1 220px;
  color: var(--gis-text-secondary);
  font-size: 11px;
}

.tfp-dir-label {
  flex: none;
  font-size: 11px;
  color: var(--gis-text-secondary);
}

.tfp-dir-path {
  min-width: 0;
  color: var(--gis-text);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tfp-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.tfp-crumbs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 4px;
  padding: 6px 9px;
  border-radius: 9px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 36%, transparent);
  min-width: 0;
}

.tfp-crumb {
  max-width: 100%;
  padding: 2px 5px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--gis-text-secondary);
  font-family: inherit;
  font-size: 11.5px;
  line-height: 1.5;
  cursor: pointer;
  overflow-wrap: anywhere;
  text-align: left;
  transition: background-color 140ms ease, color 140ms ease;
}

.tfp-crumb:hover:not(:disabled) {
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.tfp-crumb:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.tfp-crumb.is-current {
  color: var(--gis-text);
  font-weight: 600;
}

.tfp-crumb:disabled {
  cursor: default;
  opacity: 0.7;
}

.tfp-crumb-sep {
  color: var(--gis-text-muted);
  font-size: 11px;
  user-select: none;
}

.tfp-mkdir {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px dashed var(--gis-border-strong);
  background: var(--gis-accent-soft);
}

.tfp-mkdir-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.tfp-mkdir-line .n-input {
  flex: 1 1 180px;
  min-width: 0;
}

.tfp-body {
  min-height: 180px;
  min-width: 0;
}

.tfp-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 48px 12px;
  font-size: 12px;
  color: var(--gis-text-secondary);
}

.tfp-empty {
  padding: 10px 0;
}

.tfp-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: min(42vh, 360px);
  overflow-y: auto;
  padding-right: 2px;
}

.tfp-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  border: 1px solid transparent;
  background: transparent;
  cursor: pointer;
  min-width: 0;
  transition: background-color 140ms ease, border-color 140ms ease;
}

.tfp-row:hover {
  background: var(--gis-accent-soft);
}

.tfp-row:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: -2px;
}

.tfp-row.is-selected {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
}

.tfp-row.is-disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.tfp-row.is-disabled:hover {
  background: transparent;
}

.tfp-check {
  flex: none;
  display: inline-flex;
  align-items: center;
}

.tfp-entry-icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  color: var(--gis-text-secondary);
  background: color-mix(in srgb, var(--gis-bg) 40%, transparent);
  border: 1px solid var(--gis-border);
}

.tfp-entry-icon.is-dir {
  color: var(--gis-accent);
  background: var(--gis-accent-soft);
  border-color: var(--gis-border-strong);
}

.tfp-entry-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.tfp-entry-name {
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.tfp-entry-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 8px;
  font-size: 10.5px;
  line-height: 1.5;
  color: var(--gis-text-muted);
}

.tfp-entry-side {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.tfp-enter-hint {
  font-size: 10.5px;
  color: var(--gis-text-muted);
  white-space: nowrap;
}

.tfp-footer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--gis-border);
  min-width: 0;
}

.tfp-footer-main {
  min-width: 0;
}

.tfp-hint {
  font-size: 11px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.tfp-error {
  font-size: 11px;
  line-height: 1.6;
  color: #f87171;
  overflow-wrap: anywhere;
}

html.light .tfp-error {
  color: #dc2626;
}

.tfp-path {
  color: var(--gis-accent);
  overflow-wrap: anywhere;
}

.tfp-chosen {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.tfp-chosen-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}

.tfp-chosen-count {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--gis-text);
}

.tfp-chosen-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  max-height: 96px;
  overflow-y: auto;
  padding-right: 2px;
}

.tfp-chosen-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 3px 4px 3px 7px;
  border-radius: 7px;
  border: 1px solid var(--gis-border);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
  font-size: 11px;
  line-height: 1.5;
}

.tfp-chosen-path {
  min-width: 0;
  overflow-wrap: anywhere;
}

.tfp-chip-remove {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-secondary);
  cursor: pointer;
}

.tfp-chip-remove:hover {
  background: color-mix(in srgb, var(--gis-bg) 40%, transparent);
  color: var(--gis-text);
}

.tfp-chip-remove:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.tfp-footer-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

@media (max-width: 520px) {
  .tfp-toolbar {
    width: 100%;
  }

  .tfp-row {
    padding: 8px;
  }

  .tfp-footer-actions {
    justify-content: stretch;
  }

  .tfp-footer-actions .n-button {
    flex: 1 1 auto;
  }
}
</style>
