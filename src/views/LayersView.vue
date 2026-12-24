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
  NTag,
  type DataTableColumns,
} from 'naive-ui'
import {
  AddOutline,
  CopyOutline,
  CreateOutline,
  CubeOutline,
  RefreshOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { listDatasets } from '@/api/datasets'
import { deleteLayer, listLayers } from '@/api/layers'
import EmptyState from '@/components/EmptyState.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { GisDataset, GisLayer, LayerVisibility, ServiceType } from '@/types/domain'
import { dialog, message } from '@/utils/discrete'
import { copyText, toAbsoluteUrl } from '@/utils/format'
import { buildServiceUrl, SERVICE_TYPE_LABELS } from '@/utils/gisMeta'
import { layerSupportedEngines } from '@/utils/previewEngine'

const router = useRouter()

const loading = ref(false)
const items = ref<GisLayer[]>([])
const total = ref(0)
const datasets = ref<GisDataset[]>([])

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
    width: 306,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 'small' }, () => [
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
          { size: 'tiny', secondary: true, type: 'primary', onClick: () => router.push(`/layers/${row.id}`) },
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

async function fetchList() {
  loading.value = true
  try {
    const res = await listLayers({
      page: query.page,
      size: query.size,
      serviceType: query.serviceType || undefined,
      visibility: query.visibility || undefined,
      enabled: query.enabled === null ? undefined : query.enabled === 'true',
    })
    items.value = res.list ?? []
    total.value = res.total ?? 0
  } catch {
    // 服务/网络异常由 http 拦截器统一展示错误详情；列表保持空态
  } finally {
    loading.value = false
  }
}

function handleFilterChange() {
  query.page = 1
  void fetchList()
}

function confirmDelete(row: GisLayer) {
  dialog.warning({
    title: '确认删除图层',
    content: `确定删除图层「${row.name} (${row.slug})」吗？删除后对应瓦片与 OGC / 3D 服务将失效。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      await deleteLayer(row.id)
      message.success('图层已删除')
      if (items.value.length === 1 && query.page > 1) {
        query.page -= 1
      }
      await fetchList()
    },
  })
}

onMounted(async () => {
  await Promise.all([loadDatasetsLookup(), fetchList()])
})
</script>

<template>
  <div class="space-y-4">
    <NCard size="small" class="hud-card" data-tour="layers-toolbar">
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
          <NButton secondary :loading="loading" @click="fetchList">
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
        </NSpace>

        <NButton type="primary" data-tour="layers-create" @click="router.push('/layers/new')">
          <template #icon><NIcon><AddOutline /></NIcon></template>
          新建图层
        </NButton>
      </div>
    </NCard>

    <NCard size="small" class="hud-card" data-tour="layers-list">
      <NDataTable
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        :scroll-x="1210"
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
          v-model:page="query.page"
          v-model:page-size="query.size"
          :item-count="total"
          :page-sizes="[10, 20, 50, 100]"
          show-size-picker
          show-quick-jumper
          @update:page="fetchList"
          @update:page-size="handleFilterChange"
        />
      </div>
    </NCard>
  </div>
</template>
