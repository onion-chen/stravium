# GIS 地理信息管理平台架构与契约设计说明书

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.2 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `stravium` Monorepo（`apps/console-web` + `services/console-server` + `services/map-server` + `services/processor`） |

## 1. 平台定位与四服务解耦架构

物理上合并为单一 Monorepo（`stravium`），**逻辑、构建、端口与部署仍严格保持三后端 + 单前端解耦**：

```mermaid
flowchart TB
  Client["前端控制台 (apps/console-web) / QGIS / ArcGIS / Cesium"]:::edge
  GW["统一网关 (企业: APISIX/Ingress+CDN | 单机: Nginx / Vite)"]:::edge
  API["services/console-server (Java 25 / Spring Boot 4.2 控制面 :8081)"]:::api
  MAP["services/map-server (Python / FastAPI / Mapnik 出图分发面 :8082)"]:::api
  PROC["services/processor (Python / GDAL 异步计算面 :9090)"]:::worker
  S3[("RustFS (S3): raw / cog / terrain / models / styles")]:::db
  PG[("PostgreSQL 18 + PostGIS 3.7 (public / gis_core / gis_data)")]:::db
  MQ[("RabbitMQ (Quorum+DLQ) / PG 轮询")]:::db

  Client --> GW
  GW -->|"/api/v1/**"| API
  GW -->|"/tiles /ogc /terrain /3dtiles /models /gravity /geology /styles"| MAP
  GW -. "auth_request" .-> API
  API --> PG
  API --> MQ
  API --> S3
  MQ --> PROC
  PROC --> S3
  PROC --> PG
  MAP --> S3
  MAP --> PG

  classDef edge fill:#F1F5F9,stroke:#475569,color:#0F172A
  classDef api fill:#DCFCE7,stroke:#16A34A,color:#14532D
  classDef worker fill:#E0F2FE,stroke:#0284C7,color:#0C4A6E
  classDef db fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95
```

## 2. 六大空间资产模型

| `category` | 资产类型 | 典型原始格式 | 异步算子（`job_type`） | 标准化产物与落点 | 支持发布 `service_type` |
|---|---|---|---|---|---|
| `vector` | 矢量数据 | Shapefile zip / GeoJSON / GPKG | `probe`、`ingest_vector`、`clip`、`buffer` | PostGIS `gis_data.layer_<id>`（EPSG:4326 + GIST 索引） | `wms_wmts`、`wfs`、`mvt` |
| `imagery` | 栅格数据 | GeoTIFF / 航拍卫星图 / 预切片瓦片 ZIP | `probe`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`（按 `.zip` 自动分流） | RustFS `gis-cog`（COG 金字塔或 `tiles/{datasetId}` 静态切片） | `wms_wmts` |
| `terrain` | 地形数据 | DEM / GeoTIFF / 预切片地形 ZIP | `probe`、`build_terrain`、`ingest_terrain_tiles`（按 `.zip` 自动分流） | RustFS `gis-terrain`（Quantized-Mesh / Terrain-RGB） | `terrain` |
| `model_3d` | 三维模型 | 3D Tiles / glTF / GLB / OBJ / FBX / STL / PLY / OSGB / ZIP | `probe`、`package_3dtiles`、`ingest_three_model`、`convert_model_3d` | RustFS `gis-models`（按后缀自动分流） | `3dtiles`、`three_model` |
| `gravity_field` | 重力数据 | NetCDF `.nc`/`.nc4` / GeoTIFF / `.gfc`/`.shc` / CSV / JSON / ZIP | `probe`、`ingest_gravity_field` | `S3_GRAVITY_BUCKET`（默认 `gis-cog`，`gravity/{datasetId}/manifest.json` + `frames/XXXX.f32`） | `gravity_field` |
| `geology` | 地质模型 | 双表 ZIP / 双 Sheet XLSX / 单表 CSV | `probe`、`build_geology_model` | RustFS `gis-models`（`geology/{datasetId}/manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`） | `geology_model` |

## 3. RustFS（S3 协议）五桶规划

| 桶名 | 写入方 | 读取方 | 用途 |
|---|---|---|---|
| `gis-raw` | `console-server` | `processor` | 原始上传包 |
| `gis-cog` | `processor` | `map-server` | 影像 COG 成品（Mapnik `/vsis3/` Range 读） |
| `gis-terrain` | `processor` | `map-server` / 网关 | 地形瓦片成品（`layer.json` + 地形块） |
| `gis-models` | `processor` / 控制台 | `map-server` / 网关 | 三维模型 3D Tiles 与地质模型成品 |
| `gis-styles` | `console-server` | `map-server` | Mapnik XML 样式（`${PG_READ_*}` 占位）及地质岩性贴图素材 |

## 4. 数据库迁移概览（Flyway `V1`–`V13`）

- `V1`–`V3`：基础表初始化、字段增强与三层 Schema 隔离（`public` / `gis_core` / `gis_data`）
- `V4`–`V5`：图层 `service_version` 与 `mvt` 服务类型
- `V6`–`V8`：三维模型/重力场整合与地质模型/配色贴图方案表
- `V9`–`V10`：逻辑目录树与 API Key 按服务/文件夹授权
- `V11`：数据工坊（Toolbox）工作目录与任务表
- `V12`：目录表拆分（`gis_dataset_folders` / `gis_service_folders`）
- `V13`：矢量样式模板库（`vector_style_templates`）

## 5. 控制面 REST 端点总览

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/api/v1/ping` | 匿名 | 连通性与统一响应探针 |
| GET | `/api/v1/open/layers` | 匿名 / `X-API-Key` | 对外服务目录 |
| GET | `/api/v1/open/catalog` | `X-API-Key`（必填） | 树状/平铺分页服务目录（`mode=tree\|flat`，`size≤50`） |
| POST | `/api/v1/auth/challenge`、`login` | 匿名 | 动态 PoW 挑战与登录签发 2h HS256 JWT |
| GET | `/api/v1/auth/me` | Bearer | 当前用户信息 |
| GET | `/api/v1/admin/overview` | Bearer | 工作台概览聚合统计 |
| GET | `/api/v1/admin/crs` | Bearer | 标准坐标系（CRS）只读目录查询 |
| GET/POST/DELETE | `/api/v1/admin/datasets[/{id}]` | Bearer | 六大空间资产数据集管理（含 `/upload`、`/presign`、`/{id}/field-stats`） |
| GET/POST/PATCH/DELETE | `/api/v1/admin/folders[/{id}]` | Bearer | 数据集目录与服务目录树管理（V12 拆分，支持 `scope` 作用域） |
| GET/POST/PUT/DELETE | `/api/v1/admin/style-templates[/{id}]` | Bearer | QGIS 风格矢量样式模板库（内置 6 套 + 自定义 CRUD，V13） |
| GET/POST/PUT/DELETE | `/api/v1/admin/layers[/{id}]` | Bearer | 图层发布、样式配置、`styleVersion` 递增、`/preview` 与 `/{id}/legend` 自动图例 |
| GET/POST/PUT/DELETE | `/api/v1/admin/geology/{templates,validate,textures,schemes}` | Bearer | 地质模型模板、质检、岩性贴图与配色方案管理 |
| GET/POST | `/api/v1/admin/jobs[/{id}[/retry\|/cancel]]` | Bearer | 异步任务编排 |
| GET/PUT/POST | `/api/v1/admin/toolbox/{settings,tools,files,files/mkdir,files/inspect-crs,jobs}` | Bearer | 数据工坊算子目录、受控文件浏览、栅格 CRS 探测与任务编排 |
| GET/POST/PUT/DELETE | `/api/v1/admin/api-keys[/{id}]` | Bearer | 长期 API Key 管理（仅存 SHA-256，支持 `/service-tree`） |
| GET | `/internal/auth/check-layer` | 可信代理 CIDR + JWT/API Key | 网关 `auth_request` 鉴权，成功回传 `X-Tenant-Id` |

> 各子服务详细字段与协议契约见：[console-web.md](../contracts/console-web.md)、[map-server.md](../contracts/map-server.md)、[processor.md](../contracts/processor.md)、[geology-model.md](../contracts/geology-model.md)。

## 6. 单机与企业集群切换

| 维度 | 单机（默认） | 企业集群（K8s + Helm） |
|---|---|---|
| `STORAGE_TYPE` | `local` 或单节点 RustFS (`s3`) | RustFS 分布式 / Ceph RGW / OSS (`s3`) |
| `RATE_LIMIT_STORE` | `memory`（Bucket4j 闲置淘汰） | `redis`（Redis + Lua 共享计数） |
| `QUEUE_BACKEND` | `postgres`（Worker 轮询 `gis_jobs`） | `rabbitmq`（Outbox + Quorum 队列 + DLQ） |
| `FLYWAY_ENABLED` | `true` | `false`（K8s `pre-upgrade` Job 独立执行） |
| `TRUSTED_PROXIES` | `127.0.0.0/8,::1/128` | Ingress / APISIX CIDR 网段 |

## 7. 本机开发容器拓扑

本机前置容器由根 [deploy/docker-compose.dev.yml](../../deploy/docker-compose.dev.yml) 管理，全部端口仅绑定 `127.0.0.1`：
`gis-dev-postgis`（`5432`）、`gis-dev-rustfs`（`9000` / `9001`）、`gis-dev-redis`（`6379`）、`gis-dev-rabbitmq`（`5672` / `15672`）。
独立托管容器 `gitea`（`3000` / `2222`）严禁合并进项目 compose。
