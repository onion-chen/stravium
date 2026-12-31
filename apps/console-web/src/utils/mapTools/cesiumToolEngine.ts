import type { CesiumModule } from '@/utils/cesiumLoader'
import type {
  AreaUnit,
  DistanceMode,
  DistanceUnit,
  FloodReadyData,
  LosOptions,
  MapToolId,
  MapToolResultItem,
  ProfileResultData,
  ProfileSamplePoint,
} from '@/types/mapTools'
import {
  computeSphericalPolygonArea,
  createToolResultId,
  formatAngle,
  formatArea,
  formatDistance,
  formatElevation,
  formatLonLat,
  haversineDistance,
  isPointInPolygon,
} from '@/utils/mapTools/formatters'

export interface CesiumToolEngineCallbacks {
  onResultAdd: (item: MapToolResultItem) => void
  onResultUpdate: (id: string, patch: Partial<MapToolResultItem>) => void
  onProfileReady: (data: ProfileResultData) => void
  onFloodReady: (data: FloodReadyData) => void
  onHintChange: (hint: string) => void
  onToolChange: (tool: MapToolId | null) => void
}

interface StoredResult {
  tool: MapToolId
  entities: import('cesium').Entity[]
  visible: boolean
}

interface FloodState {
  id: string
  ring: Array<[number, number]>
  sampleElevations: number[]
  totalArea: number
  minHeight: number
  maxHeight: number
  currentHeight: number
  labelEntity?: import('cesium').Entity
}

/** 构造带背景框的 Cesium 标签配置 */
function labelStyle(
  Cesium: CesiumModule,
  text: string,
  fillHex = '#ecfeff',
  offsetY = -18,
) {
  return {
    text,
    font: '600 12px "JetBrains Mono", "Microsoft YaHei", sans-serif',
    fillColor: Cesium.Color.fromCssColorString(fillHex),
    outlineColor: Cesium.Color.fromCssColorString('#020617'),
    outlineWidth: 3,
    style: Cesium.LabelStyle.FILL_AND_OUTLINE,
    showBackground: true,
    backgroundColor: Cesium.Color.fromCssColorString('rgba(11, 17, 32, 0.86)'),
    backgroundPadding: new Cesium.Cartesian2(6, 4),
    pixelOffset: new Cesium.Cartesian2(0, offsetY),
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
    verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
  }
}

/** 构造 Cesium 节点圆点样式 */
function pointStyle(Cesium: CesiumModule, colorHex: string, pixelSize = 8) {
  return {
    pixelSize,
    color: Cesium.Color.fromCssColorString(colorHex),
    outlineColor: Cesium.Color.fromCssColorString('#020617'),
    outlineWidth: 2,
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
  }
}

/**
 * Cesium 三维量测与空间分析引擎：
 * 独立于业务图层，支持直线/贴地测距、测面、三角测量、坐标拾取、
 * 通视分析（LOS）、地形/模型剖面、日照阴影与淹没模拟。
 */
export class CesiumToolEngine {
  private readonly Cesium: CesiumModule
  private readonly viewer: import('cesium').Viewer
  private readonly callbacks: CesiumToolEngineCallbacks
  private readonly dataSource: import('cesium').CustomDataSource
  private readonly handler: import('cesium').ScreenSpaceEventHandler
  private readonly results = new Map<string, StoredResult>()

  private activeTool: MapToolId | null = null
  private draftPositions: import('cesium').Cartesian3[] = []
  private hoverPosition: import('cesium').Cartesian3 | null = null
  private draftEntities: import('cesium').Entity[] = []
  private hoverMarker: import('cesium').Entity | null = null

  private distanceUnit: DistanceUnit = 'auto'
  private areaUnit: AreaUnit = 'auto'
  private distanceMode: DistanceMode = 'ground'
  private losOptions: LosOptions = { observerHeight: 1.8, sampleCount: 80 }

  private savedShadows: boolean | null = null
  private savedTerrainShadows: import('cesium').ShadowMode | null = null
  private savedClockTime: import('cesium').JulianDate | null = null
  private activeFlood: FloodState | null = null
  private counter: Record<MapToolId, number> = {
    distance: 0,
    area: 0,
    triangle: 0,
    coord: 0,
    los: 0,
    profile: 0,
    shadow: 0,
    flood: 0,
  }

  private readonly handleKeyDown = (evt: KeyboardEvent) => {
    if (evt.key === 'Escape' && this.activeTool) {
      evt.preventDefault()
      this.deactivate()
    }
  }

  constructor(
    Cesium: CesiumModule,
    viewer: import('cesium').Viewer,
    callbacks: CesiumToolEngineCallbacks,
  ) {
    this.Cesium = Cesium
    this.viewer = viewer
    this.callbacks = callbacks
    this.dataSource = new Cesium.CustomDataSource('gis-map-analysis-tools')
    void viewer.dataSources.add(this.dataSource)
    this.handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas)
    this.bindEvents()
    window.addEventListener('keydown', this.handleKeyDown)
  }

  setUnits(distanceUnit: DistanceUnit, areaUnit: AreaUnit) {
    this.distanceUnit = distanceUnit
    this.areaUnit = areaUnit
  }

  setDistanceMode(mode: DistanceMode) {
    this.distanceMode = mode
  }

  setLosOptions(opts: LosOptions) {
    this.losOptions = {
      observerHeight: Math.max(0, Number(opts.observerHeight) || 0),
      sampleCount: Math.max(20, Math.min(200, Math.round(Number(opts.sampleCount) || 80))),
    }
  }

  activate(tool: MapToolId) {
    this.clearDraft()
    // 切换离开阴影工具时恢复原阴影配置
    if (this.activeTool === 'shadow' && tool !== 'shadow') {
      this.restoreShadowState()
    }
    this.activeTool = tool
    this.callbacks.onToolChange(tool)

    if (tool === 'shadow') {
      this.enterShadowState()
      this.viewer.scene.canvas.style.cursor = ''
      this.callbacks.onHintChange('已开启实时日照阴影，拖动下方滑块查看不同时段采光遮挡')
      return
    }

    this.viewer.scene.canvas.style.cursor = 'crosshair'
    this.callbacks.onHintChange(this.getToolHint(tool))
  }

  deactivate() {
    this.clearDraft()
    if (this.activeTool === 'shadow') {
      this.restoreShadowState()
    }
    if (this.activeTool !== null) {
      this.activeTool = null
      this.callbacks.onToolChange(null)
    }
    if (!this.viewer.isDestroyed()) {
      this.viewer.scene.canvas.style.cursor = ''
      this.viewer.scene.requestRender()
    }
    this.callbacks.onHintChange('')
  }

  /** 应用日照阴影时间 */
  applyShadowTime(dateStr: string, minutesOfDay: number) {
    if (this.viewer.isDestroyed()) return
    if (this.savedShadows === null) this.enterShadowState()
    const [year, month, day] = dateStr.split('-').map((n) => Number(n))
    if (!year || !month || !day) return
    const hours = Math.floor(minutesOfDay / 60)
    const mins = Math.floor(minutesOfDay % 60)
    // 以东八区当地时间换算为 UTC 时间，确保国内工程场景太阳方位直观准确
    const localDate = new Date(year, month - 1, day, hours, mins, 0)
    this.viewer.clock.currentTime = this.Cesium.JulianDate.fromDate(localDate)
    this.viewer.scene.requestRender()
  }

  /** 更新淹没水位并重新估算淹没面积 */
  updateFloodHeight(height: number) {
    if (!this.activeFlood || this.viewer.isDestroyed()) return
    this.activeFlood.currentHeight = height
    const total = this.activeFlood.sampleElevations.length
    let floodedCount = 0
    for (const elev of this.activeFlood.sampleElevations) {
      if (elev <= height) floodedCount += 1
    }
    const ratio = total > 0 ? floodedCount / total : 0
    const floodedArea = this.activeFlood.totalArea * ratio
    const heightText = formatElevation(height)
    const areaText = formatArea(floodedArea, this.areaUnit)
    if (this.activeFlood.labelEntity?.label) {
      this.activeFlood.labelEntity.label.text = new this.Cesium.ConstantProperty(
        `水位 ${heightText}\n淹没 ${areaText}`,
      )
    }
    this.callbacks.onResultUpdate(this.activeFlood.id, {
      summary: `${heightText} · ${(ratio * 100).toFixed(0)}%`,
      details: [
        { label: '当前水位', value: heightText },
        { label: '估算淹没面积', value: areaText },
        { label: '区域总面积', value: formatArea(this.activeFlood.totalArea, this.areaUnit) },
        { label: '淹没占比', value: `${(ratio * 100).toFixed(1)}%` },
      ],
      copyText: `淹没模拟：水位 ${heightText}，估算淹没面积 ${areaText}（占比 ${(ratio * 100).toFixed(1)}%）`,
    })
    this.viewer.scene.requestRender()
  }

  /** 更新剖面图悬浮联动的三维高亮光点 */
  setProfileHoverPoint(point: ProfileSamplePoint | null) {
    if (this.viewer.isDestroyed()) return
    if (!point) {
      if (this.hoverMarker) this.hoverMarker.show = false
      this.viewer.scene.requestRender()
      return
    }
    const pos = this.Cesium.Cartesian3.fromDegrees(point.lng, point.lat, point.elevation)
    const labelText = `${formatDistance(point.distance, this.distanceUnit)} · ${formatElevation(point.elevation)}`
    if (!this.hoverMarker) {
      this.hoverMarker = this.dataSource.entities.add({
        position: pos,
        point: pointStyle(this.Cesium, '#facc15', 11),
        label: labelStyle(this.Cesium, labelText, '#fef08a', -16),
      })
    } else {
      this.hoverMarker.position = new this.Cesium.ConstantPositionProperty(pos)
      if (this.hoverMarker.label) {
        this.hoverMarker.label.text = new this.Cesium.ConstantProperty(labelText)
      }
      this.hoverMarker.show = true
    }
    this.viewer.scene.requestRender()
  }

  toggleResultVisible(id: string, visible: boolean) {
    const entry = this.results.get(id)
    if (!entry) return
    entry.visible = visible
    for (const entity of entry.entities) entity.show = visible
    this.viewer.scene.requestRender()
  }

  removeResult(id: string) {
    const entry = this.results.get(id)
    if (!entry) return
    for (const entity of entry.entities) this.dataSource.entities.remove(entity)
    this.results.delete(id)
    if (this.activeFlood?.id === id) this.activeFlood = null
    this.viewer.scene.requestRender()
  }

  focusResult(id: string) {
    const entry = this.results.get(id)
    if (!entry || !entry.entities.length || this.viewer.isDestroyed()) return
    void this.viewer.flyTo(entry.entities, { duration: 0.7 })
  }

  clearAll() {
    this.clearDraft()
    this.dataSource.entities.removeAll()
    this.hoverMarker = null
    this.results.clear()
    this.activeFlood = null
    this.counter = {
      distance: 0,
      area: 0,
      triangle: 0,
      coord: 0,
      los: 0,
      profile: 0,
      shadow: 0,
      flood: 0,
    }
    this.viewer.scene.requestRender()
  }

  destroy() {
    this.clearDraft()
    this.restoreShadowState()
    window.removeEventListener('keydown', this.handleKeyDown)
    try {
      this.handler.destroy()
    } catch {
      // ignore
    }
    try {
      if (!this.viewer.isDestroyed()) {
        this.viewer.dataSources.remove(this.dataSource, true)
      }
    } catch {
      // ignore
    }
    this.results.clear()
    this.activeFlood = null
    this.hoverMarker = null
  }

  // -------------------------------------------------------------------------
  // 事件绑定与拾取
  // -------------------------------------------------------------------------
  private bindEvents() {
    const Cesium = this.Cesium
    this.handler.setInputAction((movement: { position: import('cesium').Cartesian2 }) => {
      if (!this.activeTool || this.activeTool === 'shadow' || this.viewer.isDestroyed()) return
      const pos = this.pickWorldPosition(movement.position)
      if (!pos) return
      this.handleLeftClick(pos)
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK)

    this.handler.setInputAction((movement: { endPosition: import('cesium').Cartesian2 }) => {
      if (!this.activeTool || this.activeTool === 'shadow' || this.draftPositions.length === 0) {
        return
      }
      const pos = this.pickWorldPosition(movement.endPosition)
      if (!pos) return
      this.hoverPosition = pos
      this.viewer.scene.requestRender()
    }, Cesium.ScreenSpaceEventType.MOUSE_MOVE)

    this.handler.setInputAction(() => {
      if (!this.activeTool || this.activeTool === 'shadow') return
      this.handleRightClick()
    }, Cesium.ScreenSpaceEventType.RIGHT_CLICK)
  }

  private pickWorldPosition(windowPos: import('cesium').Cartesian2): import('cesium').Cartesian3 | null {
    const scene = this.viewer.scene
    if (scene.pickPositionSupported) {
      const picked = scene.pickPosition(windowPos)
      if (this.Cesium.defined(picked)) return picked
    }
    const ray = this.viewer.camera.getPickRay(windowPos)
    if (ray) {
      const globePoint = scene.globe.pick(ray, scene)
      if (globePoint) return globePoint
    }
    return this.viewer.camera.pickEllipsoid(windowPos) ?? null
  }

  private sampleSurfaceHeight(lng: number, lat: number, fallbackHeight: number): number {
    const carto = this.Cesium.Cartographic.fromDegrees(lng, lat)
    const sceneAny = this.viewer.scene as unknown as {
      sampleHeight?: (c: import('cesium').Cartographic, excluded?: unknown[]) => number | undefined
    }
    if (typeof sceneAny.sampleHeight === 'function') {
      try {
        const h = sceneAny.sampleHeight(carto, [...this.dataSource.entities.values])
        if (typeof h === 'number' && Number.isFinite(h)) return h
      } catch {
        // 某些无深度缓存视角下 sampleHeight 会抛错，继续降级
      }
    }
    const globeH = this.viewer.scene.globe.getHeight(carto)
    if (typeof globeH === 'number' && Number.isFinite(globeH)) return globeH
    return fallbackHeight
  }

  private getToolHint(tool: MapToolId): string {
    switch (tool) {
      case 'distance':
        return '左键依次添加测距点，右键完成（按 Esc 退出）'
      case 'area':
        return '左键绘制多边形顶点（至少 3 点），右键完成（按 Esc 退出）'
      case 'triangle':
        return '左键依次选择起点与终点，自动计算斜距、水平距与高差'
      case 'coord':
        return '点击场景任意位置拾取经纬度与高程（按 Esc 退出）'
      case 'los':
        return `左键选择观察点（离地 +${this.losOptions.observerHeight}m），再选择目标点`
      case 'profile':
        return '左键绘制剖面折线（至少 2 点），右键生成高程剖面图'
      case 'flood':
        return '左键绘制淹没分析范围（至少 3 点），右键生成动态水面'
      default:
        return ''
    }
  }

  private handleLeftClick(pos: import('cesium').Cartesian3) {
    const tool = this.activeTool
    if (!tool) return

    if (tool === 'coord') {
      this.finalizeCoord(pos)
      return
    }

    this.draftPositions.push(pos)
    this.addDraftNode(pos)

    if (tool === 'triangle') {
      if (this.draftPositions.length === 1) {
        this.ensureDraftLine('#22d3ee')
        this.callbacks.onHintChange('已选起点，请点击第二个点完成三角测量')
      } else if (this.draftPositions.length >= 2) {
        const [a, b] = this.draftPositions
        this.clearDraft()
        this.finalizeTriangle(a, b)
        this.callbacks.onHintChange('已完成本次三角测量，可继续选点或按 Esc 退出')
      }
      return
    }

    if (tool === 'los') {
      if (this.draftPositions.length === 1) {
        this.ensureDraftLine('#38bdf8')
        this.callbacks.onHintChange('已选观察点，请点击目标点执行通视分析')
      } else if (this.draftPositions.length >= 2) {
        const [obs, target] = this.draftPositions
        this.clearDraft()
        this.finalizeLos(obs, target)
        this.callbacks.onHintChange('已完成通视分析，可继续选点或按 Esc 退出')
      }
      return
    }

    if (tool === 'distance' || tool === 'profile') {
      if (this.draftPositions.length === 1) {
        this.ensureDraftLine(tool === 'profile' ? '#f59e0b' : '#22d3ee')
      }
      this.callbacks.onHintChange(`已添加 ${this.draftPositions.length} 个点，右键结束绘制`)
      return
    }

    if (tool === 'area' || tool === 'flood') {
      if (this.draftPositions.length === 1) {
        this.ensureDraftPolygon(tool === 'flood' ? '#0ea5e9' : '#06b6d4')
      }
      this.callbacks.onHintChange(
        `已添加 ${this.draftPositions.length} 个顶点，至少 3 点后右键结束`,
      )
    }
  }

  private handleRightClick() {
    const tool = this.activeTool
    const pts = [...this.draftPositions]
    this.clearDraft()
    if (!tool) return

    if (tool === 'distance' && pts.length >= 2) {
      this.finalizeDistance(pts)
      this.callbacks.onHintChange('已记录本次测距，可继续绘制或按 Esc 退出')
      return
    }
    if (tool === 'profile' && pts.length >= 2) {
      this.finalizeProfile(pts)
      this.callbacks.onHintChange('已生成高程剖面图，悬停图表可联动查看三维点位')
      return
    }
    if (tool === 'area' && pts.length >= 3) {
      this.finalizeArea(pts)
      this.callbacks.onHintChange('已记录本次测面，可继续绘制或按 Esc 退出')
      return
    }
    if (tool === 'flood' && pts.length >= 3) {
      this.finalizeFlood(pts)
      this.callbacks.onHintChange('已生成水面，拖动水位滑块观察淹没变化')
      return
    }
    this.callbacks.onHintChange('点数不足，已取消本次绘制')
  }

  // -------------------------------------------------------------------------
  // 草图与深度测试状态
  // -------------------------------------------------------------------------
  private addDraftNode(pos: import('cesium').Cartesian3) {
    this.draftEntities.push(
      this.dataSource.entities.add({
        position: pos,
        point: pointStyle(this.Cesium, '#38bdf8', 7),
      }),
    )
    this.viewer.scene.requestRender()
  }

  private ensureDraftLine(colorHex: string) {
    const Cesium = this.Cesium
    const isGround =
      this.activeTool === 'profile' ||
      (this.activeTool === 'distance' && this.distanceMode === 'ground')
    const dashMaterial = new Cesium.PolylineDashMaterialProperty({
      color: Cesium.Color.fromCssColorString(colorHex),
      dashLength: 14,
    })
    const lineEntity = this.dataSource.entities.add({
      polyline: {
        positions: new Cesium.CallbackProperty(() => {
          if (this.hoverPosition && this.draftPositions.length > 0) {
            return [...this.draftPositions, this.hoverPosition]
          }
          return [...this.draftPositions]
        }, false),
        width: 2.6,
        material: dashMaterial,
        clampToGround: isGround,
        arcType: isGround ? Cesium.ArcType.GEODESIC : Cesium.ArcType.NONE,
        depthFailMaterial: isGround
          ? undefined
          : new Cesium.PolylineDashMaterialProperty({
              color: Cesium.Color.fromCssColorString(colorHex).withAlpha(0.55),
              dashLength: 14,
            }),
      },
    })
    this.draftEntities.push(lineEntity)
  }

  private ensureDraftPolygon(colorHex: string) {
    const Cesium = this.Cesium
    const polyEntity = this.dataSource.entities.add({
      polygon: {
        hierarchy: new Cesium.CallbackProperty(() => {
          const pts =
            this.hoverPosition && this.draftPositions.length > 0
              ? [...this.draftPositions, this.hoverPosition]
              : [...this.draftPositions]
          return new Cesium.PolygonHierarchy(pts)
        }, false),
        material: Cesium.Color.fromCssColorString(colorHex).withAlpha(0.28),
        classificationType: Cesium.ClassificationType.BOTH,
      },
    })
    const outlineEntity = this.dataSource.entities.add({
      polyline: {
        positions: new Cesium.CallbackProperty(() => {
          const pts =
            this.hoverPosition && this.draftPositions.length > 0
              ? [...this.draftPositions, this.hoverPosition]
              : [...this.draftPositions]
          if (pts.length >= 2) return [...pts, pts[0]]
          return pts
        }, false),
        width: 2.6,
        material: new Cesium.PolylineDashMaterialProperty({
          color: Cesium.Color.fromCssColorString(colorHex),
          dashLength: 12,
        }),
        clampToGround: true,
      },
    })
    this.draftEntities.push(polyEntity, outlineEntity)
  }

  private clearDraft() {
    for (const entity of this.draftEntities) {
      this.dataSource.entities.remove(entity)
    }
    this.draftEntities = []
    this.draftPositions = []
    this.hoverPosition = null
    if (!this.viewer.isDestroyed()) this.viewer.scene.requestRender()
  }

  private enterShadowState() {
    if (this.savedShadows === null) {
      this.savedShadows = this.viewer.shadows
      this.savedTerrainShadows = this.viewer.terrainShadows
      this.savedClockTime = this.viewer.clock.currentTime.clone()
    }
    this.viewer.shadows = true
    this.viewer.terrainShadows = this.Cesium.ShadowMode.ENABLED
    this.viewer.scene.requestRender()
  }

  private restoreShadowState() {
    if (this.savedShadows === null || this.viewer.isDestroyed()) return
    this.viewer.shadows = this.savedShadows
    if (this.savedTerrainShadows !== null) {
      this.viewer.terrainShadows = this.savedTerrainShadows
    }
    if (this.savedClockTime) {
      this.viewer.clock.currentTime = this.savedClockTime
    }
    this.savedShadows = null
    this.savedTerrainShadows = null
    this.savedClockTime = null
    this.viewer.scene.requestRender()
  }

  // -------------------------------------------------------------------------
  // 各工具结果落库与可视化
  // -------------------------------------------------------------------------
  private finalizeCoord(pos: import('cesium').Cartesian3) {
    this.counter.coord += 1
    const id = createToolResultId('cs-coord')
    const carto = this.Cesium.Cartographic.fromCartesian(pos)
    const lng = this.Cesium.Math.toDegrees(carto.longitude)
    const lat = this.Cesium.Math.toDegrees(carto.latitude)
    const height = carto.height
    const summary = `${lng.toFixed(5)}°, ${lat.toFixed(5)}°`
    const elevText = formatElevation(height)

    const entity = this.dataSource.entities.add({
      position: pos,
      point: pointStyle(this.Cesium, '#f59e0b', 9),
      label: labelStyle(this.Cesium, `${summary}\n高程 ${elevText}`, '#fde68a', -16),
    })
    this.results.set(id, { tool: 'coord', entities: [entity], visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'coord',
      title: `坐标点 #${this.counter.coord}`,
      summary,
      details: [
        { label: '经纬度', value: formatLonLat(lng, lat) },
        { label: '高程', value: elevText },
      ],
      copyText: `${lng.toFixed(6)}, ${lat.toFixed(6)}, ${height.toFixed(2)}m`,
      visible: true,
      createdAt: Date.now(),
    })
    this.viewer.scene.requestRender()
  }

  private finalizeDistance(pts: import('cesium').Cartesian3[]) {
    this.counter.distance += 1
    const id = createToolResultId('cs-dist')
    const Cesium = this.Cesium
    let totalMeters = 0
    const isGround = this.distanceMode === 'ground'

    if (isGround) {
      for (let i = 0; i < pts.length - 1; i += 1) {
        const c1 = Cesium.Cartographic.fromCartesian(pts[i])
        const c2 = Cesium.Cartographic.fromCartesian(pts[i + 1])
        const steps = 20
        let prev = pts[i]
        for (let s = 1; s <= steps; s += 1) {
          const t = s / steps
          const lng = Cesium.Math.toDegrees(c1.longitude + (c2.longitude - c1.longitude) * t)
          const lat = Cesium.Math.toDegrees(c1.latitude + (c2.latitude - c1.latitude) * t)
          const fallbackH = c1.height + (c2.height - c1.height) * t
          const h = this.sampleSurfaceHeight(lng, lat, fallbackH)
          const curr = Cesium.Cartesian3.fromDegrees(lng, lat, h)
          totalMeters += Cesium.Cartesian3.distance(prev, curr)
          prev = curr
        }
      }
    } else {
      for (let i = 0; i < pts.length - 1; i += 1) {
        totalMeters += Cesium.Cartesian3.distance(pts[i], pts[i + 1])
      }
    }

    const summary = formatDistance(totalMeters, this.distanceUnit)
    const entities: import('cesium').Entity[] = []
    entities.push(
      this.dataSource.entities.add({
        polyline: {
          positions: pts,
          width: 3,
          material: Cesium.Color.fromCssColorString('#22d3ee'),
          clampToGround: isGround,
          arcType: isGround ? Cesium.ArcType.GEODESIC : Cesium.ArcType.NONE,
          depthFailMaterial: isGround
            ? undefined
            : Cesium.Color.fromCssColorString('#22d3ee').withAlpha(0.55),
        },
      }),
    )
    for (const p of pts) {
      entities.push(
        this.dataSource.entities.add({
          position: p,
          point: pointStyle(Cesium, '#22d3ee', 7),
        }),
      )
    }
    entities.push(
      this.dataSource.entities.add({
        position: pts[pts.length - 1],
        label: labelStyle(Cesium, `${isGround ? '贴地 ' : ''}${summary}`),
      }),
    )

    this.results.set(id, { tool: 'distance', entities, visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'distance',
      title: `${isGround ? '贴地测距' : '直线测距'} #${this.counter.distance}`,
      summary,
      details: [
        { label: '总长度', value: summary },
        { label: '计算方式', value: isGround ? '贴地/贴模型' : '空间直线' },
        { label: '折线段数', value: `${pts.length - 1} 段` },
      ],
      copyText: `${isGround ? '贴地测距' : '直线测距'} #${this.counter.distance}：${summary}`,
      visible: true,
      createdAt: Date.now(),
    })
    this.viewer.scene.requestRender()
  }

  private finalizeArea(pts: import('cesium').Cartesian3[]) {
    this.counter.area += 1
    const id = createToolResultId('cs-area')
    const Cesium = this.Cesium
    const ring: Array<[number, number]> = pts.map((p) => {
      const c = Cesium.Cartographic.fromCartesian(p)
      return [Cesium.Math.toDegrees(c.longitude), Cesium.Math.toDegrees(c.latitude)]
    })
    const areaSq = computeSphericalPolygonArea(ring)
    let perimeter = 0
    for (let i = 0; i < ring.length; i += 1) {
      const [lng1, lat1] = ring[i]
      const [lng2, lat2] = ring[(i + 1) % ring.length]
      perimeter += haversineDistance(lng1, lat1, lng2, lat2)
    }
    const center = Cesium.BoundingSphere.fromPoints(pts).center
    const areaText = formatArea(areaSq, this.areaUnit)
    const periText = formatDistance(perimeter, this.distanceUnit)

    const entities: import('cesium').Entity[] = [
      this.dataSource.entities.add({
        polygon: {
          hierarchy: new Cesium.PolygonHierarchy(pts),
          material: Cesium.Color.fromCssColorString('#06b6d4').withAlpha(0.28),
          classificationType: Cesium.ClassificationType.BOTH,
        },
      }),
      this.dataSource.entities.add({
        polyline: {
          positions: [...pts, pts[0]],
          width: 2.8,
          material: Cesium.Color.fromCssColorString('#22d3ee'),
          clampToGround: true,
        },
      }),
      ...pts.map((p) =>
        this.dataSource.entities.add({
          position: p,
          point: pointStyle(Cesium, '#22d3ee', 6),
        }),
      ),
      this.dataSource.entities.add({
        position: center,
        label: labelStyle(Cesium, areaText, '#a5f3fc', -4),
      }),
    ]
    this.results.set(id, { tool: 'area', entities, visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'area',
      title: `测面 #${this.counter.area}`,
      summary: areaText,
      details: [
        { label: '水平投影面积', value: areaText },
        { label: '周长', value: periText },
      ],
      copyText: `测面 #${this.counter.area}：面积 ${areaText}，周长 ${periText}`,
      visible: true,
      createdAt: Date.now(),
    })
    this.viewer.scene.requestRender()
  }

  private finalizeTriangle(a: import('cesium').Cartesian3, b: import('cesium').Cartesian3) {
    this.counter.triangle += 1
    const id = createToolResultId('cs-tri')
    const Cesium = this.Cesium
    const ca = Cesium.Cartographic.fromCartesian(a)
    const cb = Cesium.Cartographic.fromCartesian(b)
    const high = ca.height >= cb.height ? ca : cb
    const low = ca.height >= cb.height ? cb : ca
    const highPos = ca.height >= cb.height ? a : b
    const lowPos = ca.height >= cb.height ? b : a
    const cornerPos = Cesium.Cartesian3.fromRadians(high.longitude, high.latitude, low.height)

    const slant = Cesium.Cartesian3.distance(a, b)
    const vertical = Math.abs(high.height - low.height)
    const horizontal = Math.sqrt(Math.max(0, slant * slant - vertical * vertical))
    const slopeDeg = horizontal > 0.001 ? Cesium.Math.toDegrees(Math.atan2(vertical, horizontal)) : 90

    const slantText = formatDistance(slant, this.distanceUnit)
    const horizText = formatDistance(horizontal, this.distanceUnit)
    const vertText = formatElevation(vertical)
    const angleText = formatAngle(slopeDeg)

    const midSlant = Cesium.Cartesian3.midpoint(a, b, new Cesium.Cartesian3())
    const midHoriz = Cesium.Cartesian3.midpoint(lowPos, cornerPos, new Cesium.Cartesian3())
    const midVert = Cesium.Cartesian3.midpoint(highPos, cornerPos, new Cesium.Cartesian3())

    const entities: import('cesium').Entity[] = [
      this.dataSource.entities.add({ position: a, point: pointStyle(Cesium, '#22d3ee', 8) }),
      this.dataSource.entities.add({ position: b, point: pointStyle(Cesium, '#22d3ee', 8) }),
      this.dataSource.entities.add({
        polyline: {
          positions: [a, b],
          width: 2.8,
          material: Cesium.Color.fromCssColorString('#22d3ee'),
          arcType: Cesium.ArcType.NONE,
          depthFailMaterial: Cesium.Color.fromCssColorString('#22d3ee').withAlpha(0.55),
        },
      }),
      this.dataSource.entities.add({
        polyline: {
          positions: [lowPos, cornerPos],
          width: 2.2,
          arcType: Cesium.ArcType.NONE,
          material: new Cesium.PolylineDashMaterialProperty({
            color: Cesium.Color.fromCssColorString('#34d399'),
            dashLength: 10,
          }),
          depthFailMaterial: new Cesium.PolylineDashMaterialProperty({
            color: Cesium.Color.fromCssColorString('#34d399').withAlpha(0.55),
            dashLength: 10,
          }),
        },
      }),
      this.dataSource.entities.add({
        polyline: {
          positions: [highPos, cornerPos],
          width: 2.2,
          arcType: Cesium.ArcType.NONE,
          material: new Cesium.PolylineDashMaterialProperty({
            color: Cesium.Color.fromCssColorString('#f59e0b'),
            dashLength: 10,
          }),
          depthFailMaterial: new Cesium.PolylineDashMaterialProperty({
            color: Cesium.Color.fromCssColorString('#f59e0b').withAlpha(0.55),
            dashLength: 10,
          }),
        },
      }),
      this.dataSource.entities.add({
        position: midSlant,
        label: labelStyle(Cesium, `斜距 ${slantText}`, '#a5f3fc', -10),
      }),
      this.dataSource.entities.add({
        position: midHoriz,
        label: labelStyle(Cesium, `水平 ${horizText}`, '#6ee7b7', 12),
      }),
      this.dataSource.entities.add({
        position: midVert,
        label: labelStyle(Cesium, `高差 ${vertText}`, '#fde68a', -6),
      }),
    ]
    this.results.set(id, { tool: 'triangle', entities, visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'triangle',
      title: `三角测量 #${this.counter.triangle}`,
      summary: `高差 ${vertText}`,
      details: [
        { label: '空间斜距', value: slantText },
        { label: '水平距离', value: horizText },
        { label: '垂直高差', value: vertText },
        { label: '仰俯角', value: angleText },
      ],
      copyText: `三角测量 #${this.counter.triangle}：斜距 ${slantText}，水平 ${horizText}，高差 ${vertText}，仰俯角 ${angleText}`,
      visible: true,
      createdAt: Date.now(),
    })
    this.viewer.scene.requestRender()
  }

  private finalizeLos(
    obsGround: import('cesium').Cartesian3,
    targetPos: import('cesium').Cartesian3,
  ) {
    this.counter.los += 1
    const id = createToolResultId('cs-los')
    const Cesium = this.Cesium
    const obsCarto = Cesium.Cartographic.fromCartesian(obsGround)
    const targetCarto = Cesium.Cartographic.fromCartesian(targetPos)
    const obsHeight = obsCarto.height + this.losOptions.observerHeight
    const start = Cesium.Cartesian3.fromRadians(obsCarto.longitude, obsCarto.latitude, obsHeight)
    const end = targetPos

    const totalDist = Cesium.Cartesian3.distance(start, end)
    const deltaH = targetCarto.height - obsHeight
    const horizDist = Math.sqrt(Math.max(0, totalDist * totalDist - deltaH * deltaH))
    const pitchDeg = horizDist > 0.001 ? Cesium.Math.toDegrees(Math.atan2(deltaH, horizDist)) : 0

    let blockerPos: import('cesium').Cartesian3 | null = null
    let blockerDist = totalDist

    // 1) 射线与三维模型 / 地形相交检测（pickFromRay）
    const sceneAny = this.viewer.scene as unknown as {
      pickFromRay?: (
        ray: import('cesium').Ray,
        objectsToExclude?: unknown[],
      ) => { position?: import('cesium').Cartesian3 } | undefined
    }
    if (totalDist > 0.5 && typeof sceneAny.pickFromRay === 'function') {
      try {
        const dir = Cesium.Cartesian3.normalize(
          Cesium.Cartesian3.subtract(end, start, new Cesium.Cartesian3()),
          new Cesium.Cartesian3(),
        )
        const ray = new Cesium.Ray(start, dir)
        const hit = sceneAny.pickFromRay(ray, [...this.dataSource.entities.values])
        if (hit?.position) {
          const hitDist = Cesium.Cartesian3.distance(start, hit.position)
          if (hitDist > 0.8 && hitDist < totalDist - 0.8) {
            blockerPos = hit.position
            blockerDist = hitDist
          }
        }
      } catch {
        // 射线 API 异常时继续由下方采样法兜底
      }
    }

    // 2) 沿视线均匀采样表面高程兜底
    const samples = this.losOptions.sampleCount
    for (let i = 1; i < samples; i += 1) {
      const t = i / samples
      const lng = Cesium.Math.toDegrees(
        obsCarto.longitude + (targetCarto.longitude - obsCarto.longitude) * t,
      )
      const lat = Cesium.Math.toDegrees(
        obsCarto.latitude + (targetCarto.latitude - obsCarto.latitude) * t,
      )
      const rayH = obsHeight + (targetCarto.height - obsHeight) * t
      const surfH = this.sampleSurfaceHeight(lng, lat, rayH - 10)
      if (surfH > rayH + 0.35) {
        const samplePos = Cesium.Cartesian3.fromDegrees(lng, lat, surfH)
        const d = Cesium.Cartesian3.distance(start, samplePos)
        if (d < blockerDist && d > 0.8) {
          blockerPos = samplePos
          blockerDist = d
        }
        break
      }
    }

    const visible = blockerPos === null
    const entities: import('cesium').Entity[] = [
      this.dataSource.entities.add({
        position: start,
        point: pointStyle(Cesium, '#38bdf8', 9),
        label: labelStyle(Cesium, `观察点 (+${this.losOptions.observerHeight}m)`, '#bae6fd'),
      }),
      this.dataSource.entities.add({
        position: end,
        point: pointStyle(Cesium, visible ? '#22c55e' : '#ef4444', 9),
        label: labelStyle(
          Cesium,
          visible ? '目标点 · 通视' : '目标点 · 遮挡',
          visible ? '#86efac' : '#fca5a5',
        ),
      }),
    ]

    if (visible) {
      entities.push(
        this.dataSource.entities.add({
          polyline: {
            positions: [start, end],
            width: 3.2,
            material: Cesium.Color.fromCssColorString('#22c55e'),
            arcType: Cesium.ArcType.NONE,
            depthFailMaterial: Cesium.Color.fromCssColorString('#22c55e').withAlpha(0.55),
          },
        }),
      )
    } else if (blockerPos) {
      entities.push(
        this.dataSource.entities.add({
          polyline: {
            positions: [start, blockerPos],
            width: 3.2,
            material: Cesium.Color.fromCssColorString('#22c55e'),
            arcType: Cesium.ArcType.NONE,
            depthFailMaterial: Cesium.Color.fromCssColorString('#22c55e').withAlpha(0.55),
          },
        }),
        this.dataSource.entities.add({
          polyline: {
            positions: [blockerPos, end],
            width: 3.2,
            arcType: Cesium.ArcType.NONE,
            material: new Cesium.PolylineDashMaterialProperty({
              color: Cesium.Color.fromCssColorString('#ef4444'),
              dashLength: 10,
            }),
            depthFailMaterial: new Cesium.PolylineDashMaterialProperty({
              color: Cesium.Color.fromCssColorString('#ef4444').withAlpha(0.55),
              dashLength: 10,
            }),
          },
        }),
        this.dataSource.entities.add({
          position: blockerPos,
          point: pointStyle(Cesium, '#f59e0b', 11),
          label: labelStyle(
            Cesium,
            `遮挡点 ${formatDistance(blockerDist, this.distanceUnit)}`,
            '#fde68a',
            -16,
          ),
        }),
      )
    }

    const details = [
      { label: '分析结论', value: visible ? '两点通视' : '存在遮挡' },
      { label: '总空间距离', value: formatDistance(totalDist, this.distanceUnit) },
      { label: '水平距离', value: formatDistance(horizDist, this.distanceUnit) },
      { label: '高差 / 仰俯角', value: `${formatElevation(deltaH, true)} / ${formatAngle(pitchDeg, true)}` },
    ]
    if (!visible && blockerPos) {
      const bc = Cesium.Cartographic.fromCartesian(blockerPos)
      details.push({
        label: '首个遮挡点',
        value: `距观察点 ${formatDistance(blockerDist, this.distanceUnit)}（高程 ${formatElevation(bc.height)}）`,
      })
    }

    this.results.set(id, { tool: 'los', entities, visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'los',
      title: `通视分析 #${this.counter.los}`,
      summary: visible
        ? `通视 · ${formatDistance(totalDist, this.distanceUnit)}`
        : `遮挡于 ${formatDistance(blockerDist, this.distanceUnit)}`,
      details,
      copyText: `通视分析 #${this.counter.los}：${visible ? '两点通视' : `在 ${formatDistance(blockerDist, this.distanceUnit)} 处被遮挡`}，总距 ${formatDistance(totalDist, this.distanceUnit)}`,
      visible: true,
      createdAt: Date.now(),
    })
    this.viewer.scene.requestRender()
  }

  private finalizeProfile(pts: import('cesium').Cartesian3[]) {
    this.counter.profile += 1
    const id = createToolResultId('cs-prof')
    const Cesium = this.Cesium
    const sampleCount = 80
    const segLengths: number[] = []
    let totalDistance = 0
    for (let i = 0; i < pts.length - 1; i += 1) {
      const len = Cesium.Cartesian3.distance(pts[i], pts[i + 1])
      segLengths.push(len)
      totalDistance += len
    }
    if (totalDistance <= 0.01) return

    const samples: ProfileSamplePoint[] = []
    let minElevation = Number.POSITIVE_INFINITY
    let maxElevation = Number.NEGATIVE_INFINITY
    let elevationGain = 0
    let elevationLoss = 0
    const profilePositions: import('cesium').Cartesian3[] = []

    for (let k = 0; k <= sampleCount; k += 1) {
      const targetDist = (totalDistance * k) / sampleCount
      let acc = 0
      let segIdx = 0
      while (segIdx < segLengths.length - 1 && acc + segLengths[segIdx] < targetDist) {
        acc += segLengths[segIdx]
        segIdx += 1
      }
      const segLen = segLengths[segIdx] || 1
      const localT = Math.max(0, Math.min(1, (targetDist - acc) / segLen))
      const c1 = Cesium.Cartographic.fromCartesian(pts[segIdx])
      const c2 = Cesium.Cartographic.fromCartesian(pts[segIdx + 1])
      const lng = Cesium.Math.toDegrees(c1.longitude + (c2.longitude - c1.longitude) * localT)
      const lat = Cesium.Math.toDegrees(c1.latitude + (c2.latitude - c1.latitude) * localT)
      const fallbackH = c1.height + (c2.height - c1.height) * localT
      const elevation = this.sampleSurfaceHeight(lng, lat, fallbackH)

      if (elevation < minElevation) minElevation = elevation
      if (elevation > maxElevation) maxElevation = elevation
      if (samples.length > 0) {
        const diff = elevation - samples[samples.length - 1].elevation
        if (diff > 0) elevationGain += diff
        else elevationLoss += -diff
      }
      samples.push({ distance: targetDist, elevation, lng, lat })
      profilePositions.push(Cesium.Cartesian3.fromDegrees(lng, lat, elevation))
    }

    const title = `地形剖面 #${this.counter.profile}`
    const profileData: ProfileResultData = {
      id,
      title,
      totalDistance,
      minElevation,
      maxElevation,
      elevationGain,
      elevationLoss,
      samples,
    }

    const entities: import('cesium').Entity[] = [
      this.dataSource.entities.add({
        polyline: {
          positions: profilePositions,
          width: 3.4,
          material: Cesium.Color.fromCssColorString('#f59e0b'),
          clampToGround: true,
        },
      }),
      this.dataSource.entities.add({
        position: profilePositions[0],
        point: pointStyle(Cesium, '#34d399', 8),
        label: labelStyle(Cesium, '起点', '#6ee7b7', -14),
      }),
      this.dataSource.entities.add({
        position: profilePositions[profilePositions.length - 1],
        point: pointStyle(Cesium, '#f59e0b', 8),
        label: labelStyle(Cesium, '终点', '#fde68a', -14),
      }),
    ]
    this.results.set(id, { tool: 'profile', entities, visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'profile',
      title,
      summary: `${formatDistance(totalDistance, this.distanceUnit)} · 高差 ${formatElevation(maxElevation - minElevation)}`,
      details: [
        { label: '总长度', value: formatDistance(totalDistance, this.distanceUnit) },
        { label: '最低海拔', value: formatElevation(minElevation) },
        { label: '最高海拔', value: formatElevation(maxElevation) },
        { label: '累计爬升 / 下降', value: `${formatElevation(elevationGain)} / ${formatElevation(elevationLoss)}` },
      ],
      copyText: `${title}：总长 ${formatDistance(totalDistance, this.distanceUnit)}，海拔 ${formatElevation(minElevation)} ~ ${formatElevation(maxElevation)}`,
      visible: true,
      createdAt: Date.now(),
      profileData,
    })
    this.callbacks.onProfileReady(profileData)
    this.viewer.scene.requestRender()
  }

  private finalizeFlood(pts: import('cesium').Cartesian3[]) {
    this.counter.flood += 1
    const id = createToolResultId('cs-flood')
    const Cesium = this.Cesium
    const ring: Array<[number, number]> = pts.map((p) => {
      const c = Cesium.Cartographic.fromCartesian(p)
      return [Cesium.Math.toDegrees(c.longitude), Cesium.Math.toDegrees(c.latitude)]
    })
    const totalArea = computeSphericalPolygonArea(ring)

    let minLng = Number.POSITIVE_INFINITY
    let maxLng = Number.NEGATIVE_INFINITY
    let minLat = Number.POSITIVE_INFINITY
    let maxLat = Number.NEGATIVE_INFINITY
    let fallbackAvgH = 0
    for (let i = 0; i < pts.length; i += 1) {
      const [lng, lat] = ring[i]
      if (lng < minLng) minLng = lng
      if (lng > maxLng) maxLng = lng
      if (lat < minLat) minLat = lat
      if (lat > maxLat) maxLat = lat
      fallbackAvgH += Cesium.Cartographic.fromCartesian(pts[i]).height
    }
    fallbackAvgH /= Math.max(1, pts.length)

    // 12×12 网格采样区域高程分布
    const gridN = 12
    const sampleElevations: number[] = []
    let minH = Number.POSITIVE_INFINITY
    let maxH = Number.NEGATIVE_INFINITY
    for (let r = 0; r < gridN; r += 1) {
      const lat = minLat + ((maxLat - minLat) * (r + 0.5)) / gridN
      for (let c = 0; c < gridN; c += 1) {
        const lng = minLng + ((maxLng - minLng) * (c + 0.5)) / gridN
        if (!isPointInPolygon(lng, lat, ring)) continue
        const h = this.sampleSurfaceHeight(lng, lat, fallbackAvgH)
        sampleElevations.push(h)
        if (h < minH) minH = h
        if (h > maxH) maxH = h
      }
    }
    if (!sampleElevations.length) {
      minH = Math.floor(fallbackAvgH - 2)
      maxH = Math.ceil(fallbackAvgH + 15)
      sampleElevations.push(fallbackAvgH)
    } else if (maxH - minH < 1) {
      maxH = minH + 20
    }

    const baseH = Math.floor(minH)
    const maxWaterH = Math.ceil(maxH)
    const initialH = baseH + Math.max(0.5, Math.min(2, (maxWaterH - baseH) * 0.15))
    const floodState: FloodState = {
      id,
      ring,
      sampleElevations,
      totalArea,
      minHeight: baseH,
      maxHeight: maxWaterH,
      currentHeight: initialH,
    }
    this.activeFlood = floodState

    const center = Cesium.BoundingSphere.fromPoints(pts).center
    const waterEntity = this.dataSource.entities.add({
      polygon: {
        hierarchy: new Cesium.PolygonHierarchy(pts),
        height: baseH - 1,
        extrudedHeight: new Cesium.CallbackProperty(
          () => (this.activeFlood?.id === id ? this.activeFlood.currentHeight : initialH),
          false,
        ),
        material: Cesium.Color.fromCssColorString('#0ea5e9').withAlpha(0.46),
        outline: true,
        outlineColor: Cesium.Color.fromCssColorString('#38bdf8'),
      },
    })
    const labelEntity = this.dataSource.entities.add({
      position: center,
      label: labelStyle(Cesium, `水位 ${formatElevation(initialH)}`, '#bae6fd', -8),
    })
    floodState.labelEntity = labelEntity

    this.results.set(id, { tool: 'flood', entities: [waterEntity, labelEntity], visible: true })
    this.callbacks.onResultAdd({
      id,
      tool: 'flood',
      title: `淹没模拟 #${this.counter.flood}`,
      summary: `${formatElevation(initialH)} · 0%`,
      details: [
        { label: '当前水位', value: formatElevation(initialH) },
        { label: '水位范围', value: `${formatElevation(initialH)} ~ ${formatElevation(maxWaterH)}` },
        { label: '区域总面积', value: formatArea(totalArea, this.areaUnit) },
      ],
      copyText: `淹没模拟 #${this.counter.flood}：水位范围 ${formatElevation(initialH)} ~ ${formatElevation(maxWaterH)}`,
      visible: true,
      createdAt: Date.now(),
      floodMeta: { minHeight: initialH, maxHeight: maxWaterH, totalArea },
    })
    this.callbacks.onFloodReady({
      id,
      minHeight: initialH,
      maxHeight: maxWaterH,
      totalArea,
    })
    this.updateFloodHeight(initialH)
  }
}
