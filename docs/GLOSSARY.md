# 领域术语表（GLOSSARY）

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `stravium` Monorepo 全平台（见 [文档中心](./README.md)） |

本表为 `stravium` 全平台唯一领域词汇口径，涵盖控制面、计算面、出图面与前端控制台。

| 术语（中文 / 英文） | 定义与边界 |
|---|---|
| **六大空间资产（Asset Category）** | 平台统一管理的资产分类：`vector`（矢量）、`imagery`（栅格）、`terrain`（地形）、`model_3d`（三维模型）、`gravity_field`（重力场）、`geology`（地质模型）。 |
| **数据集（Dataset）** | 空间资产在平台中的原始与标准化存储实体，对应 `gis_core.gis_datasets` 表；本身不直接对外暴露 OGC/3D 服务。 |
| **图层 / 服务（Layer / Service）** | 基于数据集发布的对外可访问视图，绑定服务类型（`wms_wmts`、`wfs`、`mvt`、`terrain`、`3dtiles`、`three_model`、`gravity_field`、`geology_model`）、样式与公开/私有可见性。 |
| **数据集目录（DatasetFolder）** | V12 拆分后的资产管理逻辑目录，存储于 `gis_dataset_folders`（`scope=dataset`），仅用于组织数据集。 |
| **服务目录（ServiceFolder）** | V12 拆分后的服务发布逻辑目录，存储于 `gis_service_folders`（`scope=service`），用于组织图层服务与 API Key 授权树。 |
| **异步任务（Job）** | 由 `console-server` 编排、`processor` 执行的长耗时空间处理任务，记录在 `gis_core.gis_jobs`，按算子耗时路由至 `gis.jobs.light` 或 `gis.jobs.heavy` 队列。 |
| **Outbox 事件（Outbox）** | `gis_core.gis_outbox` 中的事务性消息发件箱记录，确保 `QUEUE_BACKEND=rabbitmq` 时数据库写入与消息投递最终一致。 |
| **数据工坊（Toolbox）** | 面向受控本地工作目录（`inputs/`、`outputs/`、`.tmp/`）的单职责批处理算子集合；控制面维护 17 个核心目录项（`ToolboxCatalog`），计算面提供对应处理器与兼容层。 |
| **样式配置（StyleConfig）** | 控制面以结构化 JSON 描述的 QGIS 风格渲染配置（单一符号、分类、分级、规则、标注、栅格伪彩色），保存时编译为 `Mapnik XML`。 |
| **样式版本（`styleVersion`）** | 图层或样式每次变更时原子递增的版本号；所有瓦片与 3D 服务地址统一携带 `?v={styleVersion}` 实现全局缓存自然失效。 |
| **三层数据库 Schema** | `public`（用户、API Key、Flyway 历史）、`gis_core`（业务元数据、任务与 Outbox）、`gis_data`（GDAL 导入矢量表 `layer_{dataset_id}`）。 |
| **RustFS 五桶** | 对象存储职责隔离：`gis-raw`（原始包）、`gis-cog`（影像 COG 与默认重力场）、`gis-terrain`（地形切片）、`gis-models`（三维/地质模型）、`gis-styles`（Mapnik XML 与岩性贴图）。 |
| **网关鉴权（`auth_request`）** | 网关访问私有图层前调用 `GET /internal/auth/check-layer`（支持 Bearer JWT 与 `X-API-Key`），校验通过后回传 `X-Tenant-Id`；前端严禁直调 `/internal/**`。 |
