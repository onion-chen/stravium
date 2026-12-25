<script setup lang="ts">
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import {
  NButton,
  NIcon,
  NLayout,
  NLayoutContent,
  NLayoutHeader,
  NLayoutSider,
  NMenu,
  NPopover,
  NTag,
  type MenuOption,
} from 'naive-ui'
import {
  BookOutline,
  CloudUploadOutline,
  ColorPaletteOutline,
  CompassOutline,
  ConstructOutline,
  CubeOutline,
  EarthOutline,
  GlobeOutline,
  ImageOutline,
  KeyOutline,
  LayersOutline,
  LogOutOutline,
  MapOutline,
  MoonOutline,
  PersonCircleOutline,
  PlanetOutline,
  PrismOutline,
  PulseOutline,
  RefreshOutline,
  SpeedometerOutline,
  SunnyOutline,
} from '@vicons/ionicons5'
import PageGuideTour from '@/components/PageGuideTour.vue'
import TechAmbientCanvas from '@/components/kinetic/TechAmbientCanvas.vue'
import { serviceStateLabel, useServiceHealth } from '@/composables/useServiceHealth'
import { useTheme } from '@/composables/useTheme'
import { usePageGuide } from '@/composables/usePageGuide'
import {
  CONSOLE_GLOBAL_GUIDE_STEPS,
  resolveConsolePageGuide,
  type GuideStep,
} from '@/config/pageGuides'
import { useAuthStore } from '@/stores/auth'
import { DATASET_CATEGORY_PAGES, DATASET_CATEGORY_PAGE_LIST } from '@/utils/gisMeta'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isLight, toggleTheme } = useTheme()
const {
  services: serviceItems,
  aggregateHealth,
  badgeText,
  probing: healthProbing,
  lastCheckedLabel,
  refreshServiceHealth,
} = useServiceHealth()

/** 窄屏断点：视口宽度 ≤ 1024px 时自动折叠侧边栏（移动端 / 小窗） */
const NARROW_VIEWPORT_QUERY = '(max-width: 1024px)'
const narrowViewport =
  typeof window !== 'undefined' ? window.matchMedia(NARROW_VIEWPORT_QUERY) : null
const isNarrow = ref(narrowViewport?.matches ?? false)
/** 侧边栏折叠状态：窄屏默认折叠；用户仍可手动展开 / 收起 */
const collapsed = ref(isNarrow.value)
/** 侧边栏「数据集管理」子菜单展开状态：默认展开，点击父项可收起/展开 */
const expandedKeys = ref<string[]>(['/datasets', '/geo'])

function renderIcon(icon: typeof SpeedometerOutline) {
  return () => h(NIcon, null, { default: () => h(icon) })
}

/**
 * 侧栏菜单标签渲染函数：在文字节点上携带稳定 data-tour，供页面指引定位；
 * PageGuideTour 会通过 highlightFrom `.n-menu-item-content` 上溯到整行菜单项高亮。
 */
function renderMenuLabel(text: string, tour: string) {
  return () => h('span', { 'data-tour': tour, class: 'tour-menu-label' }, text)
}

/** 数据集分类图标：重力数据使用 PlanetOutline 星球图标（与重力数据集页头一致），任务中心仍用 PulseOutline */
function datasetCategoryIcon(category: string) {
  switch (category) {
    case 'vector':
      return MapOutline
    case 'imagery':
      return ImageOutline
    case 'terrain':
      return EarthOutline
    case 'gravity_field':
      return PlanetOutline
    case 'geology':
      return PrismOutline
    default:
      return CubeOutline
  }
}

const menuOptions: MenuOption[] = [
  {
    label: renderMenuLabel('工作台概览', 'menu-overview'),
    key: '/',
    icon: renderIcon(SpeedometerOutline),
  },
  {
    label: renderMenuLabel('数据集管理', 'menu-datasets'),
    key: '/datasets',
    icon: renderIcon(CloudUploadOutline),
    children: DATASET_CATEGORY_PAGE_LIST.map((page) => ({
      label: renderMenuLabel(page.menuLabel, `menu-dataset-${page.category}`),
      key: page.route,
      icon: renderIcon(datasetCategoryIcon(page.category)),
    })),
  },
  {
    label: renderMenuLabel('数据工坊', 'menu-processing'),
    key: '/processing',
    icon: renderIcon(ConstructOutline),
  },
  {
    label: renderMenuLabel('地质模型', 'menu-geology'),
    key: '/geo',
    icon: renderIcon(ColorPaletteOutline),
    children: [
      {
        label: renderMenuLabel('钻孔建模向导', 'menu-geology-modeling'),
        key: '/geo/modeling',
        icon: renderIcon(PrismOutline),
      },
      {
        label: renderMenuLabel('配色方案与贴图库', 'menu-geology-styles'),
        key: '/geo/styles',
        icon: renderIcon(ColorPaletteOutline),
      },
    ],
  },
  {
    label: renderMenuLabel('任务中心', 'menu-jobs'),
    key: '/jobs',
    icon: renderIcon(PulseOutline),
  },
  {
    label: renderMenuLabel('图层与样式', 'menu-layers'),
    key: '/layers',
    icon: renderIcon(LayersOutline),
  },
  {
    label: renderMenuLabel('API Key 管理', 'menu-api-keys'),
    key: '/api-keys',
    icon: renderIcon(KeyOutline),
  },
  {
    type: 'divider',
    key: 'divider-1',
  },
  {
    label: renderMenuLabel('公开图层浏览', 'menu-explore'),
    key: '/explore',
    icon: renderIcon(CompassOutline),
  },
]

const activeKey = computed(() => {
  const path = route.path
  if (DATASET_CATEGORY_PAGE_LIST.some((page) => page.route === path)) return path
  if (path.startsWith('/datasets')) return DATASET_CATEGORY_PAGES.vector.route
  if (path === '/geo/styles') return '/geo/styles'
  if (path.startsWith('/geo')) return '/geo/modeling'
  if (path.startsWith('/jobs')) return '/jobs'
  if (path.startsWith('/processing')) return '/processing'
  if (path.startsWith('/layers')) return '/layers'
  if (path.startsWith('/api-keys')) return '/api-keys'
  if (path.startsWith('/explore')) return '/explore'
  return '/'
})

const pageTitle = computed(() => {
  return (route.meta.title as string) || 'GIS 数据处理控制台'
})

/** 窄屏下收紧内容区内边距，避免 390px 视口出现横向挤压 */
const contentStyle = computed(() =>
  isNarrow.value
    ? 'padding: 16px 14px; min-height: 100%;'
    : 'padding: 20px 24px; min-height: 100%;',
)

/** 跨断点切换：进入窄屏自动折叠侧边栏，回到宽屏自动恢复展开 */
function handleNarrowViewportChange(event: MediaQueryListEvent) {
  isNarrow.value = event.matches
  collapsed.value = event.matches
}

watch(
  () => route.path,
  (path) => {
    if (path.startsWith('/datasets') && !expandedKeys.value.includes('/datasets')) {
      expandedKeys.value = [...expandedKeys.value, '/datasets']
    }
    if (path.startsWith('/geo') && !expandedKeys.value.includes('/geo')) {
      expandedKeys.value = [...expandedKeys.value, '/geo']
    }
  },
)

function handleMenuSelect(key: string) {
  if (key === '/explore') {
    window.open('/explore', '_blank', 'noopener,noreferrer')
    return
  }
  router.push(key)
}

const aggregateState = computed(() => {
  if (aggregateHealth.value === 'healthy') return 'online'
  if (aggregateHealth.value === 'degraded') return 'warning'
  if (aggregateHealth.value === 'offline') return 'offline'
  return 'checking'
})

const aggregateLabel = computed(() => {
  if (aggregateHealth.value === 'healthy') return '服务正常'
  if (aggregateHealth.value === 'degraded') return '部分离线'
  if (aggregateHealth.value === 'offline') return 'API OFFLINE'
  return '探测中…'
})

/* ---------------- v1.11 页面指引：全局入门 + 当前页重点操作 ---------------- */
const guideMenuOpen = ref(false)
const currentPageGuide = computed(() => resolveConsolePageGuide(route.path))

const {
  visible: globalGuideVisible,
  open: openGlobalGuide,
  close: closeGlobalGuide,
  complete: completeGlobalGuide,
  dismiss: dismissGlobalGuide,
  cancelAutoOpen: cancelGlobalAutoOpen,
} = usePageGuide('console', {
  autoOpen: true,
  autoOpenDelay: 700,
  onOpen: () => {
    guideMenuOpen.value = false
  },
})

const {
  visible: pageGuideVisible,
  open: openPageGuide,
  close: closePageGuide,
  complete: completePageGuide,
  dismiss: dismissPageGuide,
  cancelAutoOpen: cancelPageAutoOpen,
} = usePageGuide('console', {
  onOpen: () => {
    guideMenuOpen.value = false
  },
})

/**
 * 高亮前准备（PageGuideTour beforeLocate）：
 * 步骤可通过 reveal.sidebar 要求展开折叠侧栏，通过 reveal.expandedKeys 展开数据集/地质子菜单；
 * 窄屏（≤768px）由 PageGuideTour 回退居中卡片，无需展开侧栏干扰页面。
 */
async function prepareGuideStep(step: GuideStep): Promise<void> {
  const reveal = step.reveal
  if (!reveal) return
  if (typeof window !== 'undefined' && window.innerWidth <= 768) return
  let changed = false
  if (reveal.sidebar && collapsed.value) {
    collapsed.value = false
    changed = true
  }
  if (reveal.expandedKeys?.length) {
    const merged = new Set([...expandedKeys.value, ...reveal.expandedKeys])
    if (merged.size !== expandedKeys.value.length) {
      expandedKeys.value = Array.from(merged)
      changed = true
    }
  }
  if (changed) await nextTick()
}

/** 顶栏「页面指引」→ 重看全局入门指引（手动重看不受完成态限制） */
function handleOpenGlobalGuide(): void {
  guideMenuOpen.value = false
  if (pageGuideVisible.value) dismissPageGuide()
  cancelPageAutoOpen()
  openGlobalGuide()
}

/** 顶栏「页面指引」→ 当前页重点操作指引（仅当前路由有上下文指引时可用） */
function handleOpenPageGuide(): void {
  if (!currentPageGuide.value) return
  guideMenuOpen.value = false
  if (globalGuideVisible.value) dismissGlobalGuide()
  cancelGlobalAutoOpen()
  openPageGuide()
}

function handleLogout() {
  guideMenuOpen.value = false
  authStore.logout()
  router.replace('/login')
}

// 路由切换：关闭指引菜单；当前页上下文指针对应旧页面，被动收起且不写完成态
watch(
  () => route.path,
  () => {
    guideMenuOpen.value = false
    if (pageGuideVisible.value) dismissPageGuide()
  },
)

onMounted(() => {
  narrowViewport?.addEventListener('change', handleNarrowViewportChange)
  void refreshServiceHealth()
})

onBeforeUnmount(() => {
  narrowViewport?.removeEventListener('change', handleNarrowViewportChange)
})
</script>

<template>
  <NLayout has-sider class="h-full" :class="isLight ? 'bg-[#f4f7fb]' : 'bg-[#040711]'">
    <NLayoutSider
      bordered
      collapse-mode="width"
      :collapsed-width="64"
      :width="240"
      :collapsed="collapsed"
      show-trigger="bar"
      class="select-none relative"
      :class="isLight ? '!bg-white/85 backdrop-blur-xl' : '!bg-[#070d1c]/95 backdrop-blur-xl'"
      @collapse="collapsed = true"
      @expand="collapsed = false"
    >
      <div
        class="flex items-center gap-3 px-4 h-[62px] border-b cursor-pointer group relative"
        :class="isLight ? 'border-slate-200/80' : 'border-cyan-500/15'"
        @click="router.push('/')"
      >
        <div
          v-if="isLight"
          class="gis-orbit-ring flex items-center justify-center w-9 h-9 rounded-lg bg-gradient-to-br from-[#2563EB] to-[#06B6D4] text-white shrink-0 shadow-[0_6px_18px_-4px_rgba(37,99,235,0.45)] transition-[box-shadow,transform] duration-200 group-hover:scale-[1.05] group-hover:shadow-[0_8px_22px_-4px_rgba(37,99,235,0.58)]"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M12 2L3 7L12 12L21 7L12 2Z" stroke="#FFFFFF" stroke-width="2" stroke-linejoin="round" />
            <path d="M3 12L12 17L21 12" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M3 17L12 22L21 17" stroke="#CFFAFE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </div>
        <div
          v-else
          class="gis-orbit-ring flex items-center justify-center w-9 h-9 rounded-lg bg-cyan-500/12 border border-cyan-400/50 text-cyan-300 shrink-0 shadow-[0_0_20px_rgba(0,229,255,0.22)] transition-[box-shadow,transform] duration-200 group-hover:scale-[1.05] group-hover:shadow-[0_0_28px_rgba(0,229,255,0.45)]"
        >
          <NIcon size="20"><GlobeOutline /></NIcon>
        </div>
        <div v-if="!collapsed" class="overflow-hidden">
          <div
            class="text-[15px] font-bold font-display tracking-tight truncate flex items-center gap-1.5"
            :class="isLight ? 'text-slate-900' : 'text-slate-50'"
          >
            <span>GIS Console</span>
          </div>
          <div
            class="truncate font-mono-code tracking-[0.16em] uppercase text-[9.5px]"
            :class="isLight ? 'text-[#2563EB]/85' : 'text-cyan-400/85'"
          >
            Spatial Ops · Live
          </div>
        </div>
      </div>

      <NMenu
        class="mt-3 px-1"
        :value="activeKey"
        v-model:expanded-keys="expandedKeys"
        :collapsed="collapsed"
        :collapsed-width="64"
        :collapsed-icon-size="19"
        :options="menuOptions"
        @update:value="handleMenuSelect"
      />
    </NLayoutSider>

    <NLayout class="h-full flex flex-col relative">
      <NLayoutHeader
        bordered
        class="h-[62px] px-3 sm:px-6 flex items-center justify-between gap-2 sm:gap-3 backdrop-blur-xl shrink-0 relative z-20"
        :class="isLight ? '!bg-white/80' : '!bg-[#070d1c]/80'"
      >
        <div class="flex items-center gap-2.5 sm:gap-3 min-w-0 flex-1">
          <span
            class="w-1 h-5 rounded-full shrink-0"
            :class="
              isLight
                ? 'bg-gradient-to-b from-[#2563EB] via-[#0284C7] to-[#06B6D4] shadow-[0_0_10px_rgba(37,99,235,0.35)]'
                : 'bg-gradient-to-b from-cyan-300 via-cyan-400 to-indigo-400 shadow-[0_0_12px_rgba(0,229,255,0.75)]'
            "
          />
          <h1
            class="m-0 min-w-0 text-base font-semibold font-display tracking-tight truncate"
            :class="isLight ? 'text-slate-900' : 'text-slate-50'"
          >
            {{ pageTitle }}
          </h1>
        </div>

        <div
          class="flex items-center gap-1.5 sm:gap-2 md:gap-3.5 shrink-0"
          data-tour="topbar-actions"
        >
          <NPopover
            v-if="authStore.isAuthenticated"
            v-model:show="guideMenuOpen"
            trigger="click"
            placement="bottom-end"
            :width="296"
            :show-arrow="false"
            :style="{ maxWidth: 'calc(100vw - 24px)' }"
          >
            <template #trigger>
              <NButton
                size="small"
                secondary
                data-page-guide-trigger
                data-tour="topbar-guide"
                title="页面指引：重看全局入门指引或当前页重点操作"
                aria-label="页面指引"
                aria-haspopup="true"
                :aria-expanded="guideMenuOpen ? 'true' : 'false'"
              >
                <template #icon><NIcon><BookOutline /></NIcon></template>
                <span class="hidden sm:inline">页面指引</span>
              </NButton>
            </template>
            <div class="guide-menu" role="group" aria-label="页面指引选项">
              <div class="guide-menu__head">
                <div class="guide-menu__kicker font-mono-code">PAGE GUIDE</div>
                <div class="guide-menu__title">页面指引</div>
                <p class="guide-menu__desc">
                  跟随高亮逐步了解控制台；完成或关闭后刷新不再自动弹出，可随时从这里重看。
                </p>
              </div>
              <button
                type="button"
                class="guide-menu__item"
                data-guide-action="global"
                @click="handleOpenGlobalGuide"
              >
                <span class="guide-menu__icon" aria-hidden="true">
                  <NIcon size="16"><CompassOutline /></NIcon>
                </span>
                <span class="guide-menu__item-text">
                  <span class="guide-menu__item-title">重看全局入门指引</span>
                  <span class="guide-menu__item-sub">
                    工作台 → 六类数据集 → 工坊与建模 → 任务 → 图层 → 公开浏览 → 三服务探针 ·
                    {{ CONSOLE_GLOBAL_GUIDE_STEPS.length }} 步
                  </span>
                </span>
              </button>
              <button
                v-if="currentPageGuide"
                type="button"
                class="guide-menu__item"
                data-guide-action="page"
                @click="handleOpenPageGuide"
              >
                <span class="guide-menu__icon" aria-hidden="true">
                  <NIcon size="16"><LayersOutline /></NIcon>
                </span>
                <span class="guide-menu__item-text">
                  <span class="guide-menu__item-title">
                    当前页重点操作 · {{ currentPageGuide.title }}
                  </span>
                  <span class="guide-menu__item-sub">
                    {{ currentPageGuide.steps.length }} 步 · 只讲本页关键操作与入口
                  </span>
                </span>
              </button>
              <div v-else class="guide-menu__empty" role="note">
                当前页面暂无重点操作指引，可先重看全局入门指引。
              </div>
            </div>
          </NPopover>

          <NButton
            size="small"
            secondary
            data-tour="topbar-theme"
            :title="isLight ? '切换为深色主题' : '切换为白色主题'"
            :aria-label="isLight ? '切换为深色主题' : '切换为白色主题'"
            @click="toggleTheme"
          >
            <template #icon>
              <NIcon><component :is="isLight ? MoonOutline : SunnyOutline" /></NIcon>
            </template>
            <span class="hidden sm:inline">{{ isLight ? '深色主题' : '白色主题' }}</span>
          </NButton>

          <div class="hidden sm:block">
            <NPopover trigger="click" placement="bottom-end" :width="346" :show-arrow="false">
              <template #trigger>
                <button
                  type="button"
                  class="health-pill"
                  :class="[`health-pill--${aggregateHealth}`, { 'health-pill--probing': healthProbing }]"
                  data-tour="topbar-health"
                  :aria-label="`${badgeText}，点击查看三服务明细并重新探测`"
                  :aria-busy="healthProbing"
                  title="点击查看 API / GDAL / Mapnik 明细并重新探测 /api/v1/ping"
                  @click="refreshServiceHealth()"
                >
                  <span
                    class="health-pill__dot"
                    :class="{ 'sonar-dot': aggregateHealth === 'healthy' }"
                    aria-hidden="true"
                  />
                  <span>{{ badgeText }}</span>
                  <span class="health-pill__caret" aria-hidden="true">▾</span>
                </button>
              </template>
              <div class="space-y-3">
                <div class="flex items-start justify-between gap-2">
                  <div>
                    <div class="text-xs font-semibold text-slate-100">三服务连通性明细</div>
                    <div class="mt-0.5 font-mono-code text-[11px] text-slate-500">
                      GET /api/v1/ping · 单接口聚合探针
                    </div>
                  </div>
                  <span class="health-state shrink-0" :class="`is-${aggregateState}`">
                    <span class="health-state__dot" aria-hidden="true" />
                    {{ aggregateLabel }}
                  </span>
                </div>

                <div class="space-y-2">
                  <div v-for="item in serviceItems" :key="item.key" class="health-detail-item">
                    <div class="flex items-center justify-between gap-2">
                      <div class="flex min-w-0 items-center gap-2">
                        <span
                          class="health-detail-item__dot"
                          :class="`is-${item.state}`"
                          aria-hidden="true"
                        />
                        <span class="text-xs font-semibold text-slate-100">{{ item.label }}</span>
                        <span class="text-[11px] text-slate-400">（{{ item.role }}）</span>
                      </div>
                      <span class="health-state shrink-0" :class="`is-${item.state}`">
                        <span class="health-state__dot" aria-hidden="true" />
                        {{ serviceStateLabel(item.state) }}
                      </span>
                    </div>
                    <div
                      class="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono-code text-[11px] text-slate-400"
                    >
                      <span>
                        延迟 latencyMs
                        <strong class="font-semibold text-slate-200">{{ item.latencyLabel }}</strong>
                      </span>
                      <span class="text-slate-600">·</span>
                      <span class="truncate">{{ item.endpoint }}</span>
                    </div>
                    <div
                      v-if="item.error"
                      class="mt-1.5 break-all text-[11px] leading-relaxed text-rose-300"
                    >
                      error：{{ item.error }}
                    </div>
                  </div>
                </div>

                <div class="flex items-center justify-between gap-2 border-t border-cyan-500/15 pt-3">
                  <span class="text-[11px] text-slate-400">
                    {{
                      healthProbing
                        ? '正在探测三服务状态…'
                        : `最近探测 ${lastCheckedLabel}`
                    }}
                  </span>
                  <NButton
                    size="tiny"
                    secondary
                    :loading="healthProbing"
                    @click="refreshServiceHealth()"
                  >
                    <template #icon><NIcon><RefreshOutline /></NIcon></template>
                    重新探测
                  </NButton>
                </div>
              </div>
            </NPopover>
          </div>

          <div
            class="hidden lg:flex items-center gap-2 text-sm pl-3 border-l"
            :class="isLight ? 'text-slate-700 border-slate-200' : 'text-slate-200 border-cyan-500/20'"
            data-tour="topbar-user"
          >
            <NIcon size="19" :class="isLight ? 'text-slate-400' : 'text-cyan-400/80'"><PersonCircleOutline /></NIcon>
            <span class="font-medium">{{ authStore.user?.username || '管理员' }}</span>
            <NTag v-if="authStore.user?.role" size="tiny" :bordered="false" type="info" class="font-mono-code">
              {{ authStore.user.role }}
            </NTag>
          </div>

          <NButton
            size="small"
            quaternary
            type="error"
            data-tour="topbar-logout"
            aria-label="退出登录"
            title="退出登录"
            @click="handleLogout"
          >
            <template #icon>
              <NIcon><LogOutOutline /></NIcon>
            </template>
            <span class="hidden sm:inline">退出</span>
          </NButton>
        </div>
        <div class="gis-energy-line shrink-0 relative z-20" aria-hidden="true" />
      </NLayoutHeader>

      <NLayoutContent
        class="flex-1 tech-canvas relative"
        :content-style="contentStyle"
        data-tour="page-content"
      >
        <TechAmbientCanvas mode="console" />
        <div class="relative z-10 min-h-full">
          <RouterView v-slot="{ Component, route: currentRoute }">
            <Transition name="gis-page" mode="out-in">
              <div :key="currentRoute.path" class="gis-route-stage">
                <component :is="Component" />
              </div>
            </Transition>
          </RouterView>
        </div>
      </NLayoutContent>
    </NLayout>
  </NLayout>

  <PageGuideTour
    v-model:show="globalGuideVisible"
    tour-id="console-global"
    :steps="CONSOLE_GLOBAL_GUIDE_STEPS"
    :before-locate="prepareGuideStep"
    @close="closeGlobalGuide"
    @complete="completeGlobalGuide"
  />
  <PageGuideTour
    v-model:show="pageGuideVisible"
    tour-id="console-page"
    :steps="currentPageGuide?.steps ?? []"
    :before-locate="prepareGuideStep"
    @close="closePageGuide"
    @complete="completePageGuide"
  />
</template>

<style scoped>
.guide-menu {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.guide-menu__head {
  padding: 2px 2px 8px;
  border-bottom: 1px solid var(--gis-border);
  margin-bottom: 2px;
}

.guide-menu__kicker {
  font-size: 10px;
  letter-spacing: 0.18em;
  color: var(--gis-accent);
  opacity: 0.9;
  line-height: 1.4;
}

.guide-menu__title {
  margin-top: 2px;
  font-size: 13px;
  font-weight: 600;
  color: var(--gis-text);
  line-height: 1.5;
}

.guide-menu__desc {
  margin: 3px 0 0;
  font-size: 11px;
  line-height: 1.65;
  color: var(--gis-text-secondary);
}

.guide-menu__item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  width: 100%;
  padding: 8px 9px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    background-color var(--gis-dur-fast) var(--gis-ease-out),
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    transform 140ms var(--gis-ease-out);
}

.guide-menu__item:hover {
  background: var(--gis-accent-soft);
  border-color: var(--gis-border-strong);
}

.guide-menu__item:active {
  transform: scale(0.99);
}

.guide-menu__item:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 1px;
}

.guide-menu__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 26px;
  height: 26px;
  margin-top: 1px;
  border-radius: 7px;
  border: 1px solid var(--gis-border);
  background: var(--gis-accent-soft);
  color: var(--gis-accent);
}

.guide-menu__item-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.guide-menu__item-title {
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--gis-text);
}

.guide-menu__item-sub {
  font-size: 10.5px;
  line-height: 1.6;
  color: var(--gis-text-secondary);
}

.guide-menu__empty {
  padding: 8px 9px;
  border-radius: 8px;
  border: 1px dashed var(--gis-border);
  font-size: 11px;
  line-height: 1.6;
  color: var(--gis-text-muted);
}

@media (prefers-reduced-motion: reduce) {
  .guide-menu__item {
    transition: none;
  }

  .guide-menu__item:active {
    transform: none;
  }
}
</style>
