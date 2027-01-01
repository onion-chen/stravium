import type { GeologyStyleConfig } from './geology'

export interface LoginRequest {
  username: string
  password: string
  challengeId: string
  nonce: string
}

export interface LoginResponse {
  accessToken: string
  expiresIn: number
}

/** POST /api/v1/auth/challenge 响应 data（动态 SHA-256 PoW 挑战，一次性消费）。 */
export interface LoginChallengeResponse {
  challengeId: string
  salt: string
  algorithm: string
  difficulty: number
  /** 有效期（秒），默认 180 */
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

/** 逻辑文件夹作用域：数据集与图层共用一套目录树，按 scope 隔离（v1.12）。 */
export type FolderScope = 'dataset' | 'layer'

/** 逻辑文件夹视图（GET /api/v1/admin/folders/tree、POST/PATCH 响应）。 */
export interface GisFolderView {
  id: number
  tenantId: number
  scope: FolderScope
  parentId: number | null
  name: string
  /** 物化路径（如 `/1/2/`），用于定位目录层级而非展示名称。 */
  path: string
  depth: number
  sortOrder: number
  /** 直属当前文件夹的数据集/图层数量。 */
  itemCount: number
  /** 当前文件夹及所有子目录的数据集/图层总数（树角标使用）。 */
  totalItemCount: number
  createdAt: string
  updatedAt: string
}

export interface GisFolderTreeNodeView extends GisFolderView {
  children: GisFolderTreeNodeView[]
}

export interface GisFolderTreeResponse {
  scope: FolderScope
  totalCount: number
  uncategorizedCount: number
  tree: GisFolderTreeNodeView[]
}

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
  /** 所属数据集文件夹 ID（null 表示未分类/根目录，v1.12）。 */
  folderId?: number | null
  folderName?: string | null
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

/** 数据集下载文件类型：raw=原始上传文件；artifact=单文件处理结果。 */
export type DatasetDownloadType = 'raw' | 'artifact'

/** 数据集下载地址响应（GET /api/v1/admin/datasets/{id}/download-url）。 */
export interface GisDatasetDownloadUrlResponse {
  /** 对象存储预签名直链，或后端代理下载地址。 */
  downloadUrl: string
  /** 清洗后的友好下载文件名（保留原扩展名）。 */
  filename: string
  /** presigned 为预签名有效期（秒），proxy 为 0。 */
  expiresInSeconds: number
  /** 仅 raw 且已知大小时返回。 */
  fileSizeBytes: number | null
  mode: 'presigned' | 'proxy'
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
  /** 所属数据集文件夹 ID（可选，缺省未分类）。 */
  folderId?: number | null
}

export type JobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'
export type JobQueue = 'light' | 'heavy'
export type JobType =
  | 'probe'
  | 'ingest_vector'
  | 'build_cog'
  | 'build_imagery_tiles'
  | 'ingest_imagery_tiles'
  | 'build_terrain'
  | 'ingest_terrain_tiles'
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
  taskName?: string | null
  jobType: string
  queue: JobQueue
  outputDir?: string | null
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

/** 新版受控样式（v1.21 / V13）：支持单一符号、分类、分级、规则渲染、面图案填充、点旋转、标注模板与栅格伪彩色。 */
export type StyleRenderMode = 'single' | 'categorized' | 'graduated' | 'rule_based'
export type PointMarkerShape = 'circle' | 'square' | 'diamond' | 'triangle' | 'star' | 'cross'
export type LineDashStyle = 'solid' | 'dash' | 'dot' | 'dash_dot' | 'long_dash'
export type FillPattern =
  | 'solid'
  | 'hatch_45'
  | 'hatch_135'
  | 'crosshatch'
  | 'horizontal'
  | 'vertical'
  | 'dots'
export type RuleFilterOperator = 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte' | 'in'
export type RasterColorizerMode = 'linear' | 'discrete' | 'exact'

export interface GisSymbolOverride {
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  strokeOpacity?: number
  dashStyle?: LineDashStyle
  pointSize?: number
  pointShape?: PointMarkerShape
  rotation?: number
  fillPattern?: FillPattern
  patternColor?: string
}

export interface GisPointStyle {
  shape?: PointMarkerShape
  /** 2–64，默认 8 */
  size?: number
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  strokeOpacity?: number
  allowOverlap?: boolean
  /** 固定旋转角度（度），范围 -360–360，默认 0 */
  rotation?: number
  /** 按属性字段动态旋转角度的字段名，可选 */
  rotationField?: string
}

export interface GisLineStyle {
  color?: string
  /** 0–20，默认 2.0 */
  width?: number
  opacity?: number
  dashStyle?: LineDashStyle
  lineCap?: 'round' | 'butt' | 'square'
  lineJoin?: 'round' | 'miter' | 'bevel'
  casingEnabled?: boolean
  casingColor?: string
  casingWidth?: number
}

export interface GisPolygonStyle {
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  strokeOpacity?: number
  strokeDashStyle?: LineDashStyle
  /** 面填充图案：solid 纯色（默认）或斜线/网格/横线/竖线/点阵 */
  fillPattern?: FillPattern
  /** 图案颜色，十六进制，默认跟随面边界颜色 */
  patternColor?: string
  /** 图案间距（像素），范围 4–32，默认 10 */
  patternSpacing?: number
  /** 图案线宽或点半径（像素），范围 0.5–6，默认 1.2 */
  patternStrokeWidth?: number
}

export interface GisLabelStyle {
  enabled?: boolean
  field?: string
  color?: string
  opacity?: number
  /** 8–48，默认 12 */
  size?: number
  haloColor?: string
  /** 0–8，默认 1.5 */
  haloRadius?: number
  placement?: 'point' | 'line' | 'interior'
  /** -50–50，默认 0 */
  offsetX?: number
  /** -50–50，默认 0 */
  offsetY?: number
  allowOverlap?: boolean
  /** 0–200，默认 10 */
  minDistance?: number
  /** 0–22，可选 */
  minZoom?: number
  /** 0–22，可选 */
  maxZoom?: number
  /** 标注拼接模板，使用 {字段名} 占位，最长 120 字 */
  template?: string
  /** 自动换行宽度（像素），0 表示不换行，范围 0–400，默认 0 */
  wrapWidth?: number
  /** 字符间距（像素），范围 0–20，默认 0 */
  characterSpacing?: number
  /** 沿线标注重复间距（像素），0 表示不重复，范围 0–1000，默认 0 */
  repeatDistance?: number
  /** 标注旋转角度（度），范围 -360–360，默认 0 */
  rotation?: number
}

export interface GisCategorizedItem {
  value: string | number | boolean
  label?: string
  symbol?: GisSymbolOverride
}

export interface GisCategorizedStyle {
  field: string
  /** ≤100 项 */
  items: GisCategorizedItem[]
  showOther?: boolean
  otherLabel?: string
  otherSymbol?: GisSymbolOverride
}

export interface GisGraduatedBreak {
  min?: number | null
  max?: number | null
  label?: string
  symbol?: GisSymbolOverride
}

export interface GisGraduatedStyle {
  field: string
  method?: 'equal_interval' | 'quantile' | 'manual'
  colorRamp?: string
  /** ≤32 项 */
  breaks: GisGraduatedBreak[]
  showOther?: boolean
  otherLabel?: string
  otherSymbol?: GisSymbolOverride
}

export interface GisStyleRule {
  name?: string
  enabled?: boolean
  filterField?: string
  filterOperator?: RuleFilterOperator
  filterValue?: string | number | boolean | Array<string | number | boolean>
  minZoom?: number | null
  maxZoom?: number | null
  symbol?: GisSymbolOverride
}

export interface GisRuleBasedStyle {
  /** ≤64 条，按顺序首次命中生效 */
  rules: GisStyleRule[]
  showOther?: boolean
  otherLabel?: string
  otherSymbol?: GisSymbolOverride
}

export interface GisRasterColorStop {
  value: number
  color: string
  opacity?: number
  label?: string
}

export interface GisRasterColorizer {
  mode?: RasterColorizerMode
  defaultColor?: string
  defaultOpacity?: number
  /** 2–64 项，value 严格递增 */
  stops: GisRasterColorStop[]
}

export interface GisRasterStyle {
  opacity?: number
  scaling?: 'near' | 'bilinear' | 'lanczos'
  colorizer?: GisRasterColorizer
}

export interface GisStyleConfig {
  // 保留顶层 6 个扁平字段向后兼容旧版配置；优先读取下方结构化分组
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  labelField?: string
  labelColor?: string

  renderMode?: StyleRenderMode
  point?: GisPointStyle
  line?: GisLineStyle
  polygon?: GisPolygonStyle
  label?: GisLabelStyle
  categorized?: GisCategorizedStyle
  graduated?: GisGraduatedStyle
  ruleBased?: GisRuleBasedStyle
  raster?: GisRasterStyle
}

export type WhiteModelColorMode = 'solid' | 'height_ramp'

export interface WhiteModelHeightStop {
  height: number
  color: string
}

/** 三维白模（3D Tiles）图层样式配置：单色或按高度色带。 */
export interface GisWhiteModelStyleConfig {
  colorMode: WhiteModelColorMode
  solidColor: string
  heightField: string | null
  heightScale: number
  colorRamp: string
  reverseRamp: boolean
  stops: WhiteModelHeightStop[]
  defaultColor: string
  opacity: number
}

/** 单个自动图例项（GET /api/v1/admin/layers/{id}/legend）。 */
export interface GisLayerLegendItem {
  label: string
  geometryHint: 'polygon' | 'line' | 'point' | 'raster' | string
  fillColor: string | null
  fillOpacity: number | null
  strokeColor: string | null
  strokeWidth: number | null
  dashStyle: LineDashStyle | string | null
  pointShape: PointMarkerShape | string | null
  pointSize: number | null
  fillPattern: FillPattern | string | null
  min: number | null
  max: number | null
}

/** 图层自动图例视图（GET /api/v1/admin/layers/{id}/legend）。 */
export interface GisLayerLegendView {
  layerId: number
  slug: string
  name: string
  styleVersion: number
  renderMode: StyleRenderMode | 'raster' | string
  field: string | null
  items: GisLayerLegendItem[]
}

export type StyleTemplateCategory = 'vector' | 'imagery'
export type StyleTemplateGeometryType = 'point' | 'line' | 'polygon' | 'raster' | 'mixed'

/** 样式模板视图（GET /api/v1/admin/style-templates）。 */
export interface GisStyleTemplateView {
  id: number
  tenantId: number
  name: string
  description: string | null
  category: StyleTemplateCategory | string
  geometryType: StyleTemplateGeometryType | string
  styleJson: string
  isBuiltin: boolean
  createdAt: string
  updatedAt: string
}

/** 保存或更新样式模板请求体。 */
export interface GisStyleTemplateSaveRequest {
  name: string
  description?: string
  category: StyleTemplateCategory
  geometryType: StyleTemplateGeometryType
  style: GisStyleConfig
}

/** 旧名称兼容别名（v1.21 起统一使用 GisStyleConfig）。 */
export type LayerStyle = GisStyleConfig

/** 数据集字段统计（GET /api/v1/admin/datasets/{id}/field-stats），用于一键分类与自动分级。 */
export interface GisDatasetFieldStatsValue {
  value: string | number | boolean
  count: number
}

export interface GisDatasetFieldStatsView {
  datasetId: number
  field: string
  dataType: 'string' | 'number' | 'boolean'
  totalCount: number
  nullCount: number
  distinctCount: number
  truncated: boolean
  distinctValues: GisDatasetFieldStatsValue[]
  min: number | null
  max: number | null
  avg: number | null
  equalIntervalBreaks: number[]
  quantileBreaks: number[]
}

export interface GisLayer {
  id: number
  tenantId: number
  /** 所属图层文件夹 ID（null 表示未分类/根目录，v1.12）。 */
  folderId?: number | null
  folderName?: string | null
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
  style?: GisStyleConfig
  /** 地质模型图层样式（仅 serviceType = geology_model；写入 style_json，跳过 Mapnik XML） */
  geologyStyle?: GeologyStyleConfig
  /** 三维白模图层样式（仅 serviceType = 3dtiles；写入 style_json，跳过 Mapnik XML） */
  whiteModelStyle?: GisWhiteModelStyleConfig
  /** 所属图层文件夹 ID（创建缺省未分类；更新不传保持原目录，传 0 移回根目录） */
  folderId?: number | null
}

/**
 * 控制台内置「图层预览」专用图层视图（GET /api/v1/admin/layers/preview，Bearer）。
 * 返回全部已启用的公开/私有图层，并直接携带预览所需的 `styleJson` 与逻辑目录信息。
 */
export interface GisLayerPreview {
  id: number
  datasetId: number
  slug: string
  name: string
  category: AssetCategory
  serviceType: ServiceType
  /** 发布的服务协议/标准版本（如 WMS 1.3.0 / WFS 2.0.0） */
  serviceVersion: string
  visibility: LayerVisibility
  enabled: boolean
  bbox: BboxTuple | null
  centerLng: number | null
  centerLat: number | null
  centerAlt: number | null
  styleVersion: number
  /** 受控样式原始配置 JSON 字符串；控制台内直接消费，不再二次拉取图层详情 */
  styleJson: string | null
  minZoom: number
  maxZoom: number
  serviceUrl: string
  /** 服务类型兼容的预览引擎（控制面下发，优先于本地兼容矩阵） */
  supportedEngines: PreviewEngine[]
  /** 所属图层逻辑文件夹 ID；null / 0 表示未分类 */
  folderId: number | null
  folderName: string | null
}

export interface GisApiKey {
  id: number
  name: string
  keyPrefix: string
  scopes: string
  expiresAt: string | null
  revoked: boolean
  /** 是否可访问全部已发布服务（含后续新增）。 */
  allLayers: boolean
  /** 指定授权时直接勾选的服务 ID；allLayers=true 时为空。 */
  layerIds: number[]
  /** 指定授权时勾选的图层逻辑文件夹 ID（含其下现有及后续新增服务）；allLayers=true 时为空。 */
  folderIds: number[]
  /** 当前授权范围实际覆盖的已发布服务数（文件夹按子树展开并去重）。 */
  authorizedLayerCount: number
  createdAt: string
  updatedAt?: string
}

export interface CreateApiKeyRequest {
  name: string
  scopes?: string
  expiresAt?: string | null
  allLayers: boolean
  layerIds: number[]
  folderIds: number[]
}

export interface UpdateApiKeyRequest {
  name: string
  scopes?: string
  expiresAt?: string | null
  allLayers: boolean
  layerIds: number[]
  folderIds: number[]
}

export interface CreateApiKeyResponse {
  id: number
  name: string
  keyPrefix: string
  plainKey: string
  scopes: string
  expiresAt: string | null
  allLayers: boolean
  layerIds: number[]
  folderIds: number[]
  createdAt: string
}

/** 授权树中的单个已发布数据服务。 */
export interface ApiKeyServiceItem {
  id: number
  slug: string
  name: string
  serviceType: ServiceType | string
  visibility: 'public' | 'private' | string
  enabled: boolean
  folderId: number | null
}

/** 授权树中的图层逻辑文件夹节点（含直属服务与子文件夹）。 */
export interface ApiKeyServiceFolderNode {
  id: number
  parentId: number | null
  name: string
  path: string
  depth: number
  sortOrder: number
  layers: ApiKeyServiceItem[]
  children: ApiKeyServiceFolderNode[]
}

/** GET /api/v1/admin/api-keys/service-tree：授权勾选所需的已发布服务目录树。 */
export interface ApiKeyServiceTreeResponse {
  totalLayerCount: number
  folders: ApiKeyServiceFolderNode[]
  uncategorizedLayers: ApiKeyServiceItem[]
}
