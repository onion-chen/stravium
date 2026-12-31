# apps/console-web

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | 单一前端控制台应用（Vue 3 / TypeScript / Vite / Naive UI），本机默认端口 `5173` |

`console-web` 是 `stravium` 平台的**单一控制台前端**：面向管理员与空间数据操作人员，提供数据集上传与目录管理、图层发布与可视化样式编辑、三引擎空间预览工作台、数据工坊任务创建、API Key 授权管理及地质模型配色工作台。

## 核心能力与技术栈

- **基础框架**：Vue 3.5 + TypeScript + Vite 6 + Pinia + Vue Router 4 + Naive UI + Tailwind CSS + Axios。
- **三引擎预览工作台**：
  - **OpenLayers（`ol`）**：2D 矢量/影像（WMS/WMTS、WFS、MVT）预览与样式实时渲染。
  - **CesiumJS**：3D 地形、3D Tiles、重力场与综合场景叠加。
  - **Three.js**：单体三维模型与钻孔地质模型交互展示。
- **可视化样式编辑与自动图例**：支持单一符号、分类、分级、规则渲染、面图案填充、点旋转、标注拼接模板与排版、影像单波段伪彩色色带、样式模板库及预览页可折叠自动图例卡片。

## 常用命令（在本目录执行）

```bash
corepack pnpm dev        # 启动本地开发服务（5173）
corepack pnpm check:copy # 扫描用户可见文案中的内部术语
corepack pnpm test       # 执行文案扫描与 Vitest 单元测试
corepack pnpm typecheck  # TypeScript 类型检查（vue-tsc --noEmit）
corepack pnpm build      # 同步 Cesium 资源、类型检查与生产构建
```

## 代理与安全红线

- 反向代理配置见 `vite.config.ts`：
  - `/api/v1` → `127.0.0.1:8081`（控制面 `console-server`）
  - `/tiles`、`/ogc`、`/terrain`、`/3dtiles`、`/models`、`/gravity`、`/geology`、`/styles` → `127.0.0.1:8082`（分发面 `map-server`）
- 严禁前端直接调用 `GET /internal/auth/check-layer`。
- 所有面向用户的提示、空状态与错误反馈必须使用自然大白话，不暴露内部字段名或基础设施名称。

## 关联文档

- [文档中心](../../docs/README.md)
- [前端接口契约](../../docs/contracts/console-web.md)
- [前端开发规范](./AGENTS.md)
