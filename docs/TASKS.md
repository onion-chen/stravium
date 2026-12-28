# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-28｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md) **v1.21**｜控制面基线：`gis-console-server`（新版 `GisStyleConfig` 分层矢量样式、Mapnik SVG 符号素材、`mvt`/`wfs` 样式持久化、`GET /api/v1/admin/datasets/{id}/field-stats`、`V12` 目录表拆分）
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 上游依赖

- `toolbox_imagery_tiles` 的 `sourceSrid` 缺 CRS 补齐逻辑待 `gis-processor` 完成；`ingest_imagery_tiles` / `ingest_terrain_tiles` 与预切片栅格瓦片 `/tiles/` 按各自进度联调。
