# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-28｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md) **v1.22**｜控制面基线：`gis-console-server`（`V13` 样式模板库、面图案填充、点旋转、标注模板与排版、规则渲染、单波段栅格伪彩色、自动图例接口、`GET /api/v1/admin/datasets/{id}/field-stats`、`V12` 目录表拆分）
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 1. QGIS 风格矢量与栅格样式配置面板重构（P0）

- [ ] **升级样式类型与 API**：在 `src/types/domain.ts`、`src/api/datasets.ts`、`src/api/layers.ts` 中同步 v1.22 `GisStyleConfig`（含 `ruleBased`、面图案填充、点旋转、标注模板与排版、栅格 `colorizer`）、`getDatasetFieldStats`、图例接口（`getLayerLegend` / `/api/v1/admin/layers/{id}/legend`）及样式模板库接口（`/api/v1/admin/style-templates`）。
- [ ] **重构 `LayerEditorView.vue` 样式配置页签**（使用大白话文案，不暴露 `fillColor` / `Mapnik XML` 等内部术语）：
  - 顶部对接**样式模板库**（一键套用系统内置 6 套与自定义模板、支持当前配置「另存为模板」及自定义模板删除）与**实时 SVG 符号预览卡片**；
  - 支持切换**渲染方式**（单一符号 / 分类渲染 / 分级渲染 / 规则渲染）；
  - 单一符号下按几何类型智能分组展示（点：形状/大小/填充/描边/重叠/固定或按字段旋转；线：颜色/线宽/透明度/虚线型/线端拐角/道路双层外轮廓描边；面：填充/不透明度/边界色与线型/图案填充斜线与点阵及间距线宽）；
  - 分类渲染支持「一键分类」（调用 `/field-stats`）与颜色/图例微调；分级渲染支持等间距/分位数与专业色带；规则渲染支持增删规则、启用开关、操作符（`= / != / > / >= / < / <= / IN`）及每条规则独立的显示缩放层级（`minZoom` / `maxZoom`）；
  - 独立「文字标注」折叠区：启用开关、单字段或拼接模板（`{name} ({code})`）、字号、颜色、光晕、放置方式、自动换行、字间距、沿线重复间距、文字旋转角与缩放层级范围；
  - `imagery` 图层支持不透明度、重采样方式与单波段**伪彩色色带**配置（线性/离散/精确、色带断点编辑）。
- [ ] **预览页自动图例**：在控制台内置「图层预览」中调用 `GET /api/v1/admin/layers/{id}/legend` 渲染可折叠图例卡片，直观展示分类、分级、规则与伪彩色色带。
- [ ] **开放 `mvt` / `wfs` 矢量样式编辑**：在图层编辑页对矢量 `mvt` / `wfs` 也显示「样式配置」页签并随保存提交 `style`，预览时优先读取 `styleJson`。

## 2. 目录表拆分兼容（V12）

- [ ] **透传可选 `scope` 参数**：在 `src/api/folders.ts` 的 `updateFolder` 与 `deleteFolder` 中支持可选 `scope?: FolderScope` 查询参数（`PATCH/DELETE /api/v1/admin/folders/{id}?scope=...`），调用方已知作用域时直接透传，提升接口语义清晰度（不传仍兼容）。

## 上游依赖

- `toolbox_imagery_tiles` 的 `sourceSrid` 缺 CRS 补齐逻辑待 `gis-processor` 完成；`ingest_imagery_tiles` / `ingest_terrain_tiles` 与预切片栅格瓦片 `/tiles/` 按各自进度联调。
