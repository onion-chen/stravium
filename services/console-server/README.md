# services/console-server

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | 控制面服务（Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway），本机默认端口 `8081` |

`console-server` 是 `stravium` 平台的**控制面（Control Plane）**：负责认证鉴权、API Key 授权、六大空间资产元数据管理、逻辑目录树、异步任务与 Outbox 编排、受控样式编译与模板库、自动图例生成以及数据工坊工具目录校验。本服务不执行 GDAL 重型计算，也不直接渲染地图瓦片。

## 核心能力

- **六大空间资产管理**：统一管理 `vector`、`imagery`、`terrain`、`model_3d`、`gravity_field`、`geology` 数据集上传（预签名/代理）、下载、重命名与分目录管理（V12 拆分 `gis_dataset_folders` / `gis_service_folders`）。
- **图层发布与 V13 样式体系**：将受控样式配置编译为 Mapnik XML 写入 `gis-styles`（凭据使用 `${PG_READ_*}` 占位符）；支持单一符号、分类、分级、规则渲染、面图案填充、点旋转、标注拼接模板与栅格伪彩色；提供自动图例（`/api/v1/admin/layers/{id}/legend`）与样式模板库（`/api/v1/admin/style-templates`）。
- **异步任务与 Outbox 编排**：创建并追踪 `gis_core.gis_jobs`，按算子路由至 `light`/`heavy` 队列；`QUEUE_BACKEND=rabbitmq` 时通过事务性发件箱（`gis_core.gis_outbox`）保证最终一致性。
- **数据工坊编排**：维护 `ToolboxCatalog` 6 组 17 个现行单职责工具白名单，负责参数校验、`dataDir` 路径安全检查与影像原始坐标系探测（`inspect-crs`）。
- **鉴权与开放目录**：支持管理员登录动态 SHA-256 PoW 挑战、JWT 令牌、按服务/文件夹范围授权的 `X-API-Key`、开放目录 `/api/v1/open/catalog` 及供网关 `auth_request` 调用的 `GET /internal/auth/check-layer`。

## 常用命令（在本目录执行）

```bash
# 运行测试与打包
mvn test
mvn package -DskipTests

# 启动开发服务（默认端口 8081，探活 /api/v1/ping）
mvn spring-boot:run
```

## 关键环境变量与安全红线

- **环境开关**：`STORAGE_TYPE`（`local`/`s3`）、`RATE_LIMIT_STORE`（`memory`/`redis`）、`QUEUE_BACKEND`（`postgres`/`rabbitmq`）、`FLYWAY_ENABLED`（`true`/`false`）、`TRUSTED_PROXIES`。
- **对象存储预签名**：`S3_ENDPOINT` 供控制面容器内访问对象存储；`S3_PUBLIC_ENDPOINT` 仅用于生成浏览器直传/直链的预签名地址（留空回退 `S3_ENDPOINT`）。容器部署时两者通常不同，对外端点须浏览器可达，且对象存储需允许控制台源站的 CORS（RustFS：`RUSTFS_CORS_ALLOWED_ORIGINS`）。
- **数据库分层**：`public`（认证/API Key/Flyway 历史）、`gis_core`（元数据/任务/Outbox）、`gis_data`（矢量空间表）。
- **红线**：严禁提交 `.env`、真实数据库口令、`JWT_SECRET` 或 Access/Secret Key；对象存储仅落库相对 Key。

## 关联文档

- [平台总体架构](../../docs/architecture/overview.md)
- [前端接口契约](../../docs/contracts/console-web.md)
- [异步计算面契约](../../docs/contracts/processor.md)
- [服务开发规范](./AGENTS.md)
