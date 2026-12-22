import type { BboxTuple } from '@/types/domain'

/** 地质配色方案单条规则的填充模式（v1.10）。 */
export type GeologyFillMode = 'solid' | 'texture' | 'tinted_texture'
/** 地质贴图类型：成品彩色贴图 / 灰度或透明花纹蒙版。 */
export type GeologyTextureType = 'color_texture' | 'pattern_mask'
/** 建模插值算法。 */
export type GeologyInterpolation = 'kriging' | 'rbf' | 'idw'
/** 钻孔模板格式。 */
export type GeologyTemplateFormat = 'zip' | 'xlsx' | 'csv'
/** 图层 style_json 的全局显示模式。 */
export type GeologyDisplayMode = 'scheme' | 'solid'

/**
 * 地质配色方案单条规则（与 `gis_geology_schemes.rules_json`、后端
 * `GisGeologySchemeRule` 对齐；匹配优先级：stratumCode → lithologyCode → matchKeywords → 兜底色）。
 */
export interface GeologyRule {
  stratumCode: string | null
  lithologyCode: string | null
  matchKeywords: string[]
  fillMode: GeologyFillMode
  /** 必填；同时作为纯色填充、图例色、tinted_texture 底色与贴图失败兜底色。 */
  color: string
  textureId: number | null
  uvScale: number
  opacity: number
  roughness: number
}

/** 地质贴图素材（`GET /api/v1/admin/geology/textures`）。 */
export interface GeologyTexture {
  id: number
  tenantId?: number | null
  code: string
  name: string
  lithologyCode: string
  isBuiltin: boolean
  textureType: GeologyTextureType
  objectKey: string | null
  /** 后端按 `mapBaseUrl + /styles/{objectKey}` 生成的预览地址。 */
  previewUrl: string | null
  /** 内置花纹 SVG 片段（无二进制文件时使用）。 */
  svgPattern: string | null
  defaultUvScale: number
  createdAt?: string | null
}

/** 地质配色与贴图方案。 */
export interface GeologyScheme {
  id: number
  tenantId?: number | null
  name: string
  description: string
  isBuiltin: boolean
  isDefault: boolean
  rules: GeologyRule[]
  createdAt?: string | null
  updatedAt?: string | null
}

/** 创建/更新配色方案请求体（`GisGeologySchemeSaveRequest`）。 */
export interface GeologySchemePayload {
  name: string
  description: string
  isDefault: boolean
  rules: GeologyRule[]
}

/** 单层样式覆盖（`gis_layers.style_json.layerOverrides[stratumCode]`）。 */
export interface GeologyLayerOverride {
  fillMode?: GeologyFillMode | null
  color?: string | null
  textureId?: number | null
  uvScale?: number | null
  opacity?: number | null
  visible?: boolean | null
}

/** 地质图层 style_json 结构。 */
export interface GeologyStyleConfig {
  schemeId: number | null
  displayMode: GeologyDisplayMode
  verticalExaggeration: number
  layerOverrides: Record<string, GeologyLayerOverride>
}

/** 创建贴图时的表单载荷（multipart）。 */
export interface GeologyTextureCreatePayload {
  code: string
  name: string
  lithologyCode: string
  textureType: GeologyTextureType
  defaultUvScale?: number
  svgPattern?: string
  file?: File | null
}

/** 更新贴图元数据请求体（`GisGeologyTextureUpdateRequest`）。 */
export interface GeologyTextureUpdatePayload {
  name?: string
  lithologyCode?: string
  textureType?: GeologyTextureType
  defaultUvScale?: number
  svgPattern?: string
}

/** 质检单条错误 / 告警（`GeologyValidationIssue`）。 */
export interface GeologyValidationIssue {
  code: string
  table: string
  row: number | null
  holeId: string
  field: string
  message: string
}

/** 质检地层摘要（`GeologyStratumSummary`）。 */
export interface GeologyStratumSummary {
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  occurrenceCount: number
  boreholeCount: number
  avgThickness: number
  minTopDepth: number
  maxBottomDepth: number
}

/** `POST /api/v1/admin/geology/validate` 响应（`GeologyValidateView`）。 */
export interface GeologyValidateResult {
  valid: boolean
  srid: number | null
  crsName: string
  sourceFormat: string
  boreholeCount: number
  strataRowCount: number
  stratumCount: number
  minX: number | null
  minY: number | null
  maxX: number | null
  maxY: number | null
  minElevation: number | null
  maxElevation: number | null
  maxDepth: number | null
  errors: GeologyValidationIssue[]
  warnings: GeologyValidationIssue[]
  strataSummary: GeologyStratumSummary[]
  /** 原始响应（宽容解析时保留，便于调试）。 */
  raw?: unknown
}

/* -------------------------------------------------------------------------- */
/* 三维产物：manifest.json / boreholes.json（与 gis-processor 约定，宽容解析）   */
/* -------------------------------------------------------------------------- */

/** 地理锚点（WGS84，度为单位的经纬度与米制高程）。 */
export interface GeologyOrigin {
  lng: number
  lat: number
  alt: number
}

/** Local ENU 包围盒（glTF 2.0 Y-up：+X East, +Y Up, -Z North）。 */
export interface GeologyEnuBbox {
  minX: number
  maxX: number
  minY: number
  maxY: number
  minZ: number
  maxZ: number
}

/** manifest.strata[] 单层信息（归一化后）。 */
export interface GeologyManifestStratum {
  index: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  /** 原始相对路径（如 `strata/0_Q4ml.glb`）。 */
  glbPath: string
  /** 基于 manifest URL 解析后的 GLB 地址。 */
  glbUrl: string
  averageThickness: number | null
  topElevation: number | null
  bottomElevation: number | null
  holeCount: number | null
  raw: Record<string, unknown>
}

/** 归一化后的 manifest.json。 */
export interface GeologyManifest {
  schemaVersion: string
  name: string
  origin: GeologyOrigin
  /** manifest 是否显式给出有效 origin（缺失时组件可回退 layer.centerLng/Lat/Alt）。 */
  originValid: boolean
  bboxWgs84: BboxTuple | null
  bboxEnu: GeologyEnuBbox | null
  elevationRange: [number, number] | null
  strata: GeologyManifestStratum[]
  params: Record<string, unknown>
  grid: Record<string, unknown> | null
  raw: Record<string, unknown>
}

/** 单孔分层明细（归一化后）。 */
export interface GeologyBoreholeStratum {
  layerSeq: number
  stratumCode: string
  stratumName: string
  lithologyCode: string | null
  topDepth: number
  bottomDepth: number
  thickness: number
  topElevation: number | null
  bottomElevation: number | null
  geologicAge: string
  genesis: string
  description: string
  raw: Record<string, unknown>
}

/** 归一化后的单孔数据；`local` 为 glTF 2.0 Y-up 局部坐标（+X East, +Y Up, -Z North）。 */
export interface GeologyBorehole {
  holeId: string
  holeName: string
  holeType: string
  lng: number | null
  lat: number | null
  elevation: number | null
  totalDepth: number | null
  local: { x: number; y: number; z: number }
  strata: GeologyBoreholeStratum[]
  survey: unknown[]
  raw: Record<string, unknown>
}

/** 归一化后的 boreholes.json。 */
export interface GeologyBoreholesData {
  origin: GeologyOrigin | null
  boreholes: GeologyBorehole[]
  raw: unknown
}

/** 渲染时单层最终生效的样式。 */
export interface GeologyResolvedStratumStyle {
  /** 方案规则或兜底调色板给出的基础色。 */
  color: string
  fillMode: GeologyFillMode
  textureId: number | null
  /** 已解析的贴图对象（可能为空）。 */
  texture: GeologyTexture | null
  uvScale: number
  opacity: number
  roughness: number
  visible: boolean
  /** 是否命中方案规则（false 表示走兜底色）。 */
  matched: boolean
  /** 贴图配置缺失 / 加载失败导致降级为纯色。 */
  degraded: boolean
  /** 降级原因（用于 UI 提示）。 */
  degradedReason: string
  /** 命中的规则（若有）。 */
  rule: GeologyRule | null
  override: GeologyLayerOverride | null
}
