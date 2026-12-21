# gis-map-server 活跃任务（TASKS.md）

> 更新日期：2026-12-21｜控制面基线：`gis-console-server`（`V1`–`V5__mvt_service_type.sql` + `mvt`/`reproject`/`simplify`/`contour`）  
> **规则**：本文件只保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。已完成任务验收后移入 `docs/archive/YYYY-MM-completed.md`。稳定契约见 [开发任务与接口契约.md](./开发任务与接口契约.md)。

## 1. 当前待办

- [ ] **白模 3D Tiles 真实产物复测（待计算面上线）**：map-server 侧 `/3dtiles/{path:path}` 共用路由、`.glb`/`.b3dm` MIME、CORS（`Access-Control-Allow-Origin`/预检/暴露 `ETag`）、HEAD 与 ETag 已用 `models/{targetDatasetId}/` 临时产物完成传输层核对（见 [归档](./archive/2026-12-completed.md)）；待 `gis-processor` 重建上线并产出 `extrude_3dtiles` 真实白模后，按同一路径复测真实产物的 MIME/CORS/ETag。
- [ ] **MVT 矢量瓦片端点 `GET /mvt/{slug}/{z}/{x}/{y}.pbf`（v1.5 / 对齐 `V5__mvt_service_type.sql`）**：
  - [ ] `models.py` 识别 `service_type == "mvt"`（默认 `service_version = "1.0"`），控制面输出 URL 格式为 `{base}/mvt/{slug}/{z}/{x}/{y}.pbf?v={styleVersion}`。
  - [ ] 只读查询白名单表 `gis_data.layer_{dataset_id}`，通过 PostGIS 原生 `ST_AsMVT` + `ST_AsMVTGeom`（`ST_TileEnvelope(z, x, y)`，`extent=4096`，`buffer=64`）输出 `application/vnd.mapbox-vector-tile`（支持 `gzip`、空瓦片返回 `204` 或空 `pbf`、`?v={styleVersion}` 不可变缓存、`ETag`）。
  - [ ] 补充单元测试、宽表属性裁剪/白名单校验，重建重启 `gis-map-server` 容器。
- [ ] **WMS `GetLegendGraphic` 图例接口（v1.5）**：
  - [ ] 在 `/ogc/wms` 兼容 `REQUEST=GetLegendGraphic&LAYER={slug}&FORMAT=image/png`，返回基础图例 PNG（无样式时返回透明 PNG，不报错）。
