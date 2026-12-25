<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NForm,
  NFormItem,
  NIcon,
  NInput,
  type FormInst,
  type FormRules,
} from 'naive-ui'
import {
  ArrowForwardOutline,
  LockClosedOutline,
  MapOutline,
  MoonOutline,
  PersonOutline,
  RefreshOutline,
  ShieldCheckmarkOutline,
  SunnyOutline,
} from '@vicons/ionicons5'
import { fetchCaptcha } from '@/api/auth'
import SpotlightCard from '@/components/kinetic/SpotlightCard.vue'
import GeoBackdropCanvas, {
  type GeoAssetLayer,
} from '@/components/login/GeoBackdropCanvas.vue'
import { useTheme } from '@/composables/useTheme'
import { useAuthStore } from '@/stores/auth'
import { ApiError } from '@/types/api'
import type { CaptchaResponse } from '@/types/domain'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isLight, toggleTheme } = useTheme()

const formRef = ref<FormInst | null>(null)
const submitting = ref(false)
const errorText = ref('')
const cooldownSeconds = ref(0)
let cooldownTimer: number | null = null

const captcha = ref<CaptchaResponse | null>(null)
const captchaLoading = ref(false)
const captchaError = ref('')
// 验证码请求序号：只有最后一次发起的请求才能写入状态，避免旧响应覆盖新验证码。
let captchaRequestSeq = 0
let unmounted = false

const formModel = reactive({
  username: '',
  password: '',
  captchaCode: '',
})

// 空间资产图例自动轮播与悬停接管（联动背景地图平滑交叉淡入淡出）
const hoveredAsset = ref<GeoAssetLayer | null>(null)
const autoAssetIndex = ref(0)
let autoCycleTimer: number | null = null
let motionMediaQuery: MediaQueryList | null = null
let prefersReducedMotion = false

// 地图状态栏实时光标坐标（基于图幅经纬范围平滑映射）与指北针微偏转角度
const cursorCoord = reactive({
  lon: '116.3912',
  lat: '39.9075',
})
const compassTilt = ref(0)

const LON_TICKS = ['114°E', '115°E', '116°E', '117°E', '118°E', '119°E', '120°E']
const LAT_TICKS = ['42°N', '41°N', '40°N', '39°N', '38°N']

interface AssetLegendItem {
  key: GeoAssetLayer
  name: string
  desc: string
  colorLight: string
  colorDark: string
}

const assetLegend: AssetLegendItem[] = [
  {
    key: 'vector',
    name: '矢量数据',
    desc: '点线面与地图瓦片',
    colorLight: '#2563eb',
    colorDark: '#38bdf8',
  },
  {
    key: 'imagery',
    name: '栅格数据',
    desc: '遥感影像与切片',
    colorLight: '#0284c7',
    colorDark: '#22d3ee',
  },
  {
    key: 'terrain',
    name: '地形数据',
    desc: '高程模型与等高线',
    colorLight: '#0f766e',
    colorDark: '#2dd4bf',
  },
  {
    key: 'model3d',
    name: '三维模型',
    desc: '场景白模与倾斜模型',
    colorLight: '#4f46e5',
    colorDark: '#818cf8',
  },
  {
    key: 'gravity',
    name: '重力数据',
    desc: '重力异常场格网',
    colorLight: '#b45309',
    colorDark: '#fbbf24',
  },
  {
    key: 'geology',
    name: '地质模型',
    desc: '钻孔岩性与地层配色',
    colorLight: '#be123c',
    colorDark: '#fb7185',
  },
]

const rules: FormRules = {
  username: [{ required: true, message: '请输入用户名', trigger: ['blur', 'input'] }],
  password: [{ required: true, message: '请输入口令', trigger: ['blur', 'input'] }],
  captchaCode: [
    {
      required: true,
      validator: (_rule, val: string) => {
        if (typeof val === 'string' && val.trim()) return true
        return new Error('请输入图形验证码')
      },
      trigger: ['blur', 'input'],
    },
  ],
}

const activeAsset = computed<GeoAssetLayer>(
  () => hoveredAsset.value ?? assetLegend[autoAssetIndex.value].key,
)

function startAutoCycle() {
  stopAutoCycle()
  if (prefersReducedMotion || typeof document === 'undefined' || document.hidden) return
  if (hoveredAsset.value !== null) return
  autoCycleTimer = window.setInterval(() => {
    autoAssetIndex.value = (autoAssetIndex.value + 1) % assetLegend.length
  }, 4500)
}

function stopAutoCycle() {
  if (autoCycleTimer !== null) {
    window.clearInterval(autoCycleTimer)
    autoCycleTimer = null
  }
}

function handleLegendEnter(key: GeoAssetLayer) {
  hoveredAsset.value = key
  const idx = assetLegend.findIndex((item) => item.key === key)
  if (idx >= 0) autoAssetIndex.value = idx
  stopAutoCycle()
}

function handleLegendLeave() {
  hoveredAsset.value = null
  startAutoCycle()
}

function handleVisibilityChange() {
  if (document.hidden) stopAutoCycle()
  else startAutoCycle()
}

function handleMotionChange(e: MediaQueryListEvent) {
  prefersReducedMotion = e.matches
  if (prefersReducedMotion) stopAutoCycle()
  else startAutoCycle()
}

const isCoolingDown = computed(() => cooldownSeconds.value > 0)
const captchaReady = computed(
  () => Boolean(captcha.value && captcha.value.captchaId && captcha.value.imageDataUrl),
)
const submitDisabled = computed(
  () => isCoolingDown.value || captchaLoading.value || !captchaReady.value,
)
const submitLabel = computed(() => {
  if (isCoolingDown.value) return `登录受限（${cooldownSeconds.value}s 后重试）`
  if (captchaLoading.value) return '验证码加载中…'
  if (!captchaReady.value) return '请先获取图形验证码'
  return '登录控制台'
})
const captchaAriaLabel = computed(() => {
  if (captchaLoading.value) return '图形验证码加载中，点击可重新获取'
  if (!captchaReady.value) return '图形验证码加载失败，点击重试'
  return '图形验证码，点击刷新'
})

function handleStagePointerMove(event: PointerEvent) {
  const el = event.currentTarget as HTMLElement | null
  if (!el) return
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const nx = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width))
  const ny = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height))
  cursorCoord.lon = (114 + nx * 6).toFixed(4)
  cursorCoord.lat = (42 - ny * 4).toFixed(4)
  compassTilt.value = Number(((nx - 0.5) * 12).toFixed(2))
}

function startCooldown(seconds = 60) {
  if (cooldownTimer !== null) {
    window.clearInterval(cooldownTimer)
  }
  cooldownSeconds.value = seconds
  cooldownTimer = window.setInterval(() => {
    cooldownSeconds.value -= 1
    if (cooldownSeconds.value <= 0) {
      cooldownSeconds.value = 0
      if (cooldownTimer !== null) {
        window.clearInterval(cooldownTimer)
        cooldownTimer = null
      }
    }
  }, 1000)
}

function withTrace(message: string, traceId?: string): string {
  return traceId ? `${message}（traceId: ${traceId}）` : message
}

/** 拉取图形验证码；通过请求序号丢弃过期响应，并清空上一次输入（后端一次性消费）。 */
async function refreshCaptcha() {
  const seq = ++captchaRequestSeq
  formModel.captchaCode = ''
  captcha.value = null
  captchaError.value = ''
  captchaLoading.value = true
  try {
    const data = await fetchCaptcha()
    if (seq !== captchaRequestSeq || unmounted) return
    if (
      !data ||
      typeof data.captchaId !== 'string' ||
      !data.captchaId.trim() ||
      typeof data.imageDataUrl !== 'string' ||
      !data.imageDataUrl
    ) {
      captchaError.value = '图形验证码数据异常，请点击验证码图片或刷新按钮重试'
      return
    }
    captcha.value = data
  } catch (err) {
    if (seq !== captchaRequestSeq || unmounted) return
    captcha.value = null
    const detail =
      err instanceof ApiError && err.message
        ? withTrace(err.message, err.traceId)
        : '验证码服务暂时不可用'
    captchaError.value = `图形验证码加载失败：${detail}。请点击验证码图片或刷新按钮重试`
  } finally {
    if (seq === captchaRequestSeq && !unmounted) {
      captchaLoading.value = false
    }
  }
}

function handleRefreshCaptcha() {
  void refreshCaptcha()
}

function handleCaptchaImageError(captchaId: string) {
  // 仅处理当前展示的验证码图片，避免旧图片的 error 事件误伤新验证码。
  if (!captcha.value || captcha.value.captchaId !== captchaId) return
  captcha.value = null
  captchaError.value = '图形验证码图片显示失败，请点击验证码图片或刷新按钮重试'
}

function handleFormKeydown(event: KeyboardEvent) {
  if (event.isComposing) return
  // 表单内按钮（刷新/切换明文等）上的 Enter 只触发按钮自身行为，不提交登录。
  if (event.target instanceof HTMLElement && event.target.closest('button')) return
  void handleSubmit()
}

async function handleSubmit() {
  if (isCoolingDown.value || submitting.value) return
  errorText.value = ''
  submitting.value = true
  try {
    try {
      await formRef.value?.validate()
    } catch {
      return
    }

    if (captchaLoading.value || !captchaReady.value || !captcha.value) {
      // 验证码未加载成功时绝不提交无效登录；加载中由按钮/图片区域展示进度。
      if (!captchaLoading.value) {
        errorText.value = '图形验证码尚未加载成功，请点击验证码图片或刷新按钮重试'
      }
      return
    }

    const captchaId = captcha.value.captchaId
    const captchaCode = formModel.captchaCode.trim()
    await authStore.login({
      username: formModel.username.trim(),
      password: formModel.password,
      captchaId,
      captchaCode,
    })
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    const target = redirect.startsWith('/') && !redirect.startsWith('/login') ? redirect : '/'
    await router.replace(target)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 40101) {
        errorText.value = '用户名或口令错误'
        // 后端已消费验证码（校验通过但口令错误），必须刷新并清空输入。
        void refreshCaptcha()
      } else if (err.code === 40001) {
        // 验证码错误/过期/缺失：展示后端友好提示与 traceId，并自动换一张。
        const base =
          err.message && err.message !== '参数或状态校验失败'
            ? err.message
            : '验证码错误或已过期'
        const friendly = /请(重新输入|重试)/.test(base) ? base : `${base}，请重新输入`
        errorText.value = withTrace(friendly, err.traceId)
        void refreshCaptcha()
      } else if (err.code === 42901) {
        errorText.value = '登录失败次数超限（每分钟 5 次），请倒计时结束后重试'
        startCooldown(60)
        // 触发限流时验证码也已被消费，同样刷新并清空输入；倒计时提示保持不变。
        void refreshCaptcha()
      } else {
        errorText.value = withTrace(err.message, err.traceId)
      }
    } else {
      errorText.value = '登录请求失败，请检查后端服务状态'
    }
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  void refreshCaptcha()
  if (typeof window !== 'undefined') {
    motionMediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
    prefersReducedMotion = motionMediaQuery.matches
    motionMediaQuery.addEventListener('change', handleMotionChange)
    document.addEventListener('visibilitychange', handleVisibilityChange)
    startAutoCycle()
  }
})

onBeforeUnmount(() => {
  unmounted = true
  // 使仍在途的验证码请求失效，避免卸载后写入状态。
  captchaRequestSeq += 1
  stopAutoCycle()
  motionMediaQuery?.removeEventListener('change', handleMotionChange)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (cooldownTimer !== null) {
    window.clearInterval(cooldownTimer)
    cooldownTimer = null
  }
})
</script>

<template>
  <div
    class="login-sheet min-h-screen w-full relative overflow-x-hidden flex flex-col justify-between"
    :class="isLight ? 'login-sheet--light' : 'login-sheet--dark'"
    @pointermove="handleStagePointerMove"
  >
    <!-- 全屏地形等高线与测绘控制网画布 -->
    <GeoBackdropCanvas :active-layer="activeAsset" />

    <!-- 柔和径向边缘遮罩：提升中心双栏文字与表单对比度 -->
    <div
      class="pointer-events-none absolute inset-0 z-[1]"
      :style="{
        background: isLight
          ? 'radial-gradient(ellipse 75% 75% at 72% 50%, rgba(238,243,249,0.52) 0%, rgba(238,243,249,0.12) 60%, rgba(226,232,240,0.42) 100%)'
          : 'radial-gradient(ellipse 75% 75% at 72% 50%, rgba(6,12,24,0.56) 0%, rgba(6,12,24,0.12) 62%, rgba(2,6,14,0.55) 100%)',
      }"
      aria-hidden="true"
    />

    <!-- 桌面端图廓经纬度刻度标尺 -->
    <div
      class="hidden lg:flex pointer-events-none absolute top-[54px] left-12 right-12 z-[2] justify-between items-center font-mono-code text-[10px] tracking-wider"
      :class="isLight ? 'text-slate-500/65' : 'text-slate-400/50'"
      aria-hidden="true"
    >
      <span v-for="lon in LON_TICKS" :key="lon" class="flex flex-col items-center gap-0.5">
        <span>{{ lon }}</span>
        <span class="w-px h-1.5" :class="isLight ? 'bg-slate-400/50' : 'bg-cyan-400/30'" />
      </span>
    </div>
    <div
      class="hidden xl:flex pointer-events-none absolute left-3 top-24 bottom-16 z-[2] flex-col justify-between items-start font-mono-code text-[10px] tracking-wider"
      :class="isLight ? 'text-slate-500/60' : 'text-slate-400/45'"
      aria-hidden="true"
    >
      <span v-for="lat in LAT_TICKS" :key="lat" class="flex items-center gap-1">
        <span class="w-1.5 h-px" :class="isLight ? 'bg-slate-400/50' : 'bg-cyan-400/30'" />
        <span>{{ lat }}</span>
      </span>
    </div>

    <!-- 顶部轻量图幅顶栏 -->
    <header
      class="relative z-20 w-full h-14 px-5 sm:px-8 flex items-center justify-between border-b"
      :class="
        isLight
          ? 'bg-white/65 backdrop-blur-md border-slate-300/60'
          : 'bg-[#060c18]/68 backdrop-blur-md border-slate-700/45'
      "
    >
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="gis-orbit-ring flex items-center justify-center w-9 h-9 rounded-[10px] shrink-0">
          <img
            src="/gis-console-icon.svg"
            alt="GIS Console"
            class="relative z-[1] block w-full h-full rounded-[inherit] select-none border"
            :class="
              isLight
                ? 'border-slate-300/80 shadow-[0_2px_8px_rgba(15,23,42,0.08)]'
                : 'border-cyan-400/25 shadow-[0_2px_10px_rgba(0,0,0,0.45)]'
            "
            draggable="false"
          />
        </div>
        <div class="flex items-baseline gap-2 min-w-0">
          <span
            class="text-[15px] font-bold font-display tracking-tight whitespace-nowrap"
            :class="isLight ? 'text-slate-900' : 'text-slate-100'"
          >
            GIS Console
          </span>
          <span
            class="hidden sm:inline text-xs whitespace-nowrap"
            :class="isLight ? 'text-slate-500' : 'text-slate-400'"
          >
            空间数据控制中心
          </span>
        </div>
      </div>

      <div class="flex items-center gap-2 sm:gap-2.5 shrink-0">
        <router-link
          to="/explore"
          class="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg text-xs font-medium no-underline transition-colors border"
          :class="
            isLight
              ? 'border-slate-300/80 bg-white/75 text-slate-700 hover:text-blue-700 hover:border-blue-300'
              : 'border-slate-700/70 bg-slate-900/55 text-slate-200 hover:text-cyan-300 hover:border-cyan-400/45'
          "
        >
          <NIcon size="14"><MapOutline /></NIcon>
          <span>公开地图</span>
        </router-link>
        <NButton
          size="small"
          secondary
          :title="isLight ? '切换为深色主题' : '切换为浅色工作台'"
          :aria-label="isLight ? '切换为深色主题' : '切换为浅色工作台'"
          @click="toggleTheme"
        >
          <template #icon>
            <NIcon><component :is="isLight ? MoonOutline : SunnyOutline" /></NIcon>
          </template>
          <span class="hidden sm:inline">{{ isLight ? '深色主题' : '浅色工作台' }}</span>
        </NButton>
      </div>
    </header>

    <!-- 核心居中双栏舞台 -->
    <main
      class="relative z-10 w-full max-w-[1200px] mx-auto px-5 sm:px-10 py-8 lg:py-10 flex-1 flex items-center"
    >
      <div class="w-full flex flex-col lg:flex-row items-center justify-between gap-10 lg:gap-14">
        <!-- 左栏：品牌定位与交互式空间资产图例（桌面端） -->
        <section class="hidden lg:flex flex-1 max-w-[540px] flex-col">
          <div
            class="gis-stagger-item inline-flex items-center gap-2 self-start px-3 py-1 rounded-md text-[11px] font-medium tracking-wide border mb-5"
            style="--stagger-index: 0"
            :class="
              isLight
                ? 'bg-white/75 border-slate-300/75 text-teal-800'
                : 'bg-slate-900/65 border-cyan-500/25 text-teal-300'
            "
          >
            <span class="sonar-dot" style="width: 5px; height: 5px" aria-hidden="true" />
            <span>地理信息管理与服务发布平台</span>
          </div>

          <h1
            class="gis-stagger-item m-0 text-[38px] xl:text-[42px] font-bold font-display leading-[1.2] tracking-tight"
            style="--stagger-index: 1"
            :class="isLight ? 'text-slate-900' : 'text-slate-50'"
          >
            统一管理空间资产
            <br />
            发布标准地图与三维服务
          </h1>

          <p
            class="gis-stagger-item m-0 mt-4 text-[14.5px] leading-[1.7] max-w-[490px]"
            style="--stagger-index: 2"
            :class="isLight ? 'text-slate-600' : 'text-slate-300/85'"
          >
            覆盖矢量数据、栅格数据、地形数据、三维模型、重力数据与地质模型，提供从数据入库、加工处理、样式配置到多引擎预览的一站式控制台。
          </p>

          <!-- 制图图例面板：悬停联动背景地理要素 -->
          <div
            class="gis-stagger-item legend-panel mt-8 rounded-xl border p-4"
            style="--stagger-index: 3"
            :class="
              isLight
                ? 'bg-white/72 border-slate-300/75 shadow-[0_10px_28px_-16px_rgba(15,23,42,0.16)]'
                : 'bg-[#091324]/72 border-slate-700/60 shadow-[0_16px_38px_-18px_rgba(0,0,0,0.72)]'
            "
            @mouseleave="handleLegendLeave"
          >
            <div
              class="flex items-center justify-between pb-2.5 mb-3 border-b"
              :class="isLight ? 'border-slate-200/90' : 'border-slate-700/55'"
            >
              <span
                class="inline-flex items-center gap-2 text-[11px] font-semibold tracking-wider"
                :class="isLight ? 'text-slate-700' : 'text-slate-200'"
              >
                <span
                  class="sonar-dot"
                  :class="isLight ? 'text-teal-600' : 'text-cyan-400'"
                  style="width: 5px; height: 5px"
                  aria-hidden="true"
                />
                空间资产图例
              </span>
              <span
                class="font-mono-code text-[10px]"
                :class="isLight ? 'text-slate-500' : 'text-slate-400'"
              >
                {{ hoveredAsset ? '当前预览' : '自动演示 · 悬停可切换' }}
              </span>
            </div>

            <div class="grid grid-cols-2 sm:grid-cols-3 gap-2">
              <button
                v-for="item in assetLegend"
                :key="item.key"
                type="button"
                class="legend-item flex items-center gap-2.5 text-left rounded-lg px-2.5 py-2 border transition-colors"
                :class="[
                  isLight
                    ? activeAsset === item.key
                      ? 'bg-blue-50/90 border-blue-300/80 shadow-[0_6px_14px_-10px_rgba(37,99,235,0.28)]'
                      : 'bg-slate-50/60 border-transparent hover:bg-white/90 hover:border-slate-300/70'
                    : activeAsset === item.key
                      ? 'bg-cyan-500/12 border-cyan-400/45 shadow-[0_6px_14px_-10px_rgba(0,229,255,0.32)]'
                      : 'bg-slate-800/35 border-transparent hover:bg-slate-800/65 hover:border-slate-600/60',
                ]"
                @mouseenter="handleLegendEnter(item.key)"
                @focus="handleLegendEnter(item.key)"
                @blur="handleLegendLeave"
              >
                <span
                  class="w-7 h-7 rounded-md flex items-center justify-center shrink-0"
                  :style="{
                    color: isLight ? item.colorLight : item.colorDark,
                    backgroundColor: isLight
                      ? `${item.colorLight}14`
                      : `${item.colorDark}1a`,
                  }"
                  aria-hidden="true"
                >
                  <!-- 矢量数据：折线与顶点 -->
                  <svg
                    v-if="item.key === 'vector'"
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <path
                      d="M3 14.5L8 7.5L13 11.5L17 4.5"
                      stroke="currentColor"
                      stroke-width="1.6"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                    />
                    <circle cx="3" cy="14.5" r="2" fill="currentColor" />
                    <circle cx="8" cy="7.5" r="2" fill="currentColor" />
                    <circle cx="13" cy="11.5" r="2" fill="currentColor" />
                    <circle cx="17" cy="4.5" r="2" fill="currentColor" />
                  </svg>
                  <!-- 栅格数据：像元矩阵 -->
                  <svg
                    v-else-if="item.key === 'imagery'"
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <rect x="3" y="3" width="6" height="6" rx="1" fill="currentColor" fill-opacity="0.32" stroke="currentColor" stroke-width="1.2" />
                    <rect x="11" y="3" width="6" height="6" rx="1" fill="currentColor" fill-opacity="0.82" stroke="currentColor" stroke-width="1.2" />
                    <rect x="3" y="11" width="6" height="6" rx="1" fill="currentColor" fill-opacity="0.62" stroke="currentColor" stroke-width="1.2" />
                    <rect x="11" y="11" width="6" height="6" rx="1" fill="currentColor" fill-opacity="0.22" stroke="currentColor" stroke-width="1.2" />
                  </svg>
                  <!-- 地形数据：闭合等高线 -->
                  <svg
                    v-else-if="item.key === 'terrain'"
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <path
                      d="M3 13C4.2 7.2 7.5 4.5 11.4 4.8C15 5.1 17.4 8.2 16.8 12.2C16.2 15.6 12.8 16.8 9.2 16.2C5.8 15.6 2.2 16.6 3 13Z"
                      stroke="currentColor"
                      stroke-width="1.35"
                    />
                    <path
                      d="M6.4 12.2C7 9.2 8.9 7.8 11.2 8.1C13.3 8.3 14.3 10.1 13.8 12.1C13.4 13.8 11.2 14.2 9.4 13.9C7.6 13.6 6.1 13.7 6.4 12.2Z"
                      stroke="currentColor"
                      stroke-width="1.35"
                    />
                    <circle cx="10.4" cy="11" r="1.2" fill="currentColor" />
                  </svg>
                  <!-- 三维模型：等轴测立方体 -->
                  <svg
                    v-else-if="item.key === 'model3d'"
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <path
                      d="M10 3L16.5 6.75V13.25L10 17L3.5 13.25V6.75L10 3Z"
                      stroke="currentColor"
                      stroke-width="1.4"
                      stroke-linejoin="round"
                    />
                    <path
                      d="M3.5 6.75L10 10.5L16.5 6.75M10 10.5V17"
                      stroke="currentColor"
                      stroke-width="1.3"
                      stroke-linejoin="round"
                    />
                  </svg>
                  <!-- 重力数据：异常同心波 -->
                  <svg
                    v-else-if="item.key === 'gravity'"
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <ellipse cx="10" cy="10" rx="7.2" ry="5.6" stroke="currentColor" stroke-width="1.3" stroke-dasharray="2.5 2" />
                    <ellipse cx="10" cy="10" rx="4.4" ry="3.3" stroke="currentColor" stroke-width="1.3" />
                    <circle cx="10" cy="10" r="1.6" fill="currentColor" />
                  </svg>
                  <!-- 地质模型：地层剖面柱 -->
                  <svg
                    v-else
                    width="16"
                    height="16"
                    viewBox="0 0 20 20"
                    fill="none"
                  >
                    <rect x="3.5" y="3.5" width="13" height="13" rx="1.5" stroke="currentColor" stroke-width="1.3" />
                    <path d="M3.5 8L16.5 6.2" stroke="currentColor" stroke-width="1.4" />
                    <path d="M3.5 12.2L16.5 10.5" stroke="currentColor" stroke-width="1.4" />
                    <path d="M7.5 12L6.2 16.5M12 11.2L10.8 16.5" stroke="currentColor" stroke-width="1.1" stroke-opacity="0.7" />
                  </svg>
                </span>
                <span class="min-w-0">
                  <span
                    class="block text-[12.5px] font-semibold leading-tight"
                    :class="isLight ? 'text-slate-800' : 'text-slate-100'"
                  >
                    {{ item.name }}
                  </span>
                  <span
                    class="block text-[10.5px] leading-snug mt-0.5 truncate"
                    :class="isLight ? 'text-slate-500' : 'text-slate-400'"
                  >
                    {{ item.desc }}
                  </span>
                </span>
              </button>
            </div>
          </div>
        </section>

        <!-- 右栏：建筑感测绘定位登录卡片 -->
        <section class="w-full max-w-[420px] shrink-0 mx-auto lg:mx-0">
          <!-- 移动端精简标题 -->
          <div class="lg:hidden text-center mb-5">
            <h1
              class="m-0 text-2xl font-bold font-display tracking-tight"
              :class="isLight ? 'text-slate-900' : 'text-slate-50'"
            >
              统一管理空间资产
            </h1>
            <p
              class="m-0 mt-1.5 text-xs"
              :class="isLight ? 'text-slate-600' : 'text-slate-400'"
            >
              发布标准地图与三维服务
            </p>
          </div>

          <SpotlightCard
            beam
            :accent="isLight ? 'rgba(37, 99, 235, 0.12)' : 'rgba(0, 229, 255, 0.14)'"
            class="gis-stagger-item login-card relative rounded-2xl border"
            style="--stagger-index: 1"
            :class="
              isLight
                ? 'bg-white/90 border-slate-300/80 shadow-[0_22px_50px_-24px_rgba(15,23,42,0.22)]'
                : 'bg-[#091224]/88 border-slate-600/55 shadow-[0_26px_60px_-22px_rgba(0,0,0,0.85)]'
            "
          >
            <div class="gis-energy-line absolute top-0 left-0 right-0 z-[4]" aria-hidden="true" />
            <div class="relative p-7 sm:p-8">
              <!-- 四角精密测绘定位十字标（fiducial marks） -->
              <span class="fiducial fiducial--tl" aria-hidden="true" />
              <span class="fiducial fiducial--tr" aria-hidden="true" />
              <span class="fiducial fiducial--bl" aria-hidden="true" />
              <span class="fiducial fiducial--br" aria-hidden="true" />

            <div class="mb-6">
              <div class="flex items-center justify-between gap-2 mb-1.5">
                <h2
                  class="m-0 text-[22px] font-bold font-display tracking-tight leading-snug"
                  :class="isLight ? 'text-slate-900' : 'text-slate-50'"
                >
                  登录控制台
                </h2>
                <span
                  class="font-mono-code text-[10px] tracking-widest px-2 py-0.5 rounded border"
                  :class="
                    isLight
                      ? 'border-slate-300/80 text-slate-500 bg-slate-50/80'
                      : 'border-slate-700/75 text-slate-400 bg-slate-900/60'
                  "
                >
                  ADMIN
                </span>
              </div>
              <p
                class="m-0 text-[13px] leading-relaxed"
                :class="isLight ? 'text-slate-500' : 'text-slate-400'"
              >
                请输入管理员账号与图形验证码
              </p>
            </div>

            <Transition name="gis-disclosure">
              <NAlert
                v-if="errorText"
                :type="isCoolingDown ? 'warning' : 'error'"
                class="mb-4"
                :show-icon="true"
              >
                <span class="text-xs leading-relaxed">{{ errorText }}</span>
              </NAlert>
            </Transition>

            <NForm
              ref="formRef"
              :model="formModel"
              :rules="rules"
              label-placement="top"
              size="large"
              @keydown.enter="handleFormKeydown"
            >
              <NFormItem label="用户名" path="username">
                <NInput
                  v-model:value="formModel.username"
                  placeholder="请输入用户名"
                  autocomplete="username"
                  :disabled="isCoolingDown"
                >
                  <template #prefix>
                    <NIcon :class="isLight ? 'text-slate-400' : 'text-slate-400'">
                      <PersonOutline />
                    </NIcon>
                  </template>
                </NInput>
              </NFormItem>

              <NFormItem label="密码" path="password">
                <NInput
                  v-model:value="formModel.password"
                  type="password"
                  show-password-on="click"
                  placeholder="请输入口令"
                  autocomplete="current-password"
                  :disabled="isCoolingDown"
                >
                  <template #prefix>
                    <NIcon :class="isLight ? 'text-slate-400' : 'text-slate-400'">
                      <LockClosedOutline />
                    </NIcon>
                  </template>
                </NInput>
              </NFormItem>

              <NFormItem label="图形验证码" path="captchaCode">
                <div class="w-full min-w-0">
                  <div class="flex flex-wrap items-center gap-2 w-full">
                    <NInput
                      v-model:value="formModel.captchaCode"
                      class="flex-1 min-w-[140px] basis-[150px]"
                      placeholder="请输入右侧字符"
                      autocomplete="off"
                      :maxlength="16"
                      :disabled="isCoolingDown"
                      data-testid="captcha-input"
                      :input-props="{
                        'aria-label': '图形验证码',
                        'aria-describedby': captchaError ? 'captcha-error-tip' : undefined,
                      }"
                    >
                      <template #prefix>
                        <NIcon :class="isLight ? 'text-slate-400' : 'text-slate-400'">
                          <ShieldCheckmarkOutline />
                        </NIcon>
                      </template>
                    </NInput>
                    <div class="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        class="captcha-box relative shrink-0 w-[124px] h-10 rounded-lg overflow-hidden p-0"
                        :class="{
                          'captcha-box--busy': captchaLoading,
                          'captcha-box--error': !captchaLoading && !captchaReady,
                        }"
                        :aria-label="captchaAriaLabel"
                        :aria-busy="captchaLoading"
                        :title="captchaAriaLabel"
                        data-testid="captcha-image"
                        @click="handleRefreshCaptcha"
                      >
                        <img
                          v-if="captcha"
                          :key="captcha.captchaId"
                          :src="captcha.imageDataUrl"
                          alt="登录图形验证码"
                          class="block w-full h-full object-cover select-none"
                          draggable="false"
                          @error="handleCaptchaImageError(captcha.captchaId)"
                        />
                        <span
                          v-else-if="captchaLoading"
                          class="flex flex-col items-center justify-center gap-0.5 w-full h-full text-[10px] leading-none"
                        >
                          <NIcon size="14" class="animate-spin"><RefreshOutline /></NIcon>
                          <span>加载中…</span>
                        </span>
                        <span
                          v-else
                          class="flex flex-col items-center justify-center gap-0.5 w-full h-full text-[10px] leading-none"
                        >
                          <span>加载失败</span>
                          <span>点击重试</span>
                        </span>
                      </button>
                      <NButton
                        quaternary
                        circle
                        size="medium"
                        class="shrink-0"
                        :loading="captchaLoading"
                        :aria-label="captchaLoading ? '图形验证码加载中' : '刷新图形验证码'"
                        :title="captchaLoading ? '图形验证码加载中' : '刷新图形验证码'"
                        data-testid="captcha-refresh"
                        @click="handleRefreshCaptcha"
                      >
                        <template #icon>
                          <NIcon :class="isLight ? 'text-slate-500' : 'text-slate-400'">
                            <RefreshOutline />
                          </NIcon>
                        </template>
                      </NButton>
                    </div>
                  </div>
                  <Transition name="gis-disclosure">
                    <div
                      v-if="captchaError"
                      id="captcha-error-tip"
                      class="mt-1.5 text-xs leading-relaxed"
                      :class="isLight ? 'text-amber-700' : 'text-amber-300'"
                      role="alert"
                      data-testid="captcha-error"
                    >
                      {{ captchaError }}
                    </div>
                  </Transition>
                </div>
              </NFormItem>

              <NButton
                type="primary"
                block
                size="large"
                class="mt-1.5 h-11 font-semibold kinetic-sheen"
                :loading="submitting"
                :disabled="submitDisabled"
                data-testid="login-submit"
                @click="handleSubmit"
              >
                {{ submitLabel }}
              </NButton>
            </NForm>

            <div
              class="mt-6 pt-4 border-t flex items-center justify-end"
              :class="isLight ? 'border-slate-200/90' : 'border-slate-700/60'"
            >
              <router-link
                to="/explore"
                class="inline-flex items-center gap-1 text-xs font-medium no-underline transition-colors"
                :class="
                  isLight
                    ? 'text-blue-700 hover:text-blue-800'
                    : 'text-cyan-300 hover:text-cyan-200'
                "
              >
                <span>以访客身份浏览公开地图</span>
                <NIcon size="13"><ArrowForwardOutline /></NIcon>
              </router-link>
            </div>
            </div>
          </SpotlightCard>
        </section>
      </div>
    </main>

    <!-- 底部 GIS 地图状态栏：实时坐标 / 坐标系 / 比例尺 / 指北针 -->
    <footer
      class="relative z-20 w-full h-10 px-5 sm:px-8 flex items-center justify-between border-t font-mono-code text-[11px]"
      :class="
        isLight
          ? 'bg-white/68 backdrop-blur-md border-slate-300/65 text-slate-600'
          : 'bg-[#060c18]/72 backdrop-blur-md border-slate-700/45 text-slate-400'
      "
    >
      <div class="flex items-center gap-3 sm:gap-5 min-w-0 truncate">
        <span class="tabular-nums truncate">
          <span class="hidden sm:inline">经度 </span>{{ cursorCoord.lon }}°E
          <span class="mx-1.5 opacity-50">·</span>
          <span class="hidden sm:inline">纬度 </span>{{ cursorCoord.lat }}°N
        </span>
        <span
          class="hidden md:inline pl-4 border-l"
          :class="isLight ? 'border-slate-300/80 text-slate-500' : 'border-slate-700/70 text-slate-400/90'"
        >
          CGCS2000 · EPSG:4490
        </span>
      </div>

      <div class="flex items-center gap-4 shrink-0">
        <!-- 经典交替段地图比例尺 -->
        <div class="hidden sm:flex items-center gap-2" aria-label="示意比例尺 0 到 10 千米">
          <span class="text-[10px] leading-none">0</span>
          <div
            class="flex h-1.5 w-[72px] border overflow-hidden"
            :class="isLight ? 'border-slate-700' : 'border-slate-300/80'"
          >
            <span class="flex-1" :class="isLight ? 'bg-slate-800' : 'bg-cyan-300/90'" />
            <span class="flex-1" :class="isLight ? 'bg-white' : 'bg-transparent'" />
            <span class="flex-1" :class="isLight ? 'bg-slate-800' : 'bg-cyan-300/90'" />
            <span class="flex-1" :class="isLight ? 'bg-white' : 'bg-transparent'" />
          </div>
          <span class="text-[10px] leading-none">10 km</span>
        </div>

        <!-- 精致指北针 -->
        <div
          class="flex items-center gap-1 pl-3 border-l"
          :class="isLight ? 'border-slate-300/80 text-slate-700' : 'border-slate-700/70 text-slate-200'"
          aria-hidden="true"
        >
          <span class="text-[10px] font-semibold tracking-wider leading-none">N</span>
          <svg
            width="16"
            height="16"
            viewBox="0 0 20 20"
            fill="none"
            class="compass-needle"
            :style="{ transform: `rotate(${compassTilt}deg)` }"
          >
            <path d="M10 2L13.5 14L10 11.4L6.5 14L10 2Z" fill="currentColor" fill-opacity="0.9" />
            <path d="M10 2L10 11.4L13.5 14L10 2Z" :fill="isLight ? '#2563eb' : '#22d3ee'" />
            <circle cx="10" cy="11.4" r="1" :fill="isLight ? '#ffffff' : '#060c18'" />
          </svg>
        </div>
      </div>
    </footer>
  </div>
</template>

<style scoped>
.login-sheet--dark {
  background-color: #060c18;
}

.login-sheet--light {
  background-color: #eef3f9;
}

.legend-panel {
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.legend-item {
  cursor: pointer;
  appearance: none;
  font: inherit;
  color: inherit;
  transition:
    transform var(--gis-dur-fast) var(--gis-ease-spring),
    background-color var(--gis-dur-fast) var(--gis-ease-out),
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out);
}

.legend-item:hover,
.legend-item:focus-visible {
  transform: translateY(-2px);
  box-shadow: 0 8px 18px -10px rgba(0, 229, 255, 0.35);
}

.login-sheet--light .legend-item:hover,
.login-sheet--light .legend-item:focus-visible {
  box-shadow: 0 8px 18px -10px rgba(37, 99, 235, 0.25);
}

.legend-item:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.login-card {
  border-radius: 16px;
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
}

/* 覆盖 SpotlightCard 内部 beam 边框与圆角，使其与登录卡 16px 圆角一致且不遮挡十字标 */
.login-card.kinetic-beam::after {
  inset: 0;
  padding: 1.25px;
}

.compass-needle {
  transition: transform 280ms var(--gis-ease-out);
  transform-origin: center;
}

/* 四角测绘定位十字标 */
.fiducial {
  position: absolute;
  width: 12px;
  height: 12px;
  pointer-events: none;
  border-color: var(--gis-accent);
  border-style: solid;
  opacity: 0.55;
  transition:
    width var(--gis-dur-base) var(--gis-ease-spring),
    height var(--gis-dur-base) var(--gis-ease-spring),
    opacity var(--gis-dur-base) var(--gis-ease-out),
    transform var(--gis-dur-base) var(--gis-ease-spring);
}

.login-sheet--light .fiducial {
  border-color: #0f766e;
  opacity: 0.45;
}

.login-card:hover .fiducial,
.login-card:focus-within .fiducial {
  width: 16px;
  height: 16px;
  opacity: 0.95;
}

.login-card:hover .fiducial--tl,
.login-card:focus-within .fiducial--tl {
  transform: translate(-2px, -2px);
}

.login-card:hover .fiducial--tr,
.login-card:focus-within .fiducial--tr {
  transform: translate(2px, -2px);
}

.login-card:hover .fiducial--bl,
.login-card:focus-within .fiducial--bl {
  transform: translate(-2px, 2px);
}

.login-card:hover .fiducial--br,
.login-card:focus-within .fiducial--br {
  transform: translate(2px, 2px);
}

.fiducial--tl {
  top: 10px;
  left: 10px;
  border-width: 1.5px 0 0 1.5px;
}

.fiducial--tr {
  top: 10px;
  right: 10px;
  border-width: 1.5px 1.5px 0 0;
}

.fiducial--bl {
  bottom: 10px;
  left: 10px;
  border-width: 0 0 1.5px 1.5px;
}

.fiducial--br {
  bottom: 10px;
  right: 10px;
  border-width: 0 1.5px 1.5px 0;
}

.captcha-box {
  border: 1px solid var(--gis-border);
  background-color: var(--gis-card-elevated);
  color: var(--gis-text-secondary);
  cursor: pointer;
  transition:
    border-color var(--gis-dur-fast) var(--gis-ease-out),
    box-shadow var(--gis-dur-base) var(--gis-ease-out),
    transform 140ms var(--gis-ease-out);
}

.captcha-box:hover {
  border-color: var(--gis-border-strong);
  box-shadow: var(--gis-hud-glow);
}

.captcha-box:active {
  transform: scale(0.98);
}

.captcha-box:focus-visible {
  outline: 2px solid var(--gis-accent);
  outline-offset: 2px;
}

.captcha-box--busy {
  cursor: progress;
}

.captcha-box--error {
  color: var(--gis-health-warn-text);
  border-color: var(--gis-health-warn-border);
}

@media (prefers-reduced-motion: reduce) {
  .captcha-box,
  .legend-item,
  .fiducial,
  .compass-needle {
    transition: none;
  }

  .captcha-box:active,
  .legend-item:hover,
  .legend-item:focus-visible,
  .login-card:hover .fiducial,
  .login-card:focus-within .fiducial {
    transform: none;
  }
}
</style>
