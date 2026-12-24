import type { GeologyStyleConfig } from './geology'

export interface LoginRequest {
  username: string
  password: string
  captchaId: string
  captchaCode: string
}

export interface LoginResponse {
  accessToken: string
  expiresIn: number
}

/** GET /api/v1/auth/captcha 响应 data（图形验证码一次性消费，有效期默认 300 秒）。 */
export interface CaptchaResponse {
  captchaId: string
  /** data:image/svg+xml;base64,... */
  imageDataUrl: string
  /** 有效期（秒），默认 300 */
  expiresIn: number
}

export interface AdminUser {
  id: number
  username: string
  role: string
}

export type AssetCategory =
  | 'vector'
  | 'imagery'
  | 'terrain'
  | 'model_3d'
  | 'gravity_field'
  | 'geology'
export type DatasetStatus = 'processing' | 'ready' | 'failed'
export type ServiceType =
  | 'wms_wmts'
  | 'wfs'
  | 'mvt'
  | 'terrain'
  | '3dtiles'
  | 'three_model'
  | 'gravity_field'
  | 'geology_model'
/** 三引擎预览工作台的引擎标识（v1.6 起；v1.8 兼容矩阵 / v1.10 地质模型共用）。 */
export type PreviewEngine = 'openlayers' | 'cesium' | 'three'
export type BboxTuple = [number, number, number, number]

/** 标准坐标系目录项（GET /api/v1/admin/crs）。 */
export interface CrsOption {
  srid: number
  code: string
  name: string
  englishName: string
  type: 'geographic' | 'projected'
  group: string
  groupLabel: string
  unit: 'degree' | 'metre'
  zone: string | null
  areaOfUse: string
  recommended: boolean
}

export interface GisDataset {
  id: number
  tenantId: number
  /** 派生源数据集 ID（clip / buffer 产物溯源，V2） */
  sourceDatasetId: number | null
  name: string
  category: AssetCategory
  rawKey: string
  /** 原始上传文件字节数（V2） */
  fileSizeBytes: number | null
  artifactKey: string | null
  tableName: string | null
  srid: number | null
  /** 标准坐标系中文全称（缺省回退 `EPSG:${srid}`） */
  crsName?: string | null
  bbox: BboxTuple | null
  centerLng: number | null
  centerLat: number | null
  centerAlt: number | null
  metaJson: string
  status: DatasetStatus
  createdAt: string
  updatedAt: string
}

export interface PresignRequest {
  filename: string
  contentType?: string
}

export interface PresignResponse {
  rawKey: string
  uploadUrl: string
  expiresInSeconds: number
}

export interface CreateDatasetRequest {
  name: string
  category: AssetCategory
  rawKey: string
}

export type JobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'
export type JobQueue = 'light' | 'heavy'
export type JobType =
  | 'probe'
  | 'ingest_vector'
  | 'build_cog'
  | 'build_imagery_tiles'
  | 'build_terrain'
  | 'package_3dtiles'
  | 'extrude_3dtiles'
  | 'convert_model_3d'
  | 'ingest_three_model'
  | 'ingest_gravity_field'
  | 'build_geology_model'
  | 'reproject'
  | 'simplify'
  | 'contour'
  | 'clip'
  | 'buffer'

export interface GisJob {
  id: number
  datasetId: number | null
  jobType: string
  queue: JobQueue
  paramsJson: string
  status: JobStatus
  progress: number
  workerId: string | null
  leaseUntil: string | null
  retryCount: number
  errorMessage: string | null
  traceId: string | null
  /** 可选幂等键（V2） */
  idempotencyKey: string | null
  /** 首次开始执行时间（V2） */
  startedAt: string | null
  /** 终态完成时间（V2） */
  finishedAt: string | null
  createdAt: string
  updatedAt: string
}

export interface CreateJobRequest {
  datasetId: number
  jobType: JobType
  params?: Record<string, unknown>
}

export type LayerVisibility = 'public' | 'private'

export interface LayerStyle {
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  labelField?: string
  labelColor?: string
}

export interface GisLayer {
  id: number
  tenantId: number
  datasetId: number
  slug: string
  name: string
  serviceType: ServiceType
  /** 发布的服务协议/标准版本（V4，如 WMS 1.3.0/1.1.1、WFS 2.0.0/1.1.0） */
  serviceVersion: string
  styleKey: string | null
  /** 受控样式原始配置 JSON 字符串（V2，供编辑回显） */
  styleJson: string | null
  styleVersion: number
  /** 服务类型兼容的预览引擎（控制面下发，优先于本地矩阵） */
  supportedEngines?: PreviewEngine[]
  visibility: LayerVisibility
  minZoom: number
  maxZoom: number
  enabled: boolean
  createdAt: string
  updatedAt: string
}

export interface SaveLayerRequest {
  datasetId: number
  slug: string
  name: string
  serviceType: ServiceType
  /** 可选，不传时后端按 serviceType 取默认版本（V4） */
  serviceVersion?: string
  visibility?: LayerVisibility
  minZoom?: number
  maxZoom?: number
  enabled?: boolean
  style?: LayerStyle
  /** 地质模型图层样式（仅 serviceType = geology_model；写入 style_json，跳过 Mapnik XML） */
  geologyStyle?: GeologyStyleConfig
}

export interface OpenGisLayer {
  id: number
  slug: string
  name: string
  category: AssetCategory
  serviceType: ServiceType
  /** 发布的服务协议/标准版本（V4） */
  serviceVersion: string
  bbox: BboxTuple | null
  centerLng: number | null
  centerLat: number | null
  centerAlt: number | null
  styleVersion: number
  /** 公开视图可选携带的样式 JSON（地质图层渲染用于读取 schemeId/displayMode/overrides） */
  styleJson?: string | null
  /** 服务类型兼容的预览引擎（控制面下发，优先于本地矩阵） */
  supportedEngines?: PreviewEngine[]
  minZoom: number
  maxZoom: number
  serviceUrl: string
}

export interface GisApiKey {
  id: number
  name: string
  keyPrefix: string
  scopes: string
  expiresAt: string | null
  revoked: boolean
  createdAt: string
}

export interface CreateApiKeyRequest {
  name: string
  scopes?: string
  expiresAt?: string | null
}

export interface CreateApiKeyResponse {
  id: number
  name: string
  keyPrefix: string
  plainKey: string
  scopes: string
  expiresAt: string | null
  createdAt: string
}
