# AGENTS.md

本文件为 `stravium` Monorepo 的**全平台总控规范**。进入具体服务目录工作时，请同时遵守该目录下的极简 `AGENTS.md`（各 ≤ 40 行）。

## 平台概览（六大空间资产 · 四服务解耦）

统一管理**矢量（`vector`）、栅格（`imagery`）、地形（`terrain`）、三维模型（`model_3d`）、重力场（`gravity_field`）、地质模型（`geology`）**六大空间资产。物理合仓，构建、端口与部署仍保持四服务独立解耦：

| 目录 | 定位 | 技术栈 | 本机端口 / 说明 |
|---|---|---|---|
| `services/console-server` | 控制面 | Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway | `8081`（`/api/v1/**`，探活 `/api/v1/ping`） |
| `services/map-server` | 出图分发面 | Python 3.12 / FastAPI / Gunicorn / Mapnik | `8082`（无状态只读，探活 `/healthz`） |
| `services/processor` | 异步计算面 | Python 3.12 / GDAL / uv | `9090`（仅内部 `/healthz`、`/readyz`、`/metrics`） |
| `apps/console-web` | 单一控制台前端 | Vue 3 / TS / Vite / Naive UI / OL / Cesium / Three | `5173`（代理 `/api/v1` → `8081`；`/tiles` `/ogc` `/terrain` `/3dtiles` `/models` `/gravity` `/geology` `/styles` → `8082`） |

## 架构红线（一套代码兼容单机与 K8s 集群）

- **环境开关**：仅通过 `STORAGE_TYPE`（`local`/`s3`）、`RATE_LIMIT_STORE`（`memory`/`redis`）、`QUEUE_BACKEND`（`postgres`/`rabbitmq`）、`FLYWAY_ENABLED`（`true`/`false`）、`TRUSTED_PROXIES` 切换，严禁硬编码 K8s 私有 API。
- **数据库三层 Schema**：`public`（认证/API Key）、`gis_core`（业务元数据/任务/Outbox）、`gis_data`（矢量表 `layer_{dataset_id}`）。`map-server` 仅连接只读从库且仅授权 `SELECT`；Mapnik XML 凭据统一使用 `${PG_READ_*}` 占位符。
- **RustFS 五桶与安全 Key**：`gis-raw`、`gis-cog`、`gis-terrain`、`gis-models`、`gis-styles`；数据库仅存相对 Key，禁落库绝对路径，禁 `..` 与 `/vsi*` 外部虚拟路径。
- **本机前置容器**（根 `deploy/docker-compose.dev.yml`，仅绑 `127.0.0.1`）：`gis-dev-postgis`（`5432`）、`gis-dev-rustfs`（`9000`/`9001`）、`gis-dev-redis`（`6379`）、`gis-dev-rabbitmq`（`5672`/`15672`）。独立 `gitea`（`3000`/`2222`）严禁并入项目 compose。
- **通用红线**：严禁提交 `.env`、真实口令、`JWT_SECRET` 或 Access/Secret Key；面向用户的界面与错误文案必须使用大白话（不暴露 `metaJson`、`style_json`、`styleVersion`、`Mapnik XML`、`RustFS`、`heavy 队列` 等内部术语）；**任务完成即本地提交**（不自动 `git push`）。

## 文档四角色分工（单一真源）

| 角色 | 唯一位置 | 职责 |
|---|---|---|
| 宪法与规范 | 根 `AGENTS.md` + 4 份子 `AGENTS.md` | 边界、红线、常用命令与 Skill 路由 |
| 契约与术语 | `docs/README.md`、`docs/architecture/overview.md`、`docs/contracts/*.md`、`docs/GLOSSARY.md` | 稳定接口/表结构/术语真源（不写待办流水账） |
| 架构决策 | `docs/adr/README.md`（`ADR-001`～`ADR-006`） | 记录关键取舍与约束背景 |
| 活跃待办 | `docs/TASKS.md` | 全平台唯一未完成 `- [ ]` 清单（≤ 120 行，完成即删） |

## 常用场景 → Skill 路由表（轻量化，无本地 Hooks）

| 场景 | 推荐 Skill | 用法 |
|---|---|---|
| 新功能 / 复杂校验或编译逻辑 | `tdd` | 先写失败测试，再做最小实现 |
| 疑难 Bug / 联调报错 | `diagnosing-bugs` | 先复现定位根因，再动手修 |
| 拆解大文件 / 重构模块边界 | `codebase-design` | 用深模块原则决定切缝 |
| 改动完成后自审 | `code-review` | 按仓库规范 + 契约双轴复核 |
| 合并/重要提交前收口 | `verification-loop` | 构建、类型、格式、测试与 diff 检查 |
| 架构取舍拍板 | `architecture-decision-records` | 在 `docs/adr/` 新增 ADR |
| 新增或统一领域名词 | `domain-modeling` | 更新 `docs/GLOSSARY.md` |
| 复杂需求/大改前对齐思路 | `grilling`（或 `/grill-me`） | 访谈消解模糊假设后再动代码 |

> 第三方全局 Skill 不随仓库分发；安装、版本与仓库内对应上下文约定见 [docs/agent-skills.md](docs/agent-skills.md)。
