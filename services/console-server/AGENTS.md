# AGENTS.md

本文件为在本仓库协作的 AI Agent 提供项目概览、常用命令、分层约定、集群架构规范与本机开发容器清单。

## 项目概览

**GIS Console Server**（`com.gis:gis-console-server`）是**地理信息管理平台控制面后端**，统一管理**矢量数据、栅格数据、地形数据、三维模型、重力数据**五大空间资产，编排异步处理任务（对接独立 GDAL 计算服务 `gis-processor`），发布标准 OGC 与 3D 服务目录（对接独立 Mapnik 出图服务 `gis-map-server`），前端仅维护单一控制台工程（`gis-console-web`）。

| 维度 | 技术选型 |
|---|---|
| 语言 / 构建 | Java 25、Maven |
| 框架 | Spring Boot 4.2.0（webmvc、validation、actuator、security、test） |
| 认证 / 限流 | Spring Security 7（无状态 HS256 JWT + API Key）、Bucket4j / Redis |
| 持久层 / 迁移 | MyBatis-Plus 3.5.18、Flyway、PostgreSQL 18 + PostGIS 3.7 + pg_trgm |
| 对象存储 | AWS SDK v2 S3（`local` / `s3` 双模式，默认对接 RustFS，5 个桶：`gis-raw`、`gis-cog`、`gis-terrain`、`gis-models`、`gis-styles`） |
| 异步队列 | Spring AMQP（`postgres` 轮询 / `rabbitmq` Outbox 双模式） |
| 代码格式 | Spotless `google-java-format` 2.0.0 + `removeUnusedImports` |

## 企业级集群与单机兼容约定

- **三服务拆分边界**：
  - `gis-console-server`（本仓库，控制面）：负责鉴权/API Key、四类资产目录、异步任务编排、Mapnik XML 样式生成与服务目录，不执行像素渲染与重型空间运算。
  - `gis-processor`（独立仓库，计算面）：基于 GDAL，无公网入口，拆分为 `gis.jobs.light` / `gis.jobs.heavy` 双队列隔离；子进程执行防 C++ 内存泄漏，严禁接收外部 `/vsicurl/` 等虚拟路径。
  - `gis-map-server`（独立仓库，出图面）：基于 Mapnik，完全无状态、只读多进程 + 进程内 `(layerId, styleVersion)` LRU 缓存；提供 XYZ/WMTS、WMS 1.3.0、只读 WFS 及地形/3D Tiles 分发。
  - `gis-console-web`（单一前端工程）：仅包含 GIS 控制台（含工作台内置图层预览，无对外公开地图门户），不包含博客/文章/标签/足迹点/作品集功能。
- **一套代码兼容单机与 K8s 集群**（严禁在业务代码中硬编码 K8s 私有 API），仅通过以下环境变量切换：

| 开关 | 单机默认 | 企业级集群（K8s + Helm） |
|---|---|---|
| `STORAGE_TYPE` | `local` 或单节点 RustFS（`s3`） | RustFS 分布式 / Ceph RGW / 云 S3（`s3`） |
| `RATE_LIMIT_STORE` | `memory`（Bucket4j 闲置淘汰 + 兜底桶） | `redis`（Redis + Lua 多副本共享计数） |
| `QUEUE_BACKEND` | `postgres`（Worker 轮询 `gis_jobs`） | `rabbitmq`（Outbox + Quorum 队列 + DLQ） |
| `FLYWAY_ENABLED` | `true`（启动自动迁移） | `false`（由 K8s `pre-upgrade` Job 独立执行） |
| `TRUSTED_PROXIES` | `127.0.0.0/8,::1/128` | Ingress / APISIX / SLB CIDR 网段 |

- **高可用与缓存约定**：
  - 数据库按**三层 Schema** 隔离：`public`（用户认证 `users`、`gis_api_keys`、`flyway_schema_history`）、`gis_core`（业务元数据与任务编排 `gis_datasets`、`gis_layers`、`gis_jobs`、`gis_outbox`）、`gis_data`（GDAL 导入矢量表 `layer_{dataset_id}`）；集群下经 PgBouncer 收口，`gis-map-server` 仅连接只读从库且仅授予 `gis_core.gis_layers`、`gis_core.gis_datasets` 与 `gis_data` 的 `SELECT` 权限；Mapnik XML 中的数据库凭据一律使用 `${PG_READ_*}` 占位符。
  - 对象存储仅存相对 Key，禁止落库绝对路径；RustFS 5 个桶按写入/读取方职责隔离。
  - 私有图层鉴权由网关通过 `auth_request` 调用 `GET /internal/auth/check-layer`（支持 Bearer JWT 与 `X-API-Key`），成功回传 `X-Tenant-Id`。
  - 图层/样式变更原子递增 `style_version`，瓦片与 3D 服务地址统一携带 `?v={styleVersion}` 实现全局缓存自然失效。

## 本机开发环境与已创建容器

- **本机基础工具（禁止将大型软件或容器数据盘安装到 C 盘）**：
  - Docker Desktop：`D:\Docker`；WSL2 镜像与数据盘：`D:\DockerData\wsl`
  - JDK 25：`D:\mise\installs\java\25.0.2`
  - GDAL 与 Mapnik：已通过 `vcpkg` 安装
- **项目前置容器**（由 [deploy/docker-compose.dev.yml](deploy/docker-compose.dev.yml) 管理，全部端口仅绑定 `127.0.0.1`）：

| 容器名 | 镜像 | 本机端口 | 用途说明 |
|---|---|---|---|
| `gis-dev-postgis` | `postgis/postgis:18-3.7` | `127.0.0.1:5432` | PostgreSQL 18.7 + PostGIS 3.7（平台库 `gis_console`） |
| `gis-dev-rustfs` | `rustfs/rustfs:latest` | `9000`（S3 API）/ `9001`（控制台） | S3 兼容对象存储（RustFS） |
| `gis-dev-redis` | `redis:7-alpine` | `127.0.0.1:6379` | 分布式限流与缓存 |
| `gis-dev-rabbitmq` | `rabbitmq:4-management-alpine` | `5672`（AMQP）/ `15672`（管理台） | 异步任务消息队列 |

- **独立代码托管容器**（**严禁合并进 `deploy/docker-compose.dev.yml`**）：

| 容器名 | 镜像 | 本机端口 | 数据卷与数据库 |
|---|---|---|---|
| `gitea` | `gitea/gitea:latest`（28.5.0） | `127.0.0.1:3000`（Web）/ `127.0.0.1:2222`（SSH） | 独立卷 `gitea-data`，仅通过 `deploy_default` 网络复用 PG 18 中的 `gitea` 库 |

> 凭据管理约定：本地容器凭据、Gitea 账号密码与 `JWT_SECRET` 一律通过环境变量或交互传入，**严禁**写入仓库文件。

- **四服务本机端口规划（零冲突）与常驻运行约定**：

| 服务 / 容器 | 端口 | 启动环境变量 / 说明 |
|---|---|---|
| `gis-console-server`（控制面 Java） | `8081` | `SERVER_PORT=8081`（Spring Boot API） |
| `gis-map-server`（Mapnik 出图与 3D/地形分发面） | `8082` | `PORT=8082` / `GUNICORN_BIND=0.0.0.0:8082`（覆盖默认 `8000`） |
| `gis-processor`（GDAL 异步计算面） | `9090` | `METRICS_PORT=9090`（仅内部 `/healthz`、`/readyz`、`/metrics`，无公网业务端口） |
| `gis-console-web`（前端 Vite 开发服务） | `5173` | 代理 `/api/v1` → `127.0.0.1:8081`，`/tiles`、`/ogc`、`/terrain`、`/3dtiles` → `127.0.0.1:8082` |

> 常驻运行红线：本机联调期间必须时刻保持 `gis-console-server` 在 `127.0.0.1:8081` 端口运行；每次修改后端代码后，必须重新打包并重启服务，且通过 `GET http://127.0.0.1:8081/api/v1/ping` 探活确认。

## 常用命令

```bash
mvn -q -DskipTests compile      # 编译
mvn spotless:apply              # 格式化
mvn spotless:check              # 格式校验
mvn test -Dtest=ApiEnvelopeTest # 纯切片测试（无数据库）
mvn verify                      # 全量测试（需 PostGIS + DB_PASSWORD + JWT_SECRET）+ Spotless + 打包
docker compose -f deploy/docker-compose.dev.yml ps  # 查看前置容器状态
```

## 包结构（`com.gis.console`）

- `controller/{open,auth,admin,internal}`：仅协议转换与参数校验，返回 `ApiResponse<T>`（`internal` 仅供可信网关调用）
- `service/{auth,gis}` + `impl/`：业务逻辑、事务边界（读 `readOnly=true`，写读写事务）与 PO/VO 转换
- `mapper/{auth,gis}`：MyBatis-Plus `BaseMapper`
- `entity/{auth,gis,common}`：PO 与 `dto/`、`vo/`（DTO/VO 优先 Java `record`）
- `storage`：`ObjectStorageClient`、`StorageProperties`、`LocalObjectStorageClient`、`S3ObjectStorageClient`
- `common`、`common/page`、`config`、`security`、`mybatis`（含 `DoubleArrayTypeHandler`、`PgJsonbTypeHandler`）

## 核心开发红线

- **不使用 Lombok**，全部构造器注入；类与关键方法写中文 Javadoc；提交前必须通过 `mvn spotless:check`。
- 数据访问仅用 MyBatis-Plus / Mapper XML（禁止 `JdbcTemplate`、JPA、裸 JDBC，XML 参数一律 `#{}`）；Flyway 迁移脚本只增不改。
- `ClientIpResolver` 仅信任配置 CIDR（`app.security.trusted-proxies`）传来的 `X-Real-IP`，严禁读取 `X-Forwarded-For`。
- `TraceIdFilter` 校验 `[A-Za-z0-9._-]{1,64}` 防日志注入；`ObjectStorageClient` 校验相对 Key 禁 `..` 与 `/vsi`。
- 严禁提交真实口令、`JWT_SECRET` 或 `.env` 文件。
- **用户文案大白话原则**：后端返回给前端展示的业务提示（`BizException` / 校验消息）及下发给 `gis-console-web` 的界面文案须使用简洁自然的大白话，不向最终用户暴露内部实现逻辑与技术术语（如 `metaJson`、`style_json`、`styleVersion`、`rawKey`、`Mapnik XML`、`RustFS`、`heavy 队列`、`不搬运文件` 等）。
- **OpenAPI 接口文档中文描述规范**：所有 Controller（`@Tag`、`@Operation`）、请求参数（`@RequestParam`、`@PathVariable`、`@RequestHeader` 均须标注 `@Parameter(description = ...)`）及请求 DTO 类/字段（含嵌套 record，均须标注 `@Schema(description = ...)`）必须提供简洁自然的中文描述（写明用途、可选值、默认值或范围），新增接口或请求 DTO 时须同步纳入 `OpenApiConfigTest` 覆盖率校验。
- **跨仓库协同与契约同步**：见下方「跨仓库协同与任务下发约束」。
- **任务完成即本地提交**：每完成一个独立任务（功能、修复或待办项）并通过格式化与测试验证后，必须及时执行本地 `git add` 与 `git commit`（提交信息清晰准确，严禁将 `.env`、密钥、日志或临时构建产物纳入提交；除非用户明确要求，仅本地提交不自动 `git push`）。

## 跨仓库协同与任务下发约束

本仓库（`gis-console-server`）作为平台控制面真源，协同以下三个下游工程的 `docs/` 目录持续下发开发任务与同步接口契约。为防止单文件无限膨胀占用上下文，采用 **「精简契约 + 轻量待办 `TASKS.md` + `archive/` 归档」** 三层结构：

| 项目 | 工程定位 | 活跃待办（新任务写入这里） | 稳定契约文档 |
|---|---|---|---|
| `gis-console-web` | 单一 GIS 控制台前端 | `E:\projects\gis-console-web\docs\TASKS.md` | `E:\projects\gis-console-web\docs\前端开发任务与接口契约.md` |
| `gis-map-server` | Mapnik 出图与 3D/地形分发面 | `E:\projects\gis-map-server\docs\TASKS.md` | `E:\projects\gis-map-server\docs\开发任务与接口契约.md` |
| `gis-processor` | GDAL 异步计算与切片面 | `E:\projects\gis-processor\docs\TASKS.md` | `E:\projects\gis-processor\docs\开发任务与接口契约.md` |

- **防膨胀铁律**：
  - **契约与任务严格分离**：主契约文档仅维护稳定真源（接口/表结构/桶规划/端口/安全红线），**严禁**写入开发任务清单、已完成勾选项或历次修复流水账。
  - **新任务一律写入对应仓库的 `docs/TASKS.md`**（只保留当前未完成 `- [ ]` 项与必要契约片段，**目标 ≤ 120 行**）。
  - 任务完成并验收后，**直接从 `docs/TASKS.md` 删除**，不再在活跃文档中保留已完成任务列表或历史索引。
- **主动任务下发职责**：凡 `gis-console-server` 新增或调整 REST 接口、DTO/VO 字段、错误码、鉴权规则、数据库迁移、RustFS 5 桶规划、队列/算子白名单、Mapnik XML 占位符，AI Agent **必须**直接向受影响下游仓库的 `docs/TASKS.md` 下发可执行 Markdown 任务清单（`- [ ]`），无需提前询问用户。
- **变更记录与安全红线**：下发的任务文档须标明版本、更新日期与对应控制面基线，并**严禁**写入明文密码、Access Key / Secret Key 或 `JWT_SECRET`。

## 设计文档

- [docs/01-架构与契约设计说明书.md](docs/01-架构与契约设计说明书.md) — 平台架构、四类资产模型、RustFS 桶规划、GDAL/Mapnik 双服务契约、单机/集群部署与本机容器拓扑
- [前端开发任务与接口契约.md](file:///E:/projects/gis-console-web/docs/前端开发任务与接口契约.md) — 前端工程（`E:\projects\gis-console-web`）全量接口契约与开发任务清单
- [gis-map-server 开发任务与接口契约.md](file:///E:/projects/gis-map-server/docs/开发任务与接口契约.md) — Mapnik 出图与 3D/地形分发服务（`E:\projects\gis-map-server`）开发任务与契约
- [gis-processor 开发任务与接口契约.md](file:///E:/projects/gis-processor/docs/开发任务与接口契约.md) — GDAL 异步计算与切片服务（`E:\projects\gis-processor`）开发任务与契约
