<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { NIcon } from 'naive-ui'
import { CloseOutline } from '@vicons/ionicons5'
import {
  DEFAULT_GUIDE_LABELS,
  type GuideCloseReason,
  type GuideLabels,
  type GuideStep,
} from '@/config/pageGuides'
import { useTheme } from '@/composables/useTheme'

/**
 * PageGuideTour：页面指引浮层（零新增第三方依赖）
 *
 * - Teleport 到 body：聚光灯遮罩（SVG mask 镂空 + 高亮描边）+ 引导卡片
 * - 目标基于 getBoundingClientRect 定位；scroll / resize / DOM 变化 / 轮询自动重定位
 * - 深/浅主题跟随 useTheme().isLight；窄屏（≤ 768px）或目标缺失/隐藏时回退居中卡片
 * - 键盘：Esc 关闭、←/→ 上/下一步（输入框聚焦时不拦截方向键）、Tab 焦点圈定
 * - 可访问性：role="dialog" + aria-modal + aria-labelledby/describedby、焦点管理、按钮 aria-label
 *
 * 稳定测试钩子：
 * - 根节点（仅可见时渲染）：data-page-guide-tour、data-guide-id、data-guide-step、data-guide-index、data-guide-total、data-guide-mode
 * - 按钮：data-guide-next / data-guide-prev / data-guide-complete / data-guide-skip / data-guide-close
 */
const props = withDefaults(
  defineProps<{
    /** 是否显示（v-model:show）；仅在 true 且存在步骤时渲染 */
    show: boolean
    /** 指引步骤（通常来自 pageGuides.ts 的常量） */
    steps: GuideStep[]
    /** 指引标识：写入 data-guide-id，并用于生成标题/描述元素 id（同页多实例需唯一） */
    tourId?: string
    /** 初始步骤索引（每次打开时生效），默认 0 */
    initialIndex?: number
    /** 每步定位前回调：可在此展开折叠侧栏/子菜单；返回 Promise 时等待完成后再测量目标 */
    beforeLocate?: (step: GuideStep, index: number) => void | Promise<void>
    /** 局部覆盖按钮/进度文案 */
    labels?: Partial<GuideLabels>
  }>(),
  {
    tourId: 'page-guide',
    initialIndex: 0,
  },
)

const emit = defineEmits<{
  (e: 'update:show', value: boolean): void
  (e: 'close', reason: GuideCloseReason): void
  (e: 'complete'): void
  (e: 'step-change', index: number, step: GuideStep): void
}>()

const NARROW_QUERY = '(max-width: 768px)'
const CARD_GAP = 14
const VIEWPORT_MARGIN = 12
const MAX_CARD_WIDTH = 384
const SPOTLIGHT_RADIUS = 12

interface GuideRect {
  left: number
  top: number
  width: number
  height: number
}

const { isLight } = useTheme()
const uid = useId()
const maskId = `pg-tour-mask-${uid.replace(/[^a-zA-Z0-9_-]/g, '')}`

const currentIndex = ref(0)
const resolvedRects = ref<GuideRect[]>([])
const cardPos = ref<{ left: number; top: number } | null>(null)
const positionReady = ref(false)
const viewport = ref({ width: 1280, height: 800 })
const isNarrow = ref(false)

const rootRef = ref<HTMLElement | null>(null)
const cardRef = ref<HTMLElement | null>(null)

const labels = computed<GuideLabels>(() => ({ ...DEFAULT_GUIDE_LABELS, ...(props.labels ?? {}) }))
const currentStep = computed<GuideStep | null>(() => props.steps[currentIndex.value] ?? null)
const isLastStep = computed(() => currentIndex.value >= props.steps.length - 1)
const isFallback = computed(() => isNarrow.value || resolvedRects.value.length === 0)
const titleId = computed(() => `${props.tourId}-title`)
const descId = computed(() => `${props.tourId}-desc`)
const progressText = computed(() =>
  labels.value.progress
    .replace('{current}', String(Math.min(currentIndex.value + 1, props.steps.length)))
    .replace('{total}', String(props.steps.length)),
)
const cardWidth = computed(() => Math.min(MAX_CARD_WIDTH, Math.max(240, viewport.value.width - 24)))
const cardStyle = computed<Record<string, string> | undefined>(() => {
  if (isFallback.value || !cardPos.value) return undefined
  return {
    left: `${cardPos.value.left}px`,
    top: `${cardPos.value.top}px`,
    width: `${cardWidth.value}px`,
  }
})

let activationToken = 0
let opened = false
let previouslyFocused: HTMLElement | null = null
let narrowMedia: MediaQueryList | null = null
let pollTimer: ReturnType<typeof setInterval> | null = null
let rafId: number | null = null
let domObserver: MutationObserver | null = null
let listenersAttached = false

function clampNumber(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), Math.max(min, max))
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') {
      setTimeout(resolve, 16)
      return
    }
    window.requestAnimationFrame(() => resolve())
  })
}

function updateViewport(): void {
  if (typeof window === 'undefined') return
  const next = { width: window.innerWidth, height: window.innerHeight }
  if (next.width !== viewport.value.width || next.height !== viewport.value.height) {
    viewport.value = next
  }
}

/** 仅在可编辑控件聚焦时不拦截方向键，避免误触输入框光标移动 */
function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  return Boolean(target.closest('[contenteditable="true"]'))
}

function queryElement(selector: string | undefined, highlightFrom?: string): HTMLElement | null {
  if (!selector || typeof document === 'undefined') return null
  let el: HTMLElement | null = null
  try {
    el = document.querySelector(selector)
  } catch {
    return null
  }
  if (!(el instanceof HTMLElement)) return null
  if (highlightFrom) {
    const wrap = el.closest(highlightFrom)
    if (wrap instanceof HTMLElement) el = wrap
  }
  const rect = el.getBoundingClientRect()
  if (rect.width < 2 || rect.height < 2) return null
  return el
}

/**
 * 解析主目标与额外目标：主目标按 target → fallbackTargets 顺序取首个可见元素；
 * 主目标缺失时整体回退居中卡片（返回空数组）；额外目标缺失则静默忽略。
 */
function resolveTargets(step: GuideStep): HTMLElement[] {
  let primary: HTMLElement | null = null
  const candidates = [step.target, ...(step.fallbackTargets ?? [])]
  for (const selector of candidates) {
    primary = queryElement(selector, step.highlightFrom)
    if (primary) break
  }
  if (!primary) return []
  const targets: HTMLElement[] = [primary]
  for (const selector of step.extraTargets ?? []) {
    const extra = queryElement(selector, step.highlightFrom)
    if (extra && extra !== primary && !targets.includes(extra)) targets.push(extra)
  }
  return targets
}

function buildRects(step: GuideStep, targets: HTMLElement[]): GuideRect[] {
  const padding = step.padding ?? 8
  const rects: GuideRect[] = []
  for (const el of targets) {
    const rect = el.getBoundingClientRect()
    if (rect.width < 2 || rect.height < 2) continue
    rects.push({
      left: rect.left - padding,
      top: rect.top - padding,
      width: rect.width + padding * 2,
      height: rect.height + padding * 2,
    })
  }
  return rects
}

function sameRect(a: GuideRect, b: GuideRect): boolean {
  return (
    Math.abs(a.left - b.left) < 0.5 &&
    Math.abs(a.top - b.top) < 0.5 &&
    Math.abs(a.width - b.width) < 0.5 &&
    Math.abs(a.height - b.height) < 0.5
  )
}

function sameRects(a: GuideRect[], b: GuideRect[]): boolean {
  if (a.length !== b.length) return false
  return a.every((rect, index) => sameRect(rect, b[index]))
}

/** 依据主目标高亮框计算卡片位置：先找完整放得下的方向，否则按上下空间择优并夹紧到视口内 */
function computeCardPosition(rect: GuideRect): { left: number; top: number } | null {
  const { width: vw, height: vh } = viewport.value
  if (vw <= 0 || vh <= 0) return null
  const cardW = cardWidth.value
  const cardEl = cardRef.value
  const cardH = cardEl ? cardEl.getBoundingClientRect().height : 228
  const gap = CARD_GAP
  const margin = VIEWPORT_MARGIN
  const clampX = (x: number) => clampNumber(x, margin, vw - cardW - margin)
  const clampY = (y: number) => clampNumber(y, margin, vh - cardH - margin)
  const cx = rect.left + rect.width / 2
  const cy = rect.top + rect.height / 2
  const bottomEdge = rect.top + rect.height
  const rightEdge = rect.left + rect.width

  type Direction = 'right' | 'left' | 'bottom' | 'top'
  const order: Direction[] = []
  if (rightEdge <= vw * 0.42) order.push('right', 'bottom', 'top', 'left')
  else if (bottomEdge <= Math.min(150, vh * 0.24)) order.push('bottom', 'top', 'right', 'left')
  else order.push('bottom', 'top', 'right', 'left')

  const tryDirection = (direction: Direction): { left: number; top: number } | null => {
    switch (direction) {
      case 'right':
        if (rightEdge + gap + cardW <= vw - margin) {
          return { left: Math.round(rightEdge + gap), top: Math.round(clampY(cy - cardH / 2)) }
        }
        return null
      case 'left':
        if (rect.left - gap - cardW >= margin) {
          return { left: Math.round(rect.left - gap - cardW), top: Math.round(clampY(cy - cardH / 2)) }
        }
        return null
      case 'bottom':
        if (bottomEdge + gap + cardH <= vh - margin) {
          return { left: Math.round(clampX(cx - cardW / 2)), top: Math.round(bottomEdge + gap) }
        }
        return null
      case 'top':
        if (rect.top - gap - cardH >= margin) {
          return { left: Math.round(clampX(cx - cardW / 2)), top: Math.round(rect.top - gap - cardH) }
        }
        return null
      default:
        return null
    }
  }

  for (const direction of order) {
    const position = tryDirection(direction)
    if (position) return position
  }

  // 目标过大或空间不足：按上下可用空间择优，并夹紧到视口内（允许卡片覆盖目标的一部分）
  const spaceBelow = vh - bottomEdge - gap - margin
  const spaceAbove = rect.top - gap - margin
  if (spaceBelow >= spaceAbove) {
    return { left: Math.round(clampX(cx - cardW / 2)), top: Math.round(clampY(bottomEdge + gap)) }
  }
  return { left: Math.round(clampX(cx - cardW / 2)), top: Math.round(clampY(rect.top - gap - cardH)) }
}

/** 将当前步骤的测量结果写入响应式状态（位置未变化时不触发重渲染） */
function applyGeometry(step: GuideStep, targets: HTMLElement[]): void {
  const rects = buildRects(step, targets)
  if (!rects.length) {
    if (resolvedRects.value.length) resolvedRects.value = []
    if (cardPos.value !== null) cardPos.value = null
    positionReady.value = true
    return
  }
  const primaryChanged = !sameRects(resolvedRects.value, rects)
  if (primaryChanged) resolvedRects.value = rects
  // 需要测量卡片真实高度：若卡片刚切换为聚光灯模式，先让 DOM 应用新宽度
  const nextPosition = computeCardPosition(rects[0])
  const posChanged =
    nextPosition === null
      ? cardPos.value !== null
      : cardPos.value === null ||
        Math.abs(cardPos.value.left - nextPosition.left) >= 1 ||
        Math.abs(cardPos.value.top - nextPosition.top) >= 1
  if (posChanged) cardPos.value = nextPosition
  positionReady.value = true
}

/** 仅重新测量（滚动/缩放/DOM 变化/轮询），不重新执行 beforeLocate */
function measureNow(): void {
  if (!opened || !props.show) return
  updateViewport()
  const step = currentStep.value
  if (!step) return
  if (isNarrow.value) {
    if (resolvedRects.value.length) resolvedRects.value = []
    if (cardPos.value !== null) cardPos.value = null
    positionReady.value = true
    return
  }
  applyGeometry(step, resolveTargets(step))
}

function scheduleMeasure(): void {
  if (rafId !== null || typeof window === 'undefined') return
  rafId = window.requestAnimationFrame(() => {
    rafId = null
    measureNow()
  })
}

function scrollPrimaryIntoView(targets: HTMLElement[]): boolean {
  const primary = targets[0]
  if (!primary) return false
  const rect = primary.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const outside = rect.top < 6 || rect.left < 2 || rect.bottom > vh - 6 || rect.right > vw - 2
  if (!outside) return false
  try {
    primary.scrollIntoView({ block: 'center', inline: 'nearest' })
  } catch {
    // 某些环境不支持 ScrollIntoViewOptions；忽略，仅用当前可见区域
  }
  return true
}

/** 激活某一步：先执行 beforeLocate（展开侧栏/菜单），再等待目标出现并测量、定位卡片 */
async function activateStep(index: number): Promise<void> {
  const step = props.steps[index]
  if (!step) return
  const token = ++activationToken
  currentIndex.value = index
  positionReady.value = false
  emit('step-change', index, step)
  try {
    await props.beforeLocate?.(step, index)
  } catch {
    // beforeLocate 失败不应阻塞指引展示
  }
  if (token !== activationToken || !opened) return
  await nextTick()

  if (isNarrow.value) {
    resolvedRects.value = []
    cardPos.value = null
    positionReady.value = true
    await ensureCardFocus()
    return
  }

  let rects: GuideRect[] = []
  for (let attempt = 0; attempt < 8; attempt += 1) {
    if (token !== activationToken || !opened) return
    updateViewport()
    const targets = resolveTargets(step)
    if (targets.length) {
      if (attempt === 0 && scrollPrimaryIntoView(targets)) {
        await nextFrame()
        await nextTick()
        if (token !== activationToken || !opened) return
      }
      rects = buildRects(step, targets)
      if (rects.length) break
    }
    await wait(45)
  }
  if (token !== activationToken || !opened) return

  resolvedRects.value = rects
  if (rects.length) {
    // 等卡片渲染出新内容/宽度后再测量卡片高度
    await nextTick()
    if (token !== activationToken || !opened) return
    positionReady.value = true
    const position = computeCardPosition(rects[0])
    cardPos.value = position
  } else {
    cardPos.value = null
    positionReady.value = true
  }
  await nextTick()
  if (token !== activationToken || !opened) return
  // 目标尺寸可能在渲染后变化（例如字体、换行），再做一次无副作用测量
  scheduleMeasure()
  await ensureCardFocus()
}

async function ensureCardFocus(): Promise<void> {
  await nextTick()
  if (!opened || !props.show) return
  const card = cardRef.value
  if (!card) return
  if (card.contains(document.activeElement)) return
  card.focus({ preventScroll: true })
}

function getFocusableItems(): HTMLElement[] {
  const card = cardRef.value
  if (!card) return []
  const selector =
    'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  return Array.from(card.querySelectorAll<HTMLElement>(selector)).filter(
    (el) => el.offsetWidth > 0 || el.offsetHeight > 0,
  )
}

function trapFocus(event: KeyboardEvent): void {
  const card = cardRef.value
  if (!card) return
  event.preventDefault()
  event.stopPropagation()
  const items = getFocusableItems()
  if (!items.length) {
    card.focus({ preventScroll: true })
    return
  }
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
  let index = active ? items.indexOf(active) : -1
  if (event.shiftKey) {
    index = index <= 0 ? items.length - 1 : index - 1
  } else {
    index = index === -1 || index >= items.length - 1 ? 0 : index + 1
  }
  items[index]?.focus({ preventScroll: true })
}

function handleGlobalKeydown(event: KeyboardEvent): void {
  if (!props.show || !opened) return
  if (event.defaultPrevented || event.isComposing) return
  const key = event.key
  if (key === 'Escape' || key === 'Esc') {
    event.preventDefault()
    event.stopPropagation()
    requestClose('esc')
    return
  }
  if (event.altKey || event.ctrlKey || event.metaKey) return
  if (key === 'Tab') {
    trapFocus(event)
    return
  }
  if (key === 'ArrowLeft' || key === 'ArrowRight') {
    if (isEditableTarget(event.target)) return
    event.preventDefault()
    event.stopPropagation()
    if (key === 'ArrowLeft') goPrev()
    else if (!isLastStep.value) goNext()
  }
}

function handleScrollOrResize(): void {
  updateViewport()
  scheduleMeasure()
}

function handleNarrowChange(event: MediaQueryListEvent): void {
  isNarrow.value = event.matches
  scheduleMeasure()
}

function setupNarrowListener(): void {
  if (typeof window === 'undefined' || narrowMedia) return
  if (typeof window.matchMedia === 'function') {
    narrowMedia = window.matchMedia(NARROW_QUERY)
    isNarrow.value = narrowMedia.matches
    if (typeof narrowMedia.addEventListener === 'function') {
      narrowMedia.addEventListener('change', handleNarrowChange)
    } else if (typeof narrowMedia.addListener === 'function') {
      narrowMedia.addListener(handleNarrowChange)
    }
  } else {
    isNarrow.value = window.innerWidth <= 768
  }
}

function teardownNarrowListener(): void {
  if (!narrowMedia) return
  if (typeof narrowMedia.removeEventListener === 'function') {
    narrowMedia.removeEventListener('change', handleNarrowChange)
  } else if (typeof narrowMedia.removeListener === 'function') {
    narrowMedia.removeListener(handleNarrowChange)
  }
  narrowMedia = null
}

function observeDom(): void {
  if (domObserver || typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
  const root = document.getElementById('app') ?? document.body
  if (!root) return
  domObserver = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      if (rootRef.value && mutation.target instanceof Node && rootRef.value.contains(mutation.target)) {
        continue
      }
      scheduleMeasure()
      return
    }
  })
  domObserver.observe(root, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['class', 'style', 'hidden', 'aria-expanded', 'data-tour'],
  })
}

function attachListeners(): void {
  if (listenersAttached || typeof window === 'undefined') return
  listenersAttached = true
  window.addEventListener('keydown', handleGlobalKeydown, true)
  window.addEventListener('resize', handleScrollOrResize, { passive: true })
  window.addEventListener('scroll', handleScrollOrResize, { capture: true, passive: true })
  window.addEventListener('orientationchange', handleScrollOrResize, { passive: true })
  // 兜底轮询：侧栏展开/收起等 CSS 过渡期间元素位置变化不一定触发 scroll/resize/mutation
  pollTimer = setInterval(() => {
    measureNow()
  }, 160)
  observeDom()
}

function detachListeners(): void {
  if (!listenersAttached || typeof window === 'undefined') return
  listenersAttached = false
  window.removeEventListener('keydown', handleGlobalKeydown, true)
  window.removeEventListener('resize', handleScrollOrResize)
  window.removeEventListener('scroll', handleScrollOrResize, true)
  window.removeEventListener('orientationchange', handleScrollOrResize)
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  if (rafId !== null) {
    window.cancelAnimationFrame(rafId)
    rafId = null
  }
  domObserver?.disconnect()
  domObserver = null
}

function restoreFocus(): void {
  const previous = previouslyFocused
  previouslyFocused = null
  if (!previous) return
  void nextTick(() => {
    if (opened) return
    if (previous.isConnected) {
      try {
        previous.focus({ preventScroll: true })
      } catch {
        // 忽略已卸载/不可聚焦元素
      }
    }
  })
}

function clampIndex(index: number): number {
  if (!Number.isFinite(index) || props.steps.length === 0) return 0
  return Math.min(Math.max(0, Math.trunc(index)), props.steps.length - 1)
}

async function openTour(): Promise<void> {
  if (typeof window === 'undefined' || opened) return
  opened = true
  previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
  setupNarrowListener()
  updateViewport()
  attachListeners()
  positionReady.value = false
  resolvedRects.value = []
  cardPos.value = null
  currentIndex.value = clampIndex(props.initialIndex)
  if (!props.steps.length) return
  await activateStep(currentIndex.value)
}

function closeTour(restore = true): void {
  if (!opened) {
    detachListeners()
    return
  }
  opened = false
  activationToken += 1
  detachListeners()
  positionReady.value = false
  resolvedRects.value = []
  cardPos.value = null
  if (restore) restoreFocus()
  else previouslyFocused = null
}

function goNext(): void {
  if (!props.show || isLastStep.value) return
  void activateStep(currentIndex.value + 1)
}

function goPrev(): void {
  if (!props.show || currentIndex.value <= 0) return
  void activateStep(currentIndex.value - 1)
}

function requestClose(reason: GuideCloseReason): void {
  if (!props.show) return
  // 先通知业务（持久化完成态），再同步 v-model；保证使用 v-model:show + @close 时父级仍能感知打开态
  emit('close', reason)
  emit('update:show', false)
}

function handlePrimary(): void {
  if (isLastStep.value) {
    if (!props.show) return
    emit('complete')
    emit('update:show', false)
    return
  }
  goNext()
}

watch(
  () => props.show,
  (show) => {
    if (show) void openTour()
    else closeTour(true)
  },
)

watch(
  () => props.steps,
  (steps) => {
    if (!props.show || !opened) return
    if (!steps.length) return
    if (currentIndex.value >= steps.length) currentIndex.value = 0
    void activateStep(currentIndex.value)
  },
)

onMounted(() => {
  setupNarrowListener()
  updateViewport()
  if (props.show) void openTour()
})

onBeforeUnmount(() => {
  closeTour(false)
  teardownNarrowListener()
})

defineExpose({
  currentIndex,
  goNext,
  goPrev,
  open: openTour,
  close: () => requestClose('button'),
})
</script>

<template>
  <Teleport to="body">
    <Transition name="gis-overlay">
      <div
        v-if="show && currentStep"
      ref="rootRef"
      class="pg-root"
      :class="isLight ? 'pg-root--light' : 'pg-root--dark'"
      data-page-guide-tour
      :data-guide-id="tourId"
      :data-guide-step="currentStep.id"
      :data-guide-index="currentIndex"
      :data-guide-total="steps.length"
      :data-guide-mode="isFallback ? 'centered' : 'spotlight'"
    >
      <!-- 拦截底层交互（模态语义），不响应点击关闭以免误触丢失指引 -->
      <div class="pg-blocker" aria-hidden="true" />

      <!-- 聚光灯：SVG mask 镂空所有高亮目标，其余区域覆盖半透明遮罩 -->
      <template v-if="!isFallback">
        <svg class="pg-dim" aria-hidden="true" focusable="false">
          <defs>
            <mask
              :id="maskId"
              maskUnits="userSpaceOnUse"
              maskContentUnits="userSpaceOnUse"
              x="0"
              y="0"
              :width="viewport.width"
              :height="viewport.height"
            >
              <rect x="0" y="0" :width="viewport.width" :height="viewport.height" fill="#ffffff" />
              <rect
                v-for="(rect, index) in resolvedRects"
                :key="`mask-${index}`"
                :x="rect.left"
                :y="rect.top"
                :width="rect.width"
                :height="rect.height"
                :rx="SPOTLIGHT_RADIUS"
                fill="#000000"
              />
            </mask>
          </defs>
          <rect
            class="pg-dim__fill"
            x="0"
            y="0"
            :width="viewport.width"
            :height="viewport.height"
            :mask="`url(#${maskId})`"
          />
        </svg>
        <div
          v-for="(rect, index) in resolvedRects"
          :key="`ring-${index}`"
          class="pg-spotlight"
          :class="{ 'is-primary': index === 0 }"
          :style="{
            left: `${rect.left}px`,
            top: `${rect.top}px`,
            width: `${rect.width}px`,
            height: `${rect.height}px`,
          }"
          aria-hidden="true"
        />
      </template>
      <div v-else class="pg-backdrop" aria-hidden="true" />

      <!-- 引导卡片 -->
      <div
        ref="cardRef"
        class="pg-card"
        :class="{ 'is-fallback': isFallback, 'is-ready': positionReady }"
        :style="cardStyle"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        :aria-describedby="descId"
        tabindex="-1"
      >
        <div class="pg-card__head">
          <div class="pg-card__meta">
            <span class="pg-card__badge">
              <span class="pg-card__badge-dot" aria-hidden="true" />
              页面指引
            </span>
            <span class="pg-card__progress font-mono-code" role="status" aria-live="polite">
              {{ progressText }}
            </span>
          </div>
          <button
            type="button"
            class="pg-icon-btn"
            data-guide-close
            :aria-label="labels.close"
            :title="labels.close"
            @click="requestClose('button')"
          >
            <NIcon size="16"><CloseOutline /></NIcon>
          </button>
        </div>

        <div class="pg-card__body">
          <h2 :id="titleId" class="pg-card__title">{{ currentStep.title }}</h2>
          <p :id="descId" class="pg-card__desc">{{ currentStep.description }}</p>
          <p v-if="currentStep.hint" class="pg-card__hint">
            <span class="pg-card__hint-dot" aria-hidden="true" />
            <span>{{ currentStep.hint }}</span>
          </p>
        </div>

        <div class="pg-card__dots" aria-hidden="true">
          <span
            v-for="(step, index) in steps"
            :key="step.id"
            class="pg-dot"
            :class="{ 'is-active': index === currentIndex, 'is-done': index < currentIndex }"
          />
        </div>

        <div class="pg-card__foot">
          <button
            type="button"
            class="pg-btn pg-btn--ghost"
            data-guide-skip
            :aria-label="labels.skip"
            @click="requestClose('skip')"
          >
            {{ labels.skip }}
          </button>
          <div class="pg-card__nav">
            <button
              v-if="currentIndex > 0"
              type="button"
              class="pg-btn pg-btn--secondary"
              data-guide-prev
              :aria-label="labels.prev"
              @click="goPrev"
            >
              {{ labels.prev }}
            </button>
            <button
              type="button"
              class="pg-btn pg-btn--primary"
              :data-guide-next="!isLastStep ? '' : undefined"
              :data-guide-complete="isLastStep ? '' : undefined"
              :aria-label="isLastStep ? labels.complete : labels.next"
              @click="handlePrimary"
            >
              {{ isLastStep ? labels.complete : labels.next }}
            </button>
          </div>
        </div>
      </div>
    </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.pg-root {
  position: fixed;
  inset: 0;
  z-index: 4000;
  pointer-events: none;
  font-family: 'Fira Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
    'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
  -webkit-font-smoothing: antialiased;
}

.pg-root--dark {
  --pg-overlay: rgba(3, 7, 18, 0.72);
  --pg-card-bg: linear-gradient(180deg, #101c33 0%, #0a1326 100%);
  --pg-card-border: rgba(34, 211, 238, 0.42);
  --pg-card-shadow: 0 28px 64px -20px rgba(0, 0, 0, 0.8), 0 0 0 1px rgba(34, 211, 238, 0.08),
    0 0 32px -12px rgba(34, 211, 238, 0.35);
  --pg-title: #f1f5f9;
  --pg-desc: #cbd5e1;
  --pg-muted: #8ea2ba;
  --pg-accent: #22d3ee;
  --pg-accent-soft: rgba(34, 211, 238, 0.16);
  --pg-accent-glow: rgba(34, 211, 238, 0.4);
  --pg-primary-bg: linear-gradient(180deg, #2dd4ef 0%, #06b6d4 100%);
  --pg-primary-text: #04131f;
  --pg-primary-shadow: 0 6px 18px -8px rgba(34, 211, 238, 0.6);
  --pg-secondary-bg: rgba(148, 163, 184, 0.1);
  --pg-secondary-border: rgba(148, 163, 184, 0.24);
  --pg-secondary-text: #e2e8f0;
  --pg-secondary-hover: rgba(148, 163, 184, 0.18);
  --pg-ghost-text: #94a3b8;
  --pg-ghost-hover: rgba(148, 163, 184, 0.12);
  --pg-hint-bg: rgba(34, 211, 238, 0.08);
  --pg-hint-border: rgba(34, 211, 238, 0.22);
  --pg-hint-text: #a5f3fc;
  --pg-dot: rgba(148, 163, 184, 0.32);
  --pg-dot-done: rgba(34, 211, 238, 0.55);
  --pg-icon-bg: rgba(148, 163, 184, 0.1);
  --pg-icon-hover: rgba(148, 163, 184, 0.2);
  --pg-icon-text: #94a3b8;
  --pg-focus-ring: rgba(34, 211, 238, 0.65);
}

.pg-root--light {
  --pg-overlay: rgba(15, 23, 42, 0.42);
  --pg-card-bg: linear-gradient(180deg, #ffffff 0%, #f7fbff 100%);
  --pg-card-border: rgba(8, 145, 178, 0.32);
  --pg-card-shadow: 0 28px 64px -24px rgba(15, 23, 42, 0.4), 0 0 0 1px rgba(8, 145, 178, 0.06),
    0 0 28px -14px rgba(8, 145, 178, 0.35);
  --pg-title: #0f172a;
  --pg-desc: #475569;
  --pg-muted: #64748b;
  --pg-accent: #0891b2;
  --pg-accent-soft: rgba(8, 145, 178, 0.14);
  --pg-accent-glow: rgba(8, 145, 178, 0.32);
  --pg-primary-bg: linear-gradient(180deg, #0891b2 0%, #0e7490 100%);
  --pg-primary-text: #ffffff;
  --pg-primary-shadow: 0 8px 18px -10px rgba(8, 145, 178, 0.65);
  --pg-secondary-bg: #ffffff;
  --pg-secondary-border: rgba(15, 23, 42, 0.16);
  --pg-secondary-text: #334155;
  --pg-secondary-hover: #f1f5f9;
  --pg-ghost-text: #64748b;
  --pg-ghost-hover: rgba(15, 23, 42, 0.06);
  --pg-hint-bg: rgba(8, 145, 178, 0.06);
  --pg-hint-border: rgba(8, 145, 178, 0.2);
  --pg-hint-text: #0e7490;
  --pg-dot: rgba(100, 116, 139, 0.28);
  --pg-dot-done: rgba(8, 145, 178, 0.5);
  --pg-icon-bg: rgba(15, 23, 42, 0.05);
  --pg-icon-hover: rgba(15, 23, 42, 0.1);
  --pg-icon-text: #64748b;
  --pg-focus-ring: rgba(8, 145, 178, 0.6);
}

.pg-blocker {
  position: fixed;
  inset: 0;
  z-index: 0;
  pointer-events: auto;
  cursor: default;
}

.pg-backdrop {
  position: fixed;
  inset: 0;
  z-index: 0;
  pointer-events: none;
  background: var(--pg-overlay);
}

.pg-dim {
  position: fixed;
  inset: 0;
  z-index: 0;
  display: block;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.pg-dim__fill {
  fill: var(--pg-overlay);
}

.pg-spotlight {
  position: fixed;
  z-index: 1;
  box-sizing: border-box;
  border-radius: 12px;
  border: 1.5px solid var(--pg-accent);
  box-shadow: 0 0 0 4px var(--pg-accent-soft), 0 0 32px -2px var(--pg-accent-glow);
  pointer-events: none;
  transition:
    left 240ms var(--gis-ease-out),
    top 240ms var(--gis-ease-out),
    width 240ms var(--gis-ease-out),
    height 240ms var(--gis-ease-out);
}

.pg-card {
  position: fixed;
  z-index: 2;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: min(384px, calc(100vw - 32px));
  padding: 16px 18px 14px;
  border-radius: 14px;
  border: 1px solid var(--pg-card-border);
  background: var(--pg-card-bg);
  box-shadow: var(--pg-card-shadow);
  color: var(--pg-title);
  text-align: left;
  pointer-events: auto;
  outline: none;
  opacity: 0;
  transform: translateY(6px);
  transform-origin: center;
  transition:
    opacity 200ms var(--gis-ease-out),
    transform 220ms var(--gis-ease-out);
  overflow: hidden;
}

.pg-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 18px;
  right: 18px;
  height: 1px;
  background: linear-gradient(90deg, transparent, var(--pg-accent), transparent);
  opacity: 0.85;
  pointer-events: none;
}

.pg-card.is-ready {
  opacity: 1;
  transform: none;
}

.pg-card.is-fallback {
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: min(400px, calc(100vw - 32px));
}

.pg-card.is-fallback.is-ready {
  transform: translate(-50%, -50%);
}

.pg-card:focus-visible {
  box-shadow: var(--pg-card-shadow), 0 0 0 2px var(--pg-focus-ring);
}

.pg-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.pg-card__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.pg-card__badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 8px 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--pg-hint-border);
  background: var(--pg-hint-bg);
  color: var(--pg-hint-text);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.14em;
  line-height: 16px;
  white-space: nowrap;
}

.pg-card__badge-dot {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--pg-accent);
  box-shadow: 0 0 8px var(--pg-accent-glow);
}

.pg-card__progress {
  font-size: 11px;
  line-height: 16px;
  color: var(--pg-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.pg-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 26px;
  height: 26px;
  margin: -2px -4px -2px 0;
  padding: 0;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--pg-icon-text);
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.pg-icon-btn:hover {
  background: var(--pg-icon-hover);
  color: var(--pg-title);
}

.pg-icon-btn:focus-visible,
.pg-btn:focus-visible {
  outline: 2px solid var(--pg-focus-ring);
  outline-offset: 2px;
}

.pg-card__body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}

.pg-card__title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.01em;
  color: var(--pg-title);
}

.pg-card__desc {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.72;
  color: var(--pg-desc);
  word-break: break-word;
}

.pg-card__hint {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin: 1px 0 0;
  padding: 7px 9px;
  border-radius: 8px;
  border: 1px dashed var(--pg-hint-border);
  background: var(--pg-hint-bg);
  color: var(--pg-hint-text);
  font-size: 11px;
  line-height: 1.6;
}

.pg-card__hint-dot {
  flex: none;
  width: 4px;
  height: 4px;
  margin-top: 6px;
  border-radius: 999px;
  background: var(--pg-accent);
}

.pg-card__dots {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 1px;
}

.pg-dot {
  width: 6px;
  height: 4px;
  border-radius: 999px;
  background: var(--pg-dot);
  transition: width 0.18s ease, background-color 0.18s ease;
}

.pg-dot.is-done {
  background: var(--pg-dot-done);
}

.pg-dot.is-active {
  width: 18px;
  background: var(--pg-accent);
  box-shadow: 0 0 8px var(--pg-accent-glow);
}

.pg-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 1px;
}

.pg-card__nav {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-left: auto;
}

.pg-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 30px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid transparent;
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease,
    box-shadow 0.15s ease, transform 0.1s ease;
}

.pg-btn:active {
  transform: translateY(0.5px);
}

.pg-btn--ghost {
  padding: 0 8px;
  margin-left: -8px;
  border-color: transparent;
  background: transparent;
  color: var(--pg-ghost-text);
}

.pg-btn--ghost:hover {
  background: var(--pg-ghost-hover);
  color: var(--pg-title);
}

.pg-btn--secondary {
  border-color: var(--pg-secondary-border);
  background: var(--pg-secondary-bg);
  color: var(--pg-secondary-text);
}

.pg-btn--secondary:hover {
  background: var(--pg-secondary-hover);
}

.pg-btn--primary {
  padding: 0 14px;
  border-color: transparent;
  background: var(--pg-primary-bg);
  color: var(--pg-primary-text);
  font-weight: 600;
  box-shadow: var(--pg-primary-shadow);
}

.pg-btn--primary:hover {
  filter: brightness(1.06);
}

@media (max-width: 768px) {
  .pg-card {
    width: calc(100vw - 32px);
  }

  .pg-card__title {
    font-size: 15px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .pg-spotlight,
  .pg-card,
  .pg-btn,
  .pg-icon-btn,
  .pg-dot {
    transition: none;
  }

  .pg-card:not(.is-fallback) {
    transform: none;
  }
}
</style>
