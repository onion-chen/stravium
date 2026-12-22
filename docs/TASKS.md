# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-23｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md)｜v1.9 `build_geology_model` 已归档至 [archive/2026-12-23-completed.md](./archive/2026-12-23-completed.md)
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 1. v1.8 待办：预切片 ZIP 入库算子

控制面已支持上传 `imagery` / `terrain` 的 `.zip` 预切片瓦片包并自动分流至以下两个 `heavy` 队列算子（文案统一为「栅格数据」与「地形数据」）：

- [ ] **新增算子：`ingest_imagery_tiles`（预切片栅格瓦片 ZIP 入库，`heavy` 队列）**
  - 注册到默认 Registry（目标 17 个算子），直接重任务（`job.dataset_id = dataset.id`，忽略 `params_json` 额外参数）。
  - 安全解包 `gis-raw` 中的 `raw_key` ZIP（严格防 Zip Slip / Zip Bomb / 符号链接），自动兼容可选单层顶层目录包裹及 `tilemapresource.xml` / `metadata.json`。
  - 校验包含合法 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片文件，批量上传至 `gis-cog` 桶的 `tiles/{datasetId}/{z}/{x}/{y}.{ext}`（带准确 `Content-Type`）。
  - 回写同一数据集：`artifact_key = "tiles/{datasetId}"`、`srid = 3857`、`bbox`（优先读取元数据，缺失时按最小/最大瓦片行列反算 WGS84）、`meta_json`（含 `sourceType: "pre_tiled_zip"`、`tileFormat`、`tileScheme: "xyz"|"tms"`、`minZoom`、`maxZoom`、`tileCount`）与 `status = "ready"`。

- [ ] **新增算子：`ingest_terrain_tiles`（预切片地形瓦片 ZIP 入库，`heavy` 队列）**
  - 注册到默认 Registry，直接重任务（`job.dataset_id = dataset.id`）。
  - 安全解包 `gis-raw` 中的 `raw_key` ZIP（兼容可选单层顶层目录包裹）。
  - 校验含 `layer.json` + `{z}/{x}/{y}.terrain`（Quantized-Mesh，检测 gzip magic bytes 并设置 `Content-Encoding: gzip` 与 `Content-Type: application/vnd.quantized-mesh`）或 Terrain-RGB `{z}/{x}/{y}.{png|webp}`。
  - 批量上传至 `gis-terrain` 桶的 `terrain/{datasetId}/...`，回写同一数据集：`artifact_key = "terrain/{datasetId}"`、`srid = 4326`、`bbox`（读取 `layer.json` 的 `bounds`）、`center_lng`/`center_lat`、`meta_json`（含 `sourceType: "pre_tiled_zip"`、`terrainFormat: "quantized-mesh"|"terrain-rgb"`、`minZoom`、`maxZoom`、`tileCount`）与 `status = "ready"`。
