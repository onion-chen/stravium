<script setup lang="ts">
import { computed } from 'vue'
import {
  STYLE_RENDER_MODE_OPTIONS,
  symbolMainColor,
  type ResolvedGisStyleConfig,
  type StyleGeometryKind,
} from '@/utils/gisStyle'

const props = withDefaults(
  defineProps<{
    config: ResolvedGisStyleConfig
    geometryType: StyleGeometryKind | null
    raster?: boolean
    rasterOpacity?: number
  }>(),
  { raster: false, rasterOpacity: 1 },
)

const style = computed(() => props.config)

const geometryLabel = computed(() => {
  if (props.raster) return '影像图层'
  if (props.geometryType === 'point') return '点符号'
  if (props.geometryType === 'line') return '线符号'
  if (props.geometryType === 'polygon') return '面符号'
  return '综合符号'
})

const renderModeLabel = computed(() => {
  if (props.raster) return '影像显示'
  return (
    STYLE_RENDER_MODE_OPTIONS.find((item) => item.value === props.config.renderMode)?.label ||
    '单一符号'
  )
})

const previewKind = computed<StyleGeometryKind | 'mixed'>(() => {
  if (props.geometryType) return props.geometryType
  return 'mixed'
})

interface LegendItem {
  key: string
  label: string
  color: string
}

const legendItems = computed<LegendItem[]>(() => {
  const style = props.config
  const geom = props.geometryType
  if (props.raster && style.raster.colorizer && style.raster.colorizer.stops.length > 0) {
    return style.raster.colorizer.stops.map((stop, index) => ({
      key: `cz-${index}-${stop.value}`,
      label: stop.label.trim() || String(stop.value),
      color: stop.color,
    }))
  }
  if (style.renderMode === 'categorized') {
    const items = style.categorized.items.map((item, index) => ({
      key: `cat-${index}-${String(item.value)}`,
      label: (item.label || String(item.value)).trim() || String(item.value),
      color: symbolMainColor(item.symbol, geom, style),
    }))
    if (style.categorized.showOther) {
      items.push({
        key: 'cat-other',
        label: style.categorized.otherLabel || '其他',
        color: symbolMainColor(style.categorized.otherSymbol, geom, style),
      })
    }
    return items
  }
  if (style.renderMode === 'graduated') {
    const items = style.graduated.breaks.map((item, index) => ({
      key: `grad-${index}`,
      label:
        (item.label || '').trim() ||
        (item.min !== null && item.max !== null
          ? `${item.min} ~ ${item.max}`
          : `第 ${index + 1} 级`),
      color: symbolMainColor(item.symbol, geom, style),
    }))
    if (style.graduated.showOther) {
      items.push({
        key: 'grad-other',
        label: style.graduated.otherLabel || '其他',
        color: symbolMainColor(style.graduated.otherSymbol, geom, style),
      })
    }
    return items
  }
  if (style.renderMode === 'rule_based') {
    const items = style.ruleBased.rules
      .filter((rule) => rule.enabled)
      .map((rule, index) => ({
        key: `rule-${index}`,
        label: rule.name.trim() || `规则 ${index + 1}`,
        color: symbolMainColor(rule.symbol, geom, style),
      }))
    if (style.ruleBased.showOther) {
      items.push({
        key: 'rule-other',
        label: style.ruleBased.otherLabel || '其他',
        color: symbolMainColor(style.ruleBased.otherSymbol, geom, style),
      })
    }
    return items
  }
  return []
})

const legendPreviewItems = computed(() => {
  const max = 5
  if (legendItems.value.length <= max) return legendItems.value
  return legendItems.value.slice(0, max)
})

const labelText = computed(() => {
  const template = props.config.label.template.trim()
  if (template) return template
  return props.config.label.field.trim() || '示例标注'
})

const rasterColorizerStops = computed(() => {
  const cz = props.config.raster.colorizer
  if (!cz || !Array.isArray(cz.stops) || cz.stops.length < 2) return null
  const min = cz.stops[0].value
  const max = cz.stops[cz.stops.length - 1].value
  const span = max - min || 1
  return {
    mode: cz.mode,
    stops: cz.stops.map((s) => ({
      offset: `${Math.min(100, Math.max(0, ((s.value - min) / span) * 100)).toFixed(1)}%`,
      color: s.color,
      opacity: s.opacity,
    })),
  }
})

const polygonPatternActive = computed(() => props.config.polygon.fillPattern !== 'solid')
const polygonPatternStroke = computed(
  () => props.config.polygon.patternColor.trim() || rgbaCache.value.polygonStroke,
)
const polygonFillRef = computed(() =>
  polygonPatternActive.value ? 'url(#style-preview-poly-pattern)' : rgbaCache.value.polygonFill,
)
const pointRotationTransform = computed(() => {
  const deg = props.config.point.rotation
  if (!deg || !Number.isFinite(deg)) return undefined
  const cx = previewKind.value === 'mixed' ? 58 : 140
  return `rotate(${deg} ${cx} 62)`
})
const labelRotationTransform = computed(() => {
  const deg = props.config.label.rotation
  if (!deg || !Number.isFinite(deg)) return undefined
  return `rotate(${deg} ${labelPosition.value.x} ${labelPosition.value.y})`
})

const labelVisible = computed(() => {
  if (props.raster || !props.config.label.enabled) return false
  if (props.config.renderMode !== 'single') return false
  return true
})

const labelPosition = computed(() => {
  const placement = props.config.label.placement
  const offsetX = props.config.label.offsetX * 0.35
  const offsetY = props.config.label.offsetY * 0.35
  if (placement === 'line') {
    return { x: 152 + offsetX, y: 42 + offsetY }
  }
  if (placement === 'interior') {
    return { x: 142 + offsetX, y: 72 + offsetY }
  }
  return { x: 140 + offsetX, y: 30 + offsetY }
})

const rgbaCache = computed(() => {
  const hexAlpha = (hex: string, alpha: number) => {
    const clean = /^#([0-9a-fA-F]{6})$/.test(hex) ? hex : '#3B82F6'
    const r = parseInt(clean.slice(1, 3), 16)
    const g = parseInt(clean.slice(3, 5), 16)
    const b = parseInt(clean.slice(5, 7), 16)
    const a = Math.min(1, Math.max(0, alpha))
    return `rgba(${r}, ${g}, ${b}, ${a})`
  }
  const { point, line, polygon, label } = props.config
  return {
    pointFill: hexAlpha(point.fillColor, point.fillOpacity),
    pointStroke: hexAlpha(point.strokeColor, point.strokeOpacity),
    lineStroke: hexAlpha(line.color, line.opacity),
    casingStroke: hexAlpha(line.casingColor, line.opacity),
    polygonFill: hexAlpha(polygon.fillColor, polygon.fillOpacity),
    polygonStroke: hexAlpha(polygon.strokeColor, polygon.strokeOpacity),
    labelFill: hexAlpha(label.color, label.opacity),
    labelStroke: hexAlpha(label.haloColor, label.opacity),
  }
})

function lineDashArray(dashStyle: string): string | undefined {
  switch (dashStyle) {
    case 'dash':
      return '10 6'
    case 'dot':
      return '2 5'
    case 'dash_dot':
      return '10 5 2 5'
    case 'long_dash':
      return '16 7'
    default:
      return undefined
  }
}

function shapePoints(
  shape: string,
  cx: number,
  cy: number,
  size: number,
): { tag: 'circle' | 'polygon'; points?: string; r?: number } {
  const r = size / 2
  if (shape === 'circle') return { tag: 'circle', r }
  const points: Array<[number, number]> = []
  if (shape === 'square') {
    points.push([cx - r, cy - r], [cx + r, cy - r], [cx + r, cy + r], [cx - r, cy + r])
  } else if (shape === 'diamond') {
    points.push([cx, cy - r], [cx + r, cy], [cx, cy + r], [cx - r, cy])
  } else if (shape === 'triangle') {
    points.push([cx, cy - r], [cx + r * 0.92, cy + r * 0.72], [cx - r * 0.92, cy + r * 0.72])
  } else if (shape === 'star') {
    for (let i = 0; i < 10; i += 1) {
      const radius = i % 2 === 0 ? r : r * 0.45
      const angle = (Math.PI / 5) * i - Math.PI / 2
      points.push([cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius])
    }
  } else if (shape === 'cross') {
    const arm = r
    const thick = r * 0.34
    points.push(
      [cx - thick, cy - arm],
      [cx + thick, cy - arm],
      [cx + thick, cy - thick],
      [cx + arm, cy - thick],
      [cx + arm, cy + thick],
      [cx + thick, cy + thick],
      [cx + thick, cy + arm],
      [cx - thick, cy + arm],
      [cx - thick, cy + thick],
      [cx - arm, cy + thick],
      [cx - arm, cy - thick],
      [cx - thick, cy - thick],
    )
  } else {
    return { tag: 'circle', r }
  }
  return { tag: 'polygon', points: points.map(([x, y]) => `${x},${y}`).join(' ') }
}

const pointMarker = computed(() =>
  shapePoints(props.config.point.shape, 140, 62, Math.min(72, Math.max(16, props.config.point.size * 3.4))),
)

const mixedPointMarker = computed(() =>
  shapePoints(props.config.point.shape, 58, 62, Math.min(44, Math.max(12, props.config.point.size * 2.4))),
)

function legendShape(idx: number) {
  const geometry = props.geometryType
  const baseX = legendPreviewItems.value.length === 1 ? 140 : 54 + idx * (172 / Math.max(1, legendPreviewItems.value.length - 1))
  if (geometry === 'line' || geometry === null) {
    return { kind: 'line' as const, x1: baseX - 18, x2: baseX + 18, y: 62 }
  }
  if (geometry === 'point') {
    return { kind: 'point' as const, cx: baseX, cy: 62 }
  }
  if (geometry === 'polygon') {
    return {
      kind: 'polygon' as const,
      points: `${baseX},36 ${baseX + 18},54 ${baseX + 12},84 ${baseX - 12},84 ${baseX - 18},54`,
    }
  }
  return { kind: 'line' as const, x1: baseX - 18, x2: baseX + 18, y: 62 }
}
</script>

<template>
  <div class="style-preview-card" data-style-preview-card>
    <div class="style-preview-head">
      <span class="style-preview-title">效果预览</span>
      <span class="style-preview-meta">{{ geometryLabel }} · {{ renderModeLabel }}</span>
    </div>

    <!-- 影像图层：展示透明度与伪彩色色带 -->
    <template v-if="raster">
      <svg
        class="style-preview-svg"
        viewBox="0 0 280 124"
        role="img"
        aria-label="影像样式预览"
      >
        <defs>
          <pattern id="style-preview-checker" width="16" height="16" patternUnits="userSpaceOnUse">
            <rect width="16" height="16" fill="#1e293b" />
            <rect width="8" height="8" fill="#334155" />
            <rect x="8" y="8" width="8" height="8" fill="#334155" />
          </pattern>
          <linearGradient id="style-preview-raster" x1="0" y1="0" x2="1" y2="1">
            <template v-if="rasterColorizerStops">
              <stop
                v-for="(st, i) in rasterColorizerStops.stops"
                :key="i"
                :offset="st.offset"
                :stop-color="st.color"
                :stop-opacity="st.opacity"
              />
            </template>
            <template v-else>
              <stop offset="0%" stop-color="#22d3ee" />
              <stop offset="45%" stop-color="#34d399" />
              <stop offset="100%" stop-color="#6366f1" />
            </template>
          </linearGradient>
        </defs>
        <rect x="22" y="12" width="236" height="90" rx="12" fill="url(#style-preview-checker)" />
        <rect
          x="22"
          y="12"
          width="236"
          height="90"
          rx="12"
          fill="url(#style-preview-raster)"
          :fill-opacity="rasterOpacity"
        />
        <text x="140" y="118" text-anchor="middle" class="style-preview-caption">
          不透明度 {{ Math.round(rasterOpacity * 100) }}%{{ rasterColorizerStops ? ' · 伪彩色' : '' }}
        </text>
      </svg>
      <div v-if="rasterColorizerStops && legendItems.length > 0" class="style-preview-legend">
        <div
          v-for="item in legendItems.slice(0, 12)"
          :key="item.key"
          class="style-preview-legend-item"
        >
          <span class="style-preview-swatch" :style="{ background: item.color }" />
          <span class="style-preview-legend-label">{{ item.label }}</span>
        </div>
      </div>
    </template>

    <template v-else>
      <!-- 分类 / 分级：色带与符号缩略预览 -->
      <template v-if="style.renderMode !== 'single'">
        <svg class="style-preview-svg" viewBox="0 0 280 124" role="img" aria-label="图例样式预览">
          <template v-if="legendPreviewItems.length > 0">
            <template v-for="(item, idx) in legendPreviewItems" :key="item.key">
              <template v-if="legendShape(idx).kind === 'line'">
                <line
                  :x1="legendShape(idx).x1"
                  :x2="legendShape(idx).x2"
                  y1="62"
                  y2="62"
                  :stroke="item.color"
                  stroke-width="6"
                  stroke-linecap="round"
                />
              </template>
              <template v-else-if="legendShape(idx).kind === 'point'">
                <circle
                  :cx="legendShape(idx).cx"
                  cy="62"
                  r="13"
                  :fill="item.color"
                  stroke="#ffffff"
                  stroke-width="2"
                />
              </template>
              <template v-else>
                <polygon
                  :points="legendShape(idx).points"
                  :fill="item.color"
                  fill-opacity="0.78"
                  :stroke="item.color"
                  stroke-width="2"
                />
              </template>
            </template>
          </template>
          <template v-else>
            <text x="140" y="68" text-anchor="middle" class="style-preview-caption">
              {{
                style.renderMode === 'categorized'
                  ? '点击「生成图例」查看分类结果'
                  : style.renderMode === 'rule_based'
                    ? '添加并启用规则后在此预览图例'
                    : '点击「生成区间」查看分级结果'
              }}
            </text>
          </template>
        </svg>
        <div v-if="legendItems.length > 0" class="style-preview-legend">
          <div
            v-for="item in legendItems.slice(0, 16)"
            :key="item.key"
            class="style-preview-legend-item"
          >
            <span class="style-preview-swatch" :style="{ background: item.color }" />
            <span class="style-preview-legend-label">{{ item.label }}</span>
          </div>
          <span v-if="legendItems.length > 16" class="style-preview-more">
            等 {{ legendItems.length }} 项
          </span>
        </div>
      </template>

      <!-- 单一符号 -->
      <svg v-else class="style-preview-svg" viewBox="0 0 280 124" role="img" aria-label="符号样式预览">
        <defs v-if="polygonPatternActive">
          <pattern
            id="style-preview-poly-pattern"
            :width="style.polygon.patternSpacing"
            :height="style.polygon.patternSpacing"
            patternUnits="userSpaceOnUse"
          >
            <rect width="100%" height="100%" :fill="rgbaCache.polygonFill" />
            <line
              v-if="style.polygon.fillPattern === 'hatch_45' || style.polygon.fillPattern === 'crosshatch'"
              x1="0"
              :y1="style.polygon.patternSpacing"
              :x2="style.polygon.patternSpacing"
              y2="0"
              :stroke="polygonPatternStroke"
              :stroke-width="style.polygon.patternStrokeWidth"
            />
            <line
              v-if="style.polygon.fillPattern === 'hatch_135' || style.polygon.fillPattern === 'crosshatch'"
              x1="0"
              y1="0"
              :x2="style.polygon.patternSpacing"
              :y2="style.polygon.patternSpacing"
              :stroke="polygonPatternStroke"
              :stroke-width="style.polygon.patternStrokeWidth"
            />
            <line
              v-if="style.polygon.fillPattern === 'horizontal'"
              x1="0"
              :y1="style.polygon.patternSpacing / 2"
              :x2="style.polygon.patternSpacing"
              :y2="style.polygon.patternSpacing / 2"
              :stroke="polygonPatternStroke"
              :stroke-width="style.polygon.patternStrokeWidth"
            />
            <line
              v-if="style.polygon.fillPattern === 'vertical'"
              :x1="style.polygon.patternSpacing / 2"
              y1="0"
              :x2="style.polygon.patternSpacing / 2"
              :y2="style.polygon.patternSpacing"
              :stroke="polygonPatternStroke"
              :stroke-width="style.polygon.patternStrokeWidth"
            />
            <circle
              v-if="style.polygon.fillPattern === 'dots'"
              :cx="style.polygon.patternSpacing / 2"
              :cy="style.polygon.patternSpacing / 2"
              :r="Math.max(0.8, style.polygon.patternStrokeWidth)"
              :fill="polygonPatternStroke"
            />
          </pattern>
        </defs>
        <!-- 点 -->
        <g
          v-if="previewKind === 'point' || previewKind === 'mixed'"
          :transform="pointRotationTransform"
        >
          <template v-if="previewKind === 'mixed'">
            <circle
              v-if="mixedPointMarker.tag === 'circle'"
              cx="58"
              cy="62"
              :r="mixedPointMarker.r"
              :fill="rgbaCache.pointFill"
              :stroke="rgbaCache.pointStroke"
              :stroke-width="style.point.strokeWidth"
            />
            <polygon
              v-else
              :points="mixedPointMarker.points"
              :fill="rgbaCache.pointFill"
              :stroke="rgbaCache.pointStroke"
              :stroke-width="style.point.strokeWidth"
            />
          </template>
          <template v-else>
            <template v-if="pointMarker.tag === 'circle'">
              <circle
                cx="140"
                cy="62"
                :r="pointMarker.r"
                :fill="rgbaCache.pointFill"
                :stroke="rgbaCache.pointStroke"
                :stroke-width="style.point.strokeWidth"
              />
            </template>
            <polygon
              v-else
              :points="pointMarker.points"
              :fill="rgbaCache.pointFill"
              :stroke="rgbaCache.pointStroke"
              :stroke-width="style.point.strokeWidth"
            />
          </template>
        </g>

        <!-- 线 -->
        <template v-if="previewKind === 'line' || previewKind === 'mixed'">
          <path
            v-if="style.line.casingEnabled && style.line.casingWidth > 0"
            :d="previewKind === 'mixed' ? 'M 88 78 C 104 40, 120 92, 140 60 S 156 46, 170 68' : 'M 26 86 C 70 22, 108 106, 150 54 S 222 38, 258 74'"
            fill="none"
            :stroke="rgbaCache.casingStroke"
            :stroke-width="style.line.width + style.line.casingWidth * 2"
            :stroke-linecap="style.line.lineCap"
            :stroke-linejoin="style.line.lineJoin"
          />
          <path
            :d="previewKind === 'mixed' ? 'M 88 78 C 104 40, 120 92, 140 60 S 156 46, 170 68' : 'M 26 86 C 70 22, 108 106, 150 54 S 222 38, 258 74'"
            fill="none"
            :stroke="rgbaCache.lineStroke"
            :stroke-width="style.line.width"
            :stroke-linecap="style.line.lineCap"
            :stroke-linejoin="style.line.lineJoin"
            :stroke-dasharray="lineDashArray(style.line.dashStyle)"
          />
        </template>

        <!-- 面 -->
        <template v-if="previewKind === 'polygon' || previewKind === 'mixed'">
          <polygon
            points="48,94 92,28 166,22 226,70 184,102 96,104"
            :fill="polygonFillRef"
            :stroke="rgbaCache.polygonStroke"
            :stroke-width="style.polygon.strokeWidth"
            :stroke-dasharray="lineDashArray(style.polygon.strokeDashStyle)"
            :transform="previewKind === 'mixed' ? 'translate(142 12) scale(0.46)' : undefined"
          />
        </template>

        <!-- 文字标注 -->
        <template v-if="labelVisible">
          <text
            :x="labelPosition.x"
            :y="labelPosition.y"
            text-anchor="middle"
            :font-size="Math.min(24, Math.max(8, style.label.size * 0.9))"
            font-weight="600"
            :fill="rgbaCache.labelFill"
            :stroke="style.label.haloRadius > 0 ? rgbaCache.labelStroke : undefined"
            :stroke-width="style.label.haloRadius > 0 ? style.label.haloRadius * 2 : undefined"
            :transform="labelRotationTransform"
            paint-order="stroke"
          >
            {{ labelText }}
          </text>
        </template>
      </svg>
    </template>
  </div>
</template>

<style scoped>
.style-preview-card {
  border: 1px solid var(--gis-border);
  border-radius: 10px;
  background: linear-gradient(160deg, var(--gis-card-elevated), transparent 70%);
  padding: 8px 10px;
}

.style-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.style-preview-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--gis-text);
}

.style-preview-meta {
  font-size: 11px;
  color: var(--gis-text-secondary);
}

.style-preview-svg {
  display: block;
  width: 100%;
  height: 84px;
  border-radius: 8px;
  background:
    radial-gradient(circle at 18% 22%, rgba(59, 130, 246, 0.12), transparent 45%),
    radial-gradient(circle at 82% 78%, rgba(16, 185, 129, 0.1), transparent 45%),
    rgba(15, 23, 42, 0.28);
}

.style-preview-caption {
  fill: #94a3b8;
  font-size: 11px;
}

.style-preview-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 6px;
  max-height: 56px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: var(--gis-border-strong) transparent;
}

.style-preview-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--gis-text-secondary);
}

.style-preview-swatch {
  width: 10px;
  height: 10px;
  border-radius: 3px;
  flex: none;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.2);
}

.style-preview-legend-label {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.style-preview-more {
  font-size: 11px;
  color: var(--gis-text-secondary);
}
</style>
