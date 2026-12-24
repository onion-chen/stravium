<script setup lang="ts">
import { computed, h, onMounted, reactive, ref } from 'vue'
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
  NSelect,
  NSpace,
  NTag,
  type DataTableColumns,
} from 'naive-ui'
import {
  AddOutline,
  BookOutline,
  CopyOutline,
  KeyOutline,
  RefreshOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { createApiKey, listApiKeys, revokeApiKey } from '@/api/apiKeys'
import EmptyState from '@/components/EmptyState.vue'
import type { CreateApiKeyResponse, GisApiKey } from '@/types/domain'
import { dialog, message } from '@/utils/discrete'
import { copyText, formatDateTime, parseScopes } from '@/utils/format'

const loading = ref(false)
const items = ref<GisApiKey[]>([])

const createModalShow = ref(false)
const creating = ref(false)

const plainKeyModalShow = ref(false)
const createdKeyInfo = ref<CreateApiKeyResponse | null>(null)
// 客户端接入指引默认收起，点击「接入指引」后以抽屉按需查看
const guideDrawerShow = ref(false)

const form = reactive<{
  name: string
  scopes: string[]
  expiresAtTs: number | null
}>({
  name: '',
  scopes: ['ogc:read'],
  expiresAtTs: null,
})

const scopeOptions = [
    { label: 'ogc:read（WMS/WFS/MVT 与瓦片/3D 服务读取）', value: 'ogc:read' },
  { label: 'tiles:read（仅 XYZ 瓦片）', value: 'tiles:read' },
  { label: 'wfs:read（仅 WFS 矢量要素）', value: 'wfs:read' },
]

const wmsBaseExample = computed(() => `${window.location.origin}/ogc/wms`)

const cesiumExample = `const resource = new Cesium.Resource({
  url: '<serviceUrl>',
  headers: { 'X-API-Key': '<plainKey>' },
})
// 3D Tiles:
const tileset = await Cesium.Cesium3DTileset.fromUrl(resource)
// 地形 Quantized-Mesh:
const terrainProvider = await Cesium.CesiumTerrainProvider.fromUrl(resource)`

const columns: DataTableColumns<GisApiKey> = [
  {
    title: '名称',
    key: 'name',
    minWidth: 160,
    render: (row) => h('span', { class: 'font-medium text-slate-100' }, row.name),
  },
  {
    title: '密钥前缀 keyPrefix',
    key: 'keyPrefix',
    width: 170,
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
    minWidth: 180,
    render: (row) =>
      h(NSpace, { size: 4, wrap: true }, () =>
        parseScopes(row.scopes).map((s) =>
          h(NTag, { size: 'small', type: 'info', bordered: false, class: 'font-mono-code' }, () => s),
        ),
      ),
  },
  {
    title: '过期时间',
    key: 'expiresAt',
    width: 170,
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
    width: 90,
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
    width: 170,
    render: (row) => h('span', { class: 'font-mono-code text-xs text-slate-400' }, formatDateTime(row.createdAt)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 110,
    fixed: 'right',
    render: (row) =>
      row.revoked
        ? h('span', { class: 'text-xs text-slate-400' }, '—')
        : h(
            NButton,
            { size: 'tiny', secondary: true, type: 'error', onClick: () => confirmRevoke(row) },
            {
              icon: () => h(NIcon, null, { default: () => h(TrashOutline) }),
              default: () => '吊销',
            },
          ),
  },
]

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

function openCreateModal() {
  form.name = ''
  form.scopes = ['ogc:read']
  form.expiresAtTs = null
  createModalShow.value = true
}

async function handleCreate() {
  if (!form.name.trim()) {
    message.warning('请输入 API Key 名称')
    return
  }
  if (!form.scopes.length) {
    message.warning('请至少选择一个作用域 scope')
    return
  }
  creating.value = true
  try {
    const res = await createApiKey({
      name: form.name.trim(),
      scopes: form.scopes.join(','),
      expiresAt: form.expiresAtTs ? new Date(form.expiresAtTs).toISOString() : null,
    })
    createModalShow.value = false
    createdKeyInfo.value = res
    plainKeyModalShow.value = true
    await fetchList()
  } finally {
    creating.value = false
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
  () => `curl -H "X-API-Key: <你的 plainKey>" "${wmsBaseExample.value}?SERVICE=WMS&REQUEST=GetCapabilities"`,
)

onMounted(() => {
  void fetchList()
})
</script>

<template>
  <div class="space-y-4">
    <NCard size="small" class="hud-card" data-tour="apikeys-toolbar">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div class="text-sm font-semibold text-slate-100">访问密钥列表</div>
          <div class="text-xs text-slate-400 mt-0.5">
            用于 QGIS / ArcGIS / Cesium 或外部脚本访问私有 OGC / 瓦片 / 3D 服务；请求头配置见「接入指引」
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
          <NButton type="primary" data-tour="apikeys-create" @click="openCreateModal">
            <template #icon><NIcon><AddOutline /></NIcon></template>
            签发密钥
          </NButton>
        </NSpace>
      </div>
    </NCard>

    <NCard size="small" class="hud-card" data-tour="apikeys-list">
      <NDataTable
        :columns="columns"
        :data="items"
        :loading="loading"
        :bordered="false"
        :scroll-x="880"
        size="small"
      >
        <template #empty>
          <EmptyState text="暂无 API Key" hint="点击右上角「签发密钥」创建" />
        </template>
      </NDataTable>
    </NCard>

    <!-- 客户端接入指引 Drawer：默认关闭，点击「接入指引」后按需查看 -->
    <NDrawer v-model:show="guideDrawerShow" width="min(560px, 100vw)" placement="right">
      <NDrawerContent title="客户端接入指引（QGIS / ArcGIS / Cesium）" closable>
        <div class="space-y-3" data-integration-guide>
          <p class="m-0 text-xs leading-relaxed text-slate-400">
            在 QGIS / ArcGIS / CesiumJS 或外部脚本中访问私有 OGC、瓦片与 3D 服务时，请在请求头携带
            <code class="font-mono-code text-cyan-300">X-API-Key: &lt;plainKey&gt;</code>。密钥明文仅在签发成功时展示一次，请先点击「签发密钥」获取并妥善保存。
          </p>

          <NCollapse :default-expanded-names="['qgis']">
            <NCollapseItem title="QGIS 配置自定义请求头 X-API-Key" name="qgis">
              <ol class="m-0 pl-5 text-xs text-slate-300 space-y-1.5 leading-relaxed">
                <li>打开 QGIS → <code class="text-cyan-300">数据源管理器</code> → 选择 <code class="text-cyan-300">WMS/WMTS</code> 或 <code class="text-cyan-300">WFS</code> → 点击 <code class="text-cyan-300">新建</code>。</li>
                <li>填入服务 URL：<code class="font-mono-code bg-[#070d19] border border-cyan-500/20 text-cyan-200 px-1.5 py-0.5 rounded">{{ wmsBaseExample }}</code>。</li>
                <li>在「自定义请求头（Custom HTTP headers）」或认证配置中添加键值：</li>
                <li class="font-mono-code bg-[#070d19] border border-cyan-500/20 text-cyan-100 px-3 py-2 rounded list-none mt-1">
                  Header 名称: X-API-Key<br />
                  Header 取值: &lt;签发时获取的 plainKey&gt;
                </li>
              </ol>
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
                <li>地图引擎/客户端发起的每个瓦片请求都需携带请求头 <code class="text-cyan-300">X-API-Key: &lt;plainKey&gt;</code>；浏览器端 MapLibre 可通过 `transformRequest` 注入，QGIS 可在图层自定义请求头中配置。</li>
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

    <!-- Create API Key Modal -->
    <NModal
      v-model:show="createModalShow"
      preset="card"
      title="签发新 API Key"
      class="w-[480px] max-w-[95vw]"
    >
      <NForm label-placement="top">
        <NFormItem label="密钥名称" required>
          <NInput v-model:value="form.name" :maxlength="120" placeholder="例如：QGIS 桌面端只读密钥" />
        </NFormItem>

        <NFormItem label="权限作用域 scopes" required>
          <NSelect v-model:value="form.scopes" multiple tag :options="scopeOptions" />
        </NFormItem>

        <NFormItem label="过期时间（可选，不填则永不过期）">
          <NDatePicker
            v-model:value="form.expiresAtTs"
            type="datetime"
            clearable
            class="w-full"
            placeholder="选择过期时间"
          />
        </NFormItem>
      </NForm>

      <template #footer>
        <NSpace justify="end">
          <NButton @click="createModalShow = false">取消</NButton>
          <NButton type="primary" :loading="creating" @click="handleCreate">立即签发</NButton>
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
              @click="copyText(createdKeyInfo.plainKey, '明文 plainKey 已复制')"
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
