<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NButton, NIcon, NInput, NModal, NSpin, NSwitch, NTag } from 'naive-ui'
import { FolderOpenOutline } from '@vicons/ionicons5'
import { getToolboxSettings, updateToolboxSettings } from '@/api/toolbox'
import { ApiError } from '@/types/api'
import type { ToolboxSetting } from '@/types/toolbox'
import { message } from '@/utils/discrete'
import { formatBytes, formatDateTime } from '@/utils/format'

const props = defineProps<{ show: boolean }>()

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'saved', setting: ToolboxSetting): void
}>()

const STANDARD_DIR_LABELS: Record<string, string> = {
  inputs: '输入文件',
  tiles3d: '三维切片成果',
  postprocess: '后处理成果',
  imagery: '影像成果',
  terrain: '地形成果',
  vector: '矢量成果',
  tmp: '临时文件',
}

const showModel = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

const loading = ref(false)
const loadError = ref('')
const saving = ref(false)
const saveError = ref('')
const dirError = ref('')
const current = ref<ToolboxSetting | null>(null)
const form = ref<{ dataDir: string; autoCreateSubdirs: boolean } | null>(null)
let loadSeq = 0

const allowedRoots = computed(() => current.value?.allowedRoots ?? [])

const standardDirItems = computed(() => {
  const map = current.value?.standardDirs ?? {}
  return Object.entries(map).map(([key, rel]) => ({
    key,
    rel,
    label: STANDARD_DIR_LABELS[key] ?? rel,
  }))
})

const stateText = computed(() => {
  const setting = current.value
  if (!setting) return ''
  if (setting.exists && setting.writable) return '当前可正常读写'
  if (!setting.exists) return '当前目录不存在'
  return '当前目录不可写'
})

const stateType = computed<'success' | 'warning' | 'error'>(() => {
  const setting = current.value
  if (!setting) return 'warning'
  if (setting.exists && setting.writable) return 'success'
  return setting.exists ? 'warning' : 'error'
})

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.message) return error.message
  if (error instanceof Error && error.message) return error.message
  return fallback
}

async function load(): Promise<void> {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  saveError.value = ''
  dirError.value = ''
  try {
    const setting = await getToolboxSettings({ silentError: true })
    if (seq !== loadSeq) return
    current.value = setting
    form.value = {
      dataDir: setting.dataDir ?? '',
      autoCreateSubdirs: Boolean(setting.autoCreateSubdirs),
    }
  } catch (error) {
    if (seq !== loadSeq) return
    current.value = null
    form.value = null
    loadError.value = errorText(error, '数据目录配置没有读取出来，请检查网络后重试。')
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(
  () => props.show,
  (visible) => {
    if (visible) void load()
  },
)

function onDirInput(value: string): void {
  if (!form.value) return
  form.value.dataDir = value
  dirError.value = ''
  saveError.value = ''
}

function onAutoCreateChange(value: boolean): void {
  if (!form.value) return
  form.value.autoCreateSubdirs = value
  saveError.value = ''
}

function validateDir(value: string): string | null {
  const raw = value.trim()
  if (!raw) return '请填写数据目录路径'
  if (raw.length > 500) return '数据目录路径不能超过 500 个字'
  if (raw.includes('\0')) return '数据目录路径包含不支持的字符'
  if (raw.replace(/\\/g, '/').split('/').includes('..')) return '数据目录路径不能包含 ..'
  if (/^[A-Za-z]:[\\/]?$/.test(raw) || raw === '/' || raw === '\\') {
    return '不能把磁盘根目录直接设为数据目录，请指定一个具体文件夹'
  }
  return null
}

async function handleSave(): Promise<void> {
  if (!form.value || saving.value) return
  saveError.value = ''
  const validation = validateDir(form.value.dataDir)
  dirError.value = validation ?? ''
  if (validation) return
  saving.value = true
  try {
    const next = await updateToolboxSettings(
      {
        dataDir: form.value.dataDir.trim(),
        autoCreateSubdirs: form.value.autoCreateSubdirs,
      },
      { silentError: true },
    )
    current.value = next
    form.value = {
      dataDir: next.dataDir ?? '',
      autoCreateSubdirs: Boolean(next.autoCreateSubdirs),
    }
    message.success('数据目录已保存')
    emit('saved', next)
    emit('update:show', false)
  } catch (error) {
    saveError.value = errorText(error, '保存失败，请检查路径和访问权限后重试。')
  } finally {
    saving.value = false
  }
}

function close(): void {
  if (saving.value) return
  emit('update:show', false)
}
</script>

<template>
  <NModal
    v-model:show="showModel"
    preset="card"
    title="数据目录设置"
    :style="{ width: 'min(620px, calc(100vw - 24px))' }"
    content-style="max-height: calc(100vh - 170px); overflow-y: auto;"
    :bordered="false"
    :mask-closable="!saving"
    :closable="!saving"
    :close-on-esc="!saving"
  >
    <div class="tbs-root" data-testid="toolbox-settings-dialog">
      <!-- 加载中 -->
      <div v-if="loading" class="tbs-state" role="status" data-testid="toolbox-settings-loading">
        <NSpin size="small" />
        <span>正在读取数据目录配置…</span>
      </div>

      <!-- 读取失败 -->
      <div v-else-if="loadError" class="tbs-state-col">
        <NAlert type="error" :bordered="false" :show-icon="true" data-testid="toolbox-settings-load-error">
          <span class="text-xs">{{ loadError }}</span>
        </NAlert>
        <div class="tbs-actions">
          <NButton secondary :disabled="saving" @click="close">关闭</NButton>
          <NButton secondary type="primary" data-testid="toolbox-settings-retry" @click="load">
            重试
          </NButton>
        </div>
      </div>

      <!-- 表单 -->
      <template v-else-if="form">
        <div v-if="current" class="tbs-current">
          <div class="tbs-current-head">
            <span class="tbs-label">当前配置</span>
            <NTag size="tiny" :bordered="false" :type="stateType" round data-testid="toolbox-settings-current-state">
              {{ stateText }}
            </NTag>
          </div>
          <div class="tbs-current-path font-mono-code" :title="current.dataDir">{{ current.dataDir }}</div>
          <div class="tbs-current-meta">
            <span>剩余可用空间：{{ formatBytes(current.usableSpaceBytes) }}</span>
            <span v-if="current.updatedAt">上次更新：{{ formatDateTime(current.updatedAt) }}</span>
            <span v-else>沿用默认位置</span>
          </div>
        </div>

        <NAlert
          v-if="saveError"
          type="error"
          :bordered="false"
          :show-icon="true"
          class="mb-3"
          data-testid="toolbox-settings-save-error"
        >
          <span class="text-xs">{{ saveError }}</span>
        </NAlert>

        <div class="tbs-field">
          <div class="tbs-label">
            数据工作目录 <span class="tbs-required">*</span>
          </div>
          <NInput
            :value="form.dataDir"
            placeholder="例如 D:\gis-data\toolbox"
            clearable
            :disabled="saving"
            :maxlength="500"
            data-testid="toolbox-settings-dir"
            aria-label="数据工作目录路径"
            @update:value="onDirInput"
          />
          <div class="tbs-hint">
            输入一个用来存放输入文件和成果的文件夹绝对路径；不要选磁盘根目录或系统文件夹。
          </div>
          <div v-if="dirError" class="tbs-error" role="alert" data-testid="toolbox-settings-dir-error">
            {{ dirError }}
          </div>
          <div v-if="allowedRoots.length" class="tbs-hint">
            目录需要位于以下位置之一：
            <span v-for="root in allowedRoots" :key="root" class="tbs-root-chip font-mono-code">{{ root }}</span>
          </div>
        </div>

        <div class="tbs-switch-row">
          <div class="min-w-0">
            <div class="tbs-label">自动创建标准子目录</div>
            <div class="tbs-hint">
              保存时自动建好输入、各类成果和临时文件夹，省去手动新建；目录不存在时会先创建目录。
            </div>
          </div>
          <NSwitch
            :value="form.autoCreateSubdirs"
            :disabled="saving"
            data-testid="toolbox-settings-autocreate"
            aria-label="自动创建标准子目录"
            @update:value="onAutoCreateChange"
          />
        </div>

        <div class="tbs-std" data-testid="toolbox-settings-standard-dirs">
          <div class="tbs-label tbs-std-title">
            <NIcon size="15"><FolderOpenOutline /></NIcon>
            标准子目录
          </div>
          <div class="tbs-std-grid">
            <div v-for="item in standardDirItems" :key="item.key" class="tbs-std-item">
              <span class="font-mono-code tbs-std-rel">{{ item.rel }}</span>
              <span class="tbs-std-label">{{ item.label }}</span>
            </div>
          </div>
          <div class="tbs-hint">
            输入文件放在 inputs；各类成果分别存入 outputs 下的对应文件夹；临时文件放在 .tmp。
          </div>
        </div>

        <div class="tbs-actions">
          <NButton secondary :disabled="saving" @click="close">取消</NButton>
          <NButton
            type="primary"
            :loading="saving"
            data-testid="toolbox-settings-save"
            @click="handleSave"
          >
            {{ saving ? '正在保存…' : '保存设置' }}
          </NButton>
        </div>
      </template>

      <!-- 兜底：既未加载也未报错（正常不会出现） -->
      <div v-else class="tbs-state-col">
        <div class="tbs-hint">还没有读取到数据目录配置。</div>
        <div class="tbs-actions">
          <NButton secondary @click="close">关闭</NButton>
          <NButton secondary type="primary" data-testid="toolbox-settings-retry" @click="load">
            重试
          </NButton>
        </div>
      </div>
    </div>
  </NModal>
</template>

<style>
/* 数据目录设置弹窗样式：前缀 tbs-，全部使用 --gis-* 主题 token。 */
.tbs-root {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.tbs-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 12px;
  font-size: 12px;
  color: var(--gis-text-secondary);
}

.tbs-state-col {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.tbs-current {
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 40%, transparent);
  min-width: 0;
}

.tbs-current-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.tbs-current-path {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.tbs-current-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 6px;
  font-size: 11px;
  color: var(--gis-text-secondary);
}

.tbs-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.tbs-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--gis-text);
}

.tbs-required {
  color: #f87171;
}

html.light .tbs-required {
  color: #dc2626;
}

.tbs-hint {
  margin: 0;
  font-size: 11px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
  overflow-wrap: anywhere;
}

.tbs-error {
  font-size: 11px;
  line-height: 1.6;
  color: #f87171;
  overflow-wrap: anywhere;
}

html.light .tbs-error {
  color: #dc2626;
}

.tbs-root-chip {
  display: inline-block;
  margin: 2px 4px 0 0;
  padding: 1px 6px;
  border-radius: 6px;
  border: 1px solid var(--gis-border);
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

.tbs-switch-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 13px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 55%, transparent);
}

.tbs-switch-row .n-switch {
  flex: none;
  margin-top: 1px;
}

.tbs-std {
  padding: 11px 13px;
  border-radius: 10px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-card-elevated) 55%, transparent);
  min-width: 0;
}

.tbs-std-title {
  margin-bottom: 8px;
}

.tbs-std-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 6px;
  margin-bottom: 8px;
}

.tbs-std-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 8px;
  border-radius: 7px;
  border: 1px solid var(--gis-border);
  background: color-mix(in srgb, var(--gis-bg) 32%, transparent);
  min-width: 0;
}

.tbs-std-rel {
  font-size: 11px;
  color: var(--gis-text);
  overflow-wrap: anywhere;
}

.tbs-std-label {
  flex: none;
  font-size: 10.5px;
  color: var(--gis-text-secondary);
}

.tbs-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--gis-border);
}

@media (max-width: 480px) {
  .tbs-std-grid {
    grid-template-columns: 1fr;
  }
}
</style>
