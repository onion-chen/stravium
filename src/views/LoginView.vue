<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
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
  SunnyOutline,
} from '@vicons/ionicons5'
import { useTheme } from '@/composables/useTheme'
import { useAuthStore } from '@/stores/auth'
import { ApiError } from '@/types/api'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const { isLight, toggleTheme } = useTheme()

const formRef = ref<FormInst | null>(null)
const submitting = ref(false)
const errorText = ref('')
const cooldownSeconds = ref(0)
let cooldownTimer: number | null = null

const formModel = reactive({
  username: '',
  password: '',
})

const rules: FormRules = {
  username: [{ required: true, message: '请输入用户名', trigger: ['blur', 'input'] }],
  password: [{ required: true, message: '请输入口令', trigger: ['blur', 'input'] }],
}

const isCoolingDown = computed(() => cooldownSeconds.value > 0)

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

async function handleSubmit() {
  if (isCoolingDown.value || submitting.value) return
  errorText.value = ''
  try {
    await formRef.value?.validate()
  } catch {
    return
  }

  submitting.value = true
  try {
    await authStore.login({
      username: formModel.username.trim(),
      password: formModel.password,
    })
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    const target = redirect.startsWith('/') && !redirect.startsWith('/login') ? redirect : '/'
    await router.replace(target)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 40101) {
        errorText.value = '用户名或口令错误'
      } else if (err.code === 42901) {
        errorText.value = '登录失败次数超限（每分钟 5 次），请倒计时结束后重试'
        startCooldown(60)
      } else {
        errorText.value = err.traceId ? `${err.message}（traceId: ${err.traceId}）` : err.message
      }
    } else {
      errorText.value = '登录请求失败，请检查后端服务状态'
    }
  } finally {
    submitting.value = false
  }
}

onBeforeUnmount(() => {
  if (cooldownTimer !== null) {
    window.clearInterval(cooldownTimer)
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
      <div class="flex flex-col items-center mb-7 text-center">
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

      <NCard class="hud-card !rounded-xl" content-style="padding: 28px 28px 24px;">
        <NAlert
          v-if="errorText"
          :type="isCoolingDown ? 'warning' : 'error'"
          class="mb-4"
          :show-icon="true"
        >
          <span class="text-xs leading-relaxed">{{ errorText }}</span>
        </NAlert>

        <NForm
          ref="formRef"
          :model="formModel"
          :rules="rules"
          label-placement="top"
          size="large"
          @keydown.enter="handleSubmit"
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

          <NButton
            type="primary"
            block
            size="large"
            class="mt-2 shadow-[0_0_20px_rgba(34,211,238,0.22)]"
            :loading="submitting"
            :disabled="isCoolingDown"
            @click="handleSubmit"
          >
            {{ isCoolingDown ? `登录受限（${cooldownSeconds}s 后重试）` : '接入控制台' }}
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
</template>
