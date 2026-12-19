# GIS 微服务与集群架构设计说明书

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 编制日期 | 2026-12-19 |
| 文档状态 | 设计定稿（待实施） |
| 适用范围 | 在现有 `gis-console-server` 基础上拆分 GDAL 地理处理与 Mapnik OGC/瓦片服务，引入 RustFS 对象存储，支持企业级 K8s 集群并向下兼容单机 Podman/Compose 部署 |

## 1. 设计目标与演进原则

| 原则 | 说明 |
|---|---|
| 三面解耦 | 拆分为控制面（`gis-console-server`）、计算面（`gis-processor` / GDAL）、出图面（`gis-map-server` / Mapnik），避免重型 C/C++ 原生库与 JVM 进程耦合 |
| 集群优先、兼容单机 | 同一套业务代码与容器镜像，仅通过配置与编排（Compose vs Helm Chart）切换单机与企业级集群，不硬编码 K8s 私有 API |
| 标准协议解耦 | 统一依赖 S3（对象存储）、PostgreSQL/PostGIS（元数据与空间库）、AMQP（异步任务）、HTTP/OGC（对外服务）标准协议，便于无缝替换客户既有底座 |
| 契约先行 | 提前固化对象桶规划、Schema/DDL、消息体与缓存失效规则，三个独立仓库并行开发互不阻塞 |

## 2. 总体集群拓扑

### 2.1 架构图

```mermaid
flowchart TB
  Client["Web 前端 / QGIS / ArcGIS / 第三方系统"]:::edge
  GW["统一网关 (企业: APISIX/Ingress+CDN | 单机: Nginx)"]:::edge

  subgraph Control["控制面 (无状态 N 副本)"]
    API["gis-console-server (Java 25 / Spring Boot)"]:::api
  end

  subgraph Serving["出图面 (无状态 M 副本, HPA 按 CPU 扩缩)"]
    MAP["gis-map-server (Python/FastAPI + Mapnik)"]:::api
  end

  subgraph Compute["计算面 (无公网入口, 按规格分池)"]
    WL["gis-processor-light (GDAL 轻量池)"]:::worker
    WH["gis-processor-heavy (GDAL 重型池)"]:::worker
  end

  subgraph Infra["数据与基础设施底座"]
    REDIS[("Redis (限流 / 会话 / 元数据缓存)")]:::db
    MQ[("RabbitMQ (Quorum+DLQ)")]:::db
    S3[("RustFS 集群 (S3 协议)")]:::db
    PGB["PgBouncer 连接池"]:::db
    PGM[("PostgreSQL 18 + PostGIS 主库")]:::db
    PGR[("PostGIS 只读从库")]:::db
  end

  Client --> GW
  GW -->|"/api/v1/**"| API
  GW -->|"/tiles/** /ogc/**"| MAP
  GW -. "auth_request (私有图层/API Key)" .-> API

  API --> REDIS
  API --> PGB
  API -->|"Outbox 投递"| MQ
  API -->|"写 raw / styles / uploads"| S3

  MQ --> WL
  MQ --> WH
  WL -->|"拉 raw / 推 cog"| S3
  WH -->|"拉 raw / 推 cog"| S3
  WL -->|"写 gis_data & 回写任务"| PGB
  WH -->|"写 gis_data & 回写任务"| PGB

  MAP -->|"读样式 & COG Range 读"| S3
  MAP -->|"只读查元数据/空间表"| PGR
  MAP --> REDIS

  PGB --> PGM
  PGM -. "流复制" .-> PGR

  classDef edge fill:#F1F5F9,stroke:#475569,color:#0F172A
  classDef api fill:#DCFCE7,stroke:#16A34A,color:#14532D
  classDef worker fill:#E0F2FE,stroke:#0284C7,color:#0C4A6E
  classDef db fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95
```

### 2.2 三服务职责边界

| 服务 | 技术栈 | 核心职责 | 暴露方式 | 独立仓库 |
|---|---|---|---|---|
| `gis-console-server` | Java 25 / Spring Boot 4.2 | 控制面：鉴权与 RBAC、多租户、数据集/图层/样式元数据、异步任务编排、现有博客/作品集 API | `/api/v1/**`（经网关代理） | 是（当前仓库） |
| `gis-processor` | Python + GDAL | 计算面：元数据探测、投影转换、矢量入 PostGIS、栅格转 COG、裁剪/缓冲区/叠加分析 | **不对外暴露**，仅消费任务队列 | 是（建议新建） |
| `gis-map-server` | Python/FastAPI + Mapnik | 出图面：只读无状态渲染 XYZ/WMTS、WMS 1.3.0、只读 WFS | `/tiles/**`、`/ogc/**`（经网关代理与缓存） | 是（建议新建） |

## 3. 三大服务详细设计

### 3.1 `gis-console-server`（控制面）

在现有单管理员博客服务基础上演进为企业控制面，只负责“人、权限、元数据、编排”，不执行像素渲染与重型空间运算。

- **权限演进**：从单管理员短时 JWT 演进为 **RBAC + 多租户**；保留 JWT 供 Web 控制台使用，新增可吊销的 **API Key** 供 QGIS、ArcGIS 及第三方系统直连 WMS/WFS；提供内部接口 `/internal/auth/check-layer` 供网关 `auth_request` 做图层级鉴权。
- **样式管理**：保存图层样式配置，校验合法性后生成标准 **Mapnik XML** 写入 RustFS `gis-styles` 桶，并原子递增 `gis_layers.style_version`。
- **现有单机假设的 4 处集群化改造**：

| 现有类 / 配置 | 当前单机实现 | 集群化改造方案 |
|---|---|---|
| `UploadServiceImpl` | 写入本地 `UPLOAD_DIR` | 抽象 `ObjectStorageClient`（AWS SDK v2，开启 `pathStyleAccessEnabled`），统一写 RustFS / S3 |
| `LoginRateLimiter` | 内存 `ConcurrentHashMap` + Bucket4j | 抽象限流接口，单机保留内存实现，集群切换 Redis + Bucket4j 或下沉至网关 |
| `ClientIpResolver` | 仅信任 `127.0.0.1` / `::1` | 支持配置可信代理 CIDR 网段（Ingress / APISIX / SLB 地址段），继续忽略不可信 `X-Forwarded-For` 首段 |
| `spring.flyway.enabled` | 应用启动时自动执行迁移 | 集群置为 `false`，改为 K8s `pre-upgrade` Job / InitContainer 独立执行迁移，避免多副本并发抢锁 |

### 3.2 `gis-processor`（计算面，GDAL）

- **基础镜像与运行身份**：基于官方 `ghcr.io/osgeo/gdal` 固定版本标签构建（禁止 `latest`），容器内非 root 用户运行。
- **双队列与 Worker 池隔离**：
  - `gis.jobs.light`：文件探测（`gdalinfo` / `ogrinfo`）、小矢量入库、缩略图生成；高并发、小内存。
  - `gis.jobs.heavy`：大栅格重投影与转 **COG**（`gdalwarp` + `gdal_translate -of COG`）、大矢量入库、复杂空间分析；低并发、高内存上限，防止单个大任务 OOM 拖垮轻量任务。
  - 单机部署时可用 1 个容器同时消费双队列；集群部署时拆为两个独立规格的 Deployment 分别扩缩容（超重任务可扩展为按任务拉起的 K8s Job）。
- **执行模型（防 C++ 内存泄漏）**：
  - 消费任务后从 RustFS `gis-raw` 下载原始文件至节点本地临时盘（K8s `emptyDir` / 临时目录）。
  - 通过**独立子进程**调用 GDAL CLI 或隔离脚本，强制设置单任务超时与内存上限；子进程退出后彻底释放原生内存，并清理临时文件。
- **标准化处理产物**：
  - **矢量（Shapefile / GeoJSON / GPKG）**：`ogr2ogr` 统一重投影为 `EPSG:4326`，导入 PostGIS `gis_data.layer_<id>` 并创建 GIST 索引。
  - **栅格（GeoTIFF 等）**：统一产出带内部金字塔的 **COG（Cloud Optimized GeoTIFF）**，上传至 RustFS `gis-cog`。
  - 处理完成后更新 `gis_datasets`（`bbox`、`srid`、`meta_json`、`status=ready`）与 `gis_jobs`（进度、耗时、产物 Key）。
- **安全红线**：
  - **严禁**将用户输入的外部 URL 传给 GDAL（禁用 `/vsicurl/`、外部 `/vsis3/` 等虚拟路径），仅允许读取控制面校验后写入 `gis-raw` 的内部对象 Key，杜绝 SSRF。
  - 压缩包解压强制校验 Zip Slip（路径穿越）与解压总大小上限（防压缩炸弹）。

### 3.3 `gis-map-server`（出图面，Mapnik）

- **并发与缓存模型**：Mapnik 的 `Map` 对象**非线程安全**。采用 Gunicorn/Uvicorn **多进程（建议每 CPU 核心 1 进程）+ 进程内 LRU 缓存 `Map` 对象**（键为 `layerId:styleVersion`）。样式或数据更新后 `style_version` 递增，新请求自然加载新版 XML，无需重启或广播清缓存。
- **字体与符号一致性**：常用中文字体（如 Noto Sans CJK）直接打入容器镜像；自定义 SVG 符号随样式 XML 存放于 RustFS `gis-styles`，进程按需拉取至本地只读缓存。
- **数据源直连优化**：
  - **矢量图层**：Mapnik `postgis` 插件经 **PgBouncer** 连接 **PostGIS 只读从库**（使用独立只读账号，仅授权 `gis_data` Schema 的 `SELECT`）；生成的 Mapnik XML 显式写入 `srid` 与 `extent`（取自 `gis_datasets`），避免每次查询全表估算范围。
  - **栅格图层**：Mapnik `gdal` 插件通过内网 S3 端点 + `/vsis3/` 直读 RustFS `gis-cog`，利用 COG 内部金字塔执行 HTTP Range 按需读块，无需下载整文件。
- **对外协议端点**：
  - **XYZ / WMTS**：`GET /tiles/{layerId}/{z}/{x}/{y}.png?v={styleVersion}`（主通道）。
  - **WMS 1.3.0**：`GET /ogc/wms`（`GetCapabilities`、`GetMap` 由 Mapnik 渲染；`GetFeatureInfo` 查 PostGIS 返回属性）。
  - **WFS（只读）**：`GET /ogc/wfs`（查 PostGIS 返回 GeoJSON / GML）。
- **防拖库与保护硬限制**：
  - `GetMap` 单次出图尺寸上限 `2048×2048`。
  - 校验合法瓦片层级（遵循图层 `min_zoom` / `max_zoom`，全局硬上限如 `0–20`）。
  - WFS 单次最大返回要素数上限（默认 `1000`）。
  - 单次渲染强制超时与熔断。
- **三级瓦片缓存**：网关/CDN 缓存 → RustFS `gis-tiles` 持久化缓存（可选，路径 `{layerId}/{version}/{z}/{x}/{y}.png`）→ Mapnik 实时渲染。URL 携带 `?v={styleVersion}`，版本变更后全链路自然失效。

## 4. 存储与数据契约

### 4.1 RustFS（S3 协议）桶规划

对象存储默认采用 **RustFS**（Rust 编写、Apache 2.0 协议、兼容 S3 API 与纠删码，自带管理控制台，同时支持单节点与分布式集群）。业务代码仅依赖标准 S3 SDK，不绑定私有 API，企业机房已有 Ceph RGW、OBS 或 OSS 时仅需切换环境变量（`S3_ENDPOINT`、AK/SK、Region）。

| 桶名 | 写入方 | 读取方 | 用途与生命周期策略 |
|---|---|---|---|
| `gis-raw` | `gis-console-server` | `gis-processor` | 原始上传压缩包/栅格/矢量；按业务规则配置生命周期过期清理 |
| `gis-cog` | `gis-processor` | `gis-map-server` | 成品 COG 栅格（只读供 Mapnik `/vsis3/` Range 读取） |
| `gis-styles` | `gis-console-server` | `gis-map-server` | Mapnik XML 样式文件与 SVG 符号 |
| `gis-tiles` | `gis-map-server` | 网关 / `gis-map-server` | 可选瓦片缓存，Key 规范 `{layerId}/{version}/{z}/{x}/{y}.png` |
| `gis-uploads` | `gis-console-server` | 网关 | 博客/作品集封面与正文图片（替换原本地 `./uploads`） |

> 数据库中**只存对象 Key**（如 `cog/123.tif`），严禁写入宿主绝对路径。

### 4.2 PostgreSQL Schema 与核心表契约

在现有库 `onion_code_lab` 中划分两个 Schema，并通过独立账号隔离权限：

- `public`：现有博客/认证表 + 新增 GIS 控制面表（`gis_datasets`、`gis_layers`、`gis_jobs`）。
- `gis_data`：仅存放由 `gis-processor` 导入的空间表（统一命名为 `layer_<dataset_id>`）。`gis-map-server` 使用独立只读账号，仅授予 `gis_data` 的 `SELECT` 权限。

以下三张核心表拟通过后续 Flyway 迁移脚本 `V3__gis_catalog.sql` 落地（只增不改）：

#### `gis_datasets` 数据集表
| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `bigint identity` | 主键 | 数据集 ID |
| `tenant_id` | `bigint` | 非空、默认 0 | 租户 ID（单租户期固定为 0） |
| `name` | `varchar(160)` | 非空 | 数据集名称 |
| `data_type` | `varchar(16)` | 非空、CHECK `vector`/`raster` | 数据类型 |
| `raw_key` | `varchar(500)` | 非空 | RustFS `gis-raw` 对象 Key |
| `cog_key` | `varchar(500)` | 可空 | RustFS `gis-cog` 对象 Key（栅格） |
| `table_name` | `varchar(120)` | 可空 | 空间表名，如 `gis_data.layer_12`（矢量） |
| `srid` | `int` | 可空 | 空间参考 SRID（矢量统一 `4326`） |
| `bbox` | `double precision[4]` | 可空 | `[minLng, minLat, maxLng, maxLat]` |
| `meta_json` | `jsonb` | 非空、默认 `{}` | 字段结构、波段统计、要素数等元数据 |
| `status` | `varchar(16)` | 非空、CHECK `processing`/`ready`/`failed` | 状态 |
| `created_at` / `updated_at` | `timestamptz` | 非空、默认 `now()` | 审计时间 |

#### `gis_layers` 发布图层表
| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `bigint identity` | 主键 | 图层 ID |
| `tenant_id` | `bigint` | 非空、默认 0 | 租户 ID |
| `dataset_id` | `bigint` | 非空、外键 `gis_datasets` | 关联数据集 |
| `slug` | `varchar(120)` | 非空、唯一 | 图层 URL 唯一标识 |
| `name` | `varchar(160)` | 非空 | 图层显示名称 |
| `style_key` | `varchar(500)` | 可空 | RustFS `gis-styles` 中的 Mapnik XML Key |
| `style_version` | `int` | 非空、默认 1 | 样式/数据版本号，变更原子 `+1` |
| `visibility` | `varchar(16)` | 非空、CHECK `public`/`private` | 可见性 |
| `min_zoom` / `max_zoom` | `int` | 非空、默认 `0` / `18` | 合法瓦片缩放层级 |
| `enabled` | `boolean` | 非空、默认 `true` | 是否对外发布 |
| `created_at` / `updated_at` | `timestamptz` | 非空、默认 `now()` | 审计时间 |

#### `gis_jobs` 异步任务表
| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `bigint identity` | 主键 | 任务 ID |
| `tenant_id` | `bigint` | 非空、默认 0 | 租户 ID |
| `dataset_id` | `bigint` | 可空、外键 `gis_datasets` | 关联数据集 |
| `job_type` | `varchar(40)` | 非空 | 任务类型，如 `ingest_vector`、`build_cog`、`clip` |
| `queue` | `varchar(16)` | 非空、CHECK `light`/`heavy` | 目标队列 |
| `params_json` | `jsonb` | 非空、默认 `{}` | 处理参数 |
| `status` | `varchar(16)` | 非空、CHECK `pending`/`running`/`succeeded`/`failed`/`canceled` | 任务状态 |
| `progress` | `int` | 非空、默认 `0` | 进度 `0–100` |
| `worker_id` | `varchar(120)` | 可空 | 当前执行 Worker 标识 |
| `lease_until` | `timestamptz` | 可空 | 租约到期时间（防 Worker 宕机僵死） |
| `retry_count` | `int` | 非空、默认 `0` | 已重试次数 |
| `error_message` | `text` | 可空 | 失败摘要 |
| `trace_id` | `varchar(64)` | 可空 | 全链路追踪标识 |
| `created_at` / `updated_at` | `timestamptz` | 非空、默认 `now()` | 创建与更新时间 |

### 4.3 异步任务消息契约（Transactional Outbox + RabbitMQ）

- **队列命名**：`gis.jobs.light`、`gis.jobs.heavy`（均启用 Quorum 队列持久化）及死信队列 `gis.jobs.dlq`。
- **一致性投递**：`gis-console-server` 在同一数据库事务内写入 `gis_datasets`、`gis_jobs` 及 Outbox 记录，后台投递器可靠发布至 RabbitMQ，避免“库写成功但消息丢失”。
- **消息体 JSON 示例**：

```json
{
  "jobId": 1024,
  "datasetId": 88,
  "jobType": "build_cog",
  "traceId": "8f6c2d1e-4b7a-4c3d-9e21-5a0b7c9d1e2f"
}
```

- **幂等与租约回收**：`gis-processor` 消费消息后必须凭 `jobId` 对 `gis_jobs` 执行条件抢占并设置 `worker_id` 与 `lease_until`；重复投递时若状态已为 `succeeded` 直接确认跳过；定时巡检将租约超时的 `running` 任务重置为 `pending` 或标记失败（超出最大重试次数则入 DLQ）。
- **单机降级兼容**：无 RabbitMQ 的极简部署下，Worker 可切换为直接对 `gis_jobs` 执行 `SELECT ... FOR UPDATE SKIP LOCKED` 轮询消费，任务表契约完全不变。

## 5. 安全、可观测性与稳定性治理

| 维度 | 设计要求 |
|---|---|
| 多级鉴权 | 控制台使用 JWT（可演进 Refresh Token + Redis 吊销）；桌面端/第三方使用 API Key；网关统一通过 `auth_request` / `ext_authz` 校验私有图层权限 |
| 全链路追踪 | 延续现有 `X-Trace-Id`，企业级接入 **OpenTelemetry**，经 RabbitMQ Header 贯穿网关 → Java → Python GDAL → Mapnik |
| 监控指标 | 接入 Prometheus + Grafana：出图 P95/P99 耗时、瓦片缓存命中率、GDAL 队列积压/失败率/内存峰值、PgBouncer 连接池水位与慢查询 |
| 结构化日志 | 三个服务统一向 stdout 输出 JSON 日志（含 `traceId`、`service`、`level`），由日志采集器统一汇总 |
| 探针与优雅停机 | 所有服务提供 `liveness` / `readiness` 探针，配置合理 `terminationGracePeriodSeconds` 确保在途任务安全收尾或释放租约 |
| 离线交付 | 三个独立镜像固定基础版本并推送企业私有 Harbor，配置与密钥全部外置（环境变量 / K8s Secret / Vault） |

## 6. 单机与企业集群部署对照

| 能力项 | 单机模式（Podman / Compose） | 企业级集群（Kubernetes + Helm Chart） |
|---|---|---|
| 服务副本 | 3 个镜像各 1 容器 | 同一套镜像，多副本 Deployment + HPA |
| 对象存储 | 1 个单节点 RustFS 容器 | RustFS 分布式集群（或客户既有 Ceph RGW / OSS / S3） |
| 数据库 | 1 个 PostGIS 单实例 | Patroni / CloudNativePG 主从高可用 + PgBouncer |
| 消息队列 | 单机 RabbitMQ（或切换 PG `gis_jobs` 轮询） | RabbitMQ Quorum 集群 + 死信队列 DLQ |
| 缓存与限流 | 内存 Bucket4j 或单机 Redis | Redis 集群 + 网关全局限流 |
| 入口与瓦片缓存 | 现有 Nginx（开启 `proxy_cache`） | APISIX / Kong / Ingress + CDN |
| 可观测性 | `X-Trace-Id` + 容器日志 | OpenTelemetry + Prometheus/Grafana + JSON 日志 |
| Flyway 迁移 | `spring.flyway.enabled=true` | `false`，由 K8s `pre-upgrade` Job 单独执行 |
| 交付形式 | `docker-compose.yml` 一键部署 | 统一 Helm Chart（支持内网离线安装） |

## 7. 分阶段实施路线

| 阶段 | 里程碑 | 关键交付物 |
|---|---|---|
| 阶段 1 | 控制面集群化就绪 | `ObjectStorageClient`（对接 RustFS）、可信代理 CIDR 配置、Redis 限流抽象、Flyway 独立开关、`V3__gis_catalog.sql` 迁移脚本 |
| 阶段 2 | 计算面与出图面闭环 | 新建 `gis-processor`（GDAL 双队列 + COG/PostGIS 入库）与 `gis-map-server`（Mapnik 多进程 LRU + XYZ/WMS/WFS），跑通“上传 → 处理 → 发布 → 出图”单机 Compose 闭环 |
| 阶段 3 | 企业级治理与集群交付 | RBAC + 多租户 + API Key + 网关 `auth_request`、PostGIS 主从读写分离 + PgBouncer、OpenTelemetry + Prometheus 监控、离线 Helm Chart 打包与压测验收 |
