# gis-map-server 已完成任务归档（2026-12）

## 任务 11：宽表 `jsonb_build_object` 超过 PostgreSQL 100 实参上限

- [catalog_repo.py](../../src/gis_map_server/db/catalog_repo.py)：属性键值对按每块最多 40 对（80 实参）分块构造 `jsonb_build_object(...)`，再用 `jsonb ||` 合并；保留白名单列与 `Identifier`/`Literal` 引用。
- 测试覆盖 0/40/41/80/81/168 等属性列数；真实 `contries`（169 属性列）GFI 1.3.0/1.1.1 与 WFS 2.0.0/1.1.0 均返回 200 且属性完整；`843 passed`。

## 任务 12：GetFeatureInfo 线/点要素点击容差与最近优先

- [catalog_repo.py](../../src/gis_map_server/db/catalog_repo.py)：`query_feature_info` 新增 `tolerance_deg`，使用 `ST_DWithin` 并按 `ST_Distance` 升序返回最近要素（同距按主键/ctid，面内距离 0 优先）；4326 直接使用度数，米制投影按 1°≈111320m 换算；默认兜底 0.001°。
- [wms.py](../../src/gis_map_server/api/wms.py)：按 `BBOX / WIDTH / HEIGHT` 每像素地理跨度 × 8 像素计算容差并传入仓储；跨世界/越极点既有行为不变，WFS 不受影响。
- 真实联调：`china-river` 偏移点击（+0.02° lon / +0.01° lat）命中 `Brahmaputra`；远点与海洋点击返回空；`contries` 面内点击仍命中且 169 属性完整；`848 passed`。

## 白模 3D Tiles 联调核对（`extrude_3dtiles` 共用分发）

- 核实 `/3dtiles/{path:path}` 同时承载 `models/{targetDatasetId}/tileset.json` 及同目录 `.glb`（3D Tiles 1.1）/`.b3dm`（3D Tiles 1.0），无需新增路由：`.glb` → `model/gltf-binary`，`.b3dm` → `application/octet-stream`，`tileset.json` → `application/json; charset=utf-8`；透传 S3 `ETag` 与 `Content-Length`，支持 `HEAD`。
- [main.py](../../src/gis_map_server/main.py)、[config.py](../../src/gis_map_server/config.py)：补齐应用层只读 CORS（`CORS_ALLOW_ORIGINS` 默认 `*`；GET/HEAD/OPTIONS；预检回显请求头；暴露 `ETag`、`Content-Encoding`、`Content-Length`、`X-Trace-Id` 等；不启用 credentials），使 Cesium 可跨域直读。
- 2026-12-20 以临时 `model_3d` 数据集 / `3dtiles` 图层（`models/61/`，临时 slug `wm-verify-*`）和 `gis-models` 中最小 `tileset.json`/`.glb`/`.b3dm` 产物完成传输层联调：直连 `8082` 与 Vite 代理 GET/HEAD 均 200，MIME、ETag、CORS 预检通过；验证后已删除临时数据库行与对象。
- 备注：核对时 `gis-processor` 的 `extrude_3dtiles` 真实作业尚未产出；实际白模生成后直接复用同一 `/3dtiles` 路由，无需 map-server 额外改动。`850 passed`。

## 2026-12-22：v1.5 / v1.6 新服务类型端点

### Three.js 单体模型 `GET /models/{path:path}`

- `models.py` 新增 `three_model`（默认协议 `1.0`）、`is_three_model` 与版本归一化；[api/three_models.py](../../src/gis_map_server/api/three_models.py) 按 `artifact_key` 及其同目录前缀选择已发布图层（缺失 `artifact_key` 回退 `{slug}/model.glb`），从 `gis-models` 桶流式分发 `.glb/.gltf/.obj/.mtl/.fbx/.stl/.ply/.bin` 与贴图。
- 精确 MIME、HEAD、ETag、CORS、`?v=` 缓存；`objects.py` 增加单段 HTTP Range（206 / 416 / `Content-Range` / `Accept-Ranges` / HEAD Range）；`reject_encoded_object_path` + `validate_object_subpath` + artifact 前缀边界防穿越。

### 重力数据 `GET /gravity/{slug}/manifest.json` 与 `frames/{filename}`

- `models.py` 新增 `gravity_field`（默认 `1.0`）、`is_gravity_field`；`S3_GRAVITY_BUCKET`（默认 `gis-cog`）配置；[api/gravity.py](../../src/gis_map_server/api/gravity.py) 固定读取 `gravity/{datasetId}/manifest.json` 与 `gravity/{datasetId}/frames/{filename}`。
- 帧文件名严格 `^[0-9]{4}\.(f32|png|json)$`；正确 MIME、HEAD、ETag、CORS、`?v=` 缓存；非法文件名 400、对象不存在 404。

### MVT 矢量瓦片 `GET /mvt/{slug}/{z}/{x}/{y}.pbf`

- `models.py` 新增 `mvt`（默认 `1.0`）、`is_mvt`；[catalog_repo.py](../../src/gis_map_server/db/catalog_repo.py) 新增 `query_mvt_tile`：白名单表 `gis_data.layer_{dataset_id}`、`ST_TileEnvelope(%s,%s,%s)`、`ST_AsMVTGeom(...,4096,64,true)`、`ST_AsMVT`；主键优先，非几何属性按白名单最多 32 列（宽表裁剪）。
- [api/mvt.py](../../src/gis_map_server/api/mvt.py)：MVT MIME、gzip（`Vary: Accept-Encoding`）、强 ETag/If-None-Match→304、空瓦片 204、`?v=` 匹配 immutable/否则短缓存、z/x/y 范围校验与图层类型过滤。真实 `contries`（169 属性列）瓦片 z0/z1/z3 均 200，gzip 解压一致、304 通过。

### WMS `GetLegendGraphic`

- [wms.py](../../src/gis_map_server/api/wms.py)：`REQUEST=GetLegendGraphic&LAYER={slug}&FORMAT=image/png`；从样式 XML 读取 Mapnik 属性或 `CssParameter` 的 `fill`/`stroke` 颜色绘制 256×64 RGBA 色块图例；无 `style_key`/样式不可用返回透明 PNG 200；缺参/多图层/格式错误 400、未知图层 404；`Cache-Control: no-store`。

### 验证

- 单元测试 `881 passed`；`ruff check .`、`ruff format --check .` 通过；镜像已重建并重启，容器 healthy。
- 真实联调：临时 Three.js（`three_model`）/重力数据（`gravity_field`）数据集、图层与 `mvt` 图层（复用 `contries` 数据表）验证全部端点、CORS、缓存、Range、gzip、304、HEAD、图例颜色/透明兜底均通过；临时 DB 行与 S3 对象已清理。

## 2026-12-22：V7 资产类别收敛核对

- `models.py`：移除 `_infer_service_type` 中按 `category='three_model'` 推导服务类型的旧分支；资产类别统一为 `model_3d`，3D 分发只按 `service_type` 选择：`service_type='3dtiles'` → `/3dtiles/{path}`，`service_type='three_model'` → `/models/{path}`。两条路由的选层、版本刷新与 artifact 归属校验均不读取 `category`；本仓库无 SQL 文件，部署脚本亦无 `category='three_model'` 判断。
- 测试：[test_three_models.py](../../tests/test_three_models.py) 的 `three_model` 图层夹具改为 `category='model_3d'`，并新增 V7 双服务分发回归（同为 `category='model_3d'` 的 `3dtiles` 与 `three_model` 图层分别请求 `/3dtiles` 与 `/models`，互串路径 404）；[test_models.py](../../tests/test_models.py) 覆盖两类 `service_type` 同属 `model_3d`、缓存往返与旧类别不再参与推导。
- 文案：README、[.env.example](../../.env.example)、配置/源码注释、FastAPI summary、404/400 错误文案及归档统一改称「重力数据」；技术编码仍为 `gravity_field`、路由仍为 `/gravity`，日志事件名 `gravity_manifest`/`gravity_frame` 不变。
- 验证：`883 passed`；`ruff check .`、`ruff format --check .` 通过；镜像 `gis-map-server:local` 已重建并 force-recreate，容器 `healthy`。
- 真实 V7 联调（库内 Flyway 已至 V7，`category='three_model'` 被 CHECK 约束拒绝）：临时插入两条 `category='model_3d'` 数据集/图层（分别 `service_type='3dtiles'` 与 `three_model`）并上传临时产物——`/3dtiles` 的 `tileset.json`/`.glb`/`.b3dm`（MIME、immutable、CORS、HEAD、OPTIONS 预检）与 `/models` 的 `.glb`/贴图（MIME、immutable、Range 206、CORS、HEAD、OPTIONS 预检）均通过；两条路由互串均 404；未知重力图层返回 404「重力数据图层不存在或尚未就绪」。临时 DB 行与 S3 对象已清理。

## 2026-12-23：v1.9 地质模型、地质贴图与预切片影像瓦片直出

### 地质模型产物 `GET/HEAD /geology/{layerId}/{path:path}`

- `models.py` 新增 `geology_model` 服务类型（默认协议 `1.0`）、`is_geology_model` 与 `is_pretiled_imagery`；`objects.py` 新增 `mime_type_for_geology_model`、`mime_type_for_geology_texture` 及 `stream_object_response(..., allow_not_modified=True)` 条件请求支持。
- [api/geology.py](../../src/gis_map_server/api/geology.py)：按规范正整数 `gis_layers.id`（不接受 slug，非法 400）选择已发布 `geology_model` 图层；固定从 `S3_MODELS_BUCKET` 读取 `geology/{dataset_id}/{path}`；严格校验相对路径、拒绝 URL 编码、`..`、绝对路径、反斜杠、控制字符、空段/`.` 段与 `/vsi`；支持 `?v=` 回源刷新、`immutable`/短缓存、HEAD、ETag/If-None-Match→304、CORS；`.glb`/`.gltf`/`.json`/`.bin` 精确 MIME；对象不存在 404、存储故障 503，校验/未发布层不访问对象存储。
- 私有图层鉴权：Nginx 示例新增 `/geology/(?<gis_geology_layer_id>[0-9]+)/` 的 `$gis_auth_layer` 捕获，以及 `/geology/` 大二进制流式直传与小对象缓存两个 location 的 `auth_request /_auth` + `X-Tenant-Id` 透传示例；控制面 `check-layer` 需扩展接受数字 `gis_layers.id`。

### 地质贴图素材 `GET/HEAD /styles/geology-textures/{path:path}`

- [api/geology_textures.py](../../src/gis_map_server/api/geology_textures.py)：固定从 `S3_STYLES_BUCKET` 读取 `geology-textures/{path}`；原始路径含 `%` 一律 400，并严格校验相对路径/前缀；扩展名白名单 `.png/.webp/.jpg/.jpeg/.svg`（未知在访问存储前 400），MIME 由白名单扩展名精确确定，不信任对象 `Content-Type`；SVG 附防御性 CSP；所有成功响应短缓存（`?v=` 仅校验格式与 URL 隔离，不签发 immutable）、支持 ETag/If-None-Match→304、HEAD 与 CORS。

### 预切片影像瓦片 `GET/HEAD /tiles/{slug}/{z}/{x}/{y}.{ext}`

- [api/tiles.py](../../src/gis_map_server/api/tiles.py)：路由改为 `.{ext}`；仅服务 `wms_wmts` 已发布图层。非预切片分支保持原 PNG 渲染、`@2x`、透明空瓦片、S3 二级缓存与内容 ETag/304 语义不变；非 PNG 扩展在渲染前 400。
- 预切片分支（`category='imagery'` 且安全 `artifact_key` 以 `tiles/` 开头）从 `S3_COG_BUCKET` 读取 `{artifact_key}/{z}/{x}/{y}.{ext}`，不读 `style_key`、不调用 Mapnik、不读写 `gis-tiles`。请求扩展名 `png/webp/jpg`；合法 `meta_json.tileFormat`（缺失/非法时兼容 `format`，忽略空白/前导点/大小写，`jpeg` 兼容 `.jpeg`/`.jpg`）为权威主格式，URL 扩展名仅在主格式对象不存在时回退；MIME 以实际命中对象为准。支持 `?v=` immutable/短缓存/陈旧 404、S3 ETag 透传与 If-None-Match→304、HEAD、CORS；对象不存在或坐标越界返回 `404 TILE_NOT_FOUND`，非法 artifact 返回 `404 LAYER_NOT_FOUND`，预切片 `@2x` 返回 400，存储故障 503 且不触发回退；指标按 `cache_status='bypass'` 记录。
- Nginx 瓦片 regex 同步允许 `webp`/`jpg`（`@2x` 仍仅 PNG），新增 `/styles/geology-textures/` 公开缓存 location；README 与 [开发任务与接口契约.md](../开发任务与接口契约.md) 更新至 v1.9。
- 验证：`1159 passed`；`ruff check .`、`ruff format --check .` 通过。新增 [test_geology.py](../../tests/test_geology.py)、[test_geology_textures.py](../../tests/test_geology_textures.py)、[test_pretiled_tiles.py](../../tests/test_pretiled_tiles.py)，并扩展 [test_models.py](../../tests/test_models.py)。真实计算面产物（`build_geology_model` / 预切片 ZIP 入库）上线后按上述契约复测。
