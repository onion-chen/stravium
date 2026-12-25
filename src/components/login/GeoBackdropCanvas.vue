<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useTheme } from '@/composables/useTheme'

export type GeoAssetLayer =
  | 'vector'
  | 'imagery'
  | 'terrain'
  | 'model3d'
  | 'gravity'
  | 'geology'

const props = withDefaults(
  defineProps<{
    /** 左侧图例悬停时联动高亮对应的地理要素层 */
    activeLayer?: GeoAssetLayer | null
  }>(),
  {
    activeLayer: null,
  },
)

const { isLight } = useTheme()
const canvasRef = ref<HTMLCanvasElement | null>(null)

interface Segment {
  x1: number
  y1: number
  x2: number
  y2: number
}

interface ContourLevel {
  level: number
  isIndex: boolean
  ratio: number
  segments: Segment[]
}

interface ControlPoint {
  id: string
  /** 归一化画布坐标 (0..1) */
  nx: number
  ny: number
  kind: 'peak' | 'cp' | 'bm'
  label: string
  elevation?: string
}

interface TileInfo {
  col: number
  row: number
  tileX: number
  tileY: number
  z: number
}

const LON_MIN = 114
const LON_MAX = 120
const LAT_MIN = 38
const LAT_MAX = 42

/** 确定性测绘控制点与山峰高程点（避开右侧登录卡中心区以保持清晰阅读） */
const CONTROL_POINTS: ControlPoint[] = [
  { id: 'pk-west', nx: 0.14, ny: 0.28, kind: 'peak', label: '1,284 m', elevation: '1,284 m' },
  { id: 'pk-south', nx: 0.34, ny: 0.77, kind: 'peak', label: '962 m', elevation: '962 m' },
  { id: 'pk-east', nx: 0.91, ny: 0.24, kind: 'peak', label: '748 m', elevation: '748 m' },
  { id: 'cp-01', nx: 0.08, ny: 0.62, kind: 'cp', label: 'CP-01' },
  { id: 'cp-02', nx: 0.45, ny: 0.2, kind: 'cp', label: 'CP-02' },
  { id: 'bm-04', nx: 0.52, ny: 0.84, kind: 'bm', label: 'BM-04' },
  { id: 'cp-03', nx: 0.88, ny: 0.76, kind: 'cp', label: 'CP-03' },
]

/** 测绘三角网边（索引对应 CONTROL_POINTS） */
const TRIANGULATION_EDGES: Array<[number, number]> = [
  [0, 3],
  [0, 4],
  [0, 1],
  [3, 1],
  [1, 4],
  [1, 5],
  [4, 2],
  [5, 6],
  [2, 6],
]

const PEAKS = [
  { nx: 0.14, ny: 0.28, sx: 0.19, sy: 0.25, h: 1.0 },
  { nx: 0.28, ny: 0.36, sx: 0.13, sy: 0.18, h: 0.54 },
  { nx: 0.34, ny: 0.77, sx: 0.18, sy: 0.2, h: 0.78 },
  { nx: 0.11, ny: 0.72, sx: 0.15, sy: 0.19, h: 0.46 },
  { nx: 0.91, ny: 0.24, sx: 0.16, sy: 0.24, h: 0.68 },
  { nx: 0.86, ny: 0.8, sx: 0.16, sy: 0.2, h: 0.52 },
]

let width = 0
let height = 0
let dpr = 1
let rafId = 0
let resizeObserver: ResizeObserver | null = null
let mediaQuery: MediaQueryList | null = null
let reducedMotion = false
let contours: ContourLevel[] = []
let satProgress = 0.24
let radarAngle = 0
let contourWavePhase = 0
let pulseClock = 0
let lastTime = 0
const ALL_LAYERS: GeoAssetLayer[] = [
  'vector',
  'imagery',
  'terrain',
  'model3d',
  'gravity',
  'geology',
]
const layerAlphas: Record<GeoAssetLayer, number> = {
  vector: 0,
  imagery: 0,
  terrain: 0,
  model3d: 0,
  gravity: 0,
  geology: 0,
}

const pointer = {
  x: -9999,
  y: -9999,
  smoothX: -9999,
  smoothY: -9999,
  alpha: 0,
  active: false,
}

/** 沿三角网边流淌的测绘信号脉冲 */
const EDGE_PULSES = [
  { edgeIdx: 0, speed: 0.22, offset: 0.1 },
  { edgeIdx: 2, speed: 0.18, offset: 0.55 },
  { edgeIdx: 4, speed: 0.24, offset: 0.3 },
  { edgeIdx: 6, speed: 0.19, offset: 0.75 },
  { edgeIdx: 8, speed: 0.21, offset: 0.42 },
]

function sampleElevation(nx: number, ny: number): number {
  let val = 0
  for (const p of PEAKS) {
    const dx = (nx - p.nx) / p.sx
    const dy = (ny - p.ny) / p.sy
    val += p.h * Math.exp(-(dx * dx + dy * dy))
  }
  // 轻柔山脊起伏波纹
  const ridge =
    0.055 * Math.sin(nx * 11.4 + ny * 6.2) * Math.cos(ny * 9.8 - nx * 4.5) +
    0.03 * Math.sin(nx * 18.0 - ny * 13.5)
  val = Math.max(0, val + ridge)

  // 登录卡右侧中心区域轻微压平地形，保障表单与按钮视觉清爽可读
  const cdx = (nx - 0.72) / 0.19
  const cdy = (ny - 0.5) / 0.34
  const cardMask = Math.exp(-(cdx * cdx + cdy * cdy))
  return val * (1 - cardMask * 0.62)
}

function interp(v1: number, v2: number, level: number): number {
  const diff = v2 - v1
  if (Math.abs(diff) < 1e-6) return 0.5
  return Math.max(0, Math.min(1, (level - v1) / diff))
}

/** Marching Squares 提取平滑等高线，仅在尺寸变化时计算一次 */
function buildContours() {
  contours = []
  if (width < 40 || height < 40) return

  const cellSize = width < 768 ? 22 : 18
  const cols = Math.ceil(width / cellSize)
  const rows = Math.ceil(height / cellSize)
  const grid = new Float32Array((cols + 1) * (rows + 1))

  let maxVal = 0.001
  for (let r = 0; r <= rows; r++) {
    const y = r * cellSize
    const ny = y / height
    for (let c = 0; c <= cols; c++) {
      const x = c * cellSize
      const nx = x / width
      const v = sampleElevation(nx, ny)
      grid[r * (cols + 1) + c] = v
      if (v > maxVal) maxVal = v
    }
  }

  const numLevels = 12
  const levels: ContourLevel[] = []
  for (let i = 1; i <= numLevels; i++) {
    const ratio = i / (numLevels + 1)
    levels.push({
      level: ratio * maxVal * 0.96,
      isIndex: i % 3 === 0,
      ratio,
      segments: [],
    })
  }

  const stride = cols + 1
  for (const cl of levels) {
    const lv = cl.level
    const segs = cl.segments
    for (let r = 0; r < rows; r++) {
      const y0 = r * cellSize
      const y1 = y0 + cellSize
      for (let c = 0; c < cols; c++) {
        const x0 = c * cellSize
        const x1 = x0 + cellSize
        const vTL = grid[r * stride + c]
        const vTR = grid[r * stride + c + 1]
        const vBR = grid[(r + 1) * stride + c + 1]
        const vBL = grid[(r + 1) * stride + c]

        const mask =
          (vTL >= lv ? 8 : 0) |
          (vTR >= lv ? 4 : 0) |
          (vBR >= lv ? 2 : 0) |
          (vBL >= lv ? 1 : 0)

        if (mask === 0 || mask === 15) continue

        const topX = x0 + interp(vTL, vTR, lv) * cellSize
        const rightY = y0 + interp(vTR, vBR, lv) * cellSize
        const bottomX = x0 + interp(vBL, vBR, lv) * cellSize
        const leftY = y0 + interp(vTL, vBL, lv) * cellSize

        switch (mask) {
          case 1:
          case 14:
            segs.push({ x1: x0, y1: leftY, x2: bottomX, y2: y1 })
            break
          case 2:
          case 13:
            segs.push({ x1: bottomX, y1: y1, x2: x1, y2: rightY })
            break
          case 3:
          case 12:
            segs.push({ x1: x0, y1: leftY, x2: x1, y2: rightY })
            break
          case 4:
          case 11:
            segs.push({ x1: topX, y1: y0, x2: x1, y2: rightY })
            break
          case 5:
            segs.push({ x1: x0, y1: leftY, x2: topX, y2: y0 })
            segs.push({ x1: bottomX, y1: y1, x2: x1, y2: rightY })
            break
          case 6:
          case 9:
            segs.push({ x1: topX, y1: y0, x2: bottomX, y2: y1 })
            break
          case 7:
          case 8:
            segs.push({ x1: x0, y1: leftY, x2: topX, y2: y0 })
            break
          case 10:
            segs.push({ x1: topX, y1: y0, x2: x1, y2: rightY })
            segs.push({ x1: x0, y1: leftY, x2: bottomX, y2: y1 })
            break
        }
      }
    }
  }

  contours = levels
}

function getMercatorTile(nx: number, ny: number, z = 12): TileInfo {
  const lon = LON_MIN + nx * (LON_MAX - LON_MIN)
  const lat = LAT_MAX - ny * (LAT_MAX - LAT_MIN)
  const n = 2 ** z
  const latRad = (lat * Math.PI) / 180
  const tileX = Math.floor(((lon + 180) / 360) * n)
  const tileY = Math.floor(
    ((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * n,
  )
  const tilePx = width < 768 ? 84 : 112
  return {
    col: Math.floor((nx * width) / tilePx),
    row: Math.floor((ny * height) / tilePx),
    tileX,
    tileY,
    z,
  }
}

/** 卫星星下点弧线轨迹（二次贝塞尔曲线） */
function getOrbitPoint(t: number): { x: number; y: number } {
  const p0 = { x: -width * 0.04, y: height * 0.78 }
  const p1 = { x: width * 0.44, y: height * 0.06 }
  const p2 = { x: width * 1.05, y: height * 0.36 }
  const inv = 1 - t
  return {
    x: inv * inv * p0.x + 2 * inv * t * p1.x + t * t * p2.x,
    y: inv * inv * p0.y + 2 * inv * t * p1.y + t * t * p2.y,
  }
}

function drawFrame() {
  const canvas = canvasRef.value
  if (!canvas || width <= 0 || height <= 0) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  const light = isLight.value

  // 1. 基础底色（制图纸浅灰蓝 / 深海黑曜蓝）
  ctx.fillStyle = light ? '#eef3f9' : '#060c18'
  ctx.fillRect(0, 0, width, height)

  // 计算居中 1200px 舞台边界，确保各图层核心要素与徽标落在无遮挡的开阔区
  const stageLeft = Math.max(40, (width - 1200) / 2)
  const stageRight = width - stageLeft
  const hasWings = width >= 1480
  const wingW = width - stageRight

  const drawLayerBadge = (
    x: number,
    y: number,
    text: string,
    fg: string,
    bg: string,
    border: string,
  ) => {
    ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
    const padX = 6
    const w = ctx.measureText(text).width + padX * 2
    const h = 18
    ctx.fillStyle = bg
    ctx.strokeStyle = border
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.roundRect(x - w / 2, y - h / 2, w, h, 4)
    ctx.fill()
    ctx.stroke()
    ctx.fillStyle = fg
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(text, x, y + 0.5)
    ctx.textAlign = 'left'
  }

  // 2. 地形数据专属底图：分层设色晕染（仅地形图层激活时绘制）
  const terrainHypso = layerAlphas.terrain
  if (terrainHypso > 0.01) {
    ctx.save()
    ctx.globalAlpha = terrainHypso
    for (const p of PEAKS) {
      const px = p.nx * width
      const py = p.ny * height
      const rad = Math.max(p.sx * width, p.sy * height) * 1.55
      const grad = ctx.createRadialGradient(px, py, 0, px, py, rad)
      if (light) {
        grad.addColorStop(0, `rgba(217, 119, 6, ${(0.18 * p.h).toFixed(4)})`)
        grad.addColorStop(0.28, `rgba(13, 148, 136, ${(0.18 * p.h).toFixed(4)})`)
        grad.addColorStop(0.65, `rgba(14, 116, 144, ${(0.08 * p.h).toFixed(4)})`)
        grad.addColorStop(1, 'rgba(238, 243, 249, 0)')
      } else {
        grad.addColorStop(0, `rgba(45, 212, 191, ${(0.14 * p.h).toFixed(4)})`)
        grad.addColorStop(0.32, `rgba(20, 184, 166, ${(0.09 * p.h).toFixed(4)})`)
        grad.addColorStop(0.68, `rgba(14, 116, 144, ${(0.05 * p.h).toFixed(4)})`)
        grad.addColorStop(1, 'rgba(6, 12, 24, 0)')
      }
      ctx.fillStyle = grad
      ctx.fillRect(0, 0, width, height)
    }
    ctx.restore()
  }

  // 3. 全局通用轻量经纬参考网与交点十字丝
  const tilePx = width < 768 ? 84 : 112
  const cols = Math.ceil(width / tilePx)
  const rows = Math.ceil(height / tilePx)
  const imageryBoost = layerAlphas.imagery

  ctx.beginPath()
  for (let c = 1; c < cols; c++) {
    const x = c * tilePx
    ctx.moveTo(x, 0)
    ctx.lineTo(x, height)
  }
  for (let r = 1; r < rows; r++) {
    const y = r * tilePx
    ctx.moveTo(0, y)
    ctx.lineTo(width, y)
  }
  ctx.strokeStyle = light
    ? `rgba(71, 85, 105, ${(0.055 + imageryBoost * 0.1).toFixed(3)})`
    : `rgba(148, 163, 184, ${(0.05 + imageryBoost * 0.1).toFixed(3)})`
  ctx.lineWidth = 0.75
  ctx.stroke()

  // 网格交点十字刻度
  const tick = 3.5
  ctx.beginPath()
  for (let c = 1; c < cols; c++) {
    for (let r = 1; r < rows; r++) {
      const x = c * tilePx
      const y = r * tilePx
      ctx.moveTo(x - tick, y)
      ctx.lineTo(x + tick, y)
      ctx.moveTo(x, y - tick)
      ctx.lineTo(x, y + tick)
    }
  }
  ctx.strokeStyle = light ? 'rgba(51, 65, 85, 0.12)' : 'rgba(56, 189, 248, 0.12)'
  ctx.lineWidth = 0.8
  ctx.stroke()

  // 3.5 栅格数据专属底图：多尺度四叉树遥感瓦片矩阵 + 推扫传感器扫描带
  if (imageryBoost > 0.01) {
    ctx.save()
    ctx.globalAlpha = imageryBoost

    const bandPalette = light
      ? [
          'rgba(14, 116, 144, 0.08)',
          'rgba(37, 99, 235, 0.075)',
          'rgba(15, 118, 110, 0.09)',
          'rgba(2, 132, 199, 0.065)',
          'rgba(5, 150, 105, 0.085)',
        ]
      : [
          'rgba(14, 116, 144, 0.09)',
          'rgba(37, 99, 235, 0.08)',
          'rgba(15, 118, 110, 0.07)',
          'rgba(2, 132, 199, 0.06)',
          'rgba(30, 58, 138, 0.1)',
        ]
    const tileBorder = light ? 'rgba(2, 132, 199, 0.24)' : 'rgba(56, 189, 248, 0.18)'
    const tileLabelColor = light ? 'rgba(3, 105, 161, 0.56)' : 'rgba(125, 211, 252, 0.45)'

    ctx.font = '500 8.5px "JetBrains Mono", "Fira Code", monospace'
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const hash = (r * 31 + c * 17) % 11
        const tx = c * tilePx
        const ty = r * tilePx
        const subDivide = hash % 4 === 0

        if (subDivide) {
          const half = tilePx / 2
          for (let sr = 0; sr < 2; sr++) {
            for (let sc = 0; sc < 2; sc++) {
              const sIdx = (hash + sr * 3 + sc) % bandPalette.length
              ctx.fillStyle = bandPalette[sIdx]
              ctx.fillRect(tx + sc * half + 1, ty + sr * half + 1, half - 2, half - 2)
              ctx.strokeStyle = tileBorder
              ctx.lineWidth = 0.75
              ctx.strokeRect(tx + sc * half + 1, ty + sr * half + 1, half - 2, half - 2)
            }
          }
        } else if (hash < 8) {
          ctx.fillStyle = bandPalette[hash % bandPalette.length]
          ctx.fillRect(tx + 1, ty + 1, tilePx - 2, tilePx - 2)
          ctx.strokeStyle = tileBorder
          ctx.lineWidth = 0.85
          ctx.strokeRect(tx + 1, ty + 1, tilePx - 2, tilePx - 2)

          if ((r + c) % 3 === 0) {
            ctx.fillStyle = tileLabelColor
            ctx.fillText(`12/${3368 + c}/${1548 + r}`, tx + 6, ty + 14)
          }
        }
      }
    }

    // 缓慢横扫全屏的推扫式遥感传感器扫描带
    const swathRatio = reducedMotion ? 0.38 : (pulseClock * 0.1) % 1
    const swathX = swathRatio * (width + 240) - 120
    const swathGrad = ctx.createLinearGradient(swathX - 90, 0, swathX + 18, 0)
    if (light) {
      swathGrad.addColorStop(0, 'rgba(2, 132, 199, 0)')
      swathGrad.addColorStop(0.85, 'rgba(2, 132, 199, 0.16)')
      swathGrad.addColorStop(1, 'rgba(37, 99, 235, 0.34)')
    } else {
      swathGrad.addColorStop(0, 'rgba(34, 211, 238, 0)')
      swathGrad.addColorStop(0.85, 'rgba(34, 211, 238, 0.2)')
      swathGrad.addColorStop(1, 'rgba(103, 232, 249, 0.45)')
    }
    ctx.fillStyle = swathGrad
    ctx.fillRect(swathX - 90, 0, 108, height)

    ctx.beginPath()
    ctx.moveTo(swathX + 18, 0)
    ctx.lineTo(swathX + 18, height)
    ctx.strokeStyle = light ? 'rgba(2, 132, 199, 0.65)' : 'rgba(103, 232, 249, 0.78)'
    ctx.lineWidth = 1.6
    ctx.stroke()

    // 安全空旷区徽标
    const imgFg = light ? 'rgba(7, 89, 133, 0.96)' : 'rgba(226, 232, 240, 0.92)'
    const imgBg = light ? 'rgba(240, 249, 255, 0.92)' : 'rgba(9, 17, 34, 0.84)'
    const imgBd = light ? 'rgba(2, 132, 199, 0.52)' : 'rgba(56, 189, 248, 0.46)'
    if (hasWings) {
      drawLayerBadge(stageRight + wingW * 0.5, height * 0.34, 'COG · Z12', imgFg, imgBg, imgBd)
      drawLayerBadge(stageLeft * 0.52, height * 0.72, 'RGB + NIR', imgFg, imgBg, imgBd)
    } else {
      drawLayerBadge(width * 0.5, height * 0.2, 'COG · Z12 · RGB+NIR', imgFg, imgBg, imgBd)
    }

    ctx.restore()
  }

  // 4. 地形数据专属底图：Marching Squares 等高线（仅地形图层激活时绘制）
  const terrainBoost = layerAlphas.terrain
  if (terrainBoost > 0.01) {
    ctx.save()
    ctx.globalAlpha = terrainBoost
    const waveBandCenter = contourWavePhase * (width * 1.45) - width * 0.22
    const waveBandWidth = Math.max(140, width * 0.16)
    for (const cl of contours) {
      if (cl.segments.length === 0) continue
      ctx.beginPath()
      for (const s of cl.segments) {
        ctx.moveTo(s.x1, s.y1)
        ctx.lineTo(s.x2, s.y2)
      }
      if (light) {
        const baseAlpha = cl.isIndex ? 0.54 + cl.ratio * 0.24 : 0.22 + cl.ratio * 0.16
        ctx.strokeStyle = cl.isIndex
          ? `rgba(15, 118, 110, ${Math.min(0.88, baseAlpha).toFixed(3)})`
          : `rgba(52, 115, 138, ${Math.min(0.65, baseAlpha).toFixed(3)})`
      } else {
        const baseAlpha = cl.isIndex ? 0.36 + cl.ratio * 0.22 : 0.13 + cl.ratio * 0.1
        ctx.strokeStyle = cl.isIndex
          ? `rgba(45, 212, 191, ${Math.min(0.66, baseAlpha).toFixed(3)})`
          : `rgba(56, 189, 248, ${Math.min(0.36, baseAlpha).toFixed(3)})`
      }
      ctx.lineWidth = cl.isIndex ? 1.55 : 0.82
      ctx.stroke()

      // 计曲线上的斜向雷达高光扫掠带
      if (!reducedMotion && cl.isIndex) {
        ctx.save()
        ctx.beginPath()
        for (const s of cl.segments) {
          const proj = s.x1 * 0.85 + s.y1 * 0.35
          const dist = Math.abs(proj - waveBandCenter)
          if (dist < waveBandWidth) {
            ctx.moveTo(s.x1, s.y1)
            ctx.lineTo(s.x2, s.y2)
          }
        }
        ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.38)' : 'rgba(0, 229, 255, 0.5)'
        ctx.lineWidth = 2.0
        ctx.stroke()
        ctx.restore()
      }
    }

    // 4.5 左上主山峰 SAR 地形雷达测距环与旋转扫描光束
    {
      const rx = PEAKS[0].nx * width
      const ry = PEAKS[0].ny * height
      const maxR = Math.min(width, height) * 0.34
      ctx.save()
      ctx.translate(rx, ry)

      const rings = [0.38, 0.7, 1.0]
      for (let i = 0; i < rings.length; i++) {
        const r = maxR * rings[i]
        ctx.beginPath()
        ctx.arc(0, 0, r, 0, Math.PI * 2)
        ctx.strokeStyle = light
          ? i === 1
            ? 'rgba(15, 118, 110, 0.2)'
            : 'rgba(37, 99, 235, 0.14)'
          : i === 1
            ? 'rgba(45, 212, 191, 0.22)'
            : 'rgba(0, 229, 255, 0.14)'
        ctx.lineWidth = i === 1 ? 1.15 : 0.9
        ctx.setLineDash(i === 2 ? [4, 9] : [])
        ctx.stroke()
      }
      ctx.setLineDash([])

      // 旋转扇形扫描光束
      ctx.rotate(radarAngle)
      const sweep = ctx.createRadialGradient(0, 0, 0, 0, 0, maxR)
      if (light) {
        sweep.addColorStop(0, 'rgba(15, 118, 110, 0.01)')
        sweep.addColorStop(1, 'rgba(37, 99, 235, 0.11)')
      } else {
        sweep.addColorStop(0, 'rgba(45, 212, 191, 0.02)')
        sweep.addColorStop(1, 'rgba(0, 229, 255, 0.14)')
      }
      ctx.beginPath()
      ctx.moveTo(0, 0)
      ctx.arc(0, 0, maxR, -0.36, 0)
      ctx.closePath()
      ctx.fillStyle = sweep
      ctx.fill()

      ctx.beginPath()
      ctx.moveTo(0, 0)
      ctx.lineTo(maxR, 0)
      ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.34)' : 'rgba(0, 229, 255, 0.44)'
      ctx.lineWidth = 1.25
      ctx.stroke()

      ctx.beginPath()
      ctx.arc(0, 0, maxR * 0.7, 0.6, 1.35)
      ctx.strokeStyle = light ? 'rgba(15, 118, 110, 0.36)' : 'rgba(45, 212, 191, 0.4)'
      ctx.lineWidth = 1.8
      ctx.stroke()
      ctx.restore()
    }
    ctx.restore()
  }

  // 4.8 悬停/轮播联动：A—A' 地形剖面切线 + 山峰高程徽标 + 安全区 DEM 高程剖面图
  if (layerAlphas.terrain > 0.01) {
    const emph = layerAlphas.terrain
    ctx.save()
    ctx.globalAlpha = emph

    const drawTerrainBadge = (x: number, y: number, text: string) => {
      ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
      const padX = 6
      const w = ctx.measureText(text).width + padX * 2
      const h = 18
      ctx.fillStyle = light ? 'rgba(240, 253, 250, 0.92)' : 'rgba(9, 17, 34, 0.84)'
      ctx.strokeStyle = light ? 'rgba(13, 148, 136, 0.62)' : 'rgba(45, 212, 191, 0.5)'
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.roundRect(x - w / 2, y - h / 2, w, h, 4)
      ctx.fill()
      ctx.stroke()
      ctx.fillStyle = light ? 'rgba(17, 94, 89, 0.96)' : 'rgba(226, 232, 240, 0.92)'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, x, y + 0.5)
    }

    // A—A' 地形剖面切线（左侧开阔山脊区域）
    const ax1 = hasWings ? stageLeft * 0.22 : width * 0.06
    const ay1 = height * 0.22
    const ax2 = hasWings ? Math.min(width * 0.34, stageLeft + 80) : width * 0.36
    const ay2 = height * 0.76
    const cutColor = light ? 'rgba(15, 118, 110, 0.88)' : 'rgba(45, 212, 191, 0.92)'

    ctx.beginPath()
    ctx.moveTo(ax1, ay1)
    ctx.lineTo(ax2, ay2)
    ctx.strokeStyle = cutColor
    ctx.lineWidth = 1.65
    ctx.setLineDash([7, 5])
    ctx.stroke()
    ctx.setLineDash([])

    // 端点圆标 A 与 A'
    const drawCutEnd = (x: number, y: number, label: string) => {
      ctx.beginPath()
      ctx.arc(x, y, 10, 0, Math.PI * 2)
      ctx.fillStyle = light ? 'rgba(240, 253, 250, 0.95)' : 'rgba(6, 28, 34, 0.92)'
      ctx.fill()
      ctx.strokeStyle = cutColor
      ctx.lineWidth = 1.6
      ctx.stroke()
      ctx.font = '700 10px "JetBrains Mono", "Fira Code", monospace'
      ctx.fillStyle = cutColor
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(label, x, y + 0.5)
    }
    drawCutEnd(ax1, ay1, 'A')
    drawCutEnd(ax2, ay2, "A'")

    // 三个主峰高程徽标
    for (const cp of CONTROL_POINTS) {
      if (cp.kind !== 'peak') continue
      drawTerrainBadge(cp.nx * width, cp.ny * height - 18, `▲ ${cp.label}`)
    }

    // 安全空旷区 DEM 高程剖面图（Elevation Profile）
    const chartW = hasWings ? Math.min(286, wingW - 36) : Math.min(310, width * 0.34)
    const chartH = hasWings ? 156 : 112
    const chartCx = hasWings ? stageRight + wingW * 0.5 : width * 0.5
    const chartCy = hasWings ? height * 0.48 : height * 0.21
    const cx0 = chartCx - chartW / 2
    const cy0 = chartCy - chartH / 2
    const padL = 38
    const padR = 14
    const padT = 28
    const padB = 20
    const plotW = Math.max(80, chartW - padL - padR)
    const plotH = Math.max(46, chartH - padT - padB)
    const px0 = cx0 + padL
    const py0 = cy0 + padT

    // 面板背景与细框
    ctx.fillStyle = light ? 'rgba(255, 255, 255, 0.84)' : 'rgba(9, 17, 34, 0.84)'
    ctx.strokeStyle = light ? 'rgba(13, 148, 136, 0.45)' : 'rgba(45, 212, 191, 0.38)'
    ctx.lineWidth = 1.15
    ctx.beginPath()
    ctx.roundRect(cx0, cy0, chartW, chartH, 10)
    ctx.fill()
    ctx.stroke()

    // 标题
    ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
    ctx.fillStyle = light ? 'rgba(15, 118, 110, 0.94)' : 'rgba(153, 246, 228, 0.94)'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    ctx.fillText("DEM 剖面 · A-A'", cx0 + 12, cy0 + 14)

    // 高程参考网格线（400m / 800m / 1200m）
    const refLevels = [
      { label: '1200m', ratio: 0.9 },
      { label: '800m', ratio: 0.56 },
      { label: '400m', ratio: 0.22 },
    ]
    ctx.font = '500 8.5px "JetBrains Mono", "Fira Code", monospace'
    for (const ref of refLevels) {
      const gy = py0 + plotH * (1 - ref.ratio)
      ctx.beginPath()
      ctx.moveTo(px0, gy)
      ctx.lineTo(px0 + plotW, gy)
      ctx.setLineDash([3, 3])
      ctx.strokeStyle = light ? 'rgba(71, 85, 105, 0.22)' : 'rgba(148, 163, 184, 0.22)'
      ctx.lineWidth = 0.8
      ctx.stroke()
      ctx.setLineDash([])
      ctx.fillStyle = light ? 'rgba(71, 85, 105, 0.72)' : 'rgba(148, 163, 184, 0.75)'
      ctx.textAlign = 'right'
      ctx.fillText(ref.label, px0 - 5, gy + 0.5)
    }

    // 采样真实地形高程函数生成剖面曲线
    const sampleCount = 48
    const samples: Array<{ x: number; y: number; elevM: number }> = []
    let maxS = 0.001
    const rawVals: number[] = []
    for (let i = 0; i <= sampleCount; i++) {
      const f = i / sampleCount
      const nx = (ax1 + (ax2 - ax1) * f) / width
      const ny = (ay1 + (ay2 - ay1) * f) / height
      const v = sampleElevation(nx, ny)
      rawVals.push(v)
      if (v > maxS) maxS = v
    }
    for (let i = 0; i <= sampleCount; i++) {
      const f = i / sampleCount
      const norm = Math.max(0.08, Math.min(0.95, rawVals[i] / maxS * 0.92))
      samples.push({
        x: px0 + f * plotW,
        y: py0 + plotH * (1 - norm),
        elevM: Math.round(220 + norm * 1120),
      })
    }

    // 渐变山体剪影填充
    const areaGrad = ctx.createLinearGradient(0, py0, 0, py0 + plotH)
    if (light) {
      areaGrad.addColorStop(0, 'rgba(13, 148, 136, 0.42)')
      areaGrad.addColorStop(0.55, 'rgba(14, 116, 144, 0.18)')
      areaGrad.addColorStop(1, 'rgba(14, 116, 144, 0.03)')
    } else {
      areaGrad.addColorStop(0, 'rgba(45, 212, 191, 0.48)')
      areaGrad.addColorStop(0.55, 'rgba(6, 182, 212, 0.2)')
      areaGrad.addColorStop(1, 'rgba(6, 182, 212, 0.02)')
    }
    ctx.beginPath()
    ctx.moveTo(samples[0].x, py0 + plotH)
    for (const s of samples) ctx.lineTo(s.x, s.y)
    ctx.lineTo(samples[samples.length - 1].x, py0 + plotH)
    ctx.closePath()
    ctx.fillStyle = areaGrad
    ctx.fill()

    // 剖面山脊主线
    ctx.beginPath()
    for (let i = 0; i < samples.length; i++) {
      const s = samples[i]
      if (i === 0) ctx.moveTo(s.x, s.y)
      else ctx.lineTo(s.x, s.y)
    }
    ctx.strokeStyle = cutColor
    ctx.lineWidth = 1.9
    ctx.stroke()

    // 底轴端点标注
    ctx.font = '600 9px "JetBrains Mono", "Fira Code", monospace'
    ctx.fillStyle = light ? 'rgba(15, 118, 110, 0.8)' : 'rgba(153, 246, 228, 0.8)'
    ctx.textAlign = 'left'
    ctx.fillText('A', px0, py0 + plotH + 11)
    ctx.textAlign = 'right'
    ctx.fillText("A'", px0 + plotW, py0 + plotH + 11)

    // 沿山脊缓慢往复扫描的高程游标点与实时读数
    const scanT = reducedMotion ? 0.3 : 0.5 - 0.5 * Math.cos(pulseClock * 0.9)
    const idx = Math.min(samples.length - 1, Math.round(scanT * (samples.length - 1)))
    const cur = samples[idx]

    ctx.beginPath()
    ctx.moveTo(cur.x, py0)
    ctx.lineTo(cur.x, py0 + plotH)
    ctx.strokeStyle = light ? 'rgba(217, 119, 6, 0.55)' : 'rgba(251, 191, 36, 0.65)'
    ctx.lineWidth = 1
    ctx.stroke()

    ctx.beginPath()
    ctx.arc(cur.x, cur.y, 4, 0, Math.PI * 2)
    ctx.fillStyle = light ? '#d97706' : '#fbbf24'
    ctx.fill()
    ctx.strokeStyle = light ? '#ffffff' : '#061c22'
    ctx.lineWidth = 1.4
    ctx.stroke()

    // 对应同步标在左图 A—A' 切线上的光标点
    const cutX = ax1 + (ax2 - ax1) * scanT
    const cutY = ay1 + (ay2 - ay1) * scanT
    ctx.beginPath()
    ctx.arc(cutX, cutY, 4.5, 0, Math.PI * 2)
    ctx.fillStyle = light ? '#d97706' : '#fbbf24'
    ctx.fill()
    ctx.strokeStyle = light ? '#ffffff' : '#061c22'
    ctx.lineWidth = 1.5
    ctx.stroke()

    // 面板右上实时海拔读数
    ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
    ctx.fillStyle = light ? 'rgba(180, 83, 9, 0.95)' : 'rgba(253, 224, 71, 0.95)'
    ctx.textAlign = 'right'
    ctx.fillText(`${cur.elevM} m`, cx0 + chartW - 12, cy0 + 14)

    ctx.textAlign = 'left'
    ctx.globalAlpha = 1
    ctx.restore()
  }

  // 5. 悬停/轮播联动：地球物理重力测点格网 + 双极布格重力异常场（Bouguer Gravity Anomaly Field）
  if (layerAlphas.gravity > 0.01) {
    const emph = layerAlphas.gravity
    const breath = reducedMotion ? 1 : 1 + Math.sin(pulseClock * 2.2) * 0.035
    const baseScale = Math.min(width, height) / 900
    const posMain = hasWings
      ? { x: stageRight + wingW * 0.52, y: height * 0.44, rx: 42 * baseScale, ry: 30 * baseScale, angle: -0.32 }
      : { x: width * 0.5, y: height * 0.24, rx: 36 * baseScale, ry: 25 * baseScale, angle: -0.32 }
    const posSub = { x: PEAKS[0].nx * width, y: PEAKS[0].ny * height, rx: 28 * baseScale, ry: 20 * baseScale, angle: 0.25 }
    const negMain = hasWings
      ? { x: stageLeft * 0.52, y: height * 0.74, rx: 38 * baseScale, ry: 27 * baseScale, angle: 0.28 }
      : { x: width * 0.16, y: height * 0.8, rx: 32 * baseScale, ry: 23 * baseScale, angle: 0.28 }

    ctx.save()

    // 5.0 全画布均匀重力测点十字格网（Gravity Stations）
    const stStep = width < 768 ? 68 : 88
    ctx.strokeStyle = light
      ? `rgba(180, 83, 9, ${(0.2 * emph).toFixed(3)})`
      : `rgba(251, 191, 36, ${(0.2 * emph).toFixed(3)})`
    ctx.lineWidth = 0.9
    ctx.beginPath()
    for (let y = stStep / 2; y < height; y += stStep) {
      for (let x = stStep / 2; x < width; x += stStep) {
        ctx.moveTo(x - 3.5, y)
        ctx.lineTo(x + 3.5, y)
        ctx.moveTo(x, y - 3.5)
        ctx.lineTo(x, y + 3.5)
      }
    }
    ctx.stroke()

    // 5.1 双极异常场热力晕染
    const heatNodes = [
      {
        x: posMain.x,
        y: posMain.y,
        r: Math.max(width, height) * 0.24 * breath,
        stops: light
          ? ['rgba(234, 88, 12, 0.24)', 'rgba(245, 158, 11, 0.14)', 'rgba(245, 158, 11, 0)']
          : ['rgba(245, 158, 11, 0.18)', 'rgba(217, 119, 6, 0.08)', 'rgba(217, 119, 6, 0)'],
      },
      {
        x: posSub.x,
        y: posSub.y,
        r: Math.max(width, height) * 0.15 * breath,
        stops: light
          ? ['rgba(217, 119, 6, 0.18)', 'rgba(245, 158, 11, 0.08)', 'rgba(245, 158, 11, 0)']
          : ['rgba(245, 158, 11, 0.13)', 'rgba(217, 119, 6, 0.05)', 'rgba(217, 119, 6, 0)'],
      },
      {
        x: negMain.x,
        y: negMain.y,
        r: Math.max(width, height) * 0.21 * breath,
        stops: light
          ? ['rgba(37, 99, 235, 0.20)', 'rgba(79, 70, 229, 0.10)', 'rgba(79, 70, 229, 0)']
          : ['rgba(56, 189, 248, 0.17)', 'rgba(37, 99, 235, 0.08)', 'rgba(37, 99, 235, 0)'],
      },
    ]

    for (const h of heatNodes) {
      const grad = ctx.createRadialGradient(h.x, h.y, 0, h.x, h.y, h.r)
      ctx.globalAlpha = emph
      grad.addColorStop(0, h.stops[0])
      grad.addColorStop(0.5, h.stops[1])
      grad.addColorStop(1, h.stops[2])
      ctx.fillStyle = grad
      ctx.beginPath()
      ctx.arc(h.x, h.y, h.r, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.globalAlpha = 1

    // 5.2 主正异常区：6 圈实线/虚线交替等重力线
    for (let i = 1; i <= 6; i++) {
      const isSolid = i % 2 === 1
      ctx.setLineDash(isSolid ? [] : [6, 5])
      ctx.beginPath()
      ctx.ellipse(
        posMain.x,
        posMain.y,
        i * posMain.rx * breath,
        i * posMain.ry * breath,
        posMain.angle,
        0,
        Math.PI * 2,
      )
      const alpha = (isSolid ? 0.42 + (1 - i / 7) * 0.34 : 0.28 + (1 - i / 7) * 0.26) * emph
      ctx.strokeStyle = light
        ? `rgba(194, 65, 12, ${alpha.toFixed(3)})`
        : `rgba(251, 191, 36, ${alpha.toFixed(3)})`
      ctx.lineWidth = isSolid ? 1.55 : 1.05
      ctx.stroke()
    }

    // 次正异常区：3 圈柔和等重力线
    ctx.setLineDash([5, 5])
    for (let i = 1; i <= 3; i++) {
      ctx.beginPath()
      ctx.ellipse(
        posSub.x,
        posSub.y,
        i * posSub.rx * breath,
        i * posSub.ry * breath,
        posSub.angle,
        0,
        Math.PI * 2,
      )
      const alpha = (0.28 + (1 - i / 4) * 0.24) * emph
      ctx.strokeStyle = light
        ? `rgba(217, 119, 6, ${alpha.toFixed(3)})`
        : `rgba(253, 224, 71, ${alpha.toFixed(3)})`
      ctx.lineWidth = i === 1 ? 1.3 : 0.95
      ctx.stroke()
    }

    // 5.3 负异常区：6 圈实线/虚线交替等重力线
    for (let i = 1; i <= 6; i++) {
      const isSolid = i % 2 === 1
      ctx.setLineDash(isSolid ? [] : [6, 5])
      ctx.beginPath()
      ctx.ellipse(
        negMain.x,
        negMain.y,
        i * negMain.rx * breath,
        i * negMain.ry * breath,
        negMain.angle,
        0,
        Math.PI * 2,
      )
      const alpha = (isSolid ? 0.38 + (1 - i / 7) * 0.32 : 0.25 + (1 - i / 7) * 0.24) * emph
      ctx.strokeStyle = light
        ? `rgba(37, 99, 235, ${alpha.toFixed(3)})`
        : `rgba(129, 140, 248, ${alpha.toFixed(3)})`
      ctx.lineWidth = isSolid ? 1.5 : 1.0
      ctx.stroke()
    }
    ctx.setLineDash([])

    // 5.4 主正异常中心环绕的指向心重力梯度矢量刻度
    const tickCount = 12
    const outerRingRx = posMain.rx * 3.2 * breath
    const outerRingRy = posMain.ry * 3.2 * breath
    const cosA = Math.cos(posMain.angle)
    const sinA = Math.sin(posMain.angle)
    ctx.strokeStyle = light
      ? `rgba(194, 65, 12, ${(0.68 * emph).toFixed(3)})`
      : `rgba(251, 146, 60, ${(0.78 * emph).toFixed(3)})`
    ctx.fillStyle = ctx.strokeStyle
    ctx.lineWidth = 1.25

    for (let k = 0; k < tickCount; k++) {
      const theta = (k / tickCount) * Math.PI * 2 + (reducedMotion ? 0 : pulseClock * 0.08)
      const lx0 = Math.cos(theta) * outerRingRx
      const ly0 = Math.sin(theta) * outerRingRy
      const x0 = posMain.x + lx0 * cosA - ly0 * sinA
      const y0 = posMain.y + lx0 * sinA + ly0 * cosA

      const inward = 0.16
      const lx1 = Math.cos(theta) * outerRingRx * (1 - inward)
      const ly1 = Math.sin(theta) * outerRingRy * (1 - inward)
      const x1 = posMain.x + lx1 * cosA - ly1 * sinA
      const y1 = posMain.y + lx1 * sinA + ly1 * cosA

      ctx.beginPath()
      ctx.moveTo(x0, y0)
      ctx.lineTo(x1, y1)
      ctx.stroke()

      const ang = Math.atan2(y1 - y0, x1 - x0)
      ctx.beginPath()
      ctx.moveTo(x1, y1)
      ctx.lineTo(x1 - Math.cos(ang - 0.48) * 5, y1 - Math.sin(ang - 0.48) * 5)
      ctx.lineTo(x1 - Math.cos(ang + 0.48) * 5, y1 - Math.sin(ang + 0.48) * 5)
      ctx.closePath()
      ctx.fill()
    }

    // 5.5 异常极值中心符号与毫伽（mGal）注记
    const drawGravityBadge = (
      x: number,
      y: number,
      text: string,
      fg: string,
      bg: string,
      border: string,
    ) => {
      ctx.font = '600 10.5px "JetBrains Mono", "Fira Code", monospace'
      const padX = 6
      const w = ctx.measureText(text).width + padX * 2
      const h = 18
      ctx.fillStyle = bg
      ctx.strokeStyle = border
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.roundRect(x - w / 2, y - h / 2, w, h, 4)
      ctx.fill()
      ctx.stroke()
      ctx.fillStyle = fg
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, x, y + 0.5)
    }

    const posFg = light ? `rgba(154, 52, 18, ${(0.95 * emph).toFixed(3)})` : `rgba(226, 232, 240, ${(0.92 * emph).toFixed(3)})`
    const posBg = light ? `rgba(255, 247, 237, ${(0.88 * emph).toFixed(3)})` : `rgba(9, 17, 34, ${(0.84 * emph).toFixed(3)})`
    const posBd = light ? `rgba(234, 88, 12, ${(0.55 * emph).toFixed(3)})` : `rgba(245, 158, 11, ${(0.48 * emph).toFixed(3)})`

    const negFg = light ? `rgba(30, 64, 175, ${(0.95 * emph).toFixed(3)})` : `rgba(226, 232, 240, ${(0.92 * emph).toFixed(3)})`
    const negBg = light ? `rgba(239, 246, 255, ${(0.88 * emph).toFixed(3)})` : `rgba(9, 17, 34, ${(0.84 * emph).toFixed(3)})`
    const negBd = light ? `rgba(37, 99, 235, ${(0.52 * emph).toFixed(3)})` : `rgba(56, 189, 248, ${(0.46 * emph).toFixed(3)})`

    // 主正异常中心与外环注记
    drawGravityBadge(posMain.x, posMain.y - 2, '+42 mGal', posFg, posBg, posBd)
    drawGravityBadge(
      posMain.x + posMain.rx * 3.8 * breath * 0.72,
      posMain.y + posMain.ry * 3.8 * breath * 0.58,
      '+24 mGal',
      posFg,
      posBg,
      posBd,
    )
    // 负异常中心注记
    drawGravityBadge(negMain.x, negMain.y + 2, '-28 mGal', negFg, negBg, negBd)

    ctx.textAlign = 'left'
    ctx.restore()
  }

  // 6. 悬停/轮播联动：地质产状底纹 + 地层褶皱剖面 + 区域断层 + 钻孔柱状图
  if (layerAlphas.geology > 0.01) {
    const emph = layerAlphas.geology
    ctx.save()

    // 6.0 全画布经典地质产状走向/倾向符号底纹（Strike & Dip symbols）
    const dipStep = width < 768 ? 110 : 140
    ctx.strokeStyle = light
      ? `rgba(136, 19, 55, ${(0.18 * emph).toFixed(3)})`
      : `rgba(251, 113, 133, ${(0.2 * emph).toFixed(3)})`
    ctx.lineWidth = 1.05
    for (let gy = dipStep * 0.55; gy < height * 0.8; gy += dipStep) {
      for (let gx = dipStep * 0.5; gx < width; gx += dipStep) {
        const ang = -0.35 + ((Math.round(gx + gy) % 5) - 2) * 0.14
        ctx.save()
        ctx.translate(gx, gy)
        ctx.rotate(ang)
        ctx.beginPath()
        ctx.moveTo(-10, 0)
        ctx.lineTo(10, 0)
        ctx.moveTo(0, 0)
        ctx.lineTo(0, 5.5)
        ctx.stroke()
        ctx.restore()
      }
    }

    const drawGeoBadge = (
      x: number,
      y: number,
      text: string,
      fg: string,
      bg: string,
      border: string,
    ) => {
      ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
      const padX = 6
      const w = ctx.measureText(text).width + padX * 2
      const h = 18
      ctx.fillStyle = bg
      ctx.strokeStyle = border
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.roundRect(x - w / 2, y - h / 2, w, h, 4)
      ctx.fill()
      ctx.stroke()
      ctx.fillStyle = fg
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, x, y + 0.5)
    }

    // 6.1 四层褶皱地层半透明色带（从左下方缓缓延伸至中上部开阔区）
    const strataColors = light
      ? [
          { fill: 'rgba(180, 120, 62, 0.22)', stroke: 'rgba(146, 64, 14, 0.45)', hatch: 'rgba(146, 64, 14, 0.14)' },
          { fill: 'rgba(190, 82, 92, 0.20)', stroke: 'rgba(159, 18, 57, 0.45)', hatch: 'rgba(159, 18, 57, 0.14)' },
          { fill: 'rgba(54, 130, 138, 0.20)', stroke: 'rgba(15, 118, 110, 0.46)', hatch: 'rgba(15, 118, 110, 0.14)' },
          { fill: 'rgba(136, 56, 68, 0.18)', stroke: 'rgba(136, 19, 55, 0.44)', hatch: 'rgba(136, 19, 55, 0.14)' },
        ]
      : [
          { fill: 'rgba(180, 126, 76, 0.13)', stroke: 'rgba(217, 166, 108, 0.40)', hatch: 'rgba(217, 166, 108, 0.09)' },
          { fill: 'rgba(174, 88, 102, 0.12)', stroke: 'rgba(220, 122, 138, 0.40)', hatch: 'rgba(220, 122, 138, 0.09)' },
          { fill: 'rgba(54, 136, 146, 0.12)', stroke: 'rgba(94, 188, 198, 0.42)', hatch: 'rgba(94, 188, 198, 0.09)' },
          { fill: 'rgba(130, 74, 84, 0.11)', stroke: 'rgba(184, 108, 122, 0.38)', hatch: 'rgba(184, 108, 122, 0.08)' },
        ]

    const bandStart = 0
    const bandEnd = width
    const bandSamples = 44
    const bandThickness = Math.max(18, height * 0.032)

    const foldY = (x: number, layerIdx: number) => {
      const f = (x - bandStart) / (bandEnd - bandStart)
      const wave =
        Math.sin(f * Math.PI * 2.6 + 0.4) * height * 0.026 +
        Math.cos(f * Math.PI * 4.4 - 0.5) * height * 0.009
      return height * 0.82 + wave + layerIdx * bandThickness
    }

    ctx.globalAlpha = emph
    for (let l = 0; l < 4; l++) {
      const palette = strataColors[l]
      ctx.beginPath()
      for (let i = 0; i <= bandSamples; i++) {
        const x = bandStart + ((bandEnd - bandStart) * i) / bandSamples
        const y = foldY(x, l)
        if (i === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      for (let i = bandSamples; i >= 0; i--) {
        const x = bandStart + ((bandEnd - bandStart) * i) / bandSamples
        const y = foldY(x, l + 1)
        ctx.lineTo(x, y)
      }
      ctx.closePath()
      ctx.fillStyle = palette.fill
      ctx.fill()

      // 层内岩性斜线纹理（交替方向提升地层辨识度）
      ctx.save()
      ctx.clip()
      ctx.strokeStyle = palette.hatch
      ctx.lineWidth = 1
      ctx.beginPath()
      const step = l % 2 === 0 ? 18 : 22
      const dir = l % 2 === 0 ? 1 : -1
      for (let hx = bandStart - height * 0.5; hx < bandEnd + height * 0.5; hx += step) {
        ctx.moveTo(hx, height * 0.25)
        ctx.lineTo(hx + dir * height * 0.35, height)
      }
      ctx.stroke()
      ctx.restore()

      // 层界面描边
      ctx.beginPath()
      for (let i = 0; i <= bandSamples; i++) {
        const x = bandStart + ((bandEnd - bandStart) * i) / bandSamples
        const y = foldY(x, l)
        if (i === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      ctx.strokeStyle = palette.stroke
      ctx.lineWidth = l === 0 ? 1.5 : 1.15
      ctx.stroke()
    }

    // 6.2 区域斜交断层线（F1 断层 + 倾向短齿 + 错动方向箭头）
    const fx1 = hasWings ? stageRight + wingW * 0.22 : width * 0.49
    const fy1 = hasWings ? height * 0.78 : height * 0.86
    const fx2 = hasWings ? stageRight + wingW * 0.78 : width * 0.53
    const fy2 = hasWings ? height * 0.2 : height * 0.18
    const faultColor = light ? 'rgba(190, 18, 60, 0.86)' : 'rgba(244, 114, 132, 0.70)'
    const fdx = fx2 - fx1
    const fdy = fy2 - fy1
    const fLen = Math.hypot(fdx, fdy)
    const fnx = -fdy / fLen
    const fny = fdx / fLen

    ctx.beginPath()
    ctx.moveTo(fx1, fy1)
    ctx.lineTo(fx2, fy2)
    ctx.strokeStyle = faultColor
    ctx.lineWidth = 2
    ctx.setLineDash([9, 4, 2, 4])
    ctx.stroke()
    ctx.setLineDash([])

    // 断层倾向短齿
    ctx.beginPath()
    for (let i = 1; i <= 10; i++) {
      const f = i / 11
      const px = fx1 + fdx * f
      const py = fy1 + fdy * f
      ctx.moveTo(px, py)
      ctx.lineTo(px + fnx * 8, py + fny * 8)
    }
    ctx.strokeStyle = faultColor
    ctx.lineWidth = 1.25
    ctx.stroke()

    // 断层两侧错动指示箭头
    const midX = fx1 + fdx * 0.54
    const midY = fy1 + fdy * 0.54
    const ux = fdx / fLen
    const uy = fdy / fLen
    const drawFaultArrow = (side: 1 | -1, dir: 1 | -1) => {
      const ox = midX + fnx * 13 * side
      const oy = midY + fny * 13 * side
      const ax1 = ox - ux * 14 * dir
      const ay1 = oy - uy * 14 * dir
      const ax2 = ox + ux * 14 * dir
      const ay2 = oy + uy * 14 * dir
      ctx.beginPath()
      ctx.moveTo(ax1, ay1)
      ctx.lineTo(ax2, ay2)
      ctx.moveTo(ax2, ay2)
      ctx.lineTo(ax2 - ux * 6 * dir + fnx * 4 * side, ay2 - uy * 6 * dir + fny * 4 * side)
      ctx.strokeStyle = faultColor
      ctx.lineWidth = 1.5
      ctx.stroke()
    }
    drawFaultArrow(1, 1)
    drawFaultArrow(-1, -1)

    const geoFg = light ? 'rgba(136, 19, 55, 0.96)' : 'rgba(226, 232, 240, 0.92)'
    const geoBg = light ? 'rgba(255, 241, 242, 0.92)' : 'rgba(9, 17, 34, 0.84)'
    const geoBd = light ? 'rgba(190, 18, 60, 0.55)' : 'rgba(244, 114, 132, 0.48)'
    drawGeoBadge(
      hasWings ? fx1 + fdx * 0.68 - 42 : fx1 + fdx * 0.72 + 40,
      hasWings ? fy1 + fdy * 0.68 : fy1 + fdy * 0.72,
      'F1 断层',
      geoFg,
      geoBg,
      geoBd,
    )

    // 6.3 三处竖向地质钻孔柱状图（带分层色柱与游走测井脉冲光点，避开主内容区）
    const boreholes = hasWings
      ? [
          { x: stageLeft * 0.52, topY: height * 0.48, depth: Math.min(180, height * 0.22), label: 'ZK-01 · -240m', phase: 0.0 },
          { x: width * 0.5, topY: height * 0.16, depth: Math.min(115, height * 0.14), label: 'ZK-02 · -310m', phase: 0.36 },
          { x: stageRight + wingW * 0.64, topY: height * 0.52, depth: Math.min(175, height * 0.21), label: 'ZK-03 · -185m', phase: 0.68 },
        ]
      : [
          { x: width * 0.2, topY: height * 0.81, depth: Math.min(96, height * 0.11), label: 'ZK-01 · -240m', phase: 0.0 },
          { x: width * 0.5, topY: height * 0.81, depth: Math.min(96, height * 0.11), label: 'ZK-02 · -310m', phase: 0.36 },
          { x: width * 0.8, topY: height * 0.81, depth: Math.min(96, height * 0.11), label: 'ZK-03 · -185m', phase: 0.68 },
        ]
    const segRatios = [0.22, 0.28, 0.24, 0.26]
    const colW = 10

    for (const bh of boreholes) {
      let curY = bh.topY
      // 孔壁底影与外框
      ctx.fillStyle = light ? 'rgba(255, 255, 255, 0.72)' : 'rgba(6, 12, 24, 0.72)'
      ctx.fillRect(bh.x - colW / 2, bh.topY, colW, bh.depth)

      for (let s = 0; s < segRatios.length; s++) {
        const sh = bh.depth * segRatios[s]
        ctx.fillStyle = strataColors[s].stroke
        ctx.globalAlpha = emph * (light ? 0.62 : 0.7)
        ctx.fillRect(bh.x - colW / 2 + 1, curY, colW - 2, sh)
        ctx.globalAlpha = emph
        curY += sh
      }

      ctx.strokeStyle = light ? 'rgba(136, 19, 55, 0.78)' : 'rgba(251, 113, 133, 0.85)'
      ctx.lineWidth = 1.2
      ctx.strokeRect(bh.x - colW / 2, bh.topY, colW, bh.depth)

      // 孔口三角标
      ctx.beginPath()
      ctx.moveTo(bh.x, bh.topY - 2)
      ctx.lineTo(bh.x - 5.5, bh.topY - 10)
      ctx.lineTo(bh.x + 5.5, bh.topY - 10)
      ctx.closePath()
      ctx.fillStyle = faultColor
      ctx.fill()

      // 测井脉冲光点
      if (!reducedMotion) {
        const p = (pulseClock * 0.42 + bh.phase) % 1
        const py = bh.topY + p * bh.depth
        ctx.beginPath()
        ctx.arc(bh.x, py, 5.5, 0, Math.PI * 2)
        ctx.fillStyle = light ? 'rgba(255, 241, 242, 0.85)' : 'rgba(254, 205, 211, 0.92)'
        ctx.fill()
        ctx.strokeStyle = faultColor
        ctx.lineWidth = 1.4
        ctx.stroke()
      }

      drawGeoBadge(bh.x, bh.topY - 22, bh.label, geoFg, geoBg, geoBd)
    }

    ctx.textAlign = 'left'
    ctx.globalAlpha = 1
    ctx.restore()
  }

  // 7. 悬停/轮播联动：全屏等轴测三维空间基底格网 + 白模建筑群 + 3D Tiles 包围盒
  if (layerAlphas.model3d > 0.01) {
    const emph = layerAlphas.model3d
    ctx.save()

    // 7.0 全幅等轴测菱形三维空间基底格网（脱离等高线）
    const fullIso = width < 768 ? 64 : 84
    const slope = 0.52
    ctx.strokeStyle = light
      ? `rgba(79, 70, 229, ${(0.12 * emph).toFixed(3)})`
      : `rgba(129, 140, 248, ${(0.15 * emph).toFixed(3)})`
    ctx.lineWidth = 0.8
    ctx.beginPath()
    const span = width + height * 2
    for (let x = -height * 2; x < span; x += fullIso) {
      ctx.moveTo(x, 0)
      ctx.lineTo(x + height / slope, height)
      ctx.moveTo(x, 0)
      ctx.lineTo(x - height / slope, height)
    }
    ctx.stroke()

    const draw3dBadge = (
      x: number,
      y: number,
      text: string,
      fg: string,
      bg: string,
      border: string,
    ) => {
      ctx.font = '600 10px "JetBrains Mono", "Fira Code", monospace'
      const padX = 6
      const w = ctx.measureText(text).width + padX * 2
      const h = 18
      ctx.fillStyle = bg
      ctx.strokeStyle = border
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.roundRect(x - w / 2, y - h / 2, w, h, 4)
      ctx.fill()
      ctx.stroke()
      ctx.fillStyle = fg
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, x, y + 0.5)
    }

    const scale = Math.min(width, height) / 900
    const isoStepX = 28 * scale
    const isoStepY = 15 * scale
    const extrude = 0.25 + emph * 0.75

    const drawIsoBuilding = (
      cx: number,
      cy: number,
      hw: number,
      hh: number,
      rawH: number,
      isHero = false,
    ) => {
      const h = rawH * extrude
      // 地面柔和投影
      ctx.fillStyle = light ? 'rgba(30, 58, 138, 0.08)' : 'rgba(2, 6, 23, 0.42)'
      ctx.beginPath()
      ctx.moveTo(cx - hw, cy)
      ctx.lineTo(cx, cy + hh)
      ctx.lineTo(cx + hw * 1.45, cy + hh * 0.35)
      ctx.lineTo(cx + hw * 0.45, cy - hh * 0.65)
      ctx.closePath()
      ctx.fill()

      // 左侧面（蓝图玻璃冷青蓝）
      ctx.beginPath()
      ctx.moveTo(cx - hw, cy - h)
      ctx.lineTo(cx, cy + hh - h)
      ctx.lineTo(cx, cy + hh)
      ctx.lineTo(cx - hw, cy)
      ctx.closePath()
      ctx.fillStyle = light
        ? isHero
          ? `rgba(79, 70, 229, ${(0.28 * emph).toFixed(3)})`
          : `rgba(99, 102, 241, ${(0.20 * emph).toFixed(3)})`
        : isHero
          ? `rgba(56, 189, 248, ${(0.18 * emph).toFixed(3)})`
          : `rgba(56, 189, 248, ${(0.13 * emph).toFixed(3)})`
      ctx.fill()

      // 右侧面（深蓝玻璃阴影面）
      ctx.beginPath()
      ctx.moveTo(cx, cy + hh - h)
      ctx.lineTo(cx + hw, cy - h)
      ctx.lineTo(cx + hw, cy)
      ctx.lineTo(cx, cy + hh)
      ctx.closePath()
      ctx.fillStyle = light
        ? isHero
          ? `rgba(55, 48, 163, ${(0.34 * emph).toFixed(3)})`
          : `rgba(67, 56, 202, ${(0.26 * emph).toFixed(3)})`
        : isHero
          ? `rgba(15, 35, 68, ${(0.48 * emph).toFixed(3)})`
          : `rgba(15, 35, 68, ${(0.38 * emph).toFixed(3)})`
      ctx.fill()

      // 顶面（冰青微亮玻璃面）
      ctx.beginPath()
      ctx.moveTo(cx, cy - hh - h)
      ctx.lineTo(cx + hw, cy - h)
      ctx.lineTo(cx, cy + hh - h)
      ctx.lineTo(cx - hw, cy - h)
      ctx.closePath()
      ctx.fillStyle = light
        ? isHero
          ? `rgba(199, 210, 254, ${(0.82 * emph).toFixed(3)})`
          : `rgba(224, 231, 255, ${(0.76 * emph).toFixed(3)})`
        : isHero
          ? `rgba(148, 197, 255, ${(0.26 * emph).toFixed(3)})`
          : `rgba(148, 197, 255, ${(0.19 * emph).toFixed(3)})`
      ctx.fill()

      // 建筑硬朗棱线
      ctx.strokeStyle = light
        ? `rgba(55, 48, 163, ${(isHero ? 0.85 : 0.62) * emph})`
        : `rgba(125, 211, 252, ${(isHero ? 0.72 : 0.52) * emph})`
      ctx.lineWidth = isHero ? 1.4 : 1.05
      ctx.beginPath()
      ctx.moveTo(cx, cy - hh - h)
      ctx.lineTo(cx + hw, cy - h)
      ctx.lineTo(cx, cy + hh - h)
      ctx.lineTo(cx - hw, cy - h)
      ctx.closePath()
      ctx.moveTo(cx - hw, cy - h)
      ctx.lineTo(cx - hw, cy)
      ctx.lineTo(cx, cy + hh)
      ctx.lineTo(cx + hw, cy)
      ctx.lineTo(cx + hw, cy - h)
      ctx.moveTo(cx, cy + hh - h)
      ctx.lineTo(cx, cy + hh)
      ctx.stroke()

      // 主楼往复高程扫描光框
      if (isHero && !reducedMotion) {
        const scan = 0.5 + 0.5 * Math.sin(pulseClock * 2.1)
        const sy = cy - h * scan
        ctx.beginPath()
        ctx.moveTo(cx, sy - hh)
        ctx.lineTo(cx + hw * 1.06, sy)
        ctx.lineTo(cx, sy + hh)
        ctx.lineTo(cx - hw * 1.06, sy)
        ctx.closePath()
        ctx.strokeStyle = light
          ? `rgba(37, 99, 235, ${(0.9 * emph).toFixed(3)})`
          : `rgba(0, 229, 255, ${(0.95 * emph).toFixed(3)})`
        ctx.lineWidth = 1.8
        ctx.stroke()
        ctx.fillStyle = light
          ? `rgba(37, 99, 235, ${(0.12 * emph).toFixed(3)})`
          : `rgba(0, 229, 255, ${(0.16 * emph).toFixed(3)})`
        ctx.fill()
      }
    }

    const drawCluster = (
      ox: number,
      oy: number,
      buildings: Array<{ dx: number; dy: number; w: number; h: number; hero?: boolean }>,
      boxW: number,
      boxH: number,
      boxZ: number,
      badges: Array<{ dx: number; dy: number; text: string }>,
    ) => {
      // 等轴测地面参考格网
      ctx.strokeStyle = light
        ? `rgba(79, 70, 229, ${(0.22 * emph).toFixed(3)})`
        : `rgba(129, 140, 248, ${(0.26 * emph).toFixed(3)})`
      ctx.lineWidth = 0.85
      ctx.beginPath()
      const gridN = 3
      for (let i = -gridN; i <= gridN; i++) {
        ctx.moveTo(ox + (i - gridN) * isoStepX, oy + (i + gridN) * isoStepY * 0.5)
        ctx.lineTo(ox + (i + gridN) * isoStepX, oy + (i - gridN) * isoStepY * 0.5)
        ctx.moveTo(ox + (i - gridN) * isoStepX, oy + (-i - gridN) * isoStepY * 0.5)
        ctx.lineTo(ox + (i + gridN) * isoStepX, oy + (-i + gridN) * isoStepY * 0.5)
      }
      ctx.stroke()

      // 按屏幕 Y 排序绘制建筑（远到近避免遮挡错乱）
      const sorted = [...buildings].sort((a, b) => a.dy - b.dy)
      for (const b of sorted) {
        drawIsoBuilding(
          ox + b.dx * scale,
          oy + b.dy * scale,
          b.w * scale,
          b.w * 0.55 * scale,
          b.h * scale,
          Boolean(b.hero),
        )
      }

      // 3D Tiles 虚线包围盒框架
      const bW = boxW * scale
      const bH = boxH * scale
      const bZ = boxZ * scale * extrude
      ctx.save()
      ctx.setLineDash([5, 4])
      ctx.strokeStyle = light
        ? `rgba(37, 99, 235, ${(0.62 * emph).toFixed(3)})`
        : `rgba(56, 189, 248, ${(0.72 * emph).toFixed(3)})`
      ctx.lineWidth = 1.2
      ctx.beginPath()
      // 底框
      ctx.moveTo(ox, oy - bH)
      ctx.lineTo(ox + bW, oy)
      ctx.lineTo(ox, oy + bH)
      ctx.lineTo(ox - bW, oy)
      ctx.closePath()
      // 顶框
      ctx.moveTo(ox, oy - bH - bZ)
      ctx.lineTo(ox + bW, oy - bZ)
      ctx.lineTo(ox, oy + bH - bZ)
      ctx.lineTo(ox - bW, oy - bZ)
      ctx.closePath()
      // 竖向棱
      ctx.moveTo(ox - bW, oy)
      ctx.lineTo(ox - bW, oy - bZ)
      ctx.moveTo(ox + bW, oy)
      ctx.lineTo(ox + bW, oy - bZ)
      ctx.moveTo(ox, oy + bH)
      ctx.lineTo(ox, oy + bH - bZ)
      ctx.moveTo(ox, oy - bH)
      ctx.lineTo(ox, oy - bH - bZ)
      ctx.stroke()
      ctx.restore()

      const fg = light ? 'rgba(49, 46, 129, 0.96)' : 'rgba(226, 232, 240, 0.92)'
      const bg = light ? 'rgba(238, 242, 255, 0.92)' : 'rgba(9, 17, 34, 0.84)'
      const bd = light ? 'rgba(79, 70, 229, 0.52)' : 'rgba(125, 211, 252, 0.46)'
      for (const b of badges) {
        draw3dBadge(ox + b.dx * scale, oy + b.dy * scale, b.text, fg, bg, bd)
      }
    }

    const badgeFg = light ? 'rgba(49, 46, 129, 0.96)' : 'rgba(226, 232, 240, 0.92)'
    const badgeBg = light ? 'rgba(238, 242, 255, 0.92)' : 'rgba(9, 17, 34, 0.84)'
    const badgeBd = light ? 'rgba(79, 70, 229, 0.52)' : 'rgba(125, 211, 252, 0.46)'

    // 7.1 几何原语 A：圆柱体 + 测地线穹顶（BIM 设施）
    const drawDomeFacility = (ox: number, oy: number, r: number, cylH: number) => {
      const ry = r * 0.5
      const h = cylH * extrude
      // 底座阴影
      ctx.fillStyle = light ? 'rgba(30, 58, 138, 0.08)' : 'rgba(2, 6, 23, 0.42)'
      ctx.beginPath()
      ctx.ellipse(ox + r * 0.25, oy + ry * 0.15, r * 1.15, ry * 1.05, 0, 0, Math.PI * 2)
      ctx.fill()

      // 圆柱侧面渐变
      const cylGrad = ctx.createLinearGradient(ox - r, 0, ox + r, 0)
      if (light) {
        cylGrad.addColorStop(0, `rgba(99, 102, 241, ${(0.24 * emph).toFixed(3)})`)
        cylGrad.addColorStop(0.45, `rgba(199, 210, 254, ${(0.58 * emph).toFixed(3)})`)
        cylGrad.addColorStop(1, `rgba(55, 48, 163, ${(0.36 * emph).toFixed(3)})`)
      } else {
        cylGrad.addColorStop(0, `rgba(56, 189, 248, ${(0.12 * emph).toFixed(3)})`)
        cylGrad.addColorStop(0.42, `rgba(148, 197, 255, ${(0.22 * emph).toFixed(3)})`)
        cylGrad.addColorStop(1, `rgba(15, 35, 68, ${(0.42 * emph).toFixed(3)})`)
      }
      ctx.beginPath()
      ctx.ellipse(ox, oy, r, ry, 0, 0, Math.PI)
      ctx.lineTo(ox - r, oy - h)
      ctx.ellipse(ox, oy - h, r, ry, 0, Math.PI, 0, true)
      ctx.closePath()
      ctx.fillStyle = cylGrad
      ctx.fill()
      ctx.strokeStyle = light ? `rgba(55, 48, 163, ${0.72 * emph})` : `rgba(125, 211, 252, ${0.58 * emph})`
      ctx.lineWidth = 1.2
      ctx.stroke()

      // 半球测地线穹顶
      const domeTopY = oy - h
      ctx.beginPath()
      ctx.ellipse(ox, domeTopY, r, ry, 0, 0, Math.PI)
      ctx.arc(ox, domeTopY, r, Math.PI, 0, false)
      ctx.closePath()
      ctx.fillStyle = light
        ? `rgba(165, 180, 252, ${(0.52 * emph).toFixed(3)})`
        : `rgba(148, 197, 255, ${(0.14 * emph).toFixed(3)})`
      ctx.fill()
      ctx.strokeStyle = light ? `rgba(55, 48, 163, ${0.78 * emph})` : `rgba(125, 211, 252, ${0.64 * emph})`
      ctx.lineWidth = 1.25
      ctx.stroke()

      // 经线与纬线肋骨
      ctx.strokeStyle = light ? `rgba(79, 70, 229, ${0.38 * emph})` : `rgba(125, 211, 252, ${0.3 * emph})`
      ctx.lineWidth = 0.85
      for (const frac of [0.38, 0.72]) {
        ctx.beginPath()
        ctx.ellipse(ox, domeTopY, r * frac, r, 0, Math.PI, 0, false)
        ctx.stroke()
      }
      ctx.beginPath()
      ctx.ellipse(ox, domeTopY - r * 0.42, r * 0.9, ry * 0.46, 0, 0, Math.PI * 2)
      ctx.stroke()

      // 穹顶中心环标
      ctx.beginPath()
      ctx.arc(ox, domeTopY - r, 2.8, 0, Math.PI * 2)
      ctx.fillStyle = light ? '#2563eb' : '#00e5ff'
      ctx.fill()

      draw3dBadge(ox, domeTopY - r - 20, 'BIM · 穹顶', badgeFg, badgeBg, badgeBd)
    }

    // 7.2 几何原语 B：斜向三维斜拉桥模型
    const drawCableBridge = (ox: number, oy: number, s: number) => {
      const dx = 128 * s
      const dy = -42 * s
      const w = 13 * s
      const p1x = ox - dx * 0.5
      const p1y = oy - dy * 0.5
      const p2x = ox + dx * 0.5
      const p2y = oy + dy * 0.5

      // 桥墩
      const piers = [0.22, 0.5, 0.78]
      ctx.strokeStyle = light ? `rgba(55, 48, 163, ${0.62 * emph})` : `rgba(125, 211, 252, ${0.48 * emph})`
      ctx.lineWidth = 3 * s
      for (const f of piers) {
        const px = p1x + dx * f
        const py = p1y + dy * f
        ctx.beginPath()
        ctx.moveTo(px, py)
        ctx.lineTo(px, py + 24 * s)
        ctx.stroke()
      }

      // 桥面
      ctx.beginPath()
      ctx.moveTo(p1x - w, p1y - w * 0.45)
      ctx.lineTo(p2x - w, p2y - w * 0.45)
      ctx.lineTo(p2x + w, p2y + w * 0.45)
      ctx.lineTo(p1x + w, p1y + w * 0.45)
      ctx.closePath()
      ctx.fillStyle = light
        ? `rgba(199, 210, 254, ${(0.82 * emph).toFixed(3)})`
        : `rgba(148, 197, 255, ${(0.22 * emph).toFixed(3)})`
      ctx.fill()
      ctx.strokeStyle = light ? `rgba(55, 48, 163, ${0.84 * emph})` : `rgba(125, 211, 252, ${0.68 * emph})`
      ctx.lineWidth = 1.25
      ctx.stroke()

      // 桥塔与斜拉索
      for (const tf of [0.3, 0.7]) {
        const tx = p1x + dx * tf
        const ty = p1y + dy * tf
        const towerH = 66 * s * extrude
        const topY = ty - towerH

        // H 型桥塔双柱
        ctx.strokeStyle = light ? `rgba(49, 46, 129, ${0.88 * emph})` : `rgba(186, 230, 253, ${0.78 * emph})`
        ctx.lineWidth = 2.2 * s
        ctx.beginPath()
        ctx.moveTo(tx - 6 * s, ty - 2 * s)
        ctx.lineTo(tx - 4 * s, topY)
        ctx.moveTo(tx + 6 * s, ty + 2 * s)
        ctx.lineTo(tx + 4 * s, topY)
        ctx.moveTo(tx - 4.5 * s, topY + 12 * s)
        ctx.lineTo(tx + 4.5 * s, topY + 12 * s)
        ctx.stroke()

        // 扇形斜拉索
        ctx.strokeStyle = light ? `rgba(37, 99, 235, ${0.46 * emph})` : `rgba(0, 229, 255, ${0.52 * emph})`
        ctx.lineWidth = 0.85
        for (const offset of [-0.24, -0.16, -0.09, 0.09, 0.16, 0.24]) {
          const cf = Math.max(0.02, Math.min(0.98, tf + offset))
          const cx = p1x + dx * cf
          const cy = p1y + dy * cf
          ctx.beginPath()
          ctx.moveTo(tx, topY + 4 * s)
          ctx.lineTo(cx, cy)
          ctx.stroke()
        }
      }

      draw3dBadge(ox, oy + 40 * s, '三维桥梁', badgeFg, badgeBg, badgeBd)
    }

    // 7.3 几何原语 C：轻盈三维点云八叉树采样块
    const drawPointCloudCube = (ox: number, oy: number, size: number) => {
      const hw = size
      const hh = size * 0.5
      const h = size * 1.1 * extrude

      // 八叉树外框
      ctx.save()
      ctx.setLineDash([4, 4])
      ctx.strokeStyle = light ? `rgba(2, 132, 199, ${0.65 * emph})` : `rgba(56, 189, 248, ${0.72 * emph})`
      ctx.lineWidth = 1.1
      ctx.beginPath()
      ctx.moveTo(ox, oy - hh)
      ctx.lineTo(ox + hw, oy)
      ctx.lineTo(ox, oy + hh)
      ctx.lineTo(ox - hw, oy)
      ctx.closePath()
      ctx.moveTo(ox, oy - hh - h)
      ctx.lineTo(ox + hw, oy - h)
      ctx.lineTo(ox, oy + hh - h)
      ctx.lineTo(ox - hw, oy - h)
      ctx.closePath()
      ctx.moveTo(ox - hw, oy)
      ctx.lineTo(ox - hw, oy - h)
      ctx.moveTo(ox + hw, oy)
      ctx.lineTo(ox + hw, oy - h)
      ctx.moveTo(ox, oy + hh)
      ctx.lineTo(ox, oy + hh - h)
      ctx.moveTo(ox, oy - hh)
      ctx.lineTo(ox, oy - hh - h)
      ctx.stroke()
      ctx.setLineDash([])

      // 内部悬浮 LiDAR 彩色三维点云
      const pcColors = light
        ? ['#0284c7', '#2563eb', '#0d9488', '#4f46e5', '#d97706']
        : ['#22d3ee', '#38bdf8', '#2dd4bf', '#818cf8', '#fbbf24']
      const pointCount = 46
      for (let i = 0; i < pointCount; i++) {
        const u = ((i * 37) % 100) / 100 - 0.5
        const v = ((i * 61) % 100) / 100 - 0.5
        const z = ((i * 23) % 100) / 100
        const jitter = reducedMotion ? 0 : Math.sin(pulseClock * 2.0 + i * 0.7) * 2
        const px = ox + (u - v) * hw * 0.85
        const py = oy + (u + v) * hh * 0.85 - z * h * 0.92 + jitter
        const col = pcColors[Math.min(pcColors.length - 1, Math.floor(z * pcColors.length))]
        ctx.beginPath()
        ctx.arc(px, py, 1.5 + z * 1.1, 0, Math.PI * 2)
        ctx.fillStyle = col
        ctx.globalAlpha = emph * (0.45 + z * 0.45)
        ctx.fill()
      }
      ctx.globalAlpha = 1
      ctx.restore()

      draw3dBadge(ox, oy + hh + 16, 'Point Cloud', badgeFg, badgeBg, badgeBd)
    }

    // 7.4 几何原语 D：人字坡屋顶厂房 / 曲面场馆异形体块
    const drawGableHall = (ox: number, oy: number, hw: number, hh: number, wallH: number, roofH: number) => {
      const h = wallH * extrude
      const rh = roofH * extrude
      // 左侧墙
      ctx.beginPath()
      ctx.moveTo(ox - hw, oy - h)
      ctx.lineTo(ox, oy + hh - h)
      ctx.lineTo(ox, oy + hh)
      ctx.lineTo(ox - hw, oy)
      ctx.closePath()
      ctx.fillStyle = light ? `rgba(79, 70, 229, ${(0.22 * emph).toFixed(3)})` : `rgba(56, 189, 248, ${(0.13 * emph).toFixed(3)})`
      ctx.fill()
      ctx.strokeStyle = light ? `rgba(55, 48, 163, ${0.7 * emph})` : `rgba(125, 211, 252, ${0.56 * emph})`
      ctx.lineWidth = 1.1
      ctx.stroke()

      // 右侧墙
      ctx.beginPath()
      ctx.moveTo(ox, oy + hh - h)
      ctx.lineTo(ox + hw, oy - h)
      ctx.lineTo(ox + hw, oy)
      ctx.lineTo(ox, oy + hh)
      ctx.closePath()
      ctx.fillStyle = light ? `rgba(55, 48, 163, ${(0.3 * emph).toFixed(3)})` : `rgba(15, 35, 68, ${(0.4 * emph).toFixed(3)})`
      ctx.fill()
      ctx.stroke()

      // 人字坡屋顶（前坡与后坡）
      const ridgeLeftX = ox - hw * 0.5
      const ridgeLeftY = oy - hh * 0.5 - h - rh
      const ridgeRightX = ox + hw * 0.5
      const ridgeRightY = oy + hh * 0.5 - h - rh

      // 前坡面
      ctx.beginPath()
      ctx.moveTo(ox - hw, oy - h)
      ctx.lineTo(ox, oy + hh - h)
      ctx.lineTo(ridgeRightX, ridgeRightY)
      ctx.lineTo(ridgeLeftX, ridgeLeftY)
      ctx.closePath()
      ctx.fillStyle = light ? `rgba(199, 210, 254, ${(0.84 * emph).toFixed(3)})` : `rgba(148, 197, 255, ${(0.2 * emph).toFixed(3)})`
      ctx.fill()
      ctx.stroke()

      // 右侧三角山墙
      ctx.beginPath()
      ctx.moveTo(ox, oy + hh - h)
      ctx.lineTo(ox + hw, oy - h)
      ctx.lineTo(ridgeRightX, ridgeRightY)
      ctx.closePath()
      ctx.fillStyle = light ? `rgba(129, 140, 248, ${(0.4 * emph).toFixed(3)})` : `rgba(56, 189, 248, ${(0.16 * emph).toFixed(3)})`
      ctx.fill()
      ctx.stroke()
    }

    // 7.5 非对称错落布局：5 种形态迥异的三维模型（零压盖）
    // (1) 中上偏右：阶梯地标摩天楼群 + 天线尖顶 + 3D Tiles 包围盒
    const heroX = width * 0.51
    const heroY = height * 0.28
    drawCluster(
      heroX,
      heroY,
      [
        { dx: -44, dy: -16, w: 22, h: 64 },
        { dx: 38, dy: -20, w: 24, h: 52 },
        { dx: 0, dy: 4, w: 30, h: 128, hero: true },
        { dx: -46, dy: 24, w: 20, h: 42 },
        { dx: 48, dy: 22, w: 22, h: 78 },
      ],
      96,
      54,
      146,
      [
        { dx: 0, dy: -178 * extrude, text: 'H 148m' },
        { dx: -24, dy: 58, text: 'LOD 2 · 3D Tiles' },
      ],
    )
    // 主楼顶部退台与天线尖顶
    const spireTop = heroY + 4 * scale - 128 * scale * extrude - 16.5 * scale
    ctx.beginPath()
    ctx.moveTo(heroX, spireTop)
    ctx.lineTo(heroX, spireTop - 24 * scale * extrude)
    ctx.strokeStyle = light ? `rgba(37, 99, 235, ${0.88 * emph})` : `rgba(0, 229, 255, ${0.92 * emph})`
    ctx.lineWidth = 1.6
    ctx.stroke()

    if (hasWings) {
      // (2) 左翼偏上靠外：圆柱体 + 测地线穹顶（BIM 设施）
      drawDomeFacility(stageLeft * 0.4, height * 0.29, 36 * scale, 52 * scale)

      // (3) 左翼偏下靠内：斜向三维斜拉桥模型
      drawCableBridge(stageLeft * 0.6, height * 0.81, scale * 1.05)

      // (4) 右翼偏上靠内：轻盈三维点云八叉树采样块
      drawPointCloudCube(stageRight + wingW * 0.36, height * 0.21, 36 * scale)

      // (5) 右翼偏下靠外：坡屋顶厂房 + 矮体块倾斜实景组合
      const hallX = stageRight + wingW * 0.64
      const hallY = height * 0.7
      drawIsoBuilding(hallX - 38 * scale, hallY - 12 * scale, 22 * scale, 12 * scale, 48 * scale, false)
      drawGableHall(hallX + 10 * scale, hallY + 8 * scale, 38 * scale, 20 * scale, 36 * scale, 28 * scale)
      draw3dBadge(hallX, hallY + 46 * scale, 'H 62m · 倾斜实景', badgeFg, badgeBg, badgeBd)
    } else {
      // 窄屏精简为非对称双元素：中上阶梯地标群 + 底部偏右三维点云块
      drawPointCloudCube(width * 0.58, height * 0.88, 28 * scale)
    }

    ctx.textAlign = 'left'
    ctx.restore()
  }

  // 8. 矢量数据专属底图：多边形地块 + 线要素网络 + 三角网脉冲与控制点
  const vectorBoost = layerAlphas.vector
  if (vectorBoost > 0.01) {
    ctx.save()
    ctx.globalAlpha = vectorBoost

    // 8.0 矢量多边形要素（地块 / 行政区轮廓 + 顶点圆点）
    const polygons: Array<Array<[number, number]>> = [
      [
        [0.04, 0.16],
        [0.2, 0.12],
        [0.26, 0.3],
        [0.18, 0.48],
        [0.06, 0.42],
      ],
      [
        [0.05, 0.56],
        [0.22, 0.54],
        [0.28, 0.72],
        [0.18, 0.88],
        [0.04, 0.82],
      ],
      [
        [0.76, 0.14],
        [0.94, 0.18],
        [0.96, 0.42],
        [0.82, 0.46],
        [0.72, 0.32],
      ],
      [
        [0.74, 0.58],
        [0.92, 0.54],
        [0.97, 0.78],
        [0.82, 0.88],
        [0.7, 0.74],
      ],
    ]

    for (let pIdx = 0; pIdx < polygons.length; pIdx++) {
      const poly = polygons[pIdx]
      ctx.beginPath()
      poly.forEach(([nx, ny], i) => {
        const px = nx * width
        const py = ny * height
        if (i === 0) ctx.moveTo(px, py)
        else ctx.lineTo(px, py)
      })
      ctx.closePath()
      ctx.fillStyle = light
        ? pIdx % 2 === 0
          ? 'rgba(37, 99, 235, 0.085)'
          : 'rgba(14, 165, 233, 0.075)'
        : pIdx % 2 === 0
          ? 'rgba(56, 189, 248, 0.07)'
          : 'rgba(37, 99, 235, 0.06)'
      ctx.fill()
      ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.5)' : 'rgba(56, 189, 248, 0.58)'
      ctx.lineWidth = 1.4
      ctx.stroke()

      // 多边形顶点节点
      for (const [nx, ny] of poly) {
        ctx.beginPath()
        ctx.arc(nx * width, ny * height, 2.8, 0, Math.PI * 2)
        ctx.fillStyle = light ? '#eef3f9' : '#060c18'
        ctx.fill()
        ctx.strokeStyle = light ? '#2563eb' : '#38bdf8'
        ctx.lineWidth = 1.4
        ctx.stroke()
      }
    }

    // 8.05 带洞多边形（Polygon with Hole / 岛洞环带，evenodd 填充规则）
    {
      const holeCx = hasWings ? stageLeft * 0.48 : width * 0.14
      const holeCy = hasWings ? height * 0.34 : height * 0.32
      const hr = Math.min(width, height) * 0.085
      const outer: Array<[number, number]> = [
        [holeCx - hr * 1.15, holeCy - hr * 0.55],
        [holeCx - hr * 0.15, holeCy - hr * 1.05],
        [holeCx + hr * 1.05, holeCy - hr * 0.6],
        [holeCx + hr * 1.1, holeCy + hr * 0.55],
        [holeCx + hr * 0.1, holeCy + hr * 0.98],
        [holeCx - hr * 0.98, holeCy + hr * 0.65],
      ]
      const inner: Array<[number, number]> = [
        [holeCx - hr * 0.42, holeCy - hr * 0.25],
        [holeCx + hr * 0.38, holeCy - hr * 0.32],
        [holeCx + hr * 0.45, holeCy + hr * 0.32],
        [holeCx - hr * 0.35, holeCy + hr * 0.36],
      ]

      ctx.beginPath()
      outer.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)))
      ctx.closePath()
      inner.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)))
      ctx.closePath()
      ctx.fillStyle = light ? 'rgba(13, 148, 136, 0.15)' : 'rgba(45, 212, 191, 0.16)'
      ctx.fill('evenodd')
      ctx.strokeStyle = light ? 'rgba(15, 118, 110, 0.72)' : 'rgba(45, 212, 191, 0.78)'
      ctx.lineWidth = 1.45
      ctx.stroke()

      // 内外环顶点节点
      for (const [x, y] of [...outer, ...inner]) {
        ctx.beginPath()
        ctx.arc(x, y, 2.5, 0, Math.PI * 2)
        ctx.fillStyle = light ? '#eef3f9' : '#060c18'
        ctx.fill()
        ctx.strokeStyle = light ? '#0f766e' : '#2dd4bf'
        ctx.lineWidth = 1.3
        ctx.stroke()
      }
    }

    // 8.1 矢量干线 / 平滑贝塞尔水系与带方向箭头路由线
    const linestrings: Array<Array<[number, number]>> = [
      [
        [0.02, 0.28],
        [0.14, 0.32],
        [0.26, 0.22],
        [0.44, 0.26],
        [0.58, 0.18],
        [0.78, 0.24],
        [0.98, 0.2],
      ],
      [
        [0.02, 0.72],
        [0.18, 0.68],
        [0.34, 0.82],
        [0.52, 0.86],
        [0.72, 0.76],
        [0.96, 0.8],
      ],
    ]
    ctx.strokeStyle = light ? 'rgba(29, 78, 216, 0.48)' : 'rgba(0, 229, 255, 0.5)'
    ctx.lineWidth = 1.65
    for (const line of linestrings) {
      ctx.beginPath()
      line.forEach(([nx, ny], i) => {
        const px = nx * width
        const py = ny * height
        if (i === 0) ctx.moveTo(px, py)
        else ctx.lineTo(px, py)
      })
      ctx.stroke()
    }

    // 平滑贝塞尔水系曲线
    ctx.beginPath()
    ctx.moveTo(0, height * 0.46)
    ctx.bezierCurveTo(
      width * 0.16,
      height * 0.18,
      width * 0.32,
      height * 0.14,
      width * 0.52,
      height * 0.19,
    )
    ctx.bezierCurveTo(
      width * 0.74,
      height * 0.24,
      width * 0.86,
      height * 0.42,
      width,
      height * 0.38,
    )
    ctx.strokeStyle = light ? 'rgba(2, 132, 199, 0.42)' : 'rgba(34, 211, 238, 0.46)'
    ctx.lineWidth = 2.4
    ctx.stroke()

    // 带方向小箭头的矢量路由折线（右侧翼区或顶部空隙）
    const routePts: Array<[number, number]> = hasWings
      ? [
          [stageRight + wingW * 0.14, height * 0.84],
          [stageRight + wingW * 0.36, height * 0.72],
          [stageRight + wingW * 0.68, height * 0.78],
          [stageRight + wingW * 0.88, height * 0.62],
        ]
      : [
          [width * 0.34, height * 0.14],
          [width * 0.44, height * 0.24],
          [width * 0.56, height * 0.2],
          [width * 0.68, height * 0.26],
        ]
    ctx.strokeStyle = light ? 'rgba(217, 119, 6, 0.72)' : 'rgba(251, 191, 36, 0.76)'
    ctx.fillStyle = ctx.strokeStyle
    ctx.lineWidth = 1.65
    ctx.beginPath()
    routePts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)))
    ctx.stroke()
    for (let i = 0; i < routePts.length - 1; i++) {
      const [x1, y1] = routePts[i]
      const [x2, y2] = routePts[i + 1]
      const mx = (x1 + x2) / 2
      const my = (y1 + y2) / 2
      const ang = Math.atan2(y2 - y1, x2 - x1)
      ctx.beginPath()
      ctx.moveTo(mx + Math.cos(ang) * 5, my + Math.sin(ang) * 5)
      ctx.lineTo(mx - Math.cos(ang - 0.55) * 6, my - Math.sin(ang - 0.55) * 6)
      ctx.lineTo(mx - Math.cos(ang + 0.55) * 6, my - Math.sin(ang + 0.55) * 6)
      ctx.closePath()
      ctx.fill()
    }

    // 8.12 空间缓冲区（Buffer Zone）
    {
      const bx = hasWings ? stageRight + wingW * 0.5 : width * 0.84
      const by = hasWings ? height * 0.48 : height * 0.82
      const br = Math.min(width, height) * 0.068
      ctx.beginPath()
      ctx.arc(bx, by, br, 0, Math.PI * 2)
      ctx.fillStyle = light ? 'rgba(99, 102, 241, 0.09)' : 'rgba(129, 140, 248, 0.14)'
      ctx.fill()
      ctx.setLineDash([5, 4])
      ctx.strokeStyle = light ? 'rgba(79, 70, 229, 0.65)' : 'rgba(129, 140, 248, 0.72)'
      ctx.lineWidth = 1.4
      ctx.stroke()
      ctx.setLineDash([])
      ctx.beginPath()
      ctx.arc(bx, by, 4, 0, Math.PI * 2)
      ctx.fillStyle = light ? '#4f46e5' : '#818cf8'
      ctx.fill()
      drawLayerBadge(
        bx,
        by + br + 13,
        'Buffer · 500m',
        light ? 'rgba(49, 46, 129, 0.96)' : 'rgba(226, 232, 240, 0.92)',
        light ? 'rgba(238, 242, 255, 0.92)' : 'rgba(9, 17, 34, 0.84)',
        light ? 'rgba(79, 70, 229, 0.48)' : 'rgba(129, 140, 248, 0.46)',
      )
    }

    // 8.15 空间框选查询框（BBOX Query）
    {
      const qx = hasWings ? stageLeft * 0.14 : width * 0.06
      const qy = hasWings ? height * 0.57 : height * 0.78
      const qw = hasWings ? Math.min(180, stageLeft * 0.72) : 132
      const qh = hasWings ? 104 : 74
      ctx.fillStyle = light ? 'rgba(37, 99, 235, 0.04)' : 'rgba(0, 229, 255, 0.05)'
      ctx.fillRect(qx, qy, qw, qh)
      ctx.setLineDash([6, 4])
      ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.65)' : 'rgba(0, 229, 255, 0.7)'
      ctx.lineWidth = 1.3
      ctx.strokeRect(qx, qy, qw, qh)
      ctx.setLineDash([])
      // 四角编辑手柄
      const corners: Array<[number, number]> = [
        [qx, qy],
        [qx + qw, qy],
        [qx, qy + qh],
        [qx + qw, qy + qh],
      ]
      for (const [cx, cy] of corners) {
        ctx.fillStyle = light ? '#ffffff' : '#060c18'
        ctx.strokeStyle = light ? '#2563eb' : '#00e5ff'
        ctx.lineWidth = 1.4
        ctx.fillRect(cx - 3.5, cy - 3.5, 7, 7)
        ctx.strokeRect(cx - 3.5, cy - 3.5, 7, 7)
      }
      ctx.font = '600 9.5px "JetBrains Mono", "Fira Code", monospace'
      ctx.fillStyle = light ? 'rgba(30, 64, 175, 0.85)' : 'rgba(103, 232, 249, 0.9)'
      ctx.fillText('BBOX Query', qx + 8, qy + 14)
    }

    // 8.18 离散点簇与聚合点圆标（MultiPoint / Cluster）
    const clusters: Array<{ x: number; y: number; count: string; pts: Array<[number, number]> }> = [
      {
        x: hasWings ? stageRight + wingW * 0.42 : width * 0.72,
        y: hasWings ? height * 0.22 : height * 0.16,
        count: '14',
        pts: [
          [-26, -10],
          [22, -16],
          [28, 12],
          [-20, 18],
          [6, -24],
        ],
      },
      {
        x: hasWings ? stageLeft * 0.56 : width * 0.34,
        y: hasWings ? height * 0.82 : height * 0.89,
        count: '9',
        pts: [
          [-22, -8],
          [20, -10],
          [16, 16],
          [-18, 14],
        ],
      },
    ]
    for (const cl of clusters) {
      // 散点与连接细线
      ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.26)' : 'rgba(56, 189, 248, 0.32)'
      ctx.lineWidth = 0.9
      for (const [dx, dy] of cl.pts) {
        ctx.beginPath()
        ctx.moveTo(cl.x, cl.y)
        ctx.lineTo(cl.x + dx, cl.y + dy)
        ctx.stroke()

        ctx.beginPath()
        ctx.arc(cl.x + dx, cl.y + dy, 2.8, 0, Math.PI * 2)
        ctx.fillStyle = light ? '#2563eb' : '#38bdf8'
        ctx.fill()
      }
      // 聚合圆标
      ctx.beginPath()
      ctx.arc(cl.x, cl.y, 13, 0, Math.PI * 2)
      ctx.fillStyle = light ? 'rgba(37, 99, 235, 0.16)' : 'rgba(0, 229, 255, 0.18)'
      ctx.fill()
      ctx.beginPath()
      ctx.arc(cl.x, cl.y, 9.5, 0, Math.PI * 2)
      ctx.fillStyle = light ? '#2563eb' : '#0284c7'
      ctx.fill()
      ctx.strokeStyle = light ? '#ffffff' : '#67e8f9'
      ctx.lineWidth = 1.4
      ctx.stroke()
      ctx.font = '700 9.5px "JetBrains Mono", "Fira Code", monospace'
      ctx.fillStyle = '#ffffff'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(cl.count, cl.x, cl.y + 0.5)
      ctx.textAlign = 'left'
    }

    // 8.2 测绘三角网虚线与流淌信号脉冲
    ctx.setLineDash([4, 6])
    ctx.beginPath()
    for (const [i, j] of TRIANGULATION_EDGES) {
      const a = CONTROL_POINTS[i]
      const b = CONTROL_POINTS[j]
      ctx.moveTo(a.nx * width, a.ny * height)
      ctx.lineTo(b.nx * width, b.ny * height)
    }
    ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.45)' : 'rgba(56, 189, 248, 0.48)'
    ctx.lineWidth = 1.25
    ctx.stroke()
    ctx.setLineDash([])

    if (!reducedMotion) {
      for (const pulse of EDGE_PULSES) {
        const [i, j] = TRIANGULATION_EDGES[pulse.edgeIdx]
        const a = CONTROL_POINTS[i]
        const b = CONTROL_POINTS[j]
        const t = (pulseClock * pulse.speed + pulse.offset) % 1
        const px = (a.nx + (b.nx - a.nx) * t) * width
        const py = (a.ny + (b.ny - a.ny) * t) * height
        const fade = Math.sin(t * Math.PI)
        const tailT = Math.max(0, t - 0.08)
        const tx = (a.nx + (b.nx - a.nx) * tailT) * width
        const ty = (a.ny + (b.ny - a.ny) * tailT) * height

        const grad = ctx.createLinearGradient(tx, ty, px, py)
        grad.addColorStop(0, light ? 'rgba(37,99,235,0)' : 'rgba(0,229,255,0)')
        grad.addColorStop(
          1,
          light
            ? `rgba(37,99,235,${(0.75 * fade).toFixed(3)})`
            : `rgba(0,229,255,${(0.88 * fade).toFixed(3)})`,
        )
        ctx.beginPath()
        ctx.moveTo(tx, ty)
        ctx.lineTo(px, py)
        ctx.strokeStyle = grad
        ctx.lineWidth = 2.2
        ctx.stroke()

        ctx.beginPath()
        ctx.arc(px, py, 2.8, 0, Math.PI * 2)
        ctx.fillStyle = light
          ? `rgba(37,99,235,${(0.9 * fade).toFixed(3)})`
          : `rgba(103,232,249,${(0.96 * fade).toFixed(3)})`
        ctx.fill()
      }
    }

    // 8.3 大地控制点与周期声呐波纹
    ctx.font = '500 10px "JetBrains Mono", "Fira Code", monospace'
    ctx.textBaseline = 'middle'
    for (let idx = 0; idx < CONTROL_POINTS.length; idx++) {
      const cp = CONTROL_POINTS[idx]
      const x = cp.nx * width
      const y = cp.ny * height
      const isPeak = cp.kind === 'peak'
      const pointColor = light
        ? isPeak
          ? 'rgba(37, 99, 235, 0.85)'
          : 'rgba(180, 83, 9, 0.78)'
        : isPeak
          ? 'rgba(56, 189, 248, 0.92)'
          : 'rgba(251, 191, 36, 0.84)'

      if (!reducedMotion) {
        const wave = (pulseClock * 0.36 + idx * 0.27) % 1
        const ringR = 5 + wave * (isPeak ? 22 : 16)
        const ringAlpha = (1 - wave) * (light ? 0.38 : 0.46)
        ctx.beginPath()
        ctx.arc(x, y, ringR, 0, Math.PI * 2)
        ctx.strokeStyle = light
          ? isPeak
            ? `rgba(37, 99, 235, ${ringAlpha.toFixed(3)})`
            : `rgba(180, 83, 9, ${ringAlpha.toFixed(3)})`
          : isPeak
            ? `rgba(56, 189, 248, ${ringAlpha.toFixed(3)})`
            : `rgba(251, 191, 36, ${ringAlpha.toFixed(3)})`
        ctx.lineWidth = 1
        ctx.stroke()
      }

      if (isPeak) {
        const r = 5.2
        ctx.beginPath()
        ctx.moveTo(x, y - r)
        ctx.lineTo(x + r * 0.92, y + r * 0.75)
        ctx.lineTo(x - r * 0.92, y + r * 0.75)
        ctx.closePath()
        ctx.fillStyle = pointColor
        ctx.fill()
      } else {
        ctx.beginPath()
        ctx.arc(x, y, 3.4, 0, Math.PI * 2)
        ctx.fillStyle = light ? '#eef3f9' : '#060c18'
        ctx.fill()
        ctx.strokeStyle = pointColor
        ctx.lineWidth = 1.4
        ctx.stroke()
        ctx.beginPath()
        ctx.arc(x, y, 1.1, 0, Math.PI * 2)
        ctx.fillStyle = pointColor
        ctx.fill()
      }

      ctx.fillStyle = light ? 'rgba(30, 58, 138, 0.8)' : 'rgba(203, 213, 225, 0.8)'
      ctx.fillText(cp.kind === 'peak' ? `V-${idx + 1}` : cp.label, x + 8, y + 0.5)
    }

    // 8.4 安全空旷区徽标
    const vecFg = light ? 'rgba(30, 64, 175, 0.96)' : 'rgba(226, 232, 240, 0.92)'
    const vecBg = light ? 'rgba(239, 246, 255, 0.92)' : 'rgba(9, 17, 34, 0.84)'
    const vecBd = light ? 'rgba(37, 99, 235, 0.5)' : 'rgba(56, 189, 248, 0.46)'
    if (hasWings) {
      drawLayerBadge(stageRight + wingW * 0.5, height * 0.34, 'MVT · GeoJSON', vecFg, vecBg, vecBd)
      drawLayerBadge(stageLeft * 0.48, height * 0.47, 'Polygon (Hole)', vecFg, vecBg, vecBd)
      drawLayerBadge(width * 0.5, height * 0.22, 'Point / Cluster · LineString', vecFg, vecBg, vecBd)
    } else {
      drawLayerBadge(width * 0.5, height * 0.2, 'MVT · GeoJSON · Cluster', vecFg, vecBg, vecBd)
    }

    ctx.restore()
  }

  // 10. 卫星轨道弧线、渐变尾迹与星下点脉冲
  ctx.save()
  ctx.beginPath()
  const steps = 48
  for (let i = 0; i <= steps; i++) {
    const pt = getOrbitPoint(i / steps)
    if (i === 0) ctx.moveTo(pt.x, pt.y)
    else ctx.lineTo(pt.x, pt.y)
  }
  ctx.setLineDash([6, 8])
  ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.2)' : 'rgba(56, 189, 248, 0.2)'
  ctx.lineWidth = 1
  ctx.stroke()
  ctx.setLineDash([])

  // 卫星渐变弧线尾迹
  const trailSpan = 0.14
  const trailSegs = 16
  for (let i = 0; i < trailSegs; i++) {
    const t0 = satProgress - trailSpan * (1 - i / trailSegs)
    const t1 = satProgress - trailSpan * (1 - (i + 1) / trailSegs)
    if (t1 < 0) continue
    const p0 = getOrbitPoint(Math.max(0, t0))
    const p1 = getOrbitPoint(Math.max(0, t1))
    const a = ((i + 1) / trailSegs) * (light ? 0.55 : 0.7)
    ctx.beginPath()
    ctx.moveTo(p0.x, p0.y)
    ctx.lineTo(p1.x, p1.y)
    ctx.strokeStyle = light
      ? `rgba(37, 99, 235, ${a.toFixed(3)})`
      : `rgba(34, 211, 238, ${a.toFixed(3)})`
    ctx.lineWidth = 1.6
    ctx.stroke()
  }

  const sat = getOrbitPoint(satProgress)
  // 周期性星下点扫描波纹
  if (!reducedMotion) {
    const satWave = (pulseClock * 0.55) % 1
    ctx.beginPath()
    ctx.arc(sat.x, sat.y, 10 + satWave * 24, 0, Math.PI * 2)
    ctx.strokeStyle = light
      ? `rgba(37, 99, 235, ${((1 - satWave) * 0.34).toFixed(3)})`
      : `rgba(0, 229, 255, ${((1 - satWave) * 0.4).toFixed(3)})`
    ctx.lineWidth = 1.1
    ctx.stroke()
  }
  // 外圈星下点扫描环
  ctx.beginPath()
  ctx.arc(sat.x, sat.y, 13, 0, Math.PI * 2)
  ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.24)' : 'rgba(0, 229, 255, 0.28)'
  ctx.lineWidth = 1
  ctx.stroke()
  // 核心卫星点
  ctx.beginPath()
  ctx.arc(sat.x, sat.y, 3.2, 0, Math.PI * 2)
  ctx.fillStyle = light ? '#2563eb' : '#22d3ee'
  ctx.fill()
  ctx.font = '500 9.5px "JetBrains Mono", "Fira Code", monospace'
  ctx.fillStyle = light ? 'rgba(30, 64, 175, 0.66)' : 'rgba(103, 232, 249, 0.68)'
  ctx.fillText('SAT-02', sat.x + 17, sat.y + 3)
  ctx.restore()

  // 11. 桌面端光标所在地图瓦片格网高亮（平滑淡入与十字瞄准短线）
  if (pointer.alpha > 0.02 && width >= 1024) {
    const pAlpha = pointer.alpha
    const nx = Math.max(0, Math.min(1, pointer.smoothX / width))
    const ny = Math.max(0, Math.min(1, pointer.smoothY / height))
    const tile = getMercatorTile(nx, ny, 12)
    const tx = tile.col * tilePx
    const ty = tile.row * tilePx
    const cLen = 10

    ctx.save()
    ctx.globalAlpha = pAlpha
    ctx.fillStyle = light ? 'rgba(37, 99, 235, 0.045)' : 'rgba(0, 229, 255, 0.05)'
    ctx.fillRect(tx, ty, tilePx, tilePx)

    ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.44)' : 'rgba(0, 229, 255, 0.48)'
    ctx.lineWidth = 1.25
    ctx.beginPath()
    // 四角定位框
    ctx.moveTo(tx, ty + cLen)
    ctx.lineTo(tx, ty)
    ctx.lineTo(tx + cLen, ty)
    ctx.moveTo(tx + tilePx - cLen, ty)
    ctx.lineTo(tx + tilePx, ty)
    ctx.lineTo(tx + tilePx, ty + cLen)
    ctx.moveTo(tx + tilePx, ty + tilePx - cLen)
    ctx.lineTo(tx + tilePx, ty + tilePx)
    ctx.lineTo(tx + tilePx - cLen, ty + tilePx)
    ctx.moveTo(tx + cLen, ty + tilePx)
    ctx.lineTo(tx, ty + tilePx)
    ctx.lineTo(tx, ty + tilePx - cLen)
    ctx.stroke()

    // 光标微弱十字瞄准线
    ctx.beginPath()
    ctx.moveTo(pointer.smoothX - 10, pointer.smoothY)
    ctx.lineTo(pointer.smoothX + 10, pointer.smoothY)
    ctx.moveTo(pointer.smoothX, pointer.smoothY - 10)
    ctx.lineTo(pointer.smoothX, pointer.smoothY + 10)
    ctx.strokeStyle = light ? 'rgba(37, 99, 235, 0.25)' : 'rgba(0, 229, 255, 0.3)'
    ctx.lineWidth = 0.85
    ctx.stroke()

    ctx.font = '500 9.5px "JetBrains Mono", "Fira Code", monospace'
    ctx.fillStyle = light ? 'rgba(30, 64, 175, 0.7)' : 'rgba(103, 232, 249, 0.74)'
    ctx.fillText(`Z${tile.z} · ${tile.tileX}/${tile.tileY}`, tx + 6, ty + 14)
    ctx.restore()
  }
}

function resize() {
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  const nextW = Math.max(1, Math.round(rect.width))
  const nextH = Math.max(1, Math.round(rect.height))
  if (nextW === width && nextH === height) return
  width = nextW
  height = nextH
  dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(width * dpr)
  canvas.height = Math.round(height * dpr)
  const ctx = canvas.getContext('2d')
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0)
  buildContours()
  drawFrame()
}

function tick(now: number) {
  if (!lastTime) lastTime = now
  const dt = Math.min(0.05, (now - lastTime) / 1000)
  lastTime = now

  if (!reducedMotion && !document.hidden) {
    satProgress = (satProgress + dt * 0.028) % 1
    radarAngle = (radarAngle + dt * 0.34) % (Math.PI * 2)
    contourWavePhase = (contourWavePhase + dt * 0.095) % 1
    pulseClock += dt
  }

  // 光标瓦片框平滑跟随与淡入淡出
  const targetAlpha = pointer.active ? 1 : 0
  pointer.alpha += (targetAlpha - pointer.alpha) * Math.min(1, dt * 8)
  if (pointer.active) {
    if (pointer.smoothX < -1000) {
      pointer.smoothX = pointer.x
      pointer.smoothY = pointer.y
    } else {
      const follow = Math.min(1, dt * 14)
      pointer.smoothX += (pointer.x - pointer.smoothX) * follow
      pointer.smoothY += (pointer.y - pointer.smoothY) * follow
    }
  }

  // 六类空间资产图层独立指数阻尼交叉淡入淡出（Cross-Fade）
  const blend = 1 - Math.exp(-dt * 3.2)
  for (const key of ALL_LAYERS) {
    const target = props.activeLayer === key ? 1 : 0
    layerAlphas[key] += (target - layerAlphas[key]) * blend
    if (Math.abs(target - layerAlphas[key]) < 0.004) {
      layerAlphas[key] = target
    }
  }

  drawFrame()
  rafId = window.requestAnimationFrame(tick)
}

function syncLayerAlphasInstant() {
  for (const key of ALL_LAYERS) {
    layerAlphas[key] = props.activeLayer === key ? 1 : 0
  }
}

function startLoop() {
  stopLoop()
  lastTime = 0
  if (reducedMotion || document.hidden) {
    syncLayerAlphasInstant()
    drawFrame()
    return
  }
  rafId = window.requestAnimationFrame(tick)
}

function stopLoop() {
  if (rafId) {
    window.cancelAnimationFrame(rafId)
    rafId = 0
  }
}

function handlePointerMove(e: PointerEvent) {
  const canvas = canvasRef.value
  if (!canvas) return
  const rect = canvas.getBoundingClientRect()
  pointer.x = e.clientX - rect.left
  pointer.y = e.clientY - rect.top
  pointer.active =
    pointer.x >= 0 && pointer.y >= 0 && pointer.x <= rect.width && pointer.y <= rect.height
  if (reducedMotion) {
    pointer.smoothX = pointer.x
    pointer.smoothY = pointer.y
    pointer.alpha = pointer.active ? 1 : 0
    drawFrame()
  }
}

function handlePointerLeave() {
  pointer.active = false
  if (reducedMotion) {
    pointer.alpha = 0
    drawFrame()
  }
}

function handleVisibilityChange() {
  if (document.hidden) stopLoop()
  else startLoop()
}

function handleMotionChange(e: MediaQueryListEvent) {
  reducedMotion = e.matches
  startLoop()
}

watch(
  () => [isLight.value, props.activeLayer] as const,
  () => {
    if (reducedMotion || !rafId) {
      syncLayerAlphasInstant()
      drawFrame()
    }
  },
)

onMounted(() => {
  if (typeof window === 'undefined') return
  mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  reducedMotion = mediaQuery.matches
  mediaQuery.addEventListener('change', handleMotionChange)
  syncLayerAlphasInstant()
  resize()
  if (typeof ResizeObserver !== 'undefined' && canvasRef.value?.parentElement) {
    resizeObserver = new ResizeObserver(resize)
    resizeObserver.observe(canvasRef.value.parentElement)
  } else {
    window.addEventListener('resize', resize)
  }
  window.addEventListener('pointermove', handlePointerMove, { passive: true })
  document.addEventListener('pointerleave', handlePointerLeave)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  startLoop()
})

onBeforeUnmount(() => {
  stopLoop()
  resizeObserver?.disconnect()
  resizeObserver = null
  window.removeEventListener('resize', resize)
  mediaQuery?.removeEventListener('change', handleMotionChange)
  window.removeEventListener('pointermove', handlePointerMove)
  document.removeEventListener('pointerleave', handlePointerLeave)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <canvas ref="canvasRef" class="geo-backdrop-canvas" aria-hidden="true" />
</template>

<style scoped>
.geo-backdrop-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  display: block;
}
</style>
