# 前端接口契约（`apps/console-web`）

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.23 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `apps/console-web`（对接 `services/console-server` `V1`–`V13` 及 `services/map-server`） |
| 对应控制面 | `services/console-server`（`V1`–`V13`：含 V12 目录表拆分、V13 样式扩展与模板库/自动图例、`overview`、`crs`、登录动态安全挑战（PoW）、预切片 ZIP 分流、`supportedEngines`、地质模型/配色贴图、API Key 授权与统一数据工坊 6 组 17 类单职责工具） |
| 活跃待办 | 仅在 [TASKS.md](../TASKS.md) 维护（本文档只存稳定接口与协议真源，不堆放任务清单） |

## 1. 工程与联调约定

- **技术栈**：Vue 3.5 + TypeScript 5.7 + Vite 6 + Pinia + Vue Router 4 + Naive UI + Tailwind CSS + Axios + OpenLayers（`ol`）+ CesiumJS + Three.js。
- **反向代理前缀**：`/api/v1/**` → `gis-console-server`（`127.0.0.1:8081`）；`/tiles/**`、`/ogc/**`、`/mvt/**`、`/terrain/**`、`/3dtiles/**`、`/models/**`、`/gravity/**`、`/geology/**`、`/styles/**` → `gis-map-server`（`127.0.0.1:8082`）。
- **禁止调用**：`GET /internal/auth/check-layer` 仅供网关 `auth_request` 调用，前端禁止直接调用。
- **本机端口**：前端 `5173`｜控制面 `8081`｜出图面 `8082`｜计算面探针 `9090`（容器：PG `5432`、RustFS `9000`/`9001`、Redis `6379`、RabbitMQ `5672`/`15672`、Gitea `3000`/`2222`）。

## 2. 统一响应、鉴权与错误码

- **统一响应**：`ApiResponse<T> = { code: number; message: string; data: T; traceId: string }`；`code === 0` 表示成功。
- **鉴权与追踪**：除 `/api/v1/auth/challenge`、`/api/v1/auth/login`、`/api/v1/open/layers`、`/api/v1/open/catalog`、`/api/v1/ping` 外携带 `Authorization: Bearer <accessToken>`；其中 `/api/v1/open/catalog` 必须携带 `X-API-Key`；可选 `X-Trace-Id`（须匹配 `^[A-Za-z0-9._-]{1,64}$`）。
- **统一分页**：请求 `page`（≥1，默认 1）、`size`（1–100，默认 10）；响应 `PageResult<T> = { list: T[]; total: number; page: number; size: number }`。

| 业务码 | HTTP | 语义与处理 |
|---|---|---|
| `0` | 200 | 成功 |
| `40001` | 400 | 参数或状态校验失败（展示 `message`） |
| `40101` | 401 | 未认证/令牌失效（清理令牌跳 `/login`） |
| `40301` | 403 | 无权限 |
| `40401` | 404 | 资源不存在 |
| `40901` | 409 | 唯一键冲突（如 `slug` 重复） |
| `41301` | 413 | 上传超过 100MB |
| `41501` | 415 | 媒体类型不支持 |
| `42901` | 429 | 登录尝试过多或账号暂时锁定（携带剩余等待时间，前端禁用提交并倒计时）；挑战接口频率过高也返回该码 |
| `50000` | 500 | 系统错误（附 `traceId`） |

## 3. 后端接口契约明细

### 3.1 探针与鉴权

| 方法 | 路径 | 鉴权 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|---|
| `GET` | `/api/v1/ping` | 匿名 | 无 | `PingStatusView` |
| `POST` | `/api/v1/auth/challenge` | 匿名 | `{ username? }`（可选，用于评估挑战难度） | `LoginChallengeResponse`（一次性动态 SHA-256 安全挑战） |
| `POST` | `/api/v1/auth/login` | 匿名 | `{ username, password, challengeId, nonce }` | `{ accessToken: string, expiresIn: number }` |
| `GET` | `/api/v1/auth/me` | Bearer | 无 | `{ id: number, username: string, role: string }` |

```ts
interface LoginChallengeResponse {
  challengeId: string
  salt: string
  algorithm: string // 当前固定为 SHA-256
  difficulty: number // 要求的摘要前导零比特数，默认 14，连续失败后会提高
  expiresIn: number // 秒，默认 180
}
interface ServiceHealthStatus {
  online: boolean
  status: 'up' | 'down'
  latencyMs: number
  error: string | null
}
interface PingStatusView {
  pong: true
  services: { console: ServiceHealthStatus; gdal: ServiceHealthStatus; mapnik: ServiceHealthStatus }
}
```

> **登录安全校验说明**：登录前先调用 `POST /api/v1/auth/challenge` 获取一次性挑战，在本地寻找 `nonce`，使 `SHA-256(salt + ":" + nonce)` 的摘要前导零比特数不少于 `difficulty`，再把 `challengeId` 与 `nonce` 随账号口令提交 `/api/v1/auth/login`。挑战默认 3 分钟有效且**一次性消费**，无论登录成功、口令错误还是校验失败，下次登录都需要重新获取；挑战错误/过期/缺失返回 HTTP 400 + 业务码 `40001`。挑战接口按 IP 限流（默认每分钟 20 次），返回 HTTP 429 + 业务码 `42901`。登录口令错误返回 HTTP 401 + `40101`；登录失败按 IP（默认每分钟 5 次）与账号双维度统计，触发限制后返回 HTTP 429 + `42901`，`message` 中带剩余等待时间（分钟或秒），前端禁用提交并倒计时。前端优先使用浏览器 WebCrypto 计算摘要，非安全上下文自动回退纯 JS SHA-256。

### 3.2 数据集管理（`/api/v1/admin/datasets`，Bearer）

支持 6 类资产 `category`：`vector`（矢量数据）、`imagery`（栅格数据；原始 GeoTIFF/影像或预切片 `.zip`）、`terrain`（地形数据；原始 DEM/GeoTIFF 或预切片 `.zip`）、`model_3d`（三维模型，含 3D Tiles 与单体模型）、`gravity_field`（重力数据）、`geology`（地质模型，行业规范钻孔数据）。

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/datasets` | `page`, `size`, `category?`, `status?`, `q?`, `folderId?`（`0`=未分类）, `includeSubfolders?`(默认 `false`) | `PageResult<GisDatasetView>` |
| `GET` | `/api/v1/admin/datasets/{id}` | Path：`id` | `GisDatasetView` |
| `POST` | `/api/v1/admin/datasets` | `{ name, category, rawKey, folderId? }`（预签名直传后登记） | `GisDatasetView` |
| `PATCH` | `/api/v1/admin/datasets/{id}` | `{ name?, folderId?, moveToRoot? }`（`moveToRoot=true` 或 `folderId=0` 移回根目录） | `GisDatasetView` |
| `POST` | `/api/v1/admin/datasets/move` | `{ ids: number[], folderId?: number \| null }`（`null`/`0`=根目录） | `{ moved: number }` |
| `POST` | `/api/v1/admin/datasets/upload` | `multipart/form-data`：`name`, `category`, `file`（≤100MB）, `folderId?` | `GisDatasetView` |
| `POST` | `/api/v1/admin/datasets/presign` | `{ filename, contentType? }` | `{ rawKey, uploadUrl, expiresInSeconds }`（`local` 返回 `40001`；`uploadUrl` 按 `S3_PUBLIC_ENDPOINT` 生成，未配置时回退 `S3_ENDPOINT`，主机须浏览器可达且对象存储允许控制台源站 CORS） |
| `GET` | `/api/v1/admin/datasets/{id}/download-url` | Path：`id`；Query：`type?`（`raw` 默认 \| `artifact`） | `GisDatasetDownloadUrlResponse` |
| `GET` | `/api/v1/admin/datasets/{id}/download` | Path：`id`；Query：`type?`（`raw` 默认 \| `artifact`） | 文件二进制流（`Content-Disposition: attachment`） |
| `GET` | `/api/v1/admin/datasets/{id}/field-stats` | Path：`id`；Query：`field`（必填）、`mode?`（`auto` 默认 \| `distinct` \| `range`）、`classes?`（2–20，默认 5）、`limit?`（1–100，默认 20） | `GisDatasetFieldStatsView`（仅已就绪矢量数据集；用于一键分类与自动分级） |
| `DELETE` | `/api/v1/admin/datasets/{id}` | Path：`id` | `null` |

```ts
interface GisDatasetFieldStatsView {
  datasetId: number
  field: string
  dataType: 'string' | 'number' | 'boolean'
  totalCount: number
  nullCount: number
  distinctCount: number
  truncated: boolean
  distinctValues: Array<{ value: string | number | boolean; count: number }>
  min: number | null
  max: number | null
  avg: number | null
  equalIntervalBreaks: number[] // 长度为 classes + 1
  quantileBreaks: number[]      // 长度为 classes + 1
}
```

```ts
interface GisDatasetDownloadUrlResponse {
  downloadUrl: string // presigned 为 S3 15 分钟预签名 GET 直链；proxy 为 /api/v1/admin/datasets/{id}/download?type=...
  filename: string // 清洗后的友好下载文件名（保留原扩展名）
  expiresInSeconds: number // presigned 为 900，proxy 为 0
  fileSizeBytes: number | null // 仅 raw 且已知大小时返回
  mode: 'presigned' | 'proxy'
}
```

**前端下载流程**：列表操作列与详情抽屉均提供「下载」（默认原始文件；`artifactKey` 为单文件产物时下拉可选「下载原始文件 / 下载处理结果」）。优先调用 `/download-url`：`presigned` 直链会先以 `Range: bytes=0-0` 探活（5s 超时、不带 Authorization），可访问才触发浏览器直链下载；`proxy`、直链无效/不可达（403/404/超时/CORS 失败）或地址接口网络/5xx 异常时，回退 `/download` 流式 Blob 并按 `filename` 保存。`download-url` 明确返回 4xx 时直接提示后端错误、不再回退；Blob 错误响应中的 JSON 信封同样解析后端中文 `message`。

```ts
interface GisDatasetView {
  id: number
  tenantId: number
  folderId: number | null
  folderName: string | null
  sourceDatasetId: number | null
  name: string
  category: 'vector' | 'imagery' | 'terrain' | 'model_3d' | 'gravity_field' | 'geology'
  rawKey: string
  fileSizeBytes: number | null
  artifactKey: string | null
  tableName: string | null
  srid: number | null
  crsName: string | null // 按 EPSG/GB/T 22021 解析的标准中文全称（未知回退 EPSG:{srid}）
  bbox: [number, number, number, number] | null
  centerLng: number | null
  centerLat: number | null
  centerAlt: number | null
  metaJson: string
  status: 'processing' | 'ready' | 'failed'
  createdAt: string
  updatedAt: string
}
```

**上传自动投递规则**：控制面在创建/上传同一事务自动投递任务——`vector` → `ingest_vector`、`imagery` → `.zip` 走 `ingest_imagery_tiles` 其余 `build_cog`、`terrain` → `.zip` 走 `ingest_terrain_tiles` 其余 `build_terrain`、`model_3d` → `.glb/.gltf/.obj/.fbx/.stl/.ply` 走 `ingest_three_model` 其余 `package_3dtiles`、`gravity_field` → `ingest_gravity_field`、`geology` → `probe`（元数据探测；建模需由向导/任务中心显式提交 `build_geology_model`）。

**上传弹窗约定**：`imagery` / `terrain` 的文件选择器均接受 `.zip`，提示区说明原始数据与预切片瓦片包两种来源（栅格数据：原始影像或按 `z/x/y` 目录存放 `png/webp/jpg` 的瓦片 `.zip`；地形数据：原始 DEM 或包含 `layer.json` 与 `.terrain` / Terrain-RGB 瓦片的 `.zip`）。选择文件后按后缀动态提示预计自动投递任务（`.zip` 显示 `ingest_imagery_tiles` / `ingest_terrain_tiles`）。`ingest_imagery_tiles` 与 `ingest_terrain_tiles` 需在任务中心筛选、任务列表与详情中展示中文名称。

### 3.3 异步任务编排（`/api/v1/admin/jobs`，Bearer）

**算子白名单（18 个）**：`probe`（`light` 队列），其余 17 个均走 `heavy` 队列：`ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer`。

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/jobs` | `page`, `size`, `status?`, `queue?`, `datasetId?`, `jobType?`, `keyword?`（按任务名称、关联数据集名称或任务 ID 模糊搜索） | `PageResult<GisJobView>` |
| `GET` | `/api/v1/admin/jobs/{id}` | Path：`id` | `GisJobView` |
| `POST` | `/api/v1/admin/jobs` | `{ datasetId, jobType, params?: Record<string, any> }` | `GisJobView` |
| `POST` | `/api/v1/admin/jobs/{id}/retry` | 仅 `failed` / `canceled` | `GisJobView` |
| `POST` | `/api/v1/admin/jobs/{id}/cancel` | 仅 `pending` / `running` | `GisJobView` |

```ts
interface GisJobView {
  id: number; datasetId: number | null; taskName: string | null; jobType: string; queue: 'light' | 'heavy'
  outputDir: string | null
  paramsJson: string; status: 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'
  progress: number; workerId: string | null; leaseUntil: string | null
  retryCount: number; errorMessage: string | null; traceId: string | null
  idempotencyKey: string | null; startedAt: string | null; finishedAt: string | null
  createdAt: string; updatedAt: string
}
```

> `taskName` 为任务名称；未显式传参创建的任务由控制面生成默认名称。`outputDir` 为产物相对目录，当前仅数据工坊等具备产物目录的任务会返回。任务列表的「任务名称」列优先展示 `taskName`，并附带简洁的任务类型标签；关键字搜索可匹配任务名称、关联数据集名称或任务 ID。

#### 派生算子参数速查（`POST /api/v1/admin/jobs`）

以下 6 个算子由控制面同事务预创建派生数据集，返回的 `GisJobView.datasetId` 为**派生目标 ID**：

| `jobType` | 源类别与状态 | 参数（`params`） | 派生类别与产物 |
|---|---|---|---|
| `extrude_3dtiles` | `vector` / `ready` | `heightField`（必填字段名）、`baseHeightField?`、`heightScale?`(1.0)、`defaultHeight?`(10.0)、`color?`(#E2E8F0)、`outputName?` | `model_3d`：`models/{targetId}/tileset.json` |
| `build_imagery_tiles` | `imagery` / `ready` | `minZoom?`(0)、`maxZoom?`(14)、`format?`(`png\|webp\|jpg`)、`tileSize?`(256)、`resampling?`(`bilinear`)、`outputName?` | `imagery`：`tiles/{targetId}` |
| `convert_model_3d` | `model_3d` / 有 `rawKey` | `targetFormat?`(`glb\|gltf\|obj\|3dtiles`)、`upAxis?`(`Y\|Z`)、`scale?`(1.0)、`draco?`(false)、`outputName?` | `model_3d`：`models/{targetId}/...` |
| `reproject` | `vector\|imagery` / `ready` | `targetSrid?`(默认 4490，范围 2000–100000)、`outputName?`（后端自动注入 `targetCrsName`） | 同源类别 |
| `simplify` | `vector` / `ready` | `tolerance?`(默认 0.0001，>0)、`preserveTopology?`(true)、`outputName?` | `vector`：`gis_data.layer_{targetId}` |
| `contour` | `terrain` / `ready` | `interval?`(默认 50.0，>0)、`elevationField?`(`elevation`)、`outputName?` | `vector`：`gis_data.layer_{targetId}` |

#### 地质建模算子参数（`build_geology_model`，heavy）

直接对 `category = "geology"` 且含 `rawKey` 的源数据集建模（不创建派生数据集，`datasetId` 即源数据集 ID；不要求 `ready`）。提交后源数据集状态置为 `processing`，完成后回写 `artifactKey = "geology/{datasetId}"`、`srid = 4326`、`bbox`/`center*`、`metaJson` 与 `status = "ready"`。

| 参数 | 必填 | 约束 / 默认 |
|---|---|---|
| `srid` | 是 | 整数 `2000–100000`，显式指定源坐标系 |
| `interpolation` | 否 | `kriging`（默认）\| `rbf` \| `idw` |
| `gridSize` | 否 | 整数 `10–500`，默认 `100` |
| `bufferRatio` | 否 | 数值 `0–1`，默认 `0.1` |
| `schemeId` | 否 | 正整数；存在时必须为已配色方案（缺省使用租户默认方案） |

#### 标准坐标系目录（`GET /api/v1/admin/crs`，Bearer）

查询参数：`q?`（名称/编码/SRID/城市关键词）、`type?`（`geographic` | `projected`）、`group?`（`common` | `cgcs2000_geo` | `cgcs2000_3deg_cm` | `cgcs2000_3deg_zone` | `cgcs2000_6deg` | `utm_wgs84_north` | `legacy_cn`）。

```ts
interface CrsOptionView {
  srid: number; code: string; name: string; englishName: string
  type: 'geographic' | 'projected'; group: string; groupLabel: string
  unit: 'degree' | 'metre'; zone: string | null; areaOfUse: string; recommended: boolean
}
```

### 3.4 图层发布与公开服务目录

**资产类别 → 合法 `serviceType`**：`vector` → `wms_wmts` | `wfs` | `mvt`；`imagery` → `wms_wmts`；`terrain` → `terrain`；`model_3d` → `3dtiles` | `three_model`；`gravity_field` → `gravity_field`；`geology` → `geology_model`。

| 方法 | 路径 | 鉴权 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|---|
| `GET` | `/api/v1/open/layers` | 匿名 / 可选 `X-API-Key` | `folderId?`（`0`=未分类）、`includeSubfolders?`（默认 `true`） | `GisLayerPublicView[]`（对外服务列表，供桌面端/第三方应用使用；匿名仅公开且启用；携带密钥时默认包含全部公开服务，并叠加该密钥已授权的私有服务） |
| `GET` | `/api/v1/admin/layers/preview` | Bearer | `serviceType?`, `visibility?`, `folderId?`（`0`=未分类）, `includeSubfolders?`（默认 `true`） | `GisLayerPreviewView[]`（控制台内置「图层预览」专用，返回全部已启用公开与私有图层，含 `styleJson` 与完整预览字段） |
| `GET` | `/api/v1/admin/layers` | Bearer | `page`, `size`, `serviceType?`, `visibility?`, `enabled?`, `folderId?`（`0`=未分类）, `includeSubfolders?`(默认 `false`) | `PageResult<GisLayerAdminView>` |
| `GET` | `/api/v1/admin/layers/{id}` | Bearer | Path：`id` | `GisLayerAdminView` |
| `GET` | `/api/v1/admin/layers/{id}/legend` | Bearer | Path：`id` | `GisLayerLegendView`（自动图例） |
| `GET` | `/api/v1/open/layers/{slug}/legend` | 匿名 / 可选 `X-API-Key` | Path：`slug` | `GisLayerLegendView`（匿名仅公开，私有需授权密钥） |
| `GET` | `/api/v1/admin/style-templates` | Bearer | Query：`category?`（`vector\|imagery`）、`geometryType?`（`point\|line\|polygon\|raster\|mixed`） | `GisStyleTemplateView[]`（内置优先） |
| `POST` | `/api/v1/admin/style-templates` | Bearer | `{ name, description?, category, geometryType, style }` | `GisStyleTemplateView` |
| `PUT` | `/api/v1/admin/style-templates/{id}` | Bearer | 同 `POST`（内置返回 `40301`） | `GisStyleTemplateView` |
| `DELETE` | `/api/v1/admin/style-templates/{id}` | Bearer | Path：`id`（内置返回 `40301`） | `null` |
| `POST` | `/api/v1/admin/layers` | Bearer | `GisLayerSaveRequest`（含可选 `folderId`；关联数据集须 `ready`） | `GisLayerAdminView` |
| `PUT` | `/api/v1/admin/layers/{id}` | Bearer | `GisLayerSaveRequest`（`folderId=0` 移回根目录；不传保持原目录；非预切片 `wms_wmts` 传 `style` 时生成 XML 并递增 `styleVersion`；`vector` 的 `mvt`/`wfs` 传 `style` 时校验并持久化 `styleJson` 且递增 `styleVersion`，不生成 XML） | `GisLayerAdminView` |
| `POST` | `/api/v1/admin/layers/move` | Bearer | `{ ids: number[], folderId?: number \| null }`（`null`/`0`=根目录） | `{ moved: number }` |
| `DELETE` | `/api/v1/admin/layers/{id}` | Bearer | Path：`id` | `null` |

```ts
type StyleRenderMode = 'single' | 'categorized' | 'graduated' | 'rule_based'
type PointMarkerShape = 'circle' | 'square' | 'diamond' | 'triangle' | 'star' | 'cross'
type PolygonFillPattern = 'solid' | 'hatch_45' | 'hatch_135' | 'crosshatch' | 'horizontal' | 'vertical' | 'dots'
type LineDashStyle = 'solid' | 'dash' | 'dot' | 'dash_dot' | 'long_dash'
type RuleFilterOperator = 'eq' | 'ne' | 'gt' | 'gte' | 'lt' | 'lte' | 'in'

interface GisSymbolOverride {
  fillColor?: string
  fillOpacity?: number
  strokeColor?: string
  strokeWidth?: number
  strokeOpacity?: number
  dashStyle?: LineDashStyle
  pointSize?: number
  pointShape?: PointMarkerShape
  rotation?: number
  fillPattern?: PolygonFillPattern
  patternColor?: string
}

interface GisStyleConfig {
  // 保留顶层 6 个扁平字段向后兼容旧版配置；优先读取下方结构化分组
  fillColor?: string; fillOpacity?: number; strokeColor?: string
  strokeWidth?: number; labelField?: string; labelColor?: string

  renderMode?: StyleRenderMode // 默认 single
  point?: {
    shape?: PointMarkerShape // 默认 circle；非圆形自动由控制面上传 SVG 素材
    size?: number            // 2–64，默认 8
    fillColor?: string       // 默认 #3B82F6
    fillOpacity?: number     // 0–1，默认 0.9
    strokeColor?: string     // 默认 #FFFFFF
    strokeWidth?: number     // 0–10，默认 1.5
    strokeOpacity?: number   // 0–1，默认 1.0
    allowOverlap?: boolean   // 默认 true
    rotation?: number        // -360–360，默认 0
    rotationField?: string   // 按属性字段动态旋转，可选
  }
  line?: {
    color?: string           // 默认 #1D4ED8
    width?: number           // 0–20，默认 2.0
    opacity?: number         // 0–1，默认 1.0
    dashStyle?: LineDashStyle // 默认 solid
    lineCap?: 'round' | 'butt' | 'square'
    lineJoin?: 'round' | 'miter' | 'bevel'
    casingEnabled?: boolean  // 道路双层外轮廓描边，默认 false
    casingColor?: string     // 默认 #FFFFFF
    casingWidth?: number     // 0–10，默认 1.5
  }
  polygon?: {
    fillColor?: string       // 默认 #3B82F6
    fillOpacity?: number     // 0–1，默认 0.45
    strokeColor?: string     // 默认 #1D4ED8
    strokeWidth?: number     // 0–20，默认 1.2
    strokeOpacity?: number   // 0–1，默认 1.0
    strokeDashStyle?: LineDashStyle // 默认 solid
    fillPattern?: PolygonFillPattern // 默认 solid；其余值自动生成静态 SVG 纹理
    patternColor?: string    // 可选，默认跟随 strokeColor
    patternSpacing?: number  // 4–32，默认 10
    patternStrokeWidth?: number // 0.5–6，默认 1.2
  }
  label?: {
    enabled?: boolean
    field?: string
    color?: string           // 默认 #0F172A
    opacity?: number         // 0–1，默认 1.0
    size?: number            // 8–48，默认 12
    haloColor?: string       // 默认 #FFFFFF
    haloRadius?: number      // 0–8，默认 1.5
    placement?: 'point' | 'line' | 'interior'
    offsetX?: number         // -50–50，默认 0
    offsetY?: number         // -50–50，默认 0
    allowOverlap?: boolean   // 默认 false
    minDistance?: number     // 0–200，默认 10
    minZoom?: number         // 0–22，可选
    maxZoom?: number         // 0–22，可选
    template?: string        // 拼接模板如 "{name} ({code})"，≤120 字
    wrapWidth?: number       // 0–400，默认 0（不换行）
    characterSpacing?: number // 0–20，默认 0
    repeatDistance?: number  // 0–1000，默认 0
    rotation?: number        // -360–360，默认 0
  }
  categorized?: {
    field: string
    items: Array<{ value: string | number | boolean; label?: string; symbol?: GisSymbolOverride }> // ≤100 项
    showOther?: boolean      // 默认 true
    otherLabel?: string      // 默认 "其他"
    otherSymbol?: GisSymbolOverride
  }
  graduated?: {
    field: string
    method?: 'equal_interval' | 'quantile' | 'manual'
    colorRamp?: string
    breaks: Array<{ min?: number | null; max?: number | null; label?: string; symbol?: GisSymbolOverride }> // ≤32 项
    showOther?: boolean      // 默认 false
    otherLabel?: string
    otherSymbol?: GisSymbolOverride
  }
  ruleBased?: {
    rules: Array<{
      name?: string; enabled?: boolean; filterField?: string
      filterOperator?: RuleFilterOperator; filterValue?: string | number | boolean | Array<string | number | boolean>
      minZoom?: number; maxZoom?: number; symbol?: GisSymbolOverride
    }> // ≤64 条
    showOther?: boolean; otherLabel?: string; otherSymbol?: GisSymbolOverride
  }
  raster?: {
    opacity?: number         // 0–1，默认 1.0
    scaling?: 'near' | 'bilinear' | 'lanczos'
    colorizer?: {
      mode?: 'linear' | 'discrete' | 'exact'
      defaultColor?: string
      defaultOpacity?: number
      stops: Array<{ value: number; color: string; opacity?: number; label?: string }> // 2–64 项严格递增
    }
  }
}

interface GisLayerLegendView {
  layerId: number; slug: string; name: string; styleVersion: number
  renderMode: 'single' | 'categorized' | 'graduated' | 'rule_based' | 'raster'
  field: string | null
  items: Array<{
    label: string; geometryHint: 'polygon' | 'line' | 'point' | 'raster'
    fillColor: string | null; fillOpacity: number | null
    strokeColor: string | null; strokeWidth: number | null
    dashStyle: string | null; pointShape: string | null; pointSize: number | null
    fillPattern: string | null; min: number | null; max: number | null
  }>
}

interface GisStyleTemplateView {
  id: number; tenantId: number; name: string; description: string | null
  category: 'vector' | 'imagery'; geometryType: 'point' | 'line' | 'polygon' | 'raster' | 'mixed'
  styleJson: string; isBuiltin: boolean; createdAt: string; updatedAt: string
}
interface GisLayerSaveRequest {
  datasetId: number; slug: string; name: string
  serviceType: 'wms_wmts' | 'wfs' | 'mvt' | 'terrain' | '3dtiles' | 'three_model' | 'gravity_field' | 'geology_model'
  serviceVersion?: string // wms_wmts: 1.3.0|1.1.1; wfs: 2.0.0|1.1.0; mvt: 1.0; terrain: 1.0.0; 3dtiles: 1.0|1.1; three_model/gravity_field/geology_model: 1.0
  visibility?: 'public' | 'private'; minZoom?: number; maxZoom?: number
  enabled?: boolean; style?: GisStyleConfig
  /** 仅 geology_model：写入 style_json；不生成 Mapnik XML。更新时传此字段才递增 styleVersion */
  geologyStyle?: GisGeologyStyleConfig
  /** 所属图层文件夹 ID（创建缺省 null；更新不传保持原目录，传 0 移回根目录） */
  folderId?: number | null
}
interface GisLayerPublicView {
  id: number; slug: string; name: string
  category: 'vector' | 'imagery' | 'terrain' | 'model_3d' | 'gravity_field' | 'geology'
  serviceType: string; serviceVersion: string
  bbox: [number, number, number, number] | null
  centerLng: number | null; centerLat: number | null; centerAlt: number | null
  styleVersion: number; minZoom: number; maxZoom: number; serviceUrl: string
  supportedEngines: ('openlayers' | 'cesium' | 'three')[]
}
interface GisLayerPreviewView {
  id: number; datasetId: number; slug: string; name: string
  category: 'vector' | 'imagery' | 'terrain' | 'model_3d' | 'gravity_field' | 'geology'
  serviceType: string; serviceVersion: string
  visibility: 'public' | 'private'; enabled: boolean
  bbox: [number, number, number, number] | null
  centerLng: number | null; centerLat: number | null; centerAlt: number | null
  styleVersion: number; styleJson: string | null
  minZoom: number; maxZoom: number; serviceUrl: string
  supportedEngines: ('openlayers' | 'cesium' | 'three')[]
  folderId: number | null; folderName: string | null
}
```
> **调用边界**：`/api/v1/open/layers` 仅用于外部服务调用方（桌面端/第三方应用），控制台内置「图层预览」统一调用 `GET /api/v1/admin/layers/preview`（Bearer 鉴权），可直接预览公开与私有已启用图层并获取 `styleJson`。`GisLayerAdminView` 同样包含 `folderId: number | null`、`folderName: string | null`、`supportedEngines: ('openlayers' | 'cesium' | 'three')[]` 与 `styleJson: string | null`。

> **`/api/v1/open/layers` 的 API Key 过滤（v1.16）**：不携带 `X-API-Key` 时匿名仅返回 `visibility=public` 且启用的服务；携带后**默认包含全部公开服务**，并叠加该密钥已授权的私有服务（`allLayers=true` 为全部启用服务；否则为「公开服务 ∪ `layerIds` ∪ `folderIds` 覆盖范围」），支持的 `folderId` 筛选与 `includeSubfolders` 在过滤后的范围内生效（`folderId=0` 只看未分类，`includeSubfolders` 默认包含子文件夹）。密钥无效/过期/已吊销返回 `401`（`40101`）；密钥有效但请求未授权的私有服务（或跨租户）时，由网关返回 `403`。

**服务类型 × 三引擎兼容矩阵（控制面统一下发）**：

| `serviceType` | `supportedEngines` | OpenLayers | Cesium | Three.js | 推荐引擎 |
|---|---|---|---|---|---|
| `wms_wmts` | `['openlayers', 'cesium']` | ✅ | ✅ | ❌ | `openlayers` |
| `wfs` | `['openlayers', 'cesium']` | ✅ | ✅ | ❌ | `openlayers` |
| `mvt` | `['openlayers']` | ✅ | ❌ | ❌ | `openlayers` |
| `terrain` | `['cesium']` | ❌ | ✅ | ❌ | `cesium` |
| `3dtiles` | `['cesium']` | ❌ | ✅ | ❌ | `cesium` |
| `gravity_field` | `['cesium']` | ❌ | ✅ | ❌ | `cesium` |
| `three_model` | `['three']` | ❌ | ❌ | ✅ | `three` |
| `geology_model` | `['three', 'cesium']` | ❌ | ✅ | ✅ | `three` |

> 前端兼容矩阵以控制面 `supportedEngines` 优先；`geology_model` 同时计入 Three.js 与 Cesium 可用图层数，推荐引擎为 Three.js。

**重力数据帧格式约定**：`GET /gravity/{slug}/manifest.json?v={styleVersion}` 与 `frames/{index:04d}.f32`（小端 `Float32Array`，长度 `width * height`，北到南行优先，`NaN/Infinity` 为无数据；缺省 `bbox` 为 `[-180,-90,180,90]`）。

### 3.5 API Key 管理与服务授权（`/api/v1/admin/api-keys`，Bearer，v1.16）

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/api-keys` | 无 | `GisApiKeyView[]`（脱敏，含授权字段） |
| `GET` | `/api/v1/admin/api-keys/service-tree` | 无 | `ApiKeyServiceTreeResponse`（按图层逻辑文件夹组织的已发布服务树与未分类服务） |
| `GET` | `/api/v1/admin/api-keys/{id}` | Path：`id` | `GisApiKeyView`（编辑弹窗回显） |
| `POST` | `/api/v1/admin/api-keys` | `{ name, scopes?, expiresAt?, allLayers, layerIds, folderIds }`（`scopes` 默认 `ogc:read`；前端始终显式传三项授权字段） | `GisApiKeyCreatedView`（`plainKey` 仅返回一次，并同步返回 `allLayers`/`layerIds`/`folderIds`） |
| `PUT` | `/api/v1/admin/api-keys/{id}` | 同 `POST`（编辑名称、作用域、过期时间与授权服务/文件夹；已吊销返回 `40901`） | `GisApiKeyView` |
| `DELETE` | `/api/v1/admin/api-keys/{id}` | Path：`id`（吊销，不可恢复；请求立即失效） | `null` |

```ts
interface GisApiKeyView {
  id: number; name: string; keyPrefix: string; scopes: string; expiresAt: string | null
  revoked: boolean
  allLayers: boolean        // 是否可访问全部已发布服务（含后续新增）
  layerIds: number[]        // 指定授权时直接勾选的服务 ID；allLayers=true 时为 []
  folderIds: number[]       // 指定授权时勾选的图层逻辑文件夹 ID（覆盖其子树）；allLayers=true 时为 []
  authorizedLayerCount: number // 当前授权范围实际覆盖的已发布服务数（默认含全部公开服务 + 授权的私有服务，文件夹按子树展开并去重）
  createdAt: string; updatedAt: string // 前端 `GisApiKey.updatedAt?` 为兼容旧控制面缺省时可选
}
interface GisApiKeyCreatedView {
  id: number; name: string; keyPrefix: string; plainKey: string; scopes: string
  expiresAt: string | null; allLayers: boolean; layerIds: number[]; folderIds: number[]
  createdAt: string
}
interface ApiKeyServiceItem {
  id: number; slug: string; name: string; serviceType: string
  visibility: 'public' | 'private'; enabled: boolean; folderId: number | null
}
interface ApiKeyServiceFolderNode {
  id: number; parentId: number | null; name: string; path: string
  depth: number; sortOrder: number
  layers: ApiKeyServiceItem[]; children: ApiKeyServiceFolderNode[]
}
interface ApiKeyServiceTreeResponse {
  totalLayerCount: number
  folders: ApiKeyServiceFolderNode[]
  uncategorizedLayers: ApiKeyServiceItem[]
}
```

- **全部服务**：`allLayers=true` 时可访问全部已发布服务（含公开与私有）及后续新增服务；`layerIds`/`folderIds` 会被忽略并归空。
- **公开图层默认放行**：所有有效的同租户 API Key 默认具备全部公开图层（`visibility='public'`）的访问权限，无需也无需重复勾选；`layerIds` 与 `folderIds` 用于授权**私有图层**。
- **请求字段**：控制面 DTO 允许省略 `allLayers`/`layerIds`/`folderIds`（省略 `allLayers` 等价 `false`，此时 `layerIds`/`folderIds` 为空表示仅访问公开图层）；前端 `CreateApiKeyRequest` / `UpdateApiKeyRequest` 将三项设为必填并始终显式提交。
- **指定私有服务/文件夹**：`allLayers=false` 时允许 `layerIds` 与 `folderIds` 同时为空（即仅允许访问公开图层，保存成功）；不存在的服务返回 `40001`，不存在的文件夹返回 `40401`。**空文件夹可以单独授权**（用于以后新增的私有服务）。
- **文件夹覆盖语义**：仅需保存文件夹 ID；其下现有及以后新增的直属/子孙服务都会被覆盖（后端按目录树物化路径判定）。`authorizedLayerCount` 按「全部公开服务 ∪ `layerIds` ∪ `folderIds` 子树」动态计算并去重，新增/删除/移动服务后无需修改密钥即可生效。
- **授权树**：`service-tree` 返回全部已发布服务，按 `scope=layer` 的逻辑文件夹树组织（`folders[].layers` 为直属服务、`children` 为子文件夹）；`folderId` 为空或指向不存在目录的服务进入 `uncategorizedLayers`；`totalLayerCount` 为全部服务数。节点的 `enabled` 用于「已停用」提示；`visibility` 用于区分公开（默认已放行）与私有（需勾选授权）；停用/私有服务仍可被授权（停用服务不会出现在 `/open/layers`，重新启用后自动恢复）。
- **前端约定（v1.16）**：签发新密钥默认「指定服务/文件夹」；公开图层在树中展示为「默认放行」且勾选禁用（不写入 `layerIds`），仅私有图层与文件夹支持按需勾选；允许不勾选任何私有图层直接保存（仅访问公开图层）；勾选文件夹会锁定其全部子孙为选中态，只提交文件夹 ID；编辑弹窗先调用 `GET /{id}` 回显再提交 `PUT`；已吊销密钥的「编辑权限」按钮禁用；列表「已授权服务数」在 `allLayers=true` 时显示「全部」，否则显示 `${authorizedLayerCount} 项`；接入指引说明公开图层默认放行、私有图层按需勾选、`/api/v1/open/layers` 的过滤逻辑与未授权私有服务返回 `403`，并补充 `GET /api/v1/open/catalog` 的 `tree` / `flat` 示例、分页上限与筛选参数。
- **编辑保存的规范化**：界面按「文件夹覆盖整棵子树」语义编辑；加载/保存时会丢弃被已选文件夹覆盖的冗余显式子文件夹/服务 ID（合并为文件夹绑定），并剔除已不存在的服务/文件夹 ID。通过外部 API 同时绑定父文件夹与子项的密钥，经界面保存后只保留父文件夹；如需保留子项在目录调整后的独立授权，请直接通过 API 维护绑定。

### 3.6 工作台概览聚合（`GET /api/v1/admin/overview`，Bearer）

```ts
interface AdminOverview {
  datasets: {
    total: number; ready: number; processing: number; failed: number
    byCategory: { vector: number; imagery: number; terrain: number; model_3d: number; gravity_field: number; geology: number }
  }
  jobs: { active: number; failed: number } // active = pending + running
  layers: { total: number; publicCount: number }
  recentJobs: GisJobView[]
}
```

> 旧控制面响应缺少 `byCategory.geology` 时，前端按 `0` 兼容；键存在但值非法时仍降级为 `null`。

### 3.7 地质模型与配色贴图（v1.10，Bearer）

#### 3.7.1 钻孔模板与质检

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/geology/templates/{format}` | `format`: `zip` \| `xlsx` \| `csv` | **裸二进制**（`borehole-template.{ext}`，非 `ApiResponse`） |
| `POST` | `/api/v1/admin/geology/validate` | `multipart/form-data`：`file?`、`datasetId?`、`srid`（必填，2000–100000；`file` 与 `datasetId` 二选一）或 `application/json`：`{ datasetId, srid }` | `GeologyValidateView` |

- `zip` 双表：`collar.csv` + `strata.csv`；`xlsx` 双 Sheet：`collar` / `strata`（无 `strata` Sheet 时按单表扁平解析）；`csv` 为单表扁平模板。
- 质检 `valid=false` 仍为 HTTP 200；解析/格式错误为 40001/40401。`warnings` 不阻断建模。

```ts
interface GeologyValidationIssue { code: string; table: string; row: number | null; holeId: string | null; field: string | null; message: string }
interface GeologyStratumSummary {
  stratumCode: string; stratumName: string; lithologyCode: string | null
  occurrenceCount: number; boreholeCount: number
  avgThickness: number; minTopDepth: number; maxBottomDepth: number
}
interface GeologyValidateView {
  valid: boolean; srid: number; crsName: string
  sourceFormat: 'zip' | 'xlsx' | 'csv'
  boreholeCount: number; strataRowCount: number; stratumCount: number
  minX: number | null; minY: number | null; maxX: number | null; maxY: number | null // 源 SRID
  minElevation: number | null; maxElevation: number | null; maxDepth: number | null
  errors: GeologyValidationIssue[]; warnings: GeologyValidationIssue[]
  strataSummary: GeologyStratumSummary[]
}
```

#### 3.7.2 贴图库与配色方案

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/admin/geology/textures` | `page`(默认 1)、`size`(默认 50，≤100)、`lithologyCode?`、`textureType?`、`q?` → `PageResult<GisGeologyTextureView>` |
| `POST` | `/api/v1/admin/geology/textures` | multipart：`code`、`name`、`lithologyCode`、`textureType?`(默认 `pattern_mask`)、`defaultUvScale?`、`svgPattern?`、`file?`（file 或 svgPattern 至少一项） |
| `PUT` | `/api/v1/admin/geology/textures/{id}` | JSON 元数据更新（`name`/`lithologyCode`/`textureType`/`defaultUvScale`/`svgPattern`）或 multipart 同时替换 `file`；`code` 不可改 |
| `DELETE` | `/api/v1/admin/geology/textures/{id}` | 删除自定义贴图（内置 → 40301） |
| `GET` | `/api/v1/admin/geology/schemes` | 方案列表（数组，不分页；`isDefault DESC, isBuiltin DESC, id ASC`） |
| `GET` | `/api/v1/admin/geology/schemes/{id}` | 方案详情 |
| `POST` | `/api/v1/admin/geology/schemes` | `{ name, description?, isDefault?, rules: GeologyRule[] }` |
| `PUT` | `/api/v1/admin/geology/schemes/{id}` | 更新自定义方案（内置 → 40301） |
| `DELETE` | `/api/v1/admin/geology/schemes/{id}` | 删除自定义方案（内置 → 40301） |
| `POST` | `/api/v1/admin/geology/schemes/{id}/clone` | 复制派生（含内置）；body 可选 `{ name? }`，缺省「原名（副本）」 |
| `PUT` | `/api/v1/admin/geology/schemes/{id}/default` | 设为租户默认方案 |

```ts
type GeologyFillMode = 'solid' | 'texture' | 'tinted_texture'
type GeologyTextureType = 'color_texture' | 'pattern_mask'
interface GisGeologyTextureView {
  id: number; tenantId: number; code: string; name: string; lithologyCode: string
  isBuiltin: boolean; textureType: GeologyTextureType
  objectKey: string | null; previewUrl: string | null
  svgPattern: string | null; defaultUvScale: number; createdAt: string
}
interface GisGeologySchemeRule {
  stratumCode: string | null; lithologyCode: string | null; matchKeywords: string[]
  fillMode: GeologyFillMode; color: string; textureId: number | null
  uvScale: number; opacity: number; roughness: number
}
interface GisGeologySchemeView {
  id: number; tenantId: number; name: string; description: string | null
  isBuiltin: boolean; isDefault: boolean; rules: GisGeologySchemeRule[]
  createdAt: string; updatedAt: string
}
```

- 内置 19 个贴图仅有 `svgPattern`（`objectKey` / `previewUrl` 为 `null`），前端以 SVG data URL 渲染预览；`tinted_texture` 在客户端将底色与花纹蒙版合成。
- `color` 必填（`#RGB` / `#RRGGBB`），始终作为纯色、图例色、`tinted_texture` 底色与贴图失败兜底色。
- 规则匹配优先级：`stratumCode` 精确 → `lithologyCode` 精确 → `matchKeywords` 包含 → 兜底调色板；`displayMode = solid` 强制纯色。
- 贴图失败 / 缺失 / 类型不匹配 → 自动降级为 `color` 纯色；未命中地层 → 内置高区分度兜底色；不得白模或抛错。

#### 3.7.3 地质图层样式与产物

`geology_model` 图层 `style_json`（创建/更新通过 `geologyStyle` 传入）：

```ts
interface GisGeologyStyleConfig {
  schemeId?: number | null
  displayMode?: 'scheme' | 'solid'      // 默认 scheme
  verticalExaggeration?: number         // >0，默认 1.0
  layerOverrides?: Record<string, {
    fillMode?: GeologyFillMode; color?: string; textureId?: number | null
    uvScale?: number; opacity?: number; visible?: boolean
  }>
}
```

- 创建 `geology_model` 时即使省略 `geologyStyle` 也会写入默认 `style_json`（解析租户默认方案）；更新时仅当传入 `geologyStyle` 才递增 `styleVersion`，不生成 Mapnik XML。
- 分发路由：`GET/HEAD /geology/{layerId}/{path}`（**数字 `gis_layers.id`**，非 slug），对象来自 `gis-models` 桶 `geology/{datasetId}/{path}`；`serviceUrl = /geology/{layerId}/manifest.json?v={styleVersion}`。
- 贴图路由：`GET/HEAD /styles/geology-textures/{path}`，对象来自 `gis-styles` 桶 `geology-textures/{path}`；CORS 可读。
- 产物：`manifest.json`（`origin`、WGS84/ENU bbox、高程范围、有序 `strata[]` 含 `glbPath`）、`boreholes.json`（WGS84 + Local ENU、分层明细、`survey: []`）、`strata/{index}_{stratumCode}.glb`、`model.glb`、`surfaces.bin`。
- 坐标系：Local ENU，米制，glTF 2.0 Y-up（`+X = East`、`+Y = Up`、`-Z = North`）；Three.js 以原点加载，Cesium 以 `Transforms.eastNorthUpToFixedFrame(origin)` 锚定（glTF 轴修正 `forwardAxis: Axis.X`）并开启地表半透明。
- 双端渲染能力：`scheme`/`solid` 切换、单层显隐/透明度、垂直爆炸、Z-Scale、3D 钻孔柱、点击查看分层属性；`layerOverrides` 按 `stratumCode` 应用。
- 控制台内置「图层预览」位于登录态下，直接读取 `GisLayerPreviewView.styleJson` 以及管理端配色方案/贴图接口，确保 `scheme`/`tinted_texture` 与私有图层均正常渲染（不再保留匿名公开地图页面）。

#### 3.7.4 控制台入口与旧链接兼容

- 地质模型已并入「数据集管理」：侧栏只在六类资产中保留「地质模型」一个入口，不再单列「地质建模」「配色贴图」或独立的「地质模型」一级菜单组；进入地质模型后，通过顶部页签切换三个子路由——`/datasets/geology`（数据集）、`/datasets/geology/modeling`（地质建模）、`/datasets/geology/styles`（配色贴图）。
- 旧入口 `/geo`、`/geo/modeling`、`/geo/styles` 原地重定向到上述对应路由，并保留 query 与 hash（如 `folderId`、`datasetId`）。
- 从数据集列表选目录后的「地质建模」按钮进入时携带 `folderId`，从详情进入时携带 `datasetId`；工作区页签与页头快捷入口切换时保留 URL 中的 `datasetId` / `folderId` 上下文。建模提交成功后「查看地质数据集」回到 `/datasets/geology?datasetId={datasetId}` 并自动打开详情。

### 3.8 逻辑文件夹管理（`/api/v1/admin/folders`，Bearer，v1.20）

控制面 `V12` 已将原单表物理拆分为独立的**数据集目录表**（`gis_core.gis_dataset_folders`）与**服务（图层）目录表**（`gis_core.gis_service_folders`），共享全局主键序列避免 ID 冲突，对外接口仍通过 `scope`（`dataset` | `layer`）区分；不绑定 `category`（允许跨资产类型混放），深度上限 8 层，仅允许删除空文件夹。重命名/移动仅更新数据库元数据，不搬运 RustFS 对象。

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/folders/tree` | `scope`: `dataset` \| `layer` | `GisFolderTreeResponse` |
| `POST` | `/api/v1/admin/folders` | `{ scope, parentId?, name, sortOrder? }`（`name` ≤120，禁 `/` 与 `\`） | `GisFolderView` |
| `PATCH` | `/api/v1/admin/folders/{id}` | Query：`scope?`（可选，`dataset` \| `layer`）；Body：`{ name?, parentId?, moveToRoot?, sortOrder? }`（`moveToRoot=true` 或 `parentId=0` 移至根） | `GisFolderView` |
| `DELETE` | `/api/v1/admin/folders/{id}` | Path：`id`；Query：`scope?`（可选，`dataset` \| `layer`）（有子目录或数据集/图层时返回 `40901`） | `null` |

```ts
interface GisFolderView {
  id: number; tenantId: number; scope: 'dataset' | 'layer'; parentId: number | null
  name: string; path: string; depth: number; sortOrder: number
  itemCount: number; totalItemCount: number; createdAt: string; updatedAt: string
}
interface GisFolderTreeNodeView extends GisFolderView { children: GisFolderTreeNodeView[] }
interface GisFolderTreeResponse {
  scope: 'dataset' | 'layer'; totalCount: number; uncategorizedCount: number
  tree: GisFolderTreeNodeView[]
}
```

### 3.9 数据工坊（`/api/v1/admin/toolbox`，Bearer，v1.20）

原「数据工坊」与「数据处理工具箱」已合并为统一的「**数据工坊**」（复用 `/api/v1/admin/toolbox/**` 接口；`/api/v1/admin/jobs` 保持兼容不变）：按「栅格与影像处理 / 地形数据处理 / 矢量数据处理 / 三维数据与模型切片 / 瓦片与模型后处理 / 通用工具」6 组展示 **17 类单职责工具**（每个工具只处理一类问题；影像镶嵌、影像裁剪、影像去黑边已下线，历史任务仍可查询、重试、取消并展示中文名称）。输入来自数据工作目录（`inputs/` 等）或平台已就绪数据集；产物落在 `outputs/<分类>/`；任务列表展示进度、产物路径，并支持重试与取消。

- **数据工作目录**：默认 `gis-console-server/data/toolbox`，可用 `PUT /settings` 修改。后端校验：不能是磁盘根目录或系统敏感目录、路径不含 `..`；若配置了允许根目录则必须位于其下。浏览、提交任务或更新配置时，如允许自动创建，会补齐标准子目录。
- **标准子目录**：`inputs`、`outputs/tiles3d`、`outputs/postprocess`、`outputs/imagery`、`outputs/terrain`、`outputs/vector`、`.tmp`。
- **受控路径**：`/files`、`/files/mkdir` 及任务输入均只接受**相对于数据目录**的路径（`/` 分隔，禁止绝对路径、`..`、`<>:"|?*` 等字符）；`GET /files` 的 `entries` 文件夹在前、名称升序，超过上限时 `truncated=true`。

| 方法 | 路径 | 请求参数 / Body | 响应 `data` |
|---|---|---|---|
| `GET` | `/api/v1/admin/toolbox/tools` | — | `ToolboxTool[]`（6 组 17 类单职责工具定义与默认参数） |
| `GET` | `/api/v1/admin/toolbox/settings` | — | `ToolboxSetting` |
| `PUT` | `/api/v1/admin/toolbox/settings` | `{ dataDir, autoCreateSubdirs? }`（默认 true） | `ToolboxSetting` |
| `GET` | `/api/v1/admin/toolbox/files` | query：`path?`（默认根目录）、`onlyDirs?`（默认 false） | `ToolboxBrowse` |
| `POST` | `/api/v1/admin/toolbox/files/mkdir` | `{ path }` | `ToolboxFileEntry` |
| `POST` | `/api/v1/admin/toolbox/files/inspect-crs` | `{ paths: string[] }`（最多 64 项，相对于数据工作目录） | `ToolboxCrsInspectView` |
| `GET` | `/api/v1/admin/toolbox/jobs` | query：`page`、`size`、`toolType?`、`status?`、`keyword?`（任务名称模糊搜索） | `PageResult<ToolboxJob>` |
| `POST` | `/api/v1/admin/toolbox/jobs` | `ToolboxJobCreateRequest` | `ToolboxJob` |
| `GET` | `/api/v1/admin/toolbox/jobs/{id}` | — | `ToolboxJob` |
| `POST` | `/api/v1/admin/toolbox/jobs/{id}/retry` | —（仅 `failed` / `canceled`） | `ToolboxJob`（回到 `pending`） |
| `POST` | `/api/v1/admin/toolbox/jobs/{id}/cancel` | —（仅 `pending` / `running`） | `ToolboxJob`（`canceled`） |

```ts
interface ToolboxTool {
  toolType: string; name: string; group: 'imagery' | 'terrain' | 'vector' | 'tiles3d' | 'postprocess' | 'common'
  groupLabel: string; outputCategory: 'tiles3d' | 'postprocess' | 'imagery' | 'terrain' | 'vector'
  description: string; supportedInputModes: Array<'workspace' | 'dataset'>
  acceptedExtensions: string[]; supportsMultiInput: boolean; defaultParams: Record<string, unknown>
}
interface ToolboxSetting {
  dataDir: string; exists: boolean; writable: boolean; autoCreateSubdirs: boolean
  allowedRoots: string[]; standardDirs: Record<string, string> // inputs / tiles3d / postprocess / imagery / terrain / vector / tmp
  usableSpaceBytes: number | null; updatedAt: string | null
}
interface ToolboxFileEntry {
  name: string; relativePath: string; directory: boolean; sizeBytes: number
  lastModified: string | null; extension: string
}
interface ToolboxBrowse {
  dataDir: string; currentPath: string; parentPath: string | null; truncated: boolean
  entries: ToolboxFileEntry[]
}
interface ToolboxCrsInspectView {
  status: 'detected' | 'missing' | 'mixed' | 'unsupported'
  detectedSrid: number | null; detectedCrsName: string | null
  needsManualSrid: boolean; message: string
  files: Array<{
    relativePath: string; hasCrs: boolean; srid: number | null
    crsName: string | null; hasGeoTransform: boolean
    source: 'geotiff' | 'prj' | 'aux_xml' | 'vrt' | 'unsupported' | 'none'
  }>
}
type ToolboxJobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'canceled'
interface ToolboxJob {
  id: number; taskName: string; toolType: string; toolName: string; datasetId: number | null
  status: ToolboxJobStatus; progress: number | null
  outputDir: string | null; outputFullPath: string | null
  paramsJson: string | null; resultJson: string | null; errorMessage: string | null; traceId: string | null
  startedAt: string | null; finishedAt: string | null; createdAt: string; updatedAt: string
}
interface ToolboxJobCreateRequest {
  toolType: string
  taskName?: string // ≤160 字；留空使用工具名称
  inputMode: 'workspace' | 'dataset'
  inputPath?: string // workspace 单选
  inputPaths?: string[] // workspace 多选工具（合并 / 镶嵌等）
  datasetId?: number // dataset 模式必填，须为 ready 且类别匹配
  outputSubdir?: string // 位于 outputs/<outputCategory>/ 下，≤200 字
  registerAsDataset?: boolean // 完成后登记为平台数据集（processing）
  params?: Record<string, unknown>
}
```

**17 类单职责工具目录**（`toolType` 以 `toolbox_` 开头；`workspace` 模式全部支持；已下线 `toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata` 以及更早的 `toolbox_imagery_process`、`toolbox_3dtiles_process`、`toolbox_format_reproject` 仅兼容历史记录查询/重试/取消，不再允许新提交，历史任务保留中文兜底标签）：

| 分组 | `toolType` | 名称 | 支持数据集输入 | 支持多选 |
|---|---|---|---|---|
| 栅格与影像处理 | `toolbox_imagery_tiles` | 影像切片 | 是（imagery） | 是 |
| 地形数据处理 | `toolbox_terrain_tiles` | 地形切片 | 是（terrain） | 否 |
| 地形数据处理 | `toolbox_terrain_mosaic` | 地形镶嵌 | 否 | 是 |
| 地形数据处理 | `toolbox_dem_contour` | DEM 等高线提取 | 是（terrain） | 否 |
| 矢量数据处理 | `toolbox_vector_tiles` | 矢量切片（MVT） | 是（vector） | 否 |
| 矢量数据处理 | `toolbox_vector_simplify` | 矢量抽稀简化 | 是（vector） | 否 |
| 三维数据与模型切片 | `toolbox_white_model_3dtiles` | 建筑白模切片 | 是（vector） | 否 |
| 三维数据与模型切片 | `toolbox_model_to_3dtiles` | 三维模型转 3D Tiles | 是（model_3d） | 否 |
| 三维数据与模型切片 | `toolbox_model_convert` | 三维模型格式转换 | 是（model_3d） | 否 |
| 三维数据与模型切片 | `toolbox_pointcloud_3dtiles` | 点云切片 | 否 | 否 |
| 三维数据与模型切片 | `toolbox_osgb_3dtiles` | 倾斜摄影转 3D Tiles | 否 | 否 |
| 瓦片与模型后处理 | `toolbox_3dtiles_transform` | 3D Tiles 空间纠偏 | 是（model_3d） | 否 |
| 瓦片与模型后处理 | `toolbox_3dtiles_merge` | 3D Tiles 合并 | 否 | 是 |
| 瓦片与模型后处理 | `toolbox_3dtiles_compress` | 3D Tiles 压缩优化 | 是（model_3d） | 否 |
| 通用工具 | `toolbox_reproject` | 坐标系重投影 | 是（vector / imagery / terrain） | 否 |
| 通用工具 | `toolbox_format_convert` | 数据格式转换 | 是（vector / imagery） | 否 |
| 通用工具 | `toolbox_tiles_package` | 瓦片打包与格式互转 | 否 | 是 |

**参数与校验要点**（前端 `src/config/toolboxParams.ts` 与后端 `ToolboxServiceImpl` 保持一致）：

- 影像与地形：`toolbox_imagery_tiles` 级别 0–22、`tileSrid` 3857（默认，Web Mercator）/ 4326（WGS84 经纬度）、可选 `sourceSrid`（2000–100000；当影像自带坐标信息时可留空，缺失坐标文件时由用户手动选择或输入，以便后续准确转换到 3857 / 4326）、`format` png/webp/jpg、`outputPackage` directory/mbtiles/zip、`resampling` nearest/bilinear/cubic/average、可选 `nodataColor`（`""` 表示不启用，或 6 位 `#RRGGBB`；后端统一转大写）、`nodataTolerance` 整数 0–50（默认 5）；工作目录模式支持多选栅格（`inputPaths` 提交，`supportsMultiInput=true`）。`toolbox_terrain_tiles` 级别 0–18、`format` quantized_mesh/terrain_rgb、`vertexNormals`、`waterMask`、`outputPackage`；`toolbox_terrain_mosaic` `resampling`、`nodata`；`toolbox_dem_contour` `interval`>0、`elevationField` 合法字段名、`outputFormat` gpkg/geojson/shp。
- 矢量与通用：`toolbox_vector_tiles` 级别 0–20、`outputPackage` mbtiles/directory/zip、`simplify`；`toolbox_vector_simplify` `tolerance`>0、`preserveTopology`、`outputFormat` gpkg/geojson/shp；`toolbox_reproject` `targetSrid` 2000–100000（后端自动写入 `targetCrsName`，`registerAsDataset=true` 时同步派生数据集 `srid`）、可选 `sourceSrid`、`resampling`；`toolbox_format_convert` `dataKind` vector/raster、`targetFormat`（vector：shp/geojson/gpkg/kml/dxf；raster：geotiff/cog/img）、`encoding`。
- 三维与后处理：`toolbox_white_model_3dtiles` `heightField` 必填 / `baseHeightField` 可选、`heightScale`>0、`defaultHeight`>0、`textureMode` none/facade、`lodLevels` 1–4；`toolbox_model_to_3dtiles` `scale`>0、`upAxis` Y/Z、`textureFormat` original/webp/ktx2、`simplifyRatio` 0.05–1；`toolbox_model_convert` `targetFormat` glb/gltf/obj、`upAxis` Y/Z、`draco`、`scale`>0；`toolbox_pointcloud_3dtiles` `maxPointsPerTile` 1000–500000、`colorMode` rgb/elevation/intensity、`geometricErrorScale`>0；`toolbox_osgb_3dtiles` `maxConcurrency` 1–16、`textureFormat`；`toolbox_3dtiles_transform` `mode` offset/absolute、`scale`>0；`toolbox_3dtiles_merge` `geometricError`>0；`toolbox_3dtiles_compress` `draco`、`textureFormat`、`upgradeTo11`；`toolbox_tiles_package` `outputFormat` mbtiles/directory/zip、`tileScheme` xyz/tms、`imageFormat` keep/png/webp/jpg、可选 `minZoom`/`maxZoom`。
- 结果位置：自定义 `outputSubdir` 位于 `outputs/<outputCategory>/` 下；留空由后端按「时间戳_任务名_任务 ID」生成。`outputDir` 为相对目录，`outputFullPath` 为绝对路径。
- 校验失败统一 `40001`；不存在的数据目录任务/文件夹返回 `40401`。`cancel` 后的任务可 `retry`，再次进入 `pending`。

**前端约定**：合并后侧栏仅保留单一「**数据工坊**」入口（移除重复的「数据处理工具箱」菜单项）；`/toolbox` 为主路由，旧 `/processing` 原地重定向到 `/toolbox` 并保留 `query` / `hash`；页面复用 `src/views/ToolboxView.vue`、`src/components/toolbox/{ToolboxSettingsDialog,ToolboxFilePicker,ToolboxJobCreateDrawer}.vue`、`src/config/toolboxParams.ts`、`src/api/toolbox.ts`、`src/types/toolbox.ts`、`src/utils/toolbox.ts`。数据集页等外部入口使用 `/toolbox?tool=<toolType|旧短名>&datasetId=<id>` 深链，自动打开对应工具抽屉并回显平台数据集；仅带 `datasetId` 时按数据集类别选择默认工具。工具列表与分组以 `GET /tools` 为准，前端静态标签仅保留当前 6 组 17 类工具，下线的 6 类只留在历史任务兜底标签中。`toolbox_imagery_tiles` 表单单选 `tileSrid`，去背景颜色提供「不启用 / 黑色 / 白色 / 自定义」快捷项及颜色选择器，容差整数 0–50；不启用时保持空值，不强制开启去背景。`toolbox_reproject` 目标坐标系复用 `CrsSelect`（按 `groupLabel` 分组、可搜索、默认 `EPSG:4490`，保留 2000–100000 自定义 SRID 兜底），任务详情优先展示 `targetCrsName`（缺省 `EPSG:${targetSrid}`）。

### 3.10 开放服务目录（`GET /api/v1/open/catalog`，`X-API-Key`）

供外部系统按目录树或平铺列表发现可调用的服务；必须携带有效的 `X-API-Key`，授权范围与 `/api/v1/open/layers` 一致（默认全部公开服务 + 该密钥已授权的私有服务）。缺少密钥、密钥无效/过期/已吊销返回 HTTP 401 + `40101`。

| 方法 | 路径 | 鉴权 | 查询参数 | 响应 `data` |
|---|---|---|---|---|
| `GET` | `/api/v1/open/catalog` | `X-API-Key` 必填 | `mode?`（`tree` 默认 \| `flat`）、`page?`（默认 1）、`size?`（默认 20，上限 50）、`folderId?`、`includeSubfolders?`（默认 `true`）、`serviceType?`、`keyword?`（服务名称或标识模糊搜索） | `GisCatalogResponse` |

```ts
interface GisCatalogResponse {
  mode: 'tree' | 'flat'
  page: number
  size: number
  maxSize: number // 服务端单页上限，当前为 50
  total: number
  hasMore: boolean
  services: GisLayerPublicView[] // 仅 flat 模式有值
  folders: GisCatalogFolderNodeView[] // 仅 tree 模式有值
  uncategorizedServices: GisLayerPublicView[] // 仅 tree 模式有值
}
interface GisCatalogFolderNodeView {
  id: number; parentId: number | null; name: string; path: string
  depth: number; sortOrder: number
  services: GisLayerPublicView[]; children: GisCatalogFolderNodeView[]
}
```

- `mode=tree`：按逻辑文件夹树返回，文件夹内的直接服务在 `folders[].services`，无目录/目录已不存在的服务在 `uncategorizedServices`；空文件夹也会返回。
- `mode=flat`：只返回平铺的 `services`，按更新时间倒序；`folders` 与 `uncategorizedServices` 为空。
- 分页参数同时作用于两种模式；`size` 超过 50 时按 50 处理，`hasMore=false` 表示已到最后一页。
- `folderId` 筛选与 `includeSubfolders` 在授权范围内生效；`folderId=0` 只看未分类服务。
- 前端 API Key 接入指引需给出 `open/catalog` 示例：`mode=tree` 与 `mode=flat` 各一条，并说明 `X-API-Key` 必填、分页上限与 `total/hasMore/maxSize`。
