<script setup lang="ts">
import { computed, ref } from 'vue'
import { NButton, NIcon } from 'naive-ui'
import { CloseOutline } from '@vicons/ionicons5'
import type { DistanceUnit, ProfileResultData, ProfileSamplePoint } from '@/types/mapTools'
import { formatDistance, formatElevation } from '@/utils/mapTools/formatters'

const props = withDefaults(
  defineProps<{
    data: ProfileResultData
    distanceUnit?: DistanceUnit
    bottomClass?: string
  }>(),
  {
    distanceUnit: 'auto',
    bottomClass: 'bottom-3',
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'hover', point: ProfileSamplePoint | null): void
}>()

const SVG_W = 680
const SVG_H = 152
const PAD_LEFT = 54
const PAD_RIGHT = 18
const PAD_TOP = 16
const PAD_BOTTOM = 26
const PLOT_W = SVG_W - PAD_LEFT - PAD_RIGHT
const PLOT_H = SVG_H - PAD_TOP - PAD_BOTTOM

const hoverIndex = ref<number | null>(null)

const elevationRange = computed(() => {
  const min = props.data.minElevation
  const max = props.data.maxElevation
  const span = Math.max(1, max - min)
  const pad = span * 0.1
  return {
    low: min - pad,
    high: max + pad,
    span: span + pad * 2,
  }
})

function mapX(distance: number): number {
  const total = Math.max(1e-6, props.data.totalDistance)
  return PAD_LEFT + (distance / total) * PLOT_W
}

function mapY(elevation: number): number {
  const { low, span } = elevationRange.value
  return PAD_TOP + PLOT_H - ((elevation - low) / span) * PLOT_H
}

const linePath = computed(() => {
  const pts = props.data.samples
  if (!pts.length) return ''
  return pts
    .map((p, idx) => `${idx === 0 ? 'M' : 'L'}${mapX(p.distance).toFixed(1)},${mapY(p.elevation).toFixed(1)}`)
    .join(' ')
})

const areaPath = computed(() => {
  const pts = props.data.samples
  if (!pts.length) return ''
  const baseY = (PAD_TOP + PLOT_H).toFixed(1)
  const startX = mapX(pts[0].distance).toFixed(1)
  const endX = mapX(pts[pts.length - 1].distance).toFixed(1)
  return `${linePath.value} L${endX},${baseY} L${startX},${baseY} Z`
})

const yTicks = computed(() => {
  const { low, high } = elevationRange.value
  return [0, 0.5, 1].map((t) => {
    const val = low + (high - low) * t
    return { val, y: mapY(val) }
  })
})

const hoverSample = computed(() => {
  if (hoverIndex.value === null) return null
  return props.data.samples[hoverIndex.value] ?? null
})

const hoverCoord = computed(() => {
  if (!hoverSample.value) return null
  return {
    x: mapX(hoverSample.value.distance),
    y: mapY(hoverSample.value.elevation),
  }
})

function onSvgMove(evt: MouseEvent) {
  const svg = evt.currentTarget as SVGSVGElement | null
  if (!svg || !props.data.samples.length) return
  const rect = svg.getBoundingClientRect()
  const relX = ((evt.clientX - rect.left) / rect.width) * SVG_W
  const clampedX = Math.max(PAD_LEFT, Math.min(PAD_LEFT + PLOT_W, relX))
  const ratio = (clampedX - PAD_LEFT) / PLOT_W
  const targetDist = ratio * props.data.totalDistance

  let bestIdx = 0
  let bestDiff = Number.POSITIVE_INFINITY
  props.data.samples.forEach((s, idx) => {
    const diff = Math.abs(s.distance - targetDist)
    if (diff < bestDiff) {
      bestDiff = diff
      bestIdx = idx
    }
  })
  hoverIndex.value = bestIdx
  emit('hover', props.data.samples[bestIdx] ?? null)
}

function onSvgLeave() {
  hoverIndex.value = null
  emit('hover', null)
}
</script>

<template>
  <div
    class="gis-profile-panel absolute left-1/2 z-30 w-[min(720px,calc(100%-24px))] -translate-x-1/2 overflow-hidden rounded-lg border shadow-2xl backdrop-blur"
    :class="bottomClass || 'bottom-3'"
    role="region"
    aria-label="地形高程剖面图"
  >
    <div class="gis-profile-head flex flex-wrap items-center justify-between gap-2 px-3 py-1.5">
      <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
        <span class="gis-profile-title font-semibold">{{ data.title }}</span>
        <span class="gis-profile-meta font-mono-code">总长 {{ formatDistance(data.totalDistance, distanceUnit) }}</span>
        <span class="gis-profile-meta font-mono-code">
          {{ formatElevation(data.minElevation) }} ~ {{ formatElevation(data.maxElevation) }}
        </span>
        <span class="gis-profile-meta font-mono-code">
          爬升 {{ formatElevation(data.elevationGain) }} · 下降 {{ formatElevation(data.elevationLoss) }}
        </span>
      </div>
      <NButton text size="tiny" class="shrink-0" title="关闭剖面图" @click="emit('close')">
        <template #icon><NIcon><CloseOutline /></NIcon></template>
      </NButton>
    </div>

    <div class="relative px-2 pb-2 pt-1">
      <svg
        :viewBox="`0 0 ${SVG_W} ${SVG_H}`"
        class="h-[146px] w-full cursor-crosshair select-none"
        preserveAspectRatio="none"
        @mousemove="onSvgMove"
        @mouseleave="onSvgLeave"
      >
        <defs>
          <linearGradient id="gis-profile-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#f59e0b" stop-opacity="0.45" />
            <stop offset="100%" stop-color="#f59e0b" stop-opacity="0.04" />
          </linearGradient>
        </defs>

        <!-- 水平网格与 Y 轴刻度 -->
        <g v-for="(tick, idx) in yTicks" :key="idx">
          <line
            :x1="PAD_LEFT"
            :x2="PAD_LEFT + PLOT_W"
            :y1="tick.y"
            :y2="tick.y"
            stroke="rgba(148,163,184,0.22)"
            stroke-dasharray="3 4"
          />
          <text
            :x="PAD_LEFT - 6"
            :y="tick.y + 3"
            text-anchor="end"
            class="gis-profile-axis-text"
          >{{ tick.val.toFixed(0) }}m</text>
        </g>

        <!-- X 轴起止刻度 -->
        <text :x="PAD_LEFT" :y="SVG_H - 7" text-anchor="start" class="gis-profile-axis-text">0</text>
        <text
          :x="PAD_LEFT + PLOT_W / 2"
          :y="SVG_H - 7"
          text-anchor="middle"
          class="gis-profile-axis-text"
        >{{ formatDistance(data.totalDistance / 2, distanceUnit) }}</text>
        <text
          :x="PAD_LEFT + PLOT_W"
          :y="SVG_H - 7"
          text-anchor="end"
          class="gis-profile-axis-text"
        >{{ formatDistance(data.totalDistance, distanceUnit) }}</text>

        <!-- 面积与折线 -->
        <path :d="areaPath" fill="url(#gis-profile-fill)" />
        <path :d="linePath" fill="none" stroke="#f59e0b" stroke-width="2.2" stroke-linejoin="round" />

        <!-- 悬浮联动十字线 -->
        <g v-if="hoverCoord">
          <line
            :x1="hoverCoord.x"
            :x2="hoverCoord.x"
            :y1="PAD_TOP"
            :y2="PAD_TOP + PLOT_H"
            stroke="#facc15"
            stroke-width="1.2"
            stroke-dasharray="3 3"
          />
          <circle :cx="hoverCoord.x" :cy="hoverCoord.y" r="4.5" fill="#facc15" stroke="#0f172a" stroke-width="1.5" />
        </g>
      </svg>

      <!-- 悬浮读数角标 -->
      <div
        v-if="hoverSample"
        class="gis-profile-tooltip pointer-events-none absolute right-3 top-2 rounded border px-2 py-1 font-mono-code text-[11px] shadow"
      >
        距起点 {{ formatDistance(hoverSample.distance, distanceUnit) }} · 海拔 {{ formatElevation(hoverSample.elevation) }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.gis-profile-panel {
  border-color: rgba(245, 158, 11, 0.35);
  background: rgba(9, 16, 30, 0.94);
  color: #cbd5e1;
}
html.light .gis-profile-panel {
  border-color: rgba(217, 119, 6, 0.35);
  background: rgba(255, 255, 255, 0.95);
  color: #334155;
}
.gis-profile-head {
  border-bottom: 1px solid rgba(148, 163, 184, 0.22);
}
.gis-profile-title {
  color: #fcd34d;
}
html.light .gis-profile-title {
  color: #b45309;
}
.gis-profile-meta {
  color: #94a3b8;
}
html.light .gis-profile-meta {
  color: #64748b;
}
.gis-profile-axis-text {
  fill: #94a3b8;
  font-size: 10px;
  font-family: "JetBrains Mono", monospace;
}
html.light .gis-profile-axis-text {
  fill: #64748b;
}
.gis-profile-tooltip {
  border-color: rgba(250, 204, 21, 0.4);
  background: rgba(11, 17, 32, 0.92);
  color: #fef08a;
}
html.light .gis-profile-tooltip {
  border-color: rgba(217, 119, 6, 0.4);
  background: rgba(255, 251, 235, 0.96);
  color: #92400e;
}
</style>
