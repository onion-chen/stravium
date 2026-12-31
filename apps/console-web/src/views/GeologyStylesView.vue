<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import {
  NAlert,
  NButton,
  NCard,
  NIcon,
  NInput,
  NPagination,
  NSelect,
  NSkeleton,
  NTag,
} from 'naive-ui'
import {
  AddOutline,
  CheckmarkCircleOutline,
  CloudOfflineOutline,
  CloudUploadOutline,
  ColorPaletteOutline,
  CopyOutline,
  CreateOutline,
  ExpandOutline,
  EyeOutline,
  ImagesOutline,
  LayersOutline,
  LockClosedOutline,
  RefreshOutline,
  SearchOutline,
  SparklesOutline,
  StarOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import {
  cloneGeologyScheme,
  deleteGeologyScheme,
  deleteGeologyTexture,
  listGeologySchemes,
  listGeologyTextures,
  setDefaultGeologyScheme,
} from '@/api/geology'
import EmptyState from '@/components/EmptyState.vue'
import KineticNumber from '@/components/kinetic/KineticNumber.vue'
import SpotlightCard from '@/components/kinetic/SpotlightCard.vue'
import GeologySchemeEditor from '@/components/geology/GeologySchemeEditor.vue'
import GeologySchemePreview from '@/components/geology/GeologySchemePreview.vue'
import GeologySchemeViewer from '@/components/geology/GeologySchemeViewer.vue'
import GeologyTextureModal from '@/components/geology/GeologyTextureModal.vue'
import GeologyTextureSurface from '@/components/geology/GeologyTextureSurface.vue'
import GeologyTextureViewer from '@/components/geology/GeologyTextureViewer.vue'
import {
  appendCacheBust,
  formatUvScale,
  getErrorMessage,
  inputAttrs,
  lithologySelectOptions,
  lithologyZh,
  schemeFillSummary,
  TEXTURE_TYPE_OPTIONS,
  textureTypeLabel,
} from '@/components/geology/geologyStyleUi'
import { ApiError } from '@/types/api'
import type { GeologyScheme, GeologyTexture, GeologyTextureType } from '@/types/geology'
import { dialog, message } from '@/utils/discrete'
import { formatDateTime } from '@/utils/format'
import { makeGeologyTextureMap } from '@/utils/geology'

type TabKey = 'schemes' | 'textures'

const TAB_ORDER: TabKey[] = ['schemes', 'textures']

/* -------------------------------------------------------------------------- */
/* 页签与刷新                                                                   */
/* -------------------------------------------------------------------------- */

const activeTab = ref<TabKey>('schemes')
const schemesTabRef = ref<HTMLButtonElement | null>(null)
const texturesTabRef = ref<HTMLButtonElement | null>(null)

function activateTab(tab: TabKey) {
  activeTab.value = tab
}

function handleTabKeydown(event: KeyboardEvent, current: TabKey) {
  let next: TabKey | null = null
  const index = TAB_ORDER.indexOf(current)
  if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
    next = TAB_ORDER[(index + 1) % TAB_ORDER.length] ?? null
  } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
    next = TAB_ORDER[(index - 1 + TAB_ORDER.length) % TAB_ORDER.length] ?? null
  } else if (event.key === 'Home') {
    next = TAB_ORDER[0] ?? null
  } else if (event.key === 'End') {
    next = TAB_ORDER[TAB_ORDER.length - 1] ?? null
  }
  if (!next) return
  event.preventDefault()
  const target = next
  activateTab(target)
  void nextTick(() => {
    ;(target === 'schemes' ? schemesTabRef.value : texturesTabRef.value)?.focus()
  })
}

/* -------------------------------------------------------------------------- */
/* 配色方案状态                                                                 */
/* -------------------------------------------------------------------------- */

const schemes = ref<GeologyScheme[]>([])
const schemesLoading = ref(false)
const schemesLoaded = ref(false)
const schemesError = ref('')
let schemeSeq = 0

async function loadSchemes(): Promise<void> {
  const seq = ++schemeSeq
  schemesLoading.value = true
  try {
    const list = await listGeologySchemes()
    if (seq !== schemeSeq) return
    schemes.value = Array.isArray(list) ? list : []
    schemesError.value = ''
  } catch (error) {
    if (seq !== schemeSeq) return
    schemesError.value = getErrorMessage(error, '加载配色方案失败，请检查网络或服务状态后重试')
  } finally {
    if (seq === schemeSeq) {
      schemesLoading.value = false
      schemesLoaded.value = true
    }
  }
}

const builtinSchemeCount = computed(() => schemes.value.filter((item) => item.isBuiltin).length)
const customSchemeCount = computed(() => schemes.value.filter((item) => !item.isBuiltin).length)
const defaultScheme = computed(() => schemes.value.find((item) => item.isDefault) ?? null)
const totalRuleCount = computed(() =>
  schemes.value.reduce((sum, item) => sum + (item.rules?.length ?? 0), 0),
)

/* -------------------------------------------------------------------------- */
/* 贴图库状态                                                                   */
/* -------------------------------------------------------------------------- */

const textures = ref<GeologyTexture[]>([])
const texturesLoading = ref(false)
const texturesLoaded = ref(false)
const texturesError = ref('')
const textureTotal = ref(0)
let textureSeq = 0
let fetchTimer: number | null = null
let pendingRevealTextureId: number | null = null

const query = reactive<{
  page: number
  size: number
  q: string
  lithologyCode: string | null
  textureType: GeologyTextureType | null
}>({
  page: 1,
  size: 24,
  q: '',
  lithologyCode: null,
  textureType: null,
})

/** 更新替换文件后，给 previewUrl 追加版本参数，避免浏览器继续展示旧图缓存。 */
const textureBust = ref<Record<number, number>>({})

const displayTextures = computed<GeologyTexture[]>(() =>
  textures.value.map((texture) => {
    const version = textureBust.value[texture.id]
    if (!version || !texture.previewUrl) return texture
    return { ...texture, previewUrl: appendCacheBust(texture.previewUrl, version) }
  }),
)

const texturesById = computed(() => makeGeologyTextureMap(displayTextures.value))
const textureLithologyExtras = computed(() =>
  displayTextures.value.map((texture) => texture.lithologyCode),
)

const totalPages = computed(() => Math.max(1, Math.ceil(textureTotal.value / query.size)))
const hasActiveFilters = computed(() =>
  Boolean(query.q.trim() || query.lithologyCode || query.textureType),
)

const lithologyFilterOptions = computed(() =>
  lithologySelectOptions([
    ...displayTextures.value.map((texture) => texture.lithologyCode),
    query.lithologyCode,
  ]),
)

function cancelScheduledFetch() {
  if (fetchTimer !== null) {
    window.clearTimeout(fetchTimer)
    fetchTimer = null
  }
}

function scheduleFetch(delay = 0) {
  if (fetchTimer !== null) window.clearTimeout(fetchTimer)
  fetchTimer = window.setTimeout(() => {
    fetchTimer = null
    void fetchTextures()
  }, delay)
}

async function fetchTextures(): Promise<void> {
  cancelScheduledFetch()
  const seq = ++textureSeq
  texturesLoading.value = true
  try {
    const res = await listGeologyTextures({
      page: query.page,
      size: query.size,
      q: query.q.trim() || undefined,
      lithologyCode: query.lithologyCode || undefined,
      textureType: query.textureType || undefined,
    })
    if (seq !== textureSeq) return
    textures.value = Array.isArray(res.list) ? res.list : []
    textureTotal.value = Number.isFinite(Number(res.total)) ? Number(res.total) : textures.value.length
    texturesError.value = ''
    texturesLoaded.value = true

    // 新增贴图通常排在自定义列表末尾：当前页找不到时自动跳到最后一页（筛选态除外）。
    if (pendingRevealTextureId !== null) {
      const revealId = pendingRevealTextureId
      pendingRevealTextureId = null
      const found = textures.value.some((texture) => texture.id === revealId)
      if (!found && !hasActiveFilters.value && textureTotal.value > 0) {
        const lastPage = Math.max(1, Math.ceil(textureTotal.value / query.size))
        if (lastPage > query.page) {
          query.page = lastPage
          scheduleFetch(0)
          return
        }
      }
    }

    // 页码越界（例如删除当前页最后一条 / 数据缩减）时回到最后一页。
    if (textures.value.length === 0 && query.page > 1 && textureTotal.value > 0) {
      const lastPage = Math.max(1, Math.ceil(textureTotal.value / query.size))
      if (lastPage !== query.page) {
        query.page = lastPage
        scheduleFetch(0)
      }
    }
  } catch (error) {
    if (seq !== textureSeq) return
    texturesError.value = getErrorMessage(error, '加载贴图库失败，请检查网络或服务状态后重试')
    texturesLoaded.value = true
  } finally {
    if (seq === textureSeq) texturesLoading.value = false
  }
}

function handleSearchInput(value: string) {
  query.q = value
  query.page = 1
  scheduleFetch(value.trim() ? 300 : 0)
}

function handleSearchEnter() {
  query.page = 1
  scheduleFetch(0)
}

function handleLithologyFilterChange(value: unknown) {
  query.lithologyCode = typeof value === 'string' && value.trim() ? value : null
  query.page = 1
  scheduleFetch(0)
}

function handleTypeFilterChange(value: unknown) {
  query.textureType = value === 'color_texture' || value === 'pattern_mask' ? value : null
  query.page = 1
  scheduleFetch(0)
}

function resetFilters() {
  query.q = ''
  query.lithologyCode = null
  query.textureType = null
  query.page = 1
  scheduleFetch(0)
}

function handlePageChange(page: number) {
  if (page === query.page) return
  query.page = page
  scheduleFetch(0)
}

function handlePageSizeChange(size: number) {
  if (size === query.size) return
  query.size = size
  query.page = 1
  scheduleFetch(0)
}

const activeLoading = computed(() =>
  activeTab.value === 'schemes' ? schemesLoading.value : texturesLoading.value,
)

function handleRefresh() {
  if (activeTab.value === 'schemes') void loadSchemes()
  else void fetchTextures()
}

/* -------------------------------------------------------------------------- */
/* 文案 / 统计                                                                  */
/* -------------------------------------------------------------------------- */

const schemeCountText = computed(() => {
  if (schemesLoaded.value) return String(schemes.value.length)
  return schemesLoading.value ? '…' : '—'
})

const textureCountText = computed(() => {
  if (texturesLoaded.value) return String(textureTotal.value)
  return texturesLoading.value ? '…' : '—'
})

const rulesCountText = computed(() => {
  if (schemesLoaded.value) return String(totalRuleCount.value)
  return schemesLoading.value ? '…' : '—'
})

const defaultSchemeName = computed(() => {
  if (defaultScheme.value) return defaultScheme.value.name
  if (schemesLoaded.value) return '未设置'
  return schemesLoading.value ? '加载中…' : '—'
})

const defaultSchemeSub = computed(() => {
  if (defaultScheme.value) {
    return defaultScheme.value.isBuiltin ? '内置方案 · 新建地质图层首选' : '自定义方案 · 新建地质图层首选'
  }
  if (schemesLoaded.value) return '可在方案卡片上设为默认'
  return '租户默认配色方案'
})

const schemesTabCount = computed(() => {
  if (schemesLoaded.value) return String(schemes.value.length)
  return schemesLoading.value ? '…' : '—'
})

const texturesTabCount = computed(() => {
  if (texturesLoaded.value) return String(textureTotal.value)
  return texturesLoading.value ? '…' : '—'
})

/* -------------------------------------------------------------------------- */
/* 配色方案操作                                                                 */
/* -------------------------------------------------------------------------- */

const actionBusy = ref<string | null>(null)

function isActionBlocked(key: string): boolean {
  return Boolean(actionBusy.value) && actionBusy.value !== key
}

const schemeViewerShow = ref(false)
const viewerScheme = ref<GeologyScheme | null>(null)

function openSchemeViewer(scheme: GeologyScheme) {
  viewerScheme.value = scheme
  schemeViewerShow.value = true
}

const editorShow = ref(false)
const editorScheme = ref<GeologyScheme | null>(null)

function openCreateScheme() {
  editorScheme.value = null
  editorShow.value = true
}

function openEditScheme(scheme: GeologyScheme) {
  if (scheme.isBuiltin) {
    message.warning('系统内置配色方案禁止修改，请先复制派生为自定义方案')
    return
  }
  editorScheme.value = scheme
  editorShow.value = true
}

async function cloneScheme(scheme: GeologyScheme) {
  if (actionBusy.value) return
  actionBusy.value = `clone:${scheme.id}`
  try {
    const copy = await cloneGeologyScheme(scheme.id)
    editorScheme.value = copy
    editorShow.value = true
    message.success(`已复制派生「${copy.name}」，可继续编辑后保存`)
    void loadSchemes()
  } catch (error) {
    if (!(error instanceof ApiError)) {
      message.error(getErrorMessage(error, '复制派生失败，请稍后重试'))
    }
  } finally {
    actionBusy.value = null
  }
}

async function setDefaultScheme(scheme: GeologyScheme) {
  if (scheme.isDefault || actionBusy.value) return
  actionBusy.value = `default:${scheme.id}`
  try {
    const updated = await setDefaultGeologyScheme(scheme.id)
    message.success(`已将「${updated.name || scheme.name}」设为默认方案`)
    await loadSchemes()
  } catch (error) {
    if (!(error instanceof ApiError)) {
      message.error(getErrorMessage(error, '设为默认失败，请稍后重试'))
    }
  } finally {
    actionBusy.value = null
  }
}

function confirmDeleteScheme(scheme: GeologyScheme) {
  if (scheme.isBuiltin) {
    message.warning('系统内置配色方案禁止删除')
    return
  }
  dialog.warning({
    title: '删除配色方案',
    content: scheme.isDefault
      ? `「${scheme.name}」当前为默认方案，删除后租户将没有默认方案，新建地质图层可能无法自动选用配色。确认删除？此操作不可恢复。`
      : `确定删除自定义配色方案「${scheme.name}」吗？删除后不可恢复。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      try {
        await deleteGeologyScheme(scheme.id)
        message.success(`配色方案「${scheme.name}」已删除`)
        await loadSchemes()
        return true
      } catch (error) {
        if (!(error instanceof ApiError)) {
          message.error(getErrorMessage(error, '删除方案失败，请稍后重试'))
        }
        return false
      }
    },
  })
}

async function handleSchemeSaved(saved: GeologyScheme) {
  const wasEdit = editorScheme.value !== null
  editorShow.value = false
  editorScheme.value = null
  message.success(wasEdit ? `配色方案「${saved.name}」已更新` : `配色方案「${saved.name}」已创建`)
  await loadSchemes()
}

/* -------------------------------------------------------------------------- */
/* 贴图库操作                                                                   */
/* -------------------------------------------------------------------------- */

const textureViewerShow = ref(false)
const viewerTexture = ref<GeologyTexture | null>(null)

function openTextureViewer(texture: GeologyTexture) {
  viewerTexture.value = texture
  textureViewerShow.value = true
}

const textureModalShow = ref(false)
const textureModalTarget = ref<GeologyTexture | null>(null)

function openCreateTexture() {
  textureModalTarget.value = null
  textureModalShow.value = true
}

function openEditTexture(texture: GeologyTexture) {
  if (texture.isBuiltin) {
    message.warning('系统内置贴图禁止修改')
    return
  }
  textureModalTarget.value = texture
  textureModalShow.value = true
}

async function handleTextureSaved(saved: GeologyTexture, meta: { replacedFile: boolean }) {
  const wasEdit = textureModalTarget.value !== null
  if (meta.replacedFile) {
    textureBust.value = { ...textureBust.value, [saved.id]: Date.now() }
  }
  textureModalShow.value = false
  textureModalTarget.value = null
  if (!wasEdit) pendingRevealTextureId = saved.id
  message.success(wasEdit ? `贴图「${saved.name}」已更新` : `贴图「${saved.name}」已上传`)
  await fetchTextures()
}

function confirmDeleteTexture(texture: GeologyTexture) {
  if (texture.isBuiltin) {
    message.warning('系统内置贴图禁止删除')
    return
  }
  dialog.warning({
    title: '删除贴图素材',
    content: `确定删除自定义贴图「${texture.name}（${texture.code}）」吗？引用该贴图的规则将在渲染时自动回退为规则底色，此操作不可恢复。`,
    positiveText: '确认删除',
    negativeText: '取消',
    positiveButtonProps: { type: 'error' },
    onPositiveClick: async () => {
      try {
        await deleteGeologyTexture(texture.id)
        message.success(`贴图「${texture.name}」已删除`)
        if (textures.value.length === 1 && query.page > 1) query.page -= 1
        await fetchTextures()
        return true
      } catch (error) {
        if (!(error instanceof ApiError)) {
          message.error(getErrorMessage(error, '删除贴图失败，请稍后重试'))
        }
        return false
      }
    },
  })
}

/* -------------------------------------------------------------------------- */
/* 生命周期                                                                     */
/* -------------------------------------------------------------------------- */

onMounted(() => {
  void Promise.all([loadSchemes(), fetchTextures()])
})

onBeforeUnmount(() => {
  cancelScheduledFetch()
})
</script>

<template>
  <div
    class="geology-styles-page"
    data-geology-styles-page
    :data-geology-active-tab="activeTab"
  >
    <!-- Hero -->
    <NCard
      size="small"
      class="hud-card geo-hero gis-stagger-item overflow-hidden"
      style="--stagger-index: 0"
      content-style="padding: 0;"
      data-geology-hero
    >
      <div class="gis-energy-line absolute top-0 left-0 right-0 z-10 pointer-events-none" aria-hidden="true" />
      <div class="geo-hero__bg" aria-hidden="true" />
      <div class="geo-hero__inner">
        <div class="geo-hero__top">
          <div class="geo-hero__intro">
            <div class="geo-hero__eyebrow">
              <span class="geo-hero__pulse" aria-hidden="true" />
              <NIcon size="13"><SparklesOutline /></NIcon>
              <span>GEOLOGY STYLE LIBRARY</span>
              <span class="geo-hero__sep">//</span>
              <span>v1.10</span>
            </div>
            <h2 class="geo-hero__title">地质配色与贴图</h2>
            <p class="geo-hero__desc">
              统一管理地层配色方案与岩性贴图素材。方案规则按「地层编码 → 岩性编码 → 关键词」顺序匹配，同级取首条命中；贴图缺失、加载失败或未配置时自动回退规则底色，纯色模式不依赖贴图，内置方案与贴图只读保护。
            </p>
          </div>
          <div class="geo-hero__actions">
            <NButton
              secondary
              :loading="activeLoading"
              data-geology-refresh
              :aria-label="activeTab === 'schemes' ? '刷新配色方案列表' : '刷新贴图库'"
              @click="handleRefresh"
            >
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              {{ activeTab === 'schemes' ? '刷新配色方案' : '刷新贴图库' }}
            </NButton>
          </div>
        </div>

        <div class="geo-stats" data-geology-stats>
          <SpotlightCard class="geo-stat gis-stagger-item" style="--stagger-index: 0">
            <div class="geo-stat__inner">
              <div class="geo-stat__icon" aria-hidden="true">
                <NIcon size="17"><LayersOutline /></NIcon>
              </div>
              <div class="geo-stat__body">
                <div class="geo-stat__k">配色方案</div>
                <div class="geo-stat__v">
                  <KineticNumber v-if="schemesLoaded" :value="schemes.length" />
                  <template v-else>{{ schemeCountText }}</template>
                  <span class="geo-stat__unit">套</span>
                </div>
                <div class="geo-stat__sub">
                  内置 {{ schemesLoaded ? builtinSchemeCount : '—' }} · 自定义
                  {{ schemesLoaded ? customSchemeCount : '—' }}
                </div>
              </div>
            </div>
          </SpotlightCard>

          <SpotlightCard class="geo-stat gis-stagger-item" style="--stagger-index: 1" accent="rgba(16, 185, 129, 0.16)">
            <div class="geo-stat__inner">
              <div class="geo-stat__icon" aria-hidden="true">
                <NIcon size="17"><StarOutline /></NIcon>
              </div>
              <div class="geo-stat__body">
                <div class="geo-stat__k">
                  <span class="geo-stat__dot" aria-hidden="true" />
                  当前默认方案
                </div>
                <div class="geo-stat__v geo-stat__v--name" :title="defaultSchemeName">
                  {{ defaultSchemeName }}
                </div>
                <div class="geo-stat__sub">{{ defaultSchemeSub }}</div>
              </div>
            </div>
          </SpotlightCard>

          <SpotlightCard class="geo-stat gis-stagger-item" style="--stagger-index: 2" accent="rgba(56, 189, 248, 0.16)">
            <div class="geo-stat__inner">
              <div class="geo-stat__icon" aria-hidden="true">
                <NIcon size="17"><ImagesOutline /></NIcon>
              </div>
              <div class="geo-stat__body">
                <div class="geo-stat__k">贴图素材</div>
                <div class="geo-stat__v">
                  <KineticNumber v-if="texturesLoaded" :value="textureTotal" />
                  <template v-else>{{ textureCountText }}</template>
                  <span class="geo-stat__unit">张</span>
                </div>
                <div class="geo-stat__sub">
                  {{ hasActiveFilters ? '当前为筛选结果' : '内置花纹 + 自定义素材' }}
                </div>
              </div>
            </div>
          </SpotlightCard>

          <SpotlightCard class="geo-stat gis-stagger-item" style="--stagger-index: 3" accent="rgba(129, 140, 248, 0.16)">
            <div class="geo-stat__inner">
              <div class="geo-stat__icon" aria-hidden="true">
                <NIcon size="17"><ColorPaletteOutline /></NIcon>
              </div>
              <div class="geo-stat__body">
                <div class="geo-stat__k">规则条目</div>
                <div class="geo-stat__v">
                  <KineticNumber v-if="schemesLoaded" :value="totalRuleCount" />
                  <template v-else>{{ rulesCountText }}</template>
                  <span class="geo-stat__unit">条</span>
                </div>
                <div class="geo-stat__sub">跨全部方案的匹配规则总数</div>
              </div>
            </div>
          </SpotlightCard>
        </div>

        <div class="geo-tabs" role="tablist" aria-label="地质样式管理">
          <button
            id="geology-tab-schemes"
            ref="schemesTabRef"
            type="button"
            role="tab"
            class="geo-tab"
            :class="{ 'is-active': activeTab === 'schemes' }"
            :aria-selected="activeTab === 'schemes' ? 'true' : 'false'"
            aria-controls="geology-panel-schemes"
            :tabindex="activeTab === 'schemes' ? 0 : -1"
            data-geology-tab="schemes"
            data-styles-tab="schemes"
            @click="activateTab('schemes')"
            @keydown="handleTabKeydown($event, 'schemes')"
          >
            <span class="geo-tab__icon" aria-hidden="true">
              <NIcon size="18"><ColorPaletteOutline /></NIcon>
            </span>
            <span class="geo-tab__text">
              <span class="geo-tab__label">配色方案</span>
              <span class="geo-tab__desc">纯色 / 成品贴图 / 底色+花纹规则</span>
            </span>
            <span class="geo-tab__count" data-tab-count="schemes">{{ schemesTabCount }}</span>
          </button>

          <button
            id="geology-tab-textures"
            ref="texturesTabRef"
            type="button"
            role="tab"
            class="geo-tab"
            :class="{ 'is-active': activeTab === 'textures' }"
            :aria-selected="activeTab === 'textures' ? 'true' : 'false'"
            aria-controls="geology-panel-textures"
            :tabindex="activeTab === 'textures' ? 0 : -1"
            data-geology-tab="textures"
            data-styles-tab="textures"
            @click="activateTab('textures')"
            @keydown="handleTabKeydown($event, 'textures')"
          >
            <span class="geo-tab__icon" aria-hidden="true">
              <NIcon size="18"><ImagesOutline /></NIcon>
            </span>
            <span class="geo-tab__text">
              <span class="geo-tab__label">贴图库</span>
              <span class="geo-tab__desc">内置花纹蒙版 / 成品贴图 / SVG 花纹</span>
            </span>
            <span class="geo-tab__count" data-tab-count="textures">{{ texturesTabCount }}</span>
          </button>
        </div>
      </div>
    </NCard>

    <!-- ================= 配色方案面板 ================= -->
    <Transition name="gis-tab-fade">
      <section
        v-show="activeTab === 'schemes'"
        id="geology-panel-schemes"
        role="tabpanel"
        aria-labelledby="geology-tab-schemes"
        class="geo-panel"
        data-geology-panel="schemes"
      >
      <NCard size="small" class="hud-card geo-toolbar-card" content-style="padding: 12px 14px;">
        <div class="geo-toolbar">
          <div class="geo-toolbar__lead">
            <div class="geo-toolbar__title-row">
              <h3 class="geo-toolbar__title">配色方案库</h3>
              <span class="geo-pill" data-scheme-count>{{ schemes.length }} 套</span>
              <span class="geo-toolbar__meta">内置 {{ builtinSchemeCount }} · 自定义 {{ customSchemeCount }}</span>
            </div>
            <p class="geo-toolbar__hint">
              规则按 地层编码 → 岩性编码 → 关键词 顺序匹配；内置方案只读，仅可查看、复制派生或设为默认；自定义方案可编辑、复制派生、设为默认或删除。
            </p>
          </div>
          <div class="geo-toolbar__actions">
            <NButton
              secondary
              :loading="schemesLoading"
              aria-label="刷新配色方案列表"
              data-scheme-refresh
              @click="loadSchemes"
            >
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              刷新
            </NButton>
            <NButton type="primary" class="kinetic-sheen" data-open-scheme-editor @click="openCreateScheme">
              <template #icon><NIcon><AddOutline /></NIcon></template>
              新建方案
            </NButton>
          </div>
        </div>
      </NCard>

      <!-- 首次加载骨架屏 -->
      <div
        v-if="schemesLoading && schemes.length === 0"
        class="geo-scheme-grid"
        data-scheme-loading
        data-scheme-list-loading
        aria-busy="true"
        role="status"
      >
        <span class="sr-only">正在加载配色方案…</span>
        <div v-for="n in 4" :key="n" class="hud-card geo-scheme-card geo-skeleton-card">
          <NSkeleton text style="width: 34%" />
          <NSkeleton text style="width: 62%; height: 20px" />
          <NSkeleton text :repeat="2" />
          <NSkeleton height="78px" :sharp="false" />
          <NSkeleton text style="width: 72%; height: 26px" />
        </div>
      </div>

      <!-- 加载失败 -->
      <div
        v-else-if="schemesError && schemes.length === 0"
        class="hud-card geo-state-card"
        data-scheme-error
        data-scheme-list-error
        role="alert"
      >
        <div class="geo-state">
          <div class="geo-state__icon geo-state__icon--error" aria-hidden="true">
            <NIcon size="26"><CloudOfflineOutline /></NIcon>
          </div>
          <div class="geo-state__title">配色方案加载失败</div>
          <div class="geo-state__msg">{{ schemesError }}</div>
          <div class="geo-state__actions">
            <NButton
              type="primary"
              secondary
              :loading="schemesLoading"
              data-scheme-retry
              @click="loadSchemes"
            >
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              重新加载
            </NButton>
          </div>
        </div>
      </div>

      <!-- 空态 -->
      <div
        v-else-if="schemesLoaded && schemes.length === 0"
        class="hud-card geo-state-card"
        data-scheme-empty
      >
        <div class="geo-empty">
          <EmptyState
            text="暂无配色方案"
            hint="当前租户下还没有可用方案；可新建自定义方案，内置方案通常由系统初始化"
          />
          <NButton
            type="primary"
            secondary
            data-open-scheme-editor-empty
            @click="openCreateScheme"
          >
            <template #icon><NIcon><AddOutline /></NIcon></template>
            新建方案
          </NButton>
        </div>
      </div>

      <template v-else-if="schemes.length > 0">
        <NAlert
          v-if="schemesError"
          type="error"
          :bordered="false"
          data-scheme-refresh-error
          role="alert"
        >
          <div class="geo-inline-error">
            <span class="geo-inline-error__text">刷新配色方案失败：{{ schemesError }}</span>
            <NButton size="tiny" secondary :loading="schemesLoading" data-scheme-retry @click="loadSchemes">
              重试
            </NButton>
          </div>
        </NAlert>

        <div
          class="geo-scheme-grid"
          :class="{ 'is-refreshing': schemesLoading }"
          data-scheme-list
          :aria-busy="schemesLoading ? 'true' : 'false'"
        >
          <article
            v-for="(scheme, index) in schemes"
            :key="scheme.id"
            class="hud-card hud-card-hover geo-scheme-card gis-stagger-item"
            :style="{ '--stagger-index': Math.min(index, 6) }"
            data-scheme-row
            data-scheme-card
            :data-scheme-id="scheme.id"
            :data-scheme-name="scheme.name"
            :data-scheme-builtin="scheme.isBuiltin ? 'true' : 'false'"
            :data-scheme-default="scheme.isDefault ? 'true' : 'false'"
            :aria-label="`配色方案 ${scheme.name}`"
          >
            <div class="scheme-card__top">
              <div class="scheme-card__head">
                <div class="scheme-card__eyebrow">
                  <span>SCHEME · {{ String(index + 1).padStart(2, '0') }}</span>
                  <span class="scheme-card__id">#{{ scheme.id }}</span>
                </div>
                <button
                  type="button"
                  class="scheme-card__name"
                  :title="`查看方案 ${scheme.name}`"
                  data-scheme-name-btn
                  @click="openSchemeViewer(scheme)"
                >
                  {{ scheme.name }}
                </button>
                <div class="scheme-card__tags">
                  <NTag v-if="scheme.isBuiltin" size="small" type="info" :bordered="false" data-scheme-tag="builtin">
                    <template #icon><NIcon><LockClosedOutline /></NIcon></template>
                    系统内置
                  </NTag>
                  <NTag v-else size="small" :bordered="false" data-scheme-tag="custom">自定义</NTag>
                  <NTag
                    v-if="scheme.isDefault"
                    size="small"
                    type="success"
                    :bordered="false"
                    data-scheme-tag="default"
                  >
                    <template #icon><NIcon><StarOutline /></NIcon></template>
                    默认
                  </NTag>
                </div>
              </div>
              <div class="scheme-card__meta">
                <span class="scheme-card__meta-item">
                  <span class="scheme-card__meta-k">规则</span>
                  <span class="scheme-card__meta-v">{{ scheme.rules.length }} 条</span>
                </span>
                <span class="scheme-card__meta-item">
                  <span class="scheme-card__meta-k">更新</span>
                  <span class="scheme-card__meta-v">{{ formatDateTime(scheme.updatedAt || scheme.createdAt) }}</span>
                </span>
              </div>
            </div>

            <p class="scheme-card__desc" :class="{ 'is-empty': !scheme.description }">
              {{ scheme.description || '该方案暂无描述。' }}
            </p>

            <div class="scheme-card__preview">
              <div class="scheme-card__preview-head">
                <span class="scheme-card__preview-title">规则色块预览</span>
                <span class="scheme-card__preview-sub">{{ schemeFillSummary(scheme.rules) }}</span>
              </div>
              <GeologySchemePreview
                :rules="scheme.rules"
                :textures-by-id="texturesById"
                :max="24"
              />
            </div>

            <div v-if="scheme.isBuiltin" class="scheme-card__lock" :data-scheme-builtin-hint="scheme.id">
              <NIcon size="13"><LockClosedOutline /></NIcon>
              <span>系统内置方案禁止修改/删除；可「复制派生」为自定义方案后再编辑。</span>
            </div>

            <div class="scheme-card__actions">
              <NButton
                size="small"
                secondary
                type="primary"
                data-scheme-action="view"
                data-scheme-view
                :aria-label="`查看方案 ${scheme.name}`"
                @click="openSchemeViewer(scheme)"
              >
                <template #icon><NIcon><EyeOutline /></NIcon></template>
                查看
              </NButton>
              <NButton
                v-if="!scheme.isBuiltin"
                size="small"
                secondary
                data-scheme-action="edit"
                data-scheme-edit
                :aria-label="`编辑方案 ${scheme.name}`"
                :disabled="Boolean(actionBusy)"
                @click="openEditScheme(scheme)"
              >
                <template #icon><NIcon><CreateOutline /></NIcon></template>
                编辑
              </NButton>
              <NButton
                size="small"
                secondary
                data-scheme-action="clone"
                data-scheme-clone
                :aria-label="`复制派生方案 ${scheme.name}`"
                :loading="actionBusy === `clone:${scheme.id}`"
                :disabled="isActionBlocked(`clone:${scheme.id}`)"
                @click="cloneScheme(scheme)"
              >
                <template #icon><NIcon><CopyOutline /></NIcon></template>
                复制派生
              </NButton>
              <NButton
                v-if="!scheme.isDefault"
                size="small"
                secondary
                data-scheme-action="default"
                data-scheme-set-default
                :aria-label="`将方案 ${scheme.name} 设为默认`"
                :loading="actionBusy === `default:${scheme.id}`"
                :disabled="isActionBlocked(`default:${scheme.id}`)"
                @click="setDefaultScheme(scheme)"
              >
                <template #icon><NIcon><StarOutline /></NIcon></template>
                设为默认
              </NButton>
              <span
                v-else
                class="scheme-card__current-default"
                data-scheme-current-default
                aria-label="当前默认方案"
              >
                <NIcon size="14"><CheckmarkCircleOutline /></NIcon>
                当前默认
              </span>
              <NButton
                v-if="!scheme.isBuiltin"
                size="small"
                quaternary
                type="error"
                class="geo-action-delete"
                data-scheme-action="delete"
                data-scheme-delete
                :aria-label="`删除方案 ${scheme.name}`"
                :disabled="Boolean(actionBusy)"
                @click="confirmDeleteScheme(scheme)"
              >
                <template #icon><NIcon><TrashOutline /></NIcon></template>
                删除
              </NButton>
            </div>
          </article>
        </div>
      </template>
      </section>
    </Transition>

    <!-- ================= 贴图库面板 ================= -->
    <Transition name="gis-tab-fade">
      <section
        v-show="activeTab === 'textures'"
        id="geology-panel-textures"
        role="tabpanel"
        aria-labelledby="geology-tab-textures"
        class="geo-panel"
        data-geology-panel="textures"
      >
      <NCard size="small" class="hud-card geo-toolbar-card" content-style="padding: 12px 14px;">
        <div class="geo-toolbar">
          <div class="geo-toolbar__lead">
            <div class="geo-toolbar__title-row">
              <h3 class="geo-toolbar__title">贴图素材库</h3>
              <span class="geo-pill" data-texture-count>{{ textureTotal }} 张</span>
              <span v-if="hasActiveFilters" class="geo-filter-active">
                <span class="geo-filter-active__dot" aria-hidden="true" />
                筛选生效中
              </span>
              <span class="geo-toolbar__meta">内置 19 种岩性花纹 · SVG 蒙版</span>
            </div>
            <p class="geo-toolbar__hint">
              内置贴图只读（花纹蒙版，配合「底色+花纹」）；可上传自定义成品贴图或花纹蒙版，支持 png / webp / jpg / jpeg / svg 与 SVG 花纹片段，创建后编码不可修改。
            </p>
          </div>
          <div class="geo-toolbar__actions">
            <NButton
              secondary
              :loading="texturesLoading"
              aria-label="刷新贴图库"
              data-texture-refresh
              @click="fetchTextures"
            >
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              刷新
            </NButton>
            <NButton type="primary" class="kinetic-sheen" data-open-texture-modal data-texture-upload @click="openCreateTexture">
              <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
              上传贴图
            </NButton>
          </div>
        </div>

        <div class="geo-filters">
          <NInput
            class="geo-filter-search"
            :value="query.q"
            clearable
            placeholder="搜索贴图名称 / 编码"
            :input-props="inputAttrs({
              'data-texture-filter': 'q',
              'aria-label': '搜索贴图名称或编码',
              autocomplete: 'off',
            })"
            @update:value="handleSearchInput"
            @keydown.enter="handleSearchEnter"
          >
            <template #prefix><NIcon><SearchOutline /></NIcon></template>
          </NInput>

          <NSelect
            class="geo-filter-select"
            :value="query.lithologyCode"
            :options="lithologyFilterOptions"
            filterable
            tag
            clearable
            placeholder="岩性编码（可选或输入后回车）"
            data-texture-filter="lithology"
            :input-props="{ 'aria-label': '按岩性编码筛选' }"
            :menu-props="{ style: { maxWidth: 'min(380px, 92vw)' } }"
            @update:value="handleLithologyFilterChange"
          />

          <NSelect
            class="geo-filter-select geo-filter-select--narrow"
            :value="query.textureType"
            :options="TEXTURE_TYPE_OPTIONS"
            clearable
            placeholder="贴图类型"
            data-texture-filter="type"
            :input-props="{ 'aria-label': '按贴图类型筛选' }"
            :menu-props="{ style: { maxWidth: 'min(380px, 92vw)' } }"
            @update:value="handleTypeFilterChange"
          />

          <NButton
            secondary
            :disabled="!hasActiveFilters"
            data-texture-filter-reset
            @click="resetFilters"
          >
            <template #icon><NIcon><RefreshOutline /></NIcon></template>
            重置筛选
          </NButton>
        </div>
      </NCard>

      <!-- 首次加载骨架屏 -->
      <div
        v-if="texturesLoading && textures.length === 0"
        class="geo-texture-grid"
        data-texture-loading
        data-texture-list-loading
        aria-busy="true"
        role="status"
      >
        <span class="sr-only">正在加载贴图库…</span>
        <div v-for="n in 6" :key="n" class="hud-card geo-texture-card geo-skeleton-card">
          <NSkeleton height="136px" :sharp="false" />
          <div class="geo-skeleton-card__body">
            <NSkeleton text style="width: 58%" />
            <NSkeleton text style="width: 40%" />
            <NSkeleton text style="width: 84%" />
          </div>
          <NSkeleton text style="width: 52%; height: 26px" />
        </div>
      </div>

      <!-- 加载失败 -->
      <div
        v-else-if="texturesError && textures.length === 0"
        class="hud-card geo-state-card"
        data-texture-error
        data-texture-list-error
        role="alert"
      >
        <div class="geo-state">
          <div class="geo-state__icon geo-state__icon--error" aria-hidden="true">
            <NIcon size="26"><CloudOfflineOutline /></NIcon>
          </div>
          <div class="geo-state__title">贴图库加载失败</div>
          <div class="geo-state__msg">{{ texturesError }}</div>
          <div class="geo-state__actions">
            <NButton
              type="primary"
              secondary
              :loading="texturesLoading"
              data-texture-retry
              @click="fetchTextures"
            >
              <template #icon><NIcon><RefreshOutline /></NIcon></template>
              重新加载
            </NButton>
            <NButton v-if="hasActiveFilters" secondary data-texture-error-reset @click="resetFilters">
              重置筛选后重试
            </NButton>
          </div>
        </div>
      </div>

      <!-- 空态 -->
      <div
        v-else-if="texturesLoaded && textures.length === 0"
        class="hud-card geo-state-card"
        data-texture-empty
      >
        <div class="geo-empty">
          <template v-if="hasActiveFilters">
            <EmptyState
              text="没有符合条件的贴图"
              hint="可调整搜索关键词、岩性编码或贴图类型；也可以重置筛选查看全部素材"
            />
            <div class="geo-empty__actions">
              <NButton secondary data-texture-empty-reset @click="resetFilters">
                <template #icon><NIcon><RefreshOutline /></NIcon></template>
                重置筛选
              </NButton>
            </div>
          </template>
          <template v-else>
            <EmptyState
              text="贴图库暂无素材"
              hint="点击「上传贴图」添加自定义岩性花纹或成品贴图；内置花纹通常由系统初始化"
            />
            <div class="geo-empty__actions">
              <NButton type="primary" secondary data-open-texture-modal-empty @click="openCreateTexture">
                <template #icon><NIcon><CloudUploadOutline /></NIcon></template>
                上传贴图
              </NButton>
            </div>
          </template>
        </div>
      </div>

      <template v-else-if="textures.length > 0">
        <NAlert
          v-if="texturesError"
          type="error"
          :bordered="false"
          data-texture-refresh-error
          role="alert"
        >
          <div class="geo-inline-error">
            <span class="geo-inline-error__text">刷新贴图库失败：{{ texturesError }}</span>
            <NButton size="tiny" secondary :loading="texturesLoading" data-texture-retry @click="fetchTextures">
              重试
            </NButton>
          </div>
        </NAlert>

        <div
          class="geo-texture-grid"
          :class="{ 'is-refreshing': texturesLoading }"
          data-texture-list
          :aria-busy="texturesLoading ? 'true' : 'false'"
        >
          <article
            v-for="(texture, index) in displayTextures"
            :key="texture.id"
            class="hud-card hud-card-hover geo-texture-card gis-stagger-item"
            :style="{ '--stagger-index': Math.min(index, 6) }"
            data-texture-row
            data-texture-card
            :data-texture-id="texture.id"
            :data-texture-code="texture.code"
            :data-texture-builtin="texture.isBuiltin ? 'true' : 'false'"
            :data-texture-type="texture.textureType"
            :aria-label="`贴图 ${texture.name}`"
          >
            <div
              class="texture-card__thumb"
              role="button"
              tabindex="0"
              :aria-label="`查看贴图 ${texture.name} 大图`"
              @click="openTextureViewer(texture)"
              @keydown.enter.prevent="openTextureViewer(texture)"
              @keydown.space.prevent="openTextureViewer(texture)"
            >
              <GeologyTextureSurface
                :texture="texture"
                :alt="`${texture.name} 预览`"
                :tile-size="88"
              />
              <span class="texture-card__badge texture-card__badge--type">
                {{ textureTypeLabel(texture.textureType) }}
              </span>
              <span v-if="texture.isBuiltin" class="texture-card__badge texture-card__badge--builtin">
                <NIcon size="11"><LockClosedOutline /></NIcon>
                内置
              </span>
              <span class="texture-card__zoom" aria-hidden="true">
                <NIcon size="14"><ExpandOutline /></NIcon>
              </span>
            </div>

            <div class="texture-card__body">
              <h3 class="texture-card__name" :title="texture.name">{{ texture.name }}</h3>
              <div class="texture-card__code-row">
                <code class="texture-card__code">{{ texture.code }}</code>
                <NTag
                  size="tiny"
                  :bordered="false"
                  :type="texture.textureType === 'color_texture' ? 'info' : 'default'"
                >
                  {{ textureTypeLabel(texture.textureType) }} {{ texture.textureType }}
                </NTag>
              </div>
              <div class="texture-card__chips">
                <span class="geo-chip" data-texture-lithology>
                  <span class="geo-chip__k">岩性</span>
                  <code>{{ texture.lithologyCode }}</code>
                  <span
                    v-if="lithologyZh(texture.lithologyCode) !== texture.lithologyCode"
                    class="geo-chip__sub"
                  >
                    · {{ lithologyZh(texture.lithologyCode) }}
                  </span>
                </span>
                <span class="geo-chip">
                  <span class="geo-chip__k">UV</span>
                  <code>{{ formatUvScale(texture.defaultUvScale) }}</code>
                </span>
                <span class="geo-chip">
                  <span class="geo-chip__k">素材</span>
                  <span class="geo-chip__sub">
                    {{ texture.previewUrl || texture.objectKey ? '图片文件' : texture.svgPattern ? 'SVG 花纹' : '无可用素材' }}
                  </span>
                </span>
              </div>
              <div v-if="texture.createdAt" class="texture-card__created">
                创建于 {{ formatDateTime(texture.createdAt) }}
              </div>
            </div>

            <div class="texture-card__footer">
              <div
                v-if="texture.isBuiltin"
                class="texture-card__lock"
                data-texture-builtin-hint
              >
                <NIcon size="13"><LockClosedOutline /></NIcon>
                <span>系统内置贴图禁止修改/删除</span>
              </div>
              <div class="texture-card__actions">
                <NButton
                  size="small"
                  secondary
                  type="primary"
                  data-texture-action="view"
                  data-texture-view
                  :aria-label="`查看贴图 ${texture.name}`"
                  @click="openTextureViewer(texture)"
                >
                  <template #icon><NIcon><EyeOutline /></NIcon></template>
                  查看
                </NButton>
                <template v-if="!texture.isBuiltin">
                  <NButton
                    size="small"
                    secondary
                    data-texture-action="edit"
                    data-texture-edit
                    :aria-label="`编辑贴图 ${texture.name}`"
                    @click="openEditTexture(texture)"
                  >
                    <template #icon><NIcon><CreateOutline /></NIcon></template>
                    编辑
                  </NButton>
                  <NButton
                    size="small"
                    quaternary
                    type="error"
                    class="geo-action-delete"
                    data-texture-action="delete"
                    data-texture-delete
                    :aria-label="`删除贴图 ${texture.name}`"
                    @click="confirmDeleteTexture(texture)"
                  >
                    <template #icon><NIcon><TrashOutline /></NIcon></template>
                    删除
                  </NButton>
                </template>
              </div>
            </div>
          </article>
        </div>

        <div v-if="textureTotal > 0" class="hud-card geo-pagination-card" data-texture-pagination>
          <div class="geo-pagination-card__meta">
            <span>
              共 <strong data-texture-total>{{ textureTotal }}</strong> 张贴图 · 第
              {{ query.page }} / {{ totalPages }} 页
            </span>
            <span v-if="hasActiveFilters" class="geo-filter-active geo-filter-active--sm">
              <span class="geo-filter-active__dot" aria-hidden="true" />
              筛选生效中
            </span>
          </div>
          <NPagination
            :page="query.page"
            :page-size="query.size"
            :item-count="textureTotal"
            :page-sizes="[12, 24, 48, 96]"
            :page-slot="5"
            show-size-picker
            @update:page="handlePageChange"
            @update:page-size="handlePageSizeChange"
          />
        </div>
      </template>
      </section>
    </Transition>

    <!-- ================= 弹层 ================= -->
    <GeologySchemeViewer
      v-model:show="schemeViewerShow"
      :scheme="viewerScheme"
      :textures-by-id="texturesById"
    />
    <GeologyTextureViewer v-model:show="textureViewerShow" :texture="viewerTexture" />
    <GeologySchemeEditor
      v-model:show="editorShow"
      :scheme="editorScheme"
      :textures="displayTextures"
      @saved="handleSchemeSaved"
    />
    <GeologyTextureModal
      v-model:show="textureModalShow"
      :texture="textureModalTarget"
      :lithology-extras="textureLithologyExtras"
      @saved="handleTextureSaved"
    />
  </div>
</template>

<style scoped>
/* ========================================================================== */
/* 基础布局                                                                     */
/* ========================================================================== */
.geology-styles-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.geo-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

/* ========================================================================== */
/* Hero                                                                        */
/* ========================================================================== */
.geo-hero {
  position: relative;
  border-radius: 10px;
}

.geo-hero__bg {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  border-radius: 9px;
  pointer-events: none;
}

.geo-hero__bg::before {
  content: '';
  position: absolute;
  inset: 0;
  background:
    radial-gradient(ellipse 55% 130% at 92% -20%, rgba(34, 211, 238, 0.2), transparent 68%),
    radial-gradient(ellipse 42% 100% at 4% 130%, rgba(99, 102, 241, 0.14), transparent 72%);
}

.geo-hero__bg::after {
  content: '';
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(var(--gis-grid-line) 1px, transparent 1px),
    linear-gradient(90deg, var(--gis-grid-line) 1px, transparent 1px);
  background-size: 38px 38px;
  -webkit-mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0.95), transparent 92%);
  mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0.95), transparent 92%);
}

.geo-hero__inner {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  padding: 18px 20px 16px;
}

.geo-hero__top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 16px;
}

.geo-hero__intro {
  flex: 1 1 340px;
  min-width: 0;
}

.geo-hero__eyebrow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.geo-hero__pulse {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--gis-accent);
  box-shadow: 0 0 8px var(--gis-accent);
  animation: geo-pulse 2.4s ease-in-out infinite;
}

@keyframes geo-pulse {
  0%,
  100% {
    opacity: 0.45;
  }
  50% {
    opacity: 1;
  }
}

.geo-hero__sep {
  opacity: 0.45;
}

.geo-hero__title {
  margin: 7px 0 0;
  color: var(--gis-text);
  font-size: 24px;
  font-weight: 650;
  line-height: 1.25;
  letter-spacing: 0.01em;
}

.geo-hero__desc {
  max-width: 860px;
  margin: 6px 0 0;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.75;
}

.geo-hero__actions {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

/* 统计 */
.geo-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
}

.geo-stat {
  min-width: 0;
  border: 1px solid var(--gis-border);
  border-radius: 9px;
  background: var(--gis-card-elevated);
  transition:
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out);
}

.geo-stat:hover {
  border-color: var(--gis-border-strong);
}

.geo-stat__inner {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  min-width: 0;
  padding: 9px 10px;
}

.geo-stat__icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.geo-stat__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.geo-stat__k {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--gis-text-muted);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.04em;
}

.geo-stat__dot {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--gis-health-ok);
  box-shadow: 0 0 6px var(--gis-health-ok);
}

.geo-stat__v {
  overflow: hidden;
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 19px;
  font-weight: 600;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.geo-stat__v--name {
  padding-top: 1px;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.55;
}

.geo-stat__unit {
  margin-left: 3px;
  color: var(--gis-text-muted);
  font-family: inherit;
  font-size: 10px;
  font-weight: 400;
}

.geo-stat__sub {
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 页签 */
.geo-tabs {
  display: grid;
  grid-auto-columns: minmax(0, 1fr);
  grid-auto-flow: column;
  gap: 6px;
  margin-top: 14px;
  padding: 4px;
  border: 1px solid var(--gis-border);
  border-radius: 11px;
  background: var(--gis-card);
}

.geo-tab {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  padding: 7px 9px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--gis-text-secondary);
  font: inherit;
  text-align: left;
  cursor: pointer;
  appearance: none;
  transition:
    border-color 160ms ease,
    background-color 160ms ease,
    color 160ms ease,
    box-shadow 160ms ease;
}

.geo-tab:hover {
  border-color: var(--gis-border);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
}

.geo-tab:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.geo-tab.is-active {
  border-color: var(--gis-border-strong);
  background: var(--gis-accent-soft);
  color: var(--gis-text);
  box-shadow: inset 0 0 0 1px var(--gis-accent-soft);
}

.geo-tab__icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  transition: color 160ms ease, border-color 160ms ease, background-color 160ms ease;
}

.geo-tab.is-active .geo-tab__icon {
  border-color: var(--gis-border-strong);
  background: var(--gis-card);
  color: var(--gis-accent);
}

.geo-tab__text {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.geo-tab__label {
  color: inherit;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}

.geo-tab.is-active .geo-tab__label {
  color: var(--gis-accent);
}

.geo-tab__desc {
  overflow: hidden;
  color: var(--gis-text-muted);
  font-size: 10px;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.geo-tab__count {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 20px;
  padding: 0 7px;
  border: 1px solid var(--gis-border);
  border-radius: 999px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
}

.geo-tab.is-active .geo-tab__count {
  border-color: var(--gis-border-strong);
  background: var(--gis-card);
  color: var(--gis-accent);
}

/* ========================================================================== */
/* 工具栏 / 筛选                                                                */
/* ========================================================================== */
.geo-toolbar-card {
  border-radius: 10px;
}

.geo-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px 14px;
}

.geo-toolbar__lead {
  flex: 1 1 320px;
  min-width: 0;
}

.geo-toolbar__title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}

.geo-toolbar__title {
  margin: 0;
  color: var(--gis-text);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
}

.geo-pill {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border: 1px solid var(--gis-border-strong);
  border-radius: 999px;
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}

.geo-toolbar__meta {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
  line-height: 1.5;
}

.geo-toolbar__hint {
  margin: 4px 0 0;
  color: var(--gis-text-muted);
  font-size: 11px;
  line-height: 1.65;
}

.geo-toolbar__actions {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.geo-filter-active {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 20px;
  padding: 0 8px;
  border: 1px solid var(--gis-health-warn-border);
  border-radius: 999px;
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
  font-size: 10px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}

.geo-filter-active--sm {
  height: 19px;
}

.geo-filter-active__dot {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: currentColor;
}

.geo-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--gis-border);
}

.geo-filter-search {
  flex: 1 1 230px;
  width: auto;
  min-width: 0;
}

.geo-filter-select {
  flex: 0 1 214px;
  width: auto;
  min-width: 0;
}

.geo-filter-select--narrow {
  flex: 0 1 176px;
}

/* ========================================================================== */
/* 方案 / 贴图网格与卡片                                                        */
/* ========================================================================== */
.geo-scheme-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: stretch;
  transition: opacity 180ms ease;
}

.geo-scheme-grid.is-refreshing,
.geo-texture-grid.is-refreshing {
  opacity: 0.72;
}

.geo-texture-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: stretch;
  transition: opacity 180ms ease;
}

.geo-scheme-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  padding: 13px 14px 12px;
  border-radius: 10px;
  transition:
    border-color 200ms ease,
    box-shadow 200ms ease,
    transform 200ms ease;
}

.geo-scheme-card:not(.geo-skeleton-card):hover,
.geo-texture-card:not(.geo-skeleton-card):hover {
  transform: translateY(-1px);
}

@media (prefers-reduced-motion: reduce) {
  .geo-scheme-card,
  .geo-texture-card,
  .geo-stat,
  .geo-tab,
  .geo-tab__icon,
  .geo-scheme-grid,
  .geo-texture-grid,
  .geo-hero__pulse {
    transition: none;
    animation: none;
  }

  .geo-scheme-card:not(.geo-skeleton-card):hover,
  .geo-texture-card:not(.geo-skeleton-card):hover {
    transform: none;
  }
}

.scheme-card__top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 6px 12px;
}

.scheme-card__head {
  display: flex;
  flex: 1 1 220px;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.scheme-card__eyebrow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.scheme-card__id {
  color: var(--gis-text-muted);
  letter-spacing: 0.04em;
}

.scheme-card__name {
  align-self: flex-start;
  max-width: 100%;
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 3px;
  background: transparent;
  color: var(--gis-text);
  font-family: inherit;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.4;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
  appearance: none;
  transition: color 160ms ease;
}

.scheme-card__name:hover {
  color: var(--gis-accent);
}

.scheme-card__name:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.scheme-card__tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-top: 1px;
}

.scheme-card__meta {
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  padding-top: 1px;
}

.scheme-card__meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  line-height: 1.5;
  white-space: nowrap;
}

.scheme-card__meta-k {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  letter-spacing: 0.04em;
}

.scheme-card__meta-v {
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10.5px;
}

.scheme-card__desc {
  margin: 0;
  color: var(--gis-text-secondary);
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}

.scheme-card__desc.is-empty {
  color: var(--gis-text-muted);
}

.scheme-card__preview {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 9px 10px 10px;
  border: 1px solid var(--gis-border);
  border-radius: 9px;
  background: var(--gis-card-elevated);
}

.scheme-card__preview-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 2px 10px;
}

.scheme-card__preview-title {
  color: var(--gis-text-secondary);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.scheme-card__preview-sub {
  color: var(--gis-text-muted);
  font-size: 10px;
  line-height: 1.5;
}

.scheme-card__lock {
  display: flex;
  align-items: flex-start;
  gap: 5px;
  color: var(--gis-text-muted);
  font-size: 10.5px;
  line-height: 1.55;
}

.scheme-card__lock .n-icon {
  flex: none;
  margin-top: 2px;
  color: var(--gis-health-warn-text);
}

.scheme-card__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: auto;
  padding-top: 2px;
}

.geo-action-delete {
  margin-left: auto;
}

.scheme-card__current-default {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 9px;
  border: 1px dashed var(--gis-health-ok-border);
  border-radius: 6px;
  background: var(--gis-health-ok-bg);
  color: var(--gis-health-ok-text);
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}

/* ===== 贴图卡片 ===== */
.geo-texture-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  padding: 10px;
  border-radius: 10px;
  transition:
    border-color 200ms ease,
    box-shadow 200ms ease,
    transform 200ms ease;
}

.texture-card__thumb {
  position: relative;
  height: 136px;
  overflow: hidden;
  border: 1px solid var(--gis-border);
  border-radius: 8px;
  background-color: #ece6db;
  cursor: zoom-in;
  user-select: none;
}

.texture-card__thumb:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.texture-card__badge {
  position: absolute;
  top: 8px;
  left: 8px;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 21px;
  padding: 0 8px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  border-radius: 999px;
  background: rgba(8, 15, 29, 0.74);
  color: #e2e8f0;
  font-size: 10px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0.02em;
  white-space: nowrap;
  backdrop-filter: blur(6px);
  pointer-events: none;
}

.texture-card__badge--builtin {
  left: auto;
  right: 8px;
  border-color: rgba(251, 191, 36, 0.42);
  color: #fde68a;
}

.texture-card__zoom {
  position: absolute;
  right: 8px;
  bottom: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: 1px solid rgba(148, 163, 184, 0.3);
  border-radius: 6px;
  background: rgba(8, 15, 29, 0.72);
  color: #e2e8f0;
  opacity: 0.82;
  backdrop-filter: blur(6px);
  pointer-events: none;
  transition: opacity 160ms ease, background-color 160ms ease;
}

.texture-card__thumb:hover .texture-card__zoom,
.texture-card__thumb:focus-visible .texture-card__zoom {
  opacity: 1;
  background: rgba(8, 15, 29, 0.9);
}

.texture-card__body {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding: 0 2px;
}

.texture-card__name {
  margin: 0;
  overflow: hidden;
  color: var(--gis-text);
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.texture-card__code-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.texture-card__code {
  max-width: 100%;
  overflow: hidden;
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.texture-card__chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.geo-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid var(--gis-border);
  border-radius: 5px;
  background: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  font-size: 10px;
  line-height: 1.55;
}

.geo-chip code {
  color: var(--gis-text);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 10px;
}

.geo-chip__k {
  flex: none;
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9px;
  letter-spacing: 0.03em;
}

.geo-chip__sub {
  min-width: 0;
  color: var(--gis-text-muted);
  overflow-wrap: anywhere;
}

.texture-card__created {
  color: var(--gis-text-muted);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-size: 9.5px;
  line-height: 1.6;
}

.texture-card__footer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: auto;
  padding: 8px 2px 1px;
  border-top: 1px dashed var(--gis-border);
}

.texture-card__lock {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 4px 7px;
  border: 1px solid var(--gis-health-warn-border);
  border-radius: 6px;
  background: var(--gis-health-warn-bg);
  color: var(--gis-health-warn-text);
  font-size: 10px;
  line-height: 1.5;
}

.texture-card__lock .n-icon {
  flex: none;
}

.texture-card__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

/* ========================================================================== */
/* 骨架屏 / 错误态 / 空态 / 分页                                                */
/* ========================================================================== */
.geo-skeleton-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border-radius: 10px;
  pointer-events: none;
}

.geo-skeleton-card__body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 0 2px;
}

.geo-state-card {
  border-radius: 10px;
  padding: 6px 12px 16px;
}

.geo-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  padding: 18px 8px 6px;
  text-align: center;
}

.geo-state__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 52px;
  height: 52px;
  margin-bottom: 2px;
  border: 1px solid var(--gis-border);
  border-radius: 14px;
  background: var(--gis-card-elevated);
  color: var(--gis-accent);
}

.geo-state__icon--error {
  border-color: var(--gis-health-bad-border);
  background: var(--gis-health-bad-bg);
  color: var(--gis-health-bad-text);
}

.geo-state__title {
  color: var(--gis-text);
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.5;
}

.geo-state__msg {
  max-width: 520px;
  color: var(--gis-text-secondary);
  font-size: 11.5px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.geo-state__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.geo-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 4px 6px 2px;
}

.geo-empty__actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 2px;
}

.geo-inline-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
}

.geo-inline-error__text {
  flex: 1 1 220px;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.geo-pagination-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  padding: 9px 12px;
  border-radius: 10px;
}

.geo-pagination-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  color: var(--gis-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.geo-pagination-card__meta strong {
  color: var(--gis-accent);
  font-family: 'Fira Code', ui-monospace, monospace;
  font-weight: 600;
}

.geo-pagination-card :deep(.n-pagination) {
  flex-wrap: wrap;
  justify-content: flex-end;
  row-gap: 6px;
  margin-left: auto;
}

/* ========================================================================== */
/* 响应式                                                                       */
/* ========================================================================== */
@media (min-width: 640px) {
  .geo-texture-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 900px) {
  .geo-scheme-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 1024px) {
  .geo-stats {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (min-width: 1240px) {
  .geo-texture-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 700px) {
  .geo-hero__inner {
    padding: 14px 12px 12px;
  }

  .geo-hero__title {
    font-size: 21px;
  }

  .geo-hero__desc {
    font-size: 11.5px;
    line-height: 1.7;
  }

  .geo-hero__actions {
    width: 100%;
  }

  .geo-tabs {
    margin-top: 12px;
  }

  .geo-tab {
    gap: 7px;
    padding: 6px 7px;
  }

  .geo-tab__icon {
    width: 27px;
    height: 27px;
  }

  .geo-tab__desc {
    display: none;
  }

  .geo-tab__count {
    min-width: 22px;
    height: 19px;
    padding: 0 6px;
  }

  .geo-stat {
    gap: 7px;
    padding: 8px 8px;
  }

  .geo-stat__icon {
    width: 28px;
    height: 28px;
    border-radius: 7px;
  }

  .geo-stat__v {
    font-size: 17px;
  }

  .geo-stat__v--name {
    font-size: 12.5px;
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    white-space: normal;
    overflow: hidden;
    text-overflow: clip;
    line-height: 1.35;
  }

  .geo-stat__sub {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    white-space: normal;
    overflow: hidden;
    text-overflow: clip;
    line-height: 1.4;
  }

  .geo-scheme-card {
    padding: 12px 11px 11px;
  }

  .scheme-card__meta {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
    gap: 3px 12px;
    width: 100%;
    padding-top: 0;
  }

  .texture-card__thumb {
    height: 128px;
  }

  .geo-toolbar__actions {
    width: 100%;
  }

  .geo-toolbar__actions :deep(.n-button) {
    flex: 1 1 0;
  }

  .geo-filters {
    gap: 7px;
  }

  .geo-filter-search,
  .geo-filter-select,
  .geo-filter-select--narrow {
    flex: 1 1 100%;
    width: 100%;
  }

  .geo-pagination-card :deep(.n-pagination) {
    width: 100%;
    justify-content: flex-start;
    margin-left: 0;
  }
}

@media (max-width: 480px) {
  .geo-tab {
    gap: 6px;
    padding: 8px 9px;
  }

  .geo-tab__icon {
    display: none;
  }

  .geo-tab__count {
    margin-left: auto;
  }
}

@media (max-width: 380px) {
  .geo-stat__icon {
    display: none;
  }

  .scheme-card__actions :deep(.n-button),
  .texture-card__actions :deep(.n-button) {
    flex: 1 1 calc(50% - 3px);
  }

  .geo-action-delete {
    margin-left: 0;
  }
}
</style>
