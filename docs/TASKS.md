# gis-map-server 活跃任务（TASKS.md）

> 更新日期：2026-12-23（v1.9）｜控制面基线：`gis-console-server`（`V1`–`V8` + 地质模型与预切片 ZIP 直出契约）  
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。稳定契约见 [开发任务与接口契约.md](./开发任务与接口契约.md)，地质模型专题见 `E:\projects\gis-console-server\docs\02-地质模型与配色贴图契约设计.md`。

## 1. 当前待办

- [ ] **白模 3D Tiles 真实产物复测（待计算面上线）**：map-server 侧 `/3dtiles/{path:path}` 共用路由、`.glb`/`.b3dm` MIME、CORS（`Access-Control-Allow-Origin`/预检/暴露 `ETag`）、HEAD 与 ETag 已用 `models/{targetDatasetId}/` 临时产物完成传输层核对（见 [归档](./archive/2026-12-completed.md)）；待 `gis-processor` 重建上线并产出 `extrude_3dtiles` 真实白模后，按同一路径复测真实产物的 MIME/CORS/ETag。
