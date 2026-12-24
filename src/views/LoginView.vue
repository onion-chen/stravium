<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert,
  NButton,
  NCard,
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
    { required: true, message: '请输入图形验证码', trigger: ['blur', 'input'] },
    {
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
    class="min-h-screen w-full flex flex-col items-center justify-center p-4 tech-canvas relative overflow-hidden"
  >
    <!-- Subtle ambient orb glow -->
    <div
      class="pointer-events-none absolute -top-32 left-1/2 -translate-x-1/2 w-[560px] h-[360px] rounded-full bg-cyan-500/10 blur-[100px]"
    />
    <div
      class="pointer-events-none absolute bottom-0 right-1/4 w-[380px] h-[260px] rounded-full bg-indigo-500/10 blur-[90px]"
    />
    <div class="fixed top-4 right-4 z-20">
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
        {{ isLight ? '深色主题' : '白色主题' }}
      </NButton>
    </div>

    <div class="relative z-10 w-full max-w-[420px]">
      <div class="flex flex-col items-center mb-7 text-center gis-stagger-item" style="--stagger-index: 0">
        <div
          class="flex items-center justify-center w-14 h-14 rounded-2xl bg-cyan-500/10 border border-cyan-400/50 text-cyan-300 shadow-[0_0_28px_rgba(34,211,238,0.28)] mb-4"
        >
          <NIcon size="30"><GlobeOutline /></NIcon>
        </div>
        <div class="font-mono-code text-[11px] tracking-[0.25em] text-cyan-400/85 uppercase mb-1">
          Spatial Data Control Plane
        </div>
        <h1 class="m-0 text-2xl font-semibold text-slate-50 tracking-tight">
          GIS 数据处理控制台
        </h1>
        <p class="m-0 mt-1.5 text-xs sm:text-sm text-slate-400">
          矢量 · 栅格 · 地形 · 三维模型 · 重力与地质模型编排平台
        </p>
      </div>

      <div class="gis-stagger-item" style="--stagger-index: 1">
        <NCard class="hud-card !rounded-xl" content-style="padding: 28px 28px 24px;">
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
          <NFormItem label="管理员用户名" path="username">
            <NInput
              v-model:value="formModel.username"
              placeholder="请输入用户名"
              autocomplete="username"
              :disabled="isCoolingDown"
            >
              <template #prefix>
                <NIcon class="text-cyan-400/70"><PersonOutline /></NIcon>
              </template>
            </NInput>
          </NFormItem>

          <NFormItem label="口令" path="password">
            <NInput
              v-model:value="formModel.password"
              type="password"
              show-password-on="click"
              placeholder="请输入口令"
              autocomplete="current-password"
              :disabled="isCoolingDown"
            >
              <template #prefix>
                <NIcon class="text-cyan-400/70"><LockClosedOutline /></NIcon>
              </template>
            </NInput>
          </NFormItem>

          <NFormItem label="图形验证码" path="captchaCode">
            <div class="w-full min-w-0">
              <div class="flex flex-wrap items-center gap-2 w-full">
                <NInput
                  v-model:value="formModel.captchaCode"
                  class="flex-1 min-w-[150px] basis-[160px]"
                  placeholder="请输入图形验证码"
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
                    <NIcon class="text-cyan-400/70"><ShieldCheckmarkOutline /></NIcon>
                  </template>
                </NInput>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    class="captcha-box relative shrink-0 w-[120px] h-10 rounded-md overflow-hidden p-0"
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
                      <NIcon class="text-cyan-400/70"><RefreshOutline /></NIcon>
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
            class="mt-2 shadow-[0_0_20px_rgba(34,211,238,0.22)]"
            :loading="submitting"
            :disabled="submitDisabled"
            data-testid="login-submit"
            @click="handleSubmit"
          >
            {{ submitLabel }}
          </NButton>
        </NForm>

        <div
          class="mt-5 pt-4 border-t border-cyan-500/15 flex items-center justify-between text-xs text-slate-400"
        >
          <span class="font-mono-code">TTL 7200s · Bearer Auth</span>
          <router-link
            to="/explore"
            class="text-cyan-400 hover:text-cyan-300 no-underline transition-colors"
          >
            浏览公开图层 →
          </router-link>
        </div>
        </NCard>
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
