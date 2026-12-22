<script setup lang="ts">
import { computed, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
import { serviceStateLabel, useServiceHealth } from '@/composables/useServiceHealth'
import { useTheme } from '@/composables/useTheme'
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
    label: '工作台概览',
    key: '/',
    icon: renderIcon(SpeedometerOutline),
  },
  {
    label: '数据集管理',
    key: '/datasets',
    icon: renderIcon(CloudUploadOutline),
    children: DATASET_CATEGORY_PAGE_LIST.map((page) => ({
      label: page.menuLabel,
      key: page.route,
      icon: renderIcon(datasetCategoryIcon(page.category)),
    })),
  },
  {
    label: '数据工坊',
    key: '/processing',
    icon: renderIcon(ConstructOutline),
  },
  {
    label: '地质模型',
    key: '/geo',
    icon: renderIcon(ColorPaletteOutline),
    children: [
      {
        label: '钻孔建模向导',
        key: '/geo/modeling',
        icon: renderIcon(PrismOutline),
      },
      {
        label: '配色方案与贴图库',
        key: '/geo/styles',
        icon: renderIcon(ColorPaletteOutline),
      },
    ],
  },
  {
    label: '任务中心',
    key: '/jobs',
    icon: renderIcon(PulseOutline),
  },
  {
    label: '图层与样式',
    key: '/layers',
    icon: renderIcon(LayersOutline),
  },
  {
    label: 'API Key 管理',
    key: '/api-keys',
    icon: renderIcon(KeyOutline),
  },
  {
    type: 'divider',
    key: 'divider-1',
  },
  {
    label: '公开图层浏览',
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

function handleLogout() {
  authStore.logout()
  router.replace('/login')
}

onMounted(() => {
  narrowViewport?.addEventListener('change', handleNarrowViewportChange)
  void refreshServiceHealth()
})

onBeforeUnmount(() => {
  narrowViewport?.removeEventListener('change', handleNarrowViewportChange)
})
</script>

<template>
  <NLayout has-sider class="h-full bg-[#070b14]">
    <NLayoutSider
      bordered
      collapse-mode="width"
      :collapsed-width="64"
      :width="236"
      :collapsed="collapsed"
      show-trigger="bar"
      class="!bg-[#0a1020] select-none"
      @collapse="collapsed = true"
      @expand="collapsed = false"
    >
      <div
        class="flex items-center gap-3 px-4 h-16 border-b border-cyan-500/15 cursor-pointer group"
        @click="router.push('/')"
      >
        <div
          class="flex items-center justify-center w-9 h-9 rounded-lg bg-cyan-500/15 border border-cyan-400/45 text-cyan-300 shrink-0 shadow-[0_0_16px_rgba(34,211,238,0.2)] transition-shadow group-hover:shadow-[0_0_22px_rgba(34,211,238,0.4)]"
        >
          <NIcon size="20"><GlobeOutline /></NIcon>
        </div>
        <div v-if="!collapsed" class="overflow-hidden">
          <div class="text-sm font-semibold text-slate-100 tracking-wide truncate flex items-center gap-1.5">
            <span>GIS CONSOLE</span>
          </div>
          <div class="text-[10px] font-mono-code text-cyan-400/80 tracking-widest uppercase truncate">
            Spatial Ops v1.0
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

    <NLayout class="h-full flex flex-col">
      <NLayoutHeader
        bordered
        class="h-16 px-3 sm:px-6 flex items-center justify-between gap-2 sm:gap-3 backdrop-blur-md shrink-0"
      >
        <div class="flex items-center gap-2 sm:gap-3 min-w-0 flex-1">
          <span class="w-1 h-5 rounded-full bg-cyan-400 shadow-[0_0_10px_rgba(34,211,238,0.7)] shrink-0" />
          <h1 class="m-0 min-w-0 text-base font-semibold text-slate-100 tracking-wide truncate">
            {{ pageTitle }}
          </h1>
        </div>

        <div class="flex items-center gap-1.5 sm:gap-2 md:gap-3.5 shrink-0">
          <NButton
            size="small"
            secondary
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
                  :aria-label="`${badgeText}，点击查看三服务明细并重新探测`"
                  :aria-busy="healthProbing"
                  title="点击查看 API / GDAL / Mapnik 明细并重新探测 /api/v1/ping"
                  @click="refreshServiceHealth()"
                >
                  <span class="health-pill__dot" aria-hidden="true" />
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

          <div class="hidden lg:flex items-center gap-2 text-sm text-slate-200 pl-3 border-l border-cyan-500/20">
            <NIcon size="19" class="text-cyan-400/80"><PersonCircleOutline /></NIcon>
            <span class="font-medium">{{ authStore.user?.username || '管理员' }}</span>
            <NTag v-if="authStore.user?.role" size="tiny" :bordered="false" type="info" class="font-mono-code">
              {{ authStore.user.role }}
            </NTag>
          </div>

          <NButton
            size="small"
            quaternary
            type="error"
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
      </NLayoutHeader>

      <NLayoutContent class="flex-1 tech-canvas" :content-style="contentStyle">
        <RouterView />
      </NLayoutContent>
    </NLayout>
  </NLayout>
</template>
