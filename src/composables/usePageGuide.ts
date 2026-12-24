import {
  computed,
  getCurrentScope,
  onScopeDispose,
  ref,
  watch,
  type ComputedRef,
  type Ref,
} from 'vue'
import type { GuideId } from '@/config/pageGuides'
import { useAuthStore } from '@/stores/auth'
import type { AdminUser } from '@/types/domain'

/**
 * 页面指引持久化（v1.11）
 *
 * 完成态按「版本 + 用户」保存：
 * - console：`gis_console_tour_done_v1_${userKey}`（全局入门指引与各页重点操作共用）
 * - explore：`gis_console_explore_tour_done_v1_${userKey}`（已登录访问 /explore 的轻量指引）
 *
 * userKey 归一化规则（响应式跟随 authStore.user）：
 * - 优先 `id:${user.id}`（id 为正数/非空字符串时）
 * - 否则 `username:${encodeURIComponent(user.username)}`
 * - 用户信息尚未加载（user 为 null / 无可用字段）时为 '' => 不自动首开、不写完成态、open() 返回 false
 *
 * 严格鉴权门控：仅当 `authStore.isAuthenticated === true` 且 userKey 就绪时启用；
 * 鉴权失效时 visible 立即为 false，定时器清理。
 */

export const PAGE_GUIDE_STORAGE_PREFIX: Record<GuideId, string> = {
  console: 'gis_console_tour_done_v1_',
  explore: 'gis_console_explore_tour_done_v1_',
}

export const PAGE_GUIDE_DEFAULT_AUTO_OPEN_DELAY = 450

export interface UsePageGuideOptions {
  /** 是否在「已鉴权 + userKey 就绪 + 未完成」时自动首开一次；默认 false */
  autoOpen?: boolean
  /** 自动首开延迟毫秒（等待布局/菜单/数据渲染），默认 450 */
  autoOpenDelay?: number
  /** 指引打开时回调（手动打开与自动首开均触发） */
  onOpen?: () => void
  /** 用户主动关闭（close）后回调 */
  onClose?: () => void
  /** 用户完成（complete）后回调 */
  onComplete?: () => void
}

export interface PageGuideController {
  guideId: GuideId
  /** authStore.isAuthenticated === true（严格布尔） */
  isAuthenticated: ComputedRef<boolean>
  /** 是否启用：等同于 isAuthenticated */
  enabled: ComputedRef<boolean>
  /** 归一化用户标识；未鉴权或用户信息未加载时为 '' */
  userKey: ComputedRef<string>
  /** 完整 localStorage 键；未鉴权或 userKey 为空时为 '' */
  storageKey: ComputedRef<string>
  /** 当前用户是否已完成/关闭过该指引（按 localStorage 完成态） */
  isDone: ComputedRef<boolean>
  /** 是否可手动打开：已鉴权且 userKey 就绪 */
  canOpen: ComputedRef<boolean>
  /** 是否满足自动首开条件：可打开且未完成 */
  canAutoOpen: ComputedRef<boolean>
  /** 指引是否可见；直接赋 true 也仅当可打开时生效（适配 v-model:show） */
  visible: Ref<boolean>
  /** 手动打开（随时重看，不受完成态限制）；未鉴权或 userKey 未就绪时返回 false */
  open: () => boolean
  /** 关闭并记该用户为已完成（刷新后不再自动弹出）；未鉴权/无 userKey 时只关闭不写状态 */
  close: () => void
  /** 完成并记为已完成、关闭 */
  complete: () => void
  /** 仅关闭，不写完成态（鉴权失效、路由切换等被动关闭） */
  dismiss: () => void
  /** 清除该用户的完成态（重置以便重看），不会自动打开；未鉴权/无 userKey 时无操作 */
  reset: () => void
  /** 若满足自动首开条件则立即打开并返回 true；否则返回 false */
  tryAutoOpen: () => boolean
  /** 取消尚未触发的自动首开定时器 */
  cancelAutoOpen: () => void
}

const DONE_VALUE = '1'

/** 模块级共享完成态：同一页面内多个 usePageGuide('console') 实例共享完成态 */
const doneRefs = new Map<string, Ref<boolean>>()
let storageListenerBound = false

function readDone(key: string): boolean {
  if (!key || typeof window === 'undefined') return false
  try {
    const raw = window.localStorage.getItem(key)
    return raw === DONE_VALUE || raw === 'true'
  } catch {
    return false
  }
}

function writeDone(key: string, done: boolean): void {
  if (!key || typeof window === 'undefined') return
  try {
    if (done) window.localStorage.setItem(key, DONE_VALUE)
    else window.localStorage.removeItem(key)
  } catch {
    // localStorage 不可用（隐私模式/配额）时仅保留内存态
  }
}

function ensureDoneRef(key: string): Ref<boolean> {
  let target = doneRefs.get(key)
  if (!target) {
    target = ref(readDone(key))
    doneRefs.set(key, target)
  }
  return target
}

function bindStorageListener(): void {
  if (storageListenerBound || typeof window === 'undefined') return
  storageListenerBound = true
  window.addEventListener('storage', (event) => {
    if (event.key === null) {
      // localStorage.clear()：全部按当前存储重读
      doneRefs.forEach((target, key) => {
        target.value = readDone(key)
      })
      return
    }
    const target = doneRefs.get(event.key)
    if (target) target.value = event.newValue === DONE_VALUE || event.newValue === 'true'
  })
}

/** 归一化用户标识：id 优先，其次 username；不可用时返回 ''（不生成临时回退 key）。 */
export function normalizeGuideUserKey(user: AdminUser | null | undefined): string {
  if (!user) return ''
  const rawId = (user as { id?: unknown }).id
  if (typeof rawId === 'number' && Number.isFinite(rawId) && rawId > 0) return `id:${rawId}`
  if (typeof rawId === 'string' && rawId.trim()) return `id:${encodeURIComponent(rawId.trim())}`
  const rawName = (user as { username?: unknown }).username
  if (typeof rawName === 'string' && rawName.trim()) {
    return `username:${encodeURIComponent(rawName.trim())}`
  }
  return ''
}

export function usePageGuide(guideId: GuideId, options: UsePageGuideOptions = {}): PageGuideController {
  const authStore = useAuthStore()
  const prefix = PAGE_GUIDE_STORAGE_PREFIX[guideId]
  const autoOpenDelay = Math.max(0, options.autoOpenDelay ?? PAGE_GUIDE_DEFAULT_AUTO_OPEN_DELAY)

  const isAuthenticated = computed<boolean>(() => authStore.isAuthenticated === true)
  const enabled = computed<boolean>(() => isAuthenticated.value === true)

  /** 响应 authStore.user 变化；未鉴权或 user 未加载时为 '' */
  const userKey = computed<string>(() => {
    if (!enabled.value) return ''
    return normalizeGuideUserKey(authStore.user)
  })

  /** 仅在已鉴权且 userKey 就绪时形成完整 key，避免出现临时/空 key 污染完成态 */
  const storageKey = computed<string>(() => {
    if (!enabled.value || !userKey.value) return ''
    return `${prefix}${userKey.value}`
  })

  const doneRef = computed<Ref<boolean> | null>(() => {
    if (!enabled.value || !storageKey.value) return null
    bindStorageListener()
    return ensureDoneRef(storageKey.value)
  })

  const isDone = computed<boolean>(() => doneRef.value?.value ?? false)
  const canOpen = computed<boolean>(() => enabled.value === true && Boolean(storageKey.value))
  const canAutoOpen = computed<boolean>(() => canOpen.value && !isDone.value)

  const openState = ref(false)

  /** 可见性：始终受鉴权与 userKey 门控；setter 同样拒绝未鉴权/无 userKey 的打开请求 */
  const visible = computed<boolean>({
    get: () => openState.value && enabled.value && canOpen.value,
    set: (value: boolean) => {
      if (value) {
        if (enabled.value && canOpen.value) openState.value = true
      } else {
        openState.value = false
      }
    },
  }) as Ref<boolean>

  let autoTimer: ReturnType<typeof setTimeout> | null = null
  let autoOpenedForKey: string | null = null

  function cancelAutoOpen(): void {
    if (autoTimer !== null) {
      clearTimeout(autoTimer)
      autoTimer = null
    }
  }

  function markDone(): void {
    if (!enabled.value || !storageKey.value) return
    ensureDoneRef(storageKey.value).value = true
    writeDone(storageKey.value, true)
  }

  function scheduleAutoOpen(): void {
    if (!options.autoOpen) return
    cancelAutoOpen()
    if (!canAutoOpen.value || openState.value) return
    const key = storageKey.value
    if (!key || autoOpenedForKey === key) return
    autoTimer = setTimeout(() => {
      autoTimer = null
      if (!canAutoOpen.value || openState.value) return
      const currentKey = storageKey.value
      if (!currentKey || autoOpenedForKey === currentKey) return
      autoOpenedForKey = currentKey
      openState.value = true
      options.onOpen?.()
    }, autoOpenDelay)
  }

  function open(): boolean {
    if (!canOpen.value) return false
    if (openState.value) return true
    cancelAutoOpen()
    autoOpenedForKey = storageKey.value
    openState.value = true
    options.onOpen?.()
    return true
  }

  function tryAutoOpen(): boolean {
    if (!enabled.value || !userKey.value || !canAutoOpen.value || visible.value) return false
    return open()
  }

  /** 关闭并记为已完成（用户主动关闭：X / Esc / 跳过） */
  function close(): void {
    const wasOpen = openState.value || visible.value
    cancelAutoOpen()
    markDone()
    openState.value = false
    if (wasOpen) options.onClose?.()
  }

  /** 完成并记为已完成（末步「完成指引」） */
  function complete(): void {
    const wasOpen = openState.value || visible.value
    cancelAutoOpen()
    markDone()
    openState.value = false
    if (wasOpen) options.onComplete?.()
  }

  /** 被动关闭：不写完成态 */
  function dismiss(): void {
    cancelAutoOpen()
    openState.value = false
  }

  /** 重置完成态（重看前可先 reset，再 open）；不会自动打开 */
  function reset(): void {
    if (!enabled.value || !storageKey.value) return
    ensureDoneRef(storageKey.value).value = false
    writeDone(storageKey.value, false)
  }

  // 鉴权失效立即收起并清理定时器；用户/存储键就绪（或切换用户）时尝试自动首开
  watch(
    [enabled, storageKey],
    ([auth, key]) => {
      if (!auth) {
        cancelAutoOpen()
        openState.value = false
        autoOpenedForKey = null
        return
      }
      if (!key) {
        // 已鉴权但 user 尚未加载：不自动打开、不生成临时 key；等待 user 就绪
        cancelAutoOpen()
        openState.value = false
        return
      }
      scheduleAutoOpen()
    },
    { immediate: true },
  )

  // 完成态变化时若定时器仍挂起，触发前会再次校验；此处无需额外处理
  if (getCurrentScope()) {
    onScopeDispose(() => {
      cancelAutoOpen()
    })
  }

  return {
    guideId,
    isAuthenticated,
    enabled,
    userKey,
    storageKey,
    isDone,
    canOpen,
    canAutoOpen,
    visible,
    open,
    close,
    complete,
    dismiss,
    reset,
    tryAutoOpen,
    cancelAutoOpen,
  }
}
