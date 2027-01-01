# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **核心用户**：内部 GIS 数据工程师与运维人员，负责日常上传与管理空间数据、在数据工坊执行处理任务、配置图层/地质样式，并将标准化空间服务与 API Key 发布授权给下游业务系统。

## Product Purpose

- **做什么**：提供统一的空间数据管理、异步处理、样式配置、服务发布、预览与授权控制台（界面与品牌名称“Stravium”，副标题“空间数据控制台”）。
- **为什么存在**：消除矢量、栅格、地形、三维模型、重力场、地质模型等异构空间数据分散管理与手工拼接发布链路的低效与出错成本。
- **成功标准**：内部工程师能在一个控制台内完成从原始数据入库、数据工坊加工、样式配置到标准服务（WMS/WMTS、WFS、MVT、Terrain、3D Tiles、Three 模型、重力场、地质模型）发布与 API Key 分发的全流程。

## Positioning

- **一站式统一管控六大空间资产**：在一个平台内原生覆盖矢量（`vector`）、栅格（`imagery`）、地形（`terrain`）、三维模型（`model_3d`）、重力场（`gravity_field`）与地质模型（`geology`），无需在多套异构 GIS / 3D / 专业软件间反复切换与拼装。

## Operating Context

- **核心工作流**：登录鉴权（PoW + JWT）→ 工作台概览 → 六大资产数据集上传与目录树管理 → 数据工坊（Toolbox）异步算子任务编排 → 矢量样式模板库 / 地质岩性贴图与配色方案编辑 → 图层发布与 2D/3D 预览（OpenLayers / Cesium / Three.js）→ API Key 按服务/目录授权分发。
- **部署与集成环境**：单一前端控制台（`apps/console-web`）配合三套解耦后端（`console-server` 控制面、`map-server` 只读出图分发面、`processor` 异步计算面）；下游服务同时供控制台、QGIS、ArcGIS、Cesium 等客户端消费。
- **架构切换**：一套代码通过环境变量无缝兼容本机单机部署与企业级 K8s 集群部署。

## Capabilities and Constraints

- **六大资产与标准服务**：支持上述六类空间资产的探测、入库、切片/建模与标准服务分发。
- **面向用户的大白话原则**：所有界面提示、空状态、校验与错误反馈必须使用简洁自然的中文大白话，严禁暴露 `metaJson`、`style_json`、`styleVersion`、`Mapnik XML`、`RustFS`、`heavy 队列` 等内部技术术语。
- **架构与安全红线**：一套代码兼容单机与 K8s 集群，严禁硬编码 K8s 私有 API；数据库仅存相对 Key，禁落库绝对路径与 `..`/`/vsi*`；前端禁止直接调用 `/internal/auth/check-layer`；严禁提交 `.env` 或真实密钥。
- **弹窗动效约束**：所有 `NModal`（`preset="card"`）统一继承 `apps/console-web/src/assets/main.css` 全局动效，禁止单组件重复实现或覆盖 `::before` / `::after`。
- **待定事项（未决策）**：暂未确立对外商业化/多租户自助注册流程或外部客户品牌定制需求。

## Brand Commitments

- **对外/界面名称**：Stravium（中文副标题：空间数据控制台；仓库代号：`stravium`）。
- **语言与语气**：简体中文，面向操作人员清晰、克制、大白话，不堆砌内部实现术语。
- **现有资产**：图标位于 `apps/console-web/public/stravium-favicon.svg` 与 `apps/console-web/public/favicon.ico`。

## Evidence on Hand

- **平台架构与契约文档**：`docs/README.md`、`docs/architecture/overview.md`、`docs/GLOSSARY.md`、`docs/contracts/`、`docs/adr/`。
- **现有前端控制台**：`apps/console-web/src/views/`（包含工作台、数据集、图层与编辑器/预览、地质工作区/向导/样式、数据工坊、任务中心、API Key 与登录页等 12 个视图）。
- **缺失项（严禁捏造）**：无对外客户案例、用户证言、定价方案或公开性能基准数据。

## Product Principles

1. **六类空间资产统一心智模型**：无论底层是 PostGIS、COG 切片还是 3D/地质模型，在控制台内保持一致的上传、目录管理、任务追踪与发布体验。
2. **操作清晰优先，术语留在后端**：面向用户的文案与引导用大白话表达业务动作与结果，不让工程师记忆内部存储桶、队列或字段名。
3. **单机与集群同构**：所有功能与交互不假设专属云平台或 K8s 私有能力，保证低成本单机与生产集群体验一致。
4. **服务发布可验证、可授权**：发布前可预览、可看图例与质检结果，发布后可通过细粒度 API Key 目录权限安全交付给下游系统。

## Accessibility & Inclusion

- 支持浅色 / 深色 / 跟随系统（`auto`）主题切换，首屏前恢复主题避免白屏闪烁。
- 全局弹窗动效保留 `prefers-reduced-motion` 降级支持。
