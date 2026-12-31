/**
 * v1.10 地质模型 Cesium 渲染辅助（纯函数 / 无 Vue 状态）：
 * - manifest / boreholes URL 约定；
 * - 局部 ENU（glTF Y-up）→ Cesium 世界坐标的矩阵与相机适配；
 * - 自定义着色器（纯色 / 成品贴图 / 底色+花纹，粗糙度与不透明度 uniform）；
 * - 贴图预解码为 `TextureUniform` 可用的像素（避免 Cesium 静默使用白色默认贴图）；
 * - 点查状态与 UI 行的类型定义。
 *
 * 坐标约定（与 gis-processor 契约一致）：
 *   glTF 局部：+X = East，+Y = Up，-Z = North（glTF 2.0 Y-up）
 *   Cesium ENU：+X = East，+Y = North，+Z = Up
 * 因此局部点 (x, y, z) → ENU (x, -z, y)。
 */
import type { BboxTuple } from '@/types/domain'
import type { WorkbenchLayerItem } from '@/components/MapWorkbench.vue'
import type { CesiumModule } from '@/utils/cesiumLoader'
import {
  geologyManifestBase,
  resolveGeologyAssetUrl,
} from '@/utils/geology'
import { toAbsoluteUrl } from '@/utils/format'
import type {
  GeologyBoreholeStratum,
  GeologyDisplayMode,
  GeologyEnuBbox,
  GeologyFillMode,
  GeologyManifest,
  GeologyManifestStratum,
  GeologyOrigin,
  GeologyRule,
  GeologyTextureType,
} from '@/types/geology'

/* -------------------------------------------------------------------------- */
/* 常量                                                                         */
/* -------------------------------------------------------------------------- */

export const GEOLOGY_ZSCALE_MIN = 1
export const GEOLOGY_ZSCALE_MAX = 5
export const GEOLOGY_EXPLODE_MAX = 2000
export const GEOLOGY_GLOBE_OPACITY_MIN = 0.1
export const GEOLOGY_GLOBE_OPACITY_MAX = 0.9
export const GEOLOGY_DEFAULT_GLOBE_OPACITY = 0.35

export const GEOLOGY_FILL_MODE_LABELS: Record<GeologyFillMode, string> = {
  solid: '纯色',
  texture: '成品贴图',
  tinted_texture: '底色+花纹',
}

export const GEOLOGY_TEXTURE_TYPE_LABELS: Record<GeologyTextureType, string> = {
  color_texture: '成品彩色贴图',
  pattern_mask: '花纹蒙版',
}

/**
 * 自定义片元着色器（REPLACE_MATERIAL）：
 * - u_color 为 sRGB 纯色；u_texture 为 sRGB 贴图（纯色模式绑定 1×1 白图）；
 * - 进入 `material.diffuse` 前转线性，避免 PBR 光照下整体发灰 / 过曝；
 * - REPLACE_MATERIAL 会跳过材质阶段，这里显式恢复法线，保证光照与背面可见；
 * - 不设置 `material.metallic`：Cesium 1.148 的 `czm_modelMaterial` 无该字段（由 PBR 内部推导）。
 */
export const GEOLOGY_FRAGMENT_SHADER = `
void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) {
  vec4 tex = texture(u_texture, fsInput.attributes.texCoord_0 * u_uvScale);
  vec3 srgb = mix(u_color.rgb, tex.rgb, u_useTexture);
  material.diffuse = czm_srgbToLinear(srgb);
  material.alpha = u_opacity;
  material.roughness = u_roughness;
  material.normalEC = normalize(fsInput.attributes.normalEC);
}
`

/* -------------------------------------------------------------------------- */
/* URL / 锚点 / 矩阵                                                           */
/* -------------------------------------------------------------------------- */

/**
 * 解析地质图层 manifest 地址：优先图层 `serviceUrl`（契约：`/geology/{layerId}/manifest.json?v={styleVersion}`），
 * 缺失时按同一契约回退；统一转为绝对 URL，避免 Cesium Worker 内相对路径失效。
 */
export function buildGeologyManifestUrl(layer: WorkbenchLayerItem): string {
  const version = Number.isFinite(layer.styleVersion) ? layer.styleVersion : 1
  let url = (layer.serviceUrl || '').trim()
  if (!url) {
    const id = layer.id ?? layer.slug
    url = `/geology/${encodeURIComponent(String(id))}/manifest.json`
  }
  if (url.includes('{styleVersion}')) {
    url = url.replace('{styleVersion}', String(version))
  } else if (!/[?&]v=/.test(url)) {
    url += `${url.includes('?') ? '&' : '?'}v=${version}`
  }
  try {
    return toAbsoluteUrl(url)
  } catch {
    return url
  }
}

/** 由 manifest 地址推导同目录 `boreholes.json`（保留 `?v=` 查询串）。 */
export function buildGeologyBoreholesUrl(manifestUrl: string): string {
  const clean = (manifestUrl || '').trim()
  if (!clean) return ''
  const base = geologyManifestBase(clean)
  const query = clean.includes('?') ? clean.slice(clean.indexOf('?')) : ''
  let url = base ? resolveGeologyAssetUrl(base, 'boreholes.json') : ''
  if (!url) {
    const idx = clean.indexOf('?')
    const path = idx >= 0 ? clean.slice(0, idx) : clean
    url = path.replace(/manifest\.json\/?$/i, 'boreholes.json')
  }
  if (query && !url.includes('?')) url += query
  return url
}

/** 解析地理锚点：manifest 显式 origin 优先，其次 bboxWgs84 / layer.bbox 中心，最后兜底 0,0,0。 */
export function resolveGeologyOrigin(
  manifest: GeologyManifest | null | undefined,
  layerBbox?: BboxTuple | null,
): GeologyOrigin {
  if (manifest?.originValid) return { ...manifest.origin }
  const bbox = manifest?.bboxWgs84 ?? layerBbox ?? null
  if (bbox && bbox.length === 4 && bbox.every((value) => Number.isFinite(value))) {
    return {
      lng: (Math.min(bbox[0], bbox[2]) + Math.max(bbox[0], bbox[2])) / 2,
      lat: (Math.min(bbox[1], bbox[3]) + Math.max(bbox[1], bbox[3])) / 2,
      alt: 0,
    }
  }
  if (manifest) return { ...manifest.origin }
  return { lng: 0, lat: 0, alt: 0 }
}

/** 地理锚点处的 ENU→ECEF 矩阵（`eastNorthUpToFixedFrame`）。 */
export function createGeologyEnuFrame(
  Cesium: CesiumModule,
  origin: GeologyOrigin,
): import('cesium').Matrix4 {
  return Cesium.Transforms.eastNorthUpToFixedFrame(
    Cesium.Cartesian3.fromDegrees(origin.lng, origin.lat, origin.alt),
  )
}

/**
 * 根据局部包围盒与 Z-Scale 自适应计算「分层剥离」滑块最大层间距离（米）。
 */
export function resolveGeologyPeelMax(
  bboxEnu: GeologyEnuBbox | null | undefined,
  zScale = 1,
): number {
  const safeZ = Number.isFinite(zScale) && zScale > 0 ? zScale : 1
  if (!bboxEnu) return GEOLOGY_EXPLODE_MAX
  const verticalSpan = Math.max(0, bboxEnu.maxY - bboxEnu.minY)
  const horizontalSpan = Math.max(0, bboxEnu.maxX - bboxEnu.minX, bboxEnu.maxZ - bboxEnu.minZ)
  const raw = Math.max(verticalSpan * safeZ * 2.5, horizontalSpan * 0.25)
  return Math.max(500, Math.ceil(raw / 50) * 50)
}

/**
 * 计算单层分层剥离天向位移（米）：自底向上逐层剥离，最底层贴合原位 0，上覆地层逐层沿天向抬升。
 */
export function computeGeologyStratumPeelOffset(
  uiIndex: number,
  totalCount: number,
  stepMeters: number,
): number {
  const step = Number.isFinite(stepMeters) ? Math.max(0, stepMeters) : 0
  if (totalCount <= 1 || step <= 0) return 0
  return Math.max(0, totalCount - 1 - uiIndex) * step
}

/**
 * 单层模型矩阵：`ENU * translate(0, 0, peelOffset) * scale(1, 1, zScale)`。
 * - Cesium 内部会在 `modelMatrix` 右侧乘 `_axisCorrectionMatrix` 把 glTF Y-up 转为 ENU（+X 东, +Y 北, +Z 天），
 *   因此平移与垂向缩放必须作用于 ENU 天向 `+Z`；
 * - translate 在 scale 左侧：剥离间距不随 Z-Scale 放大。
 */
export function buildGeologyModelMatrix(
  Cesium: CesiumModule,
  enuFrame: import('cesium').Matrix4,
  peelOffset: number,
  zScale: number,
): import('cesium').Matrix4 {
  const translate = Cesium.Matrix4.fromTranslation(
    new Cesium.Cartesian3(0, 0, Number.isFinite(peelOffset) ? peelOffset : 0),
    new Cesium.Matrix4(),
  )
  const scale = Cesium.Matrix4.fromScale(
    new Cesium.Cartesian3(1, 1, Number.isFinite(zScale) ? zScale : 1),
    new Cesium.Matrix4(),
  )
  const local = Cesium.Matrix4.multiply(translate, scale, new Cesium.Matrix4())
  return Cesium.Matrix4.multiply(enuFrame, local, new Cesium.Matrix4())
}

/** 局部 glTF (x, y, z) → 世界坐标；`enu` 为 ENU 坐标 (east, north, up)。 */
export function geologyLocalToWorld(
  Cesium: CesiumModule,
  enuFrame: import('cesium').Matrix4,
  x: number,
  y: number,
  z: number,
  result?: import('cesium').Cartesian3,
): import('cesium').Cartesian3 {
  return Cesium.Matrix4.multiplyByPoint(
    enuFrame,
    new Cesium.Cartesian3(x, -z, y),
    result ?? new Cesium.Cartesian3(),
  )
}

/* -------------------------------------------------------------------------- */
/* 相机适配                                                                     */
/* -------------------------------------------------------------------------- */

export interface GeologyCameraTarget {
  center: import('cesium').Cartesian3
  radius: number
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/**
 * 计算相机适配目标：manifest.bboxEnu 优先，其次钻孔 ENU 包围盒（调用方传入），
 * 最后 layer.bbox（WGS84）。返回值位于世界坐标，可直接构造 `BoundingSphere`。
 */
export function computeGeologyCameraTarget(
  Cesium: CesiumModule,
  origin: GeologyOrigin,
  bboxEnu: GeologyEnuBbox | null,
  layerBbox: BboxTuple | null,
  zScale = 1,
): GeologyCameraTarget {
  if (bboxEnu) {
    const enuFrame = createGeologyEnuFrame(Cesium, origin)
    const east = (bboxEnu.minX + bboxEnu.maxX) / 2
    const up = ((bboxEnu.minY + bboxEnu.maxY) / 2) * zScale
    const north = -((bboxEnu.minZ + bboxEnu.maxZ) / 2)
    const center = Cesium.Matrix4.multiplyByPoint(
      enuFrame,
      new Cesium.Cartesian3(east, north, up),
      new Cesium.Cartesian3(),
    )
    const dx = Math.max(1, bboxEnu.maxX - bboxEnu.minX)
    const dy = Math.max(1, (bboxEnu.maxY - bboxEnu.minY) * zScale)
    const dz = Math.max(1, bboxEnu.maxZ - bboxEnu.minZ)
    return {
      center,
      radius: Math.max(10, Math.sqrt(dx * dx + dy * dy + dz * dz) / 2),
    }
  }
  if (layerBbox && layerBbox.length === 4 && layerBbox.every((value) => Number.isFinite(value))) {
    const west = Math.min(layerBbox[0], layerBbox[2])
    const east = Math.max(layerBbox[0], layerBbox[2])
    const south = Math.min(layerBbox[1], layerBbox[3])
    const north = Math.max(layerBbox[1], layerBbox[3])
    let surfaceDistance = 0
    try {
      const geodesic = new Cesium.EllipsoidGeodesic(
        Cesium.Cartographic.fromDegrees(west, clamp(south, -89.9, 89.9)),
        Cesium.Cartographic.fromDegrees(east, clamp(north, -89.9, 89.9)),
      )
      if (Number.isFinite(geodesic.surfaceDistance)) surfaceDistance = geodesic.surfaceDistance
    } catch {
      surfaceDistance = 0
    }
    const radius = Math.max(60, surfaceDistance / 2)
    return {
      center: Cesium.Cartesian3.fromDegrees((west + east) / 2, (south + north) / 2, origin.alt),
      radius,
    }
  }
  return {
    center: Cesium.Cartesian3.fromDegrees(origin.lng, origin.lat, origin.alt),
    radius: 120,
  }
}

/** 倾斜俯视的相机偏移：保证既能看到地表，也能看到地下地层与钻孔柱。 */
export function geologyCameraOffset(
  Cesium: CesiumModule,
  radius: number,
): { heading: number; pitch: number; range: number } {
  const safeRadius = Number.isFinite(radius) && radius > 0 ? radius : 100
  return {
    heading: Cesium.Math.toRadians(-32),
    pitch: Cesium.Math.toRadians(-30),
    range: Math.max(60, safeRadius * 2.8 + 30),
  }
}

/** 钻孔柱半径（米）：随模型水平尺度自适应，限制在可辨识区间。 */
export function geologyBoreholeRadius(bbox: GeologyEnuBbox | null): number {
  if (!bbox) return 1.2
  const horizontal = Math.max(bbox.maxX - bbox.minX, bbox.maxZ - bbox.minZ)
  const vertical = Math.max(0, bbox.maxY - bbox.minY)
  const span = Math.max(horizontal, vertical, 1)
  return clamp(span * 0.012, 0.35, 3.5)
}

/**
 * 读取 manifest 单层原始记录里的 ENU 包围盒（`boundsEnu` / `bounds` 等，宽容解析）。
 * 用于调试定位 / 采样：单层包围盒可能小于全局 bbox（如下部地层收窄）。
 */
export function resolveStratumEnuBounds(
  stratum: GeologyManifestStratum | null | undefined,
): GeologyEnuBbox | null {
  if (!stratum?.raw) return null
  const raw = stratum.raw
  const candidate =
    raw.boundsEnu ??
    raw.bounds_enu ??
    raw.enuBbox ??
    raw.enu_bbox ??
    raw.bounds ??
    null
  if (!candidate) return null
  const num = (value: unknown): number | null =>
    typeof value === 'number' && Number.isFinite(value) ? value : null
  if (Array.isArray(candidate) && candidate.length >= 6) {
    const values = candidate.slice(0, 6).map(num)
    if (values.every((value): value is number => value !== null)) {
      const [a, b, c, d, e, f] = values
      return {
        minX: Math.min(a, d),
        maxX: Math.max(a, d),
        minY: Math.min(b, e),
        maxY: Math.max(b, e),
        minZ: Math.min(c, f),
        maxZ: Math.max(c, f),
      }
    }
    return null
  }
  if (typeof candidate !== 'object') return null
  const record = candidate as Record<string, unknown>
  const minX = num(record.minX ?? record.minEast ?? record.min_east ?? record.min_x)
  const maxX = num(record.maxX ?? record.maxEast ?? record.max_east ?? record.max_x)
  const minY = num(record.minY ?? record.minUp ?? record.min_up ?? record.min_y)
  const maxY = num(record.maxY ?? record.maxUp ?? record.max_up ?? record.max_y)
  const minZ = num(record.minZ ?? record.minNorth ?? record.min_north ?? record.min_z)
  const maxZ = num(record.maxZ ?? record.maxNorth ?? record.max_north ?? record.max_z)
  if (
    minX === null ||
    maxX === null ||
    minY === null ||
    maxY === null ||
    minZ === null ||
    maxZ === null
  ) {
    return null
  }
  return {
    minX: Math.min(minX, maxX),
    maxX: Math.max(minX, maxX),
    minY: Math.min(minY, maxY),
    maxY: Math.max(minY, maxY),
    minZ: Math.min(minZ, maxZ),
    maxZ: Math.max(minZ, maxZ),
  }
}

/* -------------------------------------------------------------------------- */
/* 贴图预解码（Cesium TextureUniform typedArray 路径）                           */
/* -------------------------------------------------------------------------- */

export interface GeologyTexturePixels {
  data: Uint8Array
  width: number
  height: number
}

const MAX_TEXTURE_PIXELS = 1024

/**
 * 将已准备好的贴图 data URL 预解码为 RGBA 像素。
 *
 * 为什么不用 `TextureUniform({ url })`：
 * 1. Cesium 对贴图加载失败会静默回退为 1×1 白图，无法感知降级；这里先解码失败即抛错 → 自动降级纯色。
 * 2. 使用 `typedArray` 路径可同步上传（`flipY: false`），与 glTF UV（v=0 为图片顶部）一致：
 *    行顺序保持图片自上而下，`getImageData` 的行 0 即贴图 v=0，无需翻转。
 */
export async function loadGeologyTexturePixels(
  url: string,
  signal?: AbortSignal,
): Promise<GeologyTexturePixels> {
  if (!url) throw new Error('贴图地址为空，无法加载贴图')
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  const image = await new Promise<HTMLImageElement>((resolve, reject) => {
    const element = new Image()
    element.decoding = 'async'
    element.crossOrigin = 'anonymous'
    const cleanup = () => {
      element.onload = null
      element.onerror = null
      signal?.removeEventListener('abort', onAbort)
    }
    const onAbort = () => {
      cleanup()
      reject(new DOMException('Aborted', 'AbortError'))
    }
    element.onload = () => {
      cleanup()
      resolve(element)
    }
    element.onerror = () => {
      cleanup()
      reject(new Error('贴图图片无法解析，请更换图片后重试'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
    element.src = url
  })
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  const naturalWidth = image.naturalWidth || image.width
  const naturalHeight = image.naturalHeight || image.height
  if (!naturalWidth || !naturalHeight) throw new Error('贴图尺寸无效，请更换图片后重试')
  const ratio = Math.min(1, MAX_TEXTURE_PIXELS / Math.max(naturalWidth, naturalHeight))
  const width = Math.max(1, Math.round(naturalWidth * ratio))
  const height = Math.max(1, Math.round(naturalHeight * ratio))
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('无法处理贴图，请刷新页面后重试')
  context.drawImage(image, 0, 0, width, height)
  const imageData = context.getImageData(0, 0, width, height)
  return { data: new Uint8Array(imageData.data), width, height }
}

/* -------------------------------------------------------------------------- */
/* 自定义着色器                                                                 */
/* -------------------------------------------------------------------------- */

export interface GeologyShaderOptions {
  color: string
  opacity: number
  roughness: number
  uvScale: number
  useTexture: boolean
  texture: GeologyTexturePixels | null
}

export interface GeologyShaderBundle {
  shader: import('cesium').CustomShader
  texture: import('cesium').TextureUniform
  translucent: boolean
}

const WHITE_PIXEL: GeologyTexturePixels = {
  data: new Uint8Array([255, 255, 255, 255]),
  width: 1,
  height: 1,
}

function createTextureUniform(
  Cesium: CesiumModule,
  pixels: GeologyTexturePixels,
): import('cesium').TextureUniform {
  return new Cesium.TextureUniform({
    typedArray: pixels.data,
    width: pixels.width,
    height: pixels.height,
    repeat: true,
  })
}

/**
 * 创建单层 CustomShader：
 * - 纯色：u_useTexture=0，u_texture 绑定 1×1 白图（始终是合法贴图）；
 * - 贴图 / 底色+花纹：调用方已通过 `prepareGeologyTextureUrl` 预合成并解码为像素；
 * - 不透明度 < 1 时强制 TRANSLUCENT，否则 OPAQUE；调用方在跨阈值时重建着色器；
 * - 着色器必须由调用方在替换 / 清理时显式 `destroy()`（释放纹理 GPU 资源）。
 */
export function createGeologyShader(
  Cesium: CesiumModule,
  options: GeologyShaderOptions,
): GeologyShaderBundle {
  const color =
    Cesium.Color.fromCssColorString(options.color) ??
    Cesium.Color.fromCssColorString('#94A3B8')
  // Cesium 的 UniformType 没有 COLOR；用 VEC4 传 sRGB 颜色，着色器内取 .rgb 再转线性
  const colorUniform = new Cesium.Cartesian4(color.red, color.green, color.blue, color.alpha)
  const opacity = clamp(Number.isFinite(options.opacity) ? options.opacity : 1, 0, 1)
  const roughness = clamp(Number.isFinite(options.roughness) ? options.roughness : 0.85, 0, 1)
  const uvScale = Number.isFinite(options.uvScale) && options.uvScale > 0 ? options.uvScale : 1
  const pixels = options.useTexture && options.texture ? options.texture : WHITE_PIXEL
  const texture = createTextureUniform(Cesium, pixels)
  const translucent = opacity < 1
  const shader = new Cesium.CustomShader({
    mode: Cesium.CustomShaderMode.REPLACE_MATERIAL,
    translucencyMode: translucent
      ? Cesium.CustomShaderTranslucencyMode.TRANSLUCENT
      : Cesium.CustomShaderTranslucencyMode.OPAQUE,
    uniforms: {
      u_color: { type: Cesium.UniformType.VEC4, value: colorUniform },
      u_texture: { type: Cesium.UniformType.SAMPLER_2D, value: texture },
      u_useTexture: { type: Cesium.UniformType.FLOAT, value: options.useTexture && options.texture ? 1 : 0 },
      u_uvScale: { type: Cesium.UniformType.FLOAT, value: uvScale },
      u_opacity: { type: Cesium.UniformType.FLOAT, value: opacity },
      u_roughness: { type: Cesium.UniformType.FLOAT, value: roughness },
    },
    fragmentShaderText: GEOLOGY_FRAGMENT_SHADER,
  })
  return { shader, texture, translucent }
}

/* -------------------------------------------------------------------------- */
/* UI / 点查类型与文案                                                          */
/* -------------------------------------------------------------------------- */

export interface GeologyStratumUi {
  /** manifest 内地层序号（用于展示 / 排序） */
  index: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  /** 当前生效颜色（规则 / 覆盖 / 兜底色） */
  color: string
  /** 当前生效填充模式（solid 模式或贴图失败降级后为 solid；期望模式见 requestedFillMode） */
  fillMode: GeologyFillMode
  /** 方案解析出的期望填充模式（贴图失败降级时仍保留，便于 UI 显示「贴图 → 已降级纯色」） */
  requestedFillMode: GeologyFillMode
  textureId: number | null
  opacity: number
  roughness: number
  uvScale: number
  visible: boolean
  /** 是否命中方案规则（false 表示兜底调色板） */
  matched: boolean
  degraded: boolean
  degradedReason: string
  loaded: boolean
  error: string
  pending: boolean
  hasModel: boolean
  ruleLabel: string
  description: string
  topElevation: number | null
  bottomElevation: number | null
  thickness: number | null
  holeCount: number | null
}

/** 地层 / 钻孔柱点查的公共字段。 */
export interface GeologyPickCommon {
  kind: 'stratum' | 'borehole'
  layerId: string | number
  layerName: string
  manifestName: string
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  description: string
  color: string
  fillMode: GeologyFillMode
  textureId: number | null
  opacity: number
  roughness: number
  matched: boolean
  degraded: boolean
  degradedReason: string
  rule: GeologyRule | null
  topElevation: number | null
  bottomElevation: number | null
  thickness: number | null
  displayMode: GeologyDisplayMode
  source: string
}

export interface GeologyStratumPickInfo extends GeologyPickCommon {
  kind: 'stratum'
  index: number
  holeCount: number | null
  loaded: boolean
}

export interface GeologyBoreholePickInfo extends GeologyPickCommon {
  kind: 'borehole'
  holeId: string
  holeName: string
  holeType: string
  lng: number | null
  lat: number | null
  elevation: number | null
  totalDepth: number | null
  layerSeq: number
  topDepth: number
  bottomDepth: number
  geologicAge: string
  genesis: string
  /** 该孔全部分层（供点查卡片展示） */
  strata: GeologyBoreholeStratum[]
}

export type GeologyPickState = GeologyStratumPickInfo | GeologyBoreholePickInfo

export interface GeologyPickModelMeta {
  geologyPick: true
  geologyStratumIndex: number
}

export function isGeologyPickModelMeta(value: unknown): value is GeologyPickModelMeta {
  return Boolean(
    value &&
      typeof value === 'object' &&
      (value as { geologyPick?: unknown }).geologyPick === true &&
      typeof (value as { geologyStratumIndex?: unknown }).geologyStratumIndex === 'number',
  )
}

/** 规则匹配说明（UI 文案）。 */
export function geologyRuleLabel(rule: GeologyRule | null | undefined): string {
  if (!rule) return '默认配色'
  if (rule.stratumCode) return `地层编码 ${rule.stratumCode}`
  if (rule.lithologyCode) return `岩性 ${rule.lithologyCode}`
  const keyword = rule.matchKeywords?.find((item) => item.trim())
  return keyword ? `关键词「${keyword}」` : '方案规则'
}

/** 读取 manifest 地层原始记录里的描述字段（宽容）。 */
export function geologyStratumDescription(raw: Record<string, unknown> | null | undefined): string {
  if (!raw) return ''
  const keys = [
    'description',
    'desc',
    'stratumDescription',
    'stratum_description',
    'lithologyDescription',
    'lithology_description',
    'remarks',
    'note',
  ]
  for (const key of keys) {
    const value = raw[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

/** 数值格式化（空值 / 非有限值显示 —）。 */
export function formatGeologyNumber(
  value: number | null | undefined,
  digits = 1,
  unit = '',
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${value.toFixed(digits)}${unit ? ` ${unit}` : ''}`
}
