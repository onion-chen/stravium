# gis-map-server 已完成任务归档（2026-12）

## 任务 11：宽表 `jsonb_build_object` 超过 PostgreSQL 100 实参上限

- [catalog_repo.py](../../src/gis_map_server/db/catalog_repo.py)：属性键值对按每块最多 40 对（80 实参）分块构造 `jsonb_build_object(...)`，再用 `jsonb ||` 合并；保留白名单列与 `Identifier`/`Literal` 引用。
- 测试覆盖 0/40/41/80/81/168 等属性列数；真实 `contries`（169 属性列）GFI 1.3.0/1.1.1 与 WFS 2.0.0/1.1.0 均返回 200 且属性完整；`843 passed`。

## 任务 12：GetFeatureInfo 线/点要素点击容差与最近优先

- [catalog_repo.py](../../src/gis_map_server/db/catalog_repo.py)：`query_feature_info` 新增 `tolerance_deg`，使用 `ST_DWithin` 并按 `ST_Distance` 升序返回最近要素（同距按主键/ctid，面内距离 0 优先）；4326 直接使用度数，米制投影按 1°≈111320m 换算；默认兜底 0.001°。
- [wms.py](../../src/gis_map_server/api/wms.py)：按 `BBOX / WIDTH / HEIGHT` 每像素地理跨度 × 8 像素计算容差并传入仓储；跨世界/越极点既有行为不变，WFS 不受影响。
- 真实联调：`china-river` 偏移点击（+0.02° lon / +0.01° lat）命中 `Brahmaputra`；远点与海洋点击返回空；`contries` 面内点击仍命中且 169 属性完整；`848 passed`。

## 白模 3D Tiles 联调核对（`extrude_3dtiles` 共用分发）

- 核实 `/3dtiles/{path:path}` 同时承载 `models/{targetDatasetId}/tileset.json` 及同目录 `.glb`（3D Tiles 1.1）/`.b3dm`（3D Tiles 1.0），无需新增路由：`.glb` → `model/gltf-binary`，`.b3dm` → `application/octet-stream`，`tileset.json` → `application/json; charset=utf-8`；透传 S3 `ETag` 与 `Content-Length`，支持 `HEAD`。
- [main.py](../../src/gis_map_server/main.py)、[config.py](../../src/gis_map_server/config.py)：补齐应用层只读 CORS（`CORS_ALLOW_ORIGINS` 默认 `*`；GET/HEAD/OPTIONS；预检回显请求头；暴露 `ETag`、`Content-Encoding`、`Content-Length`、`X-Trace-Id` 等；不启用 credentials），使 Cesium 可跨域直读。
- 2026-12-20 以临时 `model_3d` 数据集 / `3dtiles` 图层（`models/61/`，临时 slug `wm-verify-*`）和 `gis-models` 中最小 `tileset.json`/`.glb`/`.b3dm` 产物完成传输层联调：直连 `8082` 与 Vite 代理 GET/HEAD 均 200，MIME、ETag、CORS 预检通过；验证后已删除临时数据库行与对象。
- 备注：核对时 `gis-processor` 的 `extrude_3dtiles` 真实作业尚未产出；实际白模生成后直接复用同一 `/3dtiles` 路由，无需 map-server 额外改动。`850 passed`。
