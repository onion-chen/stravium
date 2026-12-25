<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useTheme } from '@/composables/useTheme'

const props = withDefaults(
  defineProps<{
    /**
     * - login: 全屏地理空间粒子星网 + 旋转轨道雷达环 + 鼠标视差连线
     * - console: 低干扰坐标脉冲节点 + 极缓慢扫描光束，不影响数据阅读
     * - explore: 轻量边缘微光，不干扰地图与三维画布性能
     */
    mode?: 'login' | 'console' | 'explore'
  }>(),
  {
    mode: 'console',
  },
)

const { isLight } = useTheme()
const canvasRef = ref<HTMLCanvasElement | null>(null)

interface Particle {
  x: number
  y: number
  vx: number
  vy: number
  r: number
  phase: number
  hue: 'cyan' | 'indigo' | 'sky'
}

interface PulseNode {
  gx: number
  gy: number
  phase: number
  speed: number
}

let rafId = 0
let width = 0
let height = 0
let dpr = 1
let scanY = 0
let radarAngle = 0
let particles: Particle[] = []
let pulseNodes: PulseNode[] = []
const pointer = { x: -9999, y: -9999, active: false }
let reducedMotion = false
let mediaQuery: MediaQueryList | null = null

function seedParticles() {
  const count =
    props.mode === 'login' ? Math.min(58, Math.max(28, Math.floor((width * height) / 18000))) : 0
  particles = Array.from({ length: count }, (_, idx) => ({
    x: Math.random() * width,
    y: Math.random() * height,
    vx: (Math.random() - 0.5) * 0.34,
    vy: (Math.random() - 0.5) * 0.34,
    r: 1.2 + Math.random() * 1.9,
    phase: Math.random() * Math.PI * 2,
    hue: idx % 5 === 0 ? 'indigo' : idx % 3 === 0 ? 'sky' : 'cyan',
  }))

  const gridStep = 44
  const cols = Math.ceil(width / gridStep)
  const rows = Math.ceil(height / gridStep)
  const nodeCount = props.mode === 'console' ? 18 : props.mode === 'explore' ? 8 : 0
  pulseNodes = Array.from({ length: nodeCount }, () => ({
    gx: Math.floor(Math.random() * Math.max(1, cols)) * gridStep,
    gy: Math.floor(Math.random() * Math.max(1, rows)) * gridStep,
    phase: Math.random() * Math.PI * 2,
    speed: 0.012 + Math.random() * 0.02,
  }))
}

function resize() {
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  width = Math.max(1, rect.width)
  height = Math.max(1, rect.height)
  dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(width * dpr)
  canvas.height = Math.round(height * dpr)
  const ctx = canvas.getContext('2d')
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0)
  seedParticles()
}

function colorFor(hue: Particle['hue'], alpha: number, light: boolean): string {
  if (light) {
    if (hue === 'indigo') return `rgba(99, 102, 241, ${alpha})`
    if (hue === 'sky') return `rgba(6, 182, 212, ${alpha})`
    return `rgba(37, 99, 235, ${alpha})`
  }
  if (hue === 'indigo') return `rgba(129, 140, 248, ${alpha})`
  if (hue === 'sky') return `rgba(56, 189, 248, ${alpha})`
  return `rgba(0, 229, 255, ${alpha})`
}

function drawLoginFrame(ctx: CanvasRenderingContext2D, t: number, light: boolean) {
  const cx = width * 0.56
  const cy = height * 0.5
  const baseRadius = Math.min(width, height) * 0.44

  // Rotating orbital radar rings
  ctx.save()
  ctx.translate(cx, cy)
  const rings = [0.46, 0.72, 1.0]
  for (let i = 0; i < rings.length; i++) {
    const rad = baseRadius * rings[i]
    ctx.beginPath()
    ctx.arc(0, 0, rad, 0, Math.PI * 2)
    ctx.strokeStyle = light
      ? i === 1
        ? 'rgba(37, 99, 235, 0.14)'
        : 'rgba(6, 182, 212, 0.12)'
      : i === 1
        ? 'rgba(0, 229, 255, 0.14)'
        : 'rgba(56, 189, 248, 0.08)'
    ctx.lineWidth = 1
    ctx.setLineDash(i === 2 ? [4, 10] : [])
    ctx.stroke()
  }
  ctx.setLineDash([])

  // Radar sweep sector
  radarAngle += 0.0045
  ctx.rotate(radarAngle)
  const sweep = ctx.createRadialGradient(0, 0, 0, 0, 0, baseRadius)
  if (light) {
    sweep.addColorStop(0, 'rgba(37, 99, 235, 0.015)')
    sweep.addColorStop(1, 'rgba(37, 99, 235, 0.095)')
  } else {
    sweep.addColorStop(0, 'rgba(0, 229, 255, 0.02)')
    sweep.addColorStop(1, 'rgba(0, 229, 255, 0.12)')
  }
  ctx.beginPath()
  ctx.moveTo(0, 0)
  ctx.arc(0, 0, baseRadius, -0.32, 0)
  ctx.closePath()
  ctx.fillStyle = sweep
  ctx.fill()

  ctx.beginPath()
  ctx.moveTo(0, 0)
  ctx.lineTo(baseRadius, 0)
  ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.34)' : 'rgba(0, 229, 255, 0.42)'
  ctx.lineWidth = 1.2
  ctx.stroke()

  // Rotating arc ticks on outer ring
  ctx.beginPath()
  ctx.arc(0, 0, baseRadius * 0.72, 0.5, 1.35)
  ctx.strokeStyle = light ? 'rgba(6, 182, 212, 0.36)' : 'rgba(129, 140, 248, 0.35)'
  ctx.lineWidth = 1.8
  ctx.stroke()
  ctx.restore()

  // Moving coordinate constellation nodes + links
  const maxDist = 148
  for (let i = 0; i < particles.length; i++) {
    const p = particles[i]
    p.x += p.vx
    p.y += p.vy
    if (p.x < -10) p.x = width + 10
    if (p.x > width + 10) p.x = -10
    if (p.y < -10) p.y = height + 10
    if (p.y > height + 10) p.y = -10

    // Subtle pointer attraction
    if (pointer.active) {
      const dx = pointer.x - p.x
      const dy = pointer.y - p.y
      const dist = Math.hypot(dx, dy)
      if (dist > 8 && dist < 190) {
        p.x += (dx / dist) * 0.18
        p.y += (dy / dist) * 0.18
      }
    }

    for (let j = i + 1; j < particles.length; j++) {
      const q = particles[j]
      const dist = Math.hypot(p.x - q.x, p.y - q.y)
      if (dist < maxDist) {
        const alpha = (1 - dist / maxDist) * (light ? 0.18 : 0.22)
        ctx.beginPath()
        ctx.moveTo(p.x, p.y)
        ctx.lineTo(q.x, q.y)
        ctx.strokeStyle = light
          ? `rgba(37, 99, 235, ${alpha.toFixed(3)})`
          : `rgba(56, 189, 248, ${alpha.toFixed(3)})`
        ctx.lineWidth = 0.8
        ctx.stroke()
      }
    }

    if (pointer.active) {
      const pDist = Math.hypot(p.x - pointer.x, p.y - pointer.y)
      if (pDist < 170) {
        const alpha = (1 - pDist / 170) * (light ? 0.3 : 0.36)
        ctx.beginPath()
        ctx.moveTo(p.x, p.y)
        ctx.lineTo(pointer.x, pointer.y)
        ctx.strokeStyle = light
          ? `rgba(6, 182, 212, ${alpha.toFixed(3)})`
          : `rgba(0, 229, 255, ${alpha.toFixed(3)})`
        ctx.lineWidth = 0.9
        ctx.stroke()
      }
    }

    const pulse = 0.55 + Math.sin(t * 0.002 + p.phase) * 0.45
    ctx.beginPath()
    ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2)
    ctx.fillStyle = colorFor(p.hue, light ? 0.28 + pulse * 0.46 : 0.35 + pulse * 0.55, light)
    ctx.fill()

    if (i % 7 === 0) {
      ctx.beginPath()
      ctx.arc(p.x, p.y, p.r + 3 + pulse * 4, 0, Math.PI * 2)
      ctx.strokeStyle = colorFor(p.hue, (light ? 0.16 : 0.14) * (1 - pulse * 0.5), light)
      ctx.lineWidth = 0.8
      ctx.stroke()
    }
  }
}

function drawConsoleFrame(ctx: CanvasRenderingContext2D, light: boolean) {
  // Subtle horizontal telemetry scanline
  scanY = (scanY + 0.38) % (height + 160)
  const beamY = scanY - 80
  const beamGrad = ctx.createLinearGradient(0, beamY - 60, 0, beamY + 60)
  if (light) {
    beamGrad.addColorStop(0, 'rgba(37, 99, 235, 0)')
    beamGrad.addColorStop(
      0.5,
      props.mode === 'explore' ? 'rgba(37, 99, 235, 0.018)' : 'rgba(37, 99, 235, 0.032)',
    )
    beamGrad.addColorStop(1, 'rgba(37, 99, 235, 0)')
  } else {
    beamGrad.addColorStop(0, 'rgba(0, 229, 255, 0)')
    beamGrad.addColorStop(
      0.5,
      props.mode === 'explore' ? 'rgba(0, 229, 255, 0.025)' : 'rgba(0, 229, 255, 0.045)',
    )
    beamGrad.addColorStop(1, 'rgba(0, 229, 255, 0)')
  }
  ctx.fillStyle = beamGrad
  ctx.fillRect(0, beamY - 60, width, 120)

  // Subtle pulsing grid intersections
  for (const node of pulseNodes) {
    node.phase += node.speed
    const intensity = Math.max(0, Math.sin(node.phase))
    if (intensity < 0.05) continue
    const alpha = intensity * (light ? (props.mode === 'explore' ? 0.16 : 0.28) : props.mode === 'explore' ? 0.25 : 0.42)
    ctx.beginPath()
    ctx.arc(node.gx, node.gy, 1.4 + intensity * 1.4, 0, Math.PI * 2)
    ctx.fillStyle = light
      ? `rgba(37, 99, 235, ${alpha.toFixed(3)})`
      : `rgba(0, 229, 255, ${alpha.toFixed(3)})`
    ctx.fill()

    if (intensity > 0.72) {
      ctx.beginPath()
      ctx.arc(node.gx, node.gy, 3 + (intensity - 0.72) * 20, 0, Math.PI * 2)
      ctx.strokeStyle = light
        ? `rgba(6, 182, 212, ${(alpha * 0.5).toFixed(3)})`
        : `rgba(56, 189, 248, ${(alpha * 0.45).toFixed(3)})`
      ctx.lineWidth = 0.8
      ctx.stroke()
    }
  }
}

function render(t: number) {
  const canvas = canvasRef.value
  if (!canvas || reducedMotion || document.hidden) {
    rafId = 0
    return
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const light = isLight.value
  ctx.clearRect(0, 0, width, height)
  if (props.mode === 'login') {
    drawLoginFrame(ctx, t, light)
  } else {
    drawConsoleFrame(ctx, light)
  }
  rafId = window.requestAnimationFrame(render)
}

function startLoop() {
  stopLoop()
  if (reducedMotion || document.hidden) {
    const canvas = canvasRef.value
    const ctx = canvas?.getContext('2d')
    if (ctx) ctx.clearRect(0, 0, width, height)
    return
  }
  resize()
  rafId = window.requestAnimationFrame(render)
}

function stopLoop() {
  if (rafId) {
    window.cancelAnimationFrame(rafId)
    rafId = 0
  }
}

function handlePointerMove(e: PointerEvent) {
  if (props.mode !== 'login') return
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  pointer.x = e.clientX - rect.left
  pointer.y = e.clientY - rect.top
  pointer.active =
    pointer.x >= 0 && pointer.y >= 0 && pointer.x <= rect.width && pointer.y <= rect.height
}

function handlePointerLeave() {
  pointer.active = false
}

function handleVisibilityChange() {
  if (document.hidden) stopLoop()
  else startLoop()
}

function handleMotionChange(e: MediaQueryListEvent) {
  reducedMotion = e.matches
  startLoop()
}

watch(isLight, () => {
  if (!rafId && !reducedMotion && !document.hidden) {
    startLoop()
  }
})

onMounted(() => {
  if (typeof window === 'undefined') return
  mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  reducedMotion = mediaQuery.matches
  mediaQuery.addEventListener('change', handleMotionChange)
  window.addEventListener('resize', resize)
  window.addEventListener('pointermove', handlePointerMove, { passive: true })
  document.addEventListener('pointerleave', handlePointerLeave)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  startLoop()
})

onBeforeUnmount(() => {
  stopLoop()
  mediaQuery?.removeEventListener('change', handleMotionChange)
  window.removeEventListener('resize', resize)
  window.removeEventListener('pointermove', handlePointerMove)
  document.removeEventListener('pointerleave', handlePointerLeave)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <canvas ref="canvasRef" class="tech-ambient-canvas" aria-hidden="true" />
</template>

<style scoped>
.tech-ambient-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 0;
  transition: opacity 320ms ease;
}
</style>
