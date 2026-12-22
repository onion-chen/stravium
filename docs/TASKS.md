# gis-map-server 活跃任务（TASKS.md）

> 更新日期：2026-12-22（v1.8）｜控制面基线：`gis-console-server`（`V1`–`V7` + 预切片 `imagery` / `terrain` ZIP 直出契约）  
> **规则**：本文件只保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。已完成任务验收后移入 `docs/archive/YYYY-MM-completed.md`。稳定契约见 [开发任务与接口契约.md](./开发任务与接口契约.md)。

## 1. 当前待办

- [ ] **预切片栅格瓦片直出分支（v1.8 新增）**：控制面已允许 `imagery` 数据集上传预切片 `.zip` 包（`artifact_key = "tiles/{datasetId}"`，且发布 `wms_wmts` 图层时跳过 Mapnik XML 生成，`style_key` 为空）。请更新 `GET /tiles/{slug}/{z}/{x}/{y}.{ext}`：当 `layer.category == "imagery"` 且 `layer.artifact_key` 以 `"tiles/"` 开头时，直接从 `S3_COG_BUCKET` 读取 `{artifact_key}/{z}/{x}/{y}.{ext}`（支持 `png`/`webp`/`jpg` 并兼容按 `meta_json.tileFormat` 回退）流式返回，携带 `ETag`/`Cache-Control`/CORS，不依赖 `style_key`、不经过 Mapnik 渲染。
- [ ] **白模 3D Tiles 真实产物复测（待计算面上线）**：map-server 侧 `/3dtiles/{path:path}` 共用路由、`.glb`/`.b3dm` MIME、CORS（`Access-Control-Allow-Origin`/预检/暴露 `ETag`）、HEAD 与 ETag 已用 `models/{targetDatasetId}/` 临时产物完成传输层核对（见 [归档](./archive/2026-12-completed.md)）；待 `gis-processor` 重建上线并产出 `extrude_3dtiles` 真实白模后，按同一路径复测真实产物的 MIME/CORS/ETag。
