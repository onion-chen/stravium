<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import {
  NAlert,
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NDatePicker,
  NDrawer,
  NDrawerContent,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  NModal,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NSpace,
  NSpin,
  NTag,
  type DataTableColumns,
} from 'naive-ui'
import {
  AddOutline,
  BookOutline,
  CopyOutline,
  CreateOutline,
  KeyOutline,
  RefreshOutline,
  ShieldCheckmarkOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import {
  createApiKey,
  getApiKey,
  getApiKeyServiceTree,
  listApiKeys,
  revokeApiKey,
  updateApiKey,
} from '@/api/apiKeys'
import ApiKeyScopeTree from '@/components/ApiKeyScopeTree.vue'
import EmptyState from '@/components/EmptyState.vue'
import { ApiError } from '@/types/api'
import type {
  ApiKeyServiceTreeResponse,
  CreateApiKeyResponse,
  GisApiKey,
} from '@/types/domain'
import {
  countAllScopeLayers,
  countEffectiveScopeLayers,
  normalizeScopeSelection,
  type ApiKeyScopeSelection,
} from '@/utils/apiKeyScope'
import { dialog, message } from '@/utils/discrete'
import { copyText, formatDateTime, parseScopes } from '@/utils/format'

type ScopeMode = 'specified' | 'all'
type FormModalMode = 'create' | 'edit'

const DEFAULT_SCOPES = ['ogc:read']

const loading = ref(false)
const items = ref<GisApiKey[]>([])

const plainKeyModalShow = ref(false)
const createdKeyInfo = ref<CreateApiKeyResponse | null>(null)
// 客户端接入指引默认收起，点击「接入指引」后以抽屉按需查看
const guideDrawerShow = ref(false)

// 签发 / 编辑共用弹窗
const formModalShow = ref(false)
const modalMode = ref<FormModalMode>('create')
const editingId = ref<number | null>(null)
const saving = ref(false)
const formError = ref('')

const form = reactive<{
  name: string
  scopes: string[]
  expiresAtTs: number | null
  scopeMode: ScopeMode
  folderIds: number[]
  layerIds: number[]
}>({
  name: '',
  scopes: [...DEFAULT_SCOPES],
  expiresAtTs: null,
  scopeMode: 'specified',
  folderIds: [],
  layerIds: [],
})

// 服务目录（用于指定授权）与编辑详情回显
const serviceTree = ref<ApiKeyServiceTreeResponse | null>(null)
const treeLoading = ref(false)
const treeError = ref('')
const detailLoading = ref(false)
const detailError = ref('')
let treeRequestSeq = 0
let detailRequestSeq = 0

const scopeOptions = [
  { label: 'ogc:read（WMS/WFS/MVT 与瓦片/3D 服务读取）', value: 'ogc:read' },
  { label: 'tiles:read（仅 XYZ 瓦片）', value: 'tiles:read' },
  { label: 'wfs:read（仅 WFS 矢量要素）', value: 'wfs:read' },
]

const wmsBaseExample = computed(() => `${window.location.origin}/ogc/wms`)
const openLayersListExample = computed(
  () =>
    `curl -H "X-API-Key: <你的密钥>" "${window.location.origin}/api/v1/open/layers"`,
)
const openLayersFolderExample = computed(
  () =>
    `curl -H "X-API-Key: <你的密钥>" "${window.location.origin}/api/v1/open/layers?folderId=<文件夹ID>&includeSubfolders=true"`,
)
const openCatalogTreeExample = computed(
  () =>
    `curl -H "X-API-Key: <你的密钥>" "${window.location.origin}/api/v1/open/catalog?mode=tree&page=1&size=20"`,
)
const openCatalogFlatExample = computed(
  () =>
    `curl -H "X-API-Key: <你的密钥>" "${window.location.origin}/api/v1/open/catalog?mode=flat&page=1&size=20&serviceType=wms_wmts&keyword=<关键词>"`,
)

const cesiumExample = `const resource = new Cesium.Resource({
  url: '<serviceUrl>',
  headers: { 'X-API-Key': '<你的密钥>' },
})
// 3D Tiles:
const tileset = await Cesium.Cesium3DTileset.fromUrl(resource)
// 地形 Quantized-Mesh:
const terrainProvider = await Cesium.CesiumTerrainProvider.fromUrl(resource)`

const rowKey = (row: GisApiKey) => row.id
const rowProps = (row: GisApiKey) =>
  ({ 'data-apikey-row': String(row.id) }) as unknown as import('vue').HTMLAttributes

const columns: DataTableColumns<GisApiKey> = [
  {
    title: '名称',
    key: 'name',
    minWidth: 140,
    render: (row) => h('span', { class: 'font-medium text-slate-100' }, row.name),
  },
  {
    title: '密钥前缀 keyPrefix',
    key: 'keyPrefix',
    width: 150,
    render: (row) =>
      h(
        'span',
        { class: 'font-mono-code text-xs text-cyan-300 bg-cyan-500/10 border border-cyan-500/25 px-2 py-0.5 rounded' },
        row.keyPrefix,
      ),
  },
  {
    title: '作用域 scopes',
    key: 'scopes',
    minWidth: 150,
    render: (row) =>
      h(NSpace, { size: 4, wrap: true }, () =>
        parseScopes(row.scopes).map((s) =>
          h(NTag, { size: 'small', type: 'info', bordered: false, class: 'font-mono-code' }, () => s),
        ),
      ),
  },
  {
    title: '已授权服务数',
    key: 'authorizedLayerCount',
    width: 105,
    render: (row) => {
      const count = Number.isFinite(row.authorizedLayerCount) ? row.authorizedLayerCount : 0
      const baseStyle = {
        display: 'inline-flex',
        alignItems: 'center',
        height: '22px',
        padding: '0 8px',
        border: '1px solid',
        borderRadius: '999px',
        fontSize: '11px',
        fontWeight: '600',
        lineHeight: '20px',
        fontVariantNumeric: 'tabular-nums',
        whiteSpace: 'nowrap',
      } as const
      return h(
        'span',
        {
          style: row.allLayers
            ? {
                ...baseStyle,
                color: 'var(--gis-health-ok-text)',
                background: 'var(--gis-health-ok-bg)',
                borderColor: 'var(--gis-health-ok-border)',
              }
            : {
                ...baseStyle,
                color: 'var(--gis-text-secondary)',
                background: 'var(--gis-card-elevated)',
                borderColor: 'var(--gis-border)',
              },
          title: row.allLayers
            ? '可访问全部已发布服务，后续新增的服务也会自动包含'
            : `当前授权范围覆盖 ${count} 个已发布服务（勾选文件夹时包含其下后续新增的服务）`,
          'data-authorized-count': row.allLayers ? 'all' : String(count),
        },
        row.allLayers ? '全部' : `${count} 项`,
      )
    },
  },
  {
    title: '过期时间',
    key: 'expiresAt',
    width: 163,
    render: (row) =>
      h(
        'span',
        { class: 'font-mono-code text-xs text-slate-400' },
        row.expiresAt ? formatDateTime(row.expiresAt) : '永不过期',
      ),
  },
  {
    title: '状态',
    key: 'revoked',
    width: 76,
    render: (row) =>
      h(
        NTag,
        { size: 'small', type: row.revoked ? 'error' : 'success', bordered: false, round: true },
        () => (row.revoked ? '已吊销' : '有效'),
      ),
  },
  {
    title: '创建时间',
    key: 'createdAt',
    width: 163,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, formatDateTime(row.createdAt)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 162,
    fixed: 'right',
    render: (row) =>
      h(NSpace, { size: 4, wrap: false, align: 'center' }, () => [
        h(
          NButton,
          {
            size: 'tiny',
            secondary: true,
            type: 'primary',
            disabled: row.revoked,
            title: row.revoked
              ? '密钥已吊销，不能再编辑'
              : '修改名称、权限范围、授权服务与到期时间',
            'data-action': 'edit',
            onClick: () => openEditModal(row),
          },
          {
            icon: () => h(NIcon, null, { default: () => h(CreateOutline) }),
            default: () => '编辑权限',
          },
        ),
        row.revoked
          ? h('span', { class: 'text-xs text-slate-400', title: '密钥已吊销' }, '—')
          : h(
              NButton,
              {
                size: 'tiny',
                secondary: true,
                type: 'error',
                title: '吊销后，使用此密钥的请求会立即被拒绝',
                'data-action': 'revoke',
                onClick: () => confirmRevoke(row),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(TrashOutline) }),
                default: () => '吊销',
              },
            ),
      ]),
  },
]

const modalTitle = computed(() =>
  modalMode.value === 'create' ? '签发新 API Key' : '编辑 API Key 权限',
)

/** 编辑时详情未返回或失败前不展示表单，避免误改。 */
const formReady = computed(
  () => modalMode.value === 'create' || (!detailLoading.value && !detailError.value),
)

const hasScopeSelection = computed(() => form.folderIds.length > 0 || form.layerIds.length > 0)

const effectiveScopeCount = computed(() =>
  countEffectiveScopeLayers(serviceTree.value, {
    folderIds: form.folderIds,
    layerIds: form.layerIds,
  }),
)

const scopeCountLabel = computed(() => {
  if (form.scopeMode === 'all') {
    return serviceTree.value ? `共 ${countAllScopeLayers(serviceTree.value)} 个服务` : '全部服务'
  }
  if (treeLoading.value) return '正在统计…'
  if (!serviceTree.value) return '暂未统计'
  if (!hasScopeSelection.value) {
    return effectiveScopeCount.value > 0
      ? `仅公开服务（${effectiveScopeCount.value} 个）`
      : '仅公开服务'
  }
  return `可访问 ${effectiveScopeCount.value} 个服务`
})

const scopeModeDescription = computed(() =>
  form.scopeMode === 'all'
    ? '可访问全部公开与私有已发布服务，后续新增的服务也会自动包含。'
    : '公开图层默认放行，无需手动勾选；私有图层按需勾选授权（不选私有图层即仅访问公开图层）。',
)

const submitDisabled = computed(() => {
  if (saving.value || !formReady.value) return true
  if (form.scopeMode === 'specified' && (treeLoading.value || !serviceTree.value)) return true
  return false
})

const createdKeyScopeText = computed(() => {
  const info = createdKeyInfo.value
  if (!info) return ''
  if (info.allLayers) return '全部服务'
  const count = countEffectiveScopeLayers(serviceTree.value, {
    folderIds: info.folderIds || [],
    layerIds: info.layerIds || [],
  })
  const hasExplicitPrivate =
    (info.folderIds?.length || 0) > 0 || (info.layerIds?.length || 0) > 0
  if (!hasExplicitPrivate) {
    return count > 0 ? `仅公开服务（共 ${count} 个服务）` : '仅公开服务'
  }
  return count > 0 ? `公开服务 + 指定私有范围（共 ${count} 个服务）` : '公开服务 + 指定私有范围'
})

watch(
  () =>
    [
      form.name,
      form.scopes.join(','),
      form.expiresAtTs,
      form.scopeMode,
      form.folderIds.join(','),
      form.layerIds.join(','),
    ] as const,
  () => {
    if (formError.value) formError.value = ''
  },
)

async function fetchList() {
  loading.value = true
  try {
    const res = await listApiKeys()
    items.value = Array.isArray(res) ? res : []
  } catch {
    // 服务/网络异常由 http 拦截器统一展示错误详情；列表保持空态
  } finally {
    loading.value = false
  }
}

function resetFormState() {
  form.name = ''
  form.scopes = [...DEFAULT_SCOPES]
  form.expiresAtTs = null
  form.scopeMode = 'specified'
  form.folderIds = []
  form.layerIds = []
  formError.value = ''
  detailLoading.value = false
  detailError.value = ''
  treeLoading.value = false
  treeError.value = ''
  serviceTree.value = null
}

function openCreateModal() {
  invalidatePendingRequests()
  modalMode.value = 'create'
  editingId.value = null
  resetFormState()
  formModalShow.value = true
  void loadServiceTree()
}

function openEditModal(row: GisApiKey) {
  if (row.revoked) return
  invalidatePendingRequests()
  modalMode.value = 'edit'
  editingId.value = row.id
  resetFormState()
  // 先用列表行数据占位，详情返回后以 GET /{id} 为准回显
  form.name = row.name
  form.scopes = parseScopes(row.scopes)
  form.expiresAtTs = row.expiresAt ? new Date(row.expiresAt).getTime() : null
  if (form.expiresAtTs !== null && !Number.isFinite(form.expiresAtTs)) form.expiresAtTs = null
  form.scopeMode = row.allLayers ? 'all' : 'specified'
  form.folderIds = [...new Set(row.folderIds || [])].sort((a, b) => a - b)
  form.layerIds = [...new Set(row.layerIds || [])].sort((a, b) => a - b)
  formModalShow.value = true
  void Promise.all([loadKeyDetail(row.id), loadServiceTree()])
}

function invalidatePendingRequests() {
  treeRequestSeq += 1
  detailRequestSeq += 1
}

function applyDetailToForm(detail: GisApiKey) {
  form.name = detail.name
  form.scopes = parseScopes(detail.scopes)
  form.expiresAtTs = detail.expiresAt ? new Date(detail.expiresAt).getTime() : null
  if (form.expiresAtTs !== null && !Number.isFinite(form.expiresAtTs)) form.expiresAtTs = null
  form.scopeMode = detail.allLayers ? 'all' : 'specified'
  form.folderIds = [...new Set(detail.folderIds || [])].sort((a, b) => a - b)
  form.layerIds = [...new Set(detail.layerIds || [])].sort((a, b) => a - b)
  if (serviceTree.value) {
    const normalized = normalizeScopeSelection(serviceTree.value, form)
    form.folderIds = normalized.folderIds
    form.layerIds = normalized.layerIds
  }
}

async function loadServiceTree() {
  const seq = ++treeRequestSeq
  treeLoading.value = true
  treeError.value = ''
  try {
    const res = await getApiKeyServiceTree({ silentError: true })
    if (seq !== treeRequestSeq) return
    serviceTree.value = res
    const normalized = normalizeScopeSelection(res, form)
    form.folderIds = normalized.folderIds
    form.layerIds = normalized.layerIds
  } catch (err) {
    if (seq !== treeRequestSeq) return
    serviceTree.value = null
    treeError.value =
      err instanceof ApiError && err.message ? err.message : '请稍后重试，或改用「全部服务」'
  } finally {
    if (seq === treeRequestSeq) treeLoading.value = false
  }
}

async function loadKeyDetail(id: number) {
  const seq = ++detailRequestSeq
  detailLoading.value = true
  detailError.value = ''
  try {
    const detail = await getApiKey(id, { silentError: true })
    if (seq !== detailRequestSeq) return
    applyDetailToForm(detail)
  } catch (err) {
    if (seq !== detailRequestSeq) return
    detailError.value =
      err instanceof ApiError && err.message ? err.message : '请稍后重试'
  } finally {
    if (seq === detailRequestSeq) detailLoading.value = false
  }
}

function retryServiceTree() {
  void loadServiceTree()
}

function retryKeyDetail() {
  if (modalMode.value === 'edit' && editingId.value !== null) {
    void loadKeyDetail(editingId.value)
  }
}

function handleScopeModeChange(value: string | number | boolean | null) {
  if (value !== 'all' && value !== 'specified') return
  if (form.scopeMode === value) return
  form.scopeMode = value
  formError.value = ''
}

function handleScopeChange(next: ApiKeyScopeSelection) {
  form.folderIds = [...next.folderIds]
  form.layerIds = [...next.layerIds]
  formError.value = ''
}

function clearScopeSelection() {
  form.folderIds = []
  form.layerIds = []
  formError.value = ''
}

async function handleSave() {
  if (saving.value || submitDisabled.value) return
  const name = form.name.trim()
  let validation = ''
  if (!name) {
    validation = '请输入 API Key 名称'
  } else if (!form.scopes.length) {
    validation = '请至少选择一项权限作用域'
  }
  if (validation) {
    formError.value = validation
    message.warning(validation)
    return
  }

  formError.value = ''
  const allLayers = form.scopeMode === 'all'
  const selection = allLayers
    ? { folderIds: [], layerIds: [] }
    : normalizeScopeSelection(serviceTree.value, form)

  const payload = {
    name,
    scopes: form.scopes.join(','),
    expiresAt:
      form.expiresAtTs !== null && Number.isFinite(form.expiresAtTs)
        ? new Date(form.expiresAtTs).toISOString()
        : null,
    allLayers,
    layerIds: selection.layerIds,
    folderIds: selection.folderIds,
  }

  saving.value = true
  try {
    if (modalMode.value === 'edit' && editingId.value !== null) {
      const updated = await updateApiKey(editingId.value, payload)
      formModalShow.value = false
      message.success('API Key 权限已保存')
      items.value = items.value.map((item) => (item.id === updated.id ? updated : item))
      await fetchList()
    } else {
      const res = await createApiKey(payload)
      formModalShow.value = false
      createdKeyInfo.value = res
      plainKeyModalShow.value = true
      await fetchList()
    }
  } catch (err) {
    formError.value =
      err instanceof ApiError && err.message ? err.message : '保存失败，请稍后重试'
  } finally {
    saving.value = false
  }
}

function confirmRevoke(row: GisApiKey) {
  dialog.warning({
    title: '确认吊销 API Key',
    content: `确定吊销「${row.name}（${row.keyPrefix}）」吗？吊销后立即生效，使用此密钥的桌面端（QGIS/ArcGIS/Cesium）请求将被拒绝。`,
    positiveText: '确认吊销',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      await revokeApiKey(row.id)
      message.success('API Key 已吊销')
      await fetchList()
    },
  })
}

const curlExample = computed(
  () => `curl -H "X-API-Key: <你的密钥>" "${wmsBaseExample.value}?SERVICE=WMS&REQUEST=GetCapabilities"`,
)

onMounted(() => {
  void fetchList()
})
</script>

<template>
  <div class="space-y-4">
    <NCard size="small" class="hud-card gis-stagger-item" style="--stagger-index: 0" data-tour="apikeys-toolbar">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div class="text-sm font-semibold text-slate-100">访问密钥列表</div>
          <div class="text-xs text-slate-400 mt-0.5">
            用于 QGIS / ArcGIS / Cesium 或外部脚本访问 OGC / 瓦片 / 3D 服务；公开图层默认放行，私有图层按需勾选授权，请求头配置见「接入指引」
          </div>
        </div>
        <NSpace>
          <NButton
            secondary
            data-open-guide
            data-tour="apikeys-guide"
            @click="guideDrawerShow = true"
          >
            <template #icon><NIcon><BookOutline /></NIcon></template>
            接入指引
          </NButton>
          <NButton secondary :loading="loading" @click="fetchList">
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            刷新
          </NButton>
          <NButton type="primary" class="kinetic-sheen" data-tour="apikeys-create" @click="openCreateModal">
            <template #icon><NIcon><AddOutline /></NIcon></template>
            签发密钥
          </NButton>
        </NSpace>
      </div>
    </NCard>

    <NCard size="small" class="hud-card gis-stagger-item" style="--stagger-index: 1" data-tour="apikeys-list">
      <NDataTable
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        :scroll-x="1110"
        :row-key="rowKey"
        :row-props="rowProps"
        size="small"
      >
        <template #empty>
          <EmptyState text="暂无 API Key" hint="点击右上角「签发密钥」创建" />
        </template>
      </NDataTable>
    </NCard>

    <!-- 客户端接入指引 Drawer：默认关闭，点击「接入指引」后按需查看 -->
    <NDrawer v-model:show="guideDrawerShow" width="min(580px, 100vw)" placement="right">
      <NDrawerContent title="客户端接入指引（QGIS / ArcGIS / Cesium）" closable>
        <div class="space-y-3" data-integration-guide>
          <p class="m-0 text-xs leading-relaxed text-slate-400">
            在 QGIS / ArcGIS / CesiumJS 或外部脚本中访问公开与私有 OGC、瓦片与 3D 服务时，请在请求头携带
            <code class="font-mono-code text-cyan-300">X-API-Key: &lt;你的密钥&gt;</code>。密钥明文仅在签发成功时展示一次，请先点击「签发密钥」获取并妥善保存。
          </p>

          <div class="apikey-guide-callout" data-guide-scope-note>
            <div class="apikey-guide-callout__head">
              <NIcon size="15"><ShieldCheckmarkOutline /></NIcon>
              <span>公开图层默认放行，私有图层按需勾选授权</span>
            </div>
            <p class="apikey-guide-callout__text">
              调用
              <code class="font-mono-code">GET /api/v1/open/layers</code>
              并携带
              <code class="font-mono-code">X-API-Key</code>
              请求头时，默认返回全部公开服务，并叠加该密钥已授权的私有服务；支持用
              <code class="font-mono-code">folderId</code>
              与
              <code class="font-mono-code">includeSubfolders</code>
              筛选。如果密钥本身有效但没有访问某个私有服务的权限，请求该服务会被拒绝并返回
              <code class="font-mono-code">403</code>。
            </p>
            <div class="apikey-guide-code">
              <NButton
                size="tiny"
                quaternary
                aria-label="复制查看可访问服务的 curl 命令"
                class="apikey-guide-code__copy"
                @click="copyText(openLayersListExample, '查看可访问服务的 curl 命令已复制')"
              >
                <template #icon><NIcon><CopyOutline /></NIcon></template>
              </NButton>
              <pre>{{ openLayersListExample }}</pre>
            </div>
          </div>

          <NCollapse :default-expanded-names="['qgis']">
            <NCollapseItem title="QGIS 配置自定义请求头 X-API-Key" name="qgis">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>打开 QGIS → <code class="text-cyan-300">数据源管理器</code> → 选择 <code class="text-cyan-300">WMS/WMTS</code> 或 <code class="text-cyan-300">WFS</code> → 点击 <code class="text-cyan-300">新建</code>。</li>
                <li>填入服务 URL：<code class="font-mono-code bg-[#070d19] border border-cyan-500/20 text-cyan-200 px-1.5 py-0.5 rounded">{{ wmsBaseExample }}</code>。</li>
                <li>在「自定义请求头（Custom HTTP headers）」或认证配置中添加键值：</li>
                <li class="font-mono-code bg-[#070d19] border border-cyan-500/20 text-cyan-100 px-3 py-2 rounded list-none mt-1">
                  Header 名称: X-API-Key<br />
                  Header 取值: &lt;签发时获取的密钥&gt;
                </li>
              </ol>
            </NCollapseItem>

            <NCollapseItem title="查看可访问的服务（open/layers）" name="open-layers">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>不带筛选参数时，返回该密钥可访问的全部已发布服务（全部公开服务 + 已授权的私有服务）。</li>
                <li>
                  按文件夹筛选：在地址后加上
                  <code class="text-cyan-300">?folderId=文件夹ID</code>；默认包含其子文件夹，追加
                  <code class="text-cyan-300">&amp;includeSubfolders=false</code>
                  时只看该文件夹直属的服务。
                </li>
                <li>
                  示例中的 <code class="text-cyan-300">&lt;文件夹ID&gt;</code> 请换成实际文件夹编号；可从
                  <code class="text-cyan-300">GET /api/v1/admin/api-keys/service-tree</code>
                  返回的 <code class="text-cyan-300">folders[].id</code> 查看。
                </li>
                <li>
                  公开服务默认返回；私有服务只有已授权且在筛选范围内才会返回；如果密钥本身有效但没有访问某个私有服务的权限，请求该服务会返回
                  <code class="text-cyan-300">403</code>。
                </li>
              </ol>
              <div class="apikey-guide-code mt-2">
                <NButton
                  size="tiny"
                  quaternary
                  aria-label="复制按文件夹筛选的 curl 命令"
                  class="apikey-guide-code__copy"
                  @click="copyText(openLayersFolderExample, '按文件夹筛选的 curl 命令已复制')"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
                <pre>{{ openLayersFolderExample }}</pre>
              </div>
            </NCollapseItem>

            <NCollapseItem title="按目录浏览服务（open/catalog）" name="open-catalog">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>
                  用于在外部系统中发现可调用的服务，请求头
                  <code class="text-cyan-300">X-API-Key</code>
                  必填。与
                  <code class="text-cyan-300">open/layers</code>
                  一样，默认包含全部公开服务，并叠加该密钥已授权的私有服务。
                </li>
                <li>
                  <code class="text-cyan-300">mode=tree</code>（默认）按文件夹树返回，结果在
                  <code class="text-cyan-300">folders</code>
                  与
                  <code class="text-cyan-300">uncategorizedServices</code>
                  中；
                  <code class="text-cyan-300">mode=flat</code>
                  只返回平铺的
                  <code class="text-cyan-300">services</code>
                  列表，方便调用方自行整理。
                </li>
                <li>
                  支持分页与筛选：<code class="text-cyan-300">page</code>（默认 1）、
                  <code class="text-cyan-300">size</code>（默认 20，最大 50）、
                  <code class="text-cyan-300">folderId</code>、
                  <code class="text-cyan-300">includeSubfolders</code>（默认包含子文件夹）、
                  <code class="text-cyan-300">serviceType</code>、
                  <code class="text-cyan-300">keyword</code>（按服务名称或标识搜索）。
                </li>
                <li>
                  返回结果包含
                  <code class="text-cyan-300">total</code>、
                  <code class="text-cyan-300">hasMore</code>
                  与单页上限
                  <code class="text-cyan-300">maxSize</code>；当
                  <code class="text-cyan-300">hasMore=false</code>
                  时表示已到最后一页。
                </li>
              </ol>
              <div class="apikey-guide-code mt-2">
                <NButton
                  size="tiny"
                  quaternary
                  aria-label="复制按目录浏览服务的 curl 命令"
                  class="apikey-guide-code__copy"
                  @click="copyText(openCatalogTreeExample, '按目录浏览服务的 curl 命令已复制')"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
                <pre>{{ openCatalogTreeExample }}</pre>
              </div>
              <div class="apikey-guide-code mt-2">
                <NButton
                  size="tiny"
                  quaternary
                  aria-label="复制平铺服务列表的 curl 命令"
                  class="apikey-guide-code__copy"
                  @click="copyText(openCatalogFlatExample, '平铺服务列表的 curl 命令已复制')"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
                <pre>{{ openCatalogFlatExample }}</pre>
              </div>
            </NCollapseItem>

            <NCollapseItem title="ArcGIS Pro 添加自定义请求头" name="arcgis">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>在「插入 → 连接 → 新建 WMS 服务器」中输入服务 URL：<code class="font-mono-code text-cyan-300">{{ wmsBaseExample }}</code>。</li>
                <li>展开「自定义请求参数」，新增请求头 <code class="text-cyan-300">X-API-Key</code> 并填入完整密钥。</li>
              </ol>
            </NCollapseItem>

            <NCollapseItem title="CesiumJS 携带 X-API-Key 加载 3D Tiles / Terrain" name="cesium">
              <div class="relative bg-[#070d19] border border-cyan-500/20 text-cyan-100 px-3 py-2.5 rounded font-mono-code text-xs">
                <NButton
                  size="tiny"
                  quaternary
                  aria-label="复制 Cesium 示例代码"
                  class="!absolute top-2 right-2 !text-slate-300"
                  @click="copyText(cesiumExample, 'Cesium 示例代码已复制')"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
                <pre class="m-0 pr-8 overflow-auto whitespace-pre-wrap">{{ cesiumExample }}</pre>
              </div>
            </NCollapseItem>

            <NCollapseItem title="MVT 矢量瓦片（MapLibre / OpenLayers / QGIS）" name="mvt">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>MVT 服务地址格式为 <code class="font-mono-code text-cyan-300">/mvt/{slug}/&#123;z&#125;/&#123;x&#125;/&#123;y&#125;.pbf?v=&#123;styleVersion&#125;</code>（协议版本 <code class="text-cyan-300">MVT 1.0</code>）。</li>
                <li>地图引擎/客户端发起的每个瓦片请求都需携带请求头 <code class="text-cyan-300">X-API-Key: &lt;你的密钥&gt;</code>；浏览器端 MapLibre 可通过 `transformRequest` 注入，QGIS 可在图层自定义请求头中配置。</li>
                <li>私有 MVT 图层需使用后端的矢量切片端点；如地图服务尚未启用 MVT 端点，请先确认 gis-map-server 已升级到 v1.5。</li>
              </ol>
            </NCollapseItem>

            <NCollapseItem title="命令行 curl 验证示例" name="curl">
              <div class="flex items-center justify-between gap-2 bg-[#070d19] border border-cyan-500/20 text-cyan-100 px-3 py-2 rounded font-mono-code text-xs">
                <span class="break-all">{{ curlExample }}</span>
                <NButton
                  size="tiny"
                  quaternary
                  aria-label="复制 curl 命令"
                  class="!text-slate-300 shrink-0"
                  @click="copyText(curlExample, 'curl 命令已复制')"
                >
                  <template #icon><NIcon><CopyOutline /></NIcon></template>
                </NButton>
              </div>
            </NCollapseItem>
          </NCollapse>
        </div>
      </NDrawerContent>
    </NDrawer>

    <!-- 签发 / 编辑 API Key Modal -->
    <NModal
      v-model:show="formModalShow"
      preset="card"
      :title="modalTitle"
      class="w-[680px] max-w-[96vw]"
      :mask-closable="!saving"
      :closable="!saving"
      :close-on-esc="!saving"
    >
      <div
        class="apikey-form-body"
        data-apikey-form-modal
        :data-apikey-modal-mode="modalMode"
      >
        <div v-if="!formReady" class="apikey-detail-state" data-apikey-detail-state>
          <Transition name="gis-disclosure" mode="out-in">
            <div v-if="detailLoading" key="detail-loading" class="flex items-center gap-2">
              <NSpin size="small" />
              <span>正在读取密钥信息…</span>
            </div>
            <NAlert
              v-else-if="detailError"
              key="detail-error"
              type="error"
              :bordered="false"
              title="读取密钥信息失败"
            >
              <div class="apikey-detail-error">
                <span>{{ detailError }}</span>
                <NButton
                  size="tiny"
                  secondary
                  type="primary"
                  data-apikey-detail-retry
                  @click="retryKeyDetail"
                >
                  重试
                </NButton>
              </div>
            </NAlert>
          </Transition>
        </div>

        <NForm v-else label-placement="top" data-apikey-form>
          <Transition name="gis-disclosure">
            <NAlert
              v-if="formError"
              type="error"
              :bordered="false"
              class="mb-3"
              data-apikey-form-error
              role="alert"
            >
              {{ formError }}
            </NAlert>
          </Transition>

          <NFormItem label="密钥名称" required>
            <NInput
              v-model:value="form.name"
              :maxlength="120"
              show-count
              placeholder="例如：QGIS 桌面端只读密钥"
              :disabled="saving"
              data-apikey-name
            />
          </NFormItem>

          <NFormItem label="权限作用域 scopes" required>
            <NSelect
              v-model:value="form.scopes"
              multiple
              tag
              :options="scopeOptions"
              :disabled="saving"
              placeholder="请选择权限作用域"
              data-apikey-scopes
            />
          </NFormItem>

          <NFormItem label="过期时间（可选，不填则永不过期）">
            <NDatePicker
              v-model:value="form.expiresAtTs"
              type="datetime"
              clearable
              class="w-full"
              placeholder="选择过期时间"
              :disabled="saving"
              data-apikey-expires
            />
          </NFormItem>

          <NFormItem label="授权服务范围" required>
            <div class="apikey-scope" data-apikey-scope>
              <div class="apikey-scope__top">
                <NRadioGroup
                  :value="form.scopeMode"
                  :disabled="saving"
                  @update:value="handleScopeModeChange"
                >
                  <NRadioButton value="specified" data-scope-mode="specified">
                    指定服务/文件夹
                  </NRadioButton>
                  <NRadioButton value="all" data-scope-mode="all">
                    全部服务
                  </NRadioButton>
                </NRadioGroup>
                <span class="apikey-scope__summary" data-apikey-scope-count>
                  {{ scopeCountLabel }}
                </span>
              </div>

              <p class="apikey-scope__desc">{{ scopeModeDescription }}</p>

              <template v-if="form.scopeMode === 'specified'">
                <div class="apikey-scope__subhead">
                  <span>勾选文件夹后，其下现有和以后新增的服务都会自动包含。</span>
                  <NButton
                    v-if="hasScopeSelection"
                    text
                    size="tiny"
                    type="primary"
                    :disabled="saving"
                    data-apikey-scope-clear
                    @click="clearScopeSelection"
                  >
                    清空已选
                  </NButton>
                </div>

                <ApiKeyScopeTree
                  :tree="serviceTree"
                  :folder-ids="form.folderIds"
                  :layer-ids="form.layerIds"
                  :loading="treeLoading"
                  :error="treeError"
                  :disabled="saving"
                  @change="handleScopeChange"
                  @retry="retryServiceTree"
                />
              </template>

              <div v-else class="apikey-all-scope" data-apikey-all-scope>
                <NIcon size="17"><ShieldCheckmarkOutline /></NIcon>
                <div class="min-w-0">
                  <div class="apikey-all-scope__title">全部已发布服务</div>
                  <div class="apikey-all-scope__desc">
                    保存后，该密钥可以访问全部已发布服务；以后新增的服务也会自动包含，无需再次修改密钥。
                  </div>
                  <div v-if="treeError && !treeLoading" class="apikey-all-scope__meta">
                    服务数量暂时没统计出来，不影响保存。
                    <NButton
                      text
                      size="tiny"
                      type="primary"
                      :disabled="saving"
                      data-apikey-tree-retry
                      @click="retryServiceTree"
                    >
                      重新统计
                    </NButton>
                  </div>
                </div>
              </div>
            </div>
          </NFormItem>
        </NForm>
      </div>

      <template #footer>
        <NSpace justify="end">
          <NButton :disabled="saving" @click="formModalShow = false">取消</NButton>
          <NButton
            type="primary"
            :loading="saving"
            :disabled="submitDisabled"
            data-apikey-submit
            @click="handleSave"
          >
            {{ modalMode === 'create' ? '立即签发' : '保存修改' }}
          </NButton>
        </NSpace>
      </template>
    </NModal>

    <!-- One-time PlainKey Display Modal -->
    <NModal
      v-model:show="plainKeyModalShow"
      preset="card"
      title="密钥签发成功（仅本次展示）"
      class="w-[520px] max-w-[95vw]"
      :mask-closable="false"
    >
      <div v-if="createdKeyInfo" class="space-y-4">
        <NAlert type="warning" title="请立即保存您的明文密钥">
          <div class="text-xs leading-relaxed">
            出于安全考虑，系统仅存储密钥哈希，<strong>关闭此弹窗后将无法再次查看完整明文</strong>。
          </div>
        </NAlert>

        <div class="space-y-1.5">
          <div class="text-xs text-slate-400">密钥名称：{{ createdKeyInfo.name }}</div>
          <div class="text-xs text-slate-400" data-created-key-scope>
            授权范围：{{ createdKeyScopeText }}
          </div>
          <div
            class="flex items-center justify-between gap-3 p-3 rounded-lg bg-[#070d19] border border-emerald-500/35 text-emerald-300 font-mono-code text-xs break-all"
          >
            <div class="flex items-center gap-2 min-w-0">
              <NIcon size="16" class="shrink-0"><KeyOutline /></NIcon>
              <span class="select-all">{{ createdKeyInfo.plainKey }}</span>
            </div>
            <NButton
              size="tiny"
              type="primary"
              class="shrink-0"
              @click="copyText(createdKeyInfo.plainKey, '密钥已复制')"
            >
              <template #icon><NIcon><CopyOutline /></NIcon></template>
              复制
            </NButton>
          </div>
        </div>
      </div>

      <template #footer>
        <NSpace justify="end">
          <NButton type="primary" @click="plainKeyModalShow = false">我已妥善保存，关闭弹窗</NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
.apikey-form-body {
  max-height: min(calc(100vh - 160px), 720px);
  overflow-y: auto;
  overflow-x: hidden;
  margin-right: -6px;
  padding-right: 6px;
  scrollbar-width: thin;
}

.apikey-form-body :deep(.n-form-item) {
  margin-bottom: 14px;
}

.apikey-form-body :deep(.n-form-item:last-child) {
  margin-bottom: 0;
}

.apikey-detail-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 180px;
  color: var(--gis-text-secondary);
  font-size: 12.5px;
}

.apikey-detail-state :deep(.n-alert) {
  width: 100%;
}

.apikey-detail-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
}

.apikey-scope {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  min-width: 0;
}

.apikey-scope__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.apikey-scope__summary {
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.apikey-scope__desc {
  margin: 0;
  color: var(--gis-text-muted);
  font-size: 11.5px;
  line-height: 1.6;
}

.apikey-scope__subhead {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.55;
}

.apikey-scope__subhead .n-button {
  flex: none;
}

.apikey-all-scope {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
}

.apikey-all-scope > .n-icon {
  flex: none;
  margin-top: 1px;
  color: var(--gis-accent);
}

.apikey-all-scope__title {
  color: var(--gis-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.apikey-all-scope__desc {
  margin-top: 2px;
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  line-height: 1.6;
}

.apikey-all-scope__meta {
  margin-top: 4px;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.6;
}

.apikey-guide-callout {
  padding: 11px 12px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: var(--gis-card-elevated);
}

.apikey-guide-callout__head {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--gis-text);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}

.apikey-guide-callout__head .n-icon {
  flex: none;
  color: var(--gis-accent);
}

.apikey-guide-callout__text {
  margin: 6px 0 8px;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.7;
}

.apikey-guide-callout__text code {
  padding: 1px 5px;
  border: 1px solid var(--gis-border);
  border-radius: 5px;
  background: var(--gis-card);
  color: var(--gis-accent);
  font-size: 11px;
  white-space: nowrap;
}

.apikey-guide-code {
  position: relative;
  padding: 10px 38px 10px 12px;
  border: 1px solid rgba(34, 211, 238, 0.2);
  border-radius: 8px;
  background: #070d19;
  color: #a5f3fc;
}

.apikey-guide-code pre {
  margin: 0;
  overflow: auto;
  font-family: 'JetBrains Mono', 'Cascadia Code', ui-monospace, monospace;
  font-size: 11.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-all;
}

.apikey-guide-code__copy {
  position: absolute !important;
  top: 6px;
  right: 6px;
  color: #94a3b8 !important;
}

@media (max-width: 480px) {
  .apikey-form-body {
    padding-right: 2px;
    margin-right: -2px;
  }
}
</style>
