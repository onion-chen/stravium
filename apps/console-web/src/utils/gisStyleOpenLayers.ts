import CircleStyle from 'ol/style/Circle.js'
import Fill from 'ol/style/Fill.js'
import RegularShape from 'ol/style/RegularShape.js'
import Stroke from 'ol/style/Stroke.js'
import Style from 'ol/style/Style.js'
import Text from 'ol/style/Text.js'
import type {
  LineDashStyle,
  PointMarkerShape,
} from '@/types/domain'
import {
  DASH_PATTERNS,
  darkenHexColor,
  formatLabelTemplate,
  hexToRgba,
  matchCategorizedSymbol,
  matchRuleBasedSymbol,
  normalizeHexColor,
  type ResolvedGisStyleConfig,
  type StyleGeometryKind,
} from './gisStyle'

type OlStyleFunction = (feature: VectorStyleFeature, resolution: number) => Style | Style[]

interface VectorStyleFeature {
  get: (key: string) => unknown
  getGeometry: () =>
    | {
        getType: () => string
      }
    | null
    | undefined
  getProperties?: () => Record<string, unknown>
}

export interface OpenLayersStyleOptions {
  /** styleJson 缺失或无有效配置时使用的默认样式（如服务类型主题色）。 */
  fallback?: OlStyleFunction
  /** 当前地图缩放层级（用于标注 minZoom / maxZoom 过滤）。 */
  getZoom?: () => number | null
}

function geometryKindOf(feature: VectorStyleFeature): StyleGeometryKind | null {
  const type = feature.getGeometry()?.getType?.() ?? ''
  if (type === 'Point' || type === 'MultiPoint') return 'point'
  if (type === 'LineString' || type === 'MultiLineString' || type === 'LinearRing') return 'line'
  if (type === 'Polygon' || type === 'MultiPolygon' || type === 'Circle') return 'polygon'
  return null
}

function featureValue(feature: VectorStyleFeature, field: string): unknown {
  const key = field.trim()
  if (!key) return undefined
  const direct = feature.get(key)
  if (direct !== undefined && direct !== null) return direct
  try {
    const props = feature.getProperties?.()
    if (!props) return direct
    if (Object.prototype.hasOwnProperty.call(props, key)) return props[key]
    const lower = key.toLowerCase()
    for (const propKey of Object.keys(props)) {
      if (propKey.toLowerCase() === lower) return props[propKey]
    }
  } catch {
    // ignore
  }
  return direct
}

function lineDashOf(dash: LineDashStyle | undefined): number[] | undefined {
  if (!dash) return undefined
  const pattern = DASH_PATTERNS[dash]
  return pattern && pattern.length > 0 ? [...pattern] : undefined
}

function pointImageOf(
  shape: PointMarkerShape,
  size: number,
  fillColor: string,
  fillOpacity: number,
  strokeColor: string,
  strokeWidth: number,
  strokeOpacity: number,
  allowOverlap: boolean,
  rotationDeg = 0,
) {
  const radius = Math.max(1, size / 2)
  const rotation = Number.isFinite(rotationDeg) ? (rotationDeg * Math.PI) / 180 : 0
  const fill = new Fill({ color: hexToRgba(fillColor, fillOpacity) })
  const stroke =
    strokeWidth > 0
      ? new Stroke({ color: hexToRgba(strokeColor, strokeOpacity), width: strokeWidth })
      : undefined
  const declutterMode = allowOverlap ? 'none' : 'declutter'
  if (shape === 'circle') {
    return new CircleStyle({ radius, fill, stroke, declutterMode })
  }
  const base = { fill, stroke, radius, declutterMode, rotation }
  switch (shape) {
    case 'square':
      return new RegularShape({ ...base, points: 4, angle: Math.PI / 4 })
    case 'diamond':
      return new RegularShape({ ...base, points: 4, angle: 0 })
    case 'triangle':
      return new RegularShape({ ...base, points: 3, angle: 0 })
    case 'star':
      return new RegularShape({ ...base, points: 5, radius2: Math.max(1, radius * 0.45) })
    case 'cross':
      return new RegularShape({ ...base, points: 4, radius2: Math.max(1, radius * 0.35) })
    default:
      return new CircleStyle({ radius, fill, stroke, declutterMode })
  }
}

function textStyleOf(
  feature: VectorStyleFeature,
  style: ResolvedGisStyleConfig,
  getZoom?: () => number | null,
): Text | undefined {
  const label = style.label
  const template = label.template.trim()
  if (!label.enabled || (!label.field.trim() && !template)) return undefined
  const zoom = getZoom?.()
  if (zoom !== undefined && zoom !== null && Number.isFinite(zoom)) {
    if (label.minZoom !== null && zoom < label.minZoom) return undefined
    if (label.maxZoom !== null && zoom > label.maxZoom) return undefined
  }
  const rawText = template
    ? formatLabelTemplate(template, (field) => featureValue(feature, field))
    : (() => {
        const value = featureValue(feature, label.field)
        return value === undefined || value === null ? '' : String(value)
      })()
  const text = rawText.trim()
  if (!text) return undefined
  const rotation = Number.isFinite(label.rotation) ? (label.rotation * Math.PI) / 180 : 0
  return new Text({
    text,
    font: `600 ${Math.round(label.size)}px "Microsoft YaHei", system-ui, -apple-system, sans-serif`,
    fill: new Fill({ color: hexToRgba(label.color, label.opacity) }),
    stroke:
      label.haloRadius > 0
        ? new Stroke({
            color: hexToRgba(label.haloColor, label.opacity),
            width: label.haloRadius * 2,
          })
        : undefined,
    offsetX: label.offsetX,
    offsetY: label.offsetY,
    rotation,
    placement: label.placement === 'line' ? 'line' : 'point',
    overflow: true,
    declutterMode: label.allowOverlap ? 'none' : 'declutter',
  })
}

function overrideForFeature(
  feature: VectorStyleFeature,
  style: ResolvedGisStyleConfig,
  getZoom?: () => number | null,
) {
  if (style.renderMode === 'rule_based') {
    const zoom = getZoom?.()
    return matchRuleBasedSymbol(
      (field) => featureValue(feature, field),
      zoom,
      style.ruleBased,
    )
  }
  if (style.renderMode === 'categorized' && style.categorized.field.trim()) {
    const value = featureValue(feature, style.categorized.field)
    const hit = matchCategorizedSymbol(value, style.categorized.items)
    if (hit) return hit
    if (style.categorized.showOther) return style.categorized.otherSymbol
    return undefined
  }
  if (style.renderMode === 'graduated' && style.graduated.field.trim()) {
    const value = featureValue(feature, style.graduated.field)
    const num = typeof value === 'number' ? value : Number(value)
    if (Number.isFinite(num)) {
      for (let i = 0; i < style.graduated.breaks.length; i += 1) {
        const br = style.graduated.breaks[i]
        if (!br) continue
        const minOk = br.min === null || num >= br.min
        const maxOk = br.max === null || num <= br.max
        if (minOk && maxOk) {
          if (br.symbol && Object.keys(br.symbol).length > 0) return br.symbol
          break
        }
      }
    }
    if (style.graduated.showOther) return style.graduated.otherSymbol
  }
  return undefined
}

/** 将样式配置转换为 OpenLayers 样式函数；style 为空时回退到 fallback。 */
export function buildOpenLayersStyleFunction(
  style: ResolvedGisStyleConfig | null,
  options: OpenLayersStyleOptions = {},
): OlStyleFunction {
  const fallback = options.fallback
  if (!style) {
    return (feature, resolution) => (fallback ? fallback(feature, resolution) : [])
  }
  return (feature, _resolution) => {
    const kind = geometryKindOf(feature)
    const override = overrideForFeature(feature, style, options.getZoom)
    const text = textStyleOf(feature, style, options.getZoom)

    if (kind === 'point') {
      const base = style.point
      const shape = override?.pointShape ?? base.shape
      const size = override?.pointSize ?? base.size
      const fillColor = normalizeHexColor(override?.fillColor, base.fillColor)
      const fillOpacity = override?.fillOpacity ?? base.fillOpacity
      const strokeColor = normalizeHexColor(override?.strokeColor, base.strokeColor)
      const strokeWidth = override?.strokeWidth ?? base.strokeWidth
      const strokeOpacity = override?.strokeOpacity ?? base.strokeOpacity
      const rotationFromField = base.rotationField.trim()
        ? Number(featureValue(feature, base.rotationField))
        : NaN
      const rotationDeg =
        override?.rotation ??
        (Number.isFinite(rotationFromField) ? rotationFromField : base.rotation)
      const image = pointImageOf(
        shape,
        size,
        fillColor,
        fillOpacity,
        strokeColor,
        strokeWidth,
        strokeOpacity,
        base.allowOverlap,
        rotationDeg,
      )
      return new Style({ image, text })
    }

    if (kind === 'line') {
      const base = style.line
      const color = normalizeHexColor(
        override?.strokeColor ?? override?.fillColor,
        base.color,
      )
      const width = override?.strokeWidth ?? base.width
      const opacity = override?.strokeOpacity ?? base.opacity
      const dash = override?.dashStyle ?? base.dashStyle
      const mainStroke = new Stroke({
        color: hexToRgba(color, opacity),
        width,
        lineDash: lineDashOf(dash),
        lineCap: base.lineCap,
        lineJoin: base.lineJoin,
      })
      const styles: Style[] = []
      if (base.casingEnabled && base.casingWidth > 0) {
        styles.push(
          new Style({
            stroke: new Stroke({
              color: hexToRgba(base.casingColor, opacity),
              width: width + base.casingWidth * 2,
              lineCap: base.lineCap,
              lineJoin: base.lineJoin,
            }),
          }),
        )
      }
      styles.push(new Style({ stroke: mainStroke, text }))
      return styles
    }

    if (kind === 'polygon') {
      const base = style.polygon
      const fillColor = normalizeHexColor(override?.fillColor, base.fillColor)
      const fillOpacity = override?.fillOpacity ?? base.fillOpacity
      const strokeColor = normalizeHexColor(
        override?.strokeColor,
        override?.fillColor ? darkenHexColor(fillColor, 0.75) : base.strokeColor,
      )
      const strokeWidth = override?.strokeWidth ?? base.strokeWidth
      const strokeOpacity = override?.strokeOpacity ?? base.strokeOpacity
      const dash = override?.dashStyle ?? base.strokeDashStyle
      return new Style({
        fill: new Fill({ color: hexToRgba(fillColor, fillOpacity) }),
        stroke:
          strokeWidth > 0
            ? new Stroke({
                color: hexToRgba(strokeColor, strokeOpacity),
                width: strokeWidth,
                lineDash: lineDashOf(dash),
              })
            : undefined,
        text,
      })
    }

    return fallback ? fallback(feature, _resolution) : []
  }
}
