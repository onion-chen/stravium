<script setup lang="ts">
import { computed, h, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  NButton,
  NCard,
  NDataTable,
  NIcon,
  NPagination,
  NSelect,
  NSpace,
  NSwitch,
  NTag,
  type DataTableColumns,
  type DataTableRowKey,
} from 'naive-ui'
import {
  AddOutline,
  ChevronBackOutline,
  ChevronForwardOutline,
  CompassOutline,
  CopyOutline,
  CreateOutline,
  CubeOutline,
  EyeOutline,
  FolderOpenOutline,
  RefreshOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { fetchFolderTree } from '@/api/folders'
import { deleteLayer, listLayers, moveLayers } from '@/api/layers'
import EmptyState from '@/components/EmptyState.vue'
import FolderMoveModal from '@/components/FolderMoveModal.vue'
import FolderTreePanel from '@/components/FolderTreePanel.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type {
  GisDataset,
  GisFolderTreeResponse,
  GisLayer,
  LayerVisibility,
  ServiceType,
} from '@/types/domain'
import { dialog, message } from '@/utils/discrete'
import { buildFolderBreadcrumbs, findFolderById } from '@/utils/folders'
import { copyText, toAbsoluteUrl } from '@/utils/format'
import { buildServiceUrl, SERVICE_TYPE_LABELS } from '@/utils/gisMeta'
import { layerSupportedEngines } from '@/utils/previewEngine'

const router = useRouter()

const loading = ref(false)
const items = ref<GisLayer[]>([])
const total = ref(0)
const datasets = ref<GisDataset[]>([])

/** 图层逻辑目录树（scope=layer，与数据集目录隔离）。 */
const folderTree = ref<GisFolderTreeResponse | null>(null)
const folderTreeLoading = ref(false)
const folderTreeError = ref('')
/** 当前选中的目录：null=全部，0=未分类，正整数=具体文件夹。 */
const selectedFolderId = ref<number | null>(null)
/** 「包含子目录」开关：仅选中具体文件夹（>0）时可用，其余情况恒为 false。 */
const includeSubfolders = ref(false)
/** 左侧图层目录栏显隐：可收起给服务列表让出空间，与图层预览的目录栏保持一致。 */
const treePanelCollapsed = ref(false)

/** 表格勾选（受控）；分页/筛选/切换目录/批量移动成功后清空。 */
const checkedRowKeys = ref<DataTableRowKey[]>([])
const batchMoveShow = ref(false)
const batchMoving = ref(false)

/** 请求序号，避免切换目录/筛选时旧响应覆盖新结果。 */
let listRequestSeq = 0
let treeRequestSeq = 0

const query = reactive<{
  page: number
  size: number
  serviceType: ServiceType | null
  visibility: LayerVisibility | null
  enabled: 'true' | 'false' | null
}>({
  page: 1,
  size: 10,
  serviceType: null,
  visibility: null,
  enabled: null,
})

const serviceTypeOptions = (Object.keys(SERVICE_TYPE_LABELS) as ServiceType[]).map((st) => ({
  label: SERVICE_TYPE_LABELS[st],
  value: st,
}))

const visibilityOptions = [
  { label: '公开 (public)', value: 'public' },
  { label: '私有 (private)', value: 'private' },
]

const enabledOptions = [
  { label: '已启用', value: 'true' },
  { label: '已停用', value: 'false' },
]

const datasetMap = computed(() => {
  const map = new Map<number, GisDataset>()
  for (const ds of datasets.value) {
    map.set(ds.id, ds)
  }
  return map
})

const breadcrumbs = computed(() => buildFolderBreadcrumbs(folderTree.value, selectedFolderId.value))
const isSpecificFolder = computed(
  () => typeof selectedFolderId.value === 'number' && selectedFolderId.value > 0,
)
const selectedCount = computed(() => checkedRowKeys.value.length)
const selectedLayerIds = computed<number[]>(() => {
  const ids: number[] = []
  for (const key of checkedRowKeys.value) {
    const id = typeof key === 'number' ? key : Number(key)
    if (Number.isInteger(id) && id > 0 && !ids.includes(id)) ids.push(id)
  }
  return ids
})
const batchMoveDescription = computed(
  () =>
    `把已选的 ${selectedCount.value} 个图层移到目标文件夹，原文件不受影响。`,
)

function layerRowKey(row: GisLayer): number {
  return row.id
}

function clearSelection() {
  checkedRowKeys.value = []
}

function handleCopyServiceUrl(row: GisLayer) {
  const ds = datasetMap.value.get(row.datasetId)
  // geology_model 由 buildServiceUrl 生成 /geology/{row.id}/manifest.json?v=...（按图层 ID 定位）
  const url = toAbsoluteUrl(buildServiceUrl(row, ds?.artifactKey))
  void copyText(url, '服务地址已复制')
}

/** 控制面未下发 supportedEngines 时的 3D 预览服务类型回退矩阵。 */
const PREVIEW_3D_SERVICE_TYPES: ServiceType[] = [
  'terrain',
  '3dtiles',
  'gravity_field',
  'three_model',
  'geology_model',
]

/**
 * 是否展示「3D 预览」入口：
 * 优先读取控制面下发的 supportedEngines（含 cesium / three 即展示）；
 * 缺省时回退到 3D 服务类型矩阵，避免旧数据缺少字段时丢失入口。
 */
function supports3dPreview(row: GisLayer): boolean {
  // 仅 3D 服务类型展示 3D 预览入口；supportedEngines 用于确认该服务确有 three/cesium 能力。
  // WMS/WFS 虽在兼容矩阵中可由 Cesium 承载，但当前 Cesium 预览尚未接入 OGC 叠加，避免误导入口。
  if (!PREVIEW_3D_SERVICE_TYPES.includes(row.serviceType)) return false
  if (Array.isArray(row.supportedEngines) && row.supportedEngines.length > 0) {
    return layerSupportedEngines(row).some((engine) => engine === 'three' || engine === 'cesium')
  }
  return true
}

const columns: DataTableColumns<GisLayer> = [
  {
    type: 'selection',
    multiple: true,
    width: 40,
  },
  {
    title: '图层名称',
    key: 'name',
    minWidth: 150,
    ellipsis: { tooltip: true },
    render: (row) =>
      h(
        'button',
        {
          class:
            'bg-transparent border-0 p-0 text-left text-cyan-300 hover:text-cyan-200 font-medium cursor-pointer transition-colors',
          onClick: () => router.push(`/layers/${row.id}`),
        },
        row.name,
      ),
  },
  {
    title: 'slug',
    key: 'slug',
    width: 138,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-300' }, row.slug),
  },
  {
    title: '服务类型',
    key: 'serviceType',
    width: 122,
    render: (row) =>
      h(StatusBadge, {
        kind: 'serviceType',
        value: row.serviceType,
        serviceVersion: row.serviceVersion,
      }),
  },
  {
    title: '关联数据集',
    key: 'datasetId',
    minWidth: 145,
    ellipsis: { tooltip: true },
    render: (row) => {
      const ds = datasetMap.value.get(row.datasetId)
      return ds ? `${ds.name} (#${row.datasetId})` : `#${row.datasetId}`
    },
  },
  {
    title: '所属目录',
    key: 'folderName',
    minWidth: 130,
    ellipsis: { tooltip: true },
    render: (row) => h('span', { class: 'text-slate-300' }, row.folderName || '未分类'),
  },
  {
    title: '样式版本',
    key: 'styleVersion',
    width: 80,
    render: (row) =>
      h(NTag, { size: 'small', bordered: false, class: 'font-mono-code' }, () => `v${row.styleVersion}`),
  },
  {
    title: '缩放层级',
    key: 'zoom',
    width: 96,
    render: (row) =>
      h('span', { class: 'font-mono-code text-xs text-slate-400' }, `[${row.minZoom}, ${row.maxZoom}]`),
  },
  {
    title: '可见性',
    key: 'visibility',
    width: 78,
    render: (row) => h(StatusBadge, { kind: 'visibility', value: row.visibility }),
  },
  {
    title: '状态',
    key: 'enabled',
    width: 72,
    render: (row) => h(StatusBadge, { kind: 'enabled', value: row.enabled }),
  },
  {
    title: '操作',
    key: 'actions',
    // 5 个操作（预览 / 3D 预览 / 编辑 / 复制服务地址 / 删除）在 tiny 尺寸下约需 365px，留出少量余量避免换行
    width: 380,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 'small' }, () => [
        row.enabled
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'info',
                title: '在图层预览中查看',
                'data-layer-preview': String(row.id),
                onClick: () =>
                  router.push({ path: '/layers/preview', query: { layer: String(row.id) } }),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(EyeOutline) }),
                default: () => '预览',
              },
            )
          : null,
        supports3dPreview(row)
          ? h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'success',
                onClick: () => router.push({ path: `/layers/${row.id}`, query: { view: '3d' } }),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(CubeOutline) }),
                default: () => '3D 预览',
              },
            )
          : null,
        h(
          NButton,
          {
            size: 'tiny',
            secondary: true,
            type: 'primary',
            title: '修改已发布服务的样式与配置',
            'data-layer-edit': String(row.id),
            onClick: () => router.push(`/layers/${row.id}`),
          },
          {
            icon: () => h(NIcon, null, { default: () => h(CreateOutline) }),
            default: () => '编辑',
          },
        ),
        h(
          NButton,
          { size: 'tiny', secondary: true, onClick: () => handleCopyServiceUrl(row) },
          {
            icon: () => h(NIcon, null, { default: () => h(CopyOutline) }),
            default: () => '复制服务地址',
          },
        ),
        h(
          NButton,
          { size: 'tiny', quaternary: true, type: 'error', onClick: () => confirmDelete(row) },
          { icon: () => h(NIcon, null, { default: () => h(TrashOutline) }) },
        ),
      ]),
  },
]

async function loadDatasetsLookup() {
  try {
    const res = await listDatasets({ page: 1, size: 100 })
    datasets.value = res.list ?? []
  } catch {
    // ignore
  }
}

/** 加载图层目录树；失败时保留旧树并在目录面板内展示错误与重试。 */
async function loadFolderTree(): Promise<GisFolderTreeResponse | null> {
  const seq = ++treeRequestSeq
  folderTreeLoading.value = true
  folderTreeError.value = ''
  try {
    const tree = await fetchFolderTree('layer')
    if (seq !== treeRequestSeq) return folderTree.value
    folderTree.value = tree
    return tree
  } catch {
    if (seq === treeRequestSeq) {
      folderTreeError.value = '图层目录加载失败，请检查网络或稍后重试。'
    }
    return null
  } finally {
    if (seq === treeRequestSeq) folderTreeLoading.value = false
  }
}

async function fetchList() {
  const seq = ++listRequestSeq
  loading.value = true
  // 注意：folderId=0（未分类）必须原样传给后端，不能因 falsy 被丢弃；null（全部）才省略。
  const folderId = selectedFolderId.value === null ? undefined : selectedFolderId.value
  const withChildren = isSpecificFolder.value && includeSubfolders.value
  try {
    const res = await listLayers({
      page: query.page,
      size: query.size,
      serviceType: query.serviceType || undefined,
      visibility: query.visibility || undefined,
      enabled: query.enabled === null ? undefined : query.enabled === 'true',
      folderId,
      includeSubfolders: withChildren,
    })
    if (seq !== listRequestSeq) return
    items.value = res.list ?? []
    total.value = res.total ?? 0
  } catch {
    // 服务/网络异常由 http 拦截器统一展示错误详情；列表保持现状
  } finally {
    if (seq === listRequestSeq) loading.value = false
  }
}

function handleFilterChange() {
  clearSelection()
  query.page = 1
  void fetchList()
}

function handlePageChange(page: number) {
  clearSelection()
  query.page = page
  void fetchList()
}

function handlePageSizeChange(size: number) {
  clearSelection()
  query.size = size
  query.page = 1
  void fetchList()
}

/** 目录切换（树面板 / 面包屑）：回到第 1 页、清空勾选并重置「包含子目录」。 */
async function handleFolderSelect(id: number | null) {
  if (selectedFolderId.value === id) return
  clearSelection()
  selectedFolderId.value = id
  includeSubfolders.value = false
  query.page = 1
  await fetchList()
}

function handleIncludeSubfoldersChange(value: boolean) {
  if (!isSpecificFolder.value) {
    includeSubfolders.value = false
    return
  }
  includeSubfolders.value = value
  clearSelection()
  query.page = 1
  void fetchList()
}

/**
 * 目录树发生变更（新建/重命名/移动/删除）后：刷新目录树并保持当前选中目录；
 * 若当前选中的目录已不存在（例如被删除），回退「全部」并刷新列表。
 */
async function handleFolderChanged() {
  const tree = await loadFolderTree()
  const current = selectedFolderId.value
  if (tree && current !== null && current > 0 && !findFolderById(tree.tree, current)) {
    selectedFolderId.value = null
    includeSubfolders.value = false
    clearSelection()
    query.page = 1
  }
  await fetchList()
}

function handleCreateLayer() {
  const folderId = selectedFolderId.value
  if (typeof folderId === 'number' && folderId > 0) {
    void router.push({ path: '/layers/new', query: { folderId: String(folderId) } })
    return
  }
  void router.push('/layers/new')
}

/** 顶部「图层预览」快捷入口：不带 layer 参数，进入后由用户在目录中勾选叠加。 */
function handleOpenLayerPreview() {
  void router.push('/layers/preview')
}

function openBatchMove() {
  if (selectedCount.value === 0 || batchMoving.value) return
  batchMoveShow.value = true
}

async function handleBatchMoveConfirm(targetFolderId: number | null) {
  if (batchMoving.value) return
  const ids = selectedLayerIds.value
  if (ids.length === 0) {
    batchMoveShow.value = false
    return
  }
  batchMoving.value = true
  try {
    const result = await moveLayers(ids, targetFolderId)
    const moved = typeof result?.moved === 'number' ? result.moved : ids.length
    message.success(`已移动 ${moved} 个图层`)
    batchMoveShow.value = false
    clearSelection()
    await Promise.all([loadFolderTree(), fetchList()])
    // 若当前页因移动后变空，回退到最后一个有效页；当前目录已无数据（total=0）则回第 1 页
    if (items.value.length === 0 && query.page > 1) {
      query.page = Math.max(1, Math.ceil(total.value / query.size))
      await fetchList()
    }
  } catch {
    // 失败由 http 拦截器提示，不重复弹错；保持弹窗打开并结束 loading 以便重试或取消
  } finally {
    batchMoving.value = false
  }
}

function confirmDelete(row: GisLayer) {
  dialog.warning({
    title: '确认删除图层',
    content: `确定删除图层「${row.name} (${row.slug})」吗？删除后对应瓦片与 OGC / 3D 服务将失效。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      try {
        await deleteLayer(row.id)
      } catch {
        // 删除失败由 http 拦截器提示；保持弹窗不关闭
        return false
      }
      message.success('图层已删除')
      checkedRowKeys.value = checkedRowKeys.value.filter((key) => Number(key) !== row.id)
      if (items.value.length === 1 && query.page > 1) {
        query.page -= 1
      }
      await Promise.all([fetchList(), loadFolderTree()])
      return true
    },
  })
}

function refreshAll() {
  void fetchList()
  void loadFolderTree()
}

onMounted(async () => {
  await Promise.all([loadDatasetsLookup(), loadFolderTree(), fetchList()])
})
</script>

<template>
  <div class="space-y-4">
    <NCard size="small" class="hud-card gis-stagger-item" style="--stagger-index: 0" data-tour="layers-toolbar">
      <div class="layers-page-head">
        <div class="min-w-0">
          <h2 class="m-0 text-base font-semibold text-slate-100">图层服务</h2>
          <p class="layers-page-head__desc">
            已发布的地图与模型服务都在这里；点击行内「编辑」或服务名称，即可修改样式、版本与访问范围。
          </p>
        </div>
        <NButton
          size="small"
          secondary
          data-tree-toggle
          :aria-expanded="treePanelCollapsed ? 'false' : 'true'"
          :title="treePanelCollapsed ? '显示图层目录栏' : '隐藏图层目录栏'"
          @click="treePanelCollapsed = !treePanelCollapsed"
        >
          <template #icon>
            <NIcon>
              <component :is="treePanelCollapsed ? ChevronForwardOutline : ChevronBackOutline" />
            </NIcon>
          </template>
          {{ treePanelCollapsed ? '显示目录栏' : '隐藏目录栏' }}
        </NButton>
      </div>

      <div class="flex flex-wrap items-center justify-between gap-3">
        <NSpace wrap>
          <NSelect
            v-model:value="query.serviceType"
            clearable
            placeholder="筛选服务类型"
            :options="serviceTypeOptions"
            class="w-48"
            @update:value="handleFilterChange"
          />
          <NSelect
            v-model:value="query.visibility"
            clearable
            placeholder="筛选可见性"
            :options="visibilityOptions"
            class="w-40"
            @update:value="handleFilterChange"
          />
          <NSelect
            v-model:value="query.enabled"
            clearable
            placeholder="启停状态"
            :options="enabledOptions"
            class="w-36"
            @update:value="handleFilterChange"
          />
          <NButton secondary :loading="loading" data-toolbar-refresh @click="refreshAll">
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
        </NSpace>

        <div class="flex flex-wrap items-center gap-2">
          <NButton
            secondary
            type="info"
            data-layer-preview-entry
            data-tour="layers-preview"
            title="进入图层预览"
            @click="handleOpenLayerPreview"
          >
            <template #icon><NIcon><CompassOutline /></NIcon></template>
            图层预览
          </NButton>
          <NButton type="primary" class="kinetic-sheen" data-tour="layers-create" @click="handleCreateLayer">
            <template #icon><NIcon><AddOutline /></NIcon></template>
            新建图层
          </NButton>
        </div>
      </div>
    </NCard>

    <div class="layers-layout" :class="{ 'is-tree-collapsed': treePanelCollapsed }">
      <div
        v-show="!treePanelCollapsed"
        class="layers-layout__tree gis-stagger-item"
        style="--stagger-index: 1"
      >
        <FolderTreePanel
          scope="layer"
          :selected-folder-id="selectedFolderId"
          :tree="folderTree"
          :loading="folderTreeLoading"
          :error="folderTreeError"
          @update:selected-folder-id="handleFolderSelect"
          @changed="handleFolderChanged"
          @retry="loadFolderTree"
        />
      </div>

      <NCard size="small" class="hud-card layers-layout__list gis-stagger-item" style="--stagger-index: 2" data-tour="layers-list">
        <div class="layers-list-head">
          <nav class="layers-breadcrumb" aria-label="图层目录路径" data-folder-breadcrumb>
            <template v-for="(crumb, index) in breadcrumbs" :key="crumb.key">
              <NIcon v-if="index > 0" size="12" class="layers-breadcrumb__sep" aria-hidden="true">
                <ChevronForwardOutline />
              </NIcon>
              <button
                type="button"
                class="layers-breadcrumb__crumb"
                :class="{ 'is-current': crumb.current }"
                :aria-current="crumb.current ? 'page' : undefined"
                :title="crumb.label"
                :data-folder-crumb="crumb.targetFolderId === null ? 'all' : String(crumb.targetFolderId)"
                :data-folder-id="crumb.targetFolderId === null ? 'all' : String(crumb.targetFolderId)"
                @click="handleFolderSelect(crumb.targetFolderId)"
              >
                {{ crumb.label }}
              </button>
            </template>
          </nav>

          <div class="layers-list-tools">
            <div
              class="layers-include-toggle"
              :title="
                isSpecificFolder
                  ? '包含所选文件夹下所有子目录中的图层'
                  : '仅选中具体文件夹时可开启「包含子目录」'
              "
            >
              <NSwitch
                :value="includeSubfolders"
                size="small"
                :disabled="!isSpecificFolder"
                :aria-disabled="isSpecificFolder ? 'false' : 'true'"
                aria-label="包含子目录"
                data-include-subfolders
                @update:value="handleIncludeSubfoldersChange"
              />
              <span class="layers-include-toggle__label" :class="{ 'is-disabled': !isSpecificFolder }">
                包含子目录
              </span>
            </div>

            <Transition name="gis-disclosure">
              <span
                v-if="selectedCount > 0"
                class="layers-selection-count font-mono-code"
                data-selection-count
              >
                已选 <span class="tabular-nums">{{ selectedCount }}</span> 项
              </span>
            </Transition>

            <NButton
              size="small"
              secondary
              type="primary"
              :disabled="selectedCount === 0"
              data-batch-move
              @click="openBatchMove"
            >
              <template #icon><NIcon><FolderOpenOutline /></NIcon></template>
              批量移动到文件夹
            </NButton>
          </div>
        </div>

        <NDataTable
          :columns="columns"
          :data="items"
          :loading="loading"
          :bordered="false"
          :scroll-x="1500"
          :row-key="layerRowKey"
          v-model:checked-row-keys="checkedRowKeys"
          size="small"
        >
          <template #empty>
            <EmptyState
              text="暂无图层数据"
              hint="可调整筛选条件，或点击右上角「新建图层」发布服务"
            />
          </template>
        </NDataTable>
        <div class="flex justify-end mt-4">
          <NPagination
            :page="query.page"
            :page-size="query.size"
            :item-count="total"
            :page-sizes="[10, 20, 50, 100]"
            show-size-picker
            show-quick-jumper
            @update:page="handlePageChange"
            @update:page-size="handlePageSizeChange"
          />
        </div>
      </NCard>
    </div>

    <FolderMoveModal
      :show="batchMoveShow"
      :tree="folderTree"
      title="批量移动到文件夹"
      :description="batchMoveDescription"
      root-label="根目录（未分类）"
      :loading="batchMoving"
      confirm-text="确认移动"
      @update:show="batchMoveShow = $event"
      @confirm="handleBatchMoveConfirm"
    />
  </div>
</template>

<style scoped>
.layers-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@media (min-width: 1280px) {
  .layers-layout {
    grid-template-columns: 280px minmax(0, 1fr);
  }

  .layers-layout.is-tree-collapsed {
    grid-template-columns: minmax(0, 1fr);
  }
}

.layers-layout__tree,
.layers-layout__list {
  min-width: 0;
}

.layers-page-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px dashed var(--gis-border);
}

.layers-page-head__desc {
  margin: 4px 0 0;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.65;
}

.layers-list-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 12px;
}

.layers-breadcrumb {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 4px;
  min-width: 0;
  font-size: 12px;
  line-height: 1.5;
}

.layers-breadcrumb__crumb {
  max-width: 100%;
  padding: 2px 4px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gis-text-secondary);
  font: inherit;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
  transition:
    color 140ms ease,
    background-color 140ms ease;
}

.layers-breadcrumb__crumb:hover {
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.layers-breadcrumb__crumb.is-current {
  color: var(--gis-accent);
  font-weight: 600;
}

.layers-breadcrumb__crumb:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.layers-breadcrumb__sep {
  flex: none;
  color: var(--gis-text-muted);
}

.layers-list-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  min-width: 0;
}

.layers-selection-count {
  color: var(--gis-accent);
  font-size: 11px;
  line-height: 1.4;
  white-space: nowrap;
}

.layers-include-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 28px;
}

.layers-include-toggle__label {
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.4;
  white-space: nowrap;
}

.layers-include-toggle__label.is-disabled {
  color: var(--gis-text-muted);
  opacity: 0.72;
}

@media (max-width: 640px) {
  .layers-list-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .layers-list-tools {
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .layers-breadcrumb__crumb {
    transition: none;
  }
}
</style>
