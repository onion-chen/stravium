# 出图分发面接口契约（`services/map-server`）

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.16 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `services/map-server`（无状态只读出图与空间资源分发面，本机端口 `8082`） |
| 对应控制面 | `services/console-server`（PostgreSQL 18 + `V1`–`V13` 三层 Schema） |
| 活跃待办 | 仅在 [TASKS.md](../TASKS.md) 维护（本文档只存稳定契约真源） |

## 1. 数据库表与只读 Schema 边界（库 `gis_console`）

- 仅连接只读账号/只读从库（每事务 `SET TRANSACTION READ ONLY`），仅授予 `gis_core.gis_layers`、`gis_core.gis_datasets` 与 `gis_data.*` 的 `SELECT` 权限；**严禁访问 `public`**。
- 关键表字段：
  - `gis_core.gis_datasets`：`id`、`tenant_id`、`category`（`vector` | `imagery` | `terrain` | `model_3d` | `gravity_field` | `geology`）、`artifact_key`、`srid`、`bbox`（`double precision[4]`）、`center_lng/lat/alt`、`meta_json`、`status`。（查询矢量表仍**只允许**由整型 `dataset_id` 推导 `gis_data.layer_{dataset_id}`。）
  - `gis_core.gis_layers`：`id`、`tenant_id`、`dataset_id`、`slug`、`name`、`service_type`、`service_version`、`style_key`（可空）、`style_version`、`visibility`、`min_zoom`、`max_zoom`、`enabled`。
- 资产类别 → `service_type` 与支持版本：
  - `vector` → `wms_wmts`（`1.3.0` | `1.1.1`）、`wfs`（`2.0.0` | `1.1.0`）、`mvt`（`1.0`）
  - `imagery` → `wms_wmts`（`1.3.0` | `1.1.1`）；`artifact_key` 以 `tiles/` 开头时走预切片直出，不生成 Mapnik XML
  - `terrain` → `terrain`（`1.0.0`）
  - `model_3d` → `3dtiles`（`1.0` | `1.1`）、`three_model`（`1.0`）
  - `gravity_field` → `gravity_field`（`1.0`）
  - `geology` → `geology_model`（`1.0`）

## 2. 控制面公开服务 URL 模板

| `service_type` | URL 模板 | 对应后端桶 / 数据源 |
|---|---|---|
| `wms_wmts` | `{base}/tiles/{slug}/{z}/{x}/{y}.png?v={styleVersion}` | Mapnik 渲染（样式 `gis-styles` + PostGIS 或 `/vsis3/gis-cog/{artifactKey}`）；若 `category=imagery` 且 `artifact_key` 以 `tiles/` 开头，走静态预切片直出（`png`/`webp`/`jpg`） |
| `wfs` | `{base}/ogc/wfs?service=WFS&version={serviceVersion}&typenames={slug}` | 只读 PostGIS `gis_data.layer_{dataset_id}` |
| `mvt` | `{base}/mvt/{slug}/{z}/{x}/{y}.pbf?v={styleVersion}` | 只读 PostGIS `ST_AsMVT` |
| `terrain` | `{base}/terrain/{slug}/layer.json?v={styleVersion}` | `gis-terrain/{artifact_key}/layer.json` 及瓦片 |
| `3dtiles` | `{base}/3dtiles/{artifactKey}?v={styleVersion}` | `gis-models/{artifactKey}` 及同级切片 |
| `three_model` | `{base}/models/{artifactKey}?v={styleVersion}` | `gis-models/{artifactKey}` 及同级资源 |
| `gravity_field` | `{base}/gravity/{slug}/manifest.json?v={styleVersion}` | `S3_GRAVITY_BUCKET`（默认 `gis-cog`）`gravity/{datasetId}/` |
| `geology_model` | `{base}/geology/{layerId}/manifest.json?v={styleVersion}` | `gis-models/geology/{datasetId}/`（`manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`） |
| 地质贴图（`geology_model` 素材） | `{base}/styles/geology-textures/{path}` | `gis-styles/geology-textures/{path}`（`png`/`webp`/`jpg`/`jpeg`/`svg`） |

## 3. Mapnik XML 契约

- 仅非预切片的 `vector` 与 `imagery` 会生成 Mapnik XML，写入 `gis-styles` 桶，对象 Key 严格取 `gis_layers.style_key`（格式：`styles/layer_{layerId}_v{version}.xml`）；`geology_model` 发布时跳过 XML 生成，`style_key` 为空。
- 矢量数据源 `type=postgis` 使用占位符 `${PG_READ_HOST}`、`${PG_READ_PORT}`、`${PG_READ_DB}`、`${PG_READ_USER}`、`${PG_READ_PASSWORD}`；表名校验 `^gis_data\.layer_[0-9]+$`。
- 影像数据源 `type=gdal`，`file` 固定为 `/vsis3/{cogBucket}/{artifactKey}`。标注字体：`Noto Sans CJK SC Regular`。
- 静态预切片栅格（`artifact_key` 以 `tiles/` 开头）发布 `wms_wmts` 时控制面跳过 XML 生成，`style_key` 为空。

## 4. RustFS 五桶权限

| 桶名 | 权限 | 说明 |
|---|---|---|
| `gis-styles` | 只读 | Mapnik XML、引用 SVG 与地质贴图 `geology-textures/` |
| `gis-cog` | 只读 | 影像 COG、预切片瓦片 `tiles/{id}/` 与默认重力数据 `gravity/{id}/` |
| `gis-terrain` | 只读 | 地形 `layer.json` 与 `.terrain` / Terrain-RGB 切片 |
| `gis-models` | 只读 | 3D Tiles、Three.js 单体模型与地质模型 `geology/{datasetId}/` |
| `gis-raw` | 无权限 | 严禁读取原始上传桶 |

## 5. 私有图层网关鉴权契约

- 控制面内部端点：`GET /internal/auth/check-layer?layer={slug}`（仅限 `TRUSTED_PROXIES` 来源，否则 403）。
- 支持透传 `Authorization: Bearer <jwt>` 或 `X-API-Key: <key>`；通过返回 `200 OK` 与 `X-Tenant-Id: {tenantId}`。
- **v1.16 API Key 拒绝语义**：`X-API-Key` 无效、过期或已吊销返回 `401`；有效同租户密钥访问公开图层默认返回 `200`；密钥有效但未授权目标**私有**图层、或跨租户返回 `403`；匿名访问公开图层、或携带有效 Bearer JWT 返回 `200`；图层不存在或未启用返回 `404`（即使携带 API Key 也先判定图层存在性）。判断顺序为 JWT → API Key → 公开图层匿名放行。
- **401/403 透传边界**：Nginx `auth_request` 对子请求返回的 `401`/`403` 原样返回客户端，不改写为 `404`/`500`；受保护 location 不得配置 `error_page 401/403` 跳转、`proxy_intercept_errors on` 或 `recursive_error_pages on`。`auth_request` 对 `401`/`403` 之外的非 2xx 子请求状态（例如图层不存在返回 `404`）统一以 `500` 拒绝，部署时应与鉴权拒绝区分。`401`/`403` 的响应体为 Nginx 默认错误页（非控制面 JSON），且不携带上游 CORS 头；浏览器端如需读取状态码，需由网关补充 `Access-Control-Allow-Origin`。
- **出图面职责**：`gis-map-server` 不解析 `Authorization` / `X-API-Key`、不自行产生 `401`/`403`，也不改写网关鉴权结果；其自身业务错误仍按契约返回 `400`/`404`/`503`。启用 `auth_request` 时，浏览器 CORS 预检（`OPTIONS`）不带凭据，应由网关显式放行（或由内网策略处理），否则会被 `401`/`403` 拒绝。
- v1.9 起 `GET/HEAD /geology/{layerId}/{path}` 的 URL 携带数字 `gis_layers.id`，网关 `auth_request` 以 `layer={layerId}` 调用 `check-layer`；控制面 `check-layer` 已支持数字图层 ID，并支持缺省 `layer` 时从 `X-Original-URI: /geology/{layerId}/...` 回退解析。

## 6. v1.9 地质模型、地质贴图与预切片瓦片分发

- **预切片影像**：`GET /tiles/{slug}/{z}/{x}/{y}.{ext}`（`ext ∈ png|webp|jpg`）。仅 `service_type='wms_wmts'` 的已发布图层可服务；当 `category='imagery'` 且安全规范化的 `artifact_key` 以 `tiles/` 开头时，从 `S3_COG_BUCKET` 读取 `{artifact_key}/{z}/{x}/{y}.{ext}` 流式返回，不读取 `style_key`、不经过 Mapnik、不读写二级瓦片缓存。合法的 `meta_json.tileFormat`（缺失/非法时兼容 `format`；`jpeg` 兼容 `.jpeg`/`.jpg`）为主格式，URL 扩展名仅在主格式对象不存在时回退；响应 MIME 以实际对象格式为准。`?v=` 与 `style_version` 一致时 `immutable`、不一致返回 `404 STYLE_VERSION_UNAVAILABLE`、缺省短缓存；透传 S3 `ETag` 并支持 `If-None-Match` → `304`。预切片对象不存在或坐标越界返回 `404 TILE_NOT_FOUND`；非法 `artifact_key` 返回 `404 LAYER_NOT_FOUND`；预切片 `@2x` 不支持（`400`）。渲染分支仍仅支持 `.png`（含 `@2x`），并保持既有透明空瓦片与二级缓存语义。
- **地质模型**：`GET/HEAD /geology/{layerId}/{path:path}`，`layerId` 为规范正整数 `gis_layers.id`（不接受 slug）。仅 `enabled=true`、数据集 `ready` 且 `service_type='geology_model'` 的图层可服务；对象固定从 `S3_MODELS_BUCKET` 读取 `geology/{layer.dataset_id}/{path}`。相对路径严格校验并拒绝 `..`、绝对路径、反斜杠、空段/`.` 段、控制字符、URL 编码与 `/vsi`；`dataset_id` 必须为正整数，不信任请求前缀。MIME：`.glb` → `model/gltf-binary`、`.gltf` → `model/gltf+json`、`.json` → `application/json; charset=utf-8`、`.bin` → `application/octet-stream`；未知扩展回退对象 `Content-Type` 或 `application/octet-stream`。`?v=` 匹配 `immutable`，否则短缓存；透传 ETag、支持 `HEAD`/`If-None-Match` 304 与 CORS；不提供 Range。不存在对象 `404 NOT_FOUND`、非法元数据/未发布 `404 LAYER_NOT_FOUND`、存储故障 `503`。
- **地质贴图**：`GET/HEAD /styles/geology-textures/{path:path}`，固定从 `S3_STYLES_BUCKET` 读取 `geology-textures/{path}`；原始路径含 `%` 一律 `400`，并严格校验相对路径与 `geology-textures/` 前缀。仅允许 `.png`/`.webp`/`.jpg`/`.jpeg`/`.svg` 且 MIME 由扩展名确定（不信任对象 `Content-Type`）；其它扩展在访问存储前 `400`。`?v=` 仅校验格式与分隔缓存，不签发 `immutable`，统一短缓存；透传 ETag、支持 `HEAD`/`If-None-Match` 304 与 CORS；SVG 响应附带限制性 CSP。
