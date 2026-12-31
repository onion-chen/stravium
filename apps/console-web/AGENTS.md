# AGENTS.md

本文件为在 `gis-console-web` 仓库协作的 AI Agent 提供项目概览、常用命令、核心红线与任务协作规范。

## 项目概览

**GIS Console Web** 是地理信息管理平台的单一前端控制台工程，基于 **Vue 3 + TypeScript + Vite + Naive UI + OpenLayers / Cesium / Three.js**，专注于矢量数据、栅格数据、地形数据、三维模型（3D Tiles / 单体模型）与重力数据的管理、异步任务编排、图层发布、多引擎预览及 API Key 管理（不包含博客/文章/标签/足迹点/作品集功能）。

## 本机联调端口

- 前端 Vite 开发服务：`5173`（代理 `/api/v1` → `127.0.0.1:8081`，`/tiles`、`/ogc`、`/terrain`、`/3dtiles` → `127.0.0.1:8082`）

## 常用命令

```bash
pnpm dev     # 启动本地开发服务（5173）
pnpm build   # 类型检查与构建（vue-tsc --noEmit && vite build）
```

## 核心开发红线

- 严禁在前端代码中硬编码口令、Token、API Key 或真实生产凭据，严禁提交 `.env` 文件。
- `GET /internal/auth/check-layer` 仅供网关 `auth_request` 调用，前端禁止直接调用。
- **用户文案大白话原则**：所有面向用户的界面提示、说明、空状态、校验与错误反馈必须使用简洁自然的大白话，严禁暴露内部实现逻辑与技术术语（如 `metaJson`、`style_json`、`styleVersion`、`rawKey`、`Mapnik XML`、`RustFS`、`heavy 队列`、`不搬运文件`、`路径分隔符`、`租户默认方案` 等）。
- **任务完成即本地提交**：每完成一个独立任务（功能、修复或待办项）并通过 `pnpm build` 等验证后，必须及时执行本地 `git add` 与 `git commit`（提交信息清晰准确，严禁将 `.env`、密钥、日志或临时构建产物纳入提交；除非用户明确要求，仅本地提交不自动 `git push`）。
- **弹窗动效统一约束**：所有基于 Naive UI `NModal`（`preset="card"`）的弹窗统一继承 `src/assets/main.css` 中的 `.n-modal` 全局动效（`::before` 呼吸光晕、`::after` 旋转边框光弧、轻微上浮入场），禁止在单个组件内重复实现或在弹窗元素上覆盖 `::before` / `::after`；新增弹窗直接使用 `NModal` 即可自动生效，必须保留 `prefers-reduced-motion` 降级；调整该效果只改全局样式一处。

## 任务与契约文档

- [docs/TASKS.md](docs/TASKS.md) — 当前活跃待办任务（完成后归档至 `docs/archive/YYYY-MM-completed.md`）
- [docs/前端开发任务与接口契约.md](docs/前端开发任务与接口契约.md) — 稳定接口与字段契约
