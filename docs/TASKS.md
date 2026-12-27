# gis-console-web 活跃任务（TASKS.md）

> 更新日期：2026-12-27｜契约真源：[前端开发任务与接口契约.md](./前端开发任务与接口契约.md)｜地质模型专题：`E:\projects\gis-console-server\docs\02-地质模型与配色贴图契约设计.md`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 上游依赖

- `ingest_imagery_tiles` / `ingest_terrain_tiles` 真实 Worker 执行待 `gis-processor` 完成；预切片栅格瓦片 `/tiles/` 直出分支待 `gis-map-server` 完成。
