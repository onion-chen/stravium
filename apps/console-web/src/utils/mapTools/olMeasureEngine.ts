import type OlMap from 'ol/Map.js'
import type { MapBrowserEvent } from 'ol/MapBrowserEvent.js'
import type { EventsKey } from 'ol/events.js'
import { unByKey } from 'ol/Observable.js'
import Feature from 'ol/Feature.js'
import LineString from 'ol/geom/LineString.js'
import Point from 'ol/geom/Point.js'
import Polygon from 'ol/geom/Polygon.js'
import { createEmpty, extend, isEmpty } from 'ol/extent.js'
import Draw from 'ol/interaction/Draw.js'
import VectorLayer from 'ol/layer/Vector.js'
import { toLonLat } from 'ol/proj.js'
import VectorSource from 'ol/source/Vector.js'
import { getArea, getLength } from 'ol/sphere.js'
import { Circle as CircleStyle, Fill, Stroke, Style, Text } from 'ol/style.js'
import type { AreaUnit, DistanceUnit, MapToolId, MapToolResultItem } from '@/types/mapTools'
import {
  createToolResultId,
  formatArea,
  formatDistance,
  formatLonLat,
} from '@/utils/mapTools/formatters'

export type OlMeasureToolId = 'distance' | 'area' | 'coord'

export interface OlMeasureEngineCallbacks {
  onResultAdd: (item: MapToolResultItem) => void
  onResultUpdate: (id: string, patch: Partial<MapToolResultItem>) => void
  onHintChange: (hint: string) => void
  onToolChange: (tool: MapToolId | null) => void
}

interface StoredMeasurement {
  kind: OlMeasureToolId
  features: Feature[]
  labelFeature?: Feature
  lengthMeters?: number
  areaSqMeters?: number
  perimeterMeters?: number
  segmentCount?: number
  lng?: number
  lat?: number
  mercatorX?: number
  mercatorY?: number
  visible: boolean
}

const ACCENT_LINE = '#22d3ee'
const ACCENT_AREA = '#06b6d4'
const ACCENT_POINT = '#f59e0b'

/** 创建带深色背景描边的地图标注样式 */
function createLabelStyle(text: string, color = '#ecfeff'): Style {
  return new Style({
    text: new Text({
      text,
      font: '600 12px "JetBrains Mono", "Microsoft YaHei", sans-serif',
      fill: new Fill({ color }),
      stroke: new Stroke({ color: 'rgba(2, 6, 23, 0.92)', width: 3 }),
      backgroundFill: new Fill({ color: 'rgba(11, 17, 32, 0.86)' }),
      backgroundStroke: new Stroke({ color: 'rgba(34, 211, 238, 0.5)', width: 1 }),
      padding: [3, 6, 3, 6],
      offsetY: -16,
      textAlign: 'center',
      overflow: true,
    }),
  })
}

/** 创建绘制中的临时草图样式 */
function createSketchStyle(): Style {
  return new Style({
    fill: new Fill({ color: 'rgba(34, 211, 238, 0.16)' }),
    stroke: new Stroke({
      color: '#22d3ee',
      lineDash: [8, 6],
      width: 2.2,
    }),
    image: new CircleStyle({
      radius: 4.5,
      fill: new Fill({ color: '#0f172a' }),
      stroke: new Stroke({ color: '#22d3ee', width: 2 }),
    }),
  })
}

/** OpenLayers 二维量测引擎（独立于业务图层，支持测距、测面、坐标拾取） */
export class OlMeasureEngine {
  private readonly map: OlMap
  private readonly callbacks: OlMeasureEngineCallbacks
  private readonly source: VectorSource
  private readonly layer: VectorLayer
  private readonly items = new Map<string, StoredMeasurement>()

  private activeTool: OlMeasureToolId | null = null
  private draw: Draw | null = null
  private sketchListener: EventsKey | null = null
  private clickListener: EventsKey | null = null
  private distanceUnit: DistanceUnit = 'auto'
  private areaUnit: AreaUnit = 'auto'
  private counter = { distance: 0, area: 0, coord: 0 }

  private readonly handleKeyDown = (evt: KeyboardEvent) => {
    if (evt.key === 'Escape' && this.activeTool) {
      evt.preventDefault()
      this.deactivate()
    }
  }

  private readonly handleContextMenu = (evt: MouseEvent) => {
    if (!this.activeTool) return
    evt.preventDefault()
    if (this.draw) {
      this.draw.finishDrawing()
    } else {
      this.deactivate()
    }
  }

  constructor(map: OlMap, callbacks: OlMeasureEngineCallbacks) {
    this.map = map
    this.callbacks = callbacks
    this.source = new VectorSource({ wrapX: false })
    this.layer = new VectorLayer({
      source: this.source,
      zIndex: 999,
      properties: { isMapToolLayer: true },
    })
    this.map.addLayer(this.layer)
    window.addEventListener('keydown', this.handleKeyDown)
    this.map.getTargetElement()?.addEventListener('contextmenu', this.handleContextMenu)
  }

  setUnits(distanceUnit: DistanceUnit, areaUnit: AreaUnit) {
    this.distanceUnit = distanceUnit
    this.areaUnit = areaUnit
    for (const [id, entry] of this.items.entries()) {
      if (entry.kind === 'distance' && entry.lengthMeters !== undefined && entry.labelFeature) {
        const text = formatDistance(entry.lengthMeters, this.distanceUnit)
        entry.labelFeature.setStyle(createLabelStyle(text))
        this.callbacks.onResultUpdate(id, {
          summary: text,
          details: [
            { label: '总长度', value: text },
            { label: '折线段数', value: `${entry.segmentCount ?? 1} 段` },
          ],
          copyText: `总长度：${text}`,
        })
      } else if (
        entry.kind === 'area' &&
        entry.areaSqMeters !== undefined &&
        entry.perimeterMeters !== undefined &&
        entry.labelFeature
      ) {
        const areaText = formatArea(entry.areaSqMeters, this.areaUnit)
        const periText = formatDistance(entry.perimeterMeters, this.distanceUnit)
        entry.labelFeature.setStyle(createLabelStyle(areaText, '#a5f3fc'))
        this.callbacks.onResultUpdate(id, {
          summary: areaText,
          details: [
            { label: '面积', value: areaText },
            { label: '周长', value: periText },
          ],
          copyText: `面积：${areaText}，周长：${periText}`,
        })
      }
    }
  }

  activate(tool: OlMeasureToolId) {
    this.clearInteraction()
    this.activeTool = tool
    this.callbacks.onToolChange(tool)
    const target = this.map.getTargetElement()
    if (target) target.style.cursor = 'crosshair'

    if (tool === 'coord') {
      this.callbacks.onHintChange('点击地图拾取经纬度与投影坐标，按 Esc 退出')
      this.clickListener = this.map.on('singleclick', (evt: MapBrowserEvent) => {
        if (this.activeTool !== 'coord') return
        this.recordCoordPoint(evt.coordinate)
      })
      return
    }

    const type = tool === 'distance' ? 'LineString' : 'Polygon'
    this.callbacks.onHintChange(
      tool === 'distance'
        ? '左键依次添加测量点，双击或右键结束，按 Esc 退出'
        : '左键绘制多边形顶点，双击或右键结束，按 Esc 退出',
    )

    const draw = new Draw({
      source: this.source,
      type,
      style: createSketchStyle(),
    })

    draw.on('drawstart', (evt) => {
      const geom = evt.feature.getGeometry()
      if (!geom) return
      this.sketchListener = geom.on('change', () => {
        if (geom instanceof LineString && geom.getCoordinates().length >= 2) {
          const len = getLength(geom, { projection: 'EPSG:3857' })
          this.callbacks.onHintChange(
            `当前长度：${formatDistance(len, this.distanceUnit)}（双击或右键结束）`,
          )
        } else if (geom instanceof Polygon) {
          const area = getArea(geom, { projection: 'EPSG:3857' })
          if (area > 0) {
            this.callbacks.onHintChange(
              `当前面积：${formatArea(area, this.areaUnit)}（双击或右键结束）`,
            )
          }
        }
      })
    })

    draw.on('drawabort', () => {
      if (this.sketchListener) {
        unByKey(this.sketchListener)
        this.sketchListener = null
      }
    })

    draw.on('drawend', (evt) => {
      if (this.sketchListener) {
        unByKey(this.sketchListener)
        this.sketchListener = null
      }
      const feature = evt.feature
      const geom = feature.getGeometry()
      if (tool === 'distance' && geom instanceof LineString) {
        this.finalizeDistance(feature, geom)
      } else if (tool === 'area' && geom instanceof Polygon) {
        this.finalizeArea(feature, geom)
      }
    })

    this.map.addInteraction(draw)
    this.draw = draw
  }

  deactivate() {
    this.clearInteraction()
    if (this.activeTool !== null) {
      this.activeTool = null
      this.callbacks.onToolChange(null)
    }
    this.callbacks.onHintChange('')
  }

  private clearInteraction() {
    if (this.sketchListener) {
      unByKey(this.sketchListener)
      this.sketchListener = null
    }
    if (this.clickListener) {
      unByKey(this.clickListener)
      this.clickListener = null
    }
    if (this.draw) {
      this.map.removeInteraction(this.draw)
      this.draw = null
    }
    const target = this.map.getTargetElement()
    if (target) target.style.cursor = ''
  }

  private finalizeDistance(feature: Feature, geom: LineString) {
    const coords = geom.getCoordinates()
    if (coords.length < 2) {
      this.source.removeFeature(feature)
      return
    }
    this.counter.distance += 1
    const id = createToolResultId('ol-dist')
    const lengthMeters = getLength(geom, { projection: 'EPSG:3857' })
    const segmentCount = Math.max(1, coords.length - 1)
    const summary = formatDistance(lengthMeters, this.distanceUnit)

    feature.setStyle(
      new Style({
        stroke: new Stroke({ color: ACCENT_LINE, width: 2.8 }),
      }),
    )

    const nodeFeatures: Feature[] = []
    for (const c of coords) {
      const node = new Feature({ geometry: new Point(c) })
      node.setStyle(
        new Style({
          image: new CircleStyle({
            radius: 4,
            fill: new Fill({ color: '#0b1120' }),
            stroke: new Stroke({ color: ACCENT_LINE, width: 2 }),
          }),
        }),
      )
      this.source.addFeature(node)
      nodeFeatures.push(node)
    }

    const labelFeature = new Feature({ geometry: new Point(coords[coords.length - 1]) })
    labelFeature.setStyle(createLabelStyle(summary))
    this.source.addFeature(labelFeature)

    const allFeatures = [feature, ...nodeFeatures, labelFeature]
    this.items.set(id, {
      kind: 'distance',
      features: allFeatures,
      labelFeature,
      lengthMeters,
      segmentCount,
      visible: true,
    })

    this.callbacks.onResultAdd({
      id,
      tool: 'distance',
      title: `测距 #${this.counter.distance}`,
      summary,
      details: [
        { label: '总长度', value: summary },
        { label: '折线段数', value: `${segmentCount} 段` },
      ],
      copyText: `测距 #${this.counter.distance}：${summary}（${segmentCount} 段）`,
      visible: true,
      createdAt: Date.now(),
    })
    this.callbacks.onHintChange('已记录本次测距，可继续绘制或按 Esc 退出')
  }

  private finalizeArea(feature: Feature, geom: Polygon) {
    const ring = geom.getCoordinates()[0] || []
    if (ring.length < 4) {
      this.source.removeFeature(feature)
      return
    }
    this.counter.area += 1
    const id = createToolResultId('ol-area')
    const areaSqMeters = getArea(geom, { projection: 'EPSG:3857' })
    const perimeterMeters = getLength(new LineString(ring), { projection: 'EPSG:3857' })
    const areaText = formatArea(areaSqMeters, this.areaUnit)
    const periText = formatDistance(perimeterMeters, this.distanceUnit)

    feature.setStyle(
      new Style({
        fill: new Fill({ color: 'rgba(6, 182, 212, 0.22)' }),
        stroke: new Stroke({ color: ACCENT_AREA, width: 2.5 }),
      }),
    )

    const interior = geom.getInteriorPoint()
    const labelFeature = new Feature({ geometry: interior })
    labelFeature.setStyle(createLabelStyle(areaText, '#a5f3fc'))
    this.source.addFeature(labelFeature)

    this.items.set(id, {
      kind: 'area',
      features: [feature, labelFeature],
      labelFeature,
      areaSqMeters,
      perimeterMeters,
      visible: true,
    })

    this.callbacks.onResultAdd({
      id,
      tool: 'area',
      title: `测面 #${this.counter.area}`,
      summary: areaText,
      details: [
        { label: '面积', value: areaText },
        { label: '周长', value: periText },
      ],
      copyText: `测面 #${this.counter.area}：面积 ${areaText}，周长 ${periText}`,
      visible: true,
      createdAt: Date.now(),
    })
    this.callbacks.onHintChange('已记录本次测面，可继续绘制或按 Esc 退出')
  }

  private recordCoordPoint(coord3857: number[]) {
    this.counter.coord += 1
    const id = createToolResultId('ol-coord')
    const [lng, lat] = toLonLat(coord3857)
    const llText = formatLonLat(lng, lat)
    const mercText = `${coord3857[0].toFixed(1)}, ${coord3857[1].toFixed(1)}`

    const pointFeature = new Feature({ geometry: new Point(coord3857) })
    pointFeature.setStyle([
      new Style({
        image: new CircleStyle({
          radius: 5.5,
          fill: new Fill({ color: ACCENT_POINT }),
          stroke: new Stroke({ color: '#0f172a', width: 2 }),
        }),
      }),
      createLabelStyle(`${lng.toFixed(5)}°, ${lat.toFixed(5)}°`, '#fde68a'),
    ])
    this.source.addFeature(pointFeature)

    this.items.set(id, {
      kind: 'coord',
      features: [pointFeature],
      lng,
      lat,
      mercatorX: coord3857[0],
      mercatorY: coord3857[1],
      visible: true,
    })

    this.callbacks.onResultAdd({
      id,
      tool: 'coord',
      title: `坐标点 #${this.counter.coord}`,
      summary: `${lng.toFixed(5)}°, ${lat.toFixed(5)}°`,
      details: [
        { label: 'WGS84 经纬度', value: llText },
        { label: '投影坐标 (3857)', value: mercText },
      ],
      copyText: `${lng.toFixed(6)}, ${lat.toFixed(6)}`,
      visible: true,
      createdAt: Date.now(),
    })
  }

  toggleResultVisible(id: string, visible: boolean) {
    const entry = this.items.get(id)
    if (!entry) return
    entry.visible = visible
    for (const f of entry.features) {
      if (visible) {
        if (!this.source.hasFeature(f)) this.source.addFeature(f)
      } else if (this.source.hasFeature(f)) {
        this.source.removeFeature(f)
      }
    }
  }

  removeResult(id: string) {
    const entry = this.items.get(id)
    if (!entry) return
    for (const f of entry.features) {
      if (this.source.hasFeature(f)) this.source.removeFeature(f)
    }
    this.items.delete(id)
  }

  focusResult(id: string) {
    const entry = this.items.get(id)
    if (!entry || !entry.features.length) return
    const extent = createEmpty()
    for (const f of entry.features) {
      const geom = f.getGeometry()
      if (geom) extend(extent, geom.getExtent())
    }
    if (!isEmpty(extent)) {
      this.map.getView().fit(extent, {
        padding: [64, 64, 64, 64],
        maxZoom: 18,
        duration: 400,
      })
    }
  }

  clearAll() {
    this.source.clear()
    this.items.clear()
    this.counter = { distance: 0, area: 0, coord: 0 }
  }

  destroy() {
    this.clearInteraction()
    window.removeEventListener('keydown', this.handleKeyDown)
    this.map.getTargetElement()?.removeEventListener('contextmenu', this.handleContextMenu)
    this.source.clear()
    this.items.clear()
    try {
      this.map.removeLayer(this.layer)
    } catch {
      // ignore
    }
  }
}
