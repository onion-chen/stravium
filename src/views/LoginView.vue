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
  GlobeOutline,
  LockClosedOutline,
  MoonOutline,
  PersonOutline,
  RefreshOutline,
  ShieldCheckmarkOutline,
  SunnyOutline,
} from '@vicons/ionicons5'
import { fetchCaptcha } from '@/api/auth'
import SpotlightCard from '@/components/kinetic/SpotlightCard.vue'
import TechAmbientCanvas from '@/components/kinetic/TechAmbientCanvas.vue'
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
  return '接入控制台'
})
const captchaAriaLabel = computed(() => {
  if (captchaLoading.value) return '图形验证码加载中，点击可重新获取'
  if (!captchaReady.value) return '图形验证码加载失败，点击重试'
  return '图形验证码，点击刷新'
})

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
})

onBeforeUnmount(() => {
  unmounted = true
  // 使仍在途的验证码请求失效，避免卸载后写入状态。
  captchaRequestSeq += 1
  if (cooldownTimer !== null) {
    window.clearInterval(cooldownTimer)
    cooldownTimer = null
  }
})
</script>

<template>
  <div
    class="min-h-screen w-full flex relative overflow-hidden tech-canvas"
    :class="isLight ? 'bg-[#f4f7fb]' : 'bg-[#040711]'"
  >
    <!-- 移动端动态背景粒子层（浅色/深色自适应） -->
    <div class="lg:hidden pointer-events-none absolute inset-0 z-0 opacity-55">
      <TechAmbientCanvas mode="console" />
    </div>

    <!-- 主题切换按钮 -->
    <div class="fixed top-4 right-4 z-20">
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
        {{ isLight ? '深色主题' : '浅色工作台' }}
      </NButton>
    </div>

    <!-- 左侧登录表单栏（磨砂玻璃指挥台） -->
    <div
      class="w-full lg:w-[540px] shrink-0 flex flex-col justify-center px-6 sm:px-14 py-12 relative z-10 border-r"
      :class="
        isLight
          ? 'bg-white/84 backdrop-blur-2xl border-slate-200/80 shadow-[20px_0_60px_-28px_rgba(15,23,42,0.12)]'
          : 'bg-[#070d1c]/82 backdrop-blur-2xl border-cyan-500/18 shadow-[20px_0_60px_-24px_rgba(0,0,0,0.85)]'
      "
    >
      <div class="gis-energy-line absolute top-0 left-0 right-0" aria-hidden="true" />
      <div class="w-full max-w-[380px] mx-auto">
        <div class="flex items-center gap-3 mb-7 gis-stagger-item" style="--stagger-index: 0">
          <div
            v-if="isLight"
            class="gis-orbit-ring flex items-center justify-center w-10 h-10 rounded-xl bg-gradient-to-br from-[#2563EB] to-[#06B6D4] text-white shrink-0 shadow-[0_8px_22px_-6px_rgba(37,99,235,0.48)]"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M12 2L3 7L12 12L21 7L12 2Z" stroke="#FFFFFF" stroke-width="2" stroke-linejoin="round" />
              <path d="M3 12L12 17L21 12" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              <path d="M3 17L12 22L21 17" stroke="#CFFAFE" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </div>
          <div
            v-else
            class="gis-orbit-ring flex items-center justify-center w-10 h-10 rounded-xl bg-cyan-500/12 border border-cyan-400/55 text-cyan-300 shadow-[0_0_26px_rgba(0,229,255,0.28)]"
          >
            <NIcon size="22"><GlobeOutline /></NIcon>
          </div>
          <div>
            <span
              class="block text-lg font-bold font-display tracking-tight leading-none"
              :class="isLight ? 'text-slate-900' : 'text-slate-50'"
            >
              GIS Console
            </span>
            <span
              class="mt-1 inline-flex items-center gap-1.5 font-mono-code text-[10px] tracking-[0.16em] uppercase"
              :class="isLight ? 'text-[#2563EB]/85' : 'text-cyan-400/85'"
            >
              <span class="sonar-dot text-emerald-500" style="width: 5px; height: 5px" />
              Spatial Command
            </span>
          </div>
        </div>

        <div class="mb-7 gis-stagger-item" style="--stagger-index: 1">
          <h1 class="m-0 text-[28px] font-bold font-display tracking-tight leading-snug gis-gradient-title">
            登录控制台
          </h1>
          <p
            class="m-0 mt-1.5 text-[13px] leading-relaxed"
            :class="isLight ? 'text-slate-500' : 'text-slate-400'"
          >
            请输入管理员账号与验证码以管理空间数据与服务
          </p>
        </div>

        <div class="gis-stagger-item" style="--stagger-index: 2">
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
                  <NIcon :class="isLight ? 'text-slate-400' : 'text-cyan-400/70'"><PersonOutline /></NIcon>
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
                  <NIcon :class="isLight ? 'text-slate-400' : 'text-cyan-400/70'"><LockClosedOutline /></NIcon>
                </template>
              </NInput>
            </NFormItem>

            <NFormItem label="图形验证码" path="captchaCode">
              <div class="w-full min-w-0">
                <div class="flex flex-wrap items-center gap-2 w-full">
                  <NInput
                    v-model:value="formModel.captchaCode"
                    class="flex-1 min-w-[150px] basis-[160px]"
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
                      <NIcon :class="isLight ? 'text-slate-400' : 'text-cyan-400/70'">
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
                        <NIcon :class="isLight ? 'text-slate-400' : 'text-cyan-400/70'">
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
                    class="mt-1.5 text-xs leading-relaxed text-amber-300"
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
              class="mt-2 h-11 font-semibold kinetic-sheen"
              :loading="submitting"
              :disabled="submitDisabled"
              data-testid="login-submit"
              @click="handleSubmit"
            >
              {{ submitLabel }}
            </NButton>
          </NForm>

          <div
            class="mt-6 pt-5 border-t flex items-center justify-between text-xs"
            :class="isLight ? 'border-slate-200 text-slate-500' : 'border-cyan-500/15 text-slate-400'"
          >
            <span class="font-mono-code">Bearer Auth · TTL 7200s</span>
            <router-link
              to="/explore"
              class="font-medium no-underline transition-colors"
              :class="isLight ? 'text-[#2563EB] hover:text-[#1D4ED8]' : 'text-cyan-400 hover:text-cyan-300'"
            >
              以访客身份浏览公开地图 →
            </router-link>
          </div>
        </div>
      </div>
    </div>

    <!-- 右侧动态地理空间雷达与能力展示区（桌面端） -->
    <div
      class="hidden lg:flex flex-1 relative overflow-hidden flex-col justify-center px-16 xl:px-20"
      :class="isLight ? 'bg-[#f4f7fb]' : 'bg-[#040711]'"
    >
      <!-- 交互式地理空间粒子星网与轨道雷达画布 -->
      <TechAmbientCanvas mode="login" />

      <!-- 精致矢量等高线背景 -->
      <svg
        class="pointer-events-none absolute inset-0 w-full h-full z-[1]"
        viewBox="0 0 880 900"
        preserveAspectRatio="xMidYMid slice"
        fill="none"
        aria-hidden="true"
      >
        <defs>
          <pattern id="login-topo-grid" width="36" height="36" patternUnits="userSpaceOnUse">
            <path
              d="M 36 0 L 0 0 0 36"
              fill="none"
              :stroke="isLight ? 'rgba(37,99,235,0.065)' : 'rgba(56,189,248,0.06)'"
              stroke-width="0.7"
            />
          </pattern>
        </defs>
        <rect width="880" height="900" fill="url(#login-topo-grid)" opacity="0.75" />
        <path
          d="M-40 620 C140 500, 320 680, 520 560 C700 450, 780 510, 920 390"
          :stroke="isLight ? 'rgba(37,99,235,0.34)' : 'rgba(0,229,255,0.28)'"
          stroke-width="1.6"
          opacity="0.75"
        />
        <path
          d="M-40 680 C150 560, 340 730, 540 610 C710 505, 800 560, 920 460"
          :stroke="isLight ? 'rgba(6,182,212,0.26)' : 'rgba(99,102,241,0.2)'"
          stroke-width="1.3"
          opacity="0.78"
        />
        <path
          d="M-40 560 C160 440, 330 620, 510 500 C690 380, 790 440, 920 320"
          :stroke="isLight ? 'rgba(99,102,241,0.2)' : 'rgba(56,189,248,0.16)'"
          stroke-width="1.2"
          opacity="0.7"
        />
        <circle cx="520" cy="560" r="6" :fill="isLight ? '#2563EB' : '#00E5FF'" />
        <circle
          cx="520"
          cy="560"
          r="18"
          :stroke="isLight ? '#2563EB' : '#00E5FF'"
          stroke-width="1.2"
          opacity="0.35"
        />
        <circle cx="290" cy="595" r="5" fill="#10B981" />
        <circle cx="690" cy="480" r="5" fill="#6366F1" />
      </svg>

      <div class="relative z-10 max-w-[600px]">
        <span
          class="inline-flex items-center gap-2 px-3.5 py-1 rounded-full text-[11px] font-mono-code font-semibold tracking-[0.14em] mb-5 gis-stagger-item"
          style="--stagger-index: 0"
          :class="
            isLight
              ? 'bg-blue-50/90 text-blue-600 border border-blue-200/80 shadow-[0_6px_18px_-8px_rgba(37,99,235,0.28)]'
              : 'bg-cyan-500/10 text-cyan-300 border border-cyan-400/35 shadow-[0_0_20px_rgba(0,229,255,0.12)]'
          "
        >
          <span class="sonar-dot" style="width: 6px; height: 6px" aria-hidden="true" />
          ENTERPRISE GIS PLATFORM
        </span>
        <h2
          class="m-0 text-[38px] font-bold font-display leading-[1.28] tracking-tight gis-stagger-item gis-gradient-title"
          style="--stagger-index: 1"
        >
          统一管理六类空间资产<br />一键发布标准地图与三维服务
        </h2>
        <p
          class="m-0 mt-4 text-sm leading-relaxed gis-stagger-item"
          style="--stagger-index: 2"
          :class="isLight ? 'text-slate-600' : 'text-slate-400'"
        >
          面向矢量、栅格影像、地形、三维模型、重力场与地质钻孔数据，<br class="hidden xl:inline" />
          提供从上传入库、异步加工、配色发布到多引擎预览的全链路体验。
        </p>

        <!-- 漂浮聚光能力卡片 -->
        <div class="mt-11 grid grid-cols-1 sm:grid-cols-2 gap-4 max-w-[560px]">
          <SpotlightCard
            beam
            class="hud-card gis-float-slow gis-stagger-item"
            style="--stagger-index: 3"
          >
            <div class="flex items-center gap-3 px-4 py-3.5">
              <span class="sonar-dot text-cyan-400 shrink-0" aria-hidden="true" />
              <div>
                <div
                  class="text-[13px] font-bold font-display"
                  :class="isLight ? 'text-slate-900' : 'text-slate-50'"
                >
                  WMS / WMTS / MVT
                </div>
                <div class="text-[11px]" :class="isLight ? 'text-slate-500' : 'text-slate-400'">
                  OpenLayers 2D · 矢量瓦片秒级响应
                </div>
              </div>
            </div>
          </SpotlightCard>
          <SpotlightCard
            accent="rgba(244, 63, 94, 0.16)"
            class="hud-card hud-card-hover gis-float-delayed gis-stagger-item"
            style="--stagger-index: 4"
          >
            <div class="flex items-center gap-3 px-4 py-3.5">
              <span class="sonar-dot text-rose-400 shrink-0" aria-hidden="true" />
              <div>
                <div
                  class="text-[13px] font-bold font-display"
                  :class="isLight ? 'text-slate-900' : 'text-slate-50'"
                >
                  三维地质钻孔建模
                </div>
                <div class="text-[11px]" :class="isLight ? 'text-slate-500' : 'text-slate-400'">
                  Three.js · Cesium 双端交互预览
                </div>
              </div>
            </div>
          </SpotlightCard>
          <SpotlightCard
            accent="rgba(16, 185, 129, 0.16)"
            class="hud-card hud-card-hover gis-float-slow sm:col-span-2 sm:max-w-[310px] sm:ml-10 gis-stagger-item"
            style="--stagger-index: 5"
          >
            <div class="flex items-center gap-3 px-4 py-3.5">
              <span class="sonar-dot text-emerald-400 shrink-0" aria-hidden="true" />
              <div>
                <div
                  class="text-[13px] font-bold font-display"
                  :class="isLight ? 'text-slate-900' : 'text-slate-50'"
                >
                  DEM 地形 &amp; 3D Tiles
                </div>
                <div class="text-[11px]" :class="isLight ? 'text-slate-500' : 'text-slate-400'">
                  自动切片与白模拉伸派生
                </div>
              </div>
            </div>
          </SpotlightCard>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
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
  .captcha-box {
    transition: none;
  }

  .captcha-box:active {
    transform: none;
  }
}
</style>
