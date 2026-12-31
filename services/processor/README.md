# gis-processor

> 基于 GDAL 的异步地理信息计算服务（Compute Plane） · 版本 0.1.0 · Python 3.12+

`gis-processor` 是 GIS 平台的**计算面**：从 PostgreSQL 任务表 / RabbitMQ 队列领取异步任务，在受控的 GDAL 子进程或纯 Python 构建器中完成矢量/影像/地形/三维模型（3D Tiles 与单体模型）/重力数据/地质钻孔数据的探测与处理，包括矢量入库、COG 构建、影像静态 XYZ 瓦片金字塔（`build_imagery_tiles`）、预切片栅格/地形瓦片 ZIP 入库（`ingest_imagery_tiles`/`ingest_terrain_tiles`）、Terrain-RGB 地形切片、3D Tiles 打包、矢量面按属性高度挤出白模（`extrude_3dtiles`）、三维模型格式转换（`convert_model_3d`）、矢量/栅格重投影（`reproject`）、矢量抽稀（`simplify`）、DEM 等高线提取（`contour`）、Three.js 单体模型入库（`ingest_three_model`，V7 起归属 `model_3d`）、重力数据入库（`ingest_gravity_field`）、钻孔三维地质建模（`build_geology_model`）、矢量/栅格裁剪与矢量缓冲，并把结果原子写回 PostgreSQL/PostGIS 与 RustFS（S3 兼容对象存储）。

本服务**没有任何公网业务入口，也不提供业务 HTTP API**：不接收上传、不做鉴权、不渲染地图。它只暴露内部探针端口（`/healthz`、`/readyz`、`/metrics`，默认 TCP 9090），由控制面 `gis-console-server` 创建任务，由出图面 `gis-map-server` 消费数据产物。

> **文档版本说明**：主接口契约为 [`docs/contracts/processor.md`](../../docs/contracts/processor.md) **v1.14（2026-12-31）**（V3 三层 Schema + V2 字段 + V11 工具箱字段；含 v1.8 预切片入库、v1.9 地质建模与 v1.9 数据处理工具箱契约）。最新交付为 **v1.13（2026-12-27）**：数据工坊工具目录收敛为 **6 组 17 个现行单职责工具**，`toolbox_imagery_tiles` 升级支持多输入合并切片、`tileSrid`（EPSG:3857 / 4326 geodetic）与 `nodataColor` 去边，`toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata` 三个旧影像单职责工具降级为废弃兼容（仅历史任务重试）；Worker 注册表仍为 **41 个算子**（18 个既有 + 17 个现行 + 6 个废弃兼容；heavy 40 个）。此前 **v1.12（2026-12-27，历史）** 在 **v1.8**（预切片 ZIP 入库：`ingest_imagery_tiles`、`ingest_terrain_tiles`）、**v1.9**（`build_geology_model` 钻孔三维地质建模，新增 `geology` 类别）以及 **v1.5**（`reproject`、`simplify`、`contour`）、**v1.6**（`ingest_three_model`、`ingest_gravity_field`）、**v1.7**（V7 类目收敛：`three_model` 合并进 `model_3d`；统一 `modelFormat` 元数据；用户文案「重力数据」）基础上，补齐 **v1.9 数据处理工具箱**的 11 个 `toolbox_*` 算子与工作目录落盘规范，并将数据工坊扩展为 20 个单职责工具（详见 [5.22](#522-数据工坊v11317-个单职责工具) 与契约 §8；v1.12 的 20 工具/3 废弃口径为历史）。当前资产类别六类：`vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`；默认 Registry **41 个算子**（`probe` 走 `light`，其余 **40 个**走 `heavy`；v1.13 数据工坊含 17 个现行单职责 `toolbox_*` + 6 个废弃兼容）。任务索引见 [`docs/TASKS.md`](../../docs/TASKS.md)，v1.8 已归档至 [`2026-12-26-completed.md`](../../docs/archive/processor/2026-12-26-completed.md)，v1.9 地质建模验收见 [`2026-12-23-completed.md`](../../docs/archive/processor/2026-12-23-completed.md)，v1.5–v1.7 验收见 [`2026-12-22-completed.md`](../../docs/archive/processor/2026-12-22-completed.md)；v1.4 `build_imagery_tiles`/`convert_model_3d` 记录保留为历史（[`2026-12-21-completed.md`](../../docs/archive/processor/2026-12-21-completed.md)），v1.3 `extrude_3dtiles` 记录在 [`2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)。控制面迁移已至 **`V11`**（`V11__toolbox_workspace_and_jobs.sql` 新增 `gis_core.gis_toolbox_settings` 表与 `gis_jobs.task_name/output_dir/result_json` 列；与本服务类别相关：`V7` 收敛为五类、**`V8__geology_model_and_styles.sql`** 新增 `geology`；V9 文件夹、V10 API Key 权限为控制面功能）：`V4__layer_service_version.sql` 给 `gis_core.gis_layers` 增加 `service_version`（Worker 不访问 `gis_layers`），`V5__mvt_service_type.sql` 增加 MVT 服务类型，`V6__three_model_and_gravity_field.sql` 扩展服务类型/类别，**`V7__merge_three_model_into_model_3d.sql` 将资产类别 `three_model` 合并进 `model_3d`（V7 时 `gis_datasets.category` 五类：`vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`；已有 `three_model` 行 UPDATE 为 `model_3d`；v1.9/V8 再新增第六类 `geology`）**；`gis_layers.service_type` 仍保留 `three_model`（`model_3d` 可按协议发布 3D Tiles 或 Three.js 单体模型），用户文案「重力数据」收敛为「重力数据」，资产名仍 `gravity_field`。Worker 使用的核心结构仍为 `gis_core.gis_datasets`/`gis_core.gis_jobs`/`gis_data`。
>
> **v1.13 数据工坊收敛（2026-12-27）**：对齐控制面 `gis-console-server` commit `8498007`（`e3feee8` 下线 `toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata` 并升级 `toolbox_imagery_tiles`；数据工坊 **6 组 17 个**现行单职责工具）。`toolbox_imagery_tiles` 新增：多输入（`gdalbuildvrt` 合并后统一切片）、`tileSrid`（3857 Web Mercator / 4326 WGS84 geodetic；顶层 `result_json.tileSrid` 回写）、`nodataColor`+`nodataTolerance`（`nearblack` 去边）；原 3 个旧影像单职责工具降级为废弃兼容（Worker 仍注册、旧行为/参数不变，仅用于历史重试）。默认 Registry 仍 **41 个**（`probe` light + 40 heavy；18 既有 + 17 现行 + 6 废弃兼容）。契约升至 v1.13；E2E 主集收敛为 17 个现行算子 + 8 个变体（详见 [5.22](#522-数据工坊v11317-个单职责工具) 与 5.22.6）。
>
> **v1.12 数据工坊（2026-12-27，历史）**：对齐控制面 `3a0a1c4`（当时数据工坊合并为 5 组 20 个单职责工具）。Worker 新增 `toolbox_imagery_tiles/imagery_mosaic/imagery_clip/imagery_nodata/terrain_mosaic/dem_contour/vector_simplify/reproject/format_convert/model_convert/3dtiles_merge/3dtiles_compress` 共 12 个单职责算子，并把原 3 个复合算子保留为仅历史重试兼容；当时 Registry 为 **41 个**（`probe` light + 40 heavy，其中 20 现行 + 3 废弃 `toolbox_*`）。当时契约升至 v1.12、E2E 脚本为 20 个主算子 + 变体与 dataset 模式；v1.13 起工具目录已收敛，本段仅作历史记录（五组目录见 5.22.2，现行口径以 v1.13 为准）。
>
> **v1.9 数据处理工具箱（2026-12-27 补交付，历史）**：新增 11 个 `toolbox_*` 重型算子（白模/模型/点云/OSGB → 3D Tiles、3D Tiles 变换/合并压缩升级、瓦片打包、影像处理、地形切片、MVT 矢量切片、格式转换与重投影）与工作目录落盘规范：`params_json` 携带 `dataDir`/`outputDir`/`inputMode`/`inputPaths`/`registerAsDataset`，执行后写 `<dataDir>/<outputDir>/task-meta.json`，摘要回写 `gis_core.gis_jobs.result_json`，并按映射上传 S3、更新派生 `targetDatasetId`。Worker 镜像新增 Node 24.22.0 与 `/opt/toolbox-node`（`@haot/osgb-converter`、`3d-tiles-tools`），Python 依赖新增 `Pillow`/`laspy[lazrs]`/`pyproj`；本地联调需把控制面 dataDir bind mount 进容器并设置 `TOOLBOX_DATA_DIR=/app/toolbox`（见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载)）。

---

## 1. 服务定位与架构

### 1.1 三个平面

| 平面 | 服务 | 职责 |
| --- | --- | --- |
| 控制面 | `gis-console-server` | 管理端 API、鉴权、数据集与任务编排；写 `gis_core.gis_jobs`（及 `gis_core.gis_outbox`），上传原始对象到 `gis-raw`；决定 `job_type` 与队列路由；提供任务失败重试/取消接口；RabbitMQ 模式下通过 Outbox 发布消息。**不执行 GDAL。** |
| 计算面 | `gis-processor`（本服务） | 消费 `light` / `heavy` 任务，执行 `probe`、`ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer` 以及 v1.13 数据工坊 17 个现行单职责 `toolbox_*` 算子（另保留 6 个废弃兼容；见 5.22），共 41 个算子；写 PostGIS 空间表（`gis_data.layer_*`）、`gis-cog` COG/影像 XYZ 瓦片/重力数据帧（默认）、`gis-terrain` 地形瓦片与 `gis-models` 3D Tiles/模型/Three.js 模型/地质模型；回写 `gis_core.gis_jobs` / `gis_core.gis_datasets`（V2 时间字段按状态机维护；v1.9 工具箱另写 `gis_jobs.result_json`）。`extrude_3dtiles` 只读源矢量表 `gis_data.layer_{sourceDatasetId}`，产物写 `models/{targetDatasetId}`；`build_imagery_tiles` 只读源影像（优先 `gis-cog` 的 `artifact_key`，缺失/失败回退 `gis-raw` 的 `raw_key`），产物写 `gis-cog` 的 `tiles/{targetDatasetId}`；`convert_model_3d` 只读源模型 `raw_key`，产物写 `gis-models` 的 `models/{targetDatasetId}/model.*` 或 `tileset.json`；`reproject`/`simplify`/`contour` 回写控制面预创建的派生目标数据集（源只读）；`ingest_three_model`/`ingest_gravity_field` 是直接重任务，解析上传源并回写**同一数据集**（`artifact_key=three/{id}/{entryFile}` 或 `gravity/{id}/manifest.json`）；v1.8 的 `ingest_imagery_tiles`/`ingest_terrain_tiles` 与 v1.9 的 `build_geology_model` 同为直接重任务，回写上传源数据集自身（`tiles/{id}`、`terrain/{id}`、`geology/{id}`）；`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 的 meta 写 `sourceType:"pre_tiled_zip"` 或地质建模字段（见 5.17/5.18/5.21）；V7 起 `ingest_three_model` 接收 `category=model_3d` 的独立模型（兼容旧 `three_model`），`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model` 的 meta 均写 `modelFormat`。v1.9 的 `toolbox_*` 在共享数据工作目录（dataDir）内读写，写 `<dataDir>/<outputDir>/task-meta.json` 并回写 `gis_jobs.result_json`；注册时按映射上传 `gis-models` 的 `models/{id}`/`toolbox/{id}`、`gis-terrain` 的 `terrain/{id}`/`toolbox/{id}`、`gis-cog` 的 `tiles/{id}`/`cog/{id}.tif`/`toolbox/{id}` 并更新控制面预建的派生数据集（见 5.22.4 与契约 §8.4）。**不接收业务请求，不决定路由，不访问 `gis-styles`、`public`、`gis_core.gis_outbox`/`gis_layers`。** |
| 出图面 | `gis-map-server` | 只读 Serving：瓦片、WMS/WFS、地形、3D Tiles、Three.js 模型与重力数据等，读取 PostGIS 矢量表、`gis-cog`、`gis-terrain`、`gis-models` 与 `gis-styles` 中的样式；不执行计算。 |

### 1.2 架构图

```mermaid
flowchart LR
  user["浏览器 / 管理端"] --> gw["API 网关 / 鉴权"]
  gw --> console["gis-console-server<br/>控制面"]
  gw --> map["gis-map-server<br/>出图面"]
  console -->|"写 gis_core.gis_jobs / gis_outbox"| pg[("PostgreSQL / PostGIS<br/>gis_core.gis_jobs · gis_datasets<br/>gis_data.layer_*；public 仅认证/API Key")]
  console -->|"上传原始对象（STORAGE_TYPE=s3）"| raw[("RustFS: gis-raw")]
  console -->|"Outbox 发布（RabbitMQ 模式）"| mq[("RabbitMQ<br/>gis.jobs.light / heavy / dlq")]
  mq -->|"light / heavy"| proc["gis-processor<br/>计算面（无公网入口）"]
  proc -.->|"QUEUE_BACKEND=postgres：轮询 gis_core.gis_jobs"| pg
  proc -->|"下载 raw_key（convert / contour / three / gravity / ingest_*_tiles / geology；reproject 影像缺 COG 时回退）"| raw
  proc -->|"写 gis_data.layer_* / 回写 gis_core 状态"| pg
  proc -.->|"extrude_3dtiles：只读 gis_data.layer_* 源表"| pg
  proc -->|"cog/{id}.tif / tiles/{id}/... / gravity/{id}/...（默认）"| cog[("RustFS: gis-cog")]
  proc -.->|"build_imagery_tiles / reproject：优先读源 COG；重力数据默认写 gis-cog"| cog
  proc -->|"terrain/{dataset_id}/..."| terrain[("RustFS: gis-terrain")]
  proc -->|"models/{id}/...（package / extrude / convert）/ three/{id}/...（Three.js）/ geology/{id}/...（地质建模）"| models[("RustFS: gis-models")]
  map -->|"读取 PostGIS / 成品对象"| pg
  map --> cog
  map --> terrain
  map --> models
  map -.->|"样式（Worker 无权访问）"| styles[("RustFS: gis-styles")]
  prom["Prometheus"] -.->|"抓取 :9090/metrics"| proc
```

### 1.3 一次任务的典型路径

1. 控制面在事务中写入 `gis_core.gis_datasets` 与 `gis_core.gis_jobs`（`status=pending`，`queue=light|heavy`）；RabbitMQ 模式下同时写 `gis_core.gis_outbox`。业务表位于 `gis_core`（V3）；`public` 只保留认证/API Key/Flyway 历史，Worker 不访问。对 `extrude_3dtiles`、`build_imagery_tiles`、`convert_model_3d`、`reproject`、`simplify`、`contour`，控制面在 `submit` 时校验参数并**预创建派生目标数据集**（`source_dataset_id=源数据集 ID`、`bbox=源 bbox`、`srid=源 srid`、`status=processing`；类别分别为 `model_3d`/`imagery`/`model_3d`，重投影与源同类，抽稀目标为 `vector`，等高线目标为 `vector`），将 `job.dataset_id` 设为该目标 ID，并把 `sourceDatasetId`/`targetDatasetId` 注入 `params_json`（抽稀/等高线还可带各自算法参数）。`ingest_three_model`/`ingest_gravity_field` 是**直接重任务**：控制面为上传的数据集本身创建任务，`job.dataset_id=dataset.id`，不创建派生目标；v1.8 的 `ingest_imagery_tiles`/`ingest_terrain_tiles` 与 v1.9 的 `build_geology_model` 同为直接重任务（回写上传源数据集本身，不创建派生目标）。V7 起上传 `model_3d` 时按 `rawKey` 后缀自动分流：独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply` → `ingest_three_model`，其它（如 `.zip`/`.osgb`）→ `package_3dtiles`；`gravity_field` → `ingest_gravity_field`。v1.8 起上传 `imagery`/`terrain` 的 `.zip` 预切片包自动分流到 `ingest_imagery_tiles`/`ingest_terrain_tiles`（非 ZIP 分别走 `build_cog`/`build_terrain`）；上传 `geology` 时控制面自动下发 `probe`，`build_geology_model` 由显式提交触发（`params_json.srid` 必填）。
2. 消息通过 Outbox 投递到 `gis.jobs.light` / `gis.jobs.heavy`；或由 Worker 在 `QUEUE_BACKEND=postgres` 时直接轮询 `gis_core.gis_jobs`。
3. Worker 用 `UPDATE ... WHERE ... RETURNING` 原子抢占任务：`status=running`、`retry_count+1`、设置 `worker_id` 与 `lease_until`、`started_at=COALESCE(started_at, now())`、`finished_at=NULL`。重复消息或已被其他 Worker 持有的任务会被幂等跳过/延迟重试。
4. 除下述特例外，Worker 从 `gis-raw` 下载 `raw_key` 到本地任务目录（`WORK_DIR/job_{id}/`），必要时安全解压 ZIP，调用 GDAL CLI。`extrude_3dtiles` **不读取 `raw_key`/`gis-raw`**：从 `gis_data.layer_{sourceDatasetId}` 只读导出面要素，纯 Python 构建白模；`simplify` **不读取对象存储**，直接在 PostGIS 源表上执行 `ST_SimplifyPreserveTopology`/`ST_Simplify` 生成目标表；`reproject(vector)` 只读导出源表并导入重投影后的目标表。`build_imagery_tiles` 优先读取**源数据集**的 `artifact_key`（`cog/...`，从 `gis-cog` 下载）；缺失/失败才回退源 `raw_key`，按 `gdal2tiles`（容器）/`gdalwarp`（无 gdal2tiles 时的回退）切 XYZ 瓦片。`convert_model_3d` 直接从 `gis-raw` 下载**源数据集** `raw_key`（`.glb/.gltf/.obj/.zip`），纯 Python 解析转换（不调用 GDAL）；`package_3dtiles`/`probe(model_3d)` 使用各自的模型下载器。`reproject(imagery)` 优先源 `cog/` artifact、缺失/失败回退源 `raw_key`（栅格白名单），`gdalwarp` 重投影后 `gdal_translate -of COG` 上传；`contour` 只用源 `terrain` 的 `raw_key` 下载 DEM（ZIP 安全解包），`gdal_contour -of GPKG` 保留原始 CRS 后再用 `ogr2ogr -t_srs EPSG:4326` 导入；`ingest_three_model`/`ingest_gravity_field` 直接下载上传数据集的 `raw_key`（ZIP 安全解包），前者纯 Python 解析 GLB/GLTF/OBJ/FBX/STL/PLY 并原字节上传，后者解析 NetCDF/GeoTIFF/GFC/SHC/CSV/JSON 并输出重力数据帧与 manifest（GeoTIFF 用 GDAL，NetCDF-4 用可选 `netCDF4`）。`ingest_imagery_tiles`/`ingest_terrain_tiles` 直接下载上传数据集的 raw `.zip` 并自行安全解包（不经过 `prepare_source`，不调用 GDAL）；`build_geology_model` 直接下载上传数据集的 `raw_key`（`.zip/.csv/.xlsx`），ZIP 经安全解包后纯 Python 解析钻孔表、插值并构建地质模型（不调用 GDAL）。
5. 成功时在一个数据库事务中把任务置为 `succeeded`（`progress=100`、`finished_at=now()`），并更新 `gis_core.gis_datasets` 的 `status`、`meta_json`、`bbox`、`srid`、`table_name`、`center_*` 或成品 Key（`cog/{id}.tif` / `terrain/{id}` / `models/{id}/tileset.json` / `tiles/{id}` / `three/{id}/...` / `gravity/{id}/manifest.json` / `geology/{id}`）；成品先上传到对应桶再回写。`extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d`/`reproject`/`simplify`/`contour` 回写的是派生目标数据集（`targetDatasetId`），源数据集或源表保持只读；`source_dataset_id` 由控制面预创建时写入，Worker 不回写。`build_imagery_tiles` 写 `artifact_key=tiles/{targetId}`；`convert_model_3d` 写 `models/{targetId}/model.{glb,gltf,obj}` 或 `models/{targetId}/tileset.json`；`reproject(imagery)` 写 `cog/{targetId}.tif`，`simplify`/`contour` 写 `gis_data.layer_{targetId}`；`ingest_three_model`/`ingest_gravity_field` 直接回写上传源数据集本身（`three/{id}/{entryFile}`、`gravity/{id}/manifest.json`），不写 `center_*`（重力数据写 `srid=4326` 与 WGS84 `bbox`，Three.js 模型不写 dataset `bbox`/`center_*`，局部三维 bbox 只在 meta）。`ingest_imagery_tiles`/`ingest_terrain_tiles` 同样直接回写上传源数据集本身（`artifact_key=tiles/{id}` / `terrain/{id}`）：imagery 写 `srid=3857` 与 WGS84 `bbox`、不写 `center_*`；terrain 写 `srid=4326`、`bbox=layer.json.bounds`、`center_lng/lat`。`build_geology_model` 直接回写上传源数据集（`artifact_key=geology/{id}`、`srid=4326`、WGS84 `bbox`、`center_*`=地理锚点 origin）。
6. 失败时按 `retry_count` 回到 `pending`（`finished_at=NULL`，保留 `started_at`）或置为 `failed`（`finished_at=now()`）；RabbitMQ 模式下重试耗尽的消息被拒绝并进入 `gis.jobs.dlq`。V2 任务时间字段与 `idempotency_key` 语义见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)。

本服务进程本身**不保存业务状态**：任务状态都在 PostgreSQL，产物都在 RustFS/PostGIS，本地 `WORK_DIR` 仅为临时目录并在任务结束后删除。因此 Worker 可以横向扩缩容、随时被重启。

### 1.4 不在本服务范围内

- 用户鉴权、上传、任务提交/取消/重试的业务 API；这些由控制面提供。
- 队列路由与 `job_type` 白名单；由控制面 `GisJobServiceImpl` 决定。
- 数据库迁移与建表；由控制面 Flyway 迁移负责（本地 Compose 除外，见 [11.2](#112-docker-compose)）。
- 地图渲染/瓦片服务（`gis-map-server`）、`gis-styles` 样式桶的读写、Quantized-Mesh 生成工具、Draco/meshopt 压缩与模型轻量化/LOD、数据删除与存储垃圾回收、`gis_core.gis_outbox` 的投递；这些不在本服务范围内（`convert_model_3d` 仅做基础格式/轴/缩放转换，见 [5.11](#511-convert_model_3d)；Three.js 单体模型与重力数据只做“校验/解析 + 原字节或标准帧入库”，不做渲染、球谐时变合成、HDF5 纯 Python 解析或预览图，见 [5.15](#515-ingest_three_model)、[5.16](#516-ingest_gravity_field)），详见 [16. 已知限制与扩展点](#16-已知限制与扩展点)。

---

## 2. 目录结构

```text
gis-processor/
├── README.md
├── Dockerfile                     # GDAL 3.10.2 + Node 24.22.0 运行镜像（v1.9 工具箱），USER 10001:10001
├── docker-compose.yml             # 本地单机：PostGIS + RustFS + RabbitMQ + Worker
├── .env.example                   # 环境变量模板（复制为 .env）
├── pyproject.toml                 # 依赖、入口 gis-processor、pytest/ruff 配置
├── uv.lock
├── scripts/
│   ├── dev_worker_container.ps1   # v1.13 本地 Worker 容器：build / preview(19090) / cutover / rollback（默认回退 v20）/ status
│   └── e2e_toolbox.py             # v1.13 数据工坊端到端：生成 17 个现行主算子 + 8 变体输入 → 直连 DB 提交 → 校验产物/S3/注册
├── tools/toolbox-node/            # Node 24 工具箱包装脚本与依赖清单（node_modules 不入库，镜像构建时 npm ci）
│   ├── package.json, package-lock.json
│   ├── osgb_convert.mjs           # @haot/osgb-converter 封装（OSGB → 3D Tiles）
│   └── tiles_tools.mjs            # 3d-tiles-tools / gltf-transform 封装（compress 等）
├── src/gis_processor/
│   ├── main.py                    # 启动：校验配置 → 探针服务 → 依赖等待 → 消费线程 → 优雅停机
│   ├── config.py                  # pydantic-settings 全量环境变量与交叉校验
│   ├── models.py                  # JobType(41 种，含 23 个 toolbox_*)/Job(含 V2 时间与幂等键、V11 task_name/output_dir/result_json)/Dataset(含 category/center_*)/DatasetUpdate 等契约
│   ├── worker.py                  # JobProcessor、JobOutcome、租约心跳、进度、重试、停机释放
│   ├── metrics.py                 # 三个 Prometheus 指标 + 内部探针 HTTP 服务
│   ├── logging_setup.py           # structlog JSON 日志与 traceId/jobId 上下文
│   ├── handlers/
│   │   ├── base.py                # JobHandler、HandlerRegistry、JobContext、GdalRunner
│   │   ├── common.py              # 下载 raw、ZIP 安全解压、定位矢量/栅格源文件、resolve_asset_kind()
│   │   ├── gdal_utils.py          # gdalinfo/ogrinfo JSON 解析与元数据归一化
│   │   ├── probe.py               # probe 算子
│   │   ├── ingest_vector.py       # ingest_vector 算子
│   │   ├── build_cog.py           # build_cog 算子
│   │   ├── build_imagery_tiles.py # build_imagery_tiles 算子（影像 → Web Mercator XYZ 瓦片金字塔）
│   │   ├── ingest_imagery_tiles.py # ingest_imagery_tiles 算子（v1.8：预切片栅格瓦片 ZIP → gis-cog tiles/{id}，TMS→XYZ）
│   │   ├── build_terrain.py       # build_terrain 算子（DEM → Terrain-RGB 瓦片 + layer.json）
│   │   ├── ingest_terrain_tiles.py # ingest_terrain_tiles 算子（v1.8：预切片地形瓦片 ZIP → gis-terrain terrain/{id}）
│   │   ├── terrain_tiles.py       # XYZ 瓦片范围/缩放规划、Terrain-RGB 编解码、纯 Python PNG、layer.json
│   │   ├── model3d.py             # 3D Tiles/glTF 校验、包围体换算、定位参数、单模型封装 tileset
│   │   ├── package_3dtiles.py     # package_3dtiles 算子（ZIP 校验上传 / 单模型封装）
│   │   ├── extrude_mesh.py        # 白模纯 Python 构建：ENU 投影、带孔三角化、glTF 2.0 GLB、b3dm、分块与 tileset
│   │   ├── extrude_3dtiles.py     # extrude_3dtiles 算子（源矢量面按高度字段挤出白模 → gis-models）
│   │   ├── convert_model_3d.py    # convert_model_3d 算子（GLB/GLTF/OBJ/3D Tiles 格式/轴/缩放转换 → gis-models）
│   │   ├── model_convert_core.py  # 纯 stdlib 模型解析/写出：GLB/GLTF/OBJ/b3dm/3D Tiles、轴/缩放、安全 URI 校验
│   │   ├── reproject.py           # reproject 算子（vector/imagery 重投影到目标 EPSG；矢量新表 / 影像新 COG）
│   │   ├── simplify.py            # simplify 算子（PostGIS ST_SimplifyPreserveTopology / ST_Simplify 抽稀）
│   │   ├── contour.py             # contour 算子（terrain DEM → gdal_contour GPKG → PostGIS 等高线）
│   │   ├── ingest_three_model.py  # ingest_three_model 算子（V7 归属 model_3d；Three.js GLB/GLTF/OBJ/FBX/STL/PLY/ZIP 原字节入库，meta.modelFormat）
│   │   ├── three_model_core.py    # 纯 stdlib Three.js 模型解析/统计（复用 model_convert_core；FBX/STL/PLY 解析）
│   │   ├── ingest_gravity_field.py # ingest_gravity_field 算子（重力数据解析、f32 帧与 manifest 上传）
│   │   ├── gravity_field_core.py  # 重力数据解析/归一化：NetCDF classic、netCDF4、GeoTIFF、GFC/SHC、CSV/JSON、ZIP
│   │   ├── build_geology_model.py # build_geology_model 算子（v1.9：钻孔表 → 地质插值/网格 → gis-models geology/{id}）
│   │   ├── geology_core.py        # 钻孔表质检、地层排序、建模参数与产物清单（v1.9）
│   │   ├── geology_input.py       # CSV/XLSX/ZIP 双表钻孔输入解析（纯标准库）
│   │   ├── geology_crs.py         # 显式源 SRID → WGS84/ENU/glTF 坐标归一（v1.9）
│   │   ├── geology_interp.py      # kriging / rbf / idw 规则网格插值（v1.9）
│   │   ├── geology_mesh.py        # 逐地层封闭实体 GLB 与 surfaces.bin 构建（v1.9）
│   │   ├── clip.py                # clip 算子（矢量 / 栅格裁剪）
│   │   ├── buffer.py              # buffer 算子（矢量测地缓冲）
│   │   ├── toolbox_core.py        # v1.9 工具箱基座：任务解析、dataDir 映射、路径安全、输入物化、task-meta/result_json、注册上传
│   │   ├── toolbox_node.py        # Node 24 受控子进程：包装脚本/node_modules 定位、超时/取消、进程组回收
│   │   ├── toolbox_params.py      # camelCase/snake_case 参数容错解析
│   │   ├── toolbox_white_model.py # toolbox_white_model_3dtiles：矢量面按高度拉伸 → 3D Tiles 白模
│   │   ├── toolbox_model_to_3dtiles.py # toolbox_model_to_3dtiles：OBJ/FBX/GLB/glTF/STL/PLY → 3D Tiles
│   │   ├── toolbox_pointcloud.py + toolbox_pointcloud_core.py # toolbox_pointcloud_3dtiles：LAS/LAZ/PLY → pnts 3D Tiles
│   │   ├── toolbox_osgb.py        # toolbox_osgb_3dtiles：OSGB → 3D Tiles（Node 封装）
│   │   ├── toolbox_3dtiles_transform.py # toolbox_3dtiles_transform：根变换矩阵纠偏
│   │   ├── toolbox_3dtiles_process.py + toolbox_3dtiles_core.py # 已废弃兼容 toolbox_3dtiles_process（历史重试）；merge/compress 逻辑供新工具复用
│   │   ├── toolbox_tiles_package.py + toolbox_tiles_package_core.py # toolbox_tiles_package：散列目录 / MBTiles / ZIP
│   │   ├── toolbox_imagery_process.py # 已废弃兼容 toolbox_imagery_process（历史重试）；切片/单图核心逻辑供新工具复用
│   │   ├── toolbox_terrain_tiles.py + toolbox_quantized_mesh.py # toolbox_terrain_tiles：DEM → Quantized-Mesh / Terrain-RGB
│   │   ├── toolbox_vector_tiles.py + toolbox_vector_common.py # toolbox_vector_tiles：矢量 → MVT（directory/zip/mbtiles）
│   │   ├── toolbox_imagery.py      # v1.13：imagery_tiles（多输入、tileSrid 4326/3857、nodataColor 去边）+ 废弃兼容 imagery_mosaic/clip/nodata
│   │   ├── toolbox_terrain_mosaic.py / toolbox_dem_contour.py / toolbox_vector_simplify.py # v1.12 地形镶嵌/DEM 等高线/矢量简化
│   │   ├── toolbox_model_convert.py / toolbox_3dtiles_merge.py / toolbox_3dtiles_compress.py # v1.12 模型转换/合并/压缩
│   │   ├── toolbox_format_reproject.py # toolbox_reproject + toolbox_format_convert 单职责实现；兼容旧 toolbox_format_reproject
│   │   ├── toolbox_tiles_common.py # 工具箱 3D Tiles 包复制/统计等公共工具
│   │   └── __init__.py            # build_default_registry()（41 个算子 = 18 既有 + 17 现行数据工坊 + 6 废弃兼容）
│   ├── queue/
│   │   ├── base.py                # Consumer 抽象
│   │   ├── rabbitmq.py            # Quorum 队列、DLQ、ACK/NACK 结算、trace Header
│   │   └── pg_poller.py           # PostgreSQL SKIP LOCKED 轮询消费者
│   ├── db/repository.py           # 抢占、续租、进度、回写、schema 布局探测、PostGIS 元数据、export_vector_features()、simplify_vector_table()
│   ├── storage/s3_client.py       # S3/RustFS 受管桶（raw/cog/terrain/models + 可覆盖 gravity）、Key 校验、COG 上传、目录批量上传（MIME/gzip/并发）
│   └── security/archive.py        # ZIP 防 Zip Slip / 符号链接 / 压缩炸弹
├── tests/
│   ├── conftest.py, support.py    # GDAL 定位、PostGIS/RabbitMQ/S3 fixture、内存替身与样本构造
│   ├── fixtures/schema.sql        # gis_core 旧契约 data_type / cog_key 测试 Schema（V2 job 列）
│   ├── fixtures/schema_unified.sql# gis_core 统一资产目录 category / artifact_key 测试 Schema（V2 字段）
│   ├── test_gdal_handlers.py      # 真实 GDAL 的 probe/ingest_vector/build_cog 与 GdalRunner 测试
│   ├── test_build_terrain.py      # Terrain-RGB 纯函数 + 真实 GDAL 端到端测试
│   ├── test_ingest_imagery_tiles.py # ingest_imagery_tiles：89 项（布局/元数据/TMS/bbox/限额/上传/取消/Worker/注册表）
│   ├── test_ingest_terrain_tiles.py # ingest_terrain_tiles：当前 156 项（Quantized-Mesh/Terrain-RGB/layer.json/限额/取消）
│   ├── test_model3d_handlers.py   # 3D Tiles/glTF 校验、包围体、probe model_3d/terrain、package_3dtiles 测试
│   ├── test_extrude_3dtiles.py    # extrude_3dtiles：三角化/GLB/b3dm/Batch Table/分块/Handler/回写/取消测试
│   ├── test_extrude_integration.py # extrude_3dtiles 真实 PostGIS + JobProcessor 往返测试（需 GIS_TEST_UNIFIED_PG_DSN）
│   ├── test_imagery_tiles.py      # build_imagery_tiles：参数/COG优先/raw回退/gdalwarp回退 PNG/JPG/WEBP/回写/取消
│   ├── test_imagery_tiles_integration.py # build_imagery_tiles 真实 PostGIS + GDAL 往返（需 GIS_TEST_UNIFIED_PG_DSN）
│   ├── test_convert_model_3d.py   # convert_model_3d：GLB/GLTF/OBJ/ZIP/3D Tiles 转换/轴/缩放/安全/回写/取消
│   ├── test_convert_model_3d_integration.py # convert_model_3d 真实 PostGIS 参数化四目标格式（需 GIS_TEST_UNIFIED_PG_DSN）
│   ├── test_reproject.py          # reproject：vector/imagery 参数/命令/COG 校验/回退/回写/取消
│   ├── test_simplify.py           # simplify：PostGIS 抽稀/参数化/属性复制/GIST/回写/错误
│   ├── test_contour.py            # contour：GPKG 保 CRS/参数/字段/OGR FID 过滤/空结果/回写
│   ├── test_three_model.py        # ingest_three_model：model_3d 类目/modelFormat、GLB/GLTF/OBJ/FBX/STL/PLY/ZIP 解析、入口选择、原字节上传/回写
│   ├── test_gravity_field.py      # ingest_gravity_field：NetCDF/NC4/GeoTIFF/GFC/CSV/JSON/ZIP、帧编码、manifest/回写
│   ├── test_geology_model.py      # v1.9 build_geology_model：直接重任务/参数/回写/取消（48 项）
│   ├── test_geology_input.py, test_geology_crs.py, test_geology_interp.py, test_geology_mesh.py # v1.9 钻孔输入/坐标/插值/网格（共 563 项）
│   ├── test_v15_integration.py    # v1.5 真实 PostGIS：reproject(矢量/影像)、simplify(参数化)、contour（需 GIS_TEST_UNIFIED_PG_DSN）
│   ├── test_v16_integration.py    # v1.6 真实 PostGIS：ingest_three_model×2、ingest_gravity_field×2（需 GIS_TEST_UNIFIED_PG_DSN）
│   ├── test_clip_buffer.py        # clip（参数/GeoJSON/命令/真实 GDAL 栅格与缓冲）测试
│   ├── test_new_ops_integration.py# gis_core 统一库 + 真实 PostGIS 的新算子往返测试（clip/buffer/terrain/3D 与 41 算子注册表，可选）
│   ├── test_s3_rustfs_integration.py # 真实 RustFS/S3 集成测试（可选，需 GIS_TEST_S3_*）
│   ├── test_job_lifecycle.py      # 生命周期、租约、重试、停机、ACK 映射
│   ├── test_postgis_integration.py# 旧契约真实 PostGIS 集成测试
│   ├── test_unified_schema_integration.py # 统一资产目录集成测试
│   ├── test_schema_v3_integration.py      # V3 gis_core 三层 Schema 与 V2 时间字段测试（真实 unified PG）
│   ├── test_rabbitmq_integration.py       # 真实 RabbitMQ 集成测试
│   ├── test_archive_security.py   # ZIP 安全测试
│   ├── test_s3_key_validation.py  # Key 校验、目录上传与 S3Storage 契约（fake client）
│   ├── test_toolbox_core.py       # v1.9 工具箱基座：路径安全/输入物化/task-meta/result_json/注册/Node 运行器
│   ├── test_toolbox_pg_integration.py # v1.9 工具箱真实 PostgreSQL（独立测试库）往返
│   ├── test_toolbox_*.py          # v1.13 数据工坊算子单测（17 现行 + 6 废弃兼容；含 imagery_split/vector_raster_new/model_convert/3dtiles_split 等）
│   ├── test_toolbox_integration.py # v1.9 E2E 脚本辅助函数单测（非外部服务路径）
│   └── test_config_observability.py # 配置校验、探针、指标、JSON 日志
├── docs/
│   ├── 开发任务与接口契约.md      # 主契约 v1.13（2026-12-27）：V3 三层 Schema + V2 字段 + V11 工具箱字段（含 v1.8/v1.9/v1.9 工具箱/v1.12 数据工坊/v1.13 影像工具收敛）
│   ├── TASKS.md                   # 活跃任务（当前无未完成任务；v1.13 验收已归档至 archive/2026-12-27-imagery-v113-completed.md）
│   └── archive/
│       ├── README.md              # 归档目录规则
│       ├── 2026-12-20-completed.md # v1.3 extrude_3dtiles 任务要点与验收记录（历史）
│       ├── 2026-12-21-completed.md # v1.4 build_imagery_tiles / convert_model_3d 任务要点与验收记录（历史）
│       ├── 2026-12-22-completed.md # v1.5 reproject/simplify/contour + v1.6 ingest_three_model/ingest_gravity_field + v1.7 V7 类目/modelFormat 任务要点与验收记录
│       ├── 2026-12-23-completed.md # v1.9 build_geology_model 钻孔三维地质建模任务要点与验收记录（历史）
│       └── 2026-12-26-completed.md # v1.8 ingest_imagery_tiles / ingest_terrain_tiles 预切片 ZIP 入库任务要点与验收记录
└── deploy/
    ├── postgres/init.sql          # 仅本地 Compose 的旧契约初始化脚本（gis_core + V2 job 列）
    └── k8s/                       # 双池 Kubernetes 清单（见第 13 节）
        ├── namespace.yaml
        ├── configmap.yaml
        ├── secret.example.yaml    # 模板，不在 kustomization 中
        ├── deployment-light.yaml
        ├── deployment-heavy.yaml
        ├── service.yaml
        ├── pdb.yaml
        ├── hpa.yaml
        ├── networkpolicy.yaml
        ├── servicemonitor.yaml    # 可选，需 Prometheus Operator CRD
        └── kustomization.yaml
```

---

## 3. 技术栈

| 层 | 选型 | 说明 |
| --- | --- | --- |
| 语言/运行时 | Python 3.12+（镜像内 3.12） | `requires-python >= 3.12` |
| 地理处理 | GDAL/OGR CLI 3.10.2（`extrude_3dtiles`、`convert_model_3d`、`simplify`、`ingest_three_model`、`ingest_imagery_tiles`、`ingest_terrain_tiles`、`build_geology_model` 不依赖 GDAL；`ingest_gravity_field` 仅 GeoTIFF 分支用 GDAL） | 镜像 `ghcr.io/osgeo/gdal:ubuntu-small-3.10.2`；调用 `gdalinfo`、`ogrinfo`、`ogr2ogr`、`gdalwarp`、`gdal_translate`、`gdal_contour`，影像切片优先 `gdal2tiles`（缺失时回退逐瓦片 `gdalwarp`）；Terrain-RGB PNG 切片/编码、3D Tiles 校验、`extrude_3dtiles` 白模网格/GLB/b3dm、`convert_model_3d` 的 GLB/GLTF/OBJ/b3dm/3D Tiles、`ingest_three_model` 的 GLB/GLTF/OBJ/FBX/STL/PLY、`ingest_imagery_tiles`/`ingest_terrain_tiles` 的预切片校验与归一化、`build_geology_model` 的钻孔解析/插值/GLB 网格与 `gravity_field_core` 的 NetCDF classic/GFC/CSV/JSON 解析写出为纯 Python 实现（不启动 GDAL 子进程；convert 等算子仅标准库） |
| 科学计算/时变场 | `netCDF4>=1.7,<2`（镜像实测 1.7.6）+ numpy 2.5.5（传递依赖） | 仅用于 `.nc4`/HDF5 格式；由 `pip install .` 自动安装。NetCDF classic（CDF-1/2/5）仍由纯 Python 解析；镜像 GDAL 3.10.2 未编译 NetCDF/HDF5 驱动，`.nc4` 不走 GDAL |
| 工具箱/Node 24（v1.9） | Node.js **24.22.0**（`node`/`npm`/`npx`，镜像内 `/usr/local/bin`）+ `tools/toolbox-node` 生产依赖（`@haot/osgb-converter@0.2.2`、`3d-tiles-tools@0.5.4`，镜像内 `/opt/toolbox-node`）；Python `Pillow>=10,<13`、`laspy[lazrs]>=2.5,<3`、`pyproj>=3.6,<4` | OSGB 转换与 3D Tiles 后处理（merge/compress/upgrade）经 Node 子进程；点云 LAS/LAZ 由 laspy+lazrs 读取；影像/地形/瓦片处理使用 Pillow/pyproj/GDAL。Dockerfile 从 nodejs.org 下载 Node 24.22.0 linux-x64 并校验 SHA-256（不依赖 Docker Hub 的 node 镜像）；`tools/toolbox-node/node_modules` 在 Linux 构建阶段 `npm ci --omit=dev --ignore-scripts` 安装（宿主机 Windows 原生模块不进入镜像） |
| 配置 | pydantic-settings 2.x | 启动时强校验；敏感项用 `SecretStr` |
| 数据库 | PostgreSQL 18 + PostGIS 3.7（Compose）；psycopg 3 + psycopg_pool | V3 三层 Schema：业务/任务表在 `gis_core`（`gis_core.gis_jobs`、`gis_core.gis_datasets`，V2 字段含时间/幂等键），空间表 `gis_data.layer_{id}`；`public` 仅认证/API Key/Flyway，Worker 不访问 |
| 队列 | RabbitMQ 4（Quorum 队列 + DLQ）或 PostgreSQL 轮询 | `pika`；`QUEUE_BACKEND` 取 `rabbitmq` 或 `postgres` |
| 对象存储 | RustFS 1.1.0（S3 兼容）或任意 S3 | `boto3`，默认 path-style；`gis-raw` 只读，`gis-cog` / `gis-terrain` / `gis-models` 与重力桶读写（`S3_GRAVITY_BUCKET` 默认复用 `gis-cog`）；不访问 `gis-styles` |
| 可观测性 | `prometheus_client` + 标准库 `http.server`；`structlog` | 自定义 Registry，仅 3 个业务指标；stdout JSON 日志 |
| 测试/质量 | pytest、ruff、hatchling | `pytest`、`ruff check`、`ruff format --check` |

---

## 4. 关键模块说明

| 模块 | 职责 |
| --- | --- |
| [`main.py`](src/gis_processor/main.py) | 加载配置（失败退出码 2、仅记录字段错误不回显值）；先启动探针 HTTP；`SIGTERM/SIGINT` 只置标志位；等待依赖（DB `SELECT 1` + S3 桶检查/创建）；按 `WORKER_CONCURRENCY` 启动消费者线程并置 ready；停机时清 ready、等在途任务、关闭探针/连接池。 |
| [`config.py`](src/gis_processor/config.py) | 全部环境变量、类型/范围校验与交叉校验；`model_copy_safe()` 提供不含密钥的启动日志摘要。 |
| [`models.py`](src/gis_processor/models.py) | `JobType`（41 种，含 v1.4 `EXTRUDE_3DTILES`/`BUILD_IMAGERY_TILES`/`CONVERT_MODEL_3D`、v1.5/v1.6 `REPROJECT`/`SIMPLIFY`/`CONTOUR`/`INGEST_THREE_MODEL`/`INGEST_GRAVITY_FIELD`、v1.8 `INGEST_IMAGERY_TILES`/`INGEST_TERRAIN_TILES`、v1.9 `BUILD_GEOLOGY_MODEL`、v1.12/v1.13 数据工坊 `TOOLBOX_*` 23 种 = 17 现行 + 6 废弃兼容）、`Job`（含 V2 `started_at`/`finished_at`/`idempotency_key` 与 V11 `task_name`/`output_dir`/`result_json`；`dataset_id` 可为 NULL）、`Dataset`（`data_type`、`category`、`center_lng/lat/alt`、`artifact_key` 属性）、`DatasetUpdate`（含 `artifact_key`、`center_*`）、`JobMessage`（toolbox 允许 `datasetId=null`）、`ClaimOutcome`、`LeaseRenewal`、`FailureOutcome`、`VectorTableMetadata`；空间表名白名单函数；消息体严格校验。 |
| [`worker.py`](src/gis_processor/worker.py) | `JobOutcome` 与 `ShutdownController`；`JobProcessor.handle_message`（RabbitMQ）/`process_claim`（PG）；原子抢占后的执行、心跳续租、进度持久化、看门狗、失败/取消/租约丢失分类、优雅停机释放回 pending（`retry_count-1`）、任务目录清理、日志上下文。 |
| [`handlers/base.py`](src/gis_processor/handlers/base.py) | `JobHandler` 抽象、`HandlerRegistry`、`JobContext`；`GdalRunner`：`list[str]` 启动（无 shell）、工具名/虚拟路径校验、超时与取消轮询、杀进程组、`PGPASSWORD` 注入与 `PG:` 参数脱敏日志。 |
| [`handlers/common.py`](src/gis_processor/handlers/common.py) | 下载 `raw_key` 到 `input/source{suffix}`；识别 ZIP 并安全解压；按优先级定位第一个源文件（栅格扩展名含 `.dem/.asc/.hgt`）；忽略隐藏文件与 `__MACOSX`；`resolve_asset_kind()` 解析 `category`/`data_type`（当前六类 `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`，即 V7 五类 + v1.9 `geology`；保留旧 `three_model` 兼容识别，并在 `data_type` 兜底前识别 `gravity_field`/`geology`）。 |
| [`handlers/gdal_utils.py`](src/gis_processor/handlers/gdal_utils.py) | 解析 `gdalinfo -json` / `ogrinfo -json -so -al`；提取 EPSG（`stac.proj:epsg` → PROJJSON → WKT）、WGS84 bbox、波段/字段/要素数；输出算子 `meta_json`。 |
| [`handlers/probe.py`](src/gis_processor/handlers/probe.py)、[`ingest_vector.py`](src/gis_processor/handlers/ingest_vector.py)、[`build_cog.py`](src/gis_processor/handlers/build_cog.py)、[`build_imagery_tiles.py`](src/gis_processor/handlers/build_imagery_tiles.py)、[`ingest_imagery_tiles.py`](src/gis_processor/handlers/ingest_imagery_tiles.py)、[`build_terrain.py`](src/gis_processor/handlers/build_terrain.py)、[`ingest_terrain_tiles.py`](src/gis_processor/handlers/ingest_terrain_tiles.py)、[`package_3dtiles.py`](src/gis_processor/handlers/package_3dtiles.py)、[`extrude_3dtiles.py`](src/gis_processor/handlers/extrude_3dtiles.py)、[`convert_model_3d.py`](src/gis_processor/handlers/convert_model_3d.py)、[`ingest_three_model.py`](src/gis_processor/handlers/ingest_three_model.py)、[`ingest_gravity_field.py`](src/gis_processor/handlers/ingest_gravity_field.py)、[`build_geology_model.py`](src/gis_processor/handlers/build_geology_model.py)、[`reproject.py`](src/gis_processor/handlers/reproject.py)、[`simplify.py`](src/gis_processor/handlers/simplify.py)、[`contour.py`](src/gis_processor/handlers/contour.py)、[`clip.py`](src/gis_processor/handlers/clip.py)、[`buffer.py`](src/gis_processor/handlers/buffer.py) 与各 `toolbox_*.py`（23 个 `toolbox_*` job_type：17 现行 + 6 废弃兼容；及 `toolbox_core.py`/`toolbox_node.py`/`toolbox_params.py` 等公共模块，见 5.22 与 §18） | 41 个内置算子（18 既有 + 17 现行单职责 toolbox + 6 废弃兼容）；`terrain_tiles.py`、`model3d.py`、`extrude_mesh.py`、`model_convert_core.py`、`three_model_core.py`、`gravity_field_core.py`、`geology_core.py`/`geology_input.py`/`geology_crs.py`/`geology_interp.py`/`geology_mesh.py` 为对应的切片/3D 校验/白模构建/格式转换/模型检查/重力数据解析/地质建模公共模块，工具箱另有 `toolbox_white_model_core.py`、`toolbox_pointcloud_core.py`、`toolbox_3dtiles_core.py`、`toolbox_tiles_package_core.py`、`toolbox_quantized_mesh.py`、`toolbox_raster_common.py`、`toolbox_vector_common.py` 等；详见第 5 节。 |
| [`handlers/ingest_imagery_tiles.py`](src/gis_processor/handlers/ingest_imagery_tiles.py) | **v1.8 预切片栅格瓦片 ZIP 直接入库**（`imagery`、`heavy`、直接重任务）：`job.dataset_id==dataset.id`、忽略 `params_json`、`raw_key` 仅 `.zip`；安全解包、布局/可选 `tilemapresource.xml`/`metadata.json` 校验、TMS→XYZ 归一化、bbox 单位识别，上传 `gis-cog` 的 `tiles/{id}` 并回写同一数据集（`srid=3857`、WGS84 bbox、`meta_json`，不写 `center_*`）；纯标准库、无 GDAL/子进程。详见 [5.17](#517-ingest_imagery_tiles)。 |
| [`handlers/ingest_terrain_tiles.py`](src/gis_processor/handlers/ingest_terrain_tiles.py) | **v1.8 预切片地形瓦片 ZIP 直接入库**（`terrain`、`heavy`、直接重任务）：校验唯一 `layer.json` 与同级瓦片，支持 Quantized-Mesh `.terrain` 与 Terrain-RGB `.png/.webp`；上传 `gis-terrain` 的 `terrain/{id}`（`layer.json` 原字节 + 瓦片），回写同一数据集（`srid=4326`、`bbox=layer.json.bounds`、`center_lng/lat`、`meta_json`）；纯标准库、无 GDAL/子进程。详见 [5.18](#518-ingest_terrain_tiles)。 |
| [`handlers/build_geology_model.py`](src/gis_processor/handlers/build_geology_model.py) 与 [`geology_core.py`](src/gis_processor/handlers/geology_core.py)/[`geology_input.py`](src/gis_processor/handlers/geology_input.py)/[`geology_crs.py`](src/gis_processor/handlers/geology_crs.py)/[`geology_interp.py`](src/gis_processor/handlers/geology_interp.py)/[`geology_mesh.py`](src/gis_processor/handlers/geology_mesh.py) | **v1.9 钻孔三维地质建模**（`geology`、`heavy`、直接重任务）：`raw_key` 仅 `.zip/.csv/.xlsx`，`params_json` 必填 `srid`（`interpolation`/`gridSize`/`bufferRatio`/`schemeId` 可选）；纯标准库解析钻孔表、质检、坐标归一、kriging/rbf/idw 插值并生成 `geology/{id}/`（`manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`）；回写同一数据集（`artifact_key=geology/{id}`、`srid=4326`、bbox、`center_*`=origin、meta）；不调用 GDAL、不访问配色表。详见 [5.21](#521-build_geology_modelv19) 与契约 §5。 |
| [`handlers/three_model_core.py`](src/gis_processor/handlers/three_model_core.py) | 纯标准库 Three.js 模型检查：GLB/GLTF/OBJ 复用 `model_convert_core`；新增 ASCII/二进制 FBX（7000–10000，含 64 位偏移与 zlib 数组）与 ASCII/二进制 STL、PLY 解析；提取局部 bbox、顶点/三角面/网格/图元数、材质与动画；不重写字节。 |
| [`handlers/gravity_field_core.py`](src/gis_processor/handlers/gravity_field_core.py) | 纯 Python 重力数据核心：NetCDF classic CDF-1/2/5（record/scale/offset/fill/任意轴序）、GFC/SHC 静态球谐合成、CSV/JSON 规则网格与 ZIP 多历元合并；GeoTIFF 由注入的 GDAL 回调处理；`.nc4`/HDF5 按需 `netCDF4`；输出规则网格、逐历元 f32 与 manifest。 |
| [`handlers/model_convert_core.py`](src/gis_processor/handlers/model_convert_core.py) | 纯标准库（无 GDAL/numpy/trimesh 依赖）读取/写出 GLB、GLTF、OBJ、b3dm/3D Tiles；accessor/节点变换/多图元/材质、轴旋转与缩放、ZIP 包检测与安全 URI 规则；`convert_model_3d` 的核心实现。 |
| [`queue/rabbitmq.py`](src/gis_processor/queue/rabbitmq.py) | 幂等声明 `gis.jobs.dlq` 与两个 Quorum 主队列；`X-Trace-Id` 头解析；消息体解析；消费循环与重连；按 `JobOutcome` 执行 ACK / NACK(requeue) / 拒绝进 DLQ。 |
| [`queue/pg_poller.py`](src/gis_processor/queue/pg_poller.py) | 对 `gis_core.gis_jobs` 的 `SELECT ... FOR UPDATE SKIP LOCKED` 抢占轮询；周期性 `fail_exhausted_jobs` 回收（写 `finished_at`）。 |
| [`db/repository.py`](src/gis_processor/db/repository.py) | 访问 **`gis_core.gis_jobs` / `gis_core.gis_datasets`** 与 `gis_data.layer_*`（不访问 `public`）；任务抢占/续租/进度/成功/失败/停机释放及 V2 `started_at`/`finished_at` 维护；`gis_core.gis_datasets` 双布局探测与 `center_*`/`artifact_key` 写回；读取 `idempotency_key`；`update_dataset()`；PostGIS 元数据、`vector_table_exists()`、`buffer_vector_table()`（参数化 `ST_Buffer`）、`export_vector_features()`（白名单表只读 `ST_AsGeoJSON` + `to_jsonb(t)-'geom'`）、`simplify_vector_table()`（`ST_SimplifyPreserveTopology`/`ST_Simplify`，只读源表、DROP 重建目标表 + GIST 索引）；artifact 白名单含 `models/{id}/tileset.json`、`models/{id}/model.{glb,gltf,obj}`、`tiles/{id}`、`gravity/{id}/manifest.json` 与安全 `three/{id}/...`；全部 SQL 参数化/白名单。 |
| [`storage/s3_client.py`](src/gis_processor/storage/s3_client.py) | Key 校验（路径穿越、URL、`/vsi` 等）；`ensure_buckets()` 确保受管桶（raw/cog/terrain/models + 重力桶，`S3_GRAVITY_BUCKET` 默认 `gis-cog`，去重）；`download_raw`/`download_cog`；`build_imagery_tiles_prefix()`、`build_three_prefix()`（`three/{id}`）、`build_gravity_prefix()`（`gravity/{id}`）与 `guess_content_type()`；`upload_cog` 与 `upload_directory`（MIME、gzip `Content-Encoding`、符号链接/路径校验、并发、进度/取消）；错误信息脱敏。 |
| [`security/archive.py`](src/gis_processor/security/archive.py) | ZIP 安全解压：成员名校验、防符号链接/重复目标、文件数与声明/实际解压字节数双重限额。 |
| [`metrics.py`](src/gis_processor/metrics.py)、[`logging_setup.py`](src/gis_processor/logging_setup.py) | 内部探针 HTTP 服务与指标；JSON 日志与 `service`/`traceId`/`jobId` 必选字段。 |

---

## 5. 算子

当前注册 **41 个内置算子**：18 个既有算子（`probe`、`ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer`）+ **17 个现行单职责 `toolbox_*`**（6 组：栅格与影像 1 / 地形 3 / 矢量 2 / 三维切片 5 / 后处理 3 / 通用工具 3，完整列表与参数见 [5.22.2](#5222-工具目录v1136-组-17-个单职责工具与产物) 与契约 §8.2）+ **6 个废弃兼容**（`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`，仅历史重试）。全部注册在 [`handlers/__init__.py`](src/gis_processor/handlers/__init__.py) 的 `build_default_registry()` 中。`probe` 走 `light`，其余 **40 个**走 `heavy`（见 [6.3](#63-rabbitmq-拓扑)）。控制面数据工坊只允许 17 个现行工具，6 个废弃兼容类型不再允许新提交。未知 `job_type` 的处理见 [16.2](#162-未知任务类型会怎样)。v1.13 数据工坊见 [5.22](#522-数据工坊v11317-个单职责工具)；v1.12 数据工坊验收记录保留于 [`docs/archive/2026-12-27-workshop20-completed.md`](../../docs/archive/processor/2026-12-27-workshop20-completed.md)（历史），当前进度以 [`docs/TASKS.md`](../../docs/TASKS.md) 为准。

### 5.1 公共输入准备

本节描述的是使用 `prepare_source()` 的算子/分支；例外：`probe(model_3d)` 与 `package_3dtiles` 使用专门的模型下载器 `download_model_source()`；`extrude_3dtiles` 不使用 `raw_key`（只读源矢量表 `gis_data.layer_{sourceDatasetId}`，见 [5.9](#59-extrude_3dtiles)）；`build_imagery_tiles` 不使用 `prepare_source()`，而是优先从 `gis-cog` 读取**源数据集**的 `artifact_key`（`cog/...`），缺失/失败才回退 `gis-raw` 的 `raw_key`，详见 [5.10](#510-build_imagery_tiles)；`convert_model_3d` 直接从 `gis-raw` 读取**源数据集**的 `raw_key`（`.glb/.gltf/.obj/.zip`，ZIP 走 `safe_extract_zip`），详见 [5.11](#511-convert_model_3d)；`reproject` 不使用 `prepare_source()`（矢量读源表，影像优先源 `cog/` artifact 后回退 raw，见 [5.12](#512-reproject)）；`simplify` 不读对象存储（只在 PostGIS 源表上抽稀，见 [5.13](#513-simplify)）；`contour` 用源 `terrain` 的 `raw_key` 自行下载 DEM/安全解包，见 [5.14](#514-contour)；`ingest_three_model`/`ingest_gravity_field` 直接下载上传数据集的 `raw_key` 并自行安全解包 ZIP，见 [5.15](#515-ingest_three_model)/[5.16](#516-ingest_gravity_field)；`ingest_imagery_tiles`/`ingest_terrain_tiles` 直接下载上传数据集的 raw `.zip` 并自行安全解包（不经过 `prepare_source`），见 [5.17](#517-ingest_imagery_tiles)/[5.18](#518-ingest_terrain_tiles)；`build_geology_model` 直接下载上传数据集的 `raw_key`（`.zip/.csv/.xlsx`，ZIP 走 `safe_extract_zip`），见 [5.21](#521-build_geology_modelv19)。其余算子/分支都通过 `handlers/common.prepare_source()` 从 `gis_datasets.raw_key` 读取原始对象：

1. `raw_key` 必须是合法的相对对象 Key，最终通过 boto3 从 `S3_RAW_BUCKET`（默认 `gis-raw`）下载到 `{WORK_DIR}/job_{job_id}/input/source{suffix}`；GDAL 只会拿到这个本地路径，**不会拿到 Key**。`suffix` 取 Key 末尾经白名单校验的小写扩展名（如 `.tif`、`.zip`，无不安全扩展名则为空）。模型下载器使用同一目录，文件名为 `source{suffix or '.bin'}`。
2. 如果 `raw_key` 以 `.zip` 结尾，或扩展名不在已知列表中但文件实际是 ZIP（`zipfile.is_zipfile`），则按 ZIP 安全解压到 `input/extracted/`，再按类型定位源文件。
3. 源文件定位规则（递归查找；忽略任一路径段以 `.` 开头或 `__MACOSX` 的文件；同一后缀多个候选时取排序后的第一个并记录告警）：

| 类型 | 扩展名优先级 | 说明 |
| --- | --- | --- |
| 矢量 | `.shp` > `.gpkg` > `.geojson` | Shapefile 的附属文件（`.dbf`、`.shx`、`.prj` 等）由 GDAL 按同名文件自动读取 |
| 栅格 | `.tif` > `.tiff` > `.img` > `.vrt` > `.jp2` > `.nc` > `.hdf` > `.h5` > `.grd` > `.dem` > `.asc` > `.hgt` | 影像 COG 与 DEM（`.dem`/`.asc`/`.hgt` 为地形新增）共用；非 ZIP 的单个栅格文件也支持；ZIP 内栅格为额外支持 |

4. 类型判定：新算子和 `probe` 使用 `resolve_asset_kind(dataset)` 解析资产类别：优先 `category`；**当前数据库资产类别为六类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`（V7 起前五类，v1.9/V8 新增 `geology`；`three_model` 仅为旧行/历史兼容，`resolve_asset_kind` 仍可识别并归一化到 `model_3d`）。旧契约没有 `category` 时，由 `data_type` 兜底（`vector → vector`、`raster/imagery → imagery`、`terrain/model_3d` 保持、`geology → geology`）；`gravity_field` 不会被 `data_type` 兜底误判。`model_3d` 资产包含 3D Tiles 与 Three.js 单体模型，由控制面按 `rawKey` 后缀分流到 `package_3dtiles` 或 `ingest_three_model`；`ingest_three_model` 接受 `model_3d`（兼容旧 `three_model`），不再要求 `category == 'three_model'`。`build_terrain`、`package_3dtiles`、`clip`、`buffer` 严格按类别执行或拒绝；`extrude_3dtiles` 要求**任务目标数据集**（`ctx.dataset` / `job.dataset_id`）为 `model_3d`，源矢量通过 `params.sourceDatasetId` 指定并校验为 `vector`（见 [5.9](#59-extrude_3dtiles)）；`build_imagery_tiles` 要求**源与目标均为 `imagery`**（读取源数据集并校验，见 [5.10](#510-build_imagery_tiles)）；`convert_model_3d` 要求**源与目标均为 `model_3d`**（读取源数据集并校验，见 [5.11](#511-convert_model_3d)）；`reproject` 源/目标必须同为 `vector` 或同为 `imagery`；`simplify` 源/目标必须均为 `vector`；`contour` 源必须 `terrain`、目标必须 `vector`；`ingest_three_model` 接受 `model_3d` 或旧 `three_model`（其 `resolve_asset_kind` 解析为 `model_3d`/`three_model`），且 `job.dataset_id==dataset.id`；`ingest_gravity_field` 只接受 `gravity_field` 且 `job.dataset_id==dataset.id`；`ingest_imagery_tiles` 只接受 `imagery` 且 `job.dataset_id==dataset.id`（直接重任务）；`ingest_terrain_tiles` 只接受 `terrain` 且 `job.dataset_id==dataset.id`（直接重任务）；`build_geology_model` 只接受 `geology` 且 `job.dataset_id==dataset.id`（直接重任务）；`probe` 对未知类别按本地文件扩展名兜底为矢量/栅格（栅格扩展名 → raster，否则 vector；ZIP 时先尝试矢量、失败再尝试栅格），不会兜底为 `terrain`/`model_3d`/`three_model`/`gravity_field`/`geology`（`probe` 无专用 `geology` 分支）。`ingest_vector` / `build_cog` 仍按 `explicit_data_type(data_type)` 做显式 `vector`/`raster` 互斥校验（见各算子）。
5. `gis_jobs.params_json` 的使用范围：`build_terrain`（`format`/`minZoom`/`maxZoom`）、`package_3dtiles`（定位与 `geometricError`）、`probe(model_3d)`（定位回退）、`extrude_3dtiles`（`sourceDatasetId`/`targetDatasetId`/`heightField`/`baseHeightField`/`heightScale`/`defaultHeight`/`color`）、`build_imagery_tiles`（`sourceDatasetId`/`targetDatasetId`/`minZoom`/`maxZoom`/`format`/`tileSize`/`resampling`）、`convert_model_3d`（`sourceDatasetId`/`targetDatasetId`/`targetFormat`/`upAxis`/`scale`/`draco`）、`reproject`（`sourceDatasetId`/`targetDatasetId`/`targetSrid`）、`simplify`（`sourceDatasetId`/`targetDatasetId`/`tolerance`/`preserveTopology`）、`contour`（`sourceDatasetId`/`targetDatasetId`/`interval`/`elevationField`）、`clip`（`bbox`/`geojson`、矢量 `sourceDatasetId`、栅格 `source`/`source_mode`）、`buffer`（距离/`segments`）、`build_geology_model`（`srid` 必填，`interpolation`/`gridSize`/`bufferRatio`/`schemeId`）会读取并校验它；`probe` 的矢量/影像/地形分支、`ingest_vector`、`build_cog` 不读取参数；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles` 是直接重任务，**完全忽略 `params_json`**（可为 `{}` 或任意额外键，不校验）。参数均逐项校验后再使用，详见各算子与 [9.4](#94-sql-与标识符白名单)。
6. 安全限额：ZIP 文件数 `MAX_ZIP_FILES`（默认 1000）、声明解压大小与实际写出字节数 `MAX_EXTRACT_BYTES`（默认 1 GiB）见 [9.3](#93-zip-安全)。原始对象下载本身未设置业务大小上限，受 `emptyDir`/磁盘与 `TASK_TIMEOUT_SECONDS` 约束；地形另有 `MAX_TERRAIN_ZOOM`/`MAX_TERRAIN_TILES`（见 [5.5](#55-build_terrain)）；`build_imagery_tiles` 在缺少 `gdal2tiles` 时的回退另有 4096 瓦片上限（见 [5.10](#510-build_imagery_tiles)）；`contour`、`ingest_three_model`、`ingest_gravity_field`、`ingest_imagery_tiles`、`ingest_terrain_tiles`、`build_geology_model` 的 ZIP 均受同一 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 限额；FBX/STL/PLY/NetCDF/模型/预切片瓦片/钻孔表均为纯 Python 内存解析，受任务内存与原始对象大小约束（见 [5.14](#514-contour)–[5.18](#518-ingest_terrain_tiles)、[5.21](#521-build_geology_modelv19) 与 [14.5](#145-资源规划与并发建议)）。
7. 常见错误：缺少 `raw_key`、`raw_key` 非法、S3 对象不存在、ZIP 为空/非法、找不到受支持源文件；这些都会使本次尝试失败并按重试策略处理。`extrude_3dtiles` 的常见错误是源表不存在/为空/无有效面、参数或字段非法、目标不是派生 `model_3d`；它不读取 `raw_key`，也不会因缺少 `raw_key` 失败（见 [5.9](#59-extrude_3dtiles)）。`build_imagery_tiles` 的常见错误是源/目标非 `imagery`、源影像 `artifact_key`/`raw_key` 均不可用、raw 后缀不受支持、bbox 缺失、回退瓦片数超过 4096、无瓦片或上传校验失败；`convert_model_3d` 的常见错误是源非 `model_3d`、`raw_key` 后缀不受支持/缺少、ZIP 安全拒绝、源模型格式/Draco/meshopt/URI 非法、`draco=true`、`scale`/`upAxis`/`targetFormat` 非法或上传校验失败（见 [5.10](#510-build_imagery_tiles)、[5.11](#511-convert_model_3d)）。v1.5/v1.6 新增算子的常见错误分别见 [5.12](#512-reproject)–[5.16](#516-ingest_gravity_field) 与 [17.12](#1712-新算子常见失败)：`reproject`（`targetSrid`/类别/源表/源影像/COG 布局）、`simplify`（tolerance/preserveTopology/源表/Repository 不支持）、`contour`（elevationField/interval/非 terrain/空等高线/GPKG）、`ingest_three_model`（格式/入口/解析/材质/动画/统计）、`ingest_gravity_field`（格式/网格/值域/NetCDF4 缺失/球谐静态/GDAL 失败）。v1.8/v1.9 新增算子：`ingest_imagery_tiles` 常见错误为类别非 `imagery`、非直接任务、`raw_key` 非 `.zip`、ZIP 空/超限、无瓦片/多瓦片根目录/多格式/`.jpeg`、元数据 XML/JSON 非法、TMS/bbox 或上传校验失败；`ingest_terrain_tiles` 为类别非 `terrain`、`raw_key` 非 `.zip`、缺/多个 `layer.json`、瓦片与 `layer.json` 不同级、bounds/format/encoding 非法、格式混用、ZIP 超限或上传校验失败；`build_geology_model` 为类别非 `geology`、`raw_key` 非 `.zip/.csv/.xlsx`、`srid` 缺失/不支持、表结构/质检/非共线钻孔/插值失败或上传校验失败。详见 [5.17](#517-ingest_imagery_tiles)、[5.18](#518-ingest_terrain_tiles)、[5.21](#521-build_geology_modelv19) 与 [17.12](#1712-新算子常见失败)。

### 5.2 `probe`

- **数据集要求**：`raw_key` 可读；按 `resolve_asset_kind()` 分派到矢量、影像栅格、地形或 3D 模型分支；未知类别按文件扩展名兜底为矢量/栅格。
- **作用**：探测 SRID、WGS84 `bbox`、波段/字段/高程/包围体等元数据，并在适用时给出 `center_lng/lat/alt`。**不导入空间表、不生成 COG/地形瓦片/3D Tiles，也不上传任何产物。** 成功时仍返回 `status="ready"`。
- **命令**：

| 输入 | 命令 |
| --- | --- |
| 影像栅格（`imagery`） | `gdalinfo -json <本地文件>` |
| 矢量 | `ogrinfo -json -so -al <本地文件>` |
| 非 4326 矢量（补充 bbox） | `ogr2ogr -f GeoJSON -t_srs EPSG:4326 <scratch>/probe/wgs84.geojson <本地文件> [首个图层名]`，再 `ogrinfo -json -so -al <scratch>/probe/wgs84.geojson` |
| 地形（`terrain`） | `gdalinfo -json -stats <本地 DEM>`（读取第 1 波段 `minimum/maximum/mean`） |
| 3D 模型（`model_3d`） | 无 GDAL 命令：`download_model_source()` 下载/安全解包后，用纯 Python 校验并解析 `tileset.json` / `.glb` / `.gltf` 与包围体 |

- **行为细节**：
  - 栅格：SRID 依次取 `gdalinfo` 的 `stac.proj:epsg`、PROJJSON/WKT 中的 EPSG；bbox 优先取 `wgs84Extent`，仅当 SRID 为 4326 且缺 `wgs84Extent` 时退回 `cornerCoordinates`。
  - 矢量：取 `ogrinfo` 的**首个图层**（`layers[0]`）；SRID 从几何字段/图层的 `coordinateSystem` 中提取 EPSG；无 CRS 的源文件 `srid` 为 `null` 且不计算 bbox。
  - 矢量源为 EPSG:4326 时直接使用图层 `extent` 作为 WGS84 bbox；带 CRS 但不是 4326 时，先用 `ogr2ogr -t_srs EPSG:4326` 重投影**首个图层**到临时 GeoJSON，再用其 `extent` 作为 bbox（原 `srid` 仍写源 SRID）；若图层名以 `-` 开头则拒绝把图层名作为命令行参数（防止选项注入）。重投影后若源 `featureCount` 缺失，会用重投影结果补齐 `meta_json.featureCount`。
  - **`status` 会被置为 `ready`**：成功返回 `DatasetUpdate(status="ready", srid=..., bbox=..., meta_json=...)`。这是当前实现行为；`probe` 成功并不代表 COG/空间表已生成，控制面需自行编排后续任务。
- **产物**：仅更新 `gis_datasets` 的 `status`（`ready`）、`srid`（有值时）、`bbox`、`meta_json`（合并）、`center_lng/lat/alt`（有值时）以及 `updated_at`；任务表置 `succeeded`、`progress=100`。不写 PostGIS 空间表、不写 S3。`center_*` 仅在表存在对应列时写入（旧契约表缺列则跳过，见 [8.1](#81-两种-schema-对比)）。
- **`meta_json`（顶层合并到现有 JSONB 对象中）**：

栅格：

```json
{
  "kind": "raster",
  "driver": "GTiff",
  "width": 512,
  "height": 512,
  "bandCount": 1,
  "bands": [
    {
      "index": 1,
      "type": "Byte",
      "colorInterpretation": "Gray",
      "blockSize": [512, 512],
      "noDataValue": 0,
      "overviews": [[256, 256]]
    }
  ]
}
```

- `bands[]` 固定包含 `index`、`type`、`colorInterpretation`（可能为 `null`）、`blockSize`（`[宽, 高]` 或 `null`）；可选 `noDataValue`、`overviews`、`metadata`（按 domain 的字符串字典）。`driver`/`width`/`height` 可能为 `null`（取决于 GDAL 输出）。

矢量：

```json
{
  "kind": "vector",
  "driver": "GeoJSON",
  "layerName": "cities",
  "featureCount": 2,
  "geometryType": "Point",
  "fields": [
    { "name": "name", "type": "String", "nullable": true },
    { "name": "pop", "type": "Integer", "nullable": true, "subType": "Int32" }
  ],
  "layerCount": 1
}
```

- `fields[]` 包含 `name`、`type`（GDAL 字段类型字符串）、`nullable`（布尔），可选 `subType`；`featureCount`/`geometryType` 可能为 `null`；`layerCount` 为源图层总数（实际只探测首个图层）；非 4326 矢量重投影后补的 `featureCount` 会覆盖 `meta_json.featureCount`。

**地形（`category=terrain`）**：

- 通过 `prepare_source(data_type="raster")` 下载/解包 DEM（支持 `.dem`/`.asc`/`.hgt` 等），执行 `gdalinfo -json -stats`（进度 42 前、70 后）。
- 必须能从 `gdalinfo` 得到 CRS/EPSG（`srid` 非空）、WGS84 `bbox`、有效栅格尺寸与第 1 波段高程统计（`minimum`/`maximum`/`mean` 均为有限数值）；否则抛 `HandlerError`（无 CRS/无 WGS84 范围/无有效统计会给出明确原因）。多波段 DEM 只取第 1 波段做统计；不读取源 NoData 过滤，统计来自 GDAL `-stats` 的第 1 波段结果（若全部为 NoData 则统计缺失并失败）。
- 分辨率：`geoTransform` 的像元大小；地理坐标系按 `111320 m/度`、经度方向乘 `max(0.01, cos(中心纬度))`、纬度方向 `110540 m/度` 近似换算为米后取平均（`round(..., 6)`）；投影坐标系按线性单位米计（不解析单位，见 [16.1](#161-当前能力边界)）。`pixelSize` 为原始 `[xres, yres]`（`abs` 后）。`minElevation`/`maxElevation` 若逆序会被交换。
- `bbox` 为 `gdalinfo` 的 WGS84 范围；`center_lng`/`center_lat` 为 bbox 中点；`center_alt` 为 `meanElevation`。返回 `DatasetUpdate(status="ready", srid=summary.srid, bbox, center_lng, center_lat, center_alt, meta_json)`。
- **注意**：`probe` 地形分支要求 `srid` 可解析；而 `build_terrain` 只要求“有 CRS”（无法解析 EPSG 时仍可估算分辨率并继续），二者不同，见 [5.5](#55-build_terrain)。
- `meta_json` 在影像栅格结构（`driver/width/height/bandCount/bands[]`）基础上覆盖/新增：

```json
{
  "kind": "terrain",
  "bandCount": 1,
  "dataType": "Float32",
  "noData": -9999.0,
  "noDataValue": -9999.0,
  "minElevation": 12.5,
  "maxElevation": 845.0,
  "meanElevation": 312.75,
  "resolution": 30.0,
  "resolutionUnit": "meters",
  "pixelSize": [0.000269, 0.000269],
  "sourceSrid": 4326
}
```

  其中 `kind` 固定 `terrain`；`dataType` 为第 1 波段类型；`noData`/`noDataValue` 与 `bands[0].noDataValue` 一致（可为 `null`）；`sourceSrid` 为源 SRID；`pixelSize` 为源像元大小（度或投影单位）。中心点不在 `meta_json` 中，而是通过 `center_*` 列写回（表无该列时跳过）。

**3D 模型（`category=model_3d`）**：

- 使用 `download_model_source()`：下载 `raw_key` 到 `input/source{suffix or '.bin'}`；`.zip`（或扩展名未知但实际为 ZIP）经 `safe_extract_zip` 解压；单 `.glb`/`.gltf` 直接校验。下载进度 8/15，ZIP 另有 20/30；解析完成后上报 45，结束前 95。
- **ZIP 包**：用 `collect_package_files()` 统计整个解包目录的文件数、后缀格式与总字节；若存在 `tileset.json`，用 `locate_root_tileset()` 取**最浅层唯一的** `tileset.json`（多个最浅候选 → 失败），校验结构并解析 `root.boundingVolume`；没有 `tileset.json` 时 **不失败**，`hasTileset=false` 并记录 warning。`tilesetPath` 为相对解包根目录的路径。
- **单 `.glb`/`.gltf`**：校验 GLB 魔数 `glTF` 与版本 2；`.gltf` 要求 `asset.version` 以 `2` 开头，并拒绝 `buffers`/`images` 中的外部协议/绝对路径/反斜杠/`..`（`data:` 内嵌允许；相对路径允许但无外部文件随包上传，见 [16.1](#161-当前能力边界)）。单模型固定记 `hasTileset=false`、`modelFileCount=1`，并记录 warning。
- **定位/bbox**：优先用 `root.boundingVolume`（`region`、`sphere`、`box` + 可选 `root.transform`，详见 [5.6](#56-package_3dtiles)）。包围体无法解析或不完整时回退到 `params_json` 的定位参数（`lng`/`lon`/`centerLng`/`center_lng`、`lat`/`centerLat`/`center_lat`、`alt`/`height`/`centerAlt`/`center_alt` 或 `bbox`，规则与 `package_3dtiles` 相同）；`probe` **不会**在都缺失时默认到 `(0,0,0)`，而是让 `bbox`/`center_*` 留空并写 `warnings`、`hasLocation=false`。`srid` 不设置。
- `meta_json` 字段：`kind="model_3d"`、`hasTileset`、`modelFileCount`、`fileFormats`（排序后的后缀名，不含点）、`totalBytes`（ZIP 为整个解包目录；单模型为文件大小）、可选 `tilesetPath`、`assetVersion`、`tileCount`、`geometricError`、`boundingMethod`、`warnings`、`hasLocation`。ZIP 包中的 `modelFileCount` 只统计 `.glb/.gltf/.b3dm/.i3dm/.pnts/.cmpt`，`totalBytes`/`fileFormats` 统计全部普通文件。

```json
{
  "kind": "model_3d",
  "hasTileset": true,
  "modelFileCount": 2,
  "fileFormats": ["b3dm", "json"],
  "totalBytes": 12345,
  "tilesetPath": "wrapper/tileset.json",
  "assetVersion": "1.1",
  "tileCount": 2,
  "geometricError": 128.0,
  "boundingMethod": "region",
  "warnings": [],
  "hasLocation": true
}
```

- 返回 `DatasetUpdate(status="ready", bbox=..., center_lng=..., center_lat=..., center_alt=..., meta_json=meta)`；不修改 `srid`/`table_name`/`artifact_key`。

### 5.3 `ingest_vector`

- **数据集要求**：`data_type` 不是 `raster`（显式 `raster` 会立即报错，不下载文件）；`raw_key` 指向 `.shp`/`.gpkg`/`.geojson` 或包含它们的 ZIP。
- **行为**：只处理**首个图层**；若源有多个图层，记录 `ingest.multiple_layers_first_only` 告警并忽略其余图层；首个图层名以 `-` 开头时直接失败。**目标表会被覆盖**（`-overwrite`），不会追加或合并。
- **命令**：

```text
# 1) 读取首个图层元数据
ogrinfo -json -so -al <本地文件>

# 2) 统一重投影到 EPSG:4326 并导入 PostGIS（密码只经 PGPASSWORD 环境变量传递）
ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nln gis_data.layer_{dataset_id} \
  -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -overwrite \
  "PG:host=... port=... dbname=... user=... sslmode=... connect_timeout=..." \
  <本地文件> <首个图层名>
```

- 连接串由 `build_ogr_postgres_conninfo()` 生成（libpq 引号转义），**不含密码**；`PGPASSWORD` 通过 `extra_env` 仅传给 `ogr2ogr` 子进程。目标表名由 `spatial_table_name(dataset_id)` 生成，必须是 `gis_data.layer_{正整数}`。
- 导入后通过 Repository 从 PostGIS 读取该表：`count(*)`、`ST_Extent(geom)`、`information_schema.columns` 字段列表（`ORDER BY ordinal_position`）；字段 `type` 取 `data_type`（缺失时取 `udt_name`），`nullable` 取 `is_nullable == 'YES'`。
- **产物**：PostGIS 表 `gis_data.layer_{dataset_id}`（几何列 `geom`，GIST 索引）；`gis_datasets.table_name`、`srid=4326`、`bbox`（来自 PostGIS 的 WGS84 范围，可能为 `null`，如空表或全空几何）、`meta_json`（合并）、`status=ready`。不生成 COG。
- **`meta_json`**：

```json
{
  "kind": "vector",
  "driver": "GeoJSON",
  "layerName": "cities",
  "featureCount": 2,
  "geometryType": "Point",
  "fields": [
    { "name": "name", "type": "character varying", "nullable": true },
    { "name": "pop", "type": "integer", "nullable": true }
  ]
}
```

- `featureCount` 来自 PostGIS 实际入库行数；`fields` 来自 PostGIS 列并**排除系统列 `ogc_fid`、`geom`**；`geometryType` 与 `driver` 来自源 `ogrinfo` 摘要（`geometryType` 可能为 `null`）；`layerName` 为首个图层名。与 `probe` 不同，这里不写 `layerCount`。
- **失败场景**：`gis_data` schema 不存在或无建表/写权限、`PGPASSWORD` 错误、源无有效几何、字段类型不受支持等都会使任务失败并按重试策略处理。

### 5.4 `build_cog`

- **数据集要求**：`explicit_data_type(dataset.data_type)` 不是 `vector`（显式 `vector` 会在下载前报错）；`raw_key` 指向受支持栅格或包含栅格的 ZIP。**对 `category=terrain` 的旧行为仍然允许**：其 `data_type` 归一化为 `raster`，因此 `build_cog` 会按普通栅格生成 `cog/{dataset_id}.tif` 并把成品列写为 `cog/{dataset_id}.tif`；它**不会生成地形瓦片**，也不读取 `params_json`。若该数据集此前已有 `artifact_key=terrain/{id}`，执行 `build_cog` 会把成品列改写为 COG Key（旧契约库则写入唯一的 `cog_key` 列）；需要地形瓦片请使用 `build_terrain`。`model_3d` 不会被显式拒绝，但会按栅格流程尝试并通常失败。
- **流程**：
  1. 下载/解压并定位栅格源文件（GeoTIFF 优先）。
  2. `gdalinfo -json` 读取源元数据。
  3. 按下方条件决定是否 `gdalwarp`。
  4. `gdal_translate -of COG` 生成 COG 到 `{job_dir}/output/cog/{dataset_id}.tif`。
  5. 对最终 COG 再执行 `gdalinfo -json`，校验 `metadata.IMAGE_STRUCTURE.LAYOUT == "COG"`；读取最终 SRID/bbox/波段等元数据。
  6. 上传到 `S3_COG_BUCKET`（默认 `gis-cog`）的 `cog/{dataset_id}.tif`（`Content-Type: image/tiff`），校验返回 Key；成功回写 `cog_key`（统一目录下写 `artifact_key`）、`srid`、`bbox`、`meta_json`、`status=ready`。
- **`gdalwarp` 条件**（`_warp_reason`）：
  - 源**没有 CRS**（`coordinateSystem` 没有 wkt/projjson）：**不 warp，保持原样**生成 COG；`srid` 通常为 `null`，`meta.reprojected=false`；bbox 仍尝试从最终 COG 的 `wgs84Extent` 获取，可能为 `null`。
  - 源**有 CRS 且 SRID != 4326**（包括带 CRS 但无法解析出 EPSG 的情况，`srid=None` 也不等于 4326）：warp 到 `EPSG:4326`。
  - 源为 EPSG:4326，但 `geoTransform` 的旋转/切变项 `geoTransform[2]` 或 `geoTransform[4]` 绝对值 **> 1e-12**：warp 以校正为正北朝上。
  - 其余情况（EPSG:4326 且无旋转/切变）：不 warp。

```text
gdalwarp -overwrite -t_srs EPSG:4326 -r near -of GTiff \
  -co TILED=YES -co COMPRESS=DEFLATE <source> <scratch>/warped.tif

gdal_translate -of COG \
  -co COMPRESS=DEFLATE -co OVERVIEW_RESAMPLING=AVERAGE \
  -co BIGTIFF=IF_SAFER -co OVERVIEWS=AUTO \
  <current> <output>/cog/{dataset_id}.tif
```

- **COG 固定参数**：`COMPRESS=DEFLATE`、`OVERVIEW_RESAMPLING=AVERAGE`、`BIGTIFF=IF_SAFER`、`OVERVIEWS=AUTO`（内建金字塔，GDAL 自动选择层数）；`gdalwarp` 使用 `-r near`、`-of GTiff`、`TILED=YES`、`COMPRESS=DEFLATE`。
- **上传 Key**：固定为 `cog/{dataset_id}.tif`，只写入 `S3_COG_BUCKET`；`_apply_dataset_update` 会校验 Key 与 `dataset_id` 精确匹配，不匹配即抛错。
- **`meta_json`**：最终 COG 的 `gdalinfo` 归一化结果（同 `probe` 的栅格结构：`kind`、`driver`、`width`、`height`、`bandCount`、`bands[]`），额外包含：

```json
{ "kind": "raster", "driver": "GTiff", "width": 512, "height": 512, "bandCount": 1, "bands": [], "reprojected": true }
```

  `reprojected` 表示本次是否执行了 `gdalwarp`（`true`/`false`），不是源是否有 CRS。`bbox` 来自最终 COG 的 `wgs84Extent`（或 4326 时的 `cornerCoordinates` 兜底）；`srid` 来自最终 COG。
- **产物**：`gis-cog` 的 `cog/{dataset_id}.tif`；`gis_datasets.cog_key`（统一目录为 `artifact_key`）、`srid`、`bbox`、`meta_json`（合并）、`status=ready`；不写 PostGIS 空间表。**不会删除**失败尝试中可能已上传的旧 COG 或覆盖前的旧表（重试成功会再次覆盖同一 Key/表）。
- **注意**：`gdal_translate` 后必须通过 COG 布局校验；旧版/特殊驱动未写 `LAYOUT` 时会以“未通过 COG 布局校验”失败，避免上传非 COG 文件。

### 5.5 `build_terrain`

- **数据集要求**：`resolve_asset_kind(dataset) == "terrain"`；其他类别在下载前报错。`params_json` 在下载前解析，非法 `format`/缩放参数不会产生任何对象存储访问。
- **参数契约**（来自 `gis_jobs.params_json`，同时兼容 camelCase 与 snake_case）：

| 参数 | 默认 | 规则 |
| --- | --- | --- |
| `format` | `terrain_rgb` | 仅支持 `terrain_rgb`（`terrain-rgb`/`terrainrgb`/大小写均归一化接受）；`quantized_mesh` 明确报错“当前镜像未集成 Quantized-Mesh 生成工具，format=quantized_mesh 暂不可用”；其他值报错。 |
| `minZoom` / `min_zoom` | `0` | 必须为 0–22 的整数（拒绝 bool/浮点/字符串）；`minZoom` 优先于 `min_zoom`。 |
| `maxZoom` / `max_zoom` | `10` | 同上；必须 `minZoom <= maxZoom`；实际 `maxZoom` 会被 `MAX_TERRAIN_ZOOM`（默认 12）钳制。 |

- **缩放规划**（`plan_zoom_levels`）：
  - 请求的 `maxZoom` 超过 `MAX_TERRAIN_ZOOM` 时钳制到该上限并记录 warning；若钳制后 `maxZoom < minZoom` 直接失败（提示降低 `minZoom` 或调整 `MAX_TERRAIN_ZOOM`）。
  - 计算 `[minZoom, 实际maxZoom]` 每层与 DEM WGS84 bbox 相交的 XYZ 瓦片数之和；超过 `MAX_TERRAIN_TILES`（默认 1024）时从最高层逐级降低 `maxZoom`，直到满足或仅剩 `minZoom`；若 `minZoom` 单层仍超限则失败。降级结果、请求值、实际值都写入 `meta_json` 的 `requestedMaxZoom`/`maxZoom` 与 `warnings`。
  - 内部**工作层级** `rasterZoom` 可能高于 `plan.max_zoom`（最多 22）：若 bbox 短边在 `maxZoom` 网格下不足 32 像素，则提高到至少 32 像素，避免小 DEM 在低 `maxZoom` 下被重采样成全 NoData。对外仍只生成 `[minZoom, 实际maxZoom]` 的瓦片。
- **输入与校验**：调用 `prepare_source(data_type="raster")`（支持 GeoTIFF 与 `.dem/.asc/.hgt` 等，支持 ZIP 内 DEM），再执行 `gdalinfo -json`。`inspect_source()` 要求：有 CRS、有 WGS84 `bbox`、有正尺寸 `size`、有 6 元 `geoTransform` 且像元尺寸非 0、至少一个波段；否则失败。多波段只使用第 1 波段并记录 warning；源 NoData 尽量解析（`-srcnodata`），不可解析/非有限则按无 NoData 处理并记录 warning；`srid` 解析不出时仍继续（按投影单位米估算源分辨率，warning）。
- **算法/命令**：

```text
# 1) 将源 DEM 重投影/重采样到与工作层级 XYZ 瓦片网格严格对齐的 EPSG:3857 Float32 栅格
gdalwarp -overwrite -t_srs EPSG:3857 -r bilinear -of GTiff -ot Float32 -b 1 \
  -dstnodata -32768 [-srcnodata <源NoData>] \
  -te <grid_minx> <grid_miny> <grid_maxx> <grid_maxy> -ts <grid_width> <grid_height> \
  -co COMPRESS=DEFLATE <source> <scratch>/warped_3857.tif

# 2) 导出 Float32 原始栅格，再用 Python array('f') 读取（ENVI 头校验宽高）
gdal_translate -of ENVI -ot Float32 -b 1 <scratch>/warped_3857.tif <scratch>/dem.bin
```

  - `grid_width = 网格列数 × 256`，`grid_height = 网格行数 × 256`；`grid_extent` 为工作层级瓦片网格的 Web Mercator 范围。
  - 统计只针对**重采样后的工作栅格**：排除 `-32768`、NaN、Inf；得到 `minElevation`/`maxElevation`/`meanElevation`（`round(..., 4)`）与有效像元包围盒；无任何有效像元则失败。`center_lng`/`center_lat` 为源 WGS84 bbox 中点，`center_alt = meanElevation`；`bbox` 为源 DEM 的 WGS84 bbox（不是瓦片网格范围）。
  - 源分辨率 `resolution` 由源 `geoTransform` 估算（地理坐标按 `111320 m/度`、经度乘 `cos(中心纬度)`；投影坐标按米；平均后 `round(..., 4)`）；`tileResolution = maxzoom_ground_resolution(实际maxZoom) × cos(center_lat)`（`round(..., 4)`，赤道 Web Mercator 米/像素按纬度换算）。
  - **纯 Python 切片**（`terrain_tiles.py`）：XYZ 方案（`y` 向南递增）、Web Mercator、每张 `256×256` RGB PNG；瓦片范围为与 bbox 相交的 XYZ 瓦片闭区间（纬度钳制到 ±85.0511288°）。`maxZoom` 层与工作栅格像素一一对应；更低层按最近邻从工作栅格采样，并优先在有效像元包围盒内取覆盖范围中点/角点，减少空洞导致的丢像素。每条瓦片/每次 `ctx.check_cancelled()`；文件写入 `output/terrain/{z}/{x}/{y}.png`。
  - **Terrain-RGB 编码**：`encoded = round((elevation - (-10000)) * 10)`，钳制到 `[0, 16777215]`，`R = (encoded >> 16) & 0xFF`、`G = (encoded >> 8) & 0xFF`、`B = encoded & 0xFF`；解码公式（写入 `layer.json` 与 `meta_json`）为 `elevation = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)`，范围约 `-10000 m` 至 `1667721.5 m`。NoData、NaN/Inf、越界像元输出 `RGB(0,0,0)`（解码为 `-10000 m`，与 `noDataRgb` 一致）；低于 -10000 m 或高于上限的有效值被钳制而不是报错。
  - 生成 `output/terrain/layer.json` 后，用 `upload_directory()` 上传到 `S3_TERRAIN_BUCKET`（默认 `gis-terrain`）的 `terrain/{dataset_id}` 前缀，文件为 `terrain/{id}/layer.json` 与 `terrain/{id}/{z}/{x}/{y}.png`；上传后校验 bucket/prefix、文件数 `= tileCount + 1` 且包含 `layer.json`，否则失败。图片/JSON 的 `Content-Type` 由目录上传自动推断。
- **`layer.json` 字段**：`tilejson="3.0.0"`、`name`（`dataset.name` 去空白，否则 `terrain-{id}`）、`description`、`version="1.0.0"`、`scheme="xyz"`、`format="terrain-rgb"`、`encoding="mapbox-terrain-rgb"`、`encodingOptions`（`base=-10000`、`interval=0.1`、`unit="meters"`、`formula`、`noDataRgb=[0,0,0]`、`noDataElevation=-10000`、`encodedValueRange=[0,16777215]`、`elevationRange=[-10000,1667721.5]`）、`projection="EPSG:3857"`、`crs="EPSG:3857"`、`tiles=["{z}/{x}/{y}.png"]`、`minzoom`、`maxzoom`（**实际**值）、`bounds=[minLng,minLat,maxLng,maxLat]`、`center=[center_lng,center_lat,center_alt]`、`tileSize=256`、`noDataRgb=[0,0,0]`、`elevationRange={min,max,mean,unit:"meters"}`。
- **产物与回写**：`gis-terrain` 的 `terrain/{id}/...`；`DatasetUpdate(status="ready", artifact_key="terrain/{dataset_id}", srid=4326, bbox=<DEM WGS84 bbox>, center_lng/lat=<bbox 中心>, center_alt=<meanElevation>, meta_json=meta)`。`meta_json` 字段：`kind="terrain"`、`minElevation`、`maxElevation`、`meanElevation`、`elevationUnit="meters"`、`resolution`、`resolutionUnit="meters"`、`tileResolution`、`tileResolutionUnit="meters"`、`tileSize=256`、`rasterZoom`、`rasterWidth`、`rasterHeight`、`sourceSrid`、`sourceWidth`、`sourceHeight`、`dataType`、`noData`（源 NoData 或 `null`）、`bandCount`、`selectedBand=1`、`terrainFormat="terrain_rgb"`、`minZoom`、`maxZoom`、`requestedMinZoom`、`requestedMaxZoom`、`tileCount`、`tilesPerZoom`（`{"z": 数量}`）、`tileScheme="xyz"`、`tileUrlTemplate="{z}/{x}/{y}.png"`、`elevationEncoding`（与上面的编码说明同构）、`layerJsonKey`（`terrain/{id}/layer.json`）、`artifactPrefix`（`terrain/{id}`）、`warnings`；源 NoData 为 NaN 时另写 `noDataIsNaN=true` 且 `noData=null`。
- **注意/限制**：`terrain_rgb` 是当前唯一可用格式；`quantized_mesh` 只会返回明确错误。PNG 编码/切瓦片为纯 Python，吞吐受 CPU 限制；先用 `MAX_TERRAIN_ZOOM`/`MAX_TERRAIN_TILES` 控制规模。上传失败/中断不回滚已上传对象（重试会覆盖同前缀）。成功回写不修改 `category` 与 `table_name`；旧契约库通常没有 `center_*` 列，中心点只体现在 `layer.json`，不会自动写入 `meta_json`（见 [8.1](#81-两种-schema-对比)）。
- **进度**：公共准备 8/15/35（ZIP 另 20/30）→ 36 → 38 → 40 → 50 → 56 → 60 → 瓦片 `60 + int(22 * written / total)` → 82 → 上传 `82 + int(14 * done / total)`（上限 96）→ 96 → 成功 100。

### 5.6 `package_3dtiles`

- **数据集要求**：`resolve_asset_kind(dataset) == "model_3d"`；其他类别在下载前报错。
- **参数契约**（`params_json`；非法参数在下载前失败）：

  - 定位参数（任一组合，全部可选）：`lng`/`lon`/`centerLng`/`center_lng`、`lat`/`centerLat`/`center_lat`、`alt`/`height`/`centerAlt`/`center_alt`（两套命名按首个非 `None` 读取；`lng`/`lat` 必须成对，经度 [-180,180]、纬度 [-90,90]，必须为有限数值）；`bbox=[minLng,minLat,maxLng,maxLat]`（有限、经度 [-180,180]、纬度 [-90,90]、min<max）。
  - `geometricError`/`geometric_error`（单模型封装用；默认 0，必须有限且 ≥0；ZIP 包忽略该参数，使用 `tileset.json` 中的值）。
  - 未知参数被忽略；`params_json` 不是对象或任一已提供参数非法时抛 `HandlerError`。
- **输入**（`download_model_source()`）：`raw_key` 以 `.zip` 结尾，或后缀不是 `.glb/.gltf/.zip` 但实际为 ZIP → `safe_extract_zip()` 安全解压；否则仅接受单 `.glb` / `.gltf`；其它后缀报错。下载进度 8/15，ZIP 解压 20/30。
- **ZIP 3D Tiles 包**：
  1. 在解包目录中定位**最浅层唯一的** `tileset.json`：同一最浅层存在多个则报歧义；无则失败。只上传该 `tileset.json` 所在目录（含其子目录）内的全部普通文件；外层 wrapper 中位于该目录之外的文件不会上传（但仍在解包安全限额内）。
  2. `validate_tileset_document()` 校验：顶层与 `root` 必须是对象；可选 `asset` 必须是对象（`asset.version` 取字符串）；遍历 `children`，节点数 ≤ 100000、深度 ≤ 64；`content` 必须是对象；所有 `content.uri`/旧字段 `content.url` 必须是**包内相对路径**；`geometricError`（顶层或 root）必须是有限非负数，缺省 0。
  3. `content.uri` 拒绝：非字符串/空/首尾空白/控制字符/长度 >2048；反斜杠；以 `/` 或 `//` 开头的绝对路径；任何 URL Scheme（`http:`、`https:`、`s3:`、`data:`、`javascript:` 等）；`?` 查询串、`#` 片段；`..`（含 `%2e%2e` 等百分号解码后变体）；空段/`.` 段。`content.uri` 指向的文件**不会逐一检查是否存在**（只看 URI 安全性）；`tileset.json` 本身 ≤ 32 MiB、UTF-8（容忍 BOM）。
  4. **包围体解析**（`root.boundingVolume` + 可选列主序 16 元素 `root.transform`）：

| 包围体 | 换算方式 | 结果/近似 |
| --- | --- | --- |
| `region`（6 个数：west,south,east,north 弧度 + minH,maxH 米） | 直接转度；按 3D Tiles 规范 region 本身在 WGS84，**忽略 `root.transform`**；校验经纬度/顺序/高度 | `bbox=(west,south,east,north)`，中心为经/纬中点，`center_alt=(minH+maxH)/2`；`boundingMethod="region"`。 |
| `sphere`（4 个数：ECEF 中心 x,y,z + 半径 米） | 中心点应用 `root.transform`；半径乘矩阵线性部分最大列范数近似缩放；ECEF→WGS84 大地坐标（迭代法）；按等效球把半径换算为经纬度增量 | `bbox` 由中心±经纬度增量近似（极区/超半球有钳制），中心为球心大地坐标；`boundingMethod="sphere"`；带“按等效球近似换算”warning。 |
| `box`（12 个数：中心 + 3 个半轴向量） | 中心与半轴应用 `root.transform`；8 个角点 ECEF→WGS84，取经纬度 min/max | `bbox` 为 8 角点近似包络，中心为变换后中心的 WGS84 坐标；`boundingMethod="box"`；带近似 warning。 |

  - 解析失败只产生 `warnings`（如缺 `boundingVolume`、region 越界、transform 非法、中心在地心等），不会仅因此失败：此时回退到 `params_json` 定位（`bbox` 优先；否则 `lng`/`lat`，无 `bbox` 时按 ±0.01° 生成近似 bbox；`alt` 缺省为 `null`）；若 `params_json` 也无定位，则单个 ZIP 包成功但 `bbox`/`center_*` 可为空（有 warning）。`boundingMethod` 取 `region`/`sphere`/`box`/`params_bbox`/`params_lnglat`。
- **单 `.glb`/`.gltf` 封装**：
  - 校验：GLB 魔数 `glTF`、版本 2；`.gltf` 为 JSON 对象、`asset.version` 以 `2` 开头；`buffers`/`images` 的 `uri` 允许 `data:`，拒绝外部协议/绝对路径/反斜杠/`..`/控制字符。**只上传 `.gltf` 本身，不携带外部 `.bin` 或贴图**：相对 `uri` 虽通过校验但运行时可能缺资源；请使用 `.glb`、自包含 `.gltf`（`data:`）或 ZIP 包。
  - 定位：`bbox` 优先（`lng`/`lat` 未给则取 bbox 中点）；否则 `lng`/`lat`（bbox 按 ±0.01° 裁剪到合法范围）；都没有时**默认 `(0,0,0)`、bbox `(-0.01,-0.01,0.01,0.01)`**（`boundingMethod="default_origin"`，仅记录 info 日志，不写 warning）。`alt` 缺省为 0。
  - 复制模型为 `model.glb` 或 `model.gltf`，生成 `tileset.json`：`asset.version="1.1"`；顶层 `geometricError` 取参数；`root.transform` 为 ENU→ECEF 定位矩阵（列主序 4×4）；`root.boundingVolume.region=[west,south,east,north（弧度）, alt-100, alt+100]`；`root.geometricError=0.0`、`refine="ADD"`、`content.uri="model.glb"|"model.gltf"`。
- **上传**：`upload_directory(S3_MODELS_BUCKET, "models/{dataset_id}", upload_root)`；ZIP 的 `upload_root` 为根 `tileset.json` 所在目录，单模型为 `output/models/`（含 `tileset.json` 与 `model.*`）。保留相对路径；目录内所有普通文件都上传（不限于 `.glb`）。上传前校验符号链接/路径穿越；`Content-Type` 按扩展名推断（`.glb`=`model/gltf-binary`、`.gltf`=`model/gltf+json`、`.b3dm/.i3dm/.pnts/.cmpt/.bin`=`application/octet-stream`、`.json`=`application/json`、`.png`/`.webp`/`.jpg`/`.ktx2` 等）。进度 50 起按已完成/总文件数映射到 50–94，完成后 96。
- **`meta_json`**：`kind="model_3d"`、**`modelFormat:"3dtiles"`（V7 新增，供前端区分 3D Tiles 与单体模型）**、`packagingMode`（`zip` / `single_glb` / `single_gltf`）、`tileCount`（ZIP 为 tileset 节点数；单模型 1）、`modelFileCount`、`fileFormats`（包内所有文件后缀名排序、不含点；单模型为 `["glb"]`/`["gltf"]`）、`totalBytes`（ZIP 为根目录下全部文件之和；单模型为模型 + 生成的 tileset 字节数）、`fileCount`（实际上传文件数）、`geometricError`、`assetVersion`、`tilesetKey="models/{id}/tileset.json"`；可选 `boundingMethod`、`warnings`。全部数值与字段由代码构造，外部 `tileset.json` 内容不会被整体复制进 `meta_json`。
- **产物与回写**：`gis-models` 桶的 `models/{id}/tileset.json` 及同目录资源；`DatasetUpdate(status="ready", artifact_key="models/{dataset_id}/tileset.json", bbox=..., center_lng=..., center_lat=..., center_alt=..., meta_json=meta)`。ZIP 包围体不可解析且无参数定位时 `bbox`/`center_*` 可为 `None`；`srid` 不设置。旧契约库的 `center_*` 会被跳过（见 [8.1](#81-两种-schema-对比)）。
- **进度**：下载 8/15（ZIP 另 20/30）→ 42（校验/解析/封装完成）→ 50（上传前）→ 上传中 `50 + int(44 * done / total)`（上限 94）→ 96（上传完成）→ 成功 100。

### 5.7 `clip`

- **支持范围**：按 `resolve_asset_kind()` 分派——`vector` 做矢量裁剪（写 PostGIS 表）；`imagery` 与 `terrain` 做栅格裁剪（输出 COG 到 `gis-cog`）；`model_3d` 明确拒绝；其他类别拒绝。`params_json` 必须是对象。
- **掩膜参数**（`bbox` 与 `geojson` **二选一**，同时提供或都不提供报错；在下载/访问 DB 前校验）：
  - `bbox=[minLng,minLat,maxLng,maxLat]`：4 个有限数值，经度 [-180,180]、纬度 [-90,90]，必须 `minLng < maxLng` 且 `minLat < maxLat`；输出掩膜摘要 `{"mode":"bbox","bbox":[...]}`。
  - `geojson`：内联 GeoJSON **对象**或 JSON 字符串（不允许 URL/外部引用），上限：1 MiB UTF-8、嵌套深度 24、坐标点 200000、Feature 1000；仅允许 `Polygon`/`MultiPolygon`，或仅包含它们的 `Feature`/`FeatureCollection`；环至少 4 点、首尾闭合、面积非零；坐标 2–4 个有限数，经纬度合法；属性对象允许但会被丢弃（规范化为 `properties:{}`）。任何字符串值以 `scheme://`、`//`、`/vsi*/`、`vsi*/`、`data:` 开头即拒绝；键名 `$ref`、`href`、`url`、`uri`、`src`、`external`（大小写不敏感，递归）即拒绝（顶层 `crs` 仅作遗留元数据忽略并丢弃）。规范化结果写到 `scratch/clip.geojson`（FeatureCollection，WGS84），并计算掩膜 bbox。
  - 输出 `meta_json.clip`：bbox 模式为 `{"mode":"bbox","bbox":[...]}`；geojson 模式为 `{"mode":"geojson","geometryTypes":[...],"featureCount":N,"bbox":[...]}`（bbox 可选）。
- **矢量裁剪**：
  - 可选 `sourceDatasetId` / `source_dataset_id`：正整数（拒绝 bool/字符串等；两者同时给必须一致），缺省为当前 `dataset_id`。源表固定 `gis_data.layer_{source_id}`，目标表为 `gis_data.layer_{dataset_id}`（均由 `spatial_table_name()` 生成并校验，不允许用户传入表名）。
  - 源表存在时：`ogr2ogr -f GeoJSON -t_srs EPSG:4326 <scratch>/source.geojson <PG conninfo> -sql "SELECT * FROM gis_data.layer_{source_id}"`（表名来自白名单整数 ID；`PGPASSWORD` 注入；`-sql` 仅含校验后的表名）。`clipSource="postgis"`。源表不存在且 `sourceDatasetId != 当前 ID` 时直接失败（不回退 raw）；源表不存在且就是当前数据集时，从 `gis-raw` 下载原始矢量（`prepare_source(data_type="vector")`）、`ogrinfo` 取首个图层、`ogr2ogr -f GeoJSON -t_srs EPSG:4326` 规范化为 `source.geojson`，`clipSource="raw"`。多图层只取首个并告警；图层名以 `-` 开头拒绝。
  - 导入：`ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nlt GEOMETRY -nln gis_data.layer_{dataset_id} -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -overwrite -clipsrc <bbox 4 数值 | clip.geojson> <PG conninfo> <scratch>/source.geojson`。`-nlt GEOMETRY` 允许裁剪后 Polygon/MultiPolygon 等具体子类型变化；`-overwrite` 覆盖目标表。源表与目标表可以是同一张表（默认当前数据集已有表时）：先导出到 GeoJSON 再覆盖写回；若 `sourceDatasetId` 指向其他数据集，只写目标表，源表不修改。
  - 读取目标表元数据：`meta_json` 为 `kind="vector"`、`featureCount`、`fields`（排除 `ogc_fid`/`geom`）、`clip`、`clipSource`（`postgis`/`raw`），仅当从 raw 解析时可能有源 `geometryType`。回写 `status=ready`、`table_name=gis_data.layer_{dataset_id}`、`srid=4326`、`bbox`（目标表 `ST_Extent`，可能 `null`）、`meta_json`；**不修改成品 Key**，不生成 COG。
- **栅格裁剪（`imagery` / `terrain`）**：
  - 源选择参数 `source` / `source_mode`：仅 `"raw"` 或 `"cog"`；两者同时给必须一致；默认 `auto`。`auto` 时若 `dataset.artifact_key == "cog/{dataset_id}.tif"`，先尝试从 `gis-cog` 下载该 COG，失败再回退 `gis-raw`；否则只用 `gis-raw`。显式 `raw`/`cog` 命中失败时不回退。`cog` 读取 Key 固定为 `cog/{dataset_id}.tif`（`download_cog` 强制 `cog/` 前缀）。
  - 裁剪：`gdalwarp -overwrite -t_srs EPSG:4326`；bbox 模式加 `-te minLng minLat maxLng maxLat`；geojson 模式加 `-cutline <scratch>/clip.geojson -crop_to_cutline -dstalpha`；再 `-of GTiff -co TILED=YES -co COMPRESS=DEFLATE <source> <scratch>/clipped.tif`。随后 `gdal_translate -of COG`（固定参数 `COMPRESS=DEFLATE`、`OVERVIEW_RESAMPLING=AVERAGE`、`BIGTIFF=IF_SAFER`、`OVERVIEWS=AUTO`）生成 COG；最终 `gdalinfo` 必须通过 COG 布局校验、`srid == 4326` 且 bbox 非空，否则失败。上传 `gis-cog` 的 `cog/{dataset_id}.tif`（`Content-Type: image/tiff`）。
  - 回写：`DatasetUpdate(status="ready", artifact_key="cog/{dataset_id}.tif", srid=4326, bbox=<最终 COG WGS84 bbox>, meta_json=meta)`；`meta` 为最终 COG 的栅格摘要（`kind="raster"`、`driver`、`width`、`height`、`bandCount`、`bands[]`）加 `clip` 摘要与 `clippedFrom`（`"raw"`/`"cog"`）。
  - **重要**：对 `terrain` 数据集执行 `clip` 输出的是 **COG**，并把 `artifact_key`（旧布局为 `cog_key`）改写为 `cog/{dataset_id}.tif`；原先的 `terrain/{dataset_id}` 前缀不再被引用，也不会自动删除桶中旧瓦片。需要裁剪后的地形瓦片时，当前没有“裁剪 DEM → 重切 Terrain-RGB”的专门算子链，请自行编排/扩展。
  - 不修改 `table_name`；源 raw/COG 对象不被删除；目标 COG 若已存在会被覆盖。`gdalwarp` 需要源有可用 CRS/地理参考，最终 SRID 非 4326 会失败（见 [16.1](#161-当前能力边界)）。
- **进度**：参数解析后 5。矢量：源表存在 20 → 45（导出后）→ 58（导入前）→ 86（导入后）→ 94（读元数据后）；从 raw 时公共准备 8/15/35（ZIP 另 20/30）→ 38 → 42 → 50 → 58 → 86 → 94。栅格：从 COG 源 15 → 35；从 raw 时公共准备 8/15/35（ZIP 另 20/30）；源就绪后 45 → 65（warp 后）→ 72（translate 前）→ 80（COG 后）→ 88（最终 gdalinfo 后）→ 96（上传后）→ 成功 100。
- **安全要点**：GeoJSON 在白名单/限额校验后才写盘；`bbox`/`geojson` 不拼入 SQL；源/目标表名由整数 ID 生成并正则校验；`sourceDatasetId` 为正整数；`-clipsrc` 只接受已校验的本地 `clip.geojson` 或数值 bbox；所有矢量导入/导出用 `PGPASSWORD` 环境变量，不进入 argv；任何外部引用/URL/`/vsi` 都会在 gdal 启动前被拒。

### 5.8 `buffer`

- **数据集要求**：仅 `resolve_asset_kind(dataset) == "vector"`；其他类别在访问 Repository 前报错。`params_json` 必须是 JSON 对象，且在访问 Repository/启动 GDAL 前校验完毕。
- **参数契约**：

| 参数 | 规则 |
| --- | --- |
| `distanceMeters` | 正有限数值，单位米，上限 100000；拒绝 bool、字符串、NaN/Inf、≤0、>100000。 |
| `distance_meters` | 同 `distanceMeters`；两者可同时提供但必须相等，否则报错。 |
| `distance` | 与上面两种写法互斥；`distance` 同样为正有限数值（≤100000），按米处理。不能同时给 `distanceMeters`/`distance_meters` 与 `distance`。 |
| `unit`（可选） | 若提供（无论搭配哪种距离写法），仅接受米制 `meters`/`meter`/`m`/`米`（大小写不敏感）；非米制（如 `kilometers`/`km`/`feet`/`degrees`）报错。省略时按米处理。 |
| `segments` | 可选整数，默认 8，范围 1–64；拒绝 bool/浮点/字符串。 |

- **表准备**：
  - 目标表 `gis_data.layer_{dataset_id}`（固定白名单）。
  - 若目标表**已存在**：直接在其上执行缓冲（不重新读取 `raw_key`、不重新导入）。注意这是**原地**缓冲：再次执行 `buffer` 会在已有结果上继续缓冲（半径叠加），不会幂等恢复为原始几何。
  - 若目标表不存在：从 `gis-raw` 下载矢量（`prepare_source(data_type="vector")`，支持 `.shp/.gpkg/.geojson` 与 ZIP）、`ogrinfo` 取首个图层，再执行与 `ingest_vector` 相同参数的 `ogr2ogr` 导入（`-t_srs EPSG:4326`、`-nln gis_data.layer_{id}`、`-lco GEOMETRY_NAME=geom`、`-lco SPATIAL_INDEX=GIST`、`-overwrite`），并额外插入 `-nlt GEOMETRY`，让目标列是通用 `geometry`（点/线缓冲后会变成面）。多图层只取首个；`-` 开头的图层名被拒。
- **缓冲语义**：`PostgresRepository.buffer_vector_table()` 先执行 `ALTER TABLE gis_data.layer_{id} ALTER COLUMN geom TYPE geometry USING geom`（放宽 `ingest_vector` 可能产生的 `geometry(Point,4326)` 等 typmod；保留 GIST 索引），再执行参数化 SQL：

```sql
UPDATE gis_data.layer_{id}
   SET geom = ST_Buffer(geom::geography, %s::double precision, %s::integer)::geometry
 WHERE geom IS NOT NULL;
```

  - 使用 PostGIS `geography` 的测地缓冲（距离单位为米，考虑地球曲率），再转回 EPSG:4326 的 geometry；`segments` 传给 PostGIS 作为每四分之一圆弧的分段数。目标 SRID 为 4326。`geom IS NULL` 的行保持不变，但仍计入 `featureCount`。输入若含非点/线（如已有面）也按 PostGIS `ST_Buffer` 语义处理。
  - 全部参数作为 SQL 绑定参数传递；表名仅由白名单 `gis_data.layer_{id}` 经 `sql.Identifier` 构造，无用户输入拼接。
- **回写**：读取目标表元数据；`meta_json = {"kind":"vector","featureCount":<行数>,"fields":[...],"buffer":{"distanceMeters":<float>,"segments":<int>}}`（`fields` 排除 `ogc_fid`/`geom`；**不写** `layerName`/`geometryType`/`driver`）。`DatasetUpdate(status="ready", table_name="gis_data.layer_{id}", srid=4326, bbox=<目标表 ST_Extent，可能 null>, meta_json=meta)`；**不修改 `artifact_key`/成品 Key**。
- **失败场景**：非 vector 类别；参数非法；目标表不存在且 `raw_key` 缺失/不可读/解析失败；`ogr2ogr` 导入失败；目标表不存在或 PostGIS `ST_Buffer` 执行失败（如几何无效、权限不足）。`buffer_vector_table` 失败会抛出 `HandlerError`，由 Worker 按重试策略处理；注意缓冲在数据库事务提交后才算完成，后续元数据读取失败不会回滚已执行的 UPDATE（重试会再次缓冲）。
- **进度**：5（参数/类别校验后）→ 表已存在 30（不存在时公共准备 8/15/35，ZIP 另 20/30 → 38 → 42 → 50）→ 55（缓冲前）→ 85（缓冲后）→ 94（读元数据后）→ 成功 100。

### 5.9 `extrude_3dtiles`

- **定位（v1.3 增量）**：从源矢量面（`Polygon`/`MultiPolygon`）按属性高度挤出为白模 3D Tiles 1.0（`.b3dm` 内嵌 glTF 2.0 GLB），写入 `gis-models` 的 `models/{targetDatasetId}/tileset.json` 与 `tiles/{i}.b3dm`。**该算子是纯 Python + PostGIS 只读导出的组合，不启动 GDAL/外部子进程，不读取 `gis-raw`，也不访问 `public`**；不使用公共 `prepare_source()`。
- **任务/数据集模型**：
  - 控制面 `GisJobServiceImpl.submit` 对 `extrude_3dtiles` 做参数校验并**预创建派生 `model_3d` 目标数据集**（`source_dataset_id=源矢量数据集 ID`、`bbox=源 bbox`、`status=processing`）；把 `job.dataset_id` 设为该目标数据集 ID，并将 `sourceDatasetId`、`targetDatasetId` 注入 `params_json`。控制面还要求源数据集为 `vector` 且 `ready`，并在提交时校验 `heightField`/`baseHeightField` 字段名格式；Worker 会再次做完整参数校验与列存在性校验。
  - `ctx.dataset`/`ctx.job.dataset_id` 是**派生目标数据集**（必须为 `model_3d`），产物回写到它；源矢量数据集只读（不改 `status`/`artifact_key`/`table_name`/`bbox`/`meta_json`）。
  - 目标数据集由控制面预创建；**Worker 不读取/写入 `source_dataset_id` 列**（该列由控制面在创建目标时写入），只通过 `params_json.sourceDatasetId`/`targetDatasetId` 定位源与目标（见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)）。
- **参数契约**（`gis_jobs.params_json` 必须是 JSON 对象；参数值/字段名格式/类型校验在读取源表前完成，字段存在性用 Repository 的源表元数据校验）：
  - `sourceDatasetId`、`targetDatasetId`：正整数（拒绝 bool/字符串等）。`targetDatasetId` 必须同时等于 `job.dataset_id` 与 `ctx.dataset.id`，否则报错；`sourceDatasetId` 生成白名单源表 `gis_data.layer_{sourceDatasetId}`。若可读取源数据集，还要求其为 `vector` 类别。
  - `heightField`：必填字符串字段名，正则 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`；必须存在于源表实际列（先查 Repository 的矢量表元数据/`information_schema.columns`）；非法或不存在报错（不会作为 SQL 片段执行）。
  - `baseHeightField`：可选，同字段名正则；列不存在时按 `0.0` 并写 warning，不失败；为空/缺省则不启用。
  - `heightScale`：默认 `1.0`；有限数值且 `> 0`；拒绝 bool、字符串、NaN/Inf、≤0。
  - `defaultHeight`：默认 `10.0`；有限数值且 `>= 0`；拒绝 bool、字符串、NaN/Inf、负数。
  - `color`：默认 `#E2E8F0`；`#RGB` 或 `#RRGGBB`（十六进制，大小写均可；`#RGB` 展开、统一输出大写 `#RRGGBB`）；非法格式/非字符串报错。
  - 缺少任一必填项、参数为空/非对象、字段名非法等均抛 `HandlerError`；未知参数键忽略（`outputName` 属控制面提交参数，用于派生数据集名称，默认 `<源名称>（白模）`，不是 Worker 的挤出参数）。
- **高度语义**：
  - `heightField` 值按数值解析：数值字符串（如 `"10.5"`）按数值处理；空/null/非数值/NaN/Inf/负值 → `defaultHeight` 并计入 `fallbackHeightCount`。挤出高度 = 原始高度 × `heightScale`；极端溢出回退到 `defaultHeight * heightScale` 并计数，仍无法得到有限值时失败。
  - `baseHeightField`（列存在时）按数值解析（含数值字符串，允许负值）；空/null/非数值/NaN/Inf → `0.0` 并计入 `fallbackBaseCount`；未提供或列不存在 → 全部 `0.0`（列不存在只写 warning，不计逐要素回退）。顶面高度 = `base_height + 挤出高度`；绝对高程可为负。
  - 每个要素统一平顶挤出（底面 + 顶面 + 侧墙），不做逐顶点高度、坡度/屋顶细节或分层。`heightMin`/`heightMax` 是**挤出高度**（`top - base`）极值；`baseHeightMin`/`baseHeightMax` 是基底高程极值；`elevationMin`/`elevationMax` 是**绝对高程**（底面/顶面 Z）极值。
- **源数据读取（只读）**：
  - 先 `ctx.repository.get_vector_table_metadata(source_table)` 获取表元数据并校验字段存在；再 `ctx.repository.export_vector_features(source_table)` 一次导出全部行：`SELECT ST_AsGeoJSON(t.geom)::json AS geometry, (to_jsonb(t) - 'geom') AS properties FROM gis_data.layer_{source_id} AS t`。表名由正整数生成并经白名单校验后用 `sql.Identifier("gis_data", layer_name)` 引用；**不拼接用户输入/列名**，用户传入的 `heightField`/`baseHeightField` 仅作为属性取值与校验，不作为 SQL 标识符使用。
  - 非 `Polygon`/`MultiPolygon` 行（点/线/空几何等）跳过并计入 `skippedNonPolygonCount`；空表或全部非面 → 失败；无效/退化几何在网格构建阶段跳过并计入 `skippedInvalidFeatureCount`/`skippedPolygonCount`，全部无效 → 失败。
  - 属性：Batch Table 收录除 `geom`、`ogc_fid`（大小写不敏感）外的**全部业务属性**（含 height/base 字段及上一步 `to_jsonb` 的其它属性）；非有限 float 转为 `null`。属性只随 Batch Table 输出，不参与 SQL/GDAL 参数拼接。
- **网格与坐标**：
  - **原点**：优先源数据集 `bbox` 中心（源数据集 `bbox` 缺失时依次回退源矢量表元数据 bbox、源表中 `Polygon`/`MultiPolygon` 要素的 WGS84 bbox）；若全部缺失 → 失败。`origin={lng,lat,alt:0.0}`（高度 0）。
  - **局部 ENU**：WGS84 经纬度经 WGS84 椭球/ECEF 变换为以原点为切点的局部 ENU 坐标（东 X、北 Y、天 Z，米制，Z 向上）；`tileset.root.transform = enu_to_ecef_transform(origin_lng, origin_lat, 0.0)`。这是局部切平面近似，大范围/跨半球数据存在曲率失真（见 [16.1](#161-当前能力边界)）。
  - **三角化（混合策略）**：外环规范为 CCW、孔环为 CW（清理重复/共线点与退化环）。先尝试**桥接 + 耳切**（最少 `n + 2h - 2` 个三角形，常见矩形/带孔矩形/凹多边形结果简洁）；若耳切结果未通过**面积 + 三角形数**双重校验（代码同时检查三角形 CCW 绕序），则自动回退到**垂直条带分解**（在所有环顶点 x 坐标处切垂直条带，按条带中线 y 排序做 even-odd 奇偶配对，每个凸梯形切 2 个 CCW 三角形），保证任意多孔/凹多边形鲁棒；支持孔洞、凹多边形、多环/多面（MultiPolygon）。每面生成底面（朝下法线）、顶面（朝上法线）与侧墙（每条边两个三角面）；法线按绕序/面归属计算。顶点带 `POSITION`（FLOAT32）、`NORMAL`（FLOAT32）、`_BATCHID`（UNSIGNED_SHORT，块内要素索引）；索引 `indices` 为 UNSIGNED_INT。每个三角面使用独立顶点（`vertexCount = 3 × triangleCount`）。
  - **材质**：所有面共用同一 PBR 材质，`baseColorFactor` 来自 `color`（0–1），`doubleSided=true`；无纹理。GLB 的 `asset.version="2.0"`。
- **分块与 3D Tiles 1.0**：
  - 分块阈值：**每块最多 32 个要素 / 20000 个三角面**；累计当前块已满 32 个或加入下一要素将超过 20000 面时另起新块（单个要素自身超过 20000 面时仍单独成块）；`chunkFeatureCounts` 记录每块要素数（例如 70 个简单方柱 → `(32,32,6)`）。
  - 每块写 `tiles/{i}.b3dm`；`tileset.json` 写入 `asset: {version:"1.0", gltfUpAxis:"Z"}`。`root` 含 `transform`、`boundingVolume.region`（有效网格 bbox 的 WGS84 弧度 + `elevationMin/elevationMax` 实际高程米）、`geometricError`、`refine:"ADD"`。**单块**时 root 直接 `content.uri="tiles/0.b3dm"`；**多块**时 root 无 `content`、通过 `children` 列出各块（每块含自己的 region、`geometricError:0.0`、`refine:"ADD"`、`content.uri`）。`geometricError`：单块为 `0.0`；多块为 `max(1.0, elevationMax - elevationMin)`（root/顶层一致，子块为 0）。根 region 覆盖全部子块。
  - `.b3dm`：28 字节 b3dm 头 + Feature Table JSON（`{"BATCH_LENGTH": N}`）+ Batch Table JSON（属性名 → 长度 N 的数组，按块内要素顺序）+ 内嵌 glTF 2.0 二进制 GLB；Feature/Batch JSON 用空格补齐，**内嵌 GLB 起始偏移 8 字节对齐**。`BATCH_LENGTH` 与 `_BATCHID`/Batch Table 数组长度一致；Batch Table 只含本块要素的属性。glTF 2.0 的 `POSITION`/`NORMAL`/`_BATCHID`/`indices` 如上。
  - 这是 **3D Tiles 1.0 + `.b3dm` + 内嵌 glTF 2.0**（不是 3D Tiles 1.1 的 `.glb` 瓦片，也没有隐式/显式 LOD 层级或外部 glTF 文件）。
- **上传与回写**：
  - 先把 `tileset.json` + `tiles/{i}.b3dm` 写到任务目录 `output/models/`，再用 `ctx.storage.upload_directory(S3_MODELS_BUCKET, "models/{targetDatasetId}", upload_root, ...)` 上传到 `gis-models` 的 `models/{targetDatasetId}` 前缀；校验返回的 `bucket`、`prefix`、`file_count`（`== tileset.json + b3dm 文件数`）以及入口 `models/{targetId}/tileset.json` 在 `uploaded_keys` 中，否则失败。`fileCount` 为实际上传文件数（单块 2：`tileset.json` + `tiles/0.b3dm`）。上传细节/路径安全/MIME 复用 [9.7](#97-桶隔离目录上传与模型重力数据校验)。
  - 成功返回 `DatasetUpdate(status="ready", artifact_key="models/{targetDatasetId}/tileset.json", bbox=<优先源数据集 bbox；缺失则元数据/生成范围>, center_lng/lat=<bbox 中心>, center_alt=(elevationMin+elevationMax)/2, meta_json=meta)`。**不写 `table_name`/`srid`/`cog_key`，不修改源矢量数据集、源表或 `source_dataset_id`**；目标数据集由控制面预创建，Worker 只回写上述字段（`center_*` 仅在表存在对应列时写入，旧契约表缺列则跳过）。
- **`meta_json` 主要字段**：`kind:"model_3d"`、`generator:"extrude_3dtiles"`、**`modelFormat:"3dtiles"`（V7 新增）**、`extrusion:true`、`sourceDatasetId`、`targetDatasetId`、`heightField`、`baseHeightField`（可为 `null`）、`heightScale`、`defaultHeight`、`color`（规范化 `#RRGGBB`）、`featureCount`（成功挤出的要素数）、`triangleCount`、`vertexCount`、`tileCount`、`fileFormats:["b3dm"]`、`fileCount`、`totalBytes`、`heightMin`/`heightMax`、`minHeight`/`maxHeight`（同挤出高度极值）、`heightRange:[minHeight,maxHeight]`、`baseHeightMin`/`baseHeightMax`、`elevationMin`/`elevationMax`、`origin:{lng,lat,alt:0.0}`、`geometricError`、`assetVersion:"1.0"`、`tilesetKey`、`fallbackHeightCount`、`fallbackBaseCount`、`skippedNonPolygonCount`、`skippedInvalidFeatureCount`、`skippedPolygonCount`、`chunkFeatureCounts`；有 warning 时带 `warnings` 列表（如 base 字段缺失、部分几何无效/跳过说明）。
- **进度**：`5`（参数/目标/源表名校验后）→ `12`（导出源要素前）→ `20`（要素读取/原点确定后）→ `78`（白模网格构建后）→ 上传中 `min(96, 78 + int(done * 18 / total))` → `97`（上传结果校验后）→ 成功 `100`。取消检查覆盖参数后、元数据读取后、逐要素收集、`build_extrusion_package` 的逐要素/逐块及上传逐文件阶段。
- **安全/限制**：纯 Python + DB 只读；不接收路径、`/vsi*`、表名或列名原样 SQL；`export_vector_features` 只接受白名单表并只读；字段名先正则再对照源表实际列；不读取 `gis-raw`/不访问 `public`；只写 `gis-models` 的 `models/{targetDatasetId}` 前缀。当前限制：统一平顶、无逐顶点/坡度/屋顶细节、无 LOD 层级（单层分块）、局部 ENU 近似、`b3dm` 1.0 + glTF 2.0（非 3D Tiles 1.1）、Batch Table 含全部非系统业务属性、一次性把源表全部要素读入内存（无分页/流式）、无新环境变量/新桶。详见 [16.1](#161-当前能力边界) 与 [16.5](#165-其它扩展点注意事项)。
- **失败/重试**：源表不存在/为空/无有效面、参数或字段非法、目标/源类别不符、构建失败、上传失败或上传结果校验失败都会按 Worker 重试/耗尽流程处理；失败不会自动清理已上传的部分对象，重试会覆盖同前缀。目标数据集状态由任务成功/最终失败路径写回（控制面预创建为 `processing`；耗尽时 `failed`；成功 `ready`）。上传前不会回滚源表（源始终只读）。


### 5.10 `build_imagery_tiles`

- **定位（v1.4 增量）**：把源 `imagery` 影像切成 **Web Mercator（EPSG:3857）XYZ 静态瓦片金字塔**，输出 `gis-cog` 桶的 `tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`；`artifact_key='tiles/{targetDatasetId}'`。容器内优先用 `gdal2tiles`；缺少 `gdal2tiles` 的本地环境回退为逐瓦片 `gdalwarp`。**该算子不走 `prepare_source()`、不产生 `gis-models`/`gis-terrain` 对象，不访问 `public`/`gis-styles`**。
- **任务/数据集模型**：
  - 控制面 `GisJobServiceImpl.submit` 校验：源必须为 `imagery` 且 `ready`；`minZoom`/`maxZoom` 为 0–22 整数且 `minZoom<=maxZoom`；`format` 为 `png|webp|jpg`；**预创建派生目标数据集**（`category=imagery`、`source_dataset_id=源影像 ID`、复制源 `raw_key`/`srid`/`bbox`、`status=processing`），`job.dataset_id=targetDatasetId`，并把 `sourceDatasetId`/`targetDatasetId`、`minZoom`/`maxZoom`/`format`（及默认 `tileSize=256`、`resampling=bilinear`）写入 `params_json`。控制面还支持 `outputName` 作为派生数据集名（`<源名称>（影像切片）` 默认，截断 160）；Worker 忽略它。
  - 源影像数据集只读（不改 `status`/`artifact_key`/`table_name`/`bbox`/`meta_json`）；Worker 只回写**派生目标数据集**。
- **参数契约**（`params_json` 必须为 JSON 对象；未知键忽略；非法参数/目标不匹配/源或目标类别不符在下载前失败）：
  - `sourceDatasetId`、`targetDatasetId`：正整数；`targetDatasetId` 必须同时等于 `ctx.dataset.id` 与 `ctx.job.dataset_id`。
  - `minZoom`：0–22 整数，默认 `0`；`maxZoom`：0–22 整数，默认 `14`；两者必须 `minZoom <= maxZoom`。拒绝 bool/字符串/越界。
  - `format`：`png` | `webp` | `jpg`，默认 `png`；去首尾空白、小写规范化，通过白名单校验。
  - `tileSize`：`256` 或 `512`，默认 `256`；`resampling`：`bilinear` | `nearest` | `cubic`，默认 `bilinear`（映射 GDAL 的 `bilinear`/`near`/`cubic`）。
- **源读取与范围**：
  - 先用 `ctx.repository.get_dataset(sourceDatasetId)` 校验源存在且为 `imagery`；目标必须为 `imagery`。
  - **COG 优先**：若源数据集 `artifact_key` 以 `cog/` 开头，用 `ctx.storage.download_cog()` 从 `gis-cog` 下载到 `input/source_cog{suffix}`，`sourceFrom="cog"`、`sourceKey=artifact_key`。下载失败时记录 warning 并回退 `raw_key`（`build_imagery_tiles.cog_fallback` 日志、`meta.warnings`）；无 `cog/` artifact 时直接走 raw。
  - **raw 回退**：`source.raw_key` 必须存在；只接受 `.tif/.tiff/.img/.jp2/.j2k/.png/.jpg/.jpeg/.webp/.bmp/.gif`（拒绝 `.zip`、`.vrt`、`.glb` 等）；用 `download_raw()` 从 `gis-raw` 下载到 `input/source_raw{suffix}`；`sourceFrom="raw"`。
  - **bbox**：优先源数据集 `bbox`；缺失/非法时运行 `gdalinfo -json <本地源>` 取 `wgs84Extent`；仍无有效范围则失败。切片的瓦片范围按该 bbox 计算；实际影像范围比 bbox 小时不会自动收紧。
- **切片引擎**：
  - 探测 `GDAL_BIN_DIR`（若设置）中的 `gdal2tiles`/`gdal2tiles.exe`，或 `PATH` 中的 `gdal2tiles`/`gdal2tiles.py`。存在则 `engine="gdal2tiles"`，通过 `ctx.run_gdal()` 单条独立子进程执行：
    `gdal2tiles --xyz --profile=mercator --resampling=<bilinear|near|cubic> --zoom=<min>-<max> --tilesize=<256|512> --tiledriver=<PNG|WEBP|JPEG> --webviewer=none --no-kml --quiet --processes=1 <本地源> <scratch>/gdal2tiles`（附加 `GDAL_PAM_ENABLED=NO`）；随后仅收集规范 `z/x/y.ext` 瓦片，按 `minZoom..maxZoom` 计入 `tileCountByZoom` 并复制到 `output/tiles/`。
  - 缺少 `gdal2tiles` 时 `engine="gdalwarp"`，按 bbox 计算每个 zoom 的 XYZ `(x,y)` 范围，逐瓦片调用 `gdalwarp -overwrite -t_srs EPSG:3857 -te <瓦片 3857 范围> -ts <tileSize> <tileSize> -r <bilinear|near|cubic> -of <PNG|WEBP|JPEG> -ot Byte [PNG: -dstalpha；JPEG/WEBP: -co QUALITY=85] <源> <output/tiles/z/x/y.ext>`（`GDAL_PAM_ENABLED=NO`）。PNG 保留 alpha；JPEG 无 alpha；WEBP 由驱动决定（不传 `-dstalpha`）。每个瓦片是一次 `GdalRunner` 子进程，逐瓦片检查取消/超时；**回退瓦片总数上限 4096**，超过直接报错并提示改用含 `gdal2tiles` 的镜像或减小 `maxZoom` 范围。
  - 生成后清理非规范文件（如 `.aux.xml`、`.vrt`、KML/HTML 等），只保留匹配 `^[0-9]+/[0-9]+/[0-9]+\.(png|webp|jpe?g)$` 的瓦片；无瓦片则失败。切片阶段只写 `output/tiles/`，原源文件/COG 不被修改。
- **上传与回写**：
  - `upload_directory(ctx.settings.s3_cog_bucket, "tiles/{targetDatasetId}", output/tiles, ...)` 写 `gis-cog`；校验 `bucket/prefix/file_count`：`upload.bucket==gis-cog`、`upload.prefix==tiles/{targetId}`、`upload.file_count==tileCount`、`len(uploaded_keys)==tileCount`、每个 Key 以 `tiles/{targetId}/` 开头且剩余部分匹配瓦片正则。`Content-Type` 经 `guess_content_type`（`.png→image/png`、`.webp→image/webp`、`.jpg→image/jpeg`）。
  - 成功返回 `DatasetUpdate(status="ready", artifact_key="tiles/{targetId}", bbox=<源 bbox 或 gdalinfo 范围>, meta_json=meta)`。**不写 `center_lng/lat/alt`、`srid`、`table_name`、`cog_key`**；派生目标保留控制面复制的 `srid`。源数据集不改。
  - `fileCount=tileCount`、`totalBytes=<全部瓦片字节数>`、`fileFormats=[format]`；上传/校验失败不回滚已上传对象（重试覆盖同前缀）。
- **`meta_json` 主要字段**：`kind:"imagery_tiles"`、`generator:"build_imagery_tiles"`、`format`、`tileFormat`、`minZoom`、`maxZoom`、`tileSize`、`resampling`（用户值 `bilinear|nearest|cubic`）、`tileScheme:"xyz"`、`profile:"mercator"`、`tileMatrixSet:"EPSG:3857"`、`tileCount`、`tileCountByZoom` 与 `tilesPerZoom`（如 `{"0":1,"1":1,"2":1}`，键为字符串 zoom）、`fileCount`、`fileFormats:[format]`、`totalBytes`、`artifactKey`、`artifactPrefix`、`tilesPrefix`、`tilePathTemplate:"tiles/{id}/{z}/{x}/{y}.{ext}"`、`tileUrlTemplate:"{z}/{x}/{y}.{ext}"`、`sourceDatasetId`、`targetDatasetId`、`sourceSrid`、`sourceKey`、`sourceFrom:"cog"|"raw"`、`bbox`、`wgs84Bounds`、`engine:"gdal2tiles"|"gdalwarp"`；有回退/警告时带 `warnings` 列表（如 COG 下载失败后回退 raw）。
- **进度**：`4`（参数/目标校验后，源存在/类别校验前）→ `14`（下载后）→ `20`（bbox 确认后）→ `24`（`gdal2tiles` 启动前）→ `75`（`gdal2tiles` 完成）；回退路径为 `24 + int(processed*54/total)`（上限 `78`，无独立 24 上报）→ `80`（瓦片收集后）→ 上传 `min(96, 80 + int(done*16/total))` → `97`（上传校验后）→ 成功 `100`。取消检查覆盖参数后、下载前后、bbox 后、`gdal2tiles` 前后、回退逐瓦片、上传逐文件与上传校验后。
- **限制/安全**：
  - 源 raw 不支持 `.zip`/VRT；`artifact_key` 仅接受 `cog/` 前缀，不会读取任意 Key；无 `raw_key`/`artifact_key` 可用或后缀不支持时失败。
  - 本地无 `gdal2tiles` 的回退受 **4096 瓦片上限**；`gdal2tiles` 路径不设业务瓦片数上限，超大 zoom 范围会生成大量文件并占用磁盘/时间。只写 `gis-cog`；不写 `center_*`/`srid`；不清理旧瓦片（每次生成完整金字塔、覆盖同前缀，若上次范围更大残留旧瓦片需运维清理）；无断点续切；大范围/高 maxZoom 可能占满 `/app/work`（Compose 默认 2g）。
  - 安全：源 Key 经 `validate_object_key`/`safe_suffix_from_key`、raw 后缀白名单；不接收路径/URL/`/vsi*`；`ctx.run_gdal` 以 argv 列表启动，无 shell；GDAL 工具/参数白名单（`--xyz`、`--profile=mercator`、resampling/driver/tilesize/zoom 均为校验后的枚举/整数）；输出路径由 CPU 计算的 z/x/y 与固定扩展名生成；上传键经目录上传安全校验。详见 [9.2](#92-gdal-调用与虚拟路径防护)、[9.7](#97-桶隔离目录上传与模型重力数据校验)。
  - 与旧契约：目标 `imagery` 写 `artifact_key=tiles/{id}`；旧表只有 `cog_key` 列时仍写入该列（`center_*` 不涉及）；目标缺成品列则回写失败。

### 5.11 `convert_model_3d`

- **定位（v1.4 增量）**：纯标准库（**无 GDAL、无外部子进程、无 numpy/trimesh/pygltflib 依赖**）的三维模型格式转换：从 `gis-raw` 读取源模型，经可选上轴旋转/均匀缩放后输出 `glb` | `gltf` | `obj` | `3dtiles`，写入 `gis-models` 的 `models/{targetDatasetId}/`。源 `model_3d` 数据集只读；只回写控制面预创建的派生 `model_3d` 目标数据集。
- **任务/数据集模型**：控制面 `submit` 校验源为 `model_3d` 且 `rawKey` 非空、`targetFormat` 为四种之一、`upAxis` 为 `Y|Z`（若提供），预创建派生 `model_3d` 目标（`source_dataset_id=源模型 ID`、复制源 `raw_key`/`srid`/`bbox`、`status=processing`），注入 `sourceDatasetId`/`targetDatasetId` 并补默认 `targetFormat="glb"`、`scale=1.0`、`draco=false`；支持 `outputName`（默认 `<源名称>（<TARGETFORMAT>）`，截断 160）供派生数据集命名，Worker 忽略。Worker 读取的源是 `get_dataset(sourceDatasetId)`；**使用源数据集记录的 `raw_key`**（不是目标的复制值）。
- **参数契约**（`params_json` 必须为 JSON 对象；未知键忽略；非法参数/类别/目标不匹配在访问对象存储前失败）：
  - `sourceDatasetId`/`targetDatasetId`：正整数；`targetDatasetId` 必须等于 `ctx.dataset.id` 与 `ctx.job.dataset_id`；源/目标均须为 `model_3d`。
  - `targetFormat`：`glb` | `gltf` | `obj` | `3dtiles`，默认 `glb`；去空白、小写规范化。
  - `upAxis`（可选）：`Y` | `Z`，去空白、大写规范化，表示**输出上轴**；缺省 `Y`。独立 GLB/GLTF/OBJ 源一律视为 **Y-up**；3D Tiles 包取 `asset.gltfUpAxis`（缺省 Y，仅接受 Y/Z）。Y→Z 旋转 `(x,y,z)→(x,-z,y)`；Z→Y 旋转 `(x,y,z)→(x,z,-y)`；位置与法线同转（绕序不变）。目标 `3dtiles` 且结果上轴为 Z 时写 `asset.gltfUpAxis:"Z"`；结果 Y 时省略（默认 Y）。
  - `scale`：有限数值且 `>0`，默认 `1.0`；拒绝 bool、字符串、NaN/Inf、≤0；在节点变换之后对位置均匀缩放，法线只归一化。
  - `draco`：布尔值，默认 `false`；`draco=true` **明确报错**（当前环境无 Draco 编码器，不静默忽略；请用 `draco=false`）。
- **源读取与解析**：
  - `source.raw_key` 后缀仅允许 `.glb/.gltf/.obj/.zip`；从 `gis-raw` 下载到 `input/source{suffix}`。`.zip` 用 `safe_extract_zip(max_files=MAX_ZIP_FILES, max_bytes=MAX_EXTRACT_BYTES)` 解压到 `input/extracted/`（防 Zip Slip/符号链接/压缩炸弹）。
  - **ZIP 源判定**：含 `tileset.json` 视为 3D Tiles 包（用 `inspect_tileset_package()` 检查包围体/瓦片）；否则定位独立模型，优先级 `model.glb` > `model.gltf` > `model.obj` > 排序后的首个 `.glb/.gltf/.obj`。裸文件 `.glb/.gltf/.obj` 直接作为独立模型。
  - **GLB/GLTF 2.x**：支持 accessor（`byteStride`、全部 component type、`normalized`）、节点层级（`matrix` 或 TRS）、多 primitive/多材质、缺失法线自动计算、无索引几何；拒绝 Draco/meshopt、sparse、非三角 `mode`、外部/绝对路径/`..` buffer/image URI；仅解包根目录内相对资源（单文件 `.gltf` 无同目录资源，只允许 `data:` 内嵌 buffer/默认材质）；忽略纹理/UV/颜色/蒙皮/变形/动画。
  - **OBJ**：读取 `v`/`vt`/`vn`/`f`（正负索引、多边形扇形三角化）；ZIP 内可按 `mtllib`/`usemtl` 读取根目录内 MTL 的 `Kd` 漫反射色；裸 OBJ 忽略 `mtllib` 并写 warning。
  - **3D Tiles 源提取（非复制路径）**：读取 `tileset.json`，按 `content.uri` 提取 `.glb`/`.gltf`/`.b3dm` 瓦片（b3dm 提取内嵌 GLB；仅支持 b3dm v1 内嵌二进制 GLB，**不支持内嵌 JSON glTF**），合并全部可解析三角图元；`.pnts/.i3dm` 等非三角内容在存在可用内容时忽略并写 warning，全部不可用则失败。**不应用 `root.transform`/层级变换**；仅按统一的上轴/缩放输出单个合并模型。`root.transform` 等只在复制路径原样保留。
- **产物与 artifact_key**（固定文件名，位于 `output/convert/`；上传前缀 `models/{targetDatasetId}`）：

  | `targetFormat` | 产物文件 | `artifact_key` | 说明 |
  | --- | --- | --- | --- |
  | `glb` | `model.glb` | `models/{id}/model.glb` | glTF 2.0 二进制；POSITION/NORMAL/indices、多材质 |
  | `gltf` | `model.gltf` | `models/{id}/model.gltf` | 自包含，buffer 为 `data:application/octet-stream;base64,...` |
  | `obj` | `model.obj` | `models/{id}/model.obj` | 仅 `v`/`vn`/`f` 三角面、1 起索引，无 MTL/贴图；`warnings` 提示无材质 |
  | `3dtiles` | `tileset.json` + `model.glb` | `models/{id}/tileset.json` | 3D Tiles 1.1 单模型封装；`asset.version="1.1"`、`root.transform`/`region`、`content.uri="model.glb"`；`tileCount=1` |

  - **复制路径（原样保留 3D Tiles 包）**：仅当源为 3D Tiles ZIP、`targetFormat=3dtiles`、`scale==1`、`upAxis` 缺省或 `Y`、且源 `asset.gltfUpAxis` 为 `Y`（缺省按 Y）时启用。原样上传包根目录（`tileset.json` 所在目录）全部普通文件，**不解码几何、不重写 `tileset.json`、不应用/移除 `root.transform`，保留多瓦片**；`artifact_key=models/{id}/tileset.json`；`meta.copy=true`、`packagingMode="package_copy"`，几何计数均为 0，`fileFormats`/`tileCount`/`assetVersion`/`geometricError`/`modelFileCount` 来自包检查（`fileFormats` 如 `["b3dm","json"]`），`sourceTileCount` 记录源瓦片数。条件不满足（如要求缩放、改轴或源 `gltfUpAxis=Z`）时走提取合并转换。
- **上传与回写**：
  - `upload_directory(ctx.settings.s3_models_bucket, "models/{targetDatasetId}", output/convert)` 写 `gis-models`；校验 `upload.bucket==gis-models`、`upload.prefix==models/{targetId}`、`file_count==len(result.files)`、入口 `artifact_key` 在 `uploaded_keys` 且全部期望 Key 为已上传集合子集。`.glb`→`model/gltf-binary`；`.gltf`→`model/gltf+json`；`.json`→`application/json`；`.obj` 按既有 `guess_content_type` 规则回退 `application/octet-stream`。
  - 成功返回 `DatasetUpdate(status="ready", artifact_key=<上表>, bbox=..., center_lng/lat=..., center_alt=..., meta_json=meta)`。定位优先级：**源数据集有效 `bbox`/`center_*` 优先**；center 缺失由 bbox 中心推导，`center_alt` 缺省 `0.0`；**单模型 `3dtiles`** 源无有效 bbox 时用默认 `[-0.01,-0.01,0.01,0.01]` 与中心 `(0,0,0)`（与 `package_3dtiles` 一致）；**其它格式**源无有效范围/中心时 `bbox`/`center_*` 留空（不写）；**复制路径**优先 tileset `root.boundingVolume` 解析的范围/中心（附 warnings），不可用再回退源数据集值。
  - 不写 `table_name`/`srid`/`source_dataset_id`；不改源模型数据集/源 `raw_key`/对象。失败/重试可能覆盖同前缀，已上传对象不回滚。
- **`meta_json` 主要字段**：`kind:"model_3d"`、`generator:"convert_model_3d"`、**`modelFormat`: 目标格式（`glb|gltf|obj|3dtiles`，V7 新增，等于 `targetFormat`）**、`sourceDatasetId`、`targetDatasetId`、`sourceFormat`（`glb|gltf|obj|3dtiles`）、`targetFormat`、`upAxis`（结果上轴）、`sourceUpAxis`、`axisRotated`、`scale`、`draco:false`、`vertexCount`、`triangleCount`、`meshCount`、`primitiveCount`、`materialCount`、`fileCount`、`totalBytes`、`fileFormats`、`artifactKey`。3D Tiles 另有 `tilesetKey`、`tileCount`、`packagingMode`（`single_model`/`package_copy`，仅结果 `3dtiles` 时）、`assetVersion`、`geometricError`；复制路径有 `copy:true`、`modelFileCount`；源为 3D Tiles 时有 `sourceTileCount`；有 warnings 时带 `warnings` 列表。
  - **`fileFormats` 口径**：GLB/GLTF/OBJ 分别 `["glb"]`/`["gltf"]`/`["obj"]`；单模型 `3dtiles` 沿用 `package_3dtiles` 口径记 `["glb"]`（`fileCount=2`，含 `tileset.json`）；复制路径沿用包检查结果（如 `["b3dm","json"]`）。`meshCount` 单模型为 1、复制路径为 0；`vertexCount`/`triangleCount` 为实际写出的几何统计（复制路径为 0）。
- **进度**：`5`（参数/数据集校验后）→ `15`（下载后）→ `20`（ZIP 解包前，仅 ZIP）→ `25`（解包/独立文件就绪）→ `30`（源检查完成）→ `35`（解析开始）→ 3D Tiles 提取 `38 + int(index*16/total)` → `58`（解析完成）→ `64`（旋转/缩放后）→ `68`（序列化后）→ `70`（产物落盘）→ 上传 `75 + int(done*20/total)`（上限 `95`）→ `96`（上传校验后）→ 成功 `100`。复制路径在复制时上报 `60`；取消检查覆盖参数后、下载后、解包后、检查后、逐图元/逐瓦片/逐 OBJ 行、旋转/缩放/序列化、复制逐文件、上传逐文件与上传校验后。
- **限制/安全**：
  - 纹理/UV/顶点色/蒙皮/变形目标/动画不保留；仅支持**索引三角图元**（`mode=4`），三角形条带/扇等非三角模式拒绝；Draco/meshopt 压缩源拒绝，无 Draco 输出；OBJ 输出无 MTL/贴图；`.pnts`/`.i3dm` 等非三角 3D Tiles 内容在有可用内容时忽略并 warning，否则失败；b3dm 内嵌 JSON glTF 不支持；非复制 3D Tiles 源忽略 `root.transform`/层级变换并合并为一个模型；无 LOD；裸 OBJ 无法读取相邻 MTL；**纯 Python 全内存解析/序列化，无子进程，`TASK_TIMEOUT_SECONDS` 不适用**（取消依赖 `ctx.check_cancelled` 与 Worker `finally` 清理 `work_dir`）；大模型/大 ZIP 受内存与 `MAX_EXTRACT_BYTES` 约束。
  - 安全：ZIP 只经 `safe_extract_zip`；glTF/OBJ 资源 URI 拒绝外部 URL/绝对路径/反斜杠/`..`/控制字符与包根越界；符号链接拒绝；`source` 仅从 `gis-raw` 下载，`target` 只写 `gis-models` 的 `models/{targetId}`；输出相对路径与上传 Key 二次校验；不读取 `public`/`gis-styles`；无新环境变量/新桶。

### 5.12 `reproject`

- **定位（v1.5 增量，重型）**：把 `vector` 或 `imagery` 数据集重投影到目标 EPSG；源/目标必须**同类别**（`vector` 或 `imagery`），目标由控制面预创建为派生数据集（`source_dataset_id=源 ID`、同类别、`job.dataset_id=targetDatasetId`）。矢量写新空间表，影像写新 COG；源表/源影像只读。
- **参数**：`sourceDatasetId`/`targetDatasetId` 正整数（严格 int）；`targetDatasetId` 必须等于 `ctx.dataset.id` 与 `ctx.job.dataset_id`，`sourceDatasetId != targetDatasetId`；`targetSrid` 严格 int、范围 **2000..100000**、默认 **4490**（`null`/缺省取默认，bool/字符串/浮点/越界拒绝）；`outputName`/未知键忽略；非法参数在下载/IO 前失败。
- **矢量流程**：
  1. 校验源/目标类别与 `gis_data.layer_{sourceId}` 存在；`ctx.report_progress(10)` 前检查源表。
  2. 用 `ogr2ogr -f GeoJSON -t_srs EPSG:4326 <source.geojson> <源库 conninfo> -sql "SELECT * FROM gis_data.layer_{sourceId}"` 只读导出源表为 4326 GeoJSON（源表名来自整数 ID 白名单；源库口令走 `PGPASSWORD`）。
  3. 用 `ogr2ogr -f PostgreSQL -t_srs EPSG:{targetSrid} -nlt GEOMETRY -nln gis_data.layer_{targetId} -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -overwrite <目标库 conninfo> <source.geojson>` 导入；目标列使用通用 `geometry` 并建 GIST；目标表若已存在会被 `-overwrite` 重建。
  4. 为回写 WGS84 `bbox`，再把目标表只读导出到临时 4326 GeoJSON，并用 `ogrinfo` 取 extent；失败回退顺序：**目标表元数据 bbox（仅当 SRID=4326 时）→ 源数据集 bbox → `null` + warning**。读取目标表元数据用于 `featureCount`/字段/几何类型。
  5. 回写：`DatasetUpdate(status="ready", table_name="gis_data.layer_{targetId}", srid=targetSrid, bbox=<WGS84>, meta_json)`；**不写 artifact**；不改源表/源数据集。`meta`：`kind:"vector"`、`generator:"reproject"`、`reprojected:true`、`sourceDatasetId`、`targetDatasetId`、`sourceSrid`、`targetSrid`、`featureCount`、`fields`、`sourceTable`、`targetTable`，可选 `geometryType`、`bboxWgs84`、`warnings`。日志 `reproject.vector_completed` / `reproject.vector_bbox_probe_failed`。
- **影像流程**：
  1. 优先源数据集 `artifact_key` 以 `cog/` 开头 → `download_cog` 到 `input/source_cog*`；失败/缺失回退源 `raw_key` 到 `input/source_raw*`，raw 仅接受 `.tif/.tiff/.img/.jp2/.j2k/.png/.jpg/.jpeg/.webp/.bmp/.gif`（**拒绝 `.zip`/`.vrt`/`.glb`**）；失败写 warning 并记 `reproject.cog_fallback`。`sourceFrom`/`sourceKey` 写入 meta。
  2. `gdalwarp -overwrite -t_srs EPSG:{targetSrid} -of GTiff -co TILED=YES -co COMPRESS=DEFLATE <src> scratch/warped.tif`；再 `gdal_translate -of COG -co COMPRESS=DEFLATE -co OVERVIEW_RESAMPLING=AVERAGE -co BIGTIFF=IF_SAFER -co OVERVIEWS=AUTO <warped> output/cog/{targetId}.tif`（COG 选项同 `build_cog`）。
  3. 对最终 COG 运行 `gdalinfo -json`，校验 `metadata.IMAGE_STRUCTURE.LAYOUT == "COG"`，并要求识别到的 SRID 等于 `targetSrid`（无法识别时 warning 并按目标 SRID 回写）；`bbox` 取最终 COG 的 `wgs84Extent`，缺失回退源数据集 bbox（WGS84）+ warning（再缺失则 `null` + warning）。
  4. 用 `upload_cog(cog_key, ...)` 上传 `gis-cog` 的 `cog/{targetId}.tif`（`dataset_id=targetId`，返回 Key 必须一致），双向写 `cog_key`/`artifact_key`；回写 `srid=targetSrid`、WGS84 `bbox`、`status=ready`、`meta_json`；**不写 `center_*`/`table_name`**。`meta`：最终 COG 的 `summarize_raster`（`kind:"imagery"`、`driver`、`width`、`height`、`bandCount`、`bands[]` 等）并覆盖/追加 `generator:"reproject"`、`reprojected:true`、`sourceDatasetId`、`targetDatasetId`、`sourceSrid`、`targetSrid`、`cogKey`、`artifactKey`、`sourceKey`、`sourceFrom`，可选 `bboxWgs84`、`warnings`。日志 `reproject.imagery_completed`。
- **进度**：`5`（参数/目标/源类别校验后）→ `8`（读 COG 前）或 `12`（下载 raw 前）→ `20`（影像源下载后）→ `55`（warp 后）→ `65`（开始 COG 转换）→ `78`（COG 完成）→ `86`（最终 `gdalinfo`/COG 校验后）→ `95`（上传后）→ 成功由 Repository 置 `100`。矢量：`5 → 10（导出前）→ 35（导入前）→ 70（导入后）→ 92（bbox/元数据后）→ 100`。取消检查覆盖参数后、下载/导出前后、每个 GDAL 命令前后、上传前后。
- **限制**：矢量整表导出两次（源 4326 + 目标 4326 bbox 回读），内存/磁盘/耗时 O(表大小)，大表可能超过 `TASK_TIMEOUT_SECONDS`；`ogr2ogr -overwrite` 会重建目标表且无显式数据库事务回滚；bbox 回读失败时可能回退到源 bbox（精度有限）。影像 raw 回退只支持常见栅格，不支持 `.zip`/`.vrt`；COG 校验失败、SRID 不一致或上传失败会失败（已上传对象不回滚）；不写 `center_*`。GDAL 子进程受单条命令超时约束；无新环境变量/桶。

### 5.13 `simplify`

- **定位（v1.5 增量，重型）**：对 PostGIS 矢量表做抽稀并写入派生目标表；源/目标必须均为 `vector`，`job.dataset_id=targetDatasetId`（控制面预创建）、`sourceDatasetId != targetDatasetId`。**不读取对象存储、不启动 GDAL**，只调用 `PostgresRepository.simplify_vector_table()`。
- **参数**：`sourceDatasetId`/`targetDatasetId` 正整数（严格 int，目标必须匹配 `ctx.dataset.id`/`ctx.job.dataset_id`）；`tolerance` 严格 int/float（非 bool）、有限且 `>0`，默认 `0.0001`（WGS84 度）；`preserveTopology` 严格 bool，默认 `true`（显式 `null` 非法）；`outputName`/额外键忽略；非法参数在访问数据库前失败。
- **处理**：校验源数据集存在且 `vector`、源表存在（`vector_table_exists`）；调用 `simplify_vector_table(source_table, target_table, tolerance=..., preserve_topology=...)`：
  - `preserveTopology=true` 用 `ST_SimplifyPreserveTopology(geom, %s)`；`false` 用 `ST_Simplify(geom, %s)`；tolerance 为绑定参数。
  - `DROP TABLE IF EXISTS target CASCADE` 后 `CREATE TABLE target AS SELECT <简化几何>::geometry AS geom, <全部属性列> FROM source`（属性列来自 `information_schema.columns` 并用 `psycopg.sql.Identifier` 引用；几何列统一为通用 `geometry`）；创建 `CREATE INDEX {target}_geom_idx ON target USING GIST (geom)`；源表只读。目标表已存在时 DROP 重建（重试/重跑安全起点）。
  - 目标固定按 **EPSG:4326** 记录（不重投影）；若源数据集声明非 4326 或目标 bbox 超出 WGS84 范围，只写 warning，不改变抽稀坐标。
- **回写**：`DatasetUpdate(status="ready", table_name="gis_data.layer_{targetId}", srid=4326, bbox=<目标表元数据 bbox>, meta_json)`；不写 artifact/center。`meta`：`kind:"vector"`、`generator:"simplify"`、`sourceDatasetId`、`targetDatasetId`、`sourceTable`、`targetTable`、`tolerance`、`preserveTopology`、`method`（`ST_SimplifyPreserveTopology`/`ST_Simplify`）、`featureCount`、`fields`、`bboxWgs84`，可选 `warnings`。日志 `simplify.completed`。
- **进度**：`5`（参数/目标类别/源 ID 后）→ `20`（读取源数据集/表名校验后）→ `40`（源表存在检查后）→ `75`（大数据表抽稀+索引后）→ `90`（读取目标元数据后）→ `95`（构造回写前）→ 成功 100。取消检查在参数/加载/表名校验/抽稀前后/元数据前后；数据库 `CREATE TABLE` 自身不提供中途取消。
- **限制/失败**：只支持 `vector`；依赖 Repository 的 `simplify_vector_table`（旧 Repository 不支持时明确 `HandlerError`）；non-4326 源不重投影（仅 warning）；写后元数据读取失败/取消会保留已建目标表（目标已存在，下次重试 `DROP ... CASCADE` 重建）；`tolerance` 单位是源表坐标单位/度（按源数据）；不清理源表，不写 `center_*`；无新环境变量/桶。

### 5.14 `contour`

- **定位（v1.5 增量，重型）**：从源 **`terrain`** 数据集的**原始 DEM**（`raw_key`，不是 `terrain/{id}` 瓦片 artifact）提取等高线并导入派生 `vector` 目标表 `gis_data.layer_{targetId}`；源只读，目标由控制面预创建（`job.dataset_id=targetDatasetId`、`sourceDatasetId != targetDatasetId`）。
- **参数**：`sourceDatasetId`/`targetDatasetId` 正整数（严格 int，目标匹配）；`interval` 严格 int/float（非 bool）、有限 `>0`，默认 `50.0`（`null`/缺省取默认）；`elevationField` 默认 `elevation`：必须为字符串，trim 后匹配 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`，保留名 `id`/`ID`、`ogc_fid`、`fid`、`geom`（大小写不敏感）拒绝；`outputName`/额外键忽略；非法参数在下载前失败。**源必须 `terrain`、目标必须 `vector`**；不重新检查源 `status=ready`。
- **流程**：
  1. 只读源数据集 `raw_key`（`resolve_dem_raw_key` 明确拒绝 `terrain/{id}` 瓦片 artifact、缺失/非栅格后缀报错）；下载到 `input/source{suffix}`。支持常见栅格后缀（沿用 `common.RASTER_SUFFIXES` 并补充 `.j2k/.j2c/.bil/.nc4/.grib/.grib2/.grb` 等，含 `.vrt`）；`.zip` 经 `safe_extract_zip` 安全解包并定位 DEM（忽略隐藏/`__MACOSX`）。
  2. **关键：`gdal_contour -a {elevationField} -i {interval} -of GPKG`** 输出到 `scratch/contours.gpkg`。用 GeoPackage 保留 DEM 原始 CRS（特别是 terrain 64 的自定义 Lambert 等积 WKT，`gdalinfo` 的末级 EPSG 9001 是误导；GeoJSON 输出会丢 CRS，随后 `-t_srs EPSG:4326` 会把投影米制坐标误当 WGS84 导致目标 bbox 错误）。**这是 2026-12-22 live 发现并修复的真实 bug**；`interval` 用最短往返十进制表示传给 `-i`，字段名经白名单校验后用 argv 传递（无 shell）。
  3. 用 `ogrinfo` 校验 `contours.gpkg` 要素数/几何类型；`featureCount==0`（常量 DEM、全 NoData、高程跨度 `< interval` 等）**在导入前报 `HandlerError`**，不创建空表。
  4. `ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nlt GEOMETRY -nln gis_data.layer_{targetId} -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -lco LAUNDER=NO -overwrite -select {elevationField} <目标库 conninfo> scratch/contours.gpkg`。`-select` 只导入高程字段，丢弃 gdal_contour 的 `ID` 属性；**GPKG 源导入时 OGR FID 列为 `fid`（不是 `ogc_fid`）**，业务字段过滤 `ogc_fid`/`fid`/`geom`，`-lco LAUNDER=NO` 保持 `elevationField` 原大小写。口令走 `PGPASSWORD`。
  5. 读取目标表元数据：要求要素数与 `ogrinfo` 输出一致、存在 `elevationField`；`bbox` 取目标表 WGS84 元数据；回写 `DatasetUpdate(status="ready", table_name, srid=4326, bbox, meta_json)`；不写 artifact/center。`meta`：`kind:"vector"`、`generator:"contour"`、`sourceDatasetId`、`targetDatasetId`、`sourceKey`、`sourceFrom:"raw"`、`interval`、`elevationField`、`featureCount`、`fields`、`bboxWgs84`，可选 `geometryType`（仅 `LineString`/`MultiLineString` 正常）。日志 `contour.completed`。**不生成空表**。
- **进度**：`5`（参数/目标/源/raw 后缀校验后）→ `15`（DEM 下载后）→ `30`（ZIP 解包后/单文件就绪）→ `50`（`gdal_contour`+非空/`ogrinfo` 校验后）→ `75`（`ogr2ogr` 导入后）→ `85`（目标表元数据读取后）→ `94`（返回回写前）→ 成功 100。取消检查覆盖校验后、下载/解包、两个 GDAL 命令前后与元数据读取前后。
- **限制**：只支持源 `terrain`；只读 `raw_key` DEM，不把 terrain 瓦片 artifact 当 DEM；`interval` 无上限（过大→空结果报错，过小→海量要素/表膨胀）；不重检源 `ready`；`elevationField` 仅合法 SQL 标识符且非保留名；不变换/不简化等高线（每个 interval 一条要素）；源 DEM 的复杂投影依赖 GPKG 保留 CRS，若 DEM 无 CRS 则 `ogr2ogr` 不能正确重投影，可能导致 bbox 异常/失败；不写 `center_*`；无新环境变量/桶，GDAL 子进程受单条命令超时约束。

### 5.15 `ingest_three_model`

- **定位（v1.6 增量；v1.7 归属 `model_3d`；重型，直接重任务）**：入库上传的 Three.js 单体模型（GLB/GLTF/OBJ/FBX/STL/PLY 或 ZIP 包），**不转换、不重写模型字节**，只解析/统计并原样保存入口模型与相对资源。V7 起控制面把独立模型（`.glb/.gltf/.obj/.fbx/.stl/.ply`）作为 `category=model_3d` 上传，并按 `rawKey` 后缀自动分流到 `ingest_three_model`（`job.dataset_id=dataset.id`，直接重任务、**不创建派生目标**）；`ingest_three_model` **接受 `model_3d` 与旧 `three_model` 两类行**（`category in {"model_3d","three_model"}` 或 `resolve_asset_kind` 命中其一），不再拒绝 `model_3d`；其它类别（vector/imagery/terrain/gravity_field）仍拒绝。`params_json` 完全忽略（`{}` 或任意键均接受）。回写同一数据集的 `artifact_key`/`status=ready`/`meta_json`，不写 `table_name`/`srid`/`center_*`/dataset `bbox`；`meta.kind` 仍为 `"three_model"`（单体模型 kind，不是 dataset category）。
- **输入**：`raw_key` 必须来自 `gis-raw` 的合法相对 Key（拒绝 URL/`/vsi*`/穿越/反斜杠）；仅接受 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`（大小写不敏感，按实际后缀白名单）。ZIP 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`，防 Zip Slip/符号链接/加密或特殊成员/空归档），保留解包根内全部安全普通文件；单文件只上传自身。
- **入口选择**：忽略隐藏文件/目录（任一路径段以 `.` 开头）与 `__MACOSX`。ZIP 在受支持模型（`.glb/.gltf/.obj/.fbx/.stl/.ply`）中优先选择文件名为 `model.<ext>` 的入口（同名时浅层优先，再按 **glb > gltf > obj > fbx > stl > ply** 格式优先级与路径字典序）；否则选最浅层、再按格式优先级/路径字典序的第一个候选；无候选报错。`sourceFormat` 是入口实际格式（与 `.zip` 无关），`entryFile` 为相对解包根目录的 POSIX 路径；V7 新增 `modelFormat`，与 `sourceFormat` 同值（`glb/gltf/obj/fbx/stl/ply`），供前端在 `model_3d` 内区分 3D Tiles（`modelFormat="3dtiles"`）与单体模型。
- **解析/统计（`three_model_core.py`，纯标准库）**：
  - GLB/GLTF/OBJ 复用 `model_convert_core`（GLB/GLTF 2.x accessor/节点变换/多图元/材质；OBJ `v/vt/vn/f`、负索引/多边形扇形、ZIP 内 `mtllib` 的 `Kd`）；GLB/GLTF 统计节点变换后的渲染顶点与三角面；Draco/meshopt/sparse/非三角拒绝；raw 单 `.gltf` 只接受 `data:` URI，ZIP 内可解析解包根内相对 buffer/贴图（外部缺失仅 warning）；单 `.obj` 忽略相邻 MTL/贴图（默认材质 + warning）。
  - **FBX**：纯 Python 解析 ASCII 7.x 与二进制 7000–10000（含 7500+ 的 64 位偏移、zlib 数组；6000/旧版拒绝）；读取控制点 `Vertices`、`PolygonVertexIndex`（按扇形三角化）、Geometry 数、Material 对象（`DiffuseColor` 可读时作 baseColor）、AnimationStack 名称；**不应用 Model/Deformer 变换**，不解析几何缓存（缓存替换只按原始 Geometry 统计）。
  - **STL**：binary 严格校验长度 `84 + 50*n` / ASCII 严格语法；`vertexCount=3*triangles`（不合并重复坐标），`meshCount=1`、`materialCount=0`。
  - **PLY**：ASCII/二进制（小端/大端）；`vertex` 数量、`vertex_indices` 按 fan 三角化；支持材质/颜色摘要（无材质时为 0）；点云（无面）拒绝；压缩扩展不支持。
  - 统计口径：`meshCount` GLB/GLTF 为场景实际引用 mesh 实例数，OBJ/STL 恒 1，FBX 为同时含 Vertices 与 PolygonVertexIndex 的 Geometry 数，PLY 为网格/几何数；`primitiveCount` GLB/GLTF/OBJ 为图元/材质分组数，FBX 同 meshCount，STL/PLY 为 1；`materialCount`/`materials`（`[{name,baseColor:[r,g,b,a]}]`）/`materialNames` GLB/GLTF 取文档材质（缺省白），OBJ 只计实际 `usemtl` 的具名材质，FBX 取 Material 对象，STL/PLY 为 0/[]；`animations` GLB/GLTF 取 `animations[].name`（缺省 `animation_{i}`），FBX 取 AnimationStack 名（去 `AnimStack::`/二进制类后缀），其余 `[]`。
- **上传与产物**：把入口与其相对资源按原始相对路径暂存 `output/three/`，一次 `upload_directory(S3_MODELS_BUCKET, "three/{datasetId}", ...)` 上传到 `gis-models`（`settings.s3_models_bucket`）；`artifact_key=three/{id}/{entryFile}`，资源保留相对路径供 Three.js 解析；上传校验 bucket/prefix/file_count/Key 集合/总字节；**原字节不重写**。`meta`：`kind:"three_model"`、`generator:"ingest_three_model"`、`datasetId`、`sourceFormat`、**`modelFormat`（`glb/gltf/obj/fbx/stl/ply`，与 `sourceFormat` 同值）**、`entryFile`、`sourceKey`、`artifactKey`、`fileCount`、`totalBytes`、`fileFormats`（上传文件去重排序扩展名，不含点）、`bbox:{min:[x,y,z],max:[x,y,z]}`（模型**局部三维** AABB）、`modelBbox`（同内容别名）、`boundsSpace:"local-3d"`、`upAxis:"Y"`、`vertexCount`、`triangleCount`、`meshCount`、`primitiveCount`、`materialCount`、`materials`、`materialNames`、`animations`，可选 `warnings`。**不写 dataset `bbox`/`center_*`**（局部 3D 坐标不可混用 WGS84；数据集原值保持），不写 `srid`/`table_name`。日志 `ingest_three_model.completed`。
- **进度**：`5`（校验后）→ `15`（下载后）→ `20`（ZIP 解包前，仅 ZIP）→ `25`（解包/单文件就绪）→ `30`（入口定位后）→ `50`（解析统计后）→ `70`（产物暂存后）→ 上传 `75 + int(done*20/total)`（上限 95）→ `96`（上传校验后）→ 成功 100。取消检查覆盖校验后、下载后、解包后、入口定位后、解析后（核心逐批 `cancel_check`）、暂存后、上传前后。
- **限制/安全**：V7 起接受 `category=model_3d` 或旧 `three_model` 的直接重任务（`job.dataset_id==dataset.id`；其它类别拒绝；控制面按 `rawKey` 后缀分流独立模型），`meta.kind` 仍 `three_model`、新增 `modelFormat`；不转换/不压缩/不切片/不写数据库表；不保留也不改写资源（仅保存原文件）；FBX 仅 ASCII 7.x 与二进制 7000–10000（6000/旧版拒绝），不应用 Model/Deformer 变换；STL/PLY 无材质（`materialCount=0`），PLY 点云拒绝；GLB/GLTF 的 Draco/meshopt/sparse/非三角拒绝；纯内存解析，受文件/ZIP 限额与任务内存约束；大模型可能触发 OOM/超时（无 `TASK_TIMEOUT_SECONDS` 中断解析，靠取消检查）；单 `.gltf`/`.obj` 外部资源不在输入内（只保留单文件，外部引用的 buffer/贴图/MTL 不解析；`.gltf` 外部相对 buffer 被拒绝）；上传失败/重试覆盖 `three/{id}` 前缀，旧多余文件不自动清理；无新环境变量/桶。

### 5.16 `ingest_gravity_field`

- **定位（v1.6 增量；v1.7 起用户文案「重力数据」；重型，直接重任务）**：解析上传的静态或时变重力数据（`category=gravity_field`，资产名「重力数据」；静态/时变行为不变），输出标准化经纬度规则网格的逐历元 `frames/{index:04d}.f32`（小端 float32、行优先、北→南、经度升序）与 `manifest.json`，直接回写上传源数据集。`job.dataset_id == dataset.id`，`category=gravity_field`（`resolve_asset_kind` 已支持）；`params_json` 完全忽略；**不创建派生目标**，**不写 `center_*`**；回写 `artifact_key=gravity/{id}/manifest.json`、`srid=4326`、WGS84 `bbox`、`meta_json`、`status=ready`。
- **输入与格式**：`raw_key` 必须为 `gis-raw` 相对 Key（拒绝 URL/`/vsi*`/穿越等）；支持 `.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip`。ZIP 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`），格式优先级 **`.nc/.nc4` > `.tif/.tiff` > `.gfc/.shc` > `.csv` > `.json`**；不同格式并存时选最高优先级并 warning；同一格式多个文件时 CSV/JSON 可合并多历元，其余格式多文件报“不明确”；隐藏/`__MACOSX` 忽略。无预览 PNG（TASKS 标可选，未生成，前端直接消费 `.f32`）。
- **解析语义（`gravity_field_core.py`）**：
  - **NetCDF classic（CDF-1/2/5，纯 Python）**：读根组；按名称/`standard_name`/`units` 识别一维或可分离二维经纬度坐标；数据变量按名称优先级（`gravity_anomaly` > `gravity` > `anomaly` > `geoid` > `height` > `field` > `value` > `data` > `disturbance` > `undulation` > 其它）；支持 `(lat,lon)`、`(time,lat,lon)`、`(time,lev,lat,lon)` 及任意轴序（按维度名定位）；非时间额外维取索引 0 并 warning；`time` 维逐索引生成历元；应用 `_FillValue`/`missing_value`/默认填充、`valid_range`/min/max、`scale_factor`/`add_offset`；时间 `units="<unit> since <ref>"` 转 ISO-8601（非标准日历/缺单位保留数值字符串/None）；不支持 STREAMING 记录数、不读子组。
  - **NetCDF-4/HDF5（`.nc4` 或 HDF5 魔数）**：需可选依赖 `netCDF4>=1.7,<2`（镜像 1.7.6 + numpy 2.5.5），读根组并使用自动 mask/scale；缺失或解析失败给出明确中文错误；扩展名 `.nc4` 不决定路径，按魔数判定。
  - **GeoTIFF（`.tif/.tiff`，需 GDAL）**：`gdalinfo -json` 要求有 `geoTransform` 与 CRS；EPSG:4326 且北向上无旋转的源用 `gdal_translate -of ENVI -ot Float32 -co INTERLEAVE=BSQ`，其余用 `gdalwarp -t_srs EPSG:4326 -of ENVI -ot Float32 -co INTERLEAVE=BSQ -r bilinear`；ENVI BSQ 按波段读取，**每个波段一个历元**（`timeVarying=bandCount>1`）；波段描述为 ISO 日期作 `time`，否则 `label`；mask 所有源/输出 NoData 与 NaN/Inf；bbox 用输出栅格 `wgs84Extent`（像素边缘）；不保留比例/偏移等额外元数据。
  - **GFC/SHC（ICGEM 文本，静态球谐）**：读取头部直到 `end_of_head`（或首个数据行）；静态系数行 `gfc`/`model`/`shc` 或裸 `l m C S`；`gfct`/`trnd`/`acos`/`asin` 行校验后**忽略并 warning**（不合成时变球谐）；`norm` 支持 `fully_normalized`（默认）/`unnormalized`/`schmidt_semi_normalized`（换算为完全归一化）；默认合成 **181×91 全球 2° 网格**（经度 -180..180、纬度 90..-90，格点坐标），标准重力异常公式 `Δg = GM/R² · Σ_{l=2..L} (l-1) · Σ_m (C̄_lm cos mλ + S̄_lm sin mλ) · P̄_lm(sin φ)`，乘 `1e5` 转 mGal；默认 `GM=3.986004415e14`、`R=6378136.3`，头部缺失时用默认值并 warning；最大阶数上限 **120**（超出截断并 warning）；`max_degree<2`、无静态系数、`l>max_degree`、重复/非有限系数等报错；`l=0/1` 忽略；单位 mGal、`fieldType=quantity="gravity_anomaly"`、静态单历元。
  - **CSV**：两种规则网格形态：(a) 长表 `lon,lat,value`（可选 `time`/`epoch`、`z`/`depth` 层取最接近 0）；(b) 矩阵首行 `lat\lon,lon1,...`、首列纬度、单元格值（空/nan/NA/null→NaN）。支持 `#`/`%` 注释元数据（`unit`/`quantity`/`fieldType`/`time`/`label`）、带引号字段、`;`/Tab 分隔、无表头 3 列长表；经纬度必须严格单调等间距；重复点报错；缺失组合/单元格填 NaN 并 warning；多历元按 time 首次出现顺序输出。
  - **JSON**：支持 (1) `{grid:{width,height,bbox|lon,lat,...}, epochs:[{time,label,values|data}]}`（也允许顶层 `values` 单历元、顶层 `width`/`height`/`bbox`）；(2) `{lon:[...],lat:[...],values:[...]}`；(3) `{variables:{lon:...,lat:...,time:...,gravity:...}}`；(4) 记录列表或 `{records|points|rows:[{lon,lat,value,time?,...}]}`。`values` 可扁平 `width*height` 或嵌套 `[height][width]`；`grid` 可用 `bbox` 或 `lonMin/lonMax/latMin/latMax`；支持 `rowOrder`/`ordering`/`layout`（`north_to_south` 默认、`south_to_north`）与 `lonOrder`/`columnOrder`（`ascending` 默认、`descending`）翻转；也支持规则 `lon`/`lat` 数组代替 bbox；`null`→NaN；长度/结构不符报错。
- **输出与 manifest**：
  - 落盘 `output/gravity/manifest.json` + `frames/{index:04d}.f32`（每帧 `width*height*4` 字节，小端 float32，行优先、行北→南、经度升序；行内 NaN 表示无效/缺失）；一次 `upload_directory(settings.s3_gravity_bucket, "gravity/{id}", output/gravity, ...)` 上传（默认 `gis-cog`，前缀 `gravity/{id}`），上传后校验 bucket/prefix/文件数/Key 集合/总字节。`artifact_key=gravity/{id}/manifest.json`。
  - `manifest.json`（`schemaVersion:"1.0"`，必含）：`schemaVersion`、`kind:"gravity_field"`、`datasetId`、`generatedBy:"ingest_gravity_field"`、`sourceKey`、`sourceFormat`、`fieldType`、`quantity`、`unit`、`timeVarying`、`frameCount`、`framePattern:"frames/{index:04d}.f32"`、`dataType:"float32"`、`byteOrder:"little"`、`rowOrder:"north_to_south"`、`ordering:"north_to_south"`、`layout:"north_to_south"`、`lonOrder:"ascending"`、`columnOrder:"ascending"`、`rowMajor:true`、`grid`、`bbox:[west,south,east,north]`、`valueRange:{min,max}`、`validCount`、`epochs[]`、`artifactKey`；可选 `sourceContainer`、`sourceFile`、`metadata`、`warnings`。
  - `grid`：`width`、`height`、`bbox`、`lonMin`/`lonMax`/`latMin`/`latMax`、`rowOrder`/`ordering`/`layout:"north_to_south"`、`lonOrder`/`columnOrder:"ascending"`、`rowMajor:true`、`dataType:"float32"`、`byteOrder:"little"`、`frameBytes`（=width×height×4）、`regular:true`、`spacing:{lon,lat}`。
  - `epochs[i]`：`index`、`file`（`frames/0000.f32`）、`time`（ISO 或 null）、`label`、`valueRange`、`validCount`、`byteLength`。`timeVarying = len(epochs) > 1`。默认 `fieldType=quantity="gravity_anomaly"`、`unit="mGal"`。
  - `meta_json`（紧凑摘要）：`kind:"gravity_field"`、`generator:"ingest_gravity_field"`、`schemaVersion`、`datasetId`、`fieldType`、`quantity`、`unit`、`timeVarying`、`frameCount`、`framePattern`、`dataType`、`byteOrder`、`rowOrder`/`ordering`/`layout`、`lonOrder`/`columnOrder`、`rowMajor`、`grid`、`bbox`、`valueRange`、`validCount`、`epochs[]`（仅 `index/file/time/label/valueRange/validCount`，不含 `byteLength`）、`artifactKey`、`sourceKey`、`sourceFormat`、`fileCount`、`totalBytes`、`fileFormats:["json","f32"]`，可选 `sourceContainer`/`sourceFile`/`metadata`/`warnings`。
- **回写**：`DatasetUpdate(status="ready", artifact_key="gravity/{id}/manifest.json", srid=4326, bbox=<WGS84>, meta_json)`；**不写 `center_*`/`table_name`/`cog_key`**；不回写 raw 源。
- **进度**：`5`（校验后）→ `15`（下载后）→ `20`（ZIP 解包前）→ `25`（ZIP 解包后）→ `30`（解析开始前）→ `50`（解析完成）→ `70`（帧与 manifest 落盘）→ `85`（上传开始）→ `85 + int(done*10/total)`（逐文件，上限 95）→ `96`（上传校验后）→ 成功 100。取消检查覆盖校验后、下载后、解包后、解析前、解析中（核心循环回调）、编码/落盘逐帧、上传前后。日志 `ingest_gravity_field.completed`。
- **限制**：只读根组（不读 NetCDF 子组）；非规则/非经纬网格拒绝；无 HDF5 纯 Python（`.nc4` 依赖 `netCDF4`；缺失给出明确中文错误）；无预览图；GFC/SHC 仅静态（时变球谐行忽略并 warning）；GeoTIFF 需 GDAL 与地理配准，且输出固定 EPSG:4326；CSV/JSON 网格必须等间距（非等间距报错）；全部帧/解析数据在内存中构建并落盘（大网格/多历元受内存与磁盘限制，单帧 `width*height*4` 字节，多帧总字节见上传校验）；上传失败/重试覆盖 `gravity/{id}` 前缀，旧多余帧不自动清理；不写 `center_*`；受 `TASK_TIMEOUT_SECONDS` 仅约束 GDAL 子进程（纯 Python 解析靠取消检查）；`S3_GRAVITY_BUCKET` 可覆盖默认桶（见 10.7/11.2）。

### 5.17 `ingest_imagery_tiles`

- **定位（v1.8 增量，重型，直接重任务）**：把上传到 `gis-raw` 的**预切片栅格瓦片 ZIP** 直接入库——不切片、不重投影、不调用 GDAL、不经过 `prepare_source()`；校验后把瓦片按 XYZ 布局原字节上传到 `gis-cog` 的 `tiles/{datasetId}`，并直接回写**同一数据集**。要求 `resolve_asset_kind(dataset) == "imagery"`（其它类别在下载前失败）、`job.dataset_id == dataset.id`；`params_json` **完全忽略**（`{}` 或任意键均可）；不创建派生目标。控制面对上传 `imagery` 数据集的 `.zip` 自动分流到本算子，非 ZIP 仍走 `build_cog`。
- **输入与安全**：`raw_key` 必须在 `gis-raw`，是合法相对对象 Key（拒绝 URL、`/vsi*`、首尾空白、反斜杠/路径穿越等，`safe_suffix_from_key` 复核）；后缀必须恰好为 `.zip`（否则报“仅支持 .zip 预切片栅格瓦片包”）。ZIP 只从 `gis-raw` 只读下载到 `input/source.zip`；`zipfile.is_zipfile` 预检后经 `safe_extract_zip` 解到 `input/extracted/`（防 Zip Slip/绝对路径/符号链接/加密或特殊成员/重复路径/Zip Bomb）；**文件数 ≤ `MAX_ZIP_FILES`（默认 1000）、声明解压字节与实际写出字节 ≤ `MAX_EXTRACT_BYTES`（默认 1 GiB）**；空归档/损坏 ZIP 失败；解包目录不允许符号链接。隐藏路径段（以 `.` 开头）与 `__MACOSX` 不参与扫描（仍计入解压限额）。
- **布局**：非隐藏普通文件中，所有形如 `{z}/{x}/{y}.{ext}` 的成员都是瓦片候选（支持前导零，解析为整数后归一化，如 `09/001/0002.png` → `9/1/2.png`）；全部瓦片必须属于**唯一一个瓦片根目录**：根目录、单层/多层顶层包裹目录或 `tiles/` 子目录均可，但出现多个不同根前缀即报错。非瓦片形状的额外文件（`README`/HTML/预览图等）不参与上传；但形如 `{z}/{x}/{y}.{ext}` 而扩展名不在白名单的成员会被判为非法瓦片并报错。扩展名大小写不敏感、归一化为小写；仅支持 `png`/`webp`/`jpg`（**`.jpeg` 不支持**：瓦片成员 `.jpeg` 直接报错；元数据 `tileFormat:"jpeg"` 仅作为 jpg 的声明别名）。同一 ZIP 内只能有一种瓦片格式，混用即报错。`z` 取 `0..22`，`x`/`y` 必须落在 `0..2**z-1`，瓦片文件必须大于 0 字节；归一化后同 `(z,x,y,ext)` 重复报错。
- **可选元数据**（非必需）：从瓦片根目录逐级向上查找 `tilemapresource.xml` 与 `metadata.json`（最近者优先），两者可都不存在、也可同时存在；同时存在时以 `metadata.json` 优先，字段冲突（`tileScheme`/`bbox`）只追加 `warnings`。两者都限制为 ≤1 MiB；XML 拒绝 `DOCTYPE`/`ENTITY` 声明并须以 `TileMap` 为根；JSON 须为合法 UTF-8（可带 BOM）对象。
  - `tilemapresource.xml`（TMS 能力文档）：`SRS` 非空时仅接受 EPSG:3857/900913（或可识别为伪墨卡托）；WGS84（4326/4490/4258）或其它 SRS 明确报错。方向由 `Origin.y` 与原始 `BoundingBox` 的 `miny`/`maxy` 比较推断（靠南 → `tms`、靠北 → `xyz`），否则看 `tilemapservice` 是否含 `tms`，无线索时默认 `tms`。`TileFormat` 的 `extension` 或 `mime-type`、宽高以及 `tilesets/tileset@order` 仅作提示。
  - `metadata.json`：兼容 TileJSON 风格与自定义字段——`tileScheme`/`tile_scheme`/`scheme`（`xyz`/`osm`/`slippy`/`google` → `xyz`，`tms` → `tms`，其它值报错）、`tileFormat`/`tile_format`/`format`（未知值 warning 并忽略）、`minZoom`/`minzoom`/`min_zoom`、`maxZoom`/`maxzoom`/`max_zoom`、`tileSize`/`tile_size`、`wgs84Bounds`/`wgs84_bounds`、`bounds`、`bbox`。`minZoom > maxZoom`、zoom 超出 0–22、`tileSize` 非正整数或 >4096 等直接报错；元数据声明的格式/zoom/tileSize 与实际不符只记 warning，**实际瓦片优先**。
- **bbox 来源与单位**：`metadata.json` 中 `wgs84Bounds` > `bounds` > `bbox` 优先，`tilemapresource.xml.BoundingBox` 亦可用；前两者明确按 WGS84 度校验。XML 的 `BoundingBox` 与 JSON 的 `bbox` 按数值量级识别单位：任一 `|x| > 180` 或 `|y| > 90` 视为 **Web Mercator 米**，用 EPSG:3857 半世界 `20037508.342789244` 与 `atan(sinh(y/6378137))` 转为 WGS84（并校验顺序、范围与墨卡托边界）；否则按 WGS84 度校验（min≤max、经度 ±180、纬度 ±90）。无任何可用元数据 bbox 时，按全部实际瓦片（TMS 源先翻转 y）在各自 zoom 的 XYZ 范围反算 WGS84 并取并集；`meta.bboxSource` 记录 `metadata.json`/`tilemapresource.xml`/`tiles`。回写与 `meta` 的 `bbox` 均为 `[west,south,east,north]` WGS84。
- **TMS → XYZ 归一化**：源包方向为 `tms` 时，逐瓦片翻转 Y：`y_xyz = 2**z - 1 - y_tms`，再写入暂存目录/上传；源包为 `xyz` 时保持 `y`。产物始终为 Slippy Map XYZ（`y=0` 在北），`gis-map-server` 的 `/tiles/{slug}/{z}/{x}/{y}.{ext}` 直出无需感知 TMS。`meta.tileScheme` 记录**源包**方向（`"xyz"` 或 `"tms"`，缺省 `xyz`）；`meta.artifactTileScheme` 恒为 `"xyz"`；TMS 源时 `meta.tmsNormalized = true`。`tilemapresource.xml`/`metadata.json` 不上传。
- **上传与产物**：校验通过的瓦片写入暂存目录 `output/tiles/{z}/{x}/{y}.{ext}`（XYZ、小写扩展名、仅保留合法瓦片）；调用 `ctx.storage.upload_directory(settings.s3_cog_bucket, "tiles/{datasetId}", staging_dir)` 一次上传到 `gis-cog`。产物 Key 为 `tiles/{datasetId}/{z}/{x}/{y}.{ext}`；`Content-Type` 由 `upload_directory` 按扩展名设置：`.png → image/png`、`.webp → image/webp`、`.jpg → image/jpeg`。上传后严格校验 `bucket`/`prefix`/`file_count`/`total_bytes` 与完整 `uploaded_keys` 集合（恰为全部瓦片，无缺失/多余）；失败已上传对象不回滚，重试覆盖同前缀。
- **回写与 `meta_json`**（`DatasetUpdate`，回写上传源数据集）：`status="ready"`、`artifact_key="tiles/{datasetId}"`（无尾斜杠）、`srid=3857`、WGS84 `bbox`、`meta_json`；**不写 `center_lng/lat/alt`、`table_name`、`cog_key`、`source_dataset_id`**（控制面可按 bbox 定位）。`meta` 字段：`kind:"imagery_tiles"`、`generator:"ingest_imagery_tiles"`、`sourceType:"pre_tiled_zip"`、`tileFormat`（`png|webp|jpg`）、`tileScheme`（源方向）、`artifactTileScheme:"xyz"`、`minZoom`、`maxZoom`、`tileCount`、`tilesPerZoom`（字符串 zoom 键、升序）、`tilePathTemplate:"tiles/{id}/{z}/{x}/{y}.{ext}"`、`tileUrlTemplate:"{z}/{x}/{y}.{ext}"`、`artifactKey`/`artifactPrefix`/`tilesPrefix`（均 `tiles/{id}`）、`sourceKey`、`bbox`/`wgs84Bounds`、`bboxSource`、`fileCount`、`totalBytes`；元数据声明时带 `tileSize`；TMS 源带 `tmsNormalized:true`；有提示时带 `warnings`。`minZoom`/`maxZoom`/`tileCount`/`tilesPerZoom` 一律按实际瓦片统计。
- **进度**：`5`（校验后）→ `15`（下载后）→ `20`（解包前）→ `25`（解包后）→ `30`（布局/元数据校验后）→ `50`（暂存前）→ `70`（暂存完成）→ 逐文件上传 `min(95, 75 + int(done*20/total))` → `96`（上传校验后）→ 成功由 Repository 统一置 `100`。取消检查覆盖校验后、下载后、解包前后、元数据/暂存每个瓦片、上传前后；`UploadCanceledError` 与取消标志归一为 `TaskCanceledError`，取消后绝不返回 `ready`。
- **限制/注意**：只做预切片包校验与入库，不做切片、重投影、重采样、按 bbox 过滤或补瓦片；单包单格式、单瓦片根目录；`.jpeg` 不支持，仅 `png/webp/jpg`；XML/JSON 元数据只是可选提示（bbox/方向等），缺失也能成功；TMS 是唯一方向归一化，其他方案声明会被拒绝。ZIP 限额只约束解压，不限制暂存/上传后的磁盘占用（`input` ZIP + 解压 + `output/tiles` 暂存约 2–3 倍瓦片体积，需预留 work 空间）。纯标准库，无 GDAL/子进程、无新环境变量/桶；不清理 `tiles/{id}` 下旧多余瓦片；重试覆盖同前缀。日志 `ingest_imagery_tiles.completed`。

### 5.18 `ingest_terrain_tiles`

- **定位（v1.8 增量，重型，直接重任务）**：把 `gis-raw` 中的**预切片地形瓦片 ZIP**（Quantized-Mesh 或 Terrain-RGB）直接入库——不生成切片、不调用 GDAL、不经过 `prepare_source()`；校验后把 `layer.json` 原字节与瓦片上传到 `gis-terrain` 的 `terrain/{datasetId}`，并直接回写**同一数据集**。要求 `resolve_asset_kind(dataset) == "terrain"`、`job.dataset_id == dataset.id`；`params_json` **完全忽略**；不创建派生目标。控制面对上传 `terrain` 数据集的 `.zip` 自动分流到本算子，非 ZIP 仍走 `build_terrain`。
- **输入与安全**：`raw_key` 必须是 `gis-raw` 内合法相对 Key（拒绝 URL、`/vsi*`、首尾空白、反斜杠/穿越等），后缀必须恰好为 `.zip`。ZIP 只读下载到 `input/source.zip`，经 `safe_extract_zip` 解到 `input/extracted/`（Zip Slip/符号链接/特殊成员/加密/重复路径/Zip Bomb 均由库拦截）；**文件数 ≤ `MAX_ZIP_FILES`（默认 1000）、声明/实际解压字节 ≤ `MAX_EXTRACT_BYTES`（默认 1 GiB）**；空/损坏 ZIP 失败。解包目录不允许符号链接或非普通文件；隐藏路径段（以 `.` 开头）与 `__MACOSX` 不参与扫描与上传（仍计入解压限额）。
- **布局**：递归扫描非隐藏普通文件，按文件名查找**唯一** `layer.json`；缺失或存在多个候选均报错。`layer.json` 必须与全部瓦片**同级**（都在 `layer.json` 所在目录）：瓦片形如 `{z}/{x}/{y}.{ext}`，支持根目录或任意层数统一顶层目录包裹；瓦片在其它目录、与 `layer.json` 不同级即报错。`z/x/y` 必须是规范 ASCII 十进制非负整数（**不允许前导零**），`0 <= z <= 22`、`0 <= x,y < 2**z`，每个瓦片必须大于 0 字节；归一化后重复报错。保持原始 `y` 坐标与 `scheme`，**不做 TMS↔XYZ 翻转**（由 `layer.json` 声明方向、Cesium 等消费方按 layer.json 解析）。非瓦片形状的额外文件（`README`、HTML、MapML、`*.aux.xml`、预览图等）不参与上传；但形如 `{z}/{x}/{y}.{ext}` 的成员若扩展名不在白名单会明确报错。
- **两种地形格式**（同一包只能一种；不得混用 `.terrain` 与 `.png/.webp`，也不得混用 `.png` 与 `.webp`）：
  - **Quantized-Mesh**：瓦片扩展名必须全为 `.terrain`，字节原样上传（不解压、不改写）；gzip 魔数（`1f 8b`）开头的 `.terrain` 由 `upload_directory` 自动设置 `Content-Encoding: gzip`，`Content-Type` 为 `application/vnd.quantized-mesh`；非 gzip 的 `.terrain` 不设该头。`meta.terrainFormat="quantized-mesh"`、`tileFormat="terrain"`。
  - **Terrain-RGB**：瓦片扩展名必须全为 `.png` 或全为 `.webp`；`meta.terrainFormat="terrain-rgb"`、`tileFormat="png"|"webp"`。`.jpg`/`.jpeg`/`.gif` 等其它扩展名出现在 `{z}/{x}/{y}.{ext}` 路径中一律显式报错，不静默忽略或上传。
- **`layer.json` 校验**：必须为 1..1 MiB（>1 MiB 或空文件报错）、UTF-8（允许 UTF-8 BOM）JSON 对象；`bounds` **必填**且只能为 4 个有限数值（非 bool、无 NaN/Inf、非字符串）`[west,south,east,north]`，满足 `-180 <= west < east <= 180`、`-90 <= south < north <= 90`（允许 `[-180,-90,180,90]` 全局范围；反序/零宽报错）。`format` 可省略（按实际瓦片推断）；声明时仅接受 `quantized-mesh-1.0`/`quantized-mesh`/`quantized_mesh` 或 `terrain-rgb`/`terrain_rgb`/`mapbox-terrain-rgb`，未知或与实际瓦片矛盾报错。`encoding` 可选：Terrain-RGB 仅接受 `mapbox-terrain-rgb`/`terrain-rgb`；Quantized-Mesh 仅接受省略或 `quantized-mesh`/`quantized-mesh-1.0`；矛盾或未知报错。`minzoom`/`maxzoom`/`tiles`/`scheme` 可选：`minzoom`/`maxzoom` 与实际不符或类型非法、`tiles` 声明的扩展名与实际不符时仅记 `warnings`；`scheme` 仅接受 `xyz`/`tms`，非法值仅 warning 并忽略（`meta.tileScheme` 仅在声明合法时出现）。`minZoom`/`maxZoom`/`tileCount`/`tilesPerZoom` 只按实际文件统计，不信任元数据声明。
- **上传与产物**：`layer.json` 原字节写入暂存目录 `output/terrain/layer.json`，合法瓦片按规范相对路径 `{z}/{x}/{y}.{ext}`（扩展名小写、去掉包裹目录）复制到 `output/terrain/`；调用 `ctx.storage.upload_directory(settings.s3_terrain_bucket, "terrain/{datasetId}", staging_dir)` 上传到 `gis-terrain`（默认）。产物 Key：`terrain/{datasetId}/layer.json` 与 `terrain/{datasetId}/{z}/{x}/{y}.{ext}`；不写 `gis-raw`/`gis-cog`/`gis-models`。上传后严格校验 `bucket`/`prefix`/`file_count`/`total_bytes`/完整 Key 集合（恰为 `layer.json` + 全部瓦片）；任何不一致失败；重试覆盖同前缀，旧多余对象不回滚/不自动清理。
- **回写与 `meta_json`**（`DatasetUpdate`，回写上传源数据集）：`status="ready"`、`artifact_key="terrain/{datasetId}"`（无尾斜杠）、`srid=4326`、`bbox=layer.json.bounds`（WGS84）、`center_lng=(west+east)/2`、`center_lat=(south+north)/2`、`meta_json`；**不写 `center_alt`、`table_name`、`cog_key`、`source_dataset_id`**。`meta` 字段：`kind:"terrain_tiles"`、`generator:"ingest_terrain_tiles"`、`datasetId`、`sourceType:"pre_tiled_zip"`、`sourceKey`、`terrainFormat`（`quantized-mesh|terrain-rgb`）、`tileFormat`（`terrain|png|webp`）、`minZoom`、`maxZoom`、`tileCount`、`tilesPerZoom`（字符串 zoom 键）、`tileUrlTemplate:"{z}/{x}/{y}.{ext}"`、`layerJsonKey:"terrain/{id}/layer.json"`、`artifactKey`/`artifactPrefix`（`terrain/{id}`）、`bbox`/`wgs84Bounds`（=bounds）、`fileCount`（`layer.json` + 瓦片数）、`totalBytes`；可选 `tileScheme`（仅 `layer.json` 声明合法时）、`warnings`。
- **进度**：`5`（校验后）→ `15`（下载后）→ `20`（解包前）→ `25`（解包后）→ `30`（布局/元数据校验后）→ `50`（复制落盘后）→ `70`（落盘完成）→ 逐文件上传 `max(85, min(95, 85 + int(done*10/total)))`（`85..95`）→ `96`（上传校验后）→ 成功由 Repository 统一置 `100`。取消检查覆盖校验后、下载后、解包前后、扫描/复制逐文件、上传前后与 `96` 回调后；`UploadCanceledError` 与取消标志统一归一为 `TaskCanceledError`，取消后绝不返回 `ready`。
- **限制/注意**：`layer.json` 是唯一布局锚点，必须与全部瓦片同级；只支持上述两种预切片地形格式，不解析/校验 `.terrain` 内容、不校验 Terrain-RGB 像素编码，也不反算 bbox（直接用 `layer.json.bounds`）；不改写 `.terrain`，gzip 由上传层按魔数自动加 `Content-Encoding: gzip`；保持源 `y`/`scheme`，不做 TMS 翻转。纯标准库、无 GDAL/子进程、无新环境变量/桶；`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 只约束解压，ZIP + 解压 + `output/terrain` 暂存约 2–3 倍瓦片体积需计入 work 磁盘；不清理 `terrain/{id}` 旧多余瓦片。日志 `ingest_terrain_tiles.completed`。

### 5.19 进度阶段

进度是 `gis_jobs.progress` 的整数（0–100）。抢占时重置为 0；算子回调值被钳制到 0–100 且**同一次尝试内只增不减**（见 [7.4](#74-续租与进度)）；成功回写置 100；失败/停机释放回 `pending` 时归零。下表为各阶段 `ctx.report_progress()` 的值：

| 阶段 | 公共准备 | `probe`（栅格） | `probe`（矢量） | `ingest_vector` | `build_cog` |
| --- | --- | --- | --- | --- | --- |
| 开始下载 | 8 | – | – | – | – |
| 下载完成 | 15 | – | – | – | – |
| 开始解压（仅 ZIP） | 20 | – | – | – | – |
| 解压完成（仅 ZIP） | 30 | – | – | – | – |
| 源文件定位完成 | 35 | – | – | – | – |
| 读取源元数据前 | – | 45 | 45 | 40 | 40 |
| 源元数据读取后 | – | 75（`gdalinfo` 后） | 65（`ogrinfo` 后） | – | – |
| 重投影 bbox 前（仅非 4326 矢量） | – | – | 75 | – | – |
| warp 前 / 后 | – | – | – | – | 50 / 70（无需 warp 时 65） |
| 开始 / 完成 `gdal_translate` | – | – | – | – | 72 / 80 |
| 开始 / 完成 `ogr2ogr` | – | – | – | 50 / 85 | – |
| 读取最终元数据/PostGIS 表后 | – | 95 | 95 | 95 | 88（`gdalinfo` 后） |
| 上传 COG 后 | – | – | – | – | 96 |
| 成功回写 | 100（Repository 统一置位） | | | | |

说明：非 ZIP 输入直接从 15 跳到 35；ZIP 输入按 8 → 15 → 20 → 30 → 35 推进。上表是代码中显式上报的检查点，不是按耗时估算的连续进度；下载/解压/单个 GDAL 命令期间进度会停留在上一个值。每个 GDAL 命令还受 `TASK_TIMEOUT_SECONDS`（默认 1800 秒，**按单条命令计**，不是整任务总时长）与取消信号约束。

新增算子的检查点（`probe` 的 terrain/model 分支不走上表的 45/65/75 路径）：

| 算子/分支 | 进度检查点（`ctx.report_progress` 的值；成功最终由 Repository 置 100） |
| --- | --- |
| `probe` 地形 | 公共准备 8/15/35（ZIP 另 20/30）→ 42（`gdalinfo -stats` 前）→ 70（后）→ 95（统计/元数据完成后）。 |
| `probe` 3D 模型 | 模型下载 8/15（ZIP 另 20/30）→ 45（下载/解包后）→ 95（校验、包围体/定位解析后）。 |
| `build_terrain` | 公共准备 8/15/35（ZIP 另 20/30）→ 36 → 38 → 40 → 50 → 56 → 60 → 逐瓦片 `60 + int(22 * written / total)` → 82 → 上传 `82 + int(14 * done / total)`（上限 96）→ 96（上传校验后）。 |
| `package_3dtiles` | 下载 8/15（ZIP 另 20/30）→ 42（检查/封装后）→ 50（上传前）→ 上传 `50 + int(44 * done / total)`（上限 94）→ 96（上传后）。 |
| `extrude_3dtiles` | 5（参数/目标/源表名校验后）→ 12（导出源要素前）→ 20（要素读取/原点确定后）→ 78（白模网格构建后）→ 上传 `min(96, 78 + int(done * 18 / total))` → 97（上传结果校验后）→ 成功 100。不经过公共准备 8/15/35，也不调用 GDAL。 |
| `build_imagery_tiles` | 4（参数/目标校验后）→ 14（下载后）→ 20（bbox 后）→ 24（`gdal2tiles` 前）→ 75（`gdal2tiles` 后）；回退 `gdalwarp` 为 `24 + int(processed * 54 / total)`（上限 78）→ 80（瓦片收集后）→ 上传 `min(96, 80 + int(done * 16 / total))` → 97（上传校验后）。不经公共准备 8/15/35。 |
| `convert_model_3d` | 5 → 15（下载后）→ 20（ZIP 解包前，仅 ZIP）→ 25（源文件就绪）→ 30（源检查后）→ 35（解析开始）→ 3D Tiles 逐瓦片 `38 + int(index * 16 / total)` → 58（解析后）→ 64（旋转/缩放后）→ 68（序列化后）→ 70（产物落盘）→ 上传 `75 + int(done * 20 / total)`（上限 95）→ 96（上传校验后）。复制路径在复制时上报 60。 |
| `ingest_three_model` | 5（校验后）→ 15（下载后）→ 20（ZIP 解包前，仅 ZIP）→ 25（解包/单文件就绪）→ 30（入口定位后）→ 50（解析统计后）→ 70（产物暂存后）→ 上传 `75 + int(done * 20 / total)`（上限 95）→ 96（上传校验后）。 |
| `ingest_gravity_field` | 5（校验后）→ 15（下载后）→ 20（ZIP 解包前，仅 ZIP）→ 25（解包后）→ 30（解析开始前）→ 50（解析完成）→ 70（帧与 manifest 落盘）→ 85（上传开始）→ 逐文件 `85 + int(done * 10 / total)`（上限 95）→ 96（上传校验后）。 |
| `ingest_imagery_tiles` | 5（校验后）→ 15（下载后）→ 20（解包前）→ 25（解包后）→ 30（布局/元数据校验后）→ 50（暂存前）→ 70（暂存完成）→ 逐文件 `min(95, 75 + int(done * 20 / total))` → 96（上传校验后）→ 成功 100。 |
| `ingest_terrain_tiles` | 5（校验后）→ 15（下载后）→ 20（解包前）→ 25（解包后）→ 30（布局/元数据校验后）→ 50（复制落盘后）→ 70（落盘完成）→ 逐文件 `max(85, min(95, 85 + int(done * 10 / total)))` → 96（上传校验后）→ 成功 100。 |
| `build_geology_model` | 5（校验/参数后）→ 15（下载后）→ 20/25（ZIP 解包前后，仅 ZIP）→ 35（表解析后）→ 50（质检/坐标归一后）→ 70（产物暂存后）→ 上传 `75 + int(done * 20 / total)`（上限 95；上传开始前另报 75）→ 96（上传校验后）→ 成功 100。 |
| `reproject` 矢量 | 5 → 10（导出前）→ 35（导入前）→ 70（导入后）→ 92（bbox/目标元数据后）→ 成功 100。 |
| `reproject` 影像 | 5 → 8（读 COG 前）或 12（下载 raw 前）→ 20（下载后）→ 55（warp 后）→ 65（开始 COG 转换前）→ 78（COG 后）→ 86（最终 `gdalinfo`/COG 校验后）→ 95（上传后）→ 成功 100。 |
| `simplify` | 5 → 20 → 40（源表存在检查后）→ 75（抽稀+索引后）→ 90（读取目标元数据后）→ 95 → 成功 100。 |
| `contour` | 5 → 15（DEM 下载后）→ 30（ZIP 解包后/单文件就绪）→ 50（`gdal_contour`+非空/`ogrinfo` 检查后）→ 75（导入后）→ 85（目标元数据后）→ 94 → 成功 100。 |
| `clip` 矢量 | 5 → 源表已存在：20 → 45 → 58（导入前）→ 86（导入后）→ 94；源 raw：公共准备 8/15/35（ZIP 另 20/30）→ 38 → 42 → 50 → 58 → 86 → 94。 |
| `clip` 栅格 | 5 → 源 COG：15 → 35；源 raw：公共准备 8/15/35（ZIP 另 20/30）→ 45 → 65（warp 后）→ 72 → 80（COG 后）→ 88（最终 `gdalinfo` 后）→ 96（上传后）。 |
| `buffer` | 5 → 表已存在：30；表不存在：公共准备 8/15/35（ZIP 另 20/30）→ 38 → 42 → 50 → 55（缓冲前）→ 85（缓冲后）→ 94（读元数据后）。 |

说明：`clip`/`extrude_3dtiles`/`convert_model_3d` 的 5、`build_imagery_tiles` 的 4 在参数解析并分派后上报（非法参数会在上报前进失败）；`build_terrain`/`package_3dtiles`/`extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d` 的目录上传进度按完成文件数映射，因此多文件上传会呈现较平滑的进度；`S3_UPLOAD_CONCURRENCY` 只影响并发、不改变进度口径。`probe` 的未知类别兜底分支走影像/矢量原有检查点。

### 5.20 成功回写与失败语义

- 成功回写仅发生在 `JobProcessor` 调用 `PostgresRepository.complete_job_success()` 时：在**同一事务**内校验任务所有权（`status=running AND worker_id=? AND retry_count=?`），置 `gis_jobs.status='succeeded'`、`progress=100`、清空 `error_message`/`lease_until`，并更新 `gis_datasets`；任一数据集字段不合法或数据集不存在都会回滚整个事务并抛错，随后按失败处理。
- `DatasetUpdate` 字段（`None` 表示不改）：`status`（`processing|ready|failed`）、`table_name`（必须精确等于 `gis_data.layer_{dataset_id}`）、`cog_key`（只允许 `cog/{dataset_id}.tif`）、`artifact_key`（只允许 `cog/{dataset_id}.tif`、`terrain/{dataset_id}`、`models/{dataset_id}/tileset.json`、`models/{dataset_id}/model.{glb,gltf,obj}`、`tiles/{dataset_id}`、`gravity/{dataset_id}/manifest.json`、`geology/{dataset_id}`，以及**任意安全** `three/{dataset_id}/...`——非空、无 `..` 段/反斜杠，入口 Key 精确为 `three/{dataset_id}/{entryFile}`）、`srid`（正整数）、`bbox`（4 个有限数值且 `minx<=maxx, miny<=maxy`）、`center_lng`（-180..180）、`center_lat`（-90..90）、`center_alt`（有限数值）、`meta_json`（JSON 对象，顶层 `||` 合并）。`cog_key` 与 `artifact_key` 同时给出时必须一致；最终都写入探测到的成品列（旧契约 `cog_key`，统一目录 `artifact_key`）。`center_*` 仅在表存在对应列时写入（不存在则**静默跳过**，不写 `meta_json`、不报错）。算子无法通过当前 `DatasetUpdate` 写入任意其他 Key/列。
- `extrude_3dtiles` 同样通过该白名单写回：只写**派生目标数据集**的 `artifact_key="models/{targetDatasetId}/tileset.json"`、`bbox`、`center_lng/lat`、`center_alt`、`status=ready` 与 `meta_json`；不写 `table_name`/`srid`/`source_dataset_id`，也不修改源矢量数据集/源表（见 [5.9](#59-extrude_3dtiles)）。
- `build_imagery_tiles` 写回**派生目标影像数据集**：`artifact_key="tiles/{targetDatasetId}"`、`bbox`、`status=ready`、`meta_json`；**不写 `center_*`/`srid`/`table_name`/`cog_key`**，源影像数据集不改（见 [5.10](#510-build_imagery_tiles)）。
- `convert_model_3d` 写回**派生目标 `model_3d` 数据集**：`artifact_key` 为 `models/{targetDatasetId}/model.{glb,gltf,obj}` 或 `models/{targetDatasetId}/tileset.json`、`bbox`、`center_lng/lat/alt`（按源定位/默认规则，可为空）、`status=ready`、`meta_json`；不写 `table_name`/`srid`/`source_dataset_id`，源模型数据集不改（见 [5.11](#511-convert_model_3d)）。
- `reproject` 写回**派生目标**：矢量写 `table_name`、`srid=targetSrid`、WGS84 `bbox`、`status=ready`、`meta_json`（无 artifact）；影像写 `cog_key=artifact_key=cog/{targetId}.tif`、`srid=targetSrid`、WGS84 `bbox`、`status=ready`、`meta_json`；均不写 `center_*`/`source_dataset_id`，源数据集/源表只读（见 [5.12](#512-reproject)）。
- `simplify` 写回**派生 `vector` 目标**：`table_name`、`srid=4326`、目标表 WGS84 `bbox`、`status=ready`、`meta_json`；不写 artifact/center/`source_dataset_id`，源表与源数据集只读（见 [5.13](#513-simplify)）。
- `contour` 写回**派生 `vector` 目标**：`table_name`、`srid=4326`、目标表 WGS84 `bbox`、`status=ready`、`meta_json`；不写 artifact/center/`source_dataset_id`，源 DEM 与源数据集只读（见 [5.14](#514-contour)）。
- `ingest_three_model` 写回**上传源数据集自身**：`artifact_key=three/{datasetId}/{entryFile}`、`status=ready`、`meta_json`；**不写 dataset `bbox`/`center_*`/`srid`/`table_name`**，局部三维 `bbox`/`modelBbox` 仅在 meta；源 raw 只读（见 [5.15](#515-ingest_three_model)）。
- `ingest_gravity_field` 写回**上传源数据集自身**：`artifact_key=gravity/{datasetId}/manifest.json`、`srid=4326`、WGS84 `bbox`、`status=ready`、`meta_json`；**不写 `center_*`/`table_name`/`cog_key`**，源 raw 只读（见 [5.16](#516-ingest_gravity_field)）。
- `ingest_imagery_tiles` 写回**上传源数据集自身**：`artifact_key=tiles/{datasetId}`、`srid=3857`、WGS84 `bbox`、`status=ready`、`meta_json`；**不写 `center_*`/`table_name`/`cog_key`/`source_dataset_id`**，源 raw 只读（见 [5.17](#517-ingest_imagery_tiles)）。
- `ingest_terrain_tiles` 写回**上传源数据集自身**：`artifact_key=terrain/{datasetId}`、`srid=4326`、WGS84 `bbox=layer.json.bounds`、`center_lng`/`center_lat`（bounds 中点）、`status=ready`、`meta_json`；**不写 `center_alt`/`table_name`/`cog_key`/`source_dataset_id`**，源 raw 只读（见 [5.18](#518-ingest_terrain_tiles)）。
- `build_geology_model` 写回**上传源数据集自身**：`artifact_key=geology/{datasetId}`、`srid=4326`、模型 WGS84 `bbox`、`center_lng/lat/alt`=地理锚点 `origin`、`status=ready`、`meta_json`；**不写 `table_name`/`cog_key`/`source_dataset_id`**，源 raw 只读（见 [5.21](#521-build_geology_modelv19)）。
- `simplify` 的 `table_name` 目标表在 `simplify_vector_table()` 中创建后，后续元数据读取/取消若失败，目标表可能残留（重试 DROP 重建）；`reproject` 矢量 `ogr2ogr -overwrite` 会重建目标表，同样在失败时可能留下部分结果。`contour`/`ingest_*` 不会创建空表/派生空数据集；失败时由 Worker 置任务/数据集 failed。
- 算子抛出的任何异常（含未知 `job_type`、GDAL 非零退出、超时、下载/上传失败、ZIP 安全拒绝、DB 回写失败）都会进入 `_record_failure`：`error_message` 形如 `异常类型: 摘要`，最终截断到 `ERROR_MESSAGE_MAX_LENGTH`（默认 2000 字符）。
- 失败时：若本次 `attempt < MAX_RETRIES`，任务回 `pending`、`worker_id/lease_until` 清空、`progress=0`；若 `attempt >= MAX_RETRIES`，任务与数据集都置 `failed`，保留最后进度与截断后的错误信息。RabbitMQ 模式下“最终失败”还会使消息进入 DLQ；PG 模式没有消息/DLQ。

### 5.21 `build_geology_model`（v1.9）

- **定位（v1.9 增量，重型，直接重任务）**：把上传到 `gis-raw` 的钻孔数据（`category=geology`）经质检、坐标归一、插值与网格构建，输出三维地质模型到 `gis-models` 的 `geology/{datasetId}` 并直接回写**同一数据集**。要求 `resolve_asset_kind(dataset)=="geology"`、`job.dataset_id==dataset.id`；不创建派生目标。纯标准库实现（`geology_input.py`/`geology_crs.py`/`geology_interp.py`/`geology_mesh.py`/`geology_core.py`），**不调用 GDAL/外部子进程、不访问配色表**；`schemeId` 仅透传到产物参数。
- **参数**（`params_json` 必须为对象）：`srid` **必填**，显式声明源坐标系，支持 EPSG:4326/4490/4610/4214/4269/4258、3857、WGS84 UTM 326xx/327xx、CGCS2000 高斯-克吕格 4491–4554；`interpolation` 可选 `kriging`（默认）/`rbf`/`idw`；`gridSize` 默认 `100`（Worker 校验 2..500；控制面 10..500）；`bufferRatio` 默认 `0.1`（0..1，各轴外扩比例）；`schemeId` 可选，仅透传。非法/缺失 `srid` 在下载前失败。
- **输入与安全**：`raw_key` 仅接受 `gis-raw` 相对 Key（拒绝 URL/`/vsi*`/盘符/冒号/穿越/反斜杠等），后缀仅 `.zip`/`.csv`/`.xlsx`。ZIP 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`，防 Zip Slip/符号链接/Zip Bomb），支持双表 `collar.csv` + `strata.csv`（可带顶层包裹目录）、ZIP 内 XLSX，以及直接的双 Sheet XLSX 或规范单表 CSV/XLSX；XLSX 的 OOXML 解包另有成员数/声明与实际字节/单元格展开等限额。隐藏文件/`__MACOSX` 忽略。`.csv` 支持 UTF-8 BOM/UTF-8/GB18030/UTF-16 BOM 与逗号/制表符/分号分隔；表头 camelCase/snake_case/大小写不敏感。
- **质检与坐标**：`collar.hole_id` 唯一、分层外键完整、`layer_seq` 孔内唯一正整数、`0 <= top_depth < bottom_depth <= total_depth` 且相邻层不重叠；缺芯（孔口/层间/孔底）输出 `warnings[]` 不阻断；无任何分层的钻孔输出 Warning、保留在 `boreholes.json`/`boreholeCount` 但不参与插值（`modeledBoreholeCount` 记录参与建模孔数）；至少 3 个非共线建模钻孔；跨孔同 `stratum_code` 的 `stratum_name`/非空 `lithology_code` 必须一致；缺失地层在对应孔处厚度归零、缺芯间隙由下伏层吸收。坐标由 `params.srid` 显式转换，地理坐标系按经纬度直通、不做基准面 Helmert 变换；以全部孔口质心为 `origin` 建立局部 ENU（Up=高程−origin.alt）与 glTF `+X=East,+Y=Up,-Z=North`。
- **建模与产物**：层序按孔内 `layer_seq` 建立先序并拓扑排序（跨孔成环拒绝），逐孔推导 `n+1` 个层序界面并对建模孔采样，`kriging`（普通克里金 + 自动指数协方差，默认）/`rbf`（薄板样条/仿射多项式）/`idw` 插值；插值后逐格点约束防穿插。仅上传 `gis-models` 的 `geology/{datasetId}/`：
  - `manifest.json`（`name`、`origin`、WGS84 `bbox`/`bboxWgs84`、ENU `enuBbox`、glTF `bboxEnu`/`gltfBbox`/`localBbox`、`elevationRange`、有序 `strata[]`、建模参数、`grid`/`surfaces`、`warnings[]` 等）；
  - `boreholes.json`（全部钻孔的 WGS84 + ENU + glTF 坐标、分层明细、`survey: []`、`dip:-90`、边界深度等）；
  - `model.glb`（按地层具名节点整合的封闭实体总模型，相邻地层共面位置但各自封闭）；
  - `strata/{index}_{stratumCode}.glb`（逐地层独立封闭实体，顶/底面与侧面 UV 为米制）；
  - `surfaces.bin`（小端 Float32 行优先，形状 `[stratumCount, 2, gridSize, gridSize]`，维度 1 为 `[top,bottom]` 绝对高程；行北→南、列西→东）。
  上传 `upload_directory(settings.s3_models_bucket, "geology/{datasetId}", output/geology)` 后严格校验 bucket/prefix/文件数/总字节/完整 Key 集合；`artifact_key="geology/{datasetId}"`（无尾斜杠）。
- **回写与 `meta_json`**：`DatasetUpdate(status="ready", artifact_key="geology/{datasetId}", srid=4326, bbox=模型 WGS84 范围, center_lng/lat/alt=origin, meta_json)`；`meta` 含 `boreholeCount`/`holeCount`、`modeledBoreholeCount`、`stratumCount`/`strataCount`/`layerCount`、`interpolation`/`parameters`、`schemeId`、`warnings`、`origin`、`elevationRange`、`manifestKey`/`modelGlb`/`boreholesFile`/`surfacesFile`、`fileCount`、`totalBytes`、`artifactKey` 等（`bbox` 为插值模型范围，`boreholeBbox` 另列全部孔口范围）。不写 `table_name`/`cog_key`；不访问 `public`/`gis-styles`/配色表。
- **进度**：`5`（校验/参数后）→ `15`（下载后）→ `20`（ZIP 解包前，仅 ZIP）→ `25`（ZIP 解包后）→ `35`（表解析后）→ `50`（质检/坐标归一后）→ `70`（产物暂存后）→ 上传 `75 + int(done*20/total)`（上限 `95`）→ `96`（上传校验后）→ 成功 100。取消检查覆盖校验后、下载后、解包、解析/质检、插值核心回调、逐文件落盘/上传前后；取消不返回成功。
- **限制/注意**：`geology` 为 v1.9/V8 新增类别；源坐标系必须由 `srid` 显式给出，不支持自动探测/基准面转换；模型边界为钻孔 ENU 包围盒按 `bufferRatio` 外扩的规则矩形；`gridSize` 越大内存/CPU 与产物越大；产物在内存中构建（含 GLB/矩阵/网格），大钻孔集/大网格受 heavy 内存限制；不使用 GDAL、无新环境变量/桶；重试覆盖 `geology/{id}` 前缀，旧多余文件不自动清理。完整字段与产物契约见 [`docs/开发任务与接口契约.md`](../../docs/contracts/processor.md) §5 与 [`docs/archive/2026-12-23-completed.md`](../../docs/archive/processor/2026-12-23-completed.md)。日志 `build_geology_model.completed`。

### 5.22 数据工坊（v1.13：17 个单职责工具）

> 契约真源见 [`docs/开发任务与接口契约.md`](../../docs/contracts/processor.md) §8；本地容器挂载、E2E 脚本与验证记录见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载) 与本节的 [5.22.7](#5227-v112-本机联调验证记录)（v1.12 历史实测）。**v1.13** 对齐控制面 `gis-console-server` commit `8498007`（`e3feee8`）：数据工坊为 **6 组 17 个现行单职责 `toolbox_*` 工具**，`toolbox_imagery_tiles` 升级支持多输入、`tileSrid`（3857/4326）与 `nodataColor` 去边；`toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata` 自 v1.13 起与既有的 `toolbox_imagery_process`/`toolbox_3dtiles_process`/`toolbox_format_reproject` 一并降级为 **6 个废弃兼容算子**（仅历史任务重试；见 5.22.2.1）。17 个现行 + 6 个废弃兼容共 23 个 `toolbox_*` 全部走 `heavy`（`gis.jobs.heavy`），由控制面 `/api/v1/admin/toolbox/*` 提交，在共享的**数据工作目录（dataDir）**内读输入、写产物，并把产物摘要回写 `gis_core.gis_jobs.result_json`；`registerAsDataset=true` 时同步上传对象存储并更新控制面预建的派生数据集。

#### 5.22.1 任务封装、dataDir 映射与路径安全

工具箱任务与既有算子的最大区别：不直接从 `gis-raw`/`gis_data` 取输入，而是由 `params_json` 指定数据工作目录内的输入与输出；注册时目标数据集由控制面**预先创建**（`status=processing`），Worker 只在成功后置 `ready`；**仅重试耗尽最终失败时**才置 `failed`（重试期间保持 `processing`，详见 5.22.4 与契约 §8.5）。

`params_json` 封装字段（控制面 `ToolboxServiceImpl.submitJob` 写入；Worker `ENVELOPE_KEYS` 之外的键作为工具参数）：

| 字段 | 说明 |
| --- | --- |
| `dataDir` | 控制面数据工作目录的宿主机绝对路径：`gis_core.gis_toolbox_settings.data_dir`，无行时回退控制面 `TOOLBOX_DATA_DIR`（默认 `./data/toolbox`，相对控制面启动 CWD）。 |
| `outputDir` | 相对 dataDir 的输出目录：`outputs/<分类>/<yyyyMMdd_HHmmss>_<安全化任务名>_<jobId>`；分类 ∈ `tiles3d`/`postprocess`/`imagery`/`terrain`/`vector`。 |
| `inputMode` | `workspace`（dataDir 内文件/目录）或 `dataset`（平台已有数据集）。 |
| `inputPaths` | 相对 dataDir 的输入路径列表（控制面已归一化为 POSIX 相对路径）；多输入工具可传多项（`toolbox_imagery_tiles`、`toolbox_terrain_mosaic`、`toolbox_3dtiles_merge`、`toolbox_tiles_package`，见 5.22.2）。 |
| `registerAsDataset` | 是否注册为派生数据集（默认 false）。 |
| `sourceDatasetId` | `inputMode=dataset` 时必填（源数据集须 ready）。 |
| `targetDatasetId` | `registerAsDataset=true` 时必填；控制面预建的派生数据集 ID（`gis_jobs.dataset_id` 也指向它）。 |

Worker 解析规则（`handlers/toolbox_core.py`）：

- **dataDir 映射**：设置 `TOOLBOX_DATA_DIR` 时以该本地目录为根，忽略 `params_json.dataDir` 的宿主路径（debug 日志 `toolbox.data_dir_mapped`）；未设置时要求 `params_json.dataDir` 为存在的绝对目录且不能是磁盘根。容器联调（控制面在 Windows 宿主、Worker 在 Linux 容器）**必须**设置 `TOOLBOX_DATA_DIR=/app/toolbox` 并挂载控制面 dataDir。
- **相对路径**：`inputPaths`/`outputDir` 只接受 POSIX 相对路径，拒绝绝对路径、盘符、反斜杠、`..`、`/vsi*` 虚拟路径、控制字符与 `<>:"|?*`；逐级拒绝符号链接；`outputDir` 不能是 dataDir 本身，可不存在（自动创建），已存在时必须为目录。
- **输入展开**：`inputPaths` 非空、≤256 项；文件/目录直接使用；`.zip` 由基座 `safe_extract_zip` 安全解包（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`）；`dataset` 输入按 `raw_key`→`artifact_key`→矢量空间表导出顺序物化到任务临时目录，不把 S3 URL/虚拟路径交给子进程。
- **产物收集**：遍历 `outputDir`，拒绝符号链接/非普通文件；排除 `task-meta.json`；数量/总大小受 `TOOLBOX_MAX_OUTPUT_FILES`（默认 100000）与 `TOOLBOX_MAX_OUTPUT_BYTES`（默认 50 GiB）限制。
- **外部进程**：GDAL 与 Node 都经 `list[str]` argv 子进程执行、无 shell；超时/取消杀进程组；Node 脚本参数拒绝 `/vsi*`。
- **Node 工具链定位**（`toolbox_node.py`）：Node 可执行文件优先 `TOOLBOX_NODE_BIN` → `PATH` 的 `node`；`node_modules` 优先 `TOOLBOX_NODE_MODULES` → 仓库 `tools/toolbox-node/node_modules` → `/opt/toolbox-node/node_modules` → `/app/tools/toolbox-node/node_modules`，包装脚本（`*.mjs`）位于对应 `node_modules` 的父目录。镜像内默认 `TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`。
- **注册前提**：`registerAsDataset=true` 但未提供 `targetDatasetId` 或目标数据集不存在 → 任务失败（`registerAsDataset=true 时必须提供 targetDatasetId`/`目标数据集不存在`）。未注册时即使传入 `targetDatasetId` 也会被忽略（不写源数据集、不上传）。
- **旧 Worker 不兼容**：v1.12 的 20 工具 Worker 仍会注册 `toolbox_imagery_mosaic`/`clip`/`nodata`，v1.9 的 29 算子 Worker 也会把新 `toolbox_*` 当未知类型失败。必须先 cutover 到 v1.13 Worker；`scripts/e2e_toolbox.py` 提交前会检查运行中容器是否带 `TOOLBOX_DATA_DIR`/`TOOLBOX_NODE_MODULES`，且 `TOOLBOX_ACTIVE_JOB_TYPES` 恰为 17 个现行工具、全部已注册、`TOOLBOX_LEGACY_JOB_TYPES` 长度为 6。

#### 5.22.2 工具目录（v1.13：6 组 17 个单职责工具）与产物

> 现行目录真源为控制面 `ToolboxCatalog`（6 组 17 类，commit `8498007`）与契约 §8.2；下表按控制面目录顺序给出 Worker 侧摘要。6 个废弃兼容算子 `toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject` 不再允许新提交，仅保留历史任务重试（旧行为/参数不变，见 5.22.2.1）。源码中 `TOOLBOX_ACTIVE_JOB_TYPES` 为下列 17 个、`TOOLBOX_LEGACY_JOB_TYPES` 为上述 6 个，合计 23 个 `toolbox_*`（+18 个既有 = 41 个算子）。

| 分组 | `tool_type` | 输出分类 → 注册类别 | 输入/关键参数 | 主要产物 / 注册分支 |
| --- | --- | --- | --- | --- |
| 栅格与影像 | `toolbox_imagery_tiles` | `imagery` → `imagery` | workspace/dataset；**支持多输入**（`inputPaths` 多项，或单目录/ZIP 内多幅栅格）；`minZoom`=0/`maxZoom`=16、`format`=png、`outputPackage`=directory、`resampling`=bilinear、`tileSrid`=3857（仅 3857/4326）、`nodataColor`=""（`#RRGGBB` 大写）、`nodataTolerance`=5（0..50） | >1 幅先 `gdalbuildvrt` 合并临时 VRT 再切（不重投影/不跨 CRS）；`tileSrid=3857` Web Mercator XYZ、`4326` WGS84 geodetic XYZ（z0 为 2 列×1 行；一般 z：x∈[0,2^(z+1)-1]、y∈[0,2^z-1]，y=0 在北）；`nodataColor` 非空时在 8-bit 切片源上 `nearblack -setalpha` 去边界连通近似色（内部同色不改；JPG 合成黑底并 warning）。`directory` 根仅 `{z}/{x}/{y}.{ext}`（无 metadata.json）→ `tiles/{id}`；`tiles.zip`/`tiles.mbtiles`（TMS 行、metadata `scheme=tms` 且新增 `tileSrid`/`srid`）→ `toolbox/{id}`。`srid`=`tileSrid`、顶层 `tileSrid` 回写；`summary` 含 `tileSrid/projection/merged/inputCount/nodataColor/nodataTolerance/nodataApplied` 等。 |
| 地形 | `toolbox_terrain_tiles` | `terrain` → `terrain` | 单幅 DEM；`format`=quantized_mesh/terrain_rgb、`minZoom`=0/`maxZoom`=14、`vertexNormals`=true、`waterMask`=false、`outputPackage`=directory | 根 `layer.json`+瓦片 → `terrain/{id}`；`terrain.zip`/`terrain.mbtiles` → `toolbox/{id}`；srid=4326。 |
| 地形 | `toolbox_terrain_mosaic` | `terrain` → `terrain` | **workspace、多输入**；`resampling`=bilinear、`nodata`=-9999.0 | 单文件 `terrain_mosaic.tif`（不生成 `layer.json`）；类别 terrain，`toolbox/{id}/terrain_mosaic.tif`。 |
| 地形 | `toolbox_dem_contour` | `vector` → `vector` | 单个 DEM；`interval`>0=50.0、`elevationField`=elevation、`outputFormat`=gpkg/geojson/shp | `contours.gpkg`/`.geojson`（RFC 7946 WGS84）/`.shp`+`contours.zip`；零要素报错；vector → `toolbox/{id}/<primary>`。 |
| 矢量 | `toolbox_vector_tiles` | `vector` → `vector` | 单个矢量输入项；`minZoom`=0/`maxZoom`=14、`outputPackage`=mbtiles、`simplify`=true | MVT 瓦片 `directory`/`zip`/`mbtiles`；srid=4326；`gis-cog` 的 `toolbox/{id}`。 |
| 矢量 | `toolbox_vector_simplify` | `vector` → `vector` | 单个矢量文件；`tolerance`>0=0.0001、`preserveTopology`=true、`outputFormat`=gpkg/geojson/shp | `ST_SimplifyPreserveTopology` 或 OGR `-simplify`；GPKG 保留多图层，GeoJSON/SHP 按图层拆分；SHP 打 ZIP；vector → `toolbox/{id}/<primary>`。 |
| 三维切片 | `toolbox_white_model_3dtiles` | `tiles3d` → `model_3d` | 矢量面；`heightField` 必填、`baseHeightField`、`heightScale`=1.0、`defaultHeight`=10.0、`color`、`textureMode`=none、`lodLevels`=2、`keepAttributes`=true、`draco`=false | `tileset.json`+`tiles/*.b3dm`；`facade`/`draco` 报错，LOD 为近似；`models/{id}`。 |
| 三维切片 | `toolbox_model_to_3dtiles` | `tiles3d` → `model_3d` | OBJ/FBX/GLB/glTF/STL/PLY；位置/旋转/`scale`、`upAxis`=Y、`textureFormat`=original、`simplifyRatio`=1.0、`draco`=false | `model.glb`+`tileset.json`（3D Tiles 1.1）；不保留贴图、FBX 仅局部几何；`models/{id}`。 |
| 三维切片 | `toolbox_model_convert` | `tiles3d` → `model_3d` | 模型文件；`targetFormat`=glb/gltf/obj、`upAxis`=Y/Z、`scale`>0=1.0、`draco`=false | `model.<ext>`（Y-up、data URI glTF）；贴图丢失 warning；`draco=true` 报错；无地理配准；`toolbox/{id}/model.<ext>`。 |
| 三维切片 | `toolbox_pointcloud_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；LAS/LAZ/PLY；`maxPointsPerTile`=60000、`colorMode`=rgb、`geometricErrorScale`=1.0、`draco`=false | `tiles/*.pnts`+`tileset.json`；`models/{id}`。 |
| 三维切片 | `toolbox_osgb_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；OSGB 根/上级或 ZIP；`lng/lat/alt`、`sourceSrid`、`textureFormat`=webp、`rebuildTopLod`=true、`maxConcurrency`=4 | Node `osgb_convert.mjs` → `tiles/*.b3dm`+`tileset.json`；webp/ktx2 等降级 warning；`models/{id}`。 |
| 后处理 | `toolbox_3dtiles_transform` | `postprocess` → `model_3d` | 单个 3D Tiles 包；`mode`=offset/absolute、`offsetX/Y/Z`、`heading/pitch/roll`、`scale`=1.0 | 重写根 `root.transform`；`models/{id}/tileset.json`。 |
| 后处理 | `toolbox_3dtiles_merge` | `postprocess` → `model_3d` | **workspace、多输入**；1+ 个 3D Tiles 包；`geometricError`>0=16.0 | Node `merge` 优先、Python 合并回退；根 `tileset.json`；`models/{id}`。 |
| 后处理 | `toolbox_3dtiles_compress` | `postprocess` → `model_3d` | 单个 3D Tiles 包；`draco`=true、`textureFormat`=webp/original/ktx2、`upgradeTo11`=false | Node Draco/WebP 压缩；`ktx2` 报错；`upgradeTo11` 前置升级到 scratch；根 `tileset.json`；`models/{id}`。 |
| 通用工具 | `toolbox_reproject` | 控制面按输入/源类别→`vector`/`imagery`/`terrain` | 单输入项（矢量或栅格，不可混用）；`targetSrid` 2000..100000=4490、`targetCrsName`、可选 `sourceSrid`、`resampling`=bilinear | 矢量→GeoPackage，栅格→GeoTIFF；`srid=targetSrid`；缺 CRS 须给 `sourceSrid`；单 `.tif`（imagery）→ `cog/{id}.tif`。 |
| 通用工具 | `toolbox_format_convert` | `vector` 或 `imagery`（按 `dataKind`） | 单输入项；`dataKind`=vector/raster、`targetFormat`（矢量 shp/geojson/gpkg/kml/dxf；栅格 geotiff/cog/img）、`encoding`=UTF-8 | 纯格式转换不重投影；KML 强制 WGS84、DXF 丢 CRS/属性；矢量→`toolbox/{id}`，单 `.tif`→`cog/{id}.tif`。 |
| 通用工具 | `toolbox_tiles_package` | `postprocess` → `model_3d` | **workspace、多输入**；散列瓦片目录/ZIP/MBTiles；`outputFormat`=mbtiles/directory/zip、`tileScheme`=xyz/tms、`imageFormat`=keep、可选 zoom、`inputScheme` | XYZ/TMS 归一与合并；`directory`+`metadata.json`/`tiles.zip`/`tiles.mbtiles`；srid=3857；`toolbox/{id}`。 |

#### 5.22.2.1 v1.9 旧工具口径（历史对照）

> 下表为 v1.9 的 11 个旧口径（**历史对照，非现行契约**）：`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject` 6 个已于早期/v1.13 废弃（仅历史重试；旧参数/产物不变），其中 `toolbox_imagery_mosaic`/`clip`/`nodata` 为 v1.12 新增、不在本 v1.9 表内；其余 8 个名称（表内除 3 个已废弃旧工具外的行）仍为现行工具，当前语义以 5.22.2 与契约 §8.2 为准。下表 `toolbox_3dtiles_process`、`toolbox_imagery_process`、`toolbox_format_reproject` 三行标“已废弃”。

| `tool_type` | 输出分类 → 注册类别 | 输入 | 关键参数（默认值/范围） | 主要产物 / 注册分支 |
| --- | --- | --- | --- | --- |
| `toolbox_white_model_3dtiles` | `tiles3d` → `model_3d` | 矢量面 `.shp/.gpkg/.geojson/.json`（workspace/dataset；目录/ZIP） | `heightField` 必填属性名；`baseHeightField`；`heightScale`=1.0；`defaultHeight`=10.0；`color`=#E2E8F0；`textureMode`=`none`/`facade`=none；`lodLevels` 1..4=2；`keepAttributes`=true；`draco`=false | `tileset.json` + `tiles/*.b3dm`；`srid=4326`、WGS84 bbox、center。`textureMode=facade`/`draco=true` 明确报错；`lodLevels=2..4` 为近似 LOD：上层瓦片=要素外接矩形包围盒代理（无属性）、最细层保留原始轮廓+属性、`refine=REPLACE`（写 warnings，非精确简化）；Shapefile 缺 `.prj` 按 EPSG:4326 处理并写 warning；高度缺失/负值/非数值回退 `defaultHeight` 并写 warning；`ogr2ogr` 使用 `--config OGR2OGR_USE_ARROW_API NO`。注册 → `models/{id}`（根有 `tileset.json`）。 |
| `toolbox_model_to_3dtiles` | `tiles3d` → `model_3d` | OBJ/FBX/GLB/glTF/STL/PLY（workspace/dataset；ZIP） | `lng`/`lat`（可选）；`alt`=0；`heading`/`pitch`/`roll`=0（度）；`scale`=1.0；`upAxis`=`Y`/`Z`=Y；`draco`=false；`textureFormat`=`original`/`webp`/`ktx2`=original；`simplifyRatio` 0.05..1.0=1.0 | 输出恒为 3D Tiles **1.1** + Y-up `model.glb` + `tileset.json`；按 lng/lat/alt 与旋转缩放置于 WGS84 ENU，旋转序 `Rz(-heading) @ Rx(pitch) @ Ry(roll)`（度）；`srid=4326`、bbox。`draco=true`、`textureFormat=webp/ktx2` 无编码器明确报错；`textureFormat=original` 仅表示不转码、**当前不保留贴图**（输出几何+材质基色，源含贴图时写 warning）；`simplifyRatio<1` 为纯 Python 顶点聚类近似（非 QEM）；**FBX 仅提取 Geometry 局部坐标**，不应用节点层级变换（Lcl Translation/Rotation/Scaling），不保留贴图/UV/动画。注册 → `models/{id}`。 |
| `toolbox_pointcloud_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；LAS/LAZ/PLY（文件/目录/ZIP） | `maxPointsPerTile` 1000..500000=60000；`colorMode`=`rgb`/`elevation`/`intensity`=rgb；`geometricErrorScale`=1.0；`draco`=false；`sourceSrid`（可选） | `tileset.json` + `tiles/*.pnts`（按 XY 中位数切分、以点云质心为局部 ENU 原点）；`srid=4326`、bbox、center。`draco=true` 暂不支持（报错）。注册 → `models/{id}`。 |
| `toolbox_osgb_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；含唯一 `metadata.xml` 的 OSGB 数据集根（或其上级目录）、ZIP | `lng`/`lat`/`alt`（可选锚点）；`sourceSrid`（可选，仅 CGCS2000 4480/4490/4491..4554）；`draco`=false；`textureFormat`=`original`/`webp`/`ktx2`=webp；`rebuildTopLod`=true；`maxConcurrency` 1..16=4 | Node 封装 `osgb_convert.mjs`（`@haot/osgb-converter`）→ `tileset.json` + `tiles/*.b3dm`（内嵌未压缩 GLB + PNG 纹理）；`srid=4326`、bbox、center。`draco=true` 报错；`webp/ktx2` 降级 original、`rebuildTopLod=false` 仍重建、`maxConcurrency` 仍串行（写 warnings）。注册 → `models/{id}`。**真实 OSGB 样例不在仓库内**（见 5.22.7）。 |
| `toolbox_3dtiles_transform` | `postprocess` → `model_3d` | 单个 3D Tiles 包：`tileset.json`/入口 `.json`、包目录或 ZIP | `mode`=`offset`/`absolute`=offset；`lng`/`lat`（成对）、`alt`；`offsetX/Y/Z`=0（米）；`heading`/`pitch`/`roll`=0（度）；`scale`=1.0 | 复制包资源并改写根 `root.transform`（`M=T(offset)*Rz(heading)*Rx(pitch)*Ry(roll)*S(scale)`；`absolute` 可重设 ENU→ECEF 锚点；`offset`+lng/lat 先重锚定）；输出根 `tileset.json`；`srid=4326`、bbox。注册 → `models/{id}/tileset.json`。 |
| `toolbox_3dtiles_process`（已废弃） | `postprocess` → `model_3d` | 1 个或多个 3D Tiles 包（workspace 多输入 / dataset） | `action`=`merge`/`compress`/`upgrade_1_1`=compress；`draco`=true；`textureFormat`=`original`/`webp`/`ktx2`=webp；`geometricError`（可选） | `merge`：3d-tiles-tools `merge`（Node 24；输出根 `tileset.json`，引用各输入；Node 不可用时 Python 基础合并回退）；`upgrade_1_1`：3d-tiles-tools `upgrade --targetVersion 1.1`（b3dm/i3dm/pnts→glTF；不可用时有限 Python 升级并写 warnings）；`compress`：**仅 Node**，`original` 需 `draco=true`（gltf-pipeline），`webp` 用 `tiles_tools.mjs` 处理包内 GLB，`ktx2` 不支持（报错）。输出根 `tileset.json`；`srid=4326`、bbox。注册 → `models/{id}`。 |
| `toolbox_tiles_package` | `postprocess` → `model_3d` | 散列瓦片目录 `{z}/{x}/{y}.{png\|jpg\|webp}`、瓦片 ZIP、MBTiles（workspace 多输入 / dataset） | `outputFormat`=`mbtiles`/`directory`/`zip`=mbtiles；`tileScheme`=`xyz`/`tms`=xyz（输出 y 规则；MBTiles 输入默认 tms）；`imageFormat`=`keep`/`png`/`webp`/`jpg`=keep；`minZoom`/`maxZoom`（可选）；`inputScheme`（可选覆盖输入方向） | 归一 XYZ/TMS 后合并（同 `(z,x,y)` 后者覆盖前者并 warning）；`directory` → 根 `{z}/{x}/{y}.{ext}`+`metadata.json`（无 primary）；`zip` → `tiles.zip`；`mbtiles` → `tiles.mbtiles`（`metadata.scheme` 记输出规则，默认 xyz；需严格 MBTiles 默认 TMS 时传 `tileScheme=tms`）；`srid=3857`、bbox 由瓦片反算 WGS84。注册（`model_3d`）：目录 → `gis-models` 的 `toolbox/{id}`；单文件 → `toolbox/{id}/tiles.{mbtiles\|zip}`。 |
| `toolbox_imagery_process`（已废弃） | `imagery` → `imagery` | 影像 `.tif/.tiff/.img/.jp2/.vrt` 等（workspace/dataset；可多输入/目录/ZIP） | `operation`=`tile`/`mosaic`/`clip`/`nodata_clean`=tile；`minZoom`=0、`maxZoom`=16（0..22）；`format`=`png`/`webp`/`jpg`/`geotiff`=png；`outputPackage`=`directory`/`mbtiles`/`zip`/`file`=directory；`resampling`=`nearest`/`bilinear`/`cubic`/`average`=bilinear；`clipGeoJsonPath`（`clip` 必填，dataDir 内相对路径，仅 Polygon/MultiPolygon）；`blackValue`/`blackTolerance`=0（`nodata_clean`） | 逐输入 `gdalinfo` 探测 → `mosaic`（`gdalbuildvrt`+`gdal_translate`）/`clip`（`gdalwarp -cutline -crop_to_cutline -dstalpha`）/`nodata_clean`（`nearblack -setalpha`，仅 Byte RGB/RGBA）/`tile`（优先 `gdal2tiles --xyz --profile=mercator`，缺失回退逐瓦片 `gdalwarp`；256×256；webp/jpg 经 Pillow）。`tile` 仅支持 `directory`/`zip`/`mbtiles`：`directory` 根**仅有** `{z}/{x}/{y}.{png\|webp\|jpg}`（不写额外元数据；primary 为空）→ 注册 `gis-cog` 的 `tiles/{id}`；`zip` → `tiles.zip`、`mbtiles` → `tiles.mbtiles`（TMS 行、metadata `scheme=tms`）→ 注册 `toolbox/{id}/<file>`。`mosaic`/`clip`/`nodata_clean` 输出单文件 `{operation}.{ext}`（如 `mosaic.tif`/`clip.png`）或 `{operation}.zip`；单 `.tif` → `cog/{id}.tif`，其他 → `toolbox/{id}/...`。`tile` 的 `srid=3857`、bbox WGS84；单栅格操作的 `srid` 为输出数据 CRS。瓦片总数受 `MAX_TERRAIN_TILES`（1024）约束。 |
| `toolbox_terrain_tiles` | `terrain` → `terrain` | DEM `.tif/.tiff/.img/.dem/.hgt/.vrt`（workspace/dataset；可多输入/目录/ZIP） | `format`=`quantized_mesh`/`terrain_rgb`=quantized_mesh；`minZoom`=0、`maxZoom`=14（0..18）；`vertexNormals`=true；`waterMask`=false；`outputPackage`=`directory`/`mbtiles`/`zip`=directory | 多幅 DEM 先 `build_mosaic`；实际 zoom 受 `MAX_TERRAIN_ZOOM`（12）与 `MAX_TERRAIN_TILES`（1024）钳制（warning）。**Terrain-RGB**：Web Mercator XYZ PNG 切片 + `layer.json`（`scheme=xyz`、`format=terrain-rgb`；`tileSrid=3857`）。**Quantized-Mesh 1.0**：EPSG:4326 全球地理瓦片（0 级 2×1，TMS y 自南向北，与 Cesium `GeographicTilingScheme` 一致），逐瓦片 65×65 规则网格 gzip 编码，`layer.json`（`format=quantized-mesh-1.0`、`scheme=tms`、`projection=EPSG:4326`、`available`、`extensions`；`minZoom>0` 被忽略并写 warning）。产物：`directory` 根 `layer.json` + 瓦片（primary=`layer.json`）；`zip` → `terrain.zip`；`mbtiles` → `terrain.mbtiles`（TMS 行、`layerJson` 入 metadata）。`srid=4326`、bbox WGS84。注册：根有 `layer.json`（两种格式的 `directory` 输出均如此）→ `gis-terrain` 的 `terrain/{id}`；`terrain.zip`/`terrain.mbtiles` 等 → `toolbox/{id}/...`（`gis-terrain`）。 |
| `toolbox_vector_tiles` | `vector` → `vector` | `.shp/.gpkg/.geojson/.json`（workspace/dataset；可多文件/目录/ZIP；多图层合并为单一 MVT 图层） | `minZoom`=0、`maxZoom`=14（0..20）；`outputPackage`=`mbtiles`/`directory`/`zip`=mbtiles；`simplify`=true | GDAL/OGR：`ogr2ogr -f GeoJSONSeq -t_srs EPSG:4326` → 合并单一 GeoJSONSeq → `ogr2ogr -f MVT`（`SIMPLIFICATION=1.0` 当 simplify=true，否则 0）。`directory`：根 `{z}/{x}/{y}.pbf`+`metadata.json`；`zip`：`<name>.zip`；`mbtiles`：`<name>.mbtiles`（TMS→XYZ 转换，`metadata.scheme=xyz`、`format=pbf`）。`srid=4326`、bbox WGS84。注册（`vector`）→ `gis-cog` 的 `toolbox/{id}/<primary>`（目录输出为前缀）。 |
| `toolbox_format_reproject`（已废弃） | `vector` → `vector` 或 `imagery` → `imagery`（按 `dataKind`） | 矢量 `.shp/.gpkg/.geojson/.json/.kml/.dxf` 等；栅格 `.tif/.tiff/.img/.vrt` 等（workspace/dataset；可多输入/目录/ZIP） | `dataKind`=`vector`/`raster`=vector；`targetFormat`：矢量 `shp`/`geojson`/`gpkg`/`kml`/`dxf`=gpkg，栅格 `geotiff`/`cog`/`img`=geotiff；`targetSrid` 2000..100000=4490；`sourceSrid`（可选）；`encoding`=UTF-8 | 每输入一个输出（多图层目标格式不支持时按图层拆分）：矢量 `ogr2ogr -t_srs EPSG:<targetSrid>`（Shapefile 追加 `-lco ENCODING`，并打包 `<name>.zip` 作 primary）；栅格 `gdalwarp` 重投影（GeoTIFF→GTiff / IMG→HFA / COG 经临时 GTiff + `gdal_translate -of COG`），保持波段/类型/nodata；回读校验并反算 WGS84 bbox。`srid=targetSrid`。注册：`vector` → `gis-cog` 的 `toolbox/{id}/<primary>`；`raster` 单 `.tif` → `cog/{id}.tif`，否则 `toolbox/{id}/...`。 |

> v1.12 已废弃的三个旧影像单职责工具（历史旧口径，仅重试保留）：`toolbox_imagery_mosaic`（仅 workspace 多输入；`outputFormat`=`geotiff`/`cog`、`resampling`、可选 `nodata`；输出 `mosaic.tif`，单 `.tif` 注册 `cog/{id}.tif`）、`toolbox_imagery_clip`（`clipGeoJsonPath` 必填、`outputFormat`=`geotiff`/`cog`、`cropToCutline=true`；输出 `clip.tif`）、`toolbox_imagery_nodata`（单幅 8-bit RGB/RGBA；`nodataValue` 0..255=0、`tolerance` 0..50=5、`outputFormat`=`geotiff`/`cog`、`addAlpha=true`；输出 `nodata.tif`）。三者的现行替代/边界见 5.22.2、5.22.5 与契约 §8.2.1/§8.7。
>
> 参数默认值与控制面校验范围来自 `ToolboxCatalog`/`ToolboxServiceImpl.validateAndFillParams`；Worker 侧按更宽容错解析并在不支持的能力上**显式报错**（不静默忽略）。`minZoom`/`maxZoom` 应尽量取小（E2E 用 0..2）以控制耗时与产物数量。v1.13 现行多输入工具为 `toolbox_imagery_tiles`、`toolbox_terrain_mosaic`、`toolbox_3dtiles_merge`、`toolbox_tiles_package`，在控制面需以 `inputPaths` 提交多个路径（`toolbox_imagery_tiles` 也可只给一个输入项，其目录/ZIP 内多幅栅格同样合并切片）；仅 workspace 的现行工具为 `toolbox_terrain_mosaic`、`toolbox_pointcloud_3dtiles`、`toolbox_osgb_3dtiles`、`toolbox_3dtiles_merge`、`toolbox_tiles_package`；`inputPath` 单值仅用于单输入工具；其余单输入工具即使输入项是目录/ZIP，也只能提交一个输入项。

#### 5.22.3 产物、`task-meta.json` 与 `result_json`

- 产物目录：`<dataDir>/<outputDir>/`；其中 `task-meta.json` 由 `finalize_toolbox_job` 写出，**只留本地、不入 `files`、不上传 S3**。
- `gis_jobs.result_json`（V11）与 `task-meta.json` 的关系：`result_json` 为公共摘要（`success`、`schemaVersion`、`jobId`、`toolType`、`taskName`、`outputDir`、`generatedAt`、`durationMs`、`inputMode`、`srid`、`bbox`、`files[{path,size}]`、`fileCount`、`totalBytes`、`taskMeta`、`registered`、`datasetId`、`artifactKey`、`bucket`、`prefix`、`summary`、`warnings`）；`task-meta.json` 含完全相同的键值，并额外含 `inputs`、`parameters`、`coordinateSystem`。`toolbox_imagery_tiles` 另在 `result_json` 顶层写 `tileSrid`（= `srid`，实际切片坐标系 3857/4326），并同步写入 `task-meta.json`（`bbox` 仍为源影像 WGS84 范围；`summary` 含 `tileSrid`/`projection`/`merged`/`inputCount`/`nodataColor`/`nodataTolerance`/`nodataApplied` 等）；其余现行算子无此顶层字段（旧复合 `toolbox_imagery_process` 的 `tile` 兼容路径同样附带 `tileSrid=3857`）。`files` 按 `path` 升序，`path` 为相对 outputDir 的 POSIX 路径，`size` 为字节数；`bbox` 恒为 WGS84 `[west,south,east,north]`（或 null），`srid` 为数据 CRS（EPSG 整数或 null）；`summary` 为对象、`warnings` 为字符串数组。`result_json` 不含 `center`；算子提供 center 时仅更新派生数据集的 `center_lng/lat/alt`。
- 成功时 Worker 把 `result_json` 写入任务行（旧库缺 `result_json` 列时跳过并以 task-meta 为准）；`task-meta.json` 以 UTF-8、缩进 2、末尾换行写出；无法序列化（NaN 等）会直接失败。任务重试耗尽最终失败时，`result_json` 写失败摘要 `{success:false, error, toolType, jobId}`（不是成功结构；重试期间不写）；重试成功后以成功摘要覆盖。
- 示例（节选）：

```json
{
  "success": true,
  "schemaVersion": "1.0",
  "jobId": 180,
  "toolType": "toolbox_white_model_3dtiles",
  "taskName": "e2e_v20_white_model",
  "outputDir": "outputs/tiles3d/e2e_v20_20261227_124611_white_model",
  "generatedAt": "2026-12-27T11:15:42.123Z",
  "durationMs": 1234,
  "inputMode": "workspace",
  "srid": 4326,
  "bbox": [116.3905, 39.9054, 116.394, 39.9066],
  "files": [{"path": "tiles/0.b3dm", "size": 12345}, {"path": "tileset.json", "size": 2345}],
  "fileCount": 2,
  "totalBytes": 14690,
  "taskMeta": "task-meta.json",
  "registered": true,
  "datasetId": 150,
  "artifactKey": "models/150/tileset.json",
  "bucket": "gis-models",
  "prefix": "models/150",
  "summary": {"tileCount": 1, "buildingCount": 3},
  "warnings": []
}
```

#### 5.22.4 注册映射与派生数据集回写

`registerAsDataset=true` 时，Worker 按以下顺序判定上传位置（`task-meta.json` 始终排除；上传后校验对象集合/字节数与 `files` 一致才置 ready）：

| 判定条件 | 桶 | `prefix` | `artifact_key` |
| --- | --- | --- | --- |
| `model_3d` 且输出根有 `tileset.json` | `gis-models` | `models/{targetId}` | `models/{targetId}/tileset.json` |
| `terrain` 且输出根有 `layer.json` | `gis-terrain` | `terrain/{targetId}` | `terrain/{targetId}`（前缀） |
| `imagery` 且根文件全部是 `{z}/{x}/{y}.{png\|webp\|jpg\|jpeg\|pbf\|terrain}` | `gis-cog` | `tiles/{targetId}` | `tiles/{targetId}`（前缀） |
| `imagery` 且恰为 1 个 `.tif/.tiff` | `gis-cog` | `cog/{targetId}` | `cog/{targetId}.tif`（`upload_cog`） |
| 其他（含 `vector`、无根 `tileset.json` 的 `model_3d`、无根 `layer.json` 的 `terrain`、其他 `imagery`） | 类别：`terrain`→`gis-terrain`；`model_3d`→`gis-models`；`vector`/`imagery`→`gis-cog` | `toolbox/{targetId}` | 单文件：`toolbox/{targetId}/<文件>`；多文件且有 primary：`toolbox/{targetId}/<primary>`；否则前缀 `toolbox/{targetId}` |

映射与出图面约定配合：3D Tiles → `models/{id}/tileset.json`；影像 XYZ 瓦片（category=`imagery`）→ `tiles/{id}`；地形 → `terrain/{id}`；单 GeoTIFF → `cog/{id}.tif`。控制面类别映射：`tiles3d`/`postprocess` → `model_3d`，`imagery` → `imagery`，`terrain` → `terrain`，`vector` → `vector`。因此 `toolbox_tiles_package` 的瓦片包注册为 `model_3d`（即使内容是 PNG 瓦片），`toolbox_vector_tiles` 注册为 `vector` 但对象在 `gis-cog` 的 `toolbox/{id}` 下；需要出图面直接消费 XYZ 影像瓦片时请用 `toolbox_imagery_tiles`（`imagery`）。对 `toolbox_imagery_tiles`，控制面预建派生数据集时按 `tileSrid` 写 `srid`（3857/4326，与 Worker 回写的 `srid`/顶层 `tileSrid` 一致）；其 `directory` 输出无论 `tileSrid=3857` 还是 `4326` 都命中 `imagery` 瓦片 `tiles/{id}` 分支，`tiles.zip`/`tiles.mbtiles` 单文件走 `toolbox/{id}/<file>`（4326 geodetic 只改变瓦片行列网格，不改变 Key 形态）。

成功回写派生数据集：`status=ready`、`artifact_key=<上表>`、`srid`/`bbox` 与 `result_json` 一致、`center_lng/lat/alt`（算子提供时）、`meta_json` 合并 `kind:"toolbox"`、`generator`/`toolboxTool`、`outputDir`、`artifactKey`/`artifactBucket`/`artifactPrefix`、`fileCount`/`totalBytes`、`srid`/`bbox`/`summary`/`warnings`、`taskMeta:"<outputDir>/task-meta.json"`、`taskMetaFile:"task-meta.json"` 及算子专属 meta；`raw_key` 保持控制面预建的 `toolbox/<outputDir>`。

失败与重试语义（`fail_job`）：单次尝试失败且 `attempt < MAX_RETRIES`（默认 3，最大尝试次数）→ 任务回 `pending`（`progress=0`、`error_message`=最后失败原因），**派生数据集保持 `processing`**、不写 `toolboxError`/artifact_key；`attempt >= MAX_RETRIES`（耗尽）→ 任务 `failed`、派生数据集置 `status=failed` 并写 `meta_json.toolboxError`（中文原因）、不写 `artifact_key`，`result_json` 写 `{success:false, error, toolType, jobId}`。重试成功后任务 `succeeded`、数据集 `ready` 并覆盖成功摘要。外部取消/租约丢失/停机释放不走耗尽回写，数据集保持 `processing`。**不注册**时不调用 S3、不改任何数据集（dataset 模式下源数据集只读），`result_json` 的 `registered=false`、`datasetId/artifactKey/bucket/prefix=null`。

#### 5.22.5 Node 24 工具链、Python 依赖与环境变量

- 镜像内 Node **24.22.0**（`/usr/local/bin/node`、`npm`、`npx`）与 `/opt/toolbox-node`（`package.json`/`package-lock.json`、包装脚本 `osgb_convert.mjs`/`tiles_tools.mjs`、`node_modules`：`@haot/osgb-converter@0.2.2`、`3d-tiles-tools@0.5.4` 及传递依赖）。Dockerfile 采用多阶段：从 nodejs.org 下载 Node 24.22.0 linux-x64（校验 SHA-256；Docker Hub 的 node 镜像在部分网络不可达）→ 在 Linux 阶段对 `tools/toolbox-node` 执行 `npm ci --omit=dev --ignore-scripts --no-audit --no-fund` → COPY 进运行镜像；`ENV TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`。宿主机 `tools/toolbox-node/node_modules`（含 Windows 原生包）被 `.dockerignore` 排除，**不能**挂载或复制进 Linux 容器。
- 新增 Python 依赖：`Pillow>=10,<13`（瓦片格式转换）、`laspy[lazrs]>=2.5,<3`（LAS/LAZ 读取）、`pyproj>=3.6,<4`（坐标换算）。随 `pip install .` 安装；本地 `.venv` 已同步。
- 新增环境变量（共 5 个，见 [10.9](#109-数据处理工具箱v19)）：`TOOLBOX_DATA_DIR`、`TOOLBOX_NODE_BIN`、`TOOLBOX_NODE_MODULES`、`TOOLBOX_MAX_OUTPUT_FILES`、`TOOLBOX_MAX_OUTPUT_BYTES`；`.env.example` 已加入注释示例。
- 控制面 dataDir 共享：容器以 `-v <宿主 dataDir>:/app/toolbox -e TOOLBOX_DATA_DIR=/app/toolbox` 运行；控制面下发的 `params_json.dataDir` 仍是宿主绝对路径，Worker 按 `TOOLBOX_DATA_DIR` 映射到挂载点。Windows Docker Desktop 下已验证 UID 10001 可在 bind mount 读写；`/app/work` 仍为 tmpfs，产物直接落 `/app/toolbox/<outputDir>`。详情与脚本见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载)。
- K8s 注意：现有 `deploy/k8s` 清单未默认挂载 dataDir/未设 `TOOLBOX_DATA_DIR`；生产需为 heavy Worker 挂载共享存储（或让控制面与 Worker 看到同一路径）并配置 Node 依赖目录（镜像已内置），同时适当提高 `TASK_TIMEOUT_SECONDS`/`/app/work` 容量。
- 工具能力边界（与 16.1 呼应）：OSGB 固定 b3dm 内嵌未压缩 GLB + PNG（`webp/ktx2` 降级，`draco=true` 报错）；白模 `textureMode=facade`/`draco=true` 明确报错，`lodLevels=2..4` 上层瓦片为要素外接矩形包围盒代理（无属性、`refine=REPLACE`），Shapefile 缺 `.prj` 按 EPSG:4326，高度缺失/负/非数值回退 `defaultHeight`（均写 warning）；点云 `draco=true` 明确报错；`model_to_3dtiles` 的 `draco=true`/`textureFormat=webp|ktx2` 报错，`textureFormat=original` 当前**不保留贴图**（源有贴图写 warning），`simplifyRatio<1` 为纯 Python 顶点聚类近似（非 QEM），**FBX 仅提取 Geometry 局部坐标**（不应用节点层级变换，不保留贴图/UV/动画），输出恒为 3D Tiles 1.1 + Y-up `model.glb`，旋转序 `Rz(-heading) @ Rx(pitch) @ Ry(roll)`；`toolbox_3dtiles_compress` 仅 Node 且 `ktx2` 不支持、`toolbox_3dtiles_merge` Node 不可用时 Python 合并回退；`tiles_package` 的 MBTiles 输出默认按 `tileScheme`（默认 xyz）写 `tile_row` 并记 `metadata.scheme`，非 scheme-aware 的 MBTiles 客户端需显式用 `tileScheme=tms`；`toolbox_imagery_tiles` 的 `directory` 仅输出 `{z}/{x}/{y}.{ext}` 瓦片、不写 `metadata.json`；多输入经 `gdalbuildvrt` 合并且不重投影/不跨 CRS，`tileSrid=4326` 为 WGS84 geodetic 网格（x 列数 `2^(z+1)`），`nodataColor` 仅在 8-bit 切片源上去除与边界连通的近似目标色、JPG 无 Alpha；`toolbox_imagery_mosaic`/`clip`/`nodata` 已废弃（仅历史重试，旧行为不变）；`toolbox_reproject` 固定矢量→GeoPackage / 栅格→GeoTIFF，`toolbox_format_convert` 不做重投影（KML 强制 WGS84、DXF 丢 CRS/属性），`toolbox_model_convert` 的 `draco=true` 不支持；`terrain_tiles` 的 Terrain-RGB 与 Quantized-Mesh 在 `directory` 模式均在根写 `layer.json`（均注册为 `terrain/{id}`）。

#### 5.22.6 本地联调与端到端验证

- 步骤：控制面 Flyway V11 → 构建新 Worker 镜像 → bind mount + `TOOLBOX_DATA_DIR` 重建 Worker 容器（旧容器无挂载，必须重建）→ 提交 E2E 或控制面 UI 任务。完整命令与预览/回退方式见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载)。
- `scripts/e2e_toolbox.py` 覆盖 **17 个现行主算子**（`white_model`、`model_to_3dtiles`、`model_convert`、`pointcloud`、`osgb`、`transform`、`merge`、`compress`、`tiles_package_zip_dir`、`imagery_tiles`、`terrain_tiles`、`terrain_mosaic`、`dem_contour`、`vector_tiles`、`vector_simplify`、`reproject_vector`、`format_convert_vector`；v1.12 的 `imagery_mosaic`/`imagery_clip`/`imagery_nodata` 已移除）+ **8 个变体**（`tiles_package_mb_zip`、`terrain_rgb`、`tiles_package_dir_mb`、`imagery_tiles_multi_4326`、`dem_contour_geojson`、`vector_simplify_shp`、`reproject_raster`、`format_convert_raster`；`imagery_mosaic_geotiff` 已移除；`imagery_tiles_multi_4326` 用两幅输入 + `tileSrid=4326` + `nodataColor=#000000` + `nodataTolerance=5` 覆盖多输入合并切片/4326 geodetic 去边，注册任务，派生数据集预建 `srid=4326`）+ **dataset 输入模式**（`--only dataset_reproject,dataset_transform`：对现有 ready 数据集 40/138 非注册运行，校验 `inputMode=dataset`、`task-meta.inputs[0].source=dataset`，并以提交前快照逐字段比对源数据集行不变）；合计 25 个 key（17 主 + 8 变体）。每个任务校验 `result_json` 字段、与 `task-meta.json` 对齐、宿主机产物清单、S3 对象集合与派生数据集（`imagery_tiles` 任务另校验顶层 `tileSrid` 与派生数据集 `srid` 一致）；`--with-failure-check` 追加缺少 `heightField` 的注册白模任务验证失败语义（默认 `MAX_RETRIES=3`，重试期间数据集保持 `processing`，耗尽后任务/数据集 failed + `toolboxError` + 失败摘要）。`--gen-only` 完全离线（不连 PostgreSQL/S3、不探测 Docker；dataDir 不存在时创建，可用 `--gen-only --data-dir work\e2e_data`）。preflight（`worker_is_v20()` 名称保留）通过 `docker exec` 校验 Worker 带 `TOOLBOX_DATA_DIR`/`TOOLBOX_NODE_MODULES`，且 `TOOLBOX_ACTIVE_JOB_TYPES` 集合恰为 17 个现行 job_type、全部已注册、`TOOLBOX_LEGACY_JOB_TYPES` 长度为 6；`--cleanup`/`--cleanup-only` 只清理 `e2e_v20` 任务/派生数据集/S3 对象（含 `cog/{id}.tif` 单对象）/本地目录（`RUN_PREFIX=e2e_v20` 保持稳定，可回收 v1.12 历史轮次），不触碰业务数据、outbox 与源数据集；报告写入 `work/e2e_toolbox_report_<runId>.json`。
- 样例尺度注意：`vector_tiles` 的 200 m 小地块在 z0..2 属亚像素（z2 像素约 39 km），GDAL MVT 不会生成可渲染瓦片，故 E2E 使用 `minZoom=10,maxZoom=12`；换成更大范围数据可降低 zoom。OSGB 真实样例缺失：默认跳过任务、只校验容器内 Node 24 + `@haot/osgb-converter` + `osgb_convert.mjs` 语法；提供 `--osgb-sample <含 metadata.xml 的目录>` 后可纳入真实转换验证。v1.13 实测（run `v113_main`、`v113_dataset`）见 [15.5](#155-本次交付验收记录) 当前态与 [`2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)；v1.12 历史实测见 5.22.7。


#### 5.22.7 v1.12 本机联调验证记录

> **历史记录（v1.12 时点，非 v1.13 当前结果）**：以下为 v1.12（20 个现行工具 + 3 个废弃兼容、镜像 `-v20`）的实机验证，保留作历史证据；其中 `toolbox_imagery_mosaic`/`imagery_clip`/`imagery_nodata` 任务与 `imagery_mosaic_geotiff` 变体自 v1.13 起已下线。v1.13 的门禁/实机记录见 [15.5](#155-本次交付验收记录) 当前态与 [`2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)。
>
> 实测时间 2026-12-27 20:41–20:47（CST）：控制面 `gis-console-server`（8081，commit `3a0a1c4`）、PostgreSQL `gis-dev-postgis`/`gis_console`、RustFS `gis-dev-rustfs`、Worker 容器 `gis-processor`（9090，`deploy_default`）。证据：`work/e2e_toolbox_report_20261227_124611.json`（主集+变体+失败检查）、`work/e2e_toolbox_report_20261227_124643.json`（dataset 模式）、`work/e2e_v20_main_console2.log`、`work/docker-build-v20b.log`（`work/` 已 gitignore，不入库）。

**环境与切换**

- **镜像**：`gis-processor:0.1.0-v20`（ID `37944cf0de44`，20:45:33 CST 用当前源码构建，`PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`，Node 24 与 `/opt/toolbox-node` 层复用）；`gis-processor:0.1.0-v19`（ID `277b645aae64`）保留回滚。cutover 脚本在删除旧容器前把其镜像自动标签为 `-v19`。
- **19090 预检**（`scripts/dev_worker_container.ps1 -Action preview -NoBuild`，20:41–20:42）：`/healthz`、`/readyz` 200；`service.started.jobTypes` **41 个**（18 既有 + 20 现行 + 3 废弃兼容）；容器内校验 `build_default_registry()` 为 20 active + 23 toolbox；Node `v24.22.0`；`/opt/toolbox-node/node_modules/{3d-tiles-tools,@haot/osgb-converter}` 与 `3d-tiles-tools/build/src/cli.mjs`、`osgb_convert.mjs`、`tiles_tools.mjs` 存在且 `node --check` 通过；`laspy 2.7.0 / Pillow 12.3.0 / pyproj` 可导入；`/app/toolbox` 对 UID 10001 可读写；预检容器自动删除。
- **cutover 与回滚**：20:42:10 首次 cutover（v20 初版）；发现并修复 `model_convert` 派生数据集 srid 期望后 20:45:33 重建镜像、20:46:01 二次 cutover（Worker `cea2a1913656-1-2e25f1a9`，`/readyz` 200，41 jobTypes）。20:47 实跑 `-Action rollback`：`gis-processor:0.1.0-v19` 启动成功、`/readyz` 200、容器内注册表 **29 个 jobTypes**；随后再次 cutover 回 v20（41 jobTypes、预检/挂载/依赖检查全部通过），当前运行 v20。

**E2E 结果**（`scripts/e2e_toolbox.py`；直插 `gis_jobs`/`gis_datasets`，不写 outbox）

- **主集+变体+失败检查** run `20261227_124611`（`--with-failure-check --cleanup`）：**27/27 任务通过** + 失败检查通过，`osgb` 无真实样例按设计 skip（工具链检查 0 错误）。主集 jobs 258–284 全部 succeeded；变体 job 277–284 全部 succeeded；失败检查 job 285（缺 `heightField` 的注册白模任务）最终 failed，派生 dataset 214 failed，`result_json={success:false,error,toolType,jobId}`，无 artifact_key/上传。清理：`{jobs:28,datasets:21,s3_objects:36,local_dirs:29,errors:[]}`，无残留。

| key | job | 派生数据集 | 结果摘要 |
| --- | --- | --- | --- |
| `white_model` | 258 | 194 ready | `models/194/tileset.json`（gis-models），3 文件 / 10307 B，srid 4326 |
| `model_to_3dtiles` | 259 | 未注册 | 3D Tiles 1.1 + `model.glb`，2 文件 / 2005 B，srid 4326 |
| `model_convert` | 260 | 195 ready | `toolbox/195/model.glb`（gis-models），1 文件 / 1172 B，srid 4326（workspace 默认，bbox null） |
| `pointcloud` | 261 | 196 ready | `models/196/tileset.json`，4 文件 / 47294 B，srid 4326 |
| `transform` | 262 | 197 ready | `models/197/tileset.json`，2 文件 / 1669 B，srid 4326 |
| `merge` | 263 | 198 ready | `models/198/tileset.json`（Node merge），5 文件 / 4569 B，srid 4326 |
| `compress` | 264 | 199 ready | `models/199/tileset.json`（upgradeTo11=true + webp + draco），2 文件 / 1329 B，srid 4326 |
| `tiles_package_zip_dir` | 265 | 未注册 | 6 文件 / 8884 B（`{z}/{x}/{y}.png` + `metadata.json`），srid 3857 |
| `imagery_tiles` | 266 | 200 ready | `tiles/200`（gis-cog），3 文件 / 1002 B，srid 3857 |
| `imagery_mosaic` | 267 | 201 ready | `cog/201.tif`（COG），1 文件 / 103707 B，srid 4326 |
| `imagery_clip` | 268 | 202 ready | `cog/202.tif`（COG+Alpha），1 文件 / 21729 B，srid 4326 |
| `imagery_nodata` | 269 | 203 ready | `cog/203.tif`（COG），1 文件 / 69513 B，srid 4326 |
| `terrain_tiles` | 270 | 204 ready | `terrain/204`（layer.json + 3 `.terrain`），4 文件 / 28045 B，srid 4326 |
| `terrain_mosaic` | 271 | 205 ready | `toolbox/205/terrain_mosaic.tif`（gis-terrain），1 文件 / 16140 B，srid 4326 |
| `dem_contour` | 272 | 206 ready | `toolbox/206/contours.gpkg`，1 文件 / 126976 B，srid 4326 |
| `vector_tiles` | 273 | 207 ready | `toolbox/207/parcels.mbtiles`，1 文件 / 16384 B，srid 4326 |
| `vector_simplify` | 274 | 208 ready | `toolbox/208/parcels.gpkg`，1 文件 / 106496 B，srid 4326 |
| `reproject_vector` | 275 | 209 ready | `toolbox/209/parcels.gpkg`（EPSG:4490），1 文件 / 106496 B，srid 4490 |
| `format_convert_vector` | 276 | 210 ready | `toolbox/210/parcels.kml`（EPSG:4326），1 文件 / 1997 B，srid 4326 |
| `tiles_package_mb_zip` | 277 | 211 ready | `toolbox/211/tiles.zip`，1 文件 / 6287 B，srid 3857 |
| `terrain_rgb` | 278 | 未注册 | `layer.json` + 3 个 `.png`，4 文件 / 1990 B，srid 4326 |
| `tiles_package_dir_mb` | 279 | 未注册 | `tiles.mbtiles`，1 文件 / 28672 B，srid 3857 |
| `imagery_mosaic_geotiff` | 280 | 未注册 | `mosaic.tif`（GeoTIFF），1 文件 / 103618 B，srid 4326 |
| `dem_contour_geojson` | 281 | 未注册 | `contours.geojson`（RFC 7946），1 文件 / 17586 B，srid 4326 |
| `vector_simplify_shp` | 282 | 未注册 | 5 个 Shapefile 伴生文件 + `parcels.zip`，6 文件 / 2639 B，srid 4326 |
| `reproject_raster` | 283 | 212 ready | `cog/212.tif`（EPSG:3857），1 文件 / 67646 B，srid 3857 |
| `format_convert_raster` | 284 | 213 ready | `cog/213.tif`（COG，保留 EPSG:4326），1 文件 / 68491 B，srid 4326 |

  所有注册任务：`result_json` 必含字段齐全且与 `task-meta.json` 对齐，产物文件清单/大小与 `files` 一致，`task-meta.json` 未上传；S3 对象集合/大小与 `files` 一一对应，派生数据集 `status=ready`、`artifact_key`/`srid`/`bbox`/`meta_json` 与结果一致。未注册任务无 S3 对象、无派生数据集行。`model_convert` 因无地理配准产生 `bbox=null` warning（srid 按 control plane 默认 4326 对齐）。

- **dataset 输入模式** run `20261227_124643`（`--only dataset_reproject,dataset_transform --cleanup`）：**2/2 通过**。`dataset_reproject` job 286（源 dataset 40 河流水系，vector/ready，`inputMode=dataset`、`inputPaths=[]`、非注册）→ `raw.gpkg` 147456 B、srid 4490；`dataset_transform` job 287（源 dataset 138 测试3DTiles，model_3d/ready，raw ZIP）→ `model.glb` 1560 B + `tileset.json` 644 B、srid 4326；两者 `task-meta.inputs[0].source=dataset`，源数据集 40/138 提交前快照与验证时逐字段一致（`unchanged=true`）。清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`。
- **OSGB**：无真实样例 → `osgb` skipped；`verify_osgb_toolchain` 0 错误（Node v24.22.0、`@haot/osgb-converter`、`node --check` 通过）；真实转换未验证。
- **首轮失败与修复**：首次主集 run `20261227_124222` 中仅 `model_convert` 失败：`dataset.srid=4326 != result_json.srid=None`（控制面/脚本预建派生数据集默认 srid=4326，而模型转换结果未写 srid）。修正为 workspace 默认 4326、dataset 模式沿用源数据集 srid，并补充 `georeferenced=false`/`srid` summary；重建镜像 run `20261227_124611` 通过。

#### 5.22.8 v1.9 历史联调验证记录

> **历史记录（v1.9 时点，非当前结果）**：以下为 v1.9 工具箱（当时 29 个算子、11 个 `toolbox_*`）的实机验证，供追溯；现行工具目录见 5.22.2，最新验收见 15.5 当前态。
>
> 实测时间 2026-12-27 19:28–19:36（CST）：控制面 `gis-console-server`（8081，jar 18:31:56）、PostgreSQL `gis-dev-postgis`/`gis_console`、RustFS `gis-dev-rustfs`、Worker 容器 `gis-processor`（9090，`deploy_default`）。完整证据在 `work/e2e_toolbox_report_20261227_113516.json`（主集）、`…_113532.json`（extras）、`…_113543.json`（dataset 模式）与 `work/e2e_main_console2.log`（`work/` 已 gitignore，不入库）。

**环境就绪与 cutover**

- **控制面**：`public.flyway_schema_history` 最新 `version=11, success=true`（18:30:40 应用）；`gis_core.gis_toolbox_settings` 存在且 0 行；`gis_jobs` 含 `task_name/output_dir/result_json`；`GET /api/v1/ping` 200、`/v3/api-docs` 含全部 `/api/v1/admin/toolbox/*` 路由。dataDir 为 `E:\projects\gis-console-server\data\toolbox`（`inputs/`、`outputs/{tiles3d,postprocess,imagery,terrain,vector}/`、`.tmp/` 已由控制面创建）。
- **镜像**：`gis-processor:0.1.0-v19`（ID `277b645aae64`，19:28:52 用冻结源码重建）；旧镜像 `gis-processor:0.1.0-v18`（`d2e633ddda22`）保留回滚；`gis-processor:0.1.0` 已指向新镜像。
- **19090 预检**（`scripts/dev_worker_container.ps1 -Action preview`）：`/healthz`、`/readyz` 200；`service.started.jobTypes` **29 个**（18 既有 + 11 个 `toolbox_*`）；Node `v24.22.0`；`/opt/toolbox-node/node_modules/{3d-tiles-tools,@haot/osgb-converter}` 与 `3d-tiles-tools/build/src/cli.mjs`、`osgb_convert.mjs`、`tiles_tools.mjs` 存在且 `node --check` 通过；`laspy 2.7.0 / Pillow 12.3.0 / pyproj` 可导入；`/app/toolbox` 对 UID 10001 可读写；预检容器已自动删除。
- **cutover（19:29:50）**：旧容器删除后按原参数（`--read-only`、`--cap-drop ALL`、`--security-opt no-new-privileges:true`、`/app/work` 2 GiB + `/tmp` 256 MiB tmpfs、`127.0.0.1:9090`、`--restart unless-stopped`、DB/S3 env 覆盖）启动新容器，并追加 `-v E:\projects\gis-console-server\data\toolbox:/app/toolbox`、`TOOLBOX_DATA_DIR=/app/toolbox`、`TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`；Worker ID `ded9a702d7e6-1-67efdebc`，`/readyz` 200，`jobTypes` 29。**回滚**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action rollback`（用 `v18` 镜像按旧参数重建，无工具箱挂载）；旧容器未保留，可随时回滚镜像。

**E2E 结果**（`scripts/e2e_toolbox.py`；提交前脚本检查运行中容器含 `TOOLBOX_DATA_DIR`；直插 `gis_jobs`/`gis_datasets`，不写 outbox）

- **主集** run `20261227_113516`（`--with-failure-check`）：**13/13 通过 + 失败检查通过**（19:30:02 提交，19:30:10 全部终态）。任务失败/注册结果：

| key | job | 派生数据集 | 结果摘要 |
| --- | --- | --- | --- |
| `white_model` | 210 | 163 ready | `models/163/tileset.json`（gis-models），3 文件 / 10307 B，bbox `[116.3905,39.9054,116.394,39.9066]`，1 warning（近似 LOD）；S3 3 对象 |
| `model_to_3dtiles` | 211 | 未注册 | `model.glb` + 3D Tiles 1.1 `tileset.json`，2 文件 / 2005 B，srid 4326；无 S3/数据集 |
| `pointcloud` | 212 | 164 ready | `models/164/tileset.json`，4 文件 / 47294 B（`tiles/*.pnts`），srid 4326；S3 4 对象 |
| `transform` | 213 | 165 ready | `models/165/tileset.json`，2 文件 / 1669 B（偏移+旋转+缩放），srid 4326；S3 2 对象 |
| `process_merge` | 214 | 166 ready | `models/166/tileset.json`（3d-tiles-tools merge，asset 1.1；`input_000/`、`input_001/`），5 文件 / 4566 B，1 warning（box 近似 bbox）；S3 5 对象 |
| `tiles_package_zip_dir` | 215 | 未注册 | 6 文件 / 8884 B（`{z}/{x}/{y}.png` + `metadata.json`，srid 3857）；无 S3/数据集 |
| `imagery_process` | 216 | 167 ready | `tiles/167`（gis-cog），3 瓦片 `0/0/0.png`、`1/1/0.png`、`2/3/1.png` / 1002 B，srid 3857；1 warning（gdal2tiles 极小范围 0 瓦片 → gdalwarp 补齐）；S3 3 对象 |
| `terrain_tiles` | 217 | 168 ready | `terrain/168`（gis-terrain），`layer.json` + 3 个 `.terrain`，4 文件 / 28045 B，srid 4326；1 warning（边缘采样说明）；S3 4 对象 |
| `vector_tiles` | 218 | 169 ready | `toolbox/169/parcels.mbtiles`（vector→gis-cog），1 文件 / 16384 B，srid 4326；S3 1 对象 |
| `format_reproject_vector` | 219 | 未注册 | `raw.gpkg`（EPSG:4490），1 文件 / 106496 B；无 S3/数据集 |
| `process_upgrade` | 220 | 未注册 | `tileset.json`（1.1）+ `tile.glb`，2 文件 / 1373 B，srid 4326 |
| `tiles_package_mb_zip` | 221 | 170 ready | `toolbox/170/tiles.zip`（postprocess→model_3d，gis-models），1 文件 / 6287 B，srid 3857；S3 1 对象 |
| `format_reproject_raster` | 222 | 171 ready | `cog/171.tif`（gis-cog），本地 `beijing_rgb.tif` 67483 B，srid 3857；`upload_cog` 单对象 |

  所有注册任务：`result_json` 必含字段齐全且与 `task-meta.json` 逐字段对齐（`task-meta.json` 额外含 `inputs`/`parameters`/`coordinateSystem`），产物文件集合/大小与 `files` 一致，`task-meta.json` 未上传；S3 对象集合/字节数与 `files` 一一对应；派生数据集 `status=ready`、`artifact_key`/`srid`/`bbox`/`meta_json`（`kind=toolbox`、`generator`/`toolboxTool`、`artifactKey`/`artifactBucket`/`artifactPrefix`、`taskMeta` 等）与结果一致。未注册任务：`registered=false`、`datasetId/artifactKey/bucket/prefix=null`、无 S3 对象、无派生数据集行。

- **失败语义**：`--with-failure-check` 的 job **223**（缺 `heightField` 的注册白模任务）最终 `failed`；`result_json={success:false,error,toolType,jobId}`；`error_message` 与派生数据集 **172** 的 `meta_json.toolboxError` 均为 `HandlerError: 缺少必填参数 heightField`，`artifact_key=null`、无上传。默认 `MAX_RETRIES=3`：重试期间任务回 `pending`、数据集保持 `processing`，仅耗尽后置 failed（与契约 §8.5 一致）。
- **vector_tiles 插曲**：首轮 run `20261227_113001` 中 job **204**（ds 159）失败 `未生成任何 MVT 瓦片`：E2E 样例地块仅约 200 m，而 zoom 设 0..2（z2 像素约 39 km），GDAL MVT 无可渲染要素 → 空瓦片。判定为**测试数据尺度问题**（非实现缺陷），将 E2E 参数改为 `minZoom=10, maxZoom=12` 后 job 218 通过；首轮其余 12 个成功任务与失败检查均通过（该轮数据已清理，报告保留）。
- **extras** run `20261227_113532`：**4/4 通过**（均非注册、无 S3/数据集）——`imagery_mosaic` job 224 → `mosaic.tif`（103459 B，srid 4326）；`imagery_clip` job 225 → `clip.png`（583 B，2 warnings：小范围瓦片/裁剪说明）；`terrain_rgb` job 226 → `0/0/0.png`、`1/1/0.png`、`2/3/1.png` + `layer.json`（4 文件 / 1990 B，1 warning）；`tiles_package_dir_mb` job 227 → `tiles.mbtiles`（28672 B，1 warning）。
- **dataset 输入模式** run `20261227_113543`：**2/2 通过**。`dataset_reproject` job **228**（源 dataset **40** 河流水系，vector/ready，`raw_key=raw/vector/a4f8…geojson` 在 gis-raw；`inputMode=dataset`、`inputPaths=[]`、`sourceDatasetId=40`、非注册、`targetFormat=gpkg`、`targetSrid=4490`）→ 输出 `raw.gpkg`（147456 B，srid 4490）；`task-meta.inputs=[{source:"dataset",datasetId:40,name:"河流水系",category:"vector",rawKey:"raw/vector/a4f8…geojson",artifactKey:null}]`；`result_json.inputMode=dataset`、`registered=false`。`dataset_transform` job **229**（源 dataset **138** 测试3DTiles-北京建筑，model_3d/ready，raw ZIP；`offsetX=5`）→ `model.glb`+`tileset.json`（2 文件 / 2204 B，srid 4326）；`inputs[0]=source:"dataset",datasetId:138,rawKey:"raw/model_3d/…zip",artifactKey:"models/138/tileset.json"`。脚本在提交前快照源数据集并在验证时逐字段比对 `status/raw_key/artifact_key/bbox/srid/meta_json/updated_at`：**40/138 均 `unchanged=true`**；清理后复查仍为 `ready`、`meta_json` 与 `updated_at` 未变。
- **OSGB**：无真实样例 → `osgb` **skipped**（不伪造任务/结果）；`verify_osgb_toolchain` 0 错误：容器 `node --version` = `v24.22.0`、`/opt/toolbox-node/node_modules/@haot/osgb-converter` 存在、`node --check /opt/toolbox-node/osgb_convert.mjs` 通过。真实 OSGB 转换未验证（需 `--osgb-sample <含 metadata.xml 的目录>`）。
- **清理**（`--cleanup-only`，19:36）：`{jobs:20, datasets:10, s3_objects:24, local_dirs:23, errors:[]}`；清理后 `e2e_v19%` 的 jobs/datasets 行=0、S3 残留对象=[]、本地 `inputs/e2e_v19_*` 与 `outputs/*/e2e_v19_*` 无残留；`gis_outbox` 总数 45 前后不变（e2e 未写 outbox）；源数据集 40/138 未变；报告文件保留在 `work/e2e_toolbox_report_*.json`（首轮 113001、最终主集 113516、extras 113532、dataset 113543）。

---

## 6. 队列契约

Worker 的队列相关行为由 `QUEUE_BACKEND` 选择：`rabbitmq`（默认，推荐集群）或 `postgres`（单机降级轮询）。**必须与控制面 `QUEUE_BACKEND` 保持一致**；否则控制面写入的任务不会被正确消费（例如控制面 `postgres` 时任务不会出现在 RabbitMQ；控制面 `rabbitmq` 时出站 Outbox 消息无人消费且 Worker 不轮询）。

### 6.1 消息体契约

RabbitMQ 主队列消息体是 UTF-8 JSON 对象，字段为 camelCase；当前控制面 Outbox 生产的内容与下表一致：

```json
{
  "jobId": 42,
  "datasetId": 7,
  "jobType": "build_cog",
  "traceId": "b7e2c1a4-5f0e-4c2a-9b1d-0f6a9c3e2d11"
}
```

| 字段 | 类型 | 必需 | 校验/说明 |
| --- | --- | --- | --- |
| `jobId` | 正整数（JSON number，非 bool） | 是 | 必须是 `> 0` 的整数；`gis_jobs.id` |
| `datasetId` | 正整数（JSON number，非 bool） | 是 | 必须是 `> 0` 的整数；`gis_datasets.id`；实际以抢占时数据库中的 `job.dataset_id` 为准 |
| `jobType` | 非空字符串 | 是 | 去首尾空白后不能为空；是否已注册在运行时判定 |
| `traceId` | 字符串或 `null` | 否 | 去首尾空白；空串视为缺失 |

- 消息体**不包含** `retry_count`、`attempt`、`run_id` 等字段：重试次数和所有权只以数据库 `gis_jobs` 为准，消息重复投递是幂等的。
- 未知字段被忽略；`jobId`/`datasetId` 为字符串、浮点数、布尔、缺失或 `<=0`，`jobType` 为空/非字符串，`traceId` 非字符串/`null`，或消息不是合法 UTF-8 JSON 对象时，消息被视为非法：记录 `rabbitmq.invalid_message_dead_lettered`，**直接拒绝进 DLQ**，不触碰数据库、不执行任务。
- 当前控制面的 Outbox 消息体会额外带 `traceId`；`X-Trace-Id` 头由 Outbox 投递器写入（如果有值），体与头可以同时存在。

### 6.2 Trace 优先级

`JobProcessor.handle_message()` 按以下优先级确定日志/跟踪用的 `traceId`：

1. AMQP 消息头 **`X-Trace-Id`**（大小写不敏感，兼容 `bytes`；去空白后非空）；
2. 消息体 **`traceId`**；
3. 数据库 `gis_jobs.trace_id`（**抢占成功之后**才回退读取；若抢占返回 `BUSY`/`TERMINAL`/`MISSING`/`EXHAUSTED` 且没有 `claim.job`，则不会回退到数据库值）；
4. 以上都缺失/为空时使用 `-`。

PG 轮询模式没有消息头和消息体，直接使用 `gis_jobs.trace_id`（缺失则 `-`）。选定后绑定到 structlog 上下文；任务结束会清理上下文，恢复基础字段（`traceId="-"`、`jobId=null`、`service`、`workerId`）。消息头/体/数据库中的 trace 只用于日志关联，不写回数据库。

### 6.3 RabbitMQ 拓扑

Worker 线程每次建立连接后都会**幂等声明**以下三个队列（即使本 Worker 只消费其中一个池，也会声明全部三个，避免仅有 light 池时 `heavy` 队列不存在导致控制面发布的消息被默认交换机丢弃）：

| 队列名 | 类型 | durable | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| `gis.jobs.light` | Quorum | 是 | `x-queue-type=quorum`、`x-dead-letter-exchange=""`、`x-dead-letter-routing-key=gis.jobs.dlq`、`x-delivery-limit=10000` | 仅 `probe`（包括其影像/矢量/地形/3D 模型分支）；当前控制面 `routeQueue` 只把 `probe` 路由到 light |
| `gis.jobs.heavy` | Quorum | 是 | 同上 | `ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer` 与 23 个 `toolbox_*`（17 现行单职责 + 6 废弃兼容），共 **40 个**重型任务 |
| `gis.jobs.dlq` | 经典队列 | 是 | 无额外参数 | 死信队列；本服务不消费 |

当前 Worker 注册的 **41 种** `job_type` 路由（18 个既有 + 17 个现行单职责 `toolbox_*` + 6 个废弃兼容；控制面数据工坊提交仅允许其中 17 个现行工具）：

| `job_type` | `gis_jobs.queue` | RabbitMQ 队列 | 本服务 |
| --- | --- | --- | --- |
| `probe` | `light` | `gis.jobs.light` | 已实现（矢量/影像/地形/3D 模型） |
| `ingest_vector` | `heavy` | `gis.jobs.heavy` | 已实现 |
| `build_cog` | `heavy` | `gis.jobs.heavy` | 已实现 |
| `build_imagery_tiles` | `heavy` | `gis.jobs.heavy` | 已实现（影像 → `gis-cog` 的 `tiles/{targetDatasetId}` XYZ 瓦片金字塔） |
| `ingest_imagery_tiles` | `heavy` | `gis.jobs.heavy` | 已实现（v1.8 直接重任务：预切片栅格瓦片 ZIP → `gis-cog` 的 `tiles/{datasetId}`，TMS→XYZ；忽略 `params_json`） |
| `build_terrain` | `heavy` | `gis.jobs.heavy` | 已实现（Terrain-RGB） |
| `ingest_terrain_tiles` | `heavy` | `gis.jobs.heavy` | 已实现（v1.8 直接重任务：预切片地形瓦片 ZIP + `layer.json` → `gis-terrain` 的 `terrain/{datasetId}`；Quantized-Mesh 或 Terrain-RGB；忽略 `params_json`） |
| `package_3dtiles` | `heavy` | `gis.jobs.heavy` | 已实现 |
| `extrude_3dtiles` | `heavy` | `gis.jobs.heavy` | 已实现（矢量面按高度字段挤出白模 → 派生 `model_3d` 目标数据集） |
| `convert_model_3d` | `heavy` | `gis.jobs.heavy` | 已实现（GLB/GLTF/OBJ/3D Tiles 转换 → `models/{targetDatasetId}/model.*` 或 `tileset.json`） |
| `ingest_three_model` | `heavy` | `gis.jobs.heavy` | 已实现（V7：上传 `model_3d` 的独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply` 由控制面按 `rawKey` 后缀自动分流到此；直接重任务、回写同一 dataset，原字节入库 `three/{datasetId}/...`；兼容旧 `three_model`） |
| `ingest_gravity_field` | `heavy` | `gis.jobs.heavy` | 已实现（直接重任务：重力数据 → `gravity/{datasetId}/manifest.json` + `frames/*.f32`） |
| `build_geology_model` | `heavy` | `gis.jobs.heavy` | 已实现（v1.9 直接重任务：`geology` 钻孔 `.zip/.csv/.xlsx` → 三维地质模型 `geology/{datasetId}/...`；`params.srid` 必填） |
| `reproject` | `heavy` | `gis.jobs.heavy` | 已实现（矢量/影像坐标系重投影 → 派生目标） |
| `simplify` | `heavy` | `gis.jobs.heavy` | 已实现（PostGIS 矢量抽稀 → 派生 `vector` 目标表） |
| `contour` | `heavy` | `gis.jobs.heavy` | 已实现（terrain DEM 等高线 → 派生 `vector` 目标表） |
| `clip` | `heavy` | `gis.jobs.heavy` | 已实现（矢量/栅格） |
| `buffer` | `heavy` | `gis.jobs.heavy` | 已实现（矢量） |
| `toolbox_imagery_tiles` | `heavy` | `gis.jobs.heavy` | v1.13 已实现（单/多输入影像切片；`tileSrid` 3857/4326、`nodataColor` 去边；`outputs/imagery/`） |
| `toolbox_imagery_mosaic` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；v1.13 下线，原多影像镶嵌 GeoTIFF/COG） |
| `toolbox_imagery_clip` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；v1.13 下线，原 GeoJSON 范围裁剪 GeoTIFF/COG） |
| `toolbox_imagery_nodata` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；v1.13 下线，原去黑边/可选 Alpha） |
| `toolbox_terrain_tiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（DEM → Quantized-Mesh / Terrain-RGB；`outputs/terrain/`） |
| `toolbox_terrain_mosaic` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（多 DEM 镶嵌 GeoTIFF；`outputs/terrain/`） |
| `toolbox_dem_contour` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（DEM 等高线 → GPKG/GeoJSON/SHP；`outputs/vector/`） |
| `toolbox_vector_tiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（矢量 → MVT；`outputs/vector/`） |
| `toolbox_vector_simplify` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（矢量抽稀简化 → GPKG/GeoJSON/SHP；`outputs/vector/`） |
| `toolbox_reproject` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（矢量/栅格坐标系重投影；`outputs/vector`/`imagery`/`terrain`） |
| `toolbox_format_convert` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（矢量/栅格格式转换，不重投影；`outputs/vector`/`imagery`） |
| `toolbox_white_model_3dtiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（矢量面按高度拉伸 → 3D Tiles 白模；`outputs/tiles3d/`） |
| `toolbox_model_to_3dtiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（OBJ/FBX/GLB/glTF/STL/PLY → 3D Tiles；`outputs/tiles3d/`） |
| `toolbox_model_convert` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（OBJ/FBX/GLB/glTF/STL/PLY → GLB/glTF/OBJ；`outputs/tiles3d/`） |
| `toolbox_pointcloud_3dtiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（LAS/LAZ/PLY → pnts 3D Tiles；仅 workspace；`outputs/tiles3d/`） |
| `toolbox_osgb_3dtiles` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（OSGB → 3D Tiles，Node 封装；仅 workspace；`outputs/tiles3d/`） |
| `toolbox_3dtiles_transform` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（3D Tiles 根变换矩阵纠偏；`outputs/postprocess/`） |
| `toolbox_3dtiles_merge` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（多 3D Tiles 合并；`outputs/postprocess/`） |
| `toolbox_3dtiles_compress` | `heavy` | `gis.jobs.heavy` | v1.12 已实现（Draco/WebP 压缩与可选升级 1.1；`outputs/postprocess/`） |
| `toolbox_tiles_package` | `heavy` | `gis.jobs.heavy` | v1.9 已实现（散列目录 / MBTiles / ZIP 互转；`outputs/postprocess/`） |
| `toolbox_imagery_process` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；旧影像复合算子） |
| `toolbox_3dtiles_process` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；旧 3D Tiles 复合算子） |
| `toolbox_format_reproject` | `heavy` | `gis.jobs.heavy` | 已废弃兼容（仅历史重试；旧格式互转/重投影算子） |

路由完全由控制面决定：`"probe".equals(jobType) ? light : heavy`。单机 `WORKER_QUEUES=light,heavy` 可同时消费两类；双池时 light 池只消费 `probe`，heavy 池承担其余 **40 个**算子。v1.5 的 `reproject`/`simplify`/`contour`、v1.6 的 `ingest_three_model`/`ingest_gravity_field`、v1.8 的 `ingest_imagery_tiles`/`ingest_terrain_tiles`、v1.9 的 `build_geology_model` 与全部 23 个 `toolbox_*`（17 现行 + 6 废弃兼容）均为 `heavy`；仅 `probe` 为 `light`。V7 当时不改变 15 个 job_type 与队列路由，只收敛 `gis_datasets.category` 为五类并按 `rawKey` 后缀在 `ingest_three_model`/`package_3dtiles` 间分流 `model_3d` 上传；当前共 **41 个 job_type**（`probe` + 40 个 heavy），附加上传分流：`imagery`/`terrain` 的 `.zip` 分别进入 `ingest_imagery_tiles`/`ingest_terrain_tiles`，`geology` 上传自动下发 `probe`。数据工坊任务的 `params_json` 封装与出图映射见 [5.22](#522-数据工坊v11317-个单职责工具)；RabbitMQ 消息体中的 `datasetId` 对不注册数据集的 toolbox 任务允许为 `null`（控制面 Outbox 与 Worker 消息校验均已兼容）。

- 队列名硬编码在 [`queue/rabbitmq.py`](src/gis_processor/queue/rabbitmq.py)（`MAIN_QUEUE_NAMES` / `DLQ_NAME`）；`RABBITMQ_VHOST` 可配置。控制面的 Outbox 也使用相同的队列名。**同一 vhost 内已存在同名但参数不同的队列**时，声明会失败（`PRECONDITION_FAILED`），见 [17.5](#175-rabbitmq-报-precondition_failed)。
- **`x-delivery-limit=10000` 的原因**：业务重试上限完全由数据库 `retry_count`/`MAX_RETRIES` 控制，而 Quorum 队列每次重投（包括 `BUSY` 重入队、停机重入队、连接断开后的 unacked 重投）都会增加投递计数；若该阈值接近业务重试次数，合法任务可能在业务重试尚未耗尽前就被 Broker 自动送入 DLQ。因此将底层安全阈值设得足够高（10000），只作为兜底；它**不是**业务重试次数。
- 未配置 message TTL、`x-max-length`、`x-overflow`、`x-single-active-consumer`；不会因 TTL/长度/单活消费者策略死信。
- 每个消费者线程拥有**独立的 AMQP 连接与 channel**（`WORKER_CONCURRENCY` 个线程即最多 N 条连接）；`RABBITMQ_PREFETCH_COUNT` 默认 1，`auto_ack=false`，回调内同步执行任务，因此 ACK/NACK 总在连接所属线程发生。连接断开后按 `RABBITMQ_RECONNECT_DELAY_SECONDS` 重连；未确认消息由 Broker 重新投递，配合 DB 原子抢占与租约保证幂等。
- 控制面通过默认交换机（routing key = 队列名）发布；Worker 不向主队列发布；死信经 `x-dead-letter-exchange=""` + routing key `gis.jobs.dlq` 路由到 DLQ。
- 权限要求：RabbitMQ 用户需要对三个队列具备 configure/write/read（声明、发布/消费、ACK）权限；控制面用户需要 write 到两个主队列（Outbox）。Worker 的消费者还需要 read。当前代码不暴露 AMQP TLS 参数（连接为普通 AMQP），生产需依赖可信网络/服务网格与网络策略。

### 6.4 消息结算（ACK / NACK）与 `JobOutcome`

`JobOutcome` 定义于 [`worker.py`](src/gis_processor/worker.py)；RabbitMQ 消费者 `_settle()` 的映射如下：

| `JobOutcome` | 典型触发 | RabbitMQ 结算 | 数据库效果 |
| --- | --- | --- | --- |
| `SUCCEEDED` | 抢占成功、算子成功、`complete_job_success` 返回 true | `basic_ack` | `gis_jobs=succeeded`、`progress=100`、对应 `gis_datasets` 更新 |
| `RETRY` | 抢占时数据库异常；`ClaimOutcome.BUSY`（他人在租约内持有）；失败回写返回“还有重试额度”；普通失败（未耗尽）；`release_for_shutdown` 自身数据库异常；处理器未预期异常兜底 | 按消费者实例退避：等待 `min(_next_retry_delay, RABBITMQ_BUSY_RETRY_MAX_SECONDS)`（初始为 `RABBITMQ_BUSY_RETRY_SECONDS`）后 `basic_nack(requeue=True)`；等待后翻倍并封顶。`SUCCEEDED/SKIPPED/CANCELED/LOST/FAILED` 结算时重置为起始值 | 若 `fail_job` 成功：`pending`、`worker_id/lease=null`、`progress=0`、`retry_count` 不变（已含本次 attempt）；`BUSY`/抢占异常则不改库；由重投后重新抢占（会再将 `retry_count+1`） |
| `FAILED` | 失败回写返回“已耗尽”；`ClaimOutcome.EXHAUSTED`（`retry_count>=MAX_RETRIES` 或抢占时数据集缺失）；非法消息（消费者直接按 FAILED 结算，不经过 `JobProcessor`） | `basic_nack(requeue=False)` → 经 DLX 进入 `gis.jobs.dlq` | 耗尽：`gis_jobs=failed`、`gis_datasets=failed`；`EXHAUSTED`：由 Repository 标记 `failed`/数据集 `failed`；非法消息：无数据库副作用 |
| `CANCELED` | 心跳/续租发现 `gis_jobs.status='canceled'`，取消信号使 GDAL/算子中止 | `basic_ack` | Worker 不再写库；数据库保持控制面设置的 `canceled`（`lease_until` 仍可能是旧值，但终态不再被抢占） |
| `SKIPPED` | 抢占返回 `TERMINAL`（`succeeded/failed/canceled`）或 `MISSING`；重复投递的旧消息 | `basic_ack` | 不改库；不重复执行 |
| `RELEASED` | 停机宽限期耗尽、或抢占成功后才发现已请求停机：`release_for_shutdown` 成功 | `basic_nack(requeue=True)`（**不等待** busy delay） | `pending`、`worker_id/lease=null`、`progress=0`、`error_message=null`、`retry_count=GREATEST(retry_count-1,0)` |
| `LOST` | 心跳/续租发现租约或所有权丢失；完成/失败回写返回失去所有权；`release_for_shutdown` 失败 | `basic_ack` | Worker 不改库（避免旧 Worker 覆盖新 Worker/取消结果）；旧消息 ACK 丢弃 |

补充：

- 收到停机请求后，RabbitMQ 消费者在启动新任务前会先取消当前 consumer 并把该 delivery 按 `RETRY` 结算（`requeue=True`），不抢占数据库；若停机时消息仅在客户端缓冲中未投递，连接关闭后 Broker 会重新入队。
- 消费者解析消息或调用处理器时若出现未捕获异常：非法消息走 `FAILED` 直接 DLQ；处理器异常兜底为 `RETRY` 重入队。单个任务/消息的异常不会让消费线程退出（连接级异常除外，重连循环处理）。
- 重试回队使用 `basic_nack(requeue=True)`，没有延迟队列/TTL。每个 RabbitMQ 消费者实例在内存中维护 `_next_retry_delay`（初始为 `RABBITMQ_BUSY_RETRY_SECONDS`）：每次 `RETRY` 结算前等待 `min(_next_retry_delay, RABBITMQ_BUSY_RETRY_MAX_SECONDS)`，等待后翻倍并封顶；`SUCCEEDED`/`SKIPPED`/`CANCELED`/`LOST`/`FAILED` 结算时重置为起始值。等待发生在该消费者线程内（阻塞该线程；`shutdown.wait(delay)` 在停机请求后立即返回；`prefetch_count=1` 时它本来也一次只处理一条）。`RELEASED`（停机释放）立即 `basic_nack(requeue=True)`，不等待；当前实现也不重置该实例的退避值。退避状态是**每个消费者实例、跨消息**的，不按 `jobId` 持久化；消息重投到另一个消费者/另一个 Pod 时，从那个实例自己的当前值开始（同一任务不会因退避而被延迟队列精确调度；若持续 BUSY，同一实例的等待会从 0.5s 逐步增长到 2s 封顶，默认值）。
- 指标口径提示：`gis_jobs_total` 只在 `SUCCEEDED`/`FAILED`/`CANCELED` 以及抢占即 `EXHAUSTED` 时递增；`RETRY`、`SKIPPED`、`RELEASED`、`LOST` 不递增。`gis_job_duration_seconds` 记录每次实际执行尝试（`_execute_claimed`），抢占即 `EXHAUSTED` 不计时。

### 6.5 DLQ 触发条件

消息进入 `gis.jobs.dlq` 的条件（任一）：

1. **业务重试耗尽**：本次 attempt 失败后 `attempt >= MAX_RETRIES`，或重投时 `claim_job` 发现 `retry_count >= MAX_RETRIES`（`ClaimOutcome.EXHAUSTED`）→ `FAILED` → `basic_nack(requeue=False)`。
2. **非法消息**：JSON/字段校验失败，消费者直接 `FAILED` 结算（无数据库副作用）；与 `job_type` 是否已实现无关。
3. **抢占即发现数据集缺失**：任务被标记 `failed`（`error_message="dataset not found for job"`），返回 `EXHAUSTED` → `FAILED` → DLQ；不更新不存在的 dataset。
4. **Quorum `x-delivery-limit=10000` 兜底**：消息因反复 `RETRY`（例如数据库 schema 错误导致抢占持续抛异常）或长期 `BUSY`/未确认重投，投递次数达到 10000 时由 Broker 自动死信（典型场景：`gis_core.gis_datasets` 缺列/表不存在或 `gis_core.gis_jobs` 缺 V2 列，见 [8.4](#84-布局探测时机与失败表现)）。

DLQ 是普通持久化经典队列，**本服务没有任何 DLQ 消费者**；死信会保留原消息体、properties 与 headers（包括 `X-Trace-Id`）以及 Broker 的 `x-death` 等信息。DLQ 的消息不会自动重试或恢复数据库状态；排查与重放见 [14.2–14.3](#142-dlq-检查与消费建议)。

### 6.6 PostgreSQL 轮询模式（`QUEUE_BACKEND=postgres`）

单机/降级模式不依赖 RabbitMQ：控制面直接插入 `gis_core.gis_jobs` 行（当前控制面的 `postgres` 后端不会启动 Outbox 投递器），Worker 按 `PG_POLL_INTERVAL_SECONDS` 轮询。

- `PostgresPoller`（每个消费者线程一个实例，`WORKER_CONCURRENCY` 个）循环执行 `claim_next_job`：
  - 条件是 `queue = ANY(WORKER_QUEUES)`、`retry_count < MAX_RETRIES`、且 `status='pending'` 或（`status='running'` 且 `lease_until IS NULL OR lease_until < now()`）；
  - 在单个短事务中用 `FOR UPDATE SKIP LOCKED` 选出 `ORDER BY created_at ASC, id ASC` 的第一条并 `UPDATE ... RETURNING` 置为 `running`、`worker_id`、`lease_until`、`retry_count+1`、`progress=0`、`error_message=NULL`、`started_at=COALESCE(started_at, now())`、`finished_at=NULL`；
  - 多个线程/多个 Pod 并发时由 `SKIP LOCKED` 保证不重复抢占；没有可执行任务时等待 `PG_POLL_INTERVAL_SECONDS`（可被停机立即唤醒）。
- **`fail_exhausted_jobs` 回收**：每隔 `RECOVERY_CHECK_INTERVAL_SECONDS` 调用一次，将满足以下条件的任务置为 `failed`（并写 `finished_at=now()`）且同步把对应 `gis_core.gis_datasets` 置 `failed`：`queue IN WORKER_QUEUES`、`status IN ('pending','running')`、`retry_count >= MAX_RETRIES`，且（`status='pending'` 或 `lease_until IS NULL` 或 `lease_until < now()`）。`error_message` 保留已有值，否则填 `"retry limit exceeded"`。它回收的主要场景：**最后一次 attempt（retry_count 已等于上限）执行中 Worker 崩溃**、或控制面把已耗尽任务重试回 `pending` 却未清零 `retry_count`；`claim_next_job` 因 `retry_count < MAX_RETRIES` 永远选不到这些行，需要该回收器兜底。任务执行中正常失败到上限时由 `fail_job` 立即置 `failed`，不必等回收器。
- 没有消息、`X-Trace-Id`、DLQ 概念；`traceId` 来自 `gis_core.gis_jobs.trace_id`。没有 `BUSY` 抢占结果（被持有且租约未过期的行直接被 `SKIP LOCKED`/条件过滤掉）；重试回 `pending` 后由下一轮轮询重新抢占；`started_at` 保留首次开始时间，`finished_at` 在非终态为空。
- 取消仍由控制面更新 `gis_core.gis_jobs.status='canceled'`（控制面同时写 `finished_at`），Worker 心跳发现后终止执行；PG 模式无消息可 ACK，取消后该行不再满足抢占条件。
- 若控制面为 `postgres` 而本服务误设为 `rabbitmq`：任务会一直留在 `pending`（没有消息），Worker 只会空等或连接 RabbitMQ；反之控制面 `rabbitmq` 而本服务 `postgres`：虽然 Worker 可能直接抢到 `pending` 行，但控制面同时还会通过 Outbox 发布消息，消息可能被其他/后续 RabbitMQ Worker 收到并因终态/占用被跳过或造成额外的投递计数；**不要混用**。
- 控制面 RabbitMQ 模式下，Worker 启动时不会自动创建控制面 Outbox 或 `gis_jobs` 行；它只负责消费/抢占已有任务。

---

## 7. 任务生命周期

### 7.1 状态与抢占条件

`gis_core.gis_jobs.status` 取值：`pending` / `running` / `succeeded` / `failed` / `canceled`（终态为后三者）。`retry_count` 是“**已经开始执行的 attempt 数**”，不是“失败后重试次数”。V2 的 `started_at`/`finished_at` 随状态机维护（详见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)）。

```text
pending ──(claim: retry_count+1, started_at=COALESCE(started_at,now()), finished_at=NULL)──▶ running
running ──成功回写: finished_at=now()───────────────────────────────────────────────────────▶ succeeded
running ──失败且 attempt < MAX_RETRIES（fail_job: finished_at=NULL，保留 started_at）─────────▶ pending
running ──失败且 attempt >= MAX_RETRIES（fail_job: finished_at=now()）───────────────────────▶ failed（dataset=failed）
running ──停机宽限耗尽/开始前已停机（release_for_shutdown: finished_at=NULL）────────────────▶ pending（retry_count-1）
pending/running ──控制面 cancel: finished_at=now()───────────────────────────────────────────▶ canceled（终态）
```

**原子抢占**（`claim_job`，RabbitMQ 模式）：

```sql
UPDATE gis_core.gis_jobs
SET status='running', worker_id=%s,
    lease_until=now() + make_interval(secs => %s),
    retry_count=retry_count + 1, progress=0, error_message=NULL,
    started_at=COALESCE(started_at, now()), finished_at=NULL, updated_at=now()
WHERE id=%s
  AND retry_count < %s
  AND (status='pending'
       OR (status='running' AND (lease_until IS NULL OR lease_until < now())))
RETURNING ...;
```

- 时间条件使用**数据库 `now()`**，避免多 Worker 时钟漂移；`PG` 轮询的 `claim_next_job` 使用同一条件并在一个 `UPDATE ... FROM (SELECT ... FOR UPDATE SKIP LOCKED)` 中完成。`started_at` 只在首次抢占时写入，后续 attempt 保留首次值；每次抢占都清空 `finished_at`。
- `retry_count` 在抢占时 +1，因此 `attempt`（传给后续所有权校验/回写的值）从 1 开始，等于 `retry_count`。**最大尝试次数 = `MAX_RETRIES`**（默认 3，即最多 attempt 1、2、3；不是 1 次初始 + 3 次重试 = 4 次）。达到上限前每次失败回 `pending`；第 `MAX_RETRIES` 次失败直接 `failed`。
- 抢占失败分类（`ClaimOutcome`）：
  - `CLAIMED`：抢占成功并带回 `job` + `dataset`；
  - `TERMINAL`：已是 `succeeded/failed/canceled` → `SKIPPED`；
  - `MISSING`：任务行不存在 → `SKIPPED`；
  - `BUSY`：`running` 且租约未过期 → `RETRY`（延迟重入队；不增加 `retry_count`，因为未执行抢占 UPDATE）；
  - `EXHAUSTED`：任务可抢占（pending 或租约过期）但 `retry_count >= MAX_RETRIES`；Repository 将其置 `failed`（写 `finished_at=now()`）并把数据集置 `failed`（错误信息保留原值或 `"retry limit exceeded"`），消费者按 `FAILED` → DLQ。
  - 若抢占成功但关联数据集不存在：Repository 将任务置 `failed`（`"dataset not found for job"`，写 `finished_at=now()`）并返回 `EXHAUSTED`，消费者按 `FAILED` → DLQ；不修改数据集（不存在）。
- 抢占（UPDATE + 读数据集）在同一连接/事务内完成；之后的事务不覆盖 GDAL 执行过程，数据库只在短操作中持有连接。

### 7.2 attempt 身份、`worker_id` 与“`run_id`”

- 本服务**没有 `run_id` / `attempt_id` 字段或消息字段**。一次执行尝试的所有权与幂等键是三元组：**`(job_id, worker_id, retry_count)`**，其中 `retry_count`（即 attempt）在抢占时递增；`renew_lease`、`update_progress`、`complete_job_success`、`fail_job`、`release_for_shutdown` 都要求 `status='running' AND worker_id=? AND retry_count=?` 同时匹配。失去所有权（被取消、租约过期后被其他 Worker 重新抢占并递增 retry_count 等）后，旧 Worker 不能续租、不能写进度、不能覆盖成功/失败状态。
- `worker_id` 来源：`WORKER_ID` 环境变量；未设置/空白时默认 `<hostname>-<pid>-<8位随机hex>`；数据库列 `worker_id varchar(120)`，自定义值应不超过 120 字符。K8s 清单通过 Downward API 注入 `WORKER_ID=metadata.name`（Pod 名 ≤63 字符），便于日志/DB 关联。日志上下文中的 `workerId` 也取该值。
- RabbitMQ 消息不携带 attempt；同一 `jobId` 的重复/延迟消息依靠抢占条件幂等：终态直接 `SKIPPED` ACK；租约内 `BUSY` 重入队；租约过期后才可能被重新抢占（此时 retry_count 再 +1，旧 Worker 后续回写会因 attempt 不匹配而失败/被丢弃）。因此**同一任务在任意时刻至多一个 Worker 拥有有效租约**。
- 任务临时目录只按 `job_id` 命名：`{WORK_DIR}/job_{job_id}/`，不带 attempt/worker 后缀；新尝试开始前如果同名残留目录存在，会先删除再重建（`job.stale_dir_removed` 告警）。

### 7.3 租约与心跳

- 抢占时 `lease_until = now() + LEASE_TTL_SECONDS`（默认 60s）。配置校验要求 `LEASE_TTL_SECONDS >= 2 * HEARTBEAT_INTERVAL_SECONDS`（默认 60 >= 20），防止一次心跳抖动导致租约被他人抢占。
- 每个运行中的任务有一个后台心跳线程（`_LeaseHeartbeat`，线程名 `gis-heartbeat-{job_id}`），每 `HEARTBEAT_INTERVAL_SECONDS`（默认 10s）调用 `renew_lease`：
  - 成功：`lease_until` 刷新为 `now() + LEASE_TTL_SECONDS`，同时把当前内存进度以 `GREATEST(progress, 当前值)` 持久化；`updated_at=now()`。
  - 失败（`LeaseRenewal.LOST`）：说明任务已不属于当前 Worker（被取消以外的情况）；触发取消原因为 `lease_lost`，GdalRunner 终止子进程；本次尝试返回 `LOST`，**不写库**；RabbitMQ 下 ACK 丢弃旧消息（新持有者有自己的消息/租约）。
  - 返回 `CANCELED`（数据库中 `status='canceled'`）：触发取消原因 `canceled`，终止子进程并返回 `CANCELED`；ACK 旧消息，数据库保持 `canceled`。
  - 数据库异常：记录 `job.heartbeat_failed` 并继续下一次心跳；若持续失败导致租约过期，其他 Worker 可能重新抢占（旧 Worker 后续回写会因所有权不匹配被拒绝）。心跳线程在任务结束时停止并 `join(timeout=5s)`；极端阻塞会记录 `job.heartbeat_join_timeout`。
- 看门狗线程（`_watch_grace`，名称 `gis-grace-{job_id}`）：仅在**收到停机请求后**等待 `grace_remaining()`；宽限期到仍有任务未结束则触发取消原因 `shutdown`，GdalRunner 会终止 GDAL 子进程组。未停机时看门狗不做超时判断；单条 GDAL 命令超时由 `TASK_TIMEOUT_SECONDS` 控制。
- Worker 崩溃/被强杀时来不及释放租约：`running` 行在 `lease_until` 过期后可被重新抢占。RabbitMQ 连接断开后其未 ACK 消息由 Broker 重投；PG 模式由轮询器按过期租约重新抢占。此时 `retry_count` 已在崩溃前那次抢占时 +1（崩溃可能消耗一次 attempt，这是当前语义）。

### 7.4 续租与进度

- 进度值来源：算子调用 `ctx.report_progress(percent)` → `JobProcessor._on_progress`：非整数/非法值忽略并告警；先钳制到 `[0,100]`；在进程内锁保护下，只有**严格大于**本次尝试已记录值才接受，因此同一尝试内进度单调；随后立即调用 `update_progress`（SQL：`progress = GREATEST(progress, %s)` 且校验 `status='running' AND worker_id=? AND retry_count=?`），所以即使内存回调顺序错乱或重试，数据库也不会回退。更新失败只记录 `job.progress_update_failed`，不会使任务失败；心跳会把内存中的最新值再同步一次。
- 注意：`update_progress` 的 `GREATEST` 只保证同一行当前 progress 不被降低；新 attempt 抢占时会把 progress 重置为 0，所以各 attempt 之间进度重新从 0 开始。成功回写置 100；失败回 `pending` 时 `fail_job` 置 0；最终失败保留最后进度；停机释放置 0。
- 进度上报不是节流的定时器：每次检查点调用都会尝试一次数据库短更新（`progress <= 当前值` 的直接跳过）。`gdal.command_poll_seconds` 决定 GdalRunner 轮询子进程/取消的间隔，与进度无关。

### 7.5 失败、重试与耗尽

- `fail_job` 在一个事务中对 `gis_core.gis_jobs` 行 `FOR UPDATE`，再次确认 `running` + `worker_id` + `retry_count`；不匹配返回 `FailureOutcome.LOST`（不写库）。匹配后：
  - `attempt < MAX_RETRIES`：`pending`、`worker_id=NULL`、`lease_until=NULL`、`progress=0`、`error_message=截断后的消息`、`finished_at=NULL`（`started_at` 保留），`retry_count` 保持不变（本次已计入）；返回 `RETRY`（RabbitMQ 重入队 / PG 下一轮轮询）。
  - `attempt >= MAX_RETRIES`：`failed`、保留 `error_message`、`lease_until=NULL`、`finished_at=now()`（`started_at` 保留）；同时 `gis_core.gis_datasets.status='failed'`；返回 `EXHAUSTED` → `JobOutcome.FAILED`（RabbitMQ 拒绝进 DLQ）。
- `fail_job` 本身数据库异常时，`_record_failure` 返回 `RETRY`：数据库可能仍是 `running`，租约到期后可被重新抢占；不会立即进 DLQ。若 `fail_job` 以外的生命周期代码抛未预期异常，`_execute_claimed` 的兜底也会尝试 `_record_failure`。
- 失败后数据集状态：未耗尽时保持原值（通常是 `processing`）；耗尽时置 `failed`。成功时由算子回写 `ready`。
- 重试消耗 `retry_count`：RabbitMQ 业务失败后 redeliver 会再次 `claim_job` 并 +1；PG 模式回 `pending` 后下次 `claim_next_job` +1。`BUSY` 不 +1；停机 `RELEASED` 会 -1（不消耗业务重试额度）；Worker 崩溃则可能已 +1。
- 取消语义：控制面 `cancel` 仅把 `pending/running` 置 `canceled` 并写 `finished_at=now()`（不直接通知 Worker、不删除 MQ 消息）。运行中的 Worker 最迟在下一次心跳（默认 10s）发现并终止 GDAL；Pending 的任务在消息被投递时因 `TERMINAL` 被 ACK 跳过；尚未被抢占的 PG `pending` 行不再被选中。Worker 不会覆盖取消行的 `finished_at`/其它字段。取消不会把数据集置 `failed`，也不会回滚已开始的 PostGIS 写入（`ingest_vector` 可能已建表）；需要由控制面/运维决定清理。

### 7.6 优雅停机（SIGTERM / SIGINT）

1. 信号处理函数只把 `signum` 写入标志位；主循环（每 0.2s 检查）发现后调用 `ready.clear()`（`/readyz` 变 503）并 `shutdown.request()`；**首次请求时刻被冻结**，宽限期不会因重复信号顺延。
2. 消费者不再开始新任务：
   - RabbitMQ：当前回调（若有）先执行完并按结果结算；`process_data_events` 循环退出；取消 consumer、关闭连接；未投递/未确认的消息由 Broker 重新入队。停机后新到达的 delivery 若仍进入回调，会先取消 consumer 并按 `RETRY` 重新入队，不抢占 DB。
   - PG 轮询器：退出轮询循环；若正在执行某次抢占的任务，等待其完成或看门狗取消；已抢占但尚未执行的任务会在 `_execute_claimed` 开头发现停机并走 `_release_for_shutdown`。
3. 在途任务：收到停机时若任务能在 `GRACEFUL_SHUTDOWN_SECONDS`（默认 60s）内完成，正常回写成功（`finished_at=now()`）；若宽限耗尽，看门狗触发 `shutdown` 取消，GdalRunner 每 `GDAL_COMMAND_POLL_SECONDS` 检查一次取消并终止 GDAL 进程组（先 SIGTERM，2s 后 SIGKILL；Windows 用 `taskkill /T /F`），随后 `release_for_shutdown` 把任务释放回 `pending`：`worker_id=NULL`、`lease_until=NULL`、`progress=0`、`error_message=NULL`、`finished_at=NULL`（`started_at` 保留）、`retry_count=GREATEST(retry_count-1,0)`。这样部署/缩容不会消耗业务重试次数。RabbitMQ 下 `RELEASED` 立即 NACK 重入队；PG 下任务已是 `pending`，其他 Worker 下一轮即可抢占。`build_terrain`/`build_imagery_tiles` 的逐瓦片循环、`upload_directory` 的逐文件循环、`clip`/`buffer`/3D 校验的检查点、`extrude_3dtiles` 的导出/收集/构建/上传循环，以及 `convert_model_3d` 的下载/解包/逐图元解析/复制/上传循环都会调用取消检查：停止生成/上传剩余文件并抛 `TaskCanceledError`；**已上传对象、已覆盖的 PostGIS 表/COG/白模前缀/转换前缀不会回滚**（重试会重做/覆盖）。
4. 主线程等待所有消费者线程退出，等待上限为 `GRACEFUL_SHUTDOWN_SECONDS + 15s`（`_SHUTDOWN_JOIN_MARGIN_SECONDS`）；超时记录 `service.shutdown_join_timeout` 后继续收尾（停止探针、关闭连接池与 S3 客户端），进程以 0 退出。之后如果仍有 daemon 线程/子进程，依赖容器运行时在 `terminationGracePeriodSeconds` 到期后回收；因此运行时宽限期必须留足：**K8s 建议 90s > 60s + 15s 余量**。Compose 的 `stop_grace_period` 默认 90s，若调大 `GRACEFUL_SHUTDOWN_SECONDS` 需同步调大 `WORKER_STOP_GRACE_PERIOD`。
5. 若启动阶段（依赖等待中）收到停机信号：清 ready、停止等待并以 0 退出（记录 `service.stopped_before_ready`）。若依赖始终不可用且未收到信号：进程保持存活，`/healthz` 200、`/readyz` 503，按 `STARTUP_RETRY_SECONDS` 重试；没有独立的启动超时。
6. **不要添加 preStop sleep**：本服务没有业务 HTTP 流量需要从负载均衡摘除；K8s 直接向主进程发 SIGTERM，Worker 立即开始协作停机。额外的 sleep 会让有效宽限时间减少（并且信号通常要等 preStop 结束后才发送）。`/readyz` 在停机开始时即变 503，但 K8s 不会因为 readiness 自动阻止 SIGTERM，因此终止时间由 `terminationGracePeriodSeconds` 决定。

### 7.7 任务目录与清理

- `JobContext` 创建并保证存在：`{WORK_DIR}/job_{job_id}/input`、`/scratch`、`/output`；子目录按需使用：
  - `input/source{suffix}`：下载的原始文件（`convert_model_3d` 同样写到 `input/source{suffix}`，其 ZIP 解压到 `input/extracted/`；`build_imagery_tiles` 使用 `input/source_cog{suffix}` 或 `input/source_raw{suffix}`）；`input/extracted/`：ZIP 解压结果；
  - `scratch/warped.tif`（build_cog）、`scratch/probe/wgs84.geojson`（probe 非 4326 矢量）、`scratch/warped_3857.tif` 与 `scratch/dem.bin`（build_terrain）、`scratch/gdal2tiles/`（build_imagery_tiles 的 `gdal2tiles` 原始输出；`gdalwarp` 回退直接写 `output/tiles/`）、`scratch/clipped.tif`、`scratch/clip.geojson`、`scratch/source.geojson`（clip）；
  - `output/cog/{dataset_id}.tif`（build_cog / 栅格 clip 上传前的 COG）、`output/terrain/layer.json` 与 `output/terrain/{z}/{x}/{y}.png`（build_terrain）、`output/tiles/{z}/{x}/{y}.{png|webp|jpg}`（build_imagery_tiles → `gis-cog` 的 `tiles/{targetId}`）、`output/models/`（`package_3dtiles` 单模型封装的 `tileset.json` + `model.glb|gltf`，ZIP 包直接上传解包目录中根 `tileset.json` 所在目录；`extrude_3dtiles` 的 `tileset.json` + `tiles/{i}.b3dm`）、`output/convert/`（`convert_model_3d` 的 `model.{glb,gltf,obj}` 或 `tileset.json` + `model.glb`）。`extrude_3dtiles` 不使用 `input/`/`scratch/`（源表直接只读导出到内存）。
- `WORK_DIR` 必须是可写的本地目录（容器内 `/app/work`；本地默认 `./work`，相对启动时 CWD 解析为绝对路径）。每次尝试开始前如发现 `{WORK_DIR}/job_{job_id}` 残留会先删除（`job.stale_dir_removed`）；无论成功、失败、取消、租约丢失还是停机释放，`finally` 都会调用 `shutil.rmtree` 删除整个任务目录（最多重试 3 次，间隔 0.2s * 次数；最终失败记录 `job.cleanup_failed`，不改变任务结果）。运行中的 `job_*.tmp`/`ingest_*` 等临时文件也应放在 `job_dir` 内，随目录清理。
- 不要跨任务/跨 Worker 共享 `WORK_DIR`；不同 Pod 的 emptyDir 相互独立。宿主/节点级清理只需处理极端残留（如进程被 SIGKILL），同名 `job_{id}` 会在下次同 ID 重试时自动清除，但其他已终止任务 ID 的目录不会自动回收（正常流程不应残留）。

---

## 8. 数据库契约与兼容性（V1.2 / V3 三层 Schema，重要）

`gis-processor` 不执行迁移（没有 Flyway/Alembic），启动时仅以 `SELECT 1` 检查数据库连通性；在首次抢占/读取数据集时，从 `information_schema.columns` 探测 **`gis_core.gis_datasets`** 的实际列布局并缓存。当前控制面（`gis-console-server`，Flyway 当前 **`V1`–`V11`**）采用 **V3 三层 Schema**（`V4`–`V7` 扩展 `gis_layers`/`gis_datasets.category` 的服务类型与类别、不改变 `gis_jobs` 结构；**`V8__geology_model_and_styles.sql`** 新增 `geology` 类别与地质模型存储；`V9`/`V10` 为控制面文件夹与 API Key 权限迁移；Worker 不访问 `gis_layers`）。**`V7__merge_three_model_into_model_3d.sql`** 将 `gis_datasets.category` 从 V6 的六类收敛为 **五类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`，已有 `three_model` 行 UPDATE 为 `model_3d`；v1.9/V8 新增第六类 **`geology`**；`gis_layers.service_type` 仍保留 `three_model`（供 `model_3d` 按协议发布 3D Tiles 或 Three.js 单体模型）；用户文案「重力数据」收敛为「重力数据」，资产名仍 `gravity_field`。业务元数据与任务编排在 `gis_core`，矢量空间表在 `gis_data`，`public` 只保留认证/API Key 与 Flyway 历史。Worker 只访问 `gis_core` 与 `gis_data`，**不访问 `public`**，也不支持把业务表放在其它 schema；schema 名固定，不提供 `DB_SCHEMA` 之类配置。

### 8.0 V1.2 / V3 三层 Schema 与访问边界

| Schema | 主要对象 | Worker 访问 |
| --- | --- | --- |
| `public` | `users`、`gis_api_keys`、`flyway_schema_history` | **不访问**（不查询、不写入；认证/API Key 属控制面职责） |
| `gis_core` | `gis_datasets`、`gis_layers`、`gis_jobs`、`gis_outbox` | 只读写 **`gis_core.gis_datasets`** 与 **`gis_core.gis_jobs`**；不读写 `gis_layers`/`gis_outbox`（控制面负责） |
| `gis_data` | `layer_{dataset_id}`（EPSG:4326、`geom`、GIST 索引；`reproject(vector)` 可为目标 SRID 的非 4326 表） | `ingest_vector`/`clip`/`buffer` 读写/覆盖 `gis_data.layer_{id}`；`reproject(vector)`/`simplify`/`contour` 写派生 `gis_data.layer_{targetId}`（源表只读）；按需查询元数据 |

- **V3 变更**：原 `public.gis_jobs` / `public.gis_datasets` / `public.gis_layers` / `public.gis_outbox` 已无损迁移至 `gis_core`。Worker 的所有 SQL（抢占、回写、布局探测、`fail_exhausted_jobs` 等）均显式写成 `gis_core.gis_jobs` / `gis_core.gis_datasets`，不依赖 `search_path`，也不读取 `public` 下的同名兼容表。数据库错误文案以 `gis_core.gis_datasets ...` 开头。
- **旧库迁移前置**：若目标库仍是 V3 之前的布局（业务表只在 `public`、没有 `gis_core.gis_datasets`），Worker 会在首次布局探测时报 `gis_core.gis_datasets 不存在，请先执行 gis-console-server 的数据库迁移`，**不会回退读取 `public.gis_datasets`**；请先执行控制面的 Flyway `V1`–`V3` 迁移。当前本机真实 `gis_console` 库已是 V3 布局：`gis_core` 下有 `gis_datasets`/`gis_jobs`/`gis_layers`/`gis_outbox`，`gis_data` 下有空间表，`public` 无 `gis_*` 业务表。
- **V2 字段**：`gis_core.gis_jobs` 新增 `started_at`、`finished_at`、`idempotency_key`；`gis_core.gis_datasets` 新增 `source_dataset_id`、`file_size_bytes`。任务时间字段由 Worker 按状态机维护（见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)）；两个数据集 V2 字段仅由控制面维护，Worker 当前不读取、不写回（见 [8.5](#85-算子与-category-行为矩阵) 下方说明）。`extrude_3dtiles`、`build_imagery_tiles`、`convert_model_3d`、`reproject`、`simplify`、`contour` 的派生目标数据集均由控制面预创建并设置 `source_dataset_id=源数据集 ID`，Worker 通过 `params_json` 的 `sourceDatasetId`/`targetDatasetId` 工作，不回写该列。`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 是直接重任务（`job.dataset_id=dataset.id`），不创建派生目标，也不写入 `source_dataset_id`。
- Worker 不执行建表/迁移，也不修改 `public`；`deploy/postgres/init.sql` 仅用于独立 Compose 空库，按旧契约在 **`gis_core`** 建表（不创建 `public.gis_*`，也不含 `center_*`；见 [11.2](#112-docker-compose)）。

### 8.1 两种 Schema 对比

两种兼容布局都位于 **`gis_core.gis_datasets`**（V3 起；`public` 中的旧表不再读取）：

| 维度 | 旧契约（任务书 / 本地 init.sql / 兼容 fixture） | 当前统一资产目录（gis-console-server V1→V3 迁移） |
| --- | --- | --- |
| 所在 schema | `gis_core.gis_datasets`（V3 起） | `gis_core.gis_datasets`（V3 起；V1/V2 时曾位于 `public`） |
| 类型列 | `data_type varchar(16)`，取值 `vector` / `raster` | `category varchar(20)`，**当前六类**：`vector` / `imagery` / `terrain` / `model_3d` / `gravity_field` / `geology`（V6 曾临时为六类；V7 将 `three_model` 合并进 `model_3d` 后为五类；v1.9/V8 新增 `geology`；`model_3d` 含 3D Tiles 与 Three.js 单体模型） |
| 成品对象列 | `cog_key varchar(500)`（旧表只有这一列成品列） | `artifact_key varchar(500)`，可存 COG / 地形前缀 / 3D Tiles 入口 Key |
| `center_*` 列 | `deploy/postgres/init.sql` / `tests/fixtures/schema.sql` **没有** `center_lng/center_lat/center_alt`；若旧库自行迁移添加则可写 | 有 `center_lng/center_lat/center_alt`（`double precision`），Worker 读取并写回 |
| V2 数据集字段 | `source_dataset_id`/`file_size_bytes` **没有**（旧 `init.sql`/旧 fixture）；若自行添加 Worker 也不读不写 | 有 `source_dataset_id bigint`、`file_size_bytes bigint`（V2，控制面维护；Worker 当前不读不写） |
| 其他字段 | `id, tenant_id, name, raw_key, table_name, srid, bbox, meta_json, status, created_at, updated_at` | 同左，另有 `center_*`、V2 字段 |
| Worker 读出的 `data_type` | 原值（`vector` / `raster`） | `vector → vector`、`imagery → raster`、`terrain → raster`、`model_3d → model_3d`、`three_model → model_3d`、`gravity_field → gravity_field`、`geology → geology`；未在映射表中的值保持原样 |
| Worker 读出的 `category` | 用 `data_type AS category` 作为别名（仅 `vector`/`raster`） | `category` 原值；`resolve_asset_kind()` 优先用它区分 `imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`（并兼容旧 `three_model`） |
| Worker 读出的成品 Key | `cog_key` 原值 | `artifact_key` 的值（SQL 别名 `AS cog_key`；`Dataset.artifact_key` 属性与 `cog_key` 等价） |
| 成品写入（任一新旧布局） | 写入 `cog_key` 列（即使值为 `terrain/{id}`、`models/{id}/tileset.json`、`models/{id}/model.*`、`tiles/{id}`、`gravity/{id}/manifest.json`、`geology/{id}` 或 `three/{id}/...`；该列只是历史命名） | 写入 `artifact_key` 列；**不修改 `category`**。允许值：`cog/{id}.tif`、`terrain/{id}`、`models/{id}/tileset.json`、`models/{id}/model.{glb,gltf,obj}`、`tiles/{id}`、`gravity/{id}/manifest.json`、`geology/{id}`，以及安全 `three/{id}/...` |
| `postgres` 写入 | 写 `table_name`/`srid`/`bbox`/`meta_json`/`status`，不写成品列 | 同上；**不写 `artifact_key`，不修改 `category`** |
| `probe` / `build_terrain` / `package_3dtiles` / `ingest_terrain_tiles` / `build_geology_model` 写 `center_*` | 仅当表有对应列时写；旧 `init.sql` 表没有 → **跳过写回**（不报错、不镜像到 `meta_json`）；`build_terrain` 的 `layer.json` 仍含 `center` | 正常写入 `center_lng/lat/alt`（`ingest_terrain_tiles` 写 `center_lng/lat`；`build_geology_model` 写 `center_lng/lat/alt=origin`） |
| 来源 | Compose `deploy/postgres/init.sql`（`gis_core`）、`tests/fixtures/schema.sql`（`gis_core`） | `gis-console-server` Flyway **`V1`–`V11`**（类别相关为 V7/V8；V11 为工具箱字段，Worker 对旧库可选列做探测）、`tests/fixtures/schema_unified.sql`（`gis_core`，category CHECK 为六类并显式 ALTER 旧测试库） |

统一资产目录下的映射代码（`db/repository.py`）：

```python
_UNIFIED_CATEGORY_TO_DATA_TYPE = {
    "vector": "vector",
    "imagery": "raster",
    "terrain": "raster",
    "model_3d": "model_3d",
    "three_model": "model_3d",
    "gravity_field": "gravity_field",
    "geology": "geology",
}
```

`model_3d` 映射为自身，不会被误当作 raster；`three_model → model_3d`（仅为旧行/兼容，V7 数据库不再产生该类别）、`gravity_field → gravity_field`、`geology → geology`；未在映射表中的 `category` 原样透传。`Dataset` 同时保留归一化后的 `data_type` 与原始 `category`：新算子用 `resolve_asset_kind()` 优先 `category`，旧库则由 `data_type` 兜底为 `vector` / `imagery`。当前数据库资产类别为六类（V7 五类 + v1.9/V8 `geology`）；`three_model` 仅作旧行/历史兼容，仍映射为 `model_3d`。

**关于两种布局与测试 fixture**：`tests/fixtures/schema.sql`（旧契约 `data_type/cog_key`）与 `schema_unified.sql`（统一目录 `category/artifact_key`）现在都把业务表建在 **`gis_core`**，并包含 V2 job 列；旧契约 fixture 仅用于证明兼容性与独立 `init.sql` 场景，不代表当前控制面生产布局。独立 Compose 的 `deploy/postgres/init.sql` 同样只在 `gis_core` 建旧契约表（无 `center_*`、无 V2 数据集字段，但有 V2 job 列），且 `gis_data` 使用 `gis_data.layer_*`；它不创建 `public.gis_*`。

**旧契约表缺少 `center_*` 的建议**：新算子（`probe` 的地形/3D 分支、`build_terrain`、`package_3dtiles`）会返回 `center_*`，但 Repository 只写存在的列；在旧表上这些中心点不会落库，也不会自动补进 `meta_json`。需要中心点列时，请迁移旧库（例如 `ALTER TABLE gis_core.gis_datasets ADD COLUMN center_lng double precision, ADD COLUMN center_lat double precision, ADD COLUMN center_alt double precision;`）并重启 Worker（重新探测布局）；`build_terrain` 的 `layer.json` 与 3D `tileset.json` 本身仍保留定位信息。

### 8.2 布局探测规则

`PostgresRepository._dataset_layout()` 从 `information_schema.columns` 读取 **`gis_core.gis_datasets`** 的列名（固定列名查询，条件为 `table_schema = 'gis_core' AND table_name = 'gis_datasets'`，无用户输入拼接），并按以下优先级选择列（**先命中者生效**）：

1. 类型列：有 `data_type` 用 `data_type`；否则有 `category` 用 `category AS data_type`；都没有则报错。
2. 类别别名：有 `category` 用 `category`；否则用 `data_type AS category`（旧库）。
3. 成品列：有 `cog_key` 用 `cog_key`；否则有 `artifact_key` 用 `artifact_key AS cog_key`；都没有时 `cog_key` 读作 `NULL::varchar`，**不会在探测时报错**（`probe`/`ingest_vector` 可运行；任何需要写成品 Key 的算子（`build_cog` / `build_imagery_tiles` / `ingest_imagery_tiles` / `build_terrain` / `ingest_terrain_tiles` / `package_3dtiles` / `extrude_3dtiles` / `convert_model_3d` / `reproject` 影像分支 / `ingest_three_model` / `ingest_gravity_field` / `build_geology_model` / 栅格 `clip`）在成功回写时会报缺少 `cog_key / artifact_key` 列）。
4. `center_*` 列：逐个探测 `center_lng`、`center_lat`、`center_alt`；缺失的列在 `SELECT` 中用 `NULL::double precision AS <列>` 占位，写回时跳过。`center_columns` 记录实际存在的列集合。
5. 若表同时含两套列（迁移过渡期），类型优先 `data_type`，成品列优先 `cog_key`；旧/新列不会同时写。

必须存在的基础列（缺失任一即报错）：`id, tenant_id, name, raw_key, table_name, srid, bbox, meta_json, status, created_at, updated_at`。`tenant_id` 在旧/新契约中都存在，Worker 读入但不参与过滤（单服务实例不按租户隔离；多租户由控制面负责）。V2 数据集字段 `source_dataset_id`/`file_size_bytes` 不在必需列/探测/读取集合中；旧契约表缺它们不影响 Worker。

`gis_core.gis_jobs` **不做列布局探测**，而是直接按固定 `_JOB_COLUMNS` 查询（含 V2 `started_at`、`finished_at`、`idempotency_key`）；因此 jobs 表必须已应用控制面 V2/V3 迁移，缺这些列会在抢占/回写 SQL 处报列不存在（见 8.4、8.6）。

探测结果按 Repository 实例（即进程）缓存；运行期间动态加列不会自动重新探测，需要重启 Worker。所有 `gis_jobs`/`gis_datasets` SQL 均为显式 `gis_core.*` 限定；`gis_data.layer_{id}` 也显式限定 schema。

### 8.3 自查方式

```sql
-- 1) 确认 V3 三层 Schema：业务表应在 gis_core；public 不应再有 gis_jobs/gis_datasets/gis_layers/gis_outbox
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_name IN ('gis_jobs', 'gis_datasets', 'gis_layers', 'gis_outbox')
ORDER BY table_schema, table_name;

-- 可选：确认 public 旧业务表已不存在（两列均应为 NULL）
SELECT to_regclass('public.gis_jobs') AS public_jobs,
       to_regclass('public.gis_datasets') AS public_datasets;

-- 2) 查看 gis_core.gis_datasets 实际列布局
--    应看到 data_type+cog_key 或 category+artifact_key；V2 还可能有 source_dataset_id/file_size_bytes
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'gis_core' AND table_name = 'gis_datasets'
ORDER BY ordinal_position;

-- 3) 确认 gis_core.gis_jobs 字段齐全（V2 应有 started_at/finished_at/idempotency_key）
SELECT column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'gis_core' AND table_name = 'gis_jobs'
ORDER BY ordinal_position;

-- 4) 确认 PostGIS 与空间表 schema（矢量算子需要）
SELECT postgis_version();
SELECT schema_name FROM information_schema.schemata WHERE schema_name = 'gis_data';
SELECT schemaname, tablename FROM pg_tables WHERE schemaname = 'gis_data' ORDER BY tablename LIMIT 20;

-- 5) 可选：直接看典型任务状态/重试/V2 时间与幂等键
SELECT id, dataset_id, job_type, queue, status, progress, retry_count,
       worker_id, lease_until, started_at, finished_at, idempotency_key,
       left(error_message, 120) AS err, trace_id
FROM gis_core.gis_jobs
ORDER BY id DESC
LIMIT 20;

-- 6) 可选：查看已完成数据集的成品 Key / 中心点 / V2 字段（统一目录）
SELECT id, category, status, artifact_key, source_dataset_id, file_size_bytes,
       bbox, center_lng, center_lat, center_alt
FROM gis_core.gis_datasets
ORDER BY id DESC
LIMIT 20;
```

也可用 `psql \d+ gis_core.gis_datasets`、`psql \d+ gis_core.gis_jobs`、`psql \d+ gis_core.gis_outbox`。schema 名固定为 `gis_core` / `gis_data`，不依赖 `search_path`；若表建在别的 schema，当前实现不支持（SQL 固定 `gis_core.gis_datasets` / `gis_core.gis_jobs` / `gis_data.layer_*`），也不会自动读取 `public.gis_*`。

判断布局要点：存在 `category` + `artifact_key` → 当前统一目录（新算子完整可用，含 `center_*` 写回，前提是列存在）；只有 `data_type` + `cog_key` → 旧契约（`probe`/`ingest_vector`/`build_cog` 可用；`build_terrain`/`package_3dtiles` 可运行但成品 Key 写入 `cog_key` 列、`center_*` 因无列而跳过；`clip`/`buffer` 可运行）。两种列同时存在时按 8.2 的优先级读取。

### 8.4 布局探测时机与失败表现

- `_dataset_layout()` 在**首次抢占/读取数据集**时调用（`claim_job`、`claim_next_job`、`get_dataset`），不是在启动的依赖检查中。启动时只做 `SELECT 1` 和 S3 桶检查；因此 **`/readyz` 为 200 不代表 `gis_core.gis_datasets` 布局正确**，也不代表 `gis_core.gis_jobs` 的 V2 列存在。
- 失败时错误信息（会出现在 `job.claim_failed` / `pg_poller.claim_failed` 日志中，`RepositoryError`）：
  - `gis_core.gis_datasets 不存在，请先执行 gis-console-server 的数据库迁移`
  - `gis_core.gis_datasets 缺少契约字段: <缺失列...>`
  - `gis_core.gis_datasets 缺少 data_type（或统一资产目录的 category）列`
  - 任何需要成品 Key 的回写（`build_cog`、`build_imagery_tiles`、`build_terrain`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`reproject` 影像、`ingest_three_model`、`ingest_gravity_field`、栅格 `clip`）时：`gis_core.gis_datasets 缺少 cog_key / artifact_key 列，无法写入 COG 产物 Key`（错误文案沿用历史措辞，实际也涵盖 `terrain/{id}`/`models/{id}/tileset.json`/`models/{id}/model.*`/`tiles/{id}`/`three/{id}/...`/`gravity/{id}/manifest.json`）
- **只有 `public` 业务表的旧库会失败**：若没有 `gis_core.gis_datasets`（例如尚未执行 V3 迁移，业务表仍在 `public`），直接对应上面第一条错误；Worker 不会读取 `public.gis_datasets` 或 `public.gis_jobs` 作为兼容回退。请执行控制面 Flyway `V1`–`V3` 迁移后再启动/重启 Worker；V3 迁移由控制面负责，Worker 不会搬表或建表。
- **`gis_core.gis_jobs` 缺 V2 列**（`started_at`/`finished_at`/`idempotency_key`）：布局探测只检查 `gis_datasets`，不会发现此问题；`claim_job`/`claim_next_job`/`get_job` 等的固定列 SQL 会因列不存在报数据库错误，表现为抢占失败并按重试策略处理，`/readyz` 仍可能 200。请先应用控制面的 V2/V3 迁移。
- RabbitMQ 模式下：`claim_job` 抛异常被 `handle_message` 捕获 → `JobOutcome.RETRY` → 消息 NACK 重入队；由于布局不会自行恢复，消息会反复重投（每次按消费者实例退避：起始 `RABBITMQ_BUSY_RETRY_SECONDS`、翻倍封顶 `RABBITMQ_BUSY_RETRY_MAX_SECONDS`）直到达到 `x-delivery-limit=10000` 才进入 DLQ，期间**任务行保持不变**、`/readyz` 仍为 200。PG 模式下：`pg_poller.claim_failed` 循环告警，任务行不变；不会自动进 DLQ。修复方式：执行/对齐控制面迁移后重启 Worker（清布局缓存），必要时清理 DLQ 中因该错误积累的消息。
- 数据集表缺 `cog_key/artifact_key` 时 `probe`/`ingest_vector`/`buffer`/矢量 `clip` 仍可成功；任何写成品 Key 的算子在完成上传后回写时失败（可能已上传对象/已覆盖表，重试成功会覆盖同一 Key；若始终缺列则最终 `failed`，数据集 `failed`）。
- 缺少 `center_*` 列**不会**导致任何失败：Repository 跳过这些列；旧表上 `center_*` 不落库、也不镜像进 `meta_json`（`build_terrain` 的 `layer.json` 是例外，它自带 `center`）。需要中心点列请迁移表结构并重启 Worker。
- 不要在已有 `gis_console` 上执行 [`deploy/postgres/init.sql`](deploy/postgres/init.sql)：它按旧契约只在 `gis_core` 建表（`CREATE TABLE IF NOT EXISTS`），不会把既有统一目录表迁移为旧布局、不会补 `center_*`，也不是 Flyway 的替代；仅用于**全新空库的独立 Compose**。对已有库，应使用控制面 `V1`–`V3` 迁移；若误让独立 Compose 的旧 `init.sql` 建了 `gis_core` 旧表，需按控制面迁移流程处理，不能指望 `init.sql` 升级。

### 8.5 算子与 `category` 行为矩阵

| 算子 | `vector` | `imagery` | `terrain` | `model_3d` | `gravity_field` | 覆盖/拒绝方式 |
| --- | --- | --- | --- | --- | --- | --- |
| `probe` | 矢量探测 | 影像栅格探测 | 地形探测（`gdalinfo -stats`，要求 SRID 可解析） | 3D 模型/ZIP（含单体模型与 3D Tiles）探测 | 未作为专用分支；按文件扩展名回落（通常不适用） | `resolve_asset_kind()` 分派；未知类别按文件后缀回退到矢量/栅格；总是 `status=ready`。 |
| `ingest_vector` | 导入 `gis_data.layer_{id}` | 拒绝（显式 raster） | 拒绝（归一化为 raster） | 未显式拒绝；按矢量流程定位/解析，通常失败 | 未显式拒绝；按矢量流程尝试，通常失败 | 仅 `explicit_data_type(data_type) != "raster"` 可进入；旧 `raster` 同样拒绝。 |
| `build_cog` | 拒绝（显式 vector） | 生成 COG `cog/{id}.tif` | **仍允许**：按栅格生成 COG 并写 `cog/{id}.tif`（会覆盖原 `terrain/{id}` 成品 Key；不生成地形瓦片） | 未显式拒绝；按栅格流程尝试，通常失败 | 未显式拒绝；按栅格流程尝试，通常失败 | 仅 `explicit_data_type(data_type) != "vector"` 可进入；不读取参数。 |
| `build_imagery_tiles` | 拒绝 | **源与目标均 imagery**：源影像 → XYZ 瓦片 `tiles/{targetId}/...`（写 `gis-cog`），回写派生目标 `artifact_key=tiles/{targetId}` | 拒绝 | 拒绝 | 拒绝 | 目标 `ctx.dataset` 必须 `imagery`；`params.sourceDatasetId` 源存在且为 `imagery`；源只读，写派生目标。 |
| `build_terrain` | 拒绝 | 拒绝 | Terrain-RGB 瓦片 + `layer.json`，写 `terrain/{id}` | 拒绝 | 拒绝 | 严格 `resolve_asset_kind()=="terrain"`；参数先于下载校验。 |
| `package_3dtiles` | 拒绝 | 拒绝 | 拒绝 | **3D Tiles 打包/单模型封装**：ZIP 校验上传或单 `.glb/.gltf` 封装，写 `models/{id}/tileset.json`；V7 控制面把 `model_3d` 的非独立模型后缀（如 `.zip`/`.osgb`）分流到此；meta `modelFormat:"3dtiles"` | 拒绝 | 严格 `resolve_asset_kind()=="model_3d"`；`raw_key` 后缀/包校验。 |
| `convert_model_3d` | 拒绝 | 拒绝 | 拒绝 | **源与目标均 model_3d**：源模型 raw（`.glb/.gltf/.obj/.zip`）→ `model.{glb,gltf,obj}` 或单模型 `tileset.json`（写 `models/{targetId}/...`）；源只读；meta `modelFormat`=目标格式 | 拒绝 | 目标 `ctx.dataset` 必须 `model_3d`；`params.sourceDatasetId` 源存在且为 `model_3d`；严格 `raw_key` 后缀/ZIP/URI 校验。 |
| `extrude_3dtiles` | **源**：只读源表 → 挤出白模，回写**派生目标 `model_3d`**；目标数据集必须为 `model_3d` | 源为 imagery → 拒绝 | 源为 terrain → 拒绝 | 源为 model_3d（3D Tiles/单体模型）→ 拒绝（目标自身须为 `model_3d`） | 源为 gravity_field → 拒绝 | 目标 `ctx.dataset` 必须 `model_3d`；`params.sourceDatasetId` 指向 `vector` 源（存在时校验）；只读源表，产物写 `models/{targetDatasetId}/tileset.json`；meta `modelFormat:"3dtiles"`。 |
| `ingest_three_model` | 拒绝 | 拒绝 | 拒绝 | **V7 直接重任务**：`job.dataset_id=dataset.id`；接受 `category=model_3d` 或旧 `three_model`（`resolve_asset_kind` 命中其一）；独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply` 由控制面按 `rawKey` 后缀分流到此；解析入库原字节写 `three/{id}/{entryFile}`，回写同一数据集；meta `modelFormat`=入口格式 | 拒绝（`gravity_field` 不可用本算子） | 类别 `model_3d`/旧 `three_model`；`job.dataset_id==dataset.id`；无派生目标；不读参数；其它类别拒绝。 |
| `ingest_gravity_field` | 拒绝 | 拒绝 | 拒绝 | 拒绝 | **直接重任务**：`job.dataset_id=dataset.id`，`category=gravity_field`；解析重力数据，写 `gravity/{id}/manifest.json` + `frames/*.f32`，回写同一数据集 `srid=4326`/WGS84 bbox/meta | `resolve_asset_kind()=="gravity_field"`；`job.dataset_id==dataset.id`；无派生目标；不读参数。 |
| `ingest_imagery_tiles` | 拒绝 | **v1.8 直接重任务**：`job.dataset_id=dataset.id`，`category=imagery`，`raw_key` 仅 `.zip`；安全解包/校验/可选元数据，TMS→XYZ 归一化后写 `gis-cog` 的 `tiles/{id}/{z}/{x}/{y}.{png,webp,jpg}`；回写同一数据集 `artifact_key=tiles/{id}`、`srid=3857`/WGS84 bbox/meta（不写 `center_*`） | 拒绝 | 拒绝 | 拒绝 | `resolve_asset_kind()=="imagery"`；`job.dataset_id==dataset.id`；忽略 `params_json`；`.zip` 限额/布局/格式/TMS/bbox 校验。 |
| `ingest_terrain_tiles` | 拒绝 | 拒绝 | **v1.8 直接重任务**：`job.dataset_id=dataset.id`，`category=terrain`，`raw_key` 仅 `.zip`；唯一 `layer.json` + 同级瓦片（Quantized-Mesh `.terrain` 或 Terrain-RGB `.png/.webp`），写 `gis-terrain` 的 `terrain/{id}/layer.json` + 瓦片；回写同一数据集 `artifact_key=terrain/{id}`、`srid=4326`/`bbox=bounds`/`center_lng/lat`/meta | 拒绝 | 拒绝 | `resolve_asset_kind()=="terrain"`；`job.dataset_id==dataset.id`；忽略 `params_json`；`.zip` 限额/布局/格式/layer.json 校验；不做 TMS 翻转。 |
| `build_geology_model` | 拒绝 | 拒绝 | 拒绝 | 拒绝 | 拒绝（本行仅列五类；它只接受 v1.9 新增的第六类 `geology`）：`job.dataset_id=dataset.id`，`raw_key` 仅 `.zip/.csv/.xlsx`，`params_json` 必填 `srid`；纯 Python 解析/质检/插值/网格，写 `gis-models` 的 `geology/{id}/...`；回写同一数据集 `artifact_key=geology/{id}`、`srid=4326`/bbox/`center_*`=origin/meta | 仅 `resolve_asset_kind()=="geology"`；`job.dataset_id==dataset.id`；无派生目标；不支持其它类别。 |
| `reproject` | **源与目标均 vector**：源表只读 → 4326 → 目标 SRID 新表 `gis_data.layer_{targetId}`；回写 `table_name`/`srid=targetSrid`/WGS84 bbox/meta；不写 artifact | **源与目标均 imagery**：源 COG 优先（raw 回退）→ `gdalwarp` → COG → `cog/{targetId}.tif`；回写 `cog_key`/`artifact_key`/`srid`/bbox/meta | 拒绝 | 拒绝 | 拒绝 | 源/目标必须同为 `vector` 或同为 `imagery`；目标 `ctx.dataset` 为控制面预创建派生目标；`params.targetSrid` 严格 int [2000,100000]；源只读。 |
| `simplify` | **源与目标均 vector**：PostGIS `ST_SimplifyPreserveTopology`/`ST_Simplify` → 新目标表 `gis_data.layer_{targetId}` + GIST；回写 `table_name`/`srid=4326`/bbox/meta；不写 artifact | 拒绝 | 拒绝 | 拒绝 | 拒绝 | 仅 `vector` 源/目标；`params.tolerance` >0 有限（默认 0.0001）、`preserveTopology` 严格 bool（默认 true）；源表只读；不读对象存储。 |
| `contour` | 拒绝（目标必须为 vector） | 拒绝 | **源**：仅 `terrain` 的 `raw_key` DEM → `gdal_contour -of GPKG` → `ogr2ogr -t_srs EPSG:4326` → 派生 **目标 `vector`** 表；回写 `table_name`/`srid=4326`/WGS84 bbox/meta | 拒绝 | 拒绝 | 源 `ctx.dataset` 必须 `terrain`、目标为控制面预创建的 `vector`；`params.interval` >0 有限、`elevationField` 严格白名单；不重检源 ready；空等高线在导入前报错。 |
| `clip` | 矢量裁剪 → 覆盖 `gis_data.layer_{id}` | 栅格裁剪 → COG `cog/{id}.tif` | 栅格裁剪 → COG `cog/{id}.tif`，**改写成品 Key 为 `cog/{id}.tif`** | 拒绝 | 拒绝 | 按类别分派；矢量/栅格均在 `params_json` 中二选一提供 `bbox` 或 `geojson`。 |
| `buffer` | 原地测地缓冲 `gis_data.layer_{id}` | 拒绝 | 拒绝 | 拒绝 | 拒绝 | 严格 `resolve_asset_kind()=="vector"`；参数在访问 Repository 前校验。 |
- “拒绝”通常是 `HandlerError`（在下载/下载前或访问存储前失败），会按正常重试/耗尽流程处理；旧契约只有 `data_type=vector/raster` 时，`raster` 由 `resolve_asset_kind()` 视为 `imagery`，新算子无法在旧契约上执行地形/地质或 3D 处理；`build_imagery_tiles` 的控制面提交要求 `category=imagery`；`reproject`/`simplify`/`contour` 的派生目标同样由控制面按类别预创建；`ingest_three_model` 接受 `model_3d` 或旧 `three_model` 且要求直接重任务（`job.dataset_id==dataset.id`）；`ingest_gravity_field` 只接受 `gravity_field` 且要求直接重任务；`ingest_imagery_tiles` 只接受 `imagery`、`ingest_terrain_tiles` 只接受 `terrain`、`build_geology_model` 只接受 `geology`，均为直接重任务。V7 起 `three_model` 不是 dataset category（仅历史兼容 + `gis_layers.service_type` + 单体模型 `meta.kind`）；`model_3d` 由控制面按 `rawKey` 后缀分流：独立模型→`ingest_three_model`，其它→`package_3dtiles`。旧契约只有 `data_type=vector/raster` 时，新类别无法通过控制面创建/识别；Worker 侧类别解析仍按 `resolve_asset_kind()`。
- **v1.9 新增第六类 `geology`**：当前仅 `build_geology_model` 接受 `geology` 并回写（`artifact_key=geology/{id}`、`center_*`=origin）；`probe` 无专用 `geology` 分支，按文件后缀回退矢量/栅格解析（控制面上传 `geology` 时自动下发 `probe`，`build_geology_model` 需显式提交）。其它算子不适用于 `geology`：`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_terrain`/`build_imagery_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model`/`ingest_gravity_field`/`reproject`/`simplify`/`contour`/`clip`/`buffer` 均按类别拒绝；`ingest_vector`/`build_cog` 未显式拒绝，但按矢量/栅格流程处理通常失败。
- 需要完整的地形/3D/Three.js/重力数据/地质建模能力与 `center_*` 落库时，请使用统一资产目录（V3 `gis_core` + V7 五类 + v1.9/V8 `geology` 共六类；或至少为旧表补 `center_*` 列，并接受成品 Key 写入 `cog_key` 的兼容行为）。`ingest_vector`/`build_cog` 的“未显式拒绝”不代表支持 `model_3d`/`gravity_field`/`geology`；详见 [16.1](#161-当前能力边界)。
- **V2 数据集字段未被算子使用**：`gis_core.gis_datasets.source_dataset_id`、`file_size_bytes` 仅由控制面维护，Worker 当前不读取、不回写，也不参与任何算子逻辑（包括 `extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d`/`reproject`/`simplify`/`contour` 的源选择）。`clip` 的 `sourceDatasetId`/`source_dataset_id` 是 `gis_jobs.params_json` 中的参数（缺省为当前 `dataset_id`，见 [5.7](#57-clip)），`extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d`/`reproject`/`simplify`/`contour` 的源也由 `params.sourceDatasetId` 指定；它们与 `gis_datasets.source_dataset_id` 列**没有自动关联**。这些派生目标由控制面预创建并写入 `source_dataset_id=源数据集 ID`；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 直接写上传源数据集（`job.dataset_id=dataset.id`），不读不写该列；`buffer` 不读取该列，仍对当前 `gis_data.layer_{dataset_id}` 原地缓冲；`ingest_vector`/`build_terrain`/`package_3dtiles` 也不会回写 `source_dataset_id`/`file_size_bytes`。`idempotency_key` 同理只由控制面写入（见 8.6）。

### 8.6 V2 任务字段：`started_at`、`finished_at` 与 `idempotency_key`

`gis_core.gis_jobs` 必须已应用控制面 V2 字段（`started_at`、`finished_at`、`idempotency_key`）。Worker 的 `_JOB_COLUMNS` 固定选择它们，**不探测 jobs 列布局**；缺少任一列时 `claim`/`get_job` 等 SQL 会因列不存在而失败（按抢占失败重试/告警），需先完成控制面迁移。`Job` 模型新增 `started_at`、`finished_at`、`idempotency_key` 字段并读取/透传。

| 阶段/操作 | `started_at` | `finished_at` | 备注 |
| --- | --- | --- | --- |
| 控制面插入 `pending` | 由控制面写入或 NULL | 由控制面写入或 NULL | Worker 不创建任务 |
| `claim_job` / `claim_next_job`（含重试再抢占） | `COALESCE(started_at, now())`：首次开始时间；后续 attempt 保留首次值 | `NULL`（清掉陈旧终态时间） | `retry_count+1`、`status=running` 同一 UPDATE；`worker_id`/`lease_until` 更新 |
| 成功 `complete_job_success` | `COALESCE(started_at, now())` | `now()` | 与数据集回写同事务；`status=succeeded`、`progress=100` |
| 非终态失败 `fail_job`（`attempt < MAX_RETRIES`） | 保留 | `NULL` | 回 `pending`、`progress=0`、`retry_count` 保留 |
| 终态失败 `fail_job`（`attempt >= MAX_RETRIES`） | 保留 | `now()` | `status=failed`、dataset=failed；RabbitMQ 进 DLQ |
| 抢占时已耗尽 `EXHAUSTED`、`fail_exhausted_jobs`、抢占后数据集缺失 | 保留（若有） | `now()` | 直接终态 failed；不额外等待重试 |
| 停机释放 `release_for_shutdown` | 保留 | `NULL` | 回 `pending`、`retry_count = GREATEST(retry_count-1,0)`；任务未终态 |
| 控制面 `cancel` | 保留 | 控制面写 `now()` | `canceled` 为终态；Worker 发现后停止，不再写库 |
| 控制面 `retry` | 控制面清空为 `NULL`（后续首次抢占重新写） | 控制面清空为 `NULL` | 同时清 `worker_id`/`lease_until`/`error_message`、`progress=0`、更新 `traceId`；**仍不清 `retry_count`**（见 [14.3](#143-重放失败任务)） |

- **时间来源**：`started_at`/`finished_at` 均由数据库 `now()` 写入，不依赖 Worker 本地时钟；`updated_at` 照旧在更新时置 `now()`。
- **`started_at` 是“首次开始时间”**：非终态失败、停机释放和后续重试不重置它；只有控制面 `retry` 显式清空后，新一次执行才会重新记录。`finished_at` 只在终态（成功/终态失败/取消）有值；回到 `pending` 的中间态为 `NULL`。
- **`idempotency_key`**：由控制面 V2 写入（`varchar(128)`）；Worker 通过 `Job.idempotency_key` 只读透传，**不生成、不修改、不用于去重/抢占判断**。当前 Worker 的幂等仍以 `job_id` 唯一 + 抢占/终态检查为准；控制面侧的幂等键唯一约束/语义以其迁移与 `GisJobServiceImpl` 为准。
- **取消/租约丢失**：Worker 不写 `canceled` 的 `finished_at`；控制面 `cancel` 自己写 `finished_at`。租约丢失/旧 Worker 的回写被拒（`LOST`），不修改时间字段；取消后旧 Worker 的成功/失败回写也会因状态不是 `running` 而被拒。
- **`source_dataset_id` / `file_size_bytes`（数据集 V2）**：控制面 V2 字段，Worker 当前不读取、不写回；`gis_core.gis_datasets` 缺这两列不会影响 Worker（`_dataset_layout` 不要求）。`source_dataset_id` 不用于 `clip`/`buffer`/`extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d`/`reproject`/`simplify`/`contour` 的源选择（它们用 `params_json.sourceDatasetId`；见 8.5 下方说明）；这些派生目标数据集由控制面预创建并写入该列，Worker 只回写目标的其他字段；`ingest_three_model`/`ingest_gravity_field` 为直接重任务、不建派生目标也不写该列；`file_size_bytes` 不会由 Worker 在生成 COG/地形/3D/影像瓦片后更新。

---

## 9. 安全设计

### 9.1 对象 Key 校验

所有业务对象 Key（`gis_datasets.raw_key`、下载的 COG Key、上传的 COG/目录前缀）必须通过 [`storage/s3_client.py`](src/gis_processor/storage/s3_client.py) 的 `validate_object_key`（目录前缀先去掉单个尾斜杠再校验）。合法 Key 形如 `raw/<uuid>.zip`、`raw/中文 文件.zip`、`cog/88.tif`、`terrain/88`、`models/88/tileset.json`、`models/88/model.glb`、`tiles/88/0/0/0.png`、`three/88/model.glb`、`three/88/textures/a.png`、`gravity/88/manifest.json`、`gravity/88/frames/0000.f32`、`geology/88/manifest.json`。以下一律拒绝（`ValueError` / `StorageError`，任务失败）：

| 规则 | 说明 |
| --- | --- |
| 类型/长度 | 必须是非空字符串，长度 ≤ 1024 |
| 空白/控制字符 | 不允许首尾空白；不允许 `\x00-\x1f` 与 `\x7f` |
| 绝对/跨平台路径 | 不允许以 `/` 开头、不允许 `\`、不允许 `..`（**任何位置出现 `..` 都拒绝**，包括 `a..b`）、不允许盘符式/URL 路径 |
| 路径段 | 不允许空段（`//`、结尾 `/`）或 `.` 段（`./`） |
| URL / 虚拟路径 | 不允许任何 `scheme://`（`http:`、`https:`、`s3:`、`file:` 等）；不允许以 `vsi.../` 开头（如 `/vsicurl/`、`/vsis3/`、`vsis3/`、`vsizip/` 等，大小写不敏感） |
| 后缀 | 下载时仅从 Key 末尾取小写扩展名，且必须匹配 `^\.[a-z0-9]{1,10}$`，否则用空后缀保存到固定本地文件名 `source` |

- Key 只作为 boto3 SDK 参数使用；**不会拼接进 GDAL 命令、不会作为本地路径、不会交给 shell**。下载目标是 `{job_dir}/input/source{suffix}`，GDAL 只看到这个任务目录内的本地路径。
- 成品 Key 由数据集 ID 生成，不接受任意值：COG 为 `cog/{dataset_id}.tif`（`validate_cog_key`），地形前缀为 `terrain/{dataset_id}`（`build_terrain_prefix`），3D Tiles 入口为 `models/{dataset_id}/tileset.json`（`build_model_tileset_key`/`build_model_prefix`），影像瓦片前缀为 `tiles/{dataset_id}`（`build_imagery_tiles_prefix`），转换后的模型为 `models/{dataset_id}/model.glb|gltf|obj`，Three.js 模型前缀为 `three/{dataset_id}`（`build_three_prefix`，入口为 `three/{id}/{entryFile}`），重力数据前缀为 `gravity/{dataset_id}`（`build_gravity_prefix`，入口 `gravity/{id}/manifest.json`），地质模型前缀为 `geology/{dataset_id}`（`build_geology_prefix`）。`DatasetUpdate.cog_key`/`artifact_key` 由 Repository 再次按上述允许值校验，防止写错对象/越权覆盖。`extrude_3dtiles` 写 `models/{targetDatasetId}/tileset.json` 与同前缀 `tiles/*.b3dm`；`build_imagery_tiles` 写 `gis-cog` 的 `tiles/{targetDatasetId}/...`；`convert_model_3d` 写 `models/{targetDatasetId}/model.*` 或 `tileset.json`；`reproject(imagery)` 写 `cog/{targetDatasetId}.tif`；`ingest_three_model` 写 `three/{datasetId}/...`（入口 `three/{id}/{entryFile}`，资源保留相对路径）；`ingest_gravity_field` 写 `gravity/{datasetId}/manifest.json` 与 `gravity/{datasetId}/frames/{index:04d}.f32`；`ingest_imagery_tiles` 写 `gis-cog` 的 `tiles/{datasetId}/{z}/{x}/{y}.{png,webp,jpg}`；`ingest_terrain_tiles` 写 `gis-terrain` 的 `terrain/{datasetId}/layer.json` 与 `terrain/{datasetId}/{z}/{x}/{y}.{terrain,png,webp}`；`build_geology_model` 写 `gis-models` 的 `geology/{datasetId}/...`；源数据均按 `sourceDatasetId` 只读，不产生额外 raw Key（`ingest_*`/`build_geology_model` 直接写上传源数据集自身）。
- `raw_key` 指向的对象由控制面写入 `gis-raw`；Worker 只读 `S3_RAW_BUCKET`。可写桶为 `S3_COG_BUCKET`、`S3_TERRAIN_BUCKET`、`S3_MODELS_BUCKET` 与重力桶 `S3_GRAVITY_BUCKET`（默认复用 `gis-cog`；覆盖时作为额外受管/可写桶）；`S3Storage` 不暴露任意 bucket/key 读写接口，且**没有指向 `gis-styles` 的配置或方法**。`download_cog()` 只接受 `cog/` 前缀的 Key；`upload_directory()` 只写上述成品桶（含重力桶）之一（不能写 raw/styles）。

### 9.2 GDAL 调用与虚拟路径防护

- **不调用 GDAL/外部进程的算子**：`extrude_3dtiles`（只做 Repository 白名单只读 SQL + 纯 Python 网格/GLB/b3dm）；`convert_model_3d`（纯标准库模型解析/写出、ZIP、URI 校验）；`simplify`（仅 PostGIS SQL，无子进程）；`ingest_three_model`（纯标准库解析 GLB/GLTF/OBJ/FBX/STL/PLY）；`ingest_imagery_tiles`/`ingest_terrain_tiles`（纯标准库预切片 ZIP 校验、TMS→XYZ/路径归一化与目录上传）；`build_geology_model`（纯标准库钻孔表解析/质检/插值/网格产物）。它们不受 `GDAL_BIN_DIR`/`TASK_TIMEOUT_SECONDS` 的 GDAL 超时机制影响；取消由 `ctx.check_cancelled()` 在对应阶段检查（`simplify` 的数据库 `CREATE TABLE` 本身不可中途取消）。
- **`ingest_gravity_field` 的混合路径**：NetCDF classic/NetCDF-4/GFC/SHC/CSV/JSON 在 Python 内解析（`.nc4` 用 `netCDF4`）；仅 GeoTIFF 分支通过 `ctx.run_gdal()` 调用 `gdalinfo`/`gdal_translate`/`gdalwarp`（列表 argv、无 shell，输入为任务目录本地文件）；纯 Python 解析不受 `TASK_TIMEOUT_SECONDS` 中断。
- **`reproject`/`contour` 的 GDAL/OGR 调用**：`reproject(vector)` 用 `ogr2ogr` 导出/导入 4326/目标 SRID 表（`-sql "SELECT * FROM gis_data.layer_{id}"` 表名来自整数 ID 白名单；`-t_srs EPSG:{targetSrid}` 中 targetSrid 为严格 int 2000..100000）；`reproject(imagery)` 用 `gdalwarp` + `gdal_translate -of COG`；`contour` 用 `gdal_contour -of GPKG` + `ogrinfo` + `ogr2ogr -t_srs EPSG:4326`；均通过 `ctx.run_gdal()` 以固定 argv 启动，`PGPASSWORD` 仅经环境变量注入，不接收外部路径/URL/`/vsi*`。
- **`build_imagery_tiles` 的 GDAL 调用**：通过 `ctx.run_gdal()`（`GdalRunner`，`list[str]` 无 shell）调用 `gdal2tiles`，仅当本地缺少 `gdal2tiles` 时回退逐瓦片 `gdalwarp`；源文件是任务目录内的本地下载文件，不使用 `/vsi*`/远程路径；`--resampling`（`bilinear`/`near`/`cubic`）、`--tilesize`（256/512）、`--tiledriver`（PNG/WEBP/JPEG）、`--zoom`、`--xyz`、`--profile=mercator` 均为校验后的固定参数；回退瓦片数上限 4096。
- 所有 GDAL/OGR 命令通过 `GdalRunner.run(args: Sequence[str])` 以 `list[str]` 直接 `subprocess.Popen`，**从不使用 `shell=True`**，不拼接命令行字符串；文件名中的空格/引号不会被解释。
- 工具名必须匹配 `^[A-Za-z0-9_.-]+$`；`GDAL_BIN_DIR` 设置时只在该目录直接查找 `tool`（Windows 下补 `.exe`），否则 `shutil.which`。实际使用的工具名局限于代码中固定写出的 `gdalinfo`、`ogrinfo`、`ogr2ogr`、`gdalwarp`、`gdal_translate`、`gdal2tiles`（后者仅 `build_imagery_tiles`；找不到时该算子回退 `gdalwarp`）、`gdal_contour`（仅 `contour`），不接受用户传入任意工具名/选项。
- **`GdalRunner` 在启动前拒绝任何 `/vsi.../` 或 `vsi.../` 形式的参数**（`^/?vsi[a-z0-9_]+/`，大小写不敏感），从入口杜绝 `/vsicurl/`、`/vsis3/`、`/vsizip/` 等远程读取/SSRF；输入始终是已下载到任务目录的本地文件。
- 子进程独立进程组（POSIX `start_new_session=True`；Windows `CREATE_NEW_PROCESS_GROUP`）；取消/超时时先 SIGTERM 进程组、等待 2s、再 SIGKILL（Windows `taskkill /F /T`），避免孤儿进程。超时/取消会回收 `stdout/stderr`。
- 每个命令执行期间按 `GDAL_COMMAND_POLL_SECONDS` 轮询取消事件与截止时间；`TASK_TIMEOUT_SECONDS` 默认 1800s 是单条命令上限；超时抛 `GdalTimeoutError`，取消抛 `TaskCanceledError`。
- 子进程环境：继承进程环境并设置 `GDAL_CACHEMAX`（`GDAL_CACHE_MAX_MB`）、`GDAL_NUM_THREADS`（`GDAL_NUM_THREADS`）；`ogr2ogr` 额外仅注入 `PGPASSWORD`。GDAL 的配置文件/驱动行为由镜像与这些环境变量决定，不接受用户传入任意 GDAL 选项。
- 源文件名中继：`ingest_vector` 的 `layer_name`、`probe` 的图层名来自 `ogrinfo` 输出；以 `-` 开头的图层名被拒绝（避免被当作选项）；图层名作为独立 argv 传入，不经 shell。

### 9.3 ZIP 安全

`safe_extract_zip()` 在解压前做“声明层”校验，并在写出时做“实际字节”二次限流：

| 风险 | 控制 |
| --- | --- |
| Zip Slip / 路径穿越 | 拒绝空成员名、NUL、反斜杠、绝对路径、Windows 盘符、`..` 片段、空段或 `.` 段；解析目标路径后强制 `target.resolve().is_relative_to(root)`；创建子目录后再次确认父目录仍在 root 内 |
| 符号链接/特殊文件 | 读取 Unix `external_attr`，拒绝 `S_ISLNK`；只允许普通文件（或 Unix 类型位为 0 的常见归档）；拒绝加密成员 |
| 重复目标 | 规范化后同一路径出现两次即拒绝 |
| 文件数膨胀 | 实际文件条目数 ≤ `MAX_ZIP_FILES`（默认 1000） |
| 压缩炸弹（伪造声明） | 所有条目声明 `file_size` 之和 ≤ `MAX_EXTRACT_BYTES`（默认 1 GiB），超限即拒绝；且流式写出时**实际累计字节数**超过同一上限立即中止 |
| 空归档/坏归档 | 空 ZIP 报告“ZIP 归档为空”；无法打开/解压的成员转为 `ArchiveError`，使任务失败 |
| 残留文件 | 解压目录位于 `job_dir/input/extracted`，任务结束由 `finally` 递归删除；失败时也不会继续使用残留目录（目录位于新任务目录，或开始前清残留） |

解压失败不会上传/写库；`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 同时是启动配置项，可按内存/磁盘容量调整。注意：原始对象下载大小不受 `MAX_EXTRACT_BYTES` 限制；解压后文件定位忽略隐藏文件与 `__MACOSX`（但仍计入解压限额）。`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 的 ZIP 同样经 `safe_extract_zip` 并受这两个限额约束；预切片地形包里的 `.terrain` 是瓦片载荷（gzip 内容不会当 ZIP 解压，上传时按魔数加 `Content-Encoding: gzip`），不占用 `MAX_ZIP_FILES` 的成员计数（外层 ZIP 的成员才计数）。

ZIP 还被用于 `build_terrain` 的 DEM 包、`clip`/`buffer`/`ingest_vector` 的矢量包、`probe`/`package_3dtiles` 的 3D 模型包、`convert_model_3d` 的模型/3D Tiles 包、`contour` 的 DEM 包、`ingest_three_model` 的模型/资源包、`ingest_gravity_field` 的重力数据包、`ingest_imagery_tiles` 的预切片栅格包、`ingest_terrain_tiles` 的预切片地形包与 `build_geology_model` 的钻孔包（`.zip` 一律经 `safe_extract_zip`，受 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 限额）；`build_imagery_tiles` 与 `reproject(imagery)` 的 raw 回退**不接受 `.zip`/VRT**。3D 包额外做 `tileset.json`/`content.uri` 及模型解析的 URI/外链/穿越校验（见 [9.7](#97-桶隔离目录上传与模型重力数据校验)）；预切片包额外做瓦片路径/布局/元数据校验（见 5.17/5.18），钻孔包额外做 OOXML/表结构/质检校验（见 5.21）；这些校验在 `safe_extract_zip` 之后、上传/导入之前执行，但解压本身仍先受上述文件数/字节数限额约束。

### 9.4 SQL 与标识符白名单

- 表名唯一生成入口：`spatial_table_name(dataset_id)`，要求 `dataset_id` 是正整数，生成 `gis_data.layer_{dataset_id}`；`validate_spatial_table_name` 用正则 `^gis_data\.layer_([1-9][0-9]*)$` 校验；`get_vector_table_metadata` 将表名拆为 `sql.Identifier("gis_data", layer_name)` 后用 `sql.SQL().format()` 组合。`DatasetUpdate.table_name` 必须与根据数据集 ID 计算的期望值一致。
- 所有任务/数据集 SQL 都显式限定 schema 为 `gis_core`（`gis_core.gis_jobs` / `gis_core.gis_datasets`），不访问 `public`；schema 名是代码常量，不接受配置/用户输入。任务表的列名、排序、condition 全部是代码内固定 SQL（V2 的 `_JOB_COLUMNS` 含 `started_at`/`finished_at`/`idempotency_key`）；任务 ID、worker_id、attempt、队列列表、错误信息、进度、bbox、时间等全部参数化/由数据库 `now()` 产生；`queue = ANY(%s)` 仅允许 `light`/`heavy`。
- `gis_core.gis_datasets` 的列名来自固定白名单分支（`data_type|category`、`cog_key|artifact_key`、`center_*`），不拼接数据库返回的任意列名；`information_schema.columns` 仅用于 `gis_core` 下固定列的探测。`meta_json` 以 JSONB 参数写入，`bbox` 为 float 列表，`srid` 校验正整数。`idempotency_key` 只从 `gis_core.gis_jobs` 读取，不写入。
- `buffer` 的 `UPDATE ... SET geom = ST_Buffer(geom::geography, %s::double precision, %s::integer)::geometry WHERE geom IS NOT NULL` 中距离/`segments` 为绑定参数；表名来自白名单（`sql.Identifier`）并先经 `validate_spatial_table_name`/`to_regclass` 校验。`ALTER COLUMN geom TYPE geometry USING geom` 只作用于白名单表；`ST_Buffer` 在数据库侧执行，不拼接用户输入。
- `extrude_3dtiles` 的源表由 `sourceDatasetId` 正整数生成 `gis_data.layer_{id}` 并经 `validate_spatial_table_name` 校验；`export_vector_features()` 的 SQL 固定为 `SELECT ST_AsGeoJSON(t.geom)::json AS geometry, (to_jsonb(t) - 'geom') AS properties FROM gis_data.layer_{id} AS t`（`sql.Identifier("gis_data", layer_name)`），**无用户列名/表名拼接**；`heightField`/`baseHeightField` 先经 `^[A-Za-z_][A-Za-z0-9_]{0,63}$` 正则，再对照源表实际列（`information_schema.columns`/Repository 元数据）；`sourceDatasetId`/`targetDatasetId` 为正整数且 `targetDatasetId` 必须等于 `job.dataset_id`/`ctx.dataset.id`；源/目标数据集类别校验（源 `vector`、目标 `model_3d`）。它不读取 `raw_key`，不拼接 GDAL 参数/选项；Batch Table 的字段名/值仅来自数据库 JSON 属性，不接受用户传入列名进入 SQL。
- `clip` 的矢量源/目标表名由 `sourceDatasetId`/当前 `dataset_id` 正整数生成并校验；导出 SQL 仅 `SELECT * FROM gis_data.layer_{source_id}`（白名单表名）；GeoJSON 掩膜经严格解析后写到任务目录的固定 `clip.geojson`，`-clipsrc`/`-cutline` 只接收该本地路径或已校验的数值 bbox；不把任何 GeoJSON 文本/URL 拼入 SQL 或命令行选项。
- `reproject`/`simplify`/`contour` 的表名均由整数 ID 经 `spatial_table_name` 生成并校验；`reproject` 的 `targetSrid` 为严格 int 且 `EPSG:{targetSrid}` 只由该整数构成；`contour` 的 `elevationField` 经 `^[A-Za-z_][A-Za-z0-9_]{0,63}$` 与保留名校验后用于 argv `-a`/`-select`（不拼 SQL 字符串）；`interval` 为有限正数并用最短往返十进制传入 argv。`simplify_vector_table()` 的属性列名来自 `information_schema.columns` 并使用 `psycopg.sql.Identifier` 引用，几何列固定 `geom`；`tolerance` 为绑定参数，`preserve_topology` 仅决定两个固定函数名 `ST_SimplifyPreserveTopology`/`ST_Simplify` 之一；源/目标表名均先经 `validate_spatial_table_name`，源表只读、目标表 `DROP ... CASCADE` 仅作用于白名单目标表。`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 不写 PostGIS 表，仅校验/解析上传 raw 并回写数据集 meta；`ingest_three_model` 的 ZIP 入口/资源路径仅相对解包根，`ingest_gravity_field` 的网格/值域/时间等均为解析后的数值/字符串，`ingest_imagery_tiles`/`ingest_terrain_tiles` 的瓦片路径/层级仅接受包内相对成员，`build_geology_model` 的钻孔字段/值为解析后的数值/字符串，均不进入 SQL/argv。
- `build_imagery_tiles`/`convert_model_3d` 仅通过 `get_dataset` 读源与目标数据集（ID 为正整数、目标匹配、源/目标类别校验），**不拼接用户表名/列名、不写 PostGIS 表**；`build_imagery_tiles` 的源对象 Key 仅来自源数据集 `artifact_key`（仅 `cog/` 前缀）或 `raw_key`（后缀白名单）；`convert_model_3d` 的源对象 Key 仅来自源数据集 `raw_key`（后缀仅 `.glb/.gltf/.obj/.zip`），其 ZIP/URI 校验见 9.3/9.7；二者都不接收路径/URL/`/vsi*`。
- `params_json` 的使用均受限：`build_terrain` 的 `format`/`minZoom`/`maxZoom` 为白名单/整数范围；`buffer` 的距离与 `segments` 为数值/整数并绑定参数；`clip` 的 `source`/`source_mode` 仅 `raw|cog`，`sourceDatasetId` 为正整数，`bbox` 为 4 个有限数，`geojson` 经大小/深度/坐标/几何类型/外部引用校验；`package_3dtiles` 的定位参数/`geometricError` 仅经数值校验后用于 `tileset.json` 内容与 `meta_json`；`extrude_3dtiles` 的 `sourceDatasetId`/`targetDatasetId` 为正整数，`heightField`/`baseHeightField` 为字段名白名单 + 实际列校验，`heightScale`/`defaultHeight` 为有限数值（分别 >0/≥0），`color` 为 `#RGB`/`#RRGGBB`；`build_imagery_tiles` 的 ID 为正整数、`minZoom`/`maxZoom` 为 0–22 的整数（min≤max）、`format`/`resampling` 为枚举、`tileSize` 为 256/512；`convert_model_3d` 的 ID 为正整数、`targetFormat`/`upAxis` 为枚举、`scale` 为 >0 有限数、`draco` 仅 false（true 明确拒绝）；`reproject` 的 ID 为正整数、`targetSrid` 为严格 int [2000,100000]；`simplify` 的 ID 为正整数、`tolerance` 为 >0 有限数、`preserveTopology` 为严格 bool；`contour` 的 ID 为正整数、`interval` 为 >0 有限数、`elevationField` 为白名单字段名且拒绝保留名；`build_geology_model` 的 `srid` 必填且须为支持列表内的正整数、`interpolation` 为 `kriging|rbf|idw`、`gridSize` 为 2..500 整数、`bufferRatio` 为 0..1 有限数、`schemeId` 仅透传；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles` 忽略全部 `params_json`；`source` 等枚举不会被直接拼入 SQL。无任意 SQL 标识符或自由文本进入 GDAL 选项（图层名来自 `ogrinfo` 且拒绝 `-` 开头）。

### 9.5 密钥处理

- `DB_PASSWORD`、`S3_SECRET_KEY`、`RABBITMQ_PASSWORD` 使用 pydantic `SecretStr`；`Settings.model_copy_safe()` 不包含任何密钥；启动日志只输出非敏感摘要（`dbHost`、`dbName`、`s3Endpoint` 等）。配置校验失败时 `include_input=False`，只记录字段位置、错误类型与消息，不回显输入值（错误日志 `config.invalid`）。
- **数据库密码不进入 argv**：`build_ogr_postgres_conninfo()` 只包含 host/port/dbname/user/sslmode/connect_timeout（libpq 值有引号转义）；密码只通过 `PGPASSWORD` 环境变量传入 `ogr2ogr` 子进程（`JobContext.postgres_env()`）。Python 侧的 psycopg 连接串在内存中生成，不写日志。`GdalRunner` 的 debug 日志会把所有 `PG:` 开头的参数替换为 `PG:<redacted>`；`GdalCommandError` 错误信息含 stderr 尾部（最多 4000 字符），不含密码（`ogr2ogr` 的 argv 中没有密码）。
- S3/RabbitMQ 凭据通过 boto3/pika 客户端使用，不打印；S3 错误只输出错误码与截断消息（`_describe_client_error`）。异常/错误消息会截断后入库与日志（`ERROR_MESSAGE_MAX_LENGTH`，日志中的短错误通常 400 字符）；请勿把密钥放进 URL/对象 Key。
- `clip` 的矢量导出/导入与 `buffer` 的 raw 导入同样使用 `PGPASSWORD` 子进程环境变量和 `PG:` 参数脱敏；`buffer_vector_table` 使用 psycopg 连接池（密码在内存 conninfo 中），不进入 argv。
- K8s 中密钥只通过 `Secret gis-processor-secrets`（`envFrom.secretRef`）注入，ConfigMap 只放非敏感项；`secret.example.yaml` 是占位模板，不被 kustomization 引用，生产用 External Secrets/Vault/Sealed Secrets 或 `kubectl create secret`。仓库内 `.env` 被 `.gitignore` 忽略，不要提交；`.env.example` 只含占位值。

### 9.6 进程与网络隔离

- 镜像以 `USER 10001:10001` 运行（Dockerfile 创建 `gisprocessor` 用户）；K8s Pod 设置 `runAsNonRoot: true`、`runAsUser/runAsGroup/fsGroup: 10001`、`seccompProfile: RuntimeDefault`、容器 `allowPrivilegeEscalation: false`、`readOnlyRootFilesystem: true`、`capabilities.drop: [ALL]`；仅 `/app/work` 与 `/tmp` 为可写 emptyDir。`automountServiceAccountToken: false`。
- 本地 Compose：`read_only: true`；`/app/work` 与 `/tmp` 为 tmpfs（`uid=10001,gid=10001`，默认大小 2g/256m）；`security_opt: no-new-privileges:true`；`cap_drop: [ALL]`；所有宿主机端口映射均为 `127.0.0.1`。
- 内部探针/指标端口：`METRICS_HOST` 默认 `0.0.0.0`、`METRICS_PORT` 默认 `9090`。**该端口只提供 `/healthz`、`/readyz`、`/metrics`，没有业务路由**。本地裸跑建议 `METRICS_HOST=127.0.0.1`；Compose 只发布 `127.0.0.1:9090`；K8s 中容器需监听 `0.0.0.0` 以便 kubelet 从 Pod IP 发起 HTTP 探针，但通过 ClusterIP Service（仅 9090）与 NetworkPolicy（仅 monitoring 命名空间可访问 9090）限制；不创建 NodePort/LoadBalancer/Ingress。注意：**进程本身并不强制只绑定回环**，不要依赖 `METRICS_HOST` 默认值做公网隔离；如果环境允许 Pod 直接暴露到不可信网络，应在网络层限制。
- 无业务 HTTP API，因此不存在 CORS/CSRF/业务鉴权面；探针端点只读，不返回任务/数据内容（`/metrics` 含 job_type/queue 等低基数标签与运行计数）。HTTP 仅 GET 路由；POST/PUT/PATCH/DELETE 返回 405，未知路径 404；HTTP 访问日志默认不写（debug 级别）。
- RabbitMQ 连接当前未启用 TLS（无相关配置项），请限制在可信网络；DB 使用 `DB_SSLMODE`；S3 端点可用 HTTPS。K8s 的 NetworkPolicy 只是网络层附加控制，不替代认证/加密。

### 9.7 桶隔离、目录上传与模型/重力数据校验

**桶职责与权限**（与 `gis-console-server` / `gis-map-server` 对齐）：

| 桶 | Worker 权限 | 用途/Key |
| --- | --- | --- |
| `S3_RAW_BUCKET`（`gis-raw`） | **只读** | 读取 `gis_datasets.raw_key`；`download_raw()` 只读该桶；`upload_directory()` 明确拒绝该桶 |
| `S3_COG_BUCKET`（`gis-cog`） | 读写 | 写 `cog/{id}.tif`（`build_cog`/栅格 `clip`/`reproject` 影像）、`tiles/{id}/{z}/{x}/{y}.{png,webp,jpg}`（`build_imagery_tiles` 生成 / `ingest_imagery_tiles` 预切片入库）与（默认）`gravity/{id}/...`；`clip` 的 `source=cog`/`build_imagery_tiles` 的 COG 优先路径读取 `cog/{id}.tif`；默认还是**重力桶**（`S3_GRAVITY_BUCKET` 未覆盖时写 `gravity/{id}/...`） |
| `S3_GRAVITY_BUCKET`（默认 `gis-cog`） | 读写 | `ingest_gravity_field` 写 `gravity/{id}/manifest.json` 与 `gravity/{id}/frames/{index:04d}.f32`；默认与 COG 同桶（受管桶去重），覆盖时 Worker 启动会确保该桶存在/可写 |
| `S3_TERRAIN_BUCKET`（`gis-terrain`） | 读写 | `build_terrain` 写 `terrain/{id}/layer.json` 与 `terrain/{id}/{z}/{x}/{y}.png`；`ingest_terrain_tiles` 写 `terrain/{id}/layer.json`（原字节）与 `terrain/{id}/{z}/{x}/{y}.{terrain,png,webp}`（Quantized-Mesh 或 Terrain-RGB 预切片） |
| `S3_MODELS_BUCKET`（`gis-models`） | 读写 | 写 `models/{id}/tileset.json` 与同目录模型/瓦片/纹理（`package_3dtiles`）；`extrude_3dtiles` 写 `models/{targetDatasetId}/tileset.json` + `tiles/{i}.b3dm`；`convert_model_3d` 写 `models/{targetDatasetId}/model.{glb,gltf,obj}` 或 `tileset.json` + `model.glb`；`ingest_three_model` 写 `three/{datasetId}/...`（入口 + 相对资源，原字节）；`build_geology_model` 写 `geology/{datasetId}/...`（`manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`） |
| `gis-styles` | **无权限，绝不访问** | Mapnik 样式桶，只由控制面与 `gis-map-server` 使用；不在 `Settings`/`S3Storage` 的任何属性或方法中 |

- `S3Storage.ensure_buckets()` / `bucket_health()` 检查并尝试创建受管桶：`raw`/`cog`/`terrain`/`models` + 重力桶（默认 `gis-cog`，与 COG 去重后仍为 **4 个物理桶**；若 `S3_GRAVITY_BUCKET` 覆盖为其它名称，则多 1 个受管桶）。**不会**检查、创建、读写 `gis-styles`；缺少它不影响 `/readyz` 或任何算子。
- `S3_UPLOAD_CONCURRENCY`（默认 4，1–32）只用于 `upload_directory` 的线程池；每个文件先检查取消/路径安全，再按扩展名设置 `Content-Type`（`.json`→`application/json`、`.png`→`image/png`、`.glb`→`model/gltf-binary`、`.gltf`→`model/gltf+json`、`.webp`→`image/webp`、`.jpg/.jpeg`→`image/jpeg`、`.b3dm/.i3dm/.pnts/.cmpt/.bin`→`application/octet-stream`、`.terrain`→`application/vnd.quantized-mesh`、`.ktx2`→`image/ktx2` 等；`.obj`→`model/obj`、`.mtl`→`model/mtl`、`.fbx`→`application/octet-stream`、`.stl`→`model/stl`、`.ply`→`application/octet-stream`、`.f32`→`application/octet-stream`、`.nc/.nc4`→`application/x-netcdf`、`.gfc/.shc`→`text/plain; charset=utf-8`、`.csv`→`text/csv; charset=utf-8` 等；未映射后缀回退 `application/octet-stream`）。对以 gzip 魔数 `1f 8b` 开头且后缀为 `.terrain` 的文件额外设置 `Content-Encoding: gzip`；`ingest_terrain_tiles` 原样上传 Quantized-Mesh `.terrain`，因此 gzip 压缩的瓦片会自动带该响应头（非 gzip 的不带）；本服务其他算子不生成 `.terrain`。
- 目录上传前校验：bucket 必须是可写桶之一（`S3_COG_BUCKET`/`S3_TERRAIN_BUCKET`/`S3_MODELS_BUCKET`/重力桶）；prefix 去尾斜杠后必须通过 Key 校验（无绝对路径、`..`、反斜杠、URL、`/vsi` 等）；仅收集普通文件，**拒绝符号链接**，每个文件 `resolve()` 后必须仍在待上传根目录内；空目录/不上传任何文件时报错；相对路径的每一段都不得为空/`.`/`..`；上传 key 为 `{prefix}/{relative}`。任何校验失败都不会上传该文件，已并发上传成功的对象不会回滚（重试覆盖）。取消时抛 `UploadCanceledError`，任务按取消/停机语义处理。
- **3D 包外链/穿越拒绝**（`model3d.py`）：`tileset.json` 的所有 `content.uri`/`content.url` 必须是包内相对路径；拒绝 `http(s)://`、`s3:`、`data:`、`javascript:` 等任何 scheme、`//host`、绝对路径、反斜杠、`?`/`#`、`..`（含百分号编码变体）、控制字符；`validate_relative_content_uri()` 不访问网络、不解析外部资源，只做字符串/相对路径校验。单 `.gltf` 的 `buffers`/`images` 同样拒绝外部协议/绝对路径/反斜杠/`..`/控制字符（`data:` 允许）。ZIP 成员先经 `safe_extract_zip`（见 [9.3](#93-zip-安全)）。
- **Terrain 安全**：`build_terrain` 仅读取经 `prepare_source()` 定位的任务目录内 DEM；缩放级别/瓦片总数有 `MAX_TERRAIN_ZOOM`/`MAX_TERRAIN_TILES` 双重限制（超限自动降级或失败）；PNG 编码与切片完全在 Python 内完成，不调用额外外部工具、不读网络；编码值钳制到 24 位，`layer.json` 仅含有限数值；上传前缀固定 `terrain/{id}`，不会写其他数据集目录。`ingest_terrain_tiles` 只读 `gis-raw` 的 `raw_key`（`.zip`），不解压 `.terrain` 的 gzip 载荷、不执行/不解析瓦片内容，只写 `gis-terrain` 的 `terrain/{id}`；其布局、`layer.json`、扩展名/格式与 ZIP 限额见 [5.18](#518-ingest_terrain_tiles)。
- **Clip 安全**：GeoJSON 掩膜限制见 [5.7](#57-clip)（1 MiB、深度 24、20 万坐标、1000 要素、仅 Polygon/MultiPolygon、外部引用/URL/虚拟路径拒绝）；矢量表名白名单与 `PGPASSWORD` 见 [9.4](#94-sql-与标识符白名单)；栅格裁剪只写 `cog/{id}.tif`，源 raw/COG 只读。
- **Buffer 安全**：距离上限 100000 米、`segments` 1–64、参数类型严格校验；SQL 值绑定、表名白名单（见 [5.8](#58-buffer) 与 9.4）；仅在 `gis_data.layer_{id}` 上原地操作，不接收任意表名/SQL 片段。
- **Extrude 安全/边界**：纯 Python + 只读 SQL，不启动外部进程、不读取 `gis-raw`、不访问 `public`；仅写 `gis-models` 的 `models/{targetDatasetId}` 前缀并通过 `upload_directory` 校验 bucket/prefix/file_count/入口 key；产物一次写入任务 `output/models/` 后上传，任务结束清理本地目录。限制见 [5.9](#59-extrude_3dtiles) 与 [16.1](#161-当前能力边界)（平顶、无 LOD、局部 ENU、b3dm 1.0 + glTF 2.0、全量读入内存）。
- **Imagery tiles 安全/边界**：源影像从 `gis-cog` 的 `cog/` Key 或 `gis-raw` 的受支持栅格后缀读取；不接收任意路径/URL/`/vsi*`；`gdal2tiles`/`gdalwarp` 仅通过 `GdalRunner` 以固定 argv 启动；只写 `gis-cog` 的 `tiles/{targetDatasetId}` 前缀；上传校验 bucket/prefix/file_count 及**全部** Key 形如瓦片路径；不写 `center_*`/`srid`。限制见 [5.10](#510-build_imagery_tiles) 与 [16.1](#161-当前能力边界)（无 zip/VRT 源、无 gdal2tiles 时 4096 瓦片上限、JPEG 无 alpha、无断点续切/旧瓦片清理）。
- **预切片栅格入库安全/边界**：`ingest_imagery_tiles` 只读 `gis-raw` 的 `raw_key`（`.zip`），经 `safe_extract_zip` + 限额后仅校验/归一化瓦片，不调用 GDAL、不解析图片像素；拒绝 URL/`/vsi*`/任意路径；只写 `gis-cog` 的 `tiles/{datasetId}`（XYZ）并校验 bucket/prefix/file_count/total_bytes/完整 Key 集合；不写 `center_*`；XML 拒绝 `DOCTYPE`/`ENTITY`，元数据限 1 MiB；源包 TMS 才翻转 Y。限制见 [5.17](#517-ingest_imagery_tiles) 与 [16.1](#161-当前能力边界)（单格式 `png/webp/jpg`、`.jpeg` 不支持、单瓦片根目录、无切片/重投影/bbox 过滤、旧瓦片不清理）。
- **预切片地形入库安全/边界**：`ingest_terrain_tiles` 只读 `gis-raw` 的 `raw_key`（`.zip`），经 `safe_extract_zip` + 限额后校验唯一 `layer.json` 与同级瓦片；纯标准库、无 GDAL/子进程；不解压/不执行 `.terrain` 载荷，只原字节上传；拒绝混合格式与非法扩展名；只写 `gis-terrain` 的 `terrain/{datasetId}` 并校验 bucket/prefix/file_count/total_bytes/完整 Key 集合；`.terrain` 若为 gzip 由 `upload_directory` 自动加 `Content-Encoding: gzip`；不写 `center_alt`；不做 TMS 翻转。限制见 [5.18](#518-ingest_terrain_tiles) 与 [16.1](#161-当前能力边界)。
- **Reproject 安全/边界**：矢量/影像均只读源（源表只读；源 COG 优先、raw 回退仅栅格白名单）；`targetSrid` 严格 int 2000..100000；`ogr2ogr`/`gdalwarp`/`gdal_translate` 固定 argv、口令走 `PGPASSWORD`；只写派生目标 `gis_data.layer_{targetId}` 或 `cog/{targetId}.tif`；不写 `center_*`；限制见 [5.12](#512-reproject) 与 16.1。
- **Simplify 安全/边界**：仅 PostGIS SQL；表名白名单 + `sql.Identifier` 列名 + 绑定 tolerance；源表只读，目标表 `DROP ... CASCADE` 重建并建 GIST；不读任何 raw/对象存储、不写 artifact；不重投影 non-4326 源（warning）；限制见 [5.13](#513-simplify)。
- **Contour 安全/边界**：只读源 `terrain` 的 `raw_key`（明确拒绝 terrain 瓦片 artifact），ZIP 安全解包；`interval`/`elevationField` 严格校验，`gdal_contour`/`ogr2ogr` 固定 argv + `PGPASSWORD`；`-of GPKG` 保留 DEM 原始 CRS（投影 DEM 修复）；只写派生目标表 `gis_data.layer_{targetId}`；空等高线在导入前拒绝；不写 artifact/center；限制见 [5.14](#514-contour)。
- **Three.js 模型安全/边界（V7：`model_3d` 独立模型，兼容旧 `three_model`）**：纯标准库解析，不执行模型内脚本/不解析贴图内容；ZIP 仅 `safe_extract_zip` + 拒绝符号链接/越界，入口与相对资源只来自解包根；GLB/GLTF 复用 `model_convert_core` 的 URI/Draco/meshopt/sparse/非三角校验（单文件 `.gltf` 仅 `data:`，ZIP 内相对资源限解包根内）；FBX/STL/PLY 严格长度/结构/有限数校验；只写 `gis-models` 的 `three/{datasetId}` 前缀，原字节不重写；回写同数据集；限制见 [5.15](#515-ingest_three_model) 与 16.1。
- **重力数据安全/边界**：只读 `gis-raw` 的 `raw_key`（拒绝 URL/`/vsi*`/穿越）；ZIP 安全解包；解析固定白名单格式与规则网格校验（非规则/非经纬网格拒绝）；GFC 仅静态、忽略时变行并 warning；`.nc4` 按需 `netCDF4`（缺失明确中文错误）；GeoTIFF 经 `gdalinfo`/`gdal_translate`/`gdalwarp` 固定 argv；上传只写 `gravity/{datasetId}` 到 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）并校验 bucket/prefix/Key 集合/总字节；不写 raw/不写 `center_*`；限制见 [5.16](#516-ingest_gravity_field) 与 16.1。
- **地质建模安全/边界**：`build_geology_model` 只读 `gis-raw` 的 `raw_key`（`.zip/.csv/.xlsx`，拒绝 URL/`/vsi*`/盘符/穿越）；ZIP 经 `safe_extract_zip` + 限额；XLSX 仅按 OOXML zip 解析（成员数/解压字节/单元格展开限额，不执行公式/宏/外链）；纯标准库，不启动 GDAL/外部进程、不执行脚本；`srid` 必须显式且仅支持白名单坐标系；只写 `gis-models` 的 `geology/{datasetId}` 并校验 bucket/prefix/文件数/总字节/完整 Key 集合；不访问 `public`/`gis-styles`/配色表；`schemeId` 仅透传；限制见 [5.21](#521-build_geology_modelv19) 与 16.1。
- **Model convert 安全/边界**：`model_convert_core.py` 纯 stdlib 解析；ZIP 只经 `safe_extract_zip`；glTF/OBJ 资源只接受包根内相对路径或 `data:`（单文件 `.gltf` 仅 data URI/默认材质），拒绝外部 URL/绝对路径/反斜杠/`..`/控制字符/符号链接；b3dm 仅取内嵌 GLB（JSON glTF 不支持）；仅写 `gis-models` 的 `models/{targetDatasetId}` 前缀；校验 bucket/prefix/file_count/入口 key/全部期望 key。限制见 [5.11](#511-convert_model_3d) 与 [16.1](#161-当前能力边界)（纹理/UV/蒙皮/动画/材质贴图不保留、Draco/meshopt 拒绝、无 Draco 输出、非复制 3D Tiles 不应用 root.transform、全内存）。

---

## 10. 配置（环境变量）

### 10.1 加载与校验规则

- 全部配置通过环境变量注入；pydantic-settings 还会读取**当前工作目录**下的 `.env` 文件（`env_file=".env"`，大小写不敏感）。同名环境变量优先于 `.env`；未知环境变量被忽略（`extra="ignore"`）。从其他目录启动时不会加载仓库根的 `.env`，请先 `cd` 到仓库根目录或显式设置环境变量。
- 进程启动时一次性校验，**不支持热更新**；修改 `.env`/ConfigMap 后需重启进程或滚动重启 Pod。
- 校验失败时进程以退出码 **2** 退出，stdout 输出 JSON 日志 `config.invalid`，其中 `errors` 只包含 `field`、`type`、`message`，**不回显输入值**（可能含密钥）。
- 主要校验规则：`DB_PASSWORD`、`S3_SECRET_KEY` 非空；`DB_NAME`、`DB_USER`、`S3_ENDPOINT_URL`、`S3_ACCESS_KEY` 必填；`S3_ENDPOINT_URL` 必须以 `http://` 或 `https://` 开头（末尾 `/` 被去除）；`LOG_LEVEL` 必须为 `DEBUG/INFO/WARNING/ERROR/CRITICAL`；`QUEUE_BACKEND` 只能为 `rabbitmq` 或 `postgres`；`WORKER_QUEUES` 只能包含 `light`/`heavy`（逗号分隔，至少一个）；`DB_POOL_MAX_SIZE >= DB_POOL_MIN_SIZE`；`LEASE_TTL_SECONDS >= 2 * HEARTBEAT_INTERVAL_SECONDS`；`RABBITMQ_BUSY_RETRY_MAX_SECONDS >= RABBITMQ_BUSY_RETRY_SECONDS`；`QUEUE_BACKEND=rabbitmq` 时 `RABBITMQ_PASSWORD` 必填。其余值有整数/正数范围约束（如 `WORKER_CONCURRENCY` 1–64、`MAX_RETRIES >= 1`、`MAX_TERRAIN_ZOOM` 0–22、`MAX_TERRAIN_TILES >= 1`、`S3_UPLOAD_CONCURRENCY` 1–32、端口 1–65535 或 `METRICS_PORT` 0–65535）。`S3_RAW_BUCKET`/`S3_COG_BUCKET`/`S3_TERRAIN_BUCKET`/`S3_MODELS_BUCKET`/`S3_GRAVITY_BUCKET` 均为非空字符串，默认 `gis-raw`/`gis-cog`/`gis-terrain`/`gis-models`/`gis-cog`；`S3_GRAVITY_BUCKET` 可覆盖为其它桶（Worker 会把它加入受管/可写桶）。

> 下表默认值取自 [`config.py`](src/gis_processor/config.py)（当前共 **65 个**环境变量）。[`.env.example`](.env.example) 是本地模板，部分值与代码默认不同（例如显式设置 `GDAL_CACHE_MAX_MB=512`、`GDAL_NUM_THREADS=2`、`RABBITMQ_USER=guest`，并包含 5 桶与端口规划注释），复制为 `.env` 后以文件内容为准；模板中的 `change-me-*` 只是占位符，必须替换。v1.3/v1.4 的 `extrude_3dtiles`、`build_imagery_tiles`、`convert_model_3d` 不新增环境变量/桶；v1.5 的 `reproject`/`simplify`/`contour` 不新增；v1.6 新增 **`S3_GRAVITY_BUCKET`**（默认 `gis-cog`，复用 COG 桶，不新增物理桶）；v1.9 工具箱新增 **5 个** `TOOLBOX_*` 变量（见 [10.9](#109-数据处理工具箱v19)），总数从 60 增至 **65**；`.nc4` 另依赖 `netCDF4>=1.7,<2`（无对应环境变量）。

### 10.2 服务、探针与日志

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `SERVICE_NAME` | `gis-processor` | 日志 `service` 字段、psycopg `application_name`、启动日志中的服务名。 |
| `LOG_LEVEL` | `INFO` | JSON 日志级别；只接受 `DEBUG/INFO/WARNING/ERROR/CRITICAL`（大小写不敏感）。 |
| `WORKER_ID` | 未设置时自动生成 `<hostname>-<pid>-<8位随机hex>` | Worker 标识，写入 `gis_jobs.worker_id` 与日志 `workerId`；空白字符串会回退为自动生成。列宽 120，自定义值不应超长。K8s 清单注入 Pod 名称。 |
| `METRICS_HOST` | `0.0.0.0` | 内部探针/指标 HTTP 监听地址；本地裸跑建议 `127.0.0.1`。 |
| `METRICS_PORT` | `9090` | 内部探针/指标端口；范围 0–65535（0 由系统分配，仅测试用）。 |

### 10.3 队列与调度

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `QUEUE_BACKEND` | `rabbitmq` | `rabbitmq`（Quorum+DLQ）或 `postgres`（`SKIP LOCKED` 轮询）。**必须与控制面一致**。 |
| `WORKER_QUEUES` | `light,heavy` | 本 Worker 消费的逻辑队列，逗号分隔；仅允许 `light`、`heavy`，自动去重/去空白；至少一个。集群中 light 池设 `light`、heavy 池设 `heavy`。 |
| `WORKER_CONCURRENCY` | `1` | 进程内消费者线程数（1–64）；RabbitMQ 模式每线程一条连接，PG 模式每线程一个轮询器。light 建议 2，heavy 建议 1。 |
| `PG_POLL_INTERVAL_SECONDS` | `0.5` | PG 轮询模式无可执行任务时的休眠秒数（可被停机立即唤醒）。 |
| `RECOVERY_CHECK_INTERVAL_SECONDS` | `5` | PG 轮询模式调用 `fail_exhausted_jobs` 的间隔秒数。 |
| `RABBITMQ_BUSY_RETRY_SECONDS` | `0.5` | RabbitMQ 消费者 `RETRY` 指数退避的**起始**等待秒数（>0，BUSY/普通失败重入队共用）。每次 `RETRY` 先等待当前值，随后翻倍；`SUCCEEDED/SKIPPED/CANCELED/LOST/FAILED` 结算后重置为该起始值；`RELEASED` 不等待。 |
| `RABBITMQ_BUSY_RETRY_MAX_SECONDS` | `2` | RabbitMQ `RETRY` 指数退避的**封顶**秒数（须 ≥ `RABBITMQ_BUSY_RETRY_SECONDS`）；等待值不超过该上限，随后翻倍并封顶。状态是每个消费者实例内存级的（详见 6.4）。 |
| `STARTUP_RETRY_SECONDS` | `2` | 启动依赖（DB ping、S3 桶）检查失败后的重试间隔秒数。 |

### 10.4 任务生命周期与安全限额

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `WORK_DIR` | `./work` | 任务临时根目录；运行期解析为绝对路径，下建 `job_{job_id}/`。镜像内为 `/app/work`；容器中必须是可写卷。 |
| `MAX_RETRIES` | `3` | **最大尝试次数**（≥1），不是额外重试次数；`attempt`/`retry_count` 达到该值即最终失败。 |
| `LEASE_TTL_SECONDS` | `60` | 租约 TTL（>0）；抢占时 `lease_until=now()+TTL`。必须 ≥ `2 * HEARTBEAT_INTERVAL_SECONDS`。 |
| `HEARTBEAT_INTERVAL_SECONDS` | `10` | 运行中心跳/续租周期（>0）；也影响取消/租约丢失的发现延迟。建议 ≤ TTL/2。 |
| `GRACEFUL_SHUTDOWN_SECONDS` | `60` | 收到 SIGTERM/SIGINT 后等待在途任务完成的最长秒数（可为 0）；超时则取消子进程并释放回 pending；K8s 的 `terminationGracePeriodSeconds` 必须大于此值 + 余量。 |
| `TASK_TIMEOUT_SECONDS` | `1800` | **单条** GDAL 命令的超时秒数（>0）；一个任务可能有下载、gdalinfo、warp、translate、上传等多步，整任务耗时可能超过该值。 |
| `ERROR_MESSAGE_MAX_LENGTH` | `2000` | 写入 `gis_jobs.error_message` 的最大字符数（≥1）；超出截断。日志中的短错误通常更短。 |
| `MAX_ZIP_FILES` | `1000` | ZIP 最大文件条目数（≥1），声明解压前检查。适用于所有经 `safe_extract_zip` 的 ZIP，包括 `ingest_imagery_tiles`/`ingest_terrain_tiles` 的预切片包与 `build_geology_model` 的钻孔包；`.terrain` 自身不是 ZIP 成员。 |
| `MAX_EXTRACT_BYTES` | `1073741824`（1 GiB） | ZIP 声明解压总大小与实际写出总字节数的双重上限（≥1）。同样约束 `ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 的 ZIP 解压；不限制原始下载对象或暂存/上传后的磁盘占用。 |
| `MAX_TERRAIN_ZOOM` | `12` | 地形切片的系统层级硬上限（0–22）；请求 `maxZoom` 超过它会被钳制并记录 warning；不影响 `clip`/`build_cog`。 |
| `MAX_TERRAIN_TILES` | `1024` | `build_terrain` 单次任务允许生成的 XYZ 瓦片总数上限（≥1，跨所有缩放级别求和）；超限时自动降低实际 `maxZoom`，仅 `minZoom` 一层仍超限则失败。 |

### 10.5 GDAL 子进程

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `GDAL_BIN_DIR` | 未设置（空字符串也视为未设置） | 若设置，只从该目录按工具名查找 `gdalinfo`/`ogrinfo`/`ogr2ogr`/`gdalwarp`/`gdal_translate`/`gdal2tiles`/`gdal_contour`（Windows 自动补 `.exe`；`gdal2tiles` 为影像切片可选工具）；未设置则从 `PATH` 查找。找不到时任务报 `GdalNotFoundError`；缺少 `gdal2tiles` 时 `build_imagery_tiles` 自动回退逐瓦片 `gdalwarp`（上限 4096 瓦片），不会因缺少 `gdal2tiles` 直接失败。 |
| `GDAL_CACHE_MAX_MB` | 未设置 | 设置后向 GDAL 子进程注入 `GDAL_CACHEMAX=<值>`（MB）；`.env.example` 推荐 512，K8s heavy 为 1024、light 为 128。 |
| `GDAL_NUM_THREADS` | 未设置 | 设置后向 GDAL 子进程注入 `GDAL_NUM_THREADS=<值>`；`.env.example` 推荐 2，需与 CPU limits/并发匹配。 |
| `GDAL_COMMAND_POLL_SECONDS` | `0.2` | 轮询子进程退出/取消/超时的时间片（>0）。 |

### 10.6 PostgreSQL / PostGIS

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `DB_HOST` | `localhost` | 数据库主机。 |
| `DB_PORT` | `5432` | 数据库端口（1–65535）。 |
| `DB_NAME` | **必填**（无默认） | 数据库名；控制面默认 `gis_console`。 |
| `DB_USER` | **必填** | 数据库用户；需要 `gis_core.gis_jobs`/`gis_core.gis_datasets` 读写、`gis_core.gis_jobs` 的 `idempotency_key`/`started_at`/`finished_at` 列读写、`gis_data` 建表/查询权限；**无需 `public` 业务表权限**（V3 三层 Schema，见 [8.0](#80-v12--v3-三层-schema-与访问边界)）。 |
| `DB_PASSWORD` | **必填** | 数据库密码（`SecretStr`，非空）；不会出现在 argv/日志。 |
| `DB_SSLMODE` | `prefer` | libpq `sslmode`（如 `disable`/`prefer`/`require`/`verify-full`）；生产建议启用 TLS 并设 `require` 或更严格。 |
| `DB_POOL_MIN_SIZE` | `1` | psycopg 连接池最小连接数（≥0）。 |
| `DB_POOL_MAX_SIZE` | `5` | 连接池最大连接数（≥1，且 ≥ min）；同一 Worker 进程的所有消费者共享。 |
| `DB_CONNECT_TIMEOUT_SECONDS` | `10` | 连接超时（>0）；同时用于 psycopg 连接池 timeout 与 ogr2ogr 连接串的 `connect_timeout`（取整、至少 1）。 |

> 数据库 schema 固定为 `gis_core`（任务/数据集元数据）与 `gis_data`（矢量空间表）；Worker **没有** `DB_SCHEMA` 环境变量，也不访问 `public`。当前控制面 `gis_console` 库已按 V3 将业务表放在 `gis_core`；若库仍是 `public.gis_*` 旧布局，请先完成控制面 Flyway `V1`–`V3` 迁移（Worker 不会回退读取 `public`）。

### 10.7 RustFS / S3

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `S3_ENDPOINT_URL` | **必填** | S3/RustFS 端点，必须以 `http://` 或 `https://` 开头；末尾 `/` 会被去除。Compose 内为 `http://rustfs:9000`，本机为 `http://127.0.0.1:9000`。 |
| `S3_REGION` | `us-east-1` | 签名区域；与 RustFS/云 S3 配置一致。 |
| `S3_ACCESS_KEY` | **必填** | Access Key（非空）。 |
| `S3_SECRET_KEY` | **必填** | Secret Key（`SecretStr`，非空）；不写日志。 |
| `S3_RAW_BUCKET` | `gis-raw` | 原始对象只读桶；`raw_key` 相对此桶。 |
| `S3_COG_BUCKET` | `gis-cog` | 成品 COG、影像 XYZ 瓦片与（默认）重力数据产物桶；`build_cog`/栅格 `clip`/`reproject` 影像写 `cog/{dataset_id}.tif`；`build_imagery_tiles` 写 `tiles/{targetDatasetId}/{z}/{x}/{y}.{png,webp,jpg}`；`ingest_imagery_tiles` 写 `tiles/{datasetId}/{z}/{x}/{y}.{png,webp,jpg}`（XYZ）；`clip`/影像切片/`reproject` 的 COG 优先路径读取 `cog/{id}.tif`；`S3_GRAVITY_BUCKET` 未覆盖时写 `gravity/{id}/...`。 |
| `S3_TERRAIN_BUCKET` | `gis-terrain` | 地形瓦片目录桶；前缀 `terrain/{dataset_id}`。`build_terrain` 写 `layer.json` + `{z}/{x}/{y}.png`（Terrain-RGB）；`ingest_terrain_tiles` 写原字节 `layer.json` + `{z}/{x}/{y}.{terrain,png,webp}`（Quantized-Mesh 或 Terrain-RGB）。 |
| `S3_MODELS_BUCKET` | `gis-models` | 3D Tiles/模型/地质模型目录桶；前缀 `models/{dataset_id}`（入口 `models/{dataset_id}/tileset.json`）、`three/{dataset_id}`（`ingest_three_model` 的 Three.js 模型入口 + 相对资源）与 `geology/{dataset_id}`（`build_geology_model`：`manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`）。`package_3dtiles` 写 `models/{id}/...`；`extrude_3dtiles` 写 `models/{targetDatasetId}/tileset.json` + `tiles/*.b3dm`；`convert_model_3d` 写 `models/{targetDatasetId}/model.{glb,gltf,obj}` 或 `tileset.json` + `model.glb`。 |
| `S3_GRAVITY_BUCKET` | `gis-cog` | 重力数据产物桶（v1.6 新增，非空字符串，默认复用 `gis-cog`）；`ingest_gravity_field` 写 `gravity/{id}/manifest.json` + `gravity/{id}/frames/{index:04d}.f32`；`S3Storage` 自动把它加入受管桶与可写桶，`ensure_buckets()`/`/readyz` 检查/创建（默认与 COG 去重；覆盖为新桶时需相应 S3 权限）。 |
| `S3_UPLOAD_CONCURRENCY` | `4` | 目录批量上传（地形/3D/`three`/`gravity`/预切片瓦片/`geology`）的并发文件数（1–32）；只影响 `upload_directory`，不影响 COG 单文件上传或下载。 |
| `S3_PATH_STYLE` | `true` | `true` 使用 path-style（RustFS/MinIO 通常需要）；`false` 为 virtual-hosted style。 |
| `S3_CONNECT_TIMEOUT_SECONDS` | `10` | boto3 连接超时（>0）。 |
| `S3_READ_TIMEOUT_SECONDS` | `120` | boto3 读超时（>0）；大对象下载/上传较慢时可调大。 |
| `S3_MAX_ATTEMPTS` | `3` | boto3 `standard` 重试模式的最大重试次数（不含首次请求，≥1；即最多 1 次初始请求 + 该值次重试）。 |

> 本服务没有 `S3_STYLES_BUCKET` 之类的配置；`gis-styles` 不在 `Settings`/`S3Storage` 中，不能被 Worker 访问。`ensure_buckets()` 确保 `S3_RAW_BUCKET`、`S3_COG_BUCKET`、`S3_TERRAIN_BUCKET`、`S3_MODELS_BUCKET` 与 `S3_GRAVITY_BUCKET` 存在（默认重力桶等于 COG 桶，去重后 4 个；覆盖时为 5 个）。

### 10.8 RabbitMQ

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `RABBITMQ_HOST` | `localhost` | Broker 主机。 |
| `RABBITMQ_PORT` | `5672` | AMQP 端口（1–65535）；当前实现不启用 TLS。 |
| `RABBITMQ_VHOST` | `/` | 虚拟主机；控制面与 Worker 必须一致。 |
| `RABBITMQ_USER` | `gis` | AMQP 用户名；`.env.example` 为 `guest`，按实际环境设置。 |
| `RABBITMQ_PASSWORD` | 未设置 | AMQP 密码（`SecretStr`）；`QUEUE_BACKEND=rabbitmq` 时必填且非空；`postgres` 模式可省略。 |
| `RABBITMQ_HEARTBEAT_SECONDS` | `30` | pika 心跳间隔（≥0；0 表示禁用心跳，不建议生产）。 |
| `RABBITMQ_PREFETCH_COUNT` | `1` | 每个消费者 channel 的 `basic_qos(prefetch_count)`（≥1）；默认一次只预取一条。 |
| `RABBITMQ_RECONNECT_DELAY_SECONDS` | `5` | 连接异常后的重连等待（>0）。 |
| `RABBITMQ_CONNECTION_TIMEOUT_SECONDS` | `10` | pika socket/blocked connection 超时（>0）。 |

### 10.9 数据处理工具箱（v1.9）

| 环境变量 | 代码默认值 | 含义 |
| --- | --- | --- |
| `TOOLBOX_DATA_DIR` | 未设置（空字符串视为未设置） | 可选。设置后 Worker 以该本地目录作为工具箱任务的数据工作目录根：忽略控制面 `params_json.dataDir` 的宿主绝对路径（仅记 debug 日志），但仍严格校验 `outputDir`/`inputPaths` 位于该目录内。容器内建议设 `/app/toolbox` 并把控制面 dataDir bind mount 到该路径（见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载)）；本地裸跑且控制面与 Worker 共享同一路径时可留空。 |
| `TOOLBOX_NODE_BIN` | 未设置 | 可选。Node 24 可执行文件（文件或所在目录；Windows 自动补 `node.exe`）；未设置时使用 `PATH` 中的 `node`。镜像内为 `/usr/local/bin/node`。 |
| `TOOLBOX_NODE_MODULES` | 未设置 | 可选。工具箱 Node `node_modules` 目录，其父目录同时作为包装脚本（`*.mjs`）目录。未设置时依次尝试仓库 `tools/toolbox-node/node_modules`、`/opt/toolbox-node/node_modules`、`/app/tools/toolbox-node/node_modules`。镜像内 Dockerfile 已设 `ENV TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`。 |
| `TOOLBOX_MAX_OUTPUT_FILES` | `100000` | 单个工具箱任务允许写出的产物文件数上限（≥1）；超出时任务失败并返回中文原因。 |
| `TOOLBOX_MAX_OUTPUT_BYTES` | `53687091200`（50 GiB） | 单个工具箱任务允许写出的产物总字节数上限（≥1）；超出时任务失败。 |

> 工具箱另有 Python 依赖 `Pillow>=10,<13`、`laspy[lazrs]>=2.5,<3`、`pyproj>=3.6,<4`（`pip install .` 自动安装，无对应环境变量）；Node 24.22.0 与 `/opt/toolbox-node` 依赖由 [Dockerfile](Dockerfile) 构建。`TOOLBOX_NODE_BIN`/`TOOLBOX_NODE_MODULES` 的探测顺序见 [5.22](#522-数据工坊v11317-个单职责工具)。

---

## 11. 本地单机运行

### 11.1 Windows / 已有开发环境

前置：Python 3.12+；GDAL CLI（`gdalinfo`、`ogrinfo`、`ogr2ogr`、`gdalwarp`、`gdal_translate`、`gdal_contour`；影像切片建议有 `gdal2tiles`，本地缺失时 `build_imagery_tiles` 自动回退 `gdalwarp`，但回退瓦片数上限 4096；若跑 GDAL 测试还需 `gdal_create`）；可访问的 PostgreSQL+PostGIS（需控制面 Flyway `V1`–`V8` 类别/服务类型迁移，v1.9 工具箱另需 **`V11`**；当前控制面至 `V11`）、RustFS/S3、RabbitMQ（若用 rabbitmq 模式）。`pip install -e ".[dev]"` 会安装 `netCDF4>=1.7,<2`（拖入 numpy/cftime 等）以及 v1.9 新增的 `Pillow`/`laspy[lazrs]`/`pyproj`；`.nc4`/HDF5 重力数据依赖 netCDF4；NetCDF classic/GFC/CSV/JSON 为纯 Python，GeoTIFF 重力数据与 contour/reproject 依赖 GDAL。Java 不需要；Node 24（24.12–24.x，建议 24.22.0）仅 `toolbox_osgb_3dtiles`（`@haot/osgb-converter`）与 `toolbox_3dtiles_merge`/`toolbox_3dtiles_compress`（`3d-tiles-tools`；废弃兼容 `toolbox_3dtiles_process` 的 merge/compress/upgrade 同样需要）需要。镜像内置 Node 24.22.0 与 `/opt/toolbox-node`；本地裸跑可安装 Node 24 并通过 `TOOLBOX_NODE_BIN`/`TOOLBOX_NODE_MODULES` 指定，或直接使用容器（推荐，见 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载)）。

**本机联调端口规划**（仅 9090 由本服务暴露；其余是其它服务/前置容器）：

| 服务/组件 | 本机端口 | 说明 |
| --- | --- | --- |
| `gis-console-server`（控制面） | 8081 | 提交/重试/取消任务；写 `gis_core.gis_jobs`/`gis_datasets`/`gis_outbox`；上传 raw 到 S3 |
| `gis-map-server`（出图面） | 8082 | 读取 PostGIS / COG / 地形 / 3D Tiles / 样式 |
| `gis-processor`（本服务） | 9090 | 仅 `/healthz`、`/readyz`、`/metrics`；无业务端口 |
| `gis-console-web`（前端） | 5173 | 浏览器访问入口 |
| 前置容器 PostgreSQL / RustFS / Redis / RabbitMQ / Gitea | 5432 / 9000+9001 / 6379 / 5672+15672 / 3000+2222 | 本服务直接使用 PostgreSQL、RustFS、RabbitMQ；Redis/Gitea 不是 Worker 依赖 |

本机已运行的开发容器通常为 `gis-dev-postgis`（库 `gis_console`，5432）、`gis-dev-rustfs`（9000/9001）、`gis-dev-rabbitmq`（5672/15672）；`.env.example` 的默认地址就是 `127.0.0.1` 的这组端口。Worker **不要求**容器名，只需 `DB_*/S3_*/RABBITMQ_*` 指向这些地址（或 Compose 服务名）。

```powershell
# 在仓库根目录
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"          # 或：uv sync --extra dev（仓库带 uv.lock）

Copy-Item .env.example .env
# 编辑 .env：设置 GDAL_BIN_DIR、DB_*、S3_*、RABBITMQ_* 等
# 注意：控制面与本服务的 QUEUE_BACKEND 必须一致
gis-processor                     # 等价于 python -m gis_processor.main
```

```bash
# Linux/macOS 同理
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

需要重点核对的本机配置：

- **`GDAL_BIN_DIR`**：Windows 本地开发必须指向含上述工具（`.exe`）的目录（`.env.example` 注释中有 vcpkg 示例路径，按实际安装位置修改）；若 GDAL 已在 `PATH` 中可留空。设置后不会再到 `PATH` 查找。`GDAL_CACHE_MAX_MB`、`GDAL_NUM_THREADS` 按机器内存/核数调整。**`gdal2tiles` 是影像切片的优先工具但不是必需**：当前 Windows 开发机的 vcpkg GDAL 没有 `gdal2tiles`，`build_imagery_tiles` 会自动走逐瓦片 `gdalwarp` 回退（`meta.engine="gdalwarp"`，测试/本地验证即走该路径）；容器镜像 `/usr/bin` 中有 `gdal2tiles`，真实镜像联调走 `gdal2tiles` 路径（`meta.engine="gdal2tiles"`）。若本地需要 `gdal2tiles` 路径，可安装带该脚本的 GDAL 或改用 Compose 容器。`convert_model_3d`/`extrude_3dtiles`/`simplify`/`ingest_three_model`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 不需要 GDAL；`ingest_gravity_field` 仅 GeoTIFF 分支需要 GDAL，`.nc4` 由 Python `netCDF4` 解析（`gdalinfo` 的 GDAL 驱动列表没有 NetCDF/HDF5 也能工作）。
- **队列后端必须与控制面一致**：
  - 当前工作区的联调 `.env`（不入库）与控制面本地开发使用 `QUEUE_BACKEND=postgres`；如果你的控制面也是 `postgres` 轮询模式，**本服务必须同样设为 `postgres`**，不要直接沿用 `.env.example` 的 `rabbitmq`。此时 Worker 直接轮询 `gis_jobs`，不走 RabbitMQ。
  - 若控制面切到 `rabbitmq`（Outbox 投递器启用），本服务必须为 `rabbitmq`，且 `RABBITMQ_HOST/PORT/VHOST/USER/PASSWORD` 与控制面一致。当前控制面 `application.yml` 的默认值是 `postgres`；以你实际控制面 `.env`/环境变量为准。
- **控制面存储类型（常见陷阱）**：控制面 `STORAGE_TYPE` 默认是 `local`，此时上传的原始文件保存在其本地目录（`STORAGE_LOCAL_DIR`，默认 `./data/storage`），`raw_key` **不在** RustFS 的 `gis-raw` 桶中，Worker 的 `S3Storage.download_raw()` 会报 NoSuchKey/下载失败。两种可行做法：
  1. 将控制面改为 `STORAGE_TYPE=s3`，并确保两端指向同一个 S3 端点与桶。注意变量名差异：控制面用 `S3_ENDPOINT`，本服务用 `S3_ENDPOINT_URL`；access/secret/桶/region/path-style 需一致（`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`S3_RAW_BUCKET`、`S3_COG_BUCKET`、`S3_TERRAIN_BUCKET`、`S3_MODELS_BUCKET`、`S3_REGION`、`S3_PATH_STYLE`；控制面另有 terrain/models/styles 桶配置）。`gis-raw` 仍用于读取原始对象；Worker 的地形/3D 成品写 `gis-terrain`/`gis-models`，控制面/出图面需能读取这些桶。
  2. 或保持 `local`，但自行保证 `raw_key` 对应的对象确实已存在于 `gis-raw` 桶中（通常不建议；控制面本地存储与 Worker 的 S3 读取将不一致）。无论哪种方式，**COG/地形/3D 成品都由本服务上传到对应 S3 桶**；出图面/控制面读取成品需使用同一 S3。
- **五桶对齐（`gis-dev-rustfs`）**：
  - 规划为 `gis-raw`（只读）、`gis-cog` / `gis-terrain` / `gis-models`（读写）、`gis-styles`（控制面与出图面使用 Mapnik 样式；Worker **无权限且绝不访问**）。
  - Worker 启动时 `ensure_buckets()` 会 `HeadBucket`/`CreateBucket` 确保 `S3_RAW_BUCKET`、`S3_COG_BUCKET`、`S3_TERRAIN_BUCKET`、`S3_MODELS_BUCKET` 与 `S3_GRAVITY_BUCKET`（默认 `gis-cog`，去重后仍 4 个物理桶；覆盖为其它桶时多 1 个）存在；**不会**创建/检查 `gis-styles`。
  - `gis-styles` 由控制面启动或运维预创建；即使 `gis-styles` 不存在，Worker 的 `/readyz` 与所有算子也不受影响。不要给 Worker 的 S3 凭据授予 `gis-styles` 的读写权限（最小权限；授予 4 个默认桶 + 若覆盖时的重力桶所需权限）。
- **数据库**：若已有 `gis-console-server` 的 `gis_console` 库，直接指向它即可（`DB_NAME=gis_console`、正确的 `DB_HOST/PORT/USER/PASSWORD/SSLMODE`）；**不要对已有库执行 `deploy/postgres/init.sql`**。当前真实 `gis_console` 已按控制面 `V1`–`V11` 迁移（V11 新增 `gis_toolbox_settings` 与 `gis_jobs.task_name/output_dir/result_json`，V7 将 `gis_datasets.category` 收敛为五类，V8 新增 `geology` 共六类；`gis_layers.service_type` 保留 `three_model` 并含 `gravity_field`；`model_3d` 可按协议发布 `3dtiles` 或 `three_model`）：业务元数据/任务表在 `gis_core`（`gis_datasets`、`gis_jobs`、`gis_layers`、`gis_outbox`），空间表在 `gis_data`，`public` 仅认证/API Key/Flyway 历史且无 `gis_*` 业务表；**Worker 只访问 `gis_core` 与 `gis_data`，不读取 `public`**。Worker 会在 `gis_core.gis_datasets` 上自动探测 `data_type+cog_key` 或 `category+artifact_key`（并可选探测 `center_*`）；`gis_core.gis_jobs` 必须含 V2 `started_at`/`finished_at`/`idempotency_key`（Worker 不探测 jobs 列；缺少时抢占 SQL 会报列不存在，见 [8.4](#84-布局探测时机与失败表现)、[8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)）。若使用独立/旧库，先执行控制面 `V1`–`V8` 迁移（至少 `V1`–`V3` 核心结构，`V6` 提供 `three_model`/`gravity_field` 类别，`V8` 提供 `geology` 类别与地质模型存储；当前控制面已至 `V11`，v1.9 工具箱另需 `V11`）；只有 `public` 业务表的旧布局不被 Worker 支持。**推荐统一目录**：`center_*`、`terrain`/`model_3d`/`geology` 类别与完整的 `artifact_key` 语义都按统一目录设计；旧契约表（现在也位于 `gis_core`，仅兼容/独立 Compose）虽然仍可运行新算子，但 `center_*` 无列可写、成品 Key 写入 `cog_key`（见 [8.1](#81-两种-schema-对比)）。
- **S3 启动行为**：Worker 启动时会 `HeadBucket` 检查并尝试**创建**缺失的受管桶（raw/cog/terrain/models + 重力桶；默认 4 个物理桶，`S3_GRAVITY_BUCKET` 覆盖时 5 个）。若凭据无 `CreateBucket` 权限，请预先由运维创建这些桶；否则 `/readyz` 会一直 503 并按 `STARTUP_RETRY_SECONDS` 重试。`gis-styles` 不在此检查中。
- **时间/超时**：本地可通过 `.env` 的 `GRACEFUL_SHUTDOWN_SECONDS` 等调整；`LEASE_TTL_SECONDS` 必须 ≥ 2 × `HEARTBEAT_INTERVAL_SECONDS`。

启动后验证：

```powershell
curl.exe -fsS http://127.0.0.1:9090/healthz   # {"status":"ok"}
curl.exe -fsS http://127.0.0.1:9090/readyz    # {"status":"ready"}；未就绪为 HTTP 503
curl.exe -fsS http://127.0.0.1:9090/metrics   # Prometheus 文本
```

> 只启动本服务而不创建任务也可以验证探针；要端到端跑通，需要通过控制面（或手工插入 `gis_jobs` 行 + 对应 `raw_key` 对象）创建任务。控制面与 Worker 的数据集/任务字段契约见第 8 节与第 6 节。

### 11.2 Docker Compose

[`docker-compose.yml`](docker-compose.yml) 用于**独立单机联调**：PostGIS + RustFS + RabbitMQ + Worker；**不包含控制面**，也不含 `gis-map-server`。若要与本机 `gis-console-server`/`gis-map-server`/Web 一起联调，通常是单独启动控制面/出图面/前端（端口规划见 [11.1](#111-windows--已有开发环境)），让它们连接同一套前置容器或既有 `gis_console` 库与 RustFS。

```powershell
Copy-Item .env.example .env
# 编辑 .env：DB_PASSWORD、S3_ACCESS_KEY/S3_SECRET_KEY、RABBITMQ_* 等；至少不能保留 change-me 占位符
docker compose up -d --build
docker compose ps
curl.exe -fsS http://127.0.0.1:9090/readyz
docker compose logs -f worker
```

| 服务 | 镜像 | 宿主机端口（均绑定 127.0.0.1） | 说明 |
| --- | --- | --- | --- |
| `postgres` | `postgis/postgis:18-3.7` | `${POSTGRES_HOST_PORT:-5432}` → 5432 | 首次空卷执行 `deploy/postgres/init.sql`，建 **`gis_core`**（旧契约 `data_type/cog_key` 的 `gis_datasets` + 含 V2 列的 `gis_jobs`）、`gis_data` schema 与 PostGIS 扩展；不创建 `public.gis_*` |
| `rustfs` | `rustfs/rustfs@sha256:2b7ab5b9…`（固定摘要） | `${RUSTFS_HOST_PORT:-9000}` → 9000；`${RUSTFS_CONSOLE_HOST_PORT:-9001}` → 9001 | S3 API / 管理台；凭据来自 `.env` 的 `S3_ACCESS_KEY`/`S3_SECRET_KEY`；Worker 自动确保 4 个桶，`gis-styles` 需控制面/运维创建 |
| `rabbitmq` | `rabbitmq:4-management-alpine` | `${RABBITMQ_HOST_PORT:-5672}` → 5672；`${RABBITMQ_MGMT_HOST_PORT:-15672}` → 15672 | 管理台 `127.0.0.1:15672`；用户/密码来自 `RABBITMQ_USER`/`RABBITMQ_PASSWORD` |
| `worker` | 本仓库 Dockerfile 构建 `gis-processor:0.1.0` | `${WORKER_METRICS_HOST_PORT:-9090}` → 9090 | 只发布探针端口；`read_only` + tmpfs + `cap_drop: ALL` + `no-new-privileges` |

要点：

- **端口仅本机**：所有 `ports` 均带 `127.0.0.1:` 前缀；9090 不是业务入口，只是探针/指标。如果只想在本机使用，不要把 `127.0.0.1:` 改成 `0.0.0.0:`。
- **构建与启动**：`docker compose up -d --build` 构建 Worker 并拉起全部服务；只改了 Worker 代码时 `docker compose up -d --build worker` 即可。`docker compose ps` 查看健康状态；`docker compose logs -f worker` 跟踪 JSON 日志。
- **影像/空间分析工具与 Python 依赖**：Compose 容器内使用镜像自带的 GDAL/gdal2tiles/gdal_contour（`build_imagery_tiles` 走 `engine="gdal2tiles"`；`reproject`/`contour` 走各自 GDAL/OGR 子进程）；本地 Windows vcpkg GDAL 缺 `gdal2tiles` 时切片自动回退逐瓦片 `gdalwarp`（上限 4096 瓦片）。v1.5 无需新增环境变量/桶；v1.6 新增 `S3_GRAVITY_BUCKET`（默认 `gis-cog`，不新增物理桶）并新增依赖 `netCDF4>=1.7,<2`（镜像内 1.7.6 + numpy 2.5.5，`pip install .` 自动安装；用于 `.nc4`/HDF5 重力数据，GDAL 镜像本身无 NetCDF/HDF5 驱动）。影像瓦片写 `gis-cog` 的 `tiles/{targetId}`，模型转换写 `gis-models` 的 `models/{targetId}`，Three.js 模型写 `gis-models` 的 `three/{id}`，重力数据默认写 `gis-cog` 的 `gravity/{id}`。
- **`.env` 注入**：Compose 通过 `env_file: .env` 读入，并用 `environment` 覆盖容器内地址：`DB_HOST=postgres`、`S3_ENDPOINT_URL=http://rustfs:9000`、`RABBITMQ_HOST=rabbitmq`、`WORK_DIR=/app/work`、`METRICS_HOST=0.0.0.0`、`GRACEFUL_SHUTDOWN_SECONDS=${GRACEFUL_SHUTDOWN_SECONDS:-60}`、`S3_TERRAIN_BUCKET=${S3_TERRAIN_BUCKET:-gis-terrain}`、`S3_MODELS_BUCKET=${S3_MODELS_BUCKET:-gis-models}`、`S3_UPLOAD_CONCURRENCY=${S3_UPLOAD_CONCURRENCY:-4}`、`MAX_TERRAIN_ZOOM=${MAX_TERRAIN_ZOOM:-12}`、`MAX_TERRAIN_TILES=${MAX_TERRAIN_TILES:-1024}` 等。`.env` 中写的 `127.0.0.1` 只用于本机裸跑，在 Compose 内会被覆盖。特别地，Compose 显式设置 `GDAL_BIN_DIR: ""`：容器内使用镜像 `/usr/bin` 下的 GDAL，避免宿主机 `.env` 里的 Windows `GDAL_BIN_DIR` 路径被带入容器后找不到工具（空字符串在 `config.py` 中等价于未设置，会回退到 `PATH`）。Compose 不再为敏感凭据提供硬编码回退：`.env` 必须提供 `DB_PASSWORD`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`RABBITMQ_USER`、`RABBITMQ_PASSWORD`（`.env.example` 中除 `guest` 用户名外均为占位值，必须替换；本地可用 `guest` 用户但请使用自定义密码，或按 `.env.example` 改成一致的自定义值）。
- **`QUEUE_BACKEND`**：Compose 的默认由 `.env` 决定（`${QUEUE_BACKEND:-rabbitmq}`）；`.env.example` 是 `rabbitmq`，当前本地联调 `.env` 是 `postgres`。设为 `postgres` 时 Worker 不消费 RabbitMQ（但 RabbitMQ 仍会启动并被 `depends_on` 等待，纯属多余依赖）；设为 `rabbitmq` 时需保证 `.env` 的 RabbitMQ 凭据与 Compose 创建的用户一致。**与控制面联调时两边必须一致**。
- **RustFS 桶与旧契约**：Compose 的 Worker 启动会自动创建 `gis-raw`/`gis-cog`/`gis-terrain`/`gis-models` 与重力桶（默认 `gis-cog`，合并后仍 4 个；若 `.env` 覆盖 `S3_GRAVITY_BUCKET`，会额外创建该桶）；`gis-styles` 不由 Compose 创建（Worker 不访问它），需要时由控制面启动或运维创建。`deploy/postgres/init.sql` 在 **`gis_core`** 建立旧契约表（`gis_datasets` 无 `center_*` 与 V2 数据集字段；`gis_jobs` 含 V2 时间/幂等列），不创建 `public` 业务表：在纯 Compose 单机里执行新算子时，`build_terrain`/`package_3dtiles` 的成品 Key 会写入 `cog_key` 列、`center_*` 跳过（地形 `layer.json`/3D `tileset.json` 自带定位）；V2 的 `source_dataset_id`/`file_size_bytes` 在该旧表中不存在，Worker 也不使用。要获得完整的统一目录行为，请按本节下文对接既有 `gis_console` 库。
- **`init.sql` 说明**：`deploy/postgres/init.sql` 仅在 `postgres-data` 卷为**空**、容器首次初始化时由 `/docker-entrypoint-initdb.d` 执行一次；它在 **`gis_core`** 按**任务书旧契约**创建 `data_type/cog_key` 的 `gis_datasets` 与含 V2 列的 `gis_jobs`，并创建 `gis_data` schema、启用 PostGIS。它不是迁移工具，不创建 `public.gis_*`；Worker 不会执行它，也不会自动改表。之后修改 `init.sql` 不会在已有卷上生效（需新卷或手工处理）。它不能替代控制面 Flyway `V1`–`V8`（当前控制面至 `V11`；`V11` 为 v1.9 工具箱字段）；对接已有 `gis_console` 时不要执行它。
- **改成对接既有 `gis_console` 数据库（重要）**：
  - 不要在这个 Compose 中启动本地 `postgres`，也不要对既有库执行 `deploy/postgres/init.sql`（旧契约与统一目录不同；`CREATE TABLE IF NOT EXISTS` 不会迁移既有 `gis_core` 表，还可能留下冲突对象；V3 业务表已不在 `public`）。
  - 让 `DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD/DB_SSLMODE` 指向既有实例。注意 Compose 的 `worker.environment` 把 `DB_HOST` 硬编码为 `postgres`、`DB_PORT` 为 `5432`；需修改 `docker-compose.yml`（或使用本地 override 文件）把 `DB_HOST` 改为既有库地址（例如同一 Docker 网络中的服务名；Docker Desktop 可用 `host.docker.internal` 访问宿主机，Linux 需 `extra_hosts`），并移除/停用 `postgres` 服务及 `worker.depends_on.postgres`。`DB_USER` 需要 `gis_core.gis_jobs`/`gis_core.gis_datasets` 与 `gis_data` 的相应权限；Worker 不访问 `public` 业务表。
  - 保留本地 RustFS/RabbitMQ（或同样改为既有地址）时，注意控制面的 `STORAGE_TYPE` 必须为 `s3` 且桶一致，否则 `raw_key` 不在 RustFS（见 [11.1](#111-windows--已有开发环境)）。
- 既有库已有控制面迁移的统一目录 `category/artifact_key`（含 `center_*` 与 V7 五类 + V8 `geology` 共六类，含 `model_3d`/`gravity_field`/`geology`；旧 `three_model` 行已并入 `model_3d`）时，Worker 会自动适配并完整写回 `center_*`/新成品 Key；如果库同时有旧列，按 [8.2](#82-布局探测规则) 的优先级读取。对接既有 `gis-dev-rustfs` 时确认上述 5 个逻辑桶（raw/cog/terrain/models/styles；重力默认复用 cog）与桶名一致；`gis-styles` 由既有控制面/运维管理，Worker 不会访问。
- **数据卷与清理**：`postgres-data`、`rustfs-data`、`rustfs-logs`、`rabbitmq-data` 为命名卷。`docker compose down` 停止并删除容器但保留卷；`docker compose down -v` **删除卷和其中的全部数据**（本地库、原始对象、COG、队列）。仅在确认不需要数据时使用。
- **资源与停机**：Compose Worker 的 `/app/work` 是 tmpfs，默认 2g（`WORK_TMPFS_SIZE` 可调）、`/tmp` 为 256m；大栅格/大 ZIP/地形切片/3D 包若出现 `No space left on device`/`ENOSPC`，调大 `WORK_TMPFS_SIZE`（或改成磁盘卷），并相应增加主机内存。`read_only: true` 下只有这两个 tmpfs 可写。`stop_grace_period` 默认 `${WORKER_STOP_GRACE_PERIOD:-90s}`，`GRACEFUL_SHUTDOWN_SECONDS` 默认 60；若调大后者，必须同步调大前者（例如 `WORKER_STOP_GRACE_PERIOD=150s` 对应 `GRACEFUL_SHUTDOWN_SECONDS=120`），否则 Docker 会在宽限未结束时 SIGKILL。Compose 的 Worker healthcheck 使用 `GET /readyz`，依赖不可用时容器会显示 unhealthy。
- **v1.9 工具箱说明**：镜像已内置 Node 24.22.0 与 `/opt/toolbox-node`（见 [5.22](#522-数据工坊v11317-个单职责工具)），但 Compose 的 Worker 默认**没有**把控制面 dataDir bind mount 进容器，也未设置 `TOOLBOX_DATA_DIR`。纯 Compose 单机模式下若要用 `toolbox_*`，需自行增加 `- <宿主 dataDir>:/app/toolbox` 挂载与 `TOOLBOX_DATA_DIR=/app/toolbox`（以及 `TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`），并让 `gis_jobs.params_json.dataDir` 指向可映射的数据目录；与既有 `gis-console-server` 联调请用 [11.4](#114-v19-工具箱本地联调控制面共享-datadir--容器挂载) 的 `docker run` 方案（当前本机 Worker 即该方式，非 Compose 启动）。
- **常用命令**：

```powershell
docker compose ps
docker compose logs -f worker
docker compose exec worker sh -c 'wget -qO- http://127.0.0.1:9090/readyz || true'   # 镜像内未必有 wget/curl，失败可改用宿主机 curl
docker compose up -d --build worker
docker compose restart worker
docker compose down
docker compose down -v          # 会删除全部本地数据卷，谨慎
```

### 11.3 启动入口、就绪探针与信号

- **入口**：安装后控制台脚本 `gis-processor`（`pyproject.toml` 的 `[project.scripts]`），或 `python -m gis_processor.main`。没有业务命令行参数/子命令；所有配置来自环境变量与 `.env`。镜像的 `ENTRYPOINT` 是 `gis-processor`，不要覆盖为其他命令（除非调试）。
- **启动顺序**：
  1. 以默认服务名/INFO 配置日志；加载并校验配置（失败退出 2）；
  2. `ProbeServer.start()` 绑定 `METRICS_HOST:METRICS_PORT`（失败退出 1）。此后 `/healthz` 已可用；
  3. 安装 SIGTERM/SIGINT 处理器；打开数据库连接池；
  4. 循环等待依赖：`repository.ping()`（`SELECT 1`）+ `storage.ensure_buckets()`（检查/创建受管桶：raw/cog/terrain/models + 重力桶；默认 4 个物理桶、`S3_GRAVITY_BUCKET` 覆盖时 5 个；**不访问 gis-styles**）；失败每 `STARTUP_RETRY_SECONDS` 重试，`/readyz` 503（`/healthz` 仍 200，因此 liveness 不会因依赖未就绪而杀掉 Pod）；
  5. 注册算子、创建消费者线程并启动；随后置 `ready`，`/readyz` 200，记录 `service.started`（含 `consumers`、`jobTypes`）。当前 `jobTypes` 为 **41 个**（18 个既有 + 17 个现行单职责 `toolbox_*` + 6 个废弃兼容；`probe` 为 light，其余 40 个为 heavy；完整路由见 [6.3](#63-rabbitmq-拓扑)）。
  - **注意**：启动依赖检查**不包含** RabbitMQ 连通性、`gis_core.gis_datasets` 列布局、`gis_core.gis_jobs` V2 列、后续依赖健康。RabbitMQ 不可达时线程会持续重连，但 `/readyz` 仍可能 200；`gis_core.gis_datasets` 缺表/缺列或仍在旧 `public` 布局，以及 `gis_core.gis_jobs` 缺 V2 列，都会在首次抢占时才暴露（见 [8.4](#84-布局探测时机与失败表现)）。
- **退出码**：0 = 正常停机（包括启动阶段收到信号而未 ready 的情况）；1 = 探针端口绑定失败或其他未捕获致命异常；2 = 配置校验失败。
- **信号**：Linux 容器中 K8s/Docker 发送 SIGTERM；本地 Ctrl+C 触发 SIGINT。收到后立即清 ready 并启动 [7.6](#76-优雅停机sigterm--sigint) 的协作式停机；重复发送信号**不会缩短**已冻结的宽限期，也不会强制退出——需要立即终止只能由外部 SIGKILL（K8s 会在 `terminationGracePeriodSeconds` 到期后执行）。Windows 本地没有 SIGTERM 语义，Ctrl+C 即 SIGINT；强制结束进程可能留下 `running` 任务等待租约过期/恢复。
- 探针端点的完整语义、状态码与指标见 [12. 可观测性](#12-可观测性)。

<a id="114-v19-工具箱本地联调控制面共享-datadir--容器挂载"></a>

### 11.4 数据工坊本地联调（v1.13；控制面共享 dataDir + 容器挂载）

> 本节记录 2026-12-27 在本机验证过、v1.13 继续沿用的联调方式：`gis-console-server`（8081）+ 既有 `gis_console` 库（`gis-dev-postgis`）+ RustFS（`gis-dev-rustfs`）+ 以 `docker run` 启动的 `gis-processor`（9090）。控制面、出图面、Web 均不在本仓库；Worker 的容器与 `GIS_TEST_*` 测试库均由外部管理。v1.13 对应控制面 commit `8498007`（数据工坊 6 组 17 个现行工具 + 6 个废弃兼容）；文中的 v1.12 镜像/实测数字均为历史记录，v1.13 的镜像与验证结果以 15.5 当前态（lead 回填）为准。

**1. 控制面前置（Flyway V11）**

- 控制面需先升级到包含 `V11__toolbox_workspace_and_jobs.sql` 的版本并重启，使 `V11` 迁移成功执行：新增 `gis_core.gis_toolbox_settings` 表与 `gis_jobs.task_name / output_dir / result_json` 列（以及 `(job_type, id DESC)` 索引）。Worker 不执行迁移；它会在首次使用时探测这些可选列（旧库缺列时 `result_json` 回退为空对象，但工具箱注册/摘要功能需要 V11）。v1.13 控制面基线为 `gis-console-server` commit `8498007`（`e3feee8` 完成影像工具收敛与 `imagery_tiles` 增强；数据工坊 6 组 17 个现行工具）。
- 验证：`public.flyway_schema_history` 最新 `version=11, success=true`；`GET http://127.0.0.1:8081/api/v1/ping` 返回 `pong=true`，`/v3/api-docs` 中出现 `/api/v1/admin/toolbox/{tools,settings,files,jobs,...}`。**不要**对既有 `gis_console` 执行 `deploy/postgres/init.sql`。
- dataDir 解析：优先 `gis_core.gis_toolbox_settings.data_dir`（单租户 `tenant_id=0`）；无行时用控制面 `TOOLBOX_DATA_DIR`（默认 `./data/toolbox`，**相对控制面启动 CWD**）。本机控制面 CWD 为 `E:\projects\gis-console-server`，故默认 `E:\projects\gis-console-server\data\toolbox`。控制面会自动创建 `inputs/`、`outputs/{tiles3d,postprocess,imagery,terrain,vector}/`、`.tmp/`。`gis_jobs.params_json.dataDir` 即这个宿主机绝对路径，`outputDir` 形如 `outputs/tiles3d/<时间戳>_<任务名>_<jobId>`。
- 管理端 `/api/v1/admin/toolbox/*` 需要 Bearer JWT：`POST /api/v1/auth/challenge`（获取 `challengeId`/`salt`/`difficulty`）→ 计算 nonce（`sha256(salt + ":" + nonce)` 前导零 bit 数 ≥ difficulty）→ `POST /api/v1/auth/login`（`username/password/challengeId/nonce`）。自动化 E2E 不依赖该口令，而是按控制面相同语义直写 `gis_jobs` 与派生 `gis_datasets`（见下）。

**2. Worker 容器（需要 bind mount，不能沿用旧容器）**

运行中的旧 `gis-processor` 容器是只读 rootfs、无 bind mount、无 `TOOLBOX_*` 环境变量；即使镜像已更新，也必须**重建容器**才能访问控制面 dataDir。仓库脚本 [`scripts/dev_worker_container.ps1`](scripts/dev_worker_container.ps1) 按原容器的全部运行参数（`--read-only`、`--cap-drop ALL`、`--security-opt no-new-privileges:true`、`/app/work` 2 GiB 与 `/tmp` 256 MiB tmpfs、`deploy_default` 网络、`127.0.0.1:9090`、`restart unless-stopped`、原 DB/S3/队列 env）重建，并追加：

```text
-v <dataDir>:/app/toolbox  -e TOOLBOX_DATA_DIR=/app/toolbox  -e TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules
```

管理员 PowerShell 默认禁止运行 `.ps1`，请显式绕过执行策略；脚本从 `.env` 读取 DB/S3 密钥（`--env-file`，不打印），并把 `.env` 里的 `127.0.0.1` 覆盖为容器网络地址（`DB_HOST=gis-dev-postgis`、`S3_ENDPOINT_URL=http://gis-dev-rustfs:9000`），同时清空 `GDAL_BIN_DIR` 使用镜像内 GDAL：

```powershell
# 构建镜像（Dockerfile 从 nodejs.org 下载并校验 Node 24.22.0；在 Linux 阶段 npm ci；需网络）
# 本机 PyPI 较慢，实测加 -PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple 可显著加速
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action build -PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple

# 预检：临时容器 gis-processor-preview，127.0.0.1:19090，WORKER_QUEUES=light（不抢 heavy 任务）
# 校验 /readyz、Node 24、Python 依赖（laspy/pyproj/Pillow）、/app/toolbox 可写，以及 17 现行 + 6 废弃 = 23 toolbox / 41 算子计数后自动删除
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action preview

# 切换：构建（或加 -NoBuild）、删除旧 gis-processor 容器、按新参数启动并等待 readyz
# 停旧容器前请确认没有正在运行的任务；v1.13 脚本默认 RollbackImage=gis-processor:0.1.0-v20（v1.12 的 20 工具 Worker），新镜像标签为 gis-processor:0.1.0-v21
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action cutover

# 回退（必要时）：用 gis-processor:0.1.0-v20 带 toolbox 挂载重建（v1.12 的 20 工具 Worker，用于应急/历史重试）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action rollback

# 查看容器/挂载/探针
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev_worker_container.ps1 -Action status
```

手工等价的关键参数（脚本已封装，供排查对照）：`docker run -d --name gis-processor --restart unless-stopped --network deploy_default -p 127.0.0.1:9090:9090 --read-only --cap-drop ALL --security-opt no-new-privileges:true --tmpfs /app/work:size=2g,uid=10001,gid=10001 --tmpfs /tmp:size=256m,uid=10001,gid=10001 --env-file .env -e DB_HOST=gis-dev-postgis -e S3_ENDPOINT_URL=http://gis-dev-rustfs:9000 ... -v "E:\projects\gis-console-server\data\toolbox:/app/toolbox" -e TOOLBOX_DATA_DIR=/app/toolbox -e TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules gis-processor:0.1.0`。Windows Docker Desktop 的 bind mount 对该镜像的 UID 10001 可读写（目录在容器内呈 `0777`，文件在宿主机可见）；**不要**把宿主机 `tools/toolbox-node/node_modules` 挂进 Linux 容器（含 Windows 原生二进制），镜像内已用 `npm ci` 安装 Linux 版本。`/app/work` 仍是 tmpfs，仅用于任务临时文件；产物直接写 `/app/toolbox/<outputDir>`（宿主机 dataDir）。

> 旧 Worker（v1.12 的 20 工具 Worker 仍注册 `toolbox_imagery_mosaic`/`clip`/`nodata`，v1.9 的 29 算子 Worker 更旧）不满足 v1.13 的 17 现行 + 6 废弃计数与 preflight，可能把新工具当未知类型或运行已下线工具。**先 cutover、再提交数据工坊任务**；`scripts/e2e_toolbox.py` 提交前会检查运行中的 `gis-processor` 容器具有 toolbox env，且 `TOOLBOX_ACTIVE_JOB_TYPES` 恰为 17 个现行工具、全部已注册、`TOOLBOX_LEGACY_JOB_TYPES` 长度为 6，否则拒绝提交。v1.12 时点（历史）实测 19090 预检与 rollback（v19、29 jobTypes）均通过；v1.13 实测（v21 预检/cutover 与 E2E 通过）见 [15.5](#155-本次交付验收记录) 与 [`2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)。

**3. 端到端脚本**（[`scripts/e2e_toolbox.py`](scripts/e2e_toolbox.py)，使用仓库 `.venv` 运行）

```powershell
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --gen-only                 # 只生成 17 个现行主算子 + 8 变体输入（完全离线，不连 DB/S3/Docker）
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py                            # 生成 + 提交 + 轮询 + 全量校验
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --only white_model,imagery_tiles,dem_contour
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --with-failure-check       # 追加一个必然失败的注册任务
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --extra reproject_raster,format_convert_raster,terrain_rgb
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --only dataset_reproject,dataset_transform  # dataset 输入模式（源 40/138，非注册）
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --cleanup                  # 跑完后清理本套 e2e 数据
.\.venv\Scripts\python.exe scripts\e2e_toolbox.py --cleanup-only             # 只清理历史 e2e_v20_* 数据
```

- 输入生成：GeoJSON（建筑/地块）、OBJ 立方体、带 GLB 的 b3dm 与 1.0 `tileset.json`（两份样例）、LAS 点云（laspy，EPSG:4326 经纬高 + RGB）、RGB GeoTIFF（WGS84，160×160；`beijing_rgb.tif` 为主图；v1.13 新增 160×160 的 `beijing_rgb_border.tif`，四周 24 px 纯黑 `#000000` 外框、与主图同范围，供 `nodataColor`/nearblack 变体使用；`beijing_rgb_2.tif` 范围 116.395..116.415，与主图重叠，供 `imagery_tiles_multi_4326` 作第二幅输入）、Float32 DEM（65×65，约 77–163 m；另由主 DEM 裁出 `beijing_dem_2.tif` 供 `terrain_mosaic` 多输入）、XYZ PNG 瓦片目录/ZIP/MBTiles。v1.12 的 `imagery/clip.geojson` 已随 `imagery_clip` 下线不再生成。栅格用宿主机 GDAL 生成（`--gdal-bin-dir` 或 `.env` 的 `GDAL_BIN_DIR`，否则 `PATH`）；GeoTIFF/DEM 生成需要 `gdal_translate`。`--gen-only` 不连 PostgreSQL/S3、不探测 Docker，dataDir 不存在时会创建，可写 `--gen-only --data-dir work\e2e_data`；未知/已下线 job key 在 gen-only 下也会被拒。
- 提交：直连 `127.0.0.1:5432/gis_console`（读 `.env` 的 `DB_*`，不打印密码），为每个任务生成唯一 `outputDir`（`<RUN_PREFIX>_<runId>_<key>`）与 `inputs/e2e_v20_<runId>/...` 输入；`registerAsDataset=true` 时先插入 `gis_datasets(status='processing', category=..., raw_key='toolbox/<outputDir>')` 并把任务 `dataset_id`/`targetDatasetId` 指向它，`queue='heavy'`、`status='pending'`，不写 `gis_outbox`（`QUEUE_BACKEND=postgres` 时 Worker 直接轮询 `gis_jobs`）。每次提交前要求 `gis_jobs` 没有其它 `pending/running` 任务（除非 `--allow-busy`）。
- 校验：`result_json` 必含字段与取值；`task-meta.json` 与 `result_json` 逐字段对齐并额外含 `schemaVersion`/`inputs`/`parameters`/`coordinateSystem`；宿主机输出目录文件集合/大小与 `files` 一致；`tileset.json`/`layer.json` 可解析、瓦片形态正确；注册任务按映射核对 bucket/prefix/artifactKey、S3 对象集合（`task-meta.json` 不得上传）、派生数据集 `status=ready`/`artifact_key`/`srid`/`bbox`/`meta_json`；未注册任务核对无 S3 上传、无数据集行、`datasetId=null`；`--with-failure-check` 核对失败任务最终 `status=failed`、`result_json.success=false` 且派生数据集 `status=failed`、`meta_json.toolboxError` 记录原因（默认 `MAX_RETRIES=3`，重试期间数据集保持 `processing`，脚本会等到终态后再断言）。
- dataset 输入模式（`--only dataset_reproject,dataset_transform`）：复用现有 ready 数据集 40（vector，`raw_key` 在 gis-raw）与 138（model_3d，raw ZIP），**非注册**；提交 `inputMode=dataset`、`inputPaths=[]`、`sourceDatasetId`，脚本校验 `result_json.inputMode=dataset`、`task-meta.inputs[0].source=dataset`/`datasetId`/`rawKey`/`artifactKey`，并对比提交前快照确认源数据集行（`status/raw_key/artifact_key/bbox/srid/meta_json/updated_at`）未变；无 S3 上传、无新数据集行。
- 清理（`--cleanup` / `--cleanup-only`）：只处理 `job_type LIKE 'toolbox_%' AND task_name LIKE 'e2e_v20%'` 的任务及其派生数据集（名称也须 `e2e_v20%`）、对应 S3 前缀（含单对象 `cog/{id}.tif`）、`<dataDir>/inputs/e2e_v20_*` 与 `<dataDir>/outputs/<分类>/e2e_v20_*`；`RUN_PREFIX=e2e_v20` 保持稳定以回收历史轮次，不会删除既有业务数据、outbox 或源数据集。v1.12 时点（历史）实测清理 `{jobs:28, datasets:21, s3_objects:36, local_dirs:29, errors:[]}`（主集+失败检查）与 `{jobs:2, datasets:0, s3_objects:0, local_dirs:3, errors:[]}`（dataset 模式），均无残留，`gis_outbox` 未写，源数据集 40/138 未变；v1.13 实测（run `v113_main`/`v113_dataset`）清理 `{jobs:25,datasets:19,s3_objects:35,local_dirs:26,errors:[]}` 与 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`，均 `errors=[]`。
- 产物：`work/e2e_toolbox_report_<runId>.json`（每个任务的 job id、dataset id、输出路径、期望注册值、S3/数据集证据与错误）、`work/e2e_toolbox_last.json`（最近一次 run 状态）；两者都不入库。
- OSGB：仓库不含真实 OSGB 样例，且无法用开源工具从零合成可被 OpenSceneGraph 读取的倾斜摄影 OSGB 数据。默认跳过 `toolbox_osgb_3dtiles` 任务（报告中标注 skipped），但会检查容器内 Node 24、`@haot/osgb-converter` 与 `osgb_convert.mjs` 语法；拿到真实样例后可用 `--osgb-sample <含 metadata.xml 的目录>` 把 OSGB 任务纳入同一轮 E2E（`--osgb-sample` 也可与 `--only osgb` 组合）。

**本机 v1.13 实测（2026-12-27 21:55–21:57 CST）**：新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）→ 19090 预检（41 jobTypes）→ cutover 成功（未实跑 rollback；旧镜像 `gis-processor:0.1.0-v20` 保留为默认回滚目标）→ E2E 主集+8 变体+失败检查 run `v113_main` **24/24 通过 + 失败检查通过**、dataset 模式 run `v113_dataset` **2/2 通过**，两次均完成清理；运行时引擎均为 `gdalwarp`。完整 job/dataset 编号、注册/S3 证据、`imagery_tiles_multi_4326` 产物与已知未覆盖项见 [`docs/archive/2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)（`work/e2e_toolbox_report_v113_*.json` 不入库）。

**v1.12 历史实测（历史，非当前）**（2026-12-27 20:41–20:47）：镜像 `gis-processor:0.1.0-v20`（ID `37944cf0de44`）→ 19090 预检（41 jobTypes）→ cutover（Worker `cea2a1913656-1-2e25f1a9`）→ 主集+8 变体+失败检查 **27/27 通过 + 失败检查通过**、dataset 模式 **2/2 通过**；OSGB skipped（工具链检查通过）；rollback 到 v19（29 jobTypes）后再次 cutover 回 v20。完整 job id、注册映射/S3、首轮修复、失败语义与清理证据见 [5.22.7](#5227-v112-本机联调验证记录)。v1.9 历史实测（13/13、4/4、2/2）见 [5.22.8](#5228-v19-历史联调验证记录)。

---

## 12. 可观测性

### 12.1 探针与指标端点

内部 HTTP 服务只实现以下 GET 路由（无鉴权；不要暴露到不可信网络）。PID 1 进程监听 `METRICS_HOST:METRICS_PORT`。

| 路径 | 状态码 | 响应 | 语义 |
| --- | --- | --- | --- |
| `GET /healthz` | 200 | `{"status":"ok"}`（`application/json; charset=utf-8`） | **存活**：探针 HTTP 服务在运行即可；不检查 DB/S3/RabbitMQ/是否 ready。适合 liveness/startupProbe。 |
| `GET /readyz` | 200 / 503 | 200 `{"status":"ready"}`；503 `{"status":"not_ready"}` | **就绪**：`ready` 事件已置位且未请求停机。`ready` 在“DB ping 成功 + 受管 S3 桶（默认 4 个；重力桶覆盖时 5 个）可用 + 全部消费者线程已启动”后设置；收到停机信号/开始停机即清除。**启动后是一次性置位，不会持续复查依赖**；不检查 RabbitMQ、不检查 `gis_core` 布局/V2 列、不检查 `gis-styles`。 |
| `GET /metrics` | 200 | Prometheus 文本 exposition 格式（`Content-Type` 由 `prometheus_client` 决定） | 始终可用（即使未 ready 或停机中，直到探针服务关闭）；使用独立 `CollectorRegistry`，只输出本服务的 3 个指标，不含 Python/进程默认指标。 |
| 其他路径 | 404 | `{"error":"not_found"}` | 无业务 API。 |
| POST/PUT/PATCH/DELETE | 405 | `{"error":"method_not_allowed"}` | 探针只读。 |

- `/readyz` 返回 503 的典型时机：启动中（依赖未就绪）、停机已请求；此时 **`/healthz` 仍为 200**。因此 K8s 中 liveness 不应使用 `/readyz`（否则依赖抖动会导致杀 Pod），就绪判断使用 `/readyz`。
- `Cache-Control: no-store`；响应带 `Content-Length`；HTTP/1.1。
- 就绪不包含 RabbitMQ：Worker 在 RabbitMQ 断连时会用重连循环继续尝试，`/readyz` 仍 200 但不会消费消息。监控需结合 RabbitMQ 队列深度/连接状态与日志 `rabbitmq.connection_error`。
- 指标基数标签：`job_type` 来自 `gis_jobs.job_type`（理论上可被控制面写入任意已允许值；当前允许集合很小），`queue` 为 `light`/`heavy`，`status` 为本服务内部结果值（`succeeded`/`failed`/`canceled`）。不要用高基数标签（如 jobId）。

### 12.2 Prometheus 指标

| 指标 | 类型 | 标签 | 语义 |
| --- | --- | --- | --- |
| `gis_jobs_total` | Counter | `job_type`, `status` | 任务终态结果计数。`SUCCEEDED`→`succeeded`；`FAILED`（含抢占即 `EXHAUSTED`）→`failed`；`CANCELED`→`canceled`。`RETRY`/`SKIPPED`/`RELEASED`/`LOST` 不计入。每个终态结果最多 +1。 |
| `gis_job_duration_seconds` | Histogram | `job_type` | 单次执行尝试的耗时（秒），从 `_execute_claimed` 开始到尝试结束（含立即释放/失败回写）。桶：`0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200`。抢占即 `EXHAUSTED`（未实际执行）不计。 |
| `gis_jobs_in_progress` | Gauge | `queue` | 当前正在执行的尝试数；进入 `_execute_claimed` 时 +1，尝试结束 `finally` 中 -1（包括开始前因停机释放）。用于并发占用观察，不跨进程聚合状态由 Prometheus 求和。 |

注意：`gis_jobs_total{status="failed"}` 统计“最终失败”次数，不统计中间重试（没有重试计数指标）；可用 `gis_job_duration_seconds_count` 观察总尝试量，与 `gis_jobs_total` 的差值理解重试/取消/释放等。队列积压（pending 数量、RabbitMQ ready/unacked）**没有内置指标**，请用 RabbitMQ exporter / 管理 API / SQL 观察（见第 14 节）。

示例 PromQL：

```promql
# 各算子失败终态速率
sum by (job_type) (rate(gis_jobs_total{status="failed"}[15m]))

# 失败率（按 job_type；无终态时结果为 NaN/空，可配合告警条件）
sum by (job_type) (rate(gis_jobs_total{status="failed"}[15m]))
/
sum by (job_type) (rate(gis_jobs_total[15m]))

# 尝试耗时 P95（按 job_type）
histogram_quantile(0.95, sum by (le, job_type) (rate(gis_job_duration_seconds_bucket[15m])))

# 当前执行中的任务数（按队列）
sum by (queue) (gis_jobs_in_progress)

# 每个 Pod 的抓取是否正常（示例）
up{job="gis-processor"}
```

`ServiceMonitor` 示例见 [`deploy/k8s/servicemonitor.yaml`](deploy/k8s/servicemonitor.yaml)；非 Operator 环境可使用 Pod 模板上的 `prometheus.io/scrape|port|path` 注解（清单已带）。两者同时启用可能重复抓取，二选一。

### 12.3 JSON 日志

- 全部业务日志走 `structlog` 输出到 **stdout**，一行一个 JSON 对象（`ensure_ascii=False`，便于直接采集）；`http.server` 默认访问日志被禁用（仅 `probe.http_access` debug）。
- 每条日志至少包含：`timestamp`（ISO 8601 UTC）、`level`（`info`/`warning`/`error` 等）、`event`（事件名，如 `job.succeeded`）、**`service`**、**`traceId`**、**`jobId`**。`service`/`traceId`/`jobId` 由 processor 兜底保证存在：非任务上下文 `traceId="-"`、`jobId=null`；任务上下文中 `traceId` 按第 6.2 节优先级选择、`jobId` 为任务 ID。
- 任务上下文还会绑定：`workerId`、`jobType`、`datasetId`、`queue`（`handle_message` 时用消息体 jobType/datasetId；PG 轮询用数据库值）。事件可带额外字段（如 `outcome`、`durationSeconds`、`progress`、`error`、`errorType`、`cogKey`、`srid`、`bytes`、`tableName`、`featureCount`、`reasons` 等）。
- 启动事件 `service.starting` 仅包含非敏感配置摘要（`service`、`workerId`、`queueBackend`、`workerQueues`、`workerConcurrency`、`metricsPort`、`dbHost`、`dbName`、`s3Endpoint`）；绝不含密码/密钥。GDAL debug 日志的 `args` 中 `PG:` 连接串已脱敏；常规 INFO 级别不打印 GDAL argv。
- 示例（字段按实际事件为准）：

```json
{"timestamp":"2026-01-01T00:00:00.000000Z","level":"info","event":"job.succeeded","service":"gis-processor","traceId":"b7e2c1a4-5f0e-4c2a-9b1d-0f6a9c3e2d11","jobId":42,"workerId":"gis-processor-heavy-6f9c8d7b5-x2k4p","jobType":"build_cog","datasetId":7,"queue":"heavy"}
```

- 常用事件：`service.starting`、`service.dependencies_ready`、`service.dependencies_not_ready`、`service.started`、`service.shutdown_requested`、`service.shutdown_waiting`、`service.stopped`、`config.invalid`、`probe.bind_failed`；`job.started`、`job.attempt_finished`、`job.succeeded`、`job.failed_will_retry`、`job.failed_final`、`job.attempt_error`、`job.aborted_for_shutdown`、`job.released_for_shutdown`、`job.aborted_canceled`、`job.aborted_lease_lost`、`job.claim_failed`、`job.heartbeat_failed`、`job.cleanup_failed`；`gdal.command_start|finished|failed|timeout|canceled`；`storage.*`；`rabbitmq.connection_error`、`rabbitmq.invalid_message_dead_lettered`；`pg_poller.*`；`ingest.*`、`probe.*`、`build_cog.*`、`build_terrain.*`、`package_3dtiles.*`、`extrude.*`、`clip.*`、`buffer.*`、`build_imagery_tiles.*`、`imagery_tiles.*`、`convert_model_3d.*`、`reproject.*`、`simplify.*`、`contour.*`、`ingest_three_model.*`、`ingest_gravity_field.*`。关键完成事件：`extrude.completed`（source/target dataset、要素数、三角面数、块数、字节数）；`imagery_tiles.completed`（source/target、format、tileCount、minZoom/maxZoom、engine）；`build_imagery_tiles.cog_fallback`（COG 下载失败回退 raw 的 warning）；`convert_model_3d.completed`（source/target、sourceFormat/targetFormat、upAxis、scale、顶点数、三角面数、fileCount、totalBytes）；`reproject.vector_completed`/`reproject.imagery_completed`、`reproject.vector_bbox_probe_failed`、`reproject.cog_fallback`；`simplify.completed`；`contour.completed`；`ingest_three_model.completed`；`ingest_gravity_field.completed`。`extrude_3dtiles`/`convert_model_3d`/`simplify`/`ingest_three_model` 不产生 `gdal.command_*` 事件；`build_imagery_tiles`/`reproject`/`contour` 与 `ingest_gravity_field` 的 GeoTIFF 分支会产生 `gdal.command_*`。
- 日志字段命名混合 camelCase（上下文字段）与 structlog 标准字段（`timestamp`/`level`/`event`）；采集侧按 `service`、`traceId`、`jobId`、`event` 建立索引即可关联控制面 trace。

---

## 13. Kubernetes 双池部署

[`deploy/k8s/`](deploy/k8s/) 提供**同一镜像、两种 env/资源规格**的双池 Worker 清单，不含 PostgreSQL / RustFS / RabbitMQ（它们可以同命名空间或外部托管）。

### 13.1 清单文件

| 文件 | 资源 | 说明 |
| --- | --- | --- |
| `namespace.yaml` | Namespace `gis-system` | 仅 `warn/audit` restricted（不 `enforce`），避免误伤可能放在同命名空间的依赖组件 |
| `configmap.yaml` | ConfigMap `gis-processor-config` | 非敏感公共配置：`QUEUE_BACKEND=rabbitmq`、DB/S3/RabbitMQ 地址（不含密码）、四个桶名（`S3_RAW_BUCKET`/`S3_COG_BUCKET`/`S3_TERRAIN_BUCKET`/`S3_MODELS_BUCKET`）、`S3_UPLOAD_CONCURRENCY=4`、`LEASE_TTL_SECONDS=60`、`HEARTBEAT_INTERVAL_SECONDS=10`、`GRACEFUL_SHUTDOWN_SECONDS=60`、`TASK_TIMEOUT_SECONDS=1800`、`MAX_ZIP_FILES`、`MAX_EXTRACT_BYTES`、`MAX_TERRAIN_ZOOM=12`、`MAX_TERRAIN_TILES=1024` 等；**不含 `gis-styles` 配置或任何密钥** |
| `secret.example.yaml` | Secret 模板 `gis-processor-secrets` | 仅 `stringData` 占位符 `DB_PASSWORD`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`RABBITMQ_PASSWORD`；**不在 kustomization 中**，不要直接 apply |
| `deployment-light.yaml` | Deployment `gis-processor-light` | 2 副本（HPA 2–4），`WORKER_QUEUES=light`，`WORKER_CONCURRENCY=2`，`requests 250m/512Mi`，`limits 1 CPU/1Gi`，work emptyDir 2Gi |
| `deployment-heavy.yaml` | Deployment `gis-processor-heavy` | 1 副本（HPA 1–3），`WORKER_QUEUES=heavy`，`WORKER_CONCURRENCY=1`，`requests 1 CPU/2Gi`，`limits 2 CPU/4Gi`，work emptyDir 20Gi；承担 `build_terrain`/`package_3dtiles`/`clip`/`buffer` 等全部重任务 |
| `service.yaml` | Service `gis-processor-metrics`（ClusterIP） | 选择两个池的全部 Pod，仅暴露 `9090/metrics`（端口名 `metrics`）；无业务端口 |
| `pdb.yaml` | PodDisruptionBudget `gis-processor` | `minAvailable: 1`，选择两个池（整应用至少 1 个 Pod） |
| `hpa.yaml` | HPA `gis-processor-light`、`gis-processor-heavy`（autoscaling/v2） | 默认包含；基于 CPU 70%，需要 metrics-server；不需要可从 kustomization 移除 |
| `networkpolicy.yaml` | NetworkPolicy `gis-processor` | 入站仅 monitoring 命名空间访问 9090；出站仅 DNS + gis-system 内 5432/9000/5672（按实际调整） |
| `servicemonitor.yaml` | ServiceMonitor `gis-processor`（CRD） | **可选**，需 Prometheus Operator；不在 kustomization 中，单独 apply |
| `kustomization.yaml` | Kustomization | 引用除 `secret.example.yaml`、`servicemonitor.yaml` 外的全部资源 |

统一约定：镜像 `ghcr.io/your-registry/gis-processor:0.1.0`（占位，需替换）、`imagePullPolicy: IfNotPresent`；`envFrom` 同时引用 ConfigMap `gis-processor-config` 与 Secret `gis-processor-secrets`，再用 `env` 覆盖池级参数；Pod 注解 `prometheus.io/scrape=true`、`port=9090`、`path=/metrics`；`containerPort 9090` 名为 `metrics`。镜像由仓库 [`Dockerfile`](Dockerfile) 构建，内置非 root 用户 10001 与 GDAL 3.10.2。

### 13.2 双池规格

| 维度 | light 池 | heavy 池 |
| --- | --- | --- |
| 消费队列 | `WORKER_QUEUES=light` | `WORKER_QUEUES=heavy` |
| 当前控制面路由 | **仅 `probe`**（`GisJobServiceImpl.routeQueue`：`"probe".equals(jobType) ? light : heavy`） | 其余 **17 种**：`ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer`（全部已实现） |
| 进程内并发 | `WORKER_CONCURRENCY=2` | `WORKER_CONCURRENCY=1` |
| Deployment `replicas` | 2 | 1 |
| HPA | 2–4，CPU 70% | 1–3，CPU 70%（默认包含；可按需移除） |
| requests / limits | 250m / 512Mi → 1 CPU / 1Gi | 1 CPU / 2Gi → 2 CPU / 4Gi |
| `GDAL_NUM_THREADS` / `GDAL_CACHE_MAX_MB` | 1 / 128 | 2 / 1024 |
| `/app/work` emptyDir | 2Gi | 20Gi（需容纳 DEM/解压/切片或 3D 模型/上传目录；见 13.3） |
| `/tmp` emptyDir | 1Gi | 1Gi |
| `WORKER_ID` | Downward API `metadata.name` | 同左 |
| 镜像 / 探针 / 安全上下文 / 宽限期 | 同一镜像；相同 | 同一镜像；相同 |

说明：

- **单机/Compose 与双池的路由差异**：单机或 Compose 只有 1 个 Worker 时，通常设 `WORKER_QUEUES=light,heavy`（模板默认值），这样控制面把任务发到哪个逻辑队列都能消费。但路由本身仍由控制面决定：`routeQueue` 只把 `probe` 发到 `light`，其余 17 种（`ingest_vector`/`build_cog`/`build_imagery_tiles`/`ingest_imagery_tiles`/`build_terrain`/`ingest_terrain_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model`/`ingest_gravity_field`/`build_geology_model`/`reproject`/`simplify`/`contour`/`clip`/`buffer`）一律发到 `heavy`。因此即便单机 Worker 同时订阅两个队列，`ingest_vector` 等在 RabbitMQ 模式下仍从 `gis.jobs.heavy` 到达（PG 模式下其 `gis_jobs.queue=heavy`，由包含 heavy 的 Worker 轮询）；拆成双池后 light 池只消费 `probe`（含其地形/3D 模型探测分支），heavy 池消费其余全部任务。
- light 池清单据此设 `WORKER_QUEUES=light`，资源按 `probe` 的轻量探测配置；**不要把 `build_imagery_tiles`/`ingest_imagery_tiles`/`build_terrain`/`ingest_terrain_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model`/`ingest_gravity_field`/`build_geology_model`/`reproject`/`simplify`/`contour`/`clip`/`buffer` 路由到 light**（当前控制面不会这样做，且 light 的 1Gi/2Gi 资源不适合）。heavy 池的 2 CPU/4Gi/20Gi 与 `MAX_TERRAIN_*` 默认限额按典型 DEM/3D 包估算；大范围 DEM 切片、大 3D 包/大模型转换、`build_imagery_tiles` 的高 zoom 瓦片金字塔与 `gdal2tiles`、`ingest_imagery_tiles`/`ingest_terrain_tiles` 的大预切片包、`build_geology_model` 的大钻孔集/高分辨率网格、`extrude_3dtiles` 的大要素数/复杂网格、`reproject`/`contour` 的大表/大 DEM、`ingest_three_model` 的大 FBX/PLY、`ingest_gravity_field` 的大网格/多历元或球谐合成，或高并发时需上调 heavy 的 requests/limits 与 work `emptyDir`，必要时独立扩容或拆分专用池（当前仅 light/heavy 两池）。`extrude_3dtiles`/`convert_model_3d`/`simplify`/`ingest_three_model`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 不依赖 GDAL，但解压/暂存/纯 Python 解析与上传的 CPU/内存仍计入 heavy Pod；`build_imagery_tiles`/`reproject`/`contour` 会启动 GDAL 子进程；`ingest_gravity_field` 的 GeoTIFF 分支也会启动 GDAL 子进程。
- heavy 池默认 `maxUnavailable: 1, maxSurge: 0` 的 RollingUpdate，避免滚动时同时存在两个 4Gi 内存的 heavy Pod；被中断任务通过优雅停机释放回 pending，由新 Pod 重跑。light 池 `maxUnavailable: 0, maxSurge: 1`。若集群资源充足，可调整 heavy 为 `maxSurge: 1` 以缩短中断窗口。
- HPA 基于 CPU 是粗略代理；GDAL 任务长尾明显，更贴近负载的信号是 RabbitMQ 队列深度（RabbitMQ exporter/KEDA）或 `gis_jobs` 中 pending 数。不需要 HPA 时，从 `kustomization.yaml` 删除 `hpa.yaml` 并保留 Deployment 的 `replicas`。HPA 缩容同样走优雅停机，不丢任务。
- 对外 Service 只有 `gis-processor-metrics`（ClusterIP，仅 9090）；不要在 Ingress/NodePort/LoadBalancer 中暴露它；它不是业务 API。

### 13.3 启动探针、宽限期与可写目录

- **探针**（两池相同）：`startupProbe` `GET /healthz`（2s 间隔、失败阈值 30，约 60s 启动窗口，可选）；`readinessProbe` `GET /readyz`（5s 间隔、3s 超时、失败阈值 3）；`livenessProbe` `GET /healthz`（10s 间隔、2s 超时、失败阈值 3）。`/healthz` 不依赖 DB/S3/RabbitMQ，所以依赖不可用只会使 Pod NotReady，不会触发重启；`/readyz` 在启动依赖（DB+S3）完成且消费者线程启动后变 200，停机时变 503。
- **`terminationGracePeriodSeconds: 90`**：进程内部等待上限是 `GRACEFUL_SHUTDOWN_SECONDS(60) + _SHUTDOWN_JOIN_MARGIN_SECONDS(15) = 75s`，剩余约 15s 留给进程退出/探针关闭/子进程回收。改大 `GRACEFUL_SHUTDOWN_SECONDS`（例如 120）时必须同步把 `terminationGracePeriodSeconds` 调到更大（例如 150–160），并保持 `TASK_TIMEOUT_SECONDS`/`LEASE_TTL_SECONDS` 与业务匹配。**不要加 `preStop` sleep**：本服务无业务入站流量需要摘除，SIGTERM 会立即被处理；sleep 会挤占在途任务宽限并推迟信号处理。
- **只读根文件系统**：容器 `readOnlyRootFilesystem: true`、`runAsNonRoot: true`、`runAsUser/runAsGroup: 10001`、`allowPrivilegeEscalation: false`、`capabilities.drop: [ALL]`；Pod `securityContext` 设置 `runAsNonRoot`、UID/GID 10001、`fsGroup: 10001`、`seccompProfile: RuntimeDefault`；`automountServiceAccountToken: false`。镜像本身以 `10001:10001` 运行，`/app/work` 属主 10001；挂载 emptyDir 后由 `fsGroup: 10001` 赋予组写权限。
- **volumes**：`work` → `/app/work`（light `sizeLimit: 2Gi`、heavy `20Gi`），`tmp` → `/tmp`（`1Gi`），均为 `emptyDir`（节点本地盘；`sizeLimit` 需运行时支持；不计入镜像层）。任务原始文件、解压内容、warp/ENVI 中间件、地形切片、3D 上传目录和 COG 都落在 `/app/work/job_{id}`；`MAX_EXTRACT_BYTES` 仅限制 ZIP 解压，不限制原始文件/磁盘总占用，`MAX_TERRAIN_TILES` 只限制瓦片数量不限制字节数。请确保节点 ephemeral storage 与 Pod 驱逐阈值能容纳 heavy 的 20Gi；多个 heavy 副本/同节点多 Pod 会放大磁盘需求。**地形/3D 大文件建议**：调大 `MAX_TERRAIN_*` 或处理大型 DEM/3D 包前，先评估“原始 + 解压 + 工作栅格（`warped_3857.tif`/`dem.bin`）+ 切片输出”的峰值；按需提高 heavy 的 work `sizeLimit`（例如 40–60Gi）并确认节点 ephemeral storage。当前清单不挂载 PVC（`emptyDir` 随 Pod 删除、任务结束即清理、不跨 Pod 共享）；若未来需要跨重试/跨 Pod 缓存大型中间产物，再考虑 RWX PVC/对象缓存，这不是当前实现。不建议 `emptyDir.medium: Memory`（会占内存且受 memory limit 影响）。
- **安全上下文与镜像用户一致**：Dockerfile 创建 UID/GID 10001 的 `gisprocessor` 用户、`/app/work` chown 10001 并 `chmod 0750`；K8s 的 `runAsUser: 10001` 与 `fsGroup: 10001` 必须保持与镜像一致，否则写 `/app/work` 会权限失败。`emptyDir` 挂载会覆盖镜像内 `/app/work` 的属主，但 `fsGroup` 会修正卷的组权限（必要时可设置 `fsGroupChangePolicy: OnRootMismatch`）。
- 不需要 `ServiceAccount` 权限、不需要 hostPath/特权/额外 capability；镜像不含 shell 工具也能运行（entrypoint 为 Python 控制台脚本）。

### 13.4 部署前置条件

1. **先完成控制面数据库迁移（当前 V1–V11；V11 新增 `gis_toolbox_settings` 与 `gis_jobs.task_name/output_dir/result_json`，V4 增加 `gis_layers.service_version`、V5 增加 MVT 服务类型、V6 增加 `three_model`/`gravity_field` 服务类型并临时扩展类别、V7 将 `three_model` 合并进 `model_3d` 收敛为五类、V8 新增 `geology` 类别与地质模型存储，V9/V10 为控制面文件夹/API Key 迁移，Worker 不访问 `gis_layers`）**：`gis-console-server` 的 Flyway 已将业务表迁至 **`gis_core`**（`gis_core.gis_jobs`、`gis_core.gis_datasets`；当前统一目录为 `category/artifact_key`、`center_lng/lat/alt`、V2 数据集字段 `source_dataset_id`/`file_size_bytes`；`gis_core.gis_jobs` 含 V2 `started_at`/`finished_at`/`idempotency_key`；`gis_datasets.category` 为 **V7 五类 + V8 `geology` 六类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`），并创建 `gis_core.gis_layers`/`gis_core.gis_outbox`、`gis_data` schema、PostGIS 扩展；`public` 仅认证/API Key/Flyway 历史，**Worker 不访问 `public`**，也**不会**建表/迁移。若只完成到 V1/V2、业务表仍在 `public`，Worker 会报 `gis_core.gis_datasets 不存在`；`gis_core.gis_jobs` 缺 V2 列会在抢占时失败；若未应用 V6，则无法识别 `gravity_field` 类别；若未应用 V7，则 `three_model` 仍是独立类别/约束，`ingest_three_model` 的 `model_3d` 上传路由与 `modelFormat` 语义不完整；若未应用 V8，则无法识别/存储 `geology` 类别、`build_geology_model` 任务与 `geology/{id}` 产物。统一目录库是新算子完整能力的推荐布局；`gis_core` 内的旧契约表也能运行（但无 `center_*` 列、成品 Key 写 `cog_key`，见 [8.1](#81-两种-schema-对比)）。建议先确认 [8.3](#83-自查方式) 的 SQL。
2. **依赖服务可达**：PostgreSQL、RustFS/S3、RabbitMQ；RabbitMQ 中三个队列可以不存在（Worker 会幂等声明），但**若已存在同名队列，参数必须与 Worker 完全一致**（Quorum、DLX、delivery-limit 10000；见 [17.5](#175-rabbitmq-报-precondition_failed)）。控制面 Outbox 使用的队列名/权限应一致。
3. **ConfigMap 地址**：清单默认假设三者位于 `gis-system`，Service 名 `postgres`（5432）、`rustfs`（9000）、`rabbitmq`（5672），`DB_NAME=gis_console`、`DB_USER=gis_processor`、`DB_SSLMODE=prefer`。请按实际修改：
   - 依赖在别的命名空间：改 `DB_HOST`/`S3_ENDPOINT_URL`/`RABBITMQ_HOST` 为对应的 `*.svc.cluster.local`；并同步修改 `networkpolicy.yaml` 的出站 `namespaceSelector`（或改用 `ipBlock`）。
   - 依赖在集群外（RDS、云对象存储、托管 MQ）：改地址与 TLS 设置（`DB_SSLMODE`、`S3_ENDPOINT_URL` 可用 https、RabbitMQ 当前仅明文 AMQP），并在 NetworkPolicy 中放行对应 CIDR/端口（或删除该策略并按组织网络规范另行配置）。
   - `DB_USER` 使用具备所需权限的专用账号；S3 凭据需要受管桶（`gis-raw`/`gis-cog`/`gis-terrain`/`gis-models` + 重力桶；默认重力桶复用 `gis-cog`，覆盖时另加）的 `HeadBucket`/`CreateBucket`（首次自动建桶）与对象读写权限（按只读/读写最小化：raw 只读，其余成品桶读写）；**不要授予 `gis-styles` 访问权限**，Worker 不会访问它。`gis-styles` 由控制面/运维创建。RabbitMQ 用户需三个队列的 configure/write/read 与控制面发布权限。
4. **镜像**：构建并推送，例如 `docker build -t ghcr.io/your-registry/gis-processor:0.1.0 . && docker push ghcr.io/your-registry/gis-processor:0.1.0`；替换两个 Deployment 中的镜像（或 `kustomize edit set image`）。私有仓库需在 Pod spec 增加 `imagePullSecrets`（清单未内置）。不要把 `latest` 用于生产。
5. **监控命名空间**：NetworkPolicy 假设 Prometheus 所在命名空间带有 Kubernetes 自动标签 `kubernetes.io/metadata.name=monitoring`；实际名称不同请修改两条策略。若不用 Prometheus/NetworkPolicy，可从 kustomization 移除 `networkpolicy.yaml`，但建议保留网络隔离。
6. **可选**：metrics-server（HPA 依赖）；Prometheus Operator（仅 ServiceMonitor 需要）。

### 13.5 创建 Secret 与部署步骤

**不要直接 apply `secret.example.yaml`**（占位值不可用），也**不要提交真实 Secret**。推荐使用 `kubectl create secret` 或 External Secrets Operator/Vault/Sealed Secrets（同步生成同名 `gis-processor-secrets`，包含四个键：`DB_PASSWORD`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`RABBITMQ_PASSWORD`）。本仓库 `.gitignore` 已忽略 `deploy/k8s/secret.yaml`；若选择复制模板的方式，仍请确认 `git status` 不包含该文件。

```bash
# 1) 创建命名空间（kustomization 也会包含，先创建便于随后建 Secret）
kubectl apply -f deploy/k8s/namespace.yaml

# 2) 创建 Secret（避免把密码写进 shell history：可交互 read -s 或使用 --from-file / ESO）
kubectl -n gis-system create secret generic gis-processor-secrets \
  --from-literal=DB_PASSWORD='<db-password>' \
  --from-literal=S3_ACCESS_KEY='<s3-access-key>' \
  --from-literal=S3_SECRET_KEY='<s3-secret-key>' \
  --from-literal=RABBITMQ_PASSWORD='<rabbitmq-password>'

# 3) 按实际环境修改 configmap.yaml（依赖地址/库名/用户等；不要写入密码）
#    例如：$EDITOR deploy/k8s/configmap.yaml

# 4) 预览并部署（namespace + configmap + 两个 Deployment + Service + PDB + HPA + NetworkPolicy）
kubectl kustomize deploy/k8s > /tmp/gis-processor-k8s.yaml   # 仅渲染预览
kubectl apply -k deploy/k8s

# 5) 观察（Deployment 引用不存在的 Secret 时 Pod 会 CreateContainerConfigError，直到 Secret 创建）
kubectl -n gis-system get pods -l app.kubernetes.io/name=gis-processor -o wide -w
kubectl -n gis-system rollout status deployment/gis-processor-light
kubectl -n gis-system rollout status deployment/gis-processor-heavy

# 6) 日志与探针
kubectl -n gis-system logs -l app.kubernetes.io/name=gis-processor --tail=100
kubectl -n gis-system port-forward svc/gis-processor-metrics 9090:9090
curl -fsS http://127.0.0.1:9090/readyz
```

注意：

- 先 Secret 后 Deployment 最顺畅；如果先 `kubectl apply -k`，Pod 会停在 `CreateContainerConfigError`（缺 Secret）而不是崩溃，创建 Secret 后自动恢复。Secret 键名必须与上述四个一致；缺少 `DB_PASSWORD` 等配置校验失败会 CrashLoop（exit 2）。
- `kubectl apply -k` 也包含 HPA 与 NetworkPolicy；如不需要，先从 `kustomization.yaml` 移除对应行再 apply。`kubectl apply -k` **不会**创建 `secret.example.yaml` 或 `servicemonitor.yaml`。
- 修改 ConfigMap/Secret 内容**不会**自动重启 Pod（envFrom 注入的环境变量在容器启动时固定，且 Pod 模板未变）：需手动执行 `kubectl -n gis-system rollout restart deployment/gis-processor-light deployment/gis-processor-heavy`，再确认滚动完成。修改 Deployment 的 env/镜像等模板字段时，`kubectl apply -k` 本身会触发滚动。
- `kubectl delete -k deploy/k8s` 会连同 Namespace `gis-system` 一起删除（若同一命名空间内有你的依赖组件如 Postgres，也会被删除！）。不要在共享/生产命名空间随意执行；更精细的删除应针对具体 Deployment/Service 等资源，或先移除 `namespace.yaml`。
- `deploy/k8s` 不负责控制面迁移、不部署 DB/S3/RabbitMQ、不部署 `gis-map-server`/`gis-console-server`。分钟级联调可先在 Compose 跑通，再按本节迁移。
- 本服务已注册 **41 种** `job_type`（18 个既有控制面白名单算子 + 17 个现行单职责 `toolbox_*` + 6 个废弃兼容；含 v1.3 `extrude_3dtiles`、v1.4 `build_imagery_tiles`/`convert_model_3d`、v1.5 `reproject`/`simplify`/`contour`、v1.6 `ingest_three_model`/`ingest_gravity_field`、v1.8 `ingest_imagery_tiles`/`ingest_terrain_tiles`、v1.9 `build_geology_model` 与 v1.13 数据工坊）；若后续控制面新增算子，需先在 Worker 实现并注册（见 [16.3](#163-新增-jobhandler)），再更新部署镜像；路由仍以控制面 `routeQueue` 为准（当前只有 `probe` 走 light）。**v1.9 工具箱额外前置**：heavy Worker 需挂载控制面 dataDir 并设置 `TOOLBOX_DATA_DIR`（当前 `deploy/k8s` 清单未默认配置，见 5.22.5 与 11.4），否则 `toolbox_*` 任务会因 dataDir 不存在/越界失败；镜像已内置 Node 24 与 `/opt/toolbox-node`。

### 13.6 NetworkPolicy 与 ServiceMonitor

- `networkpolicy.yaml` 是**同时包含 Ingress 与 Egress 的白名单策略**：`podSelector` 为 `app.kubernetes.io/name=gis-processor`，未列出的入站/出站一律拒绝。
  - 入站：仅 `namespaceSelector` 匹配 `kubernetes.io/metadata.name=monitoring` 的 Pod 访问 TCP 9090。没有业务端口；不创建 Ingress/NodePort/LoadBalancer。
  - 出站：DNS（`kube-system` 的 UDP/TCP 53）；同命名空间（`gis-system`）的 5432/9000/5672。**这三条依赖假设见 [13.4](#134-部署前置条件)；依赖在别处时必须同步调整，否则会出现“readyz 200 但任务失败/RabbitMQ 不消费”或启动依赖重试。**
  - 按 Kubernetes NetworkPolicy 语义，Pod 所在节点与 Pod 之间的流量不受策略限制，kubelet 的 HTTP 探针通常不受影响；若所用 CNI 行为不同导致探针失败，请放行节点 CIDR 到 9090。若使用 NodeLocal DNSCache，DNS 目的地址可能不是 kube-system Pod，需按实际地址放行。
  - 排障时 `kubectl port-forward` 的流量若被 CNI 拦截，可 `kubectl exec` 进入 Pod 访问 `http://127.0.0.1:9090/readyz`，或临时加一条允许本机/监控命名空间的 ingress 规则验证。
- `servicemonitor.yaml`（可选）：Prometheus Operator 已安装后单独 `kubectl apply -f deploy/k8s/servicemonitor.yaml`；它选择 `gis-processor-metrics` Service 的 `metrics` 端口抓 `/metrics`（30s 间隔、10s 超时），并需 `release: prometheus` 标签与集群 Prometheus 的 `serviceMonitorSelector` 匹配（按实际修改/删除）。使用 ServiceMonitor 时移除 Pod 模板上的 `prometheus.io/*` 注解，或确认 Prometheus 未启用注解抓取，避免重复。没有 Operator 时，保留清单中的 Pod 注解即可由支持注解抓取的 Prometheus 采集；也可自行创建 PodMonitor/静态配置。
- 指标抓取需要 Prometheus（monitoring 命名空间）能访问 Pod 9090；NetworkPolicy 的出站不限制抓取响应（抓取是 Prometheus 发起的入站）。Service 只暴露 9090，不暴露业务端口。

---

## 14. 运维手册

> 以下 SQL 直接操作任务/数据集/队列，执行前确认目标环境、先备份或使用事务；不要把示例中的占位符/密码写入脚本或历史记录。

### 14.1 查看队列、消息与投递计数

```bash
# Compose（管理台 127.0.0.1:15672；rabbitmqctl 在容器内）
docker compose exec rabbitmq rabbitmqctl list_queues \
  name type messages messages_ready messages_unacknowledged consumers arguments

# K8s：进入 RabbitMQ Pod（名称以实际为准）执行相同命令
kubectl -n gis-system exec <rabbitmq-pod> -- rabbitmqctl list_queues \
  name type messages messages_ready messages_unacknowledged consumers arguments
```

- 期望看到 `gis.jobs.light`、`gis.jobs.heavy` 为 `quorum`，`gis.jobs.dlq` 为 `classic`；`arguments` 中应有 `x-queue-type=quorum`、`x-dead-letter-exchange=""`、`x-dead-letter-routing-key=gis.jobs.dlq`、`x-delivery-limit=10000`。`messages_ready` 堆积、`consumers=0` 通常表示没有 Worker 在消费（`WORKER_QUEUES`/连接/vhost/权限问题）。
- 管理 HTTP API（Compose 管理端口只绑本机；K8s 可 port-forward 到管理服务）：

```bash
# 查看队列详情（vhost "/" 需 URL 编码为 %2F）
curl -s -u "$RABBITMQ_USER:$RABBITMQ_PASSWORD" \
  "http://127.0.0.1:15672/api/queues/%2F/gis.jobs.heavy"

# 只读 peek DLQ：ack_requeue_true 不删除消息，仅查看
curl -s -u "$RABBITMQ_USER:$RABBITMQ_PASSWORD" -H 'content-type: application/json' \
  -X POST "http://127.0.0.1:15672/api/queues/%2F/gis.jobs.dlq/get" \
  -d '{"count":10,"ackmode":"ack_requeue_true","encoding":"auto"}'
```

- 没有内置队列深度指标；生产建议部署 `rabbitmq_prometheus` / rabbitmq-exporter，并对 ready/unacked、消费者数、DLQ 深度告警。PG 模式可用 SQL 观察：`SELECT queue, status, count(*) FROM gis_core.gis_jobs WHERE status IN ('pending','running') GROUP BY queue, status;`（`running` 再按 `lease_until < now()` 区分过期）。

### 14.2 DLQ 检查与消费建议

- 本服务不消费 `gis.jobs.dlq`；DLQ 有消息不会自动重试。先通过管理台 “Get messages” 或上面的 peek API 查看消息体与 headers（`X-Trace-Id`、`x-death`），从 `jobId` 关联 `gis_jobs`/`gis_datasets` 与日志。
- 常见原因分类：
  - 消息体非法（非 JSON、缺字段、类型错误）：无 DB 副作用；修正发布方后丢弃/重放即可，但重放非法消息仍会进 DLQ。
- 未注册的 `job_type`（当前 **41 种**均已实现；剩余可能是拼写错误、消息伪造、控制面提交了已废弃的工具，或控制面/Worker 版本不一致）：`error_message` 含 `UnknownJobTypeError: 未注册的 job_type: ...`；不能靠重试解决，需对齐版本或修正消息类型。
  - 业务耗尽（GDAL 失败、对象缺失、权限/磁盘/DB 写入失败等）：`gis_jobs.status='failed'`、`error_message` 为最后一次错误；先修复根因（见第 17 节），再按 [14.3](#143-重放失败任务) 处理。
  - `x-delivery-limit` 达到 10000：通常是 `RETRY` 循环（如 `gis_datasets` 缺表/缺列导致 `claim_job` 持续异常，见 [8.4](#84-布局探测时机与失败表现)）；`x-death` 中通常可见 `delivery_limit` 原因。修复 schema 后需清理这些消息，任务行可能仍是 `pending`。
  - 抢占时数据集缺失：`error_message="dataset not found for job"`，`gis_jobs.status='failed'`；需先恢复数据集行/关联。
- 消费 DLQ 的建议（若自建消费者/工具）：
  1. 先只读检查/告警，不要一上来 `requeue` 回主队列或自动重新发布；DLQ 中大多数消息对应的任务已是 `failed`，盲目重发只会被 `claim_job` 判为终态/或再次失败。
  2. 消费者需**幂等**、手动 ACK（不要 auto_ack），处理失败时不要无限 requeue 回 DLQ；保留原消息体、`X-Trace-Id` 等 headers 便于审计。
  3. 更适合用管理台/API 按条处理：修复根因 → 重置 DB 状态 → 发布到正确主队列 → 清理 DLQ 原消息；或在外部系统落库为“死信工单”后再人工重放。
  4. 如需临时停靠，可用 Shovel 将 DLQ 转入独立“parking”队列并配置告警；不要让 DLQ 成为无监控的垃圾堆。
- 不要随意删除/重建有积压的 DLQ 或主队列；先确认消息对应的 `gis_jobs` 状态与业务可重放性。

### 14.3 重放失败任务

**最稳妥的路径是控制面重试接口**（管理端鉴权）：`POST /api/v1/admin/jobs/{id}/retry`；仅 `failed`/`canceled` 允许。当前实现（`GisJobServiceImpl.retry`）会把状态改回 `pending`、清空 `error_message/worker_id/lease_until`、`progress=0`、更新 `traceId`，并重置 V2 的 `started_at`/`finished_at` 为 `NULL`（下次首次抢占重新写 `started_at`；见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)），RabbitMQ 模式下写 Outbox 重新发布消息；PG 模式下等待轮询。**但它仍不会清零 `retry_count`，也不会把 `gis_datasets.status` 改回 `processing`**（成功后 Worker 会置 `ready`；失败则置 `failed`）。

由于抢占条件要求 `retry_count < MAX_RETRIES`，对**因重试耗尽而 failed** 的任务，直接调用 retry 不会被重新执行：
- RabbitMQ：重新投递的消息 `claim_job` 返回 `EXHAUSTED` → 再次判 `failed` → 进 DLQ；
- PG：`claim_next_job` 过滤掉 `retry_count >= MAX_RETRIES` 的 `pending` 行，随后的 `fail_exhausted_jobs` 会把它再次置 `failed`。

因此，对耗尽任务，在确认根因已修复后，先重置重试计数，再调用控制面 retry（推荐顺序）：

```sql
-- 仅对确认需要重放的失败任务执行；先查询确认
SELECT id, dataset_id, status, retry_count, queue, started_at, finished_at,
       left(error_message, 120) AS err
FROM gis_core.gis_jobs WHERE id = :job_id;

-- 当前控制面 retry 不会清零 retry_count：先仅重置计数（保持 failed 以便控制面 retry 接口接受）
UPDATE gis_core.gis_jobs
   SET retry_count = 0, updated_at = now()
 WHERE id = :job_id AND status = 'failed';
-- 然后：POST /api/v1/admin/jobs/{job_id}/retry
-- RabbitMQ：Outbox 会发布一条新消息到 gis.jobs.<queue>；PG：任务置 pending 后被轮询抢占
-- 成功后 Worker 会把 dataset 置 ready；不要再手动把 dataset 改成 ready（除非明确要跳过处理）
```

- 如果控制面重试接口不可用（或想直接重放 DLQ 消息）：可把 DB 行改为 `pending` 并清零 `retry_count`；RabbitMQ 模式还需向对应主队列重新发布**原消息体**（保持 `jobId/datasetId/jobType/traceId` 与 header），并同时处理 DLQ 原消息；PG 模式只需 DB 为 `pending`（且 `retry_count < MAX_RETRIES`、`queue` 在某个运行中 Worker 的 `WORKER_QUEUES` 内），下一轮轮询会抢占。此路径更容易出错，优先使用控制面 retry。
- **DLQ 旧消息清理**：通过控制面 retry 后，DLQ 里通常还留有该任务上一次的死信副本。若之后有人把它重新投回主队列：任务已 `pending/running` 时再次抢占会 `BUSY` 重入队（重复投递但不会双执行）；已 `succeeded` 时 `TERMINAL` → ACK 丢弃。即使如此也建议清理/确认，避免 DLQ 深度告警和额外投递。管理台删除/peek 使用 `ack_requeue_false`（会删除被取出的消息）要谨慎。
- 不建议直接把 `failed` 改成 `pending` 而不重置 `retry_count`（见上），也不要在不知道队列模式时手工 publish：`QUEUE_BACKEND=postgres` 时只需 DB 状态，RabbitMQ 模式需要消息，二者机制不同。
- 若根因是未注册的 `job_type`（拼写错误、控制面/Worker 版本不一致或未来新增算子尚未部署），重放只会再次失败；应先对齐控制面白名单/路由与 Worker 版本，或放弃该任务。

### 14.4 任务卡住、租约过期与恢复

先判断状态与“卡在哪一层”：

| 现象 | 可能原因与检查 | 恢复方式 |
| --- | --- | --- |
| `pending` 长时间不执行（RabbitMQ） | 没有消息/Outbox 未发送或发送失败、`queue` 与 Worker 消费池不匹配、消息在 DLQ、Worker 未连接（`/readyz` 仍可能 200）、`retry_count >= MAX_RETRIES` 的 pending 残留 | 查 `gis_core.gis_outbox`、队列深度/消费者数、Worker 日志 `rabbitmq.connection_error`；确认 `WORKER_QUEUES` 覆盖该 `queue`；修复后按 [14.3](#143-重放失败任务) 重置/重发；`retry_count>=max` 的 pending 在 RabbitMQ 模式只有消息重投时才会被 `claim_job` 回收 |
| `pending` 长时间不执行（PG） | Worker 未运行/`WORKER_QUEUES` 不含该队列、轮询异常、`retry_count >= MAX_RETRIES`（会被 `fail_exhausted_jobs` 置 failed）、`queue` 值不在 light/heavy | 查 Worker 日志 `pg_poller.*`、`WORKER_QUEUES`、`QUEUE_BACKEND` 一致性；`recovery_check_interval` 内会自动回收已耗尽行 |
| `running` 且 `lease_until < now()` | Worker 崩溃/被强杀、心跳连续失败。RabbitMQ：消息若仍在 unacked，连接关闭后重投并可重新抢占；若消息已被 ACK/丢失，则**没有自动 janitor**（Worker 不对 running 做过期巡检），任务会一直保持 running；PG：轮询器会自动抢占过期行 | 先确认原 Worker 已停止（避免仍持有有效租约时被抢），等待/确保租约过期；RabbitMQ 确认队列里是否有该任务消息——若没有，重置 DB 为 `pending`（`retry_count` 视业务决定，通常保留当前值或按重放流程清零）并重新发布消息；PG 模式等待下一轮轮询即可（必要时用 `fail_exhausted_jobs` 的等价条件处理耗尽） |
| `running` 且 `lease_until` 正常刷新 | 任务确实在运行（长耗时 GDAL/大文件下载/上传） | 看日志 `gdal.command_start`（debug）、进度、`lease_until` 是否更新；不要重复抢占/重发；检查磁盘/CPU/内存与 GDAL 超时 |
| `running` 但 `retry_count >= MAX_RETRIES`、租约过期 | 最后一次尝试的 Worker 崩溃；RabbitMQ 若消息可重投会走 `EXHAUSTED`→failed→DLQ；PG 由 `fail_exhausted_jobs` 置 failed | RabbitMQ：确认消息；必要时让消息重投或按重放流程处理；PG：等待回收器 |
| `canceled` 仍占用 worker/不停 | 控制面已改状态，Worker 最迟下一次心跳（默认 10s）发现并终止 GDAL（取消检测后 SIGTERM，等待最多 2s 再 SIGKILL 进程组）；若 Worker 已失联，消息重投时 `TERMINAL` 被 ACK | 查 `worker_id` 对应 Pod 日志；确认心跳周期；必要时重启该 Pod（其任务因 terminal 不再被抢占） |
| 进度长时间不变 | 进度只在检查点更新（下载/解压/每个 GDAL 命令边界）；GDAL 单命令可能很长；心跳只刷新租约并同步最新进度 | 结合 `lease_until` 更新、日志与资源判断是否仍在运行；不要仅凭 progress 判断卡死 |

- **租约过期后恢复的注意点**：不要直接 `UPDATE ... SET status='pending'` 后立即重新投递，除非确认旧 Worker 已经停止或租约已过期且旧 Worker 不再能写（旧 Worker 的所有回写都校验 `worker_id + retry_count`；若它仍持有相同 attempt 且租约未被他人抢占，它仍可能成功回写）。标准做法是等待 `LEASE_TTL_SECONDS` 过期，靠抢占条件/新消息重新抢占；若需要人工缩短等待，可在确认旧 Worker 已失联后将 `lease_until` 改为过去时间，再让消息重投（RabbitMQ）或等待轮询（PG）。任何手工改 `retry_count` 都会影响最大尝试次数语义，请记录原因。
- **PG 模式的回收范围**：`fail_exhausted_jobs` 只处理当前 Worker 的 `WORKER_QUEUES`（light 池不回收 heavy 的任务）；如果 heavy 池没有运行，重试耗尽的 heavy 任务不会被回收。`claim_next_job` 同样只选本 Worker 的队列。
- **RabbitMQ 模式没有全量过期巡检**：与 PG 不同，`fail_exhausted_jobs` 不被 RabbitMQ 消费者调用；running 过期/耗尽依赖消息重投触发 `claim_job` 的 `EXHAUSTED` 分支。若需要更强的自动恢复能力，可增加 janitor（当前代码没有）或依赖控制面重试/人工处理；生产应监控 `running` 且 `lease_until < now()` 的数量与 RabbitMQ unacked/ready。

### 14.5 资源规划与并发建议

- **并发模型**：每个 Pod 的并发 = `WORKER_CONCURRENCY`（light 2、heavy 1）。每个并发单元同一时间只处理一个任务（RabbitMQ 每消费者 prefetch=1；PG 轮询抢占后同步执行再取下一个）。资源需求近似随“并发 × 单任务峰值内存/CPU/磁盘”线性增长；heavy 池建议优先增加副本（1 并发/副本）而不是提高 `WORKER_CONCURRENCY`，以获得故障隔离和可预测的内存上限。若提高 heavy 并发，必须同步提高 memory limit、CPU limit 与 `/app/work` 大小。
- **内存**：GDAL 进程 + Python + 解压/IO 缓冲；`GDAL_CACHE_MAX_MB` 是每个并发 GDAL 子进程的缓存参数（不是总内存上限）。heavy 4Gi limit 参考了 `GDAL_CACHE_MAX_MB=1024` 与中等栅格；超大栅格/多波段/高压缩比 ZIP 需实测并提高 limit。`build_terrain` 的 ENVI 工作栅格与切片缓冲、`clip` 的栅格裁剪、`package_3dtiles` 的大型 ZIP 解包都会增加内存/磁盘压力；地形切片为纯 Python，CPU/内存按 `MAX_TERRAIN_TILES` 与 DEM 分辨率评估。内存不足会被 OOMKill（容器重启，任务租约到期后恢复；可能导致反复重试）。light 1Gi 仅适合 `probe`；不要把重型 ingest/地形/3D/白模强制放 light。`extrude_3dtiles` 会在内存中一次性持有源表全部导出要素、全部网格与生成的 GLB/b3dm（无分页/流式），大面表/高复杂度多面体可能 OOM；需按要素数、顶点数、高度属性复杂度上调 heavy 内存，或在控制面限制可提交的数据规模。`convert_model_3d` 也会把源模型（含 ZIP 解包后的全部模型/贴图文件与解析后的顶点/索引/材质）一次性放入内存，再生成输出字节；大模型/多瓦片 3D Tiles 包/高精度 OBJ 可能 OOM，需按文件大小与顶点数评估，必要时上调 heavy 内存。`ingest_three_model` 同样全内存解析 GLB/GLTF/OBJ/FBX/STL/PLY（含 FBX zlib 数组、PLY 顶点/面、GLTF buffer 解码后的几何与材质），大模型可能 OOM；`ingest_gravity_field` 会把全部历元网格（`width*height*4` 字节/帧）与解析中间结构保留/编码在内存，大网格、多历元或高阶 GFC 合成（最高 120 阶、默认 181×91）同样需要按规模上调 heavy 内存；`reproject` 矢量全表导出两次、`contour` 的 GPKG 等高线全表导入、`simplify` 的 PostGIS 排序/重建均是表级操作，大表可能同时放大 DB 内存与 heavy 的磁盘/耗时。`build_imagery_tiles` 的内存主要来自 GDAL 子进程与切片缓冲，高 zoom/大 bbox 的瓦片数量对磁盘和 CPU 的压力通常大于内存。`ingest_imagery_tiles`/`ingest_terrain_tiles` 以流式文件复制/上传为主，内存压力相对小（元数据、路径清单与上传回执随瓦片数量增长，文件数受 `MAX_ZIP_FILES` 约束）；`build_geology_model` 在内存中持有钻孔表、插值网格与 GLB/manifest 等产物，内存随钻孔数×层数、`gridSize²` 与地层数增长，大网格/多地层需上调 heavy 内存。
- **CPU**：`GDAL_NUM_THREADS` 与 CPU limit 匹配；heavy limits 2 CPU 时设 2 线程；light limits 1 CPU 时 1 线程。`build_terrain` 的纯 Python PNG 编码/切片主要受单核性能影响（没有额外并行开关）；`S3_UPLOAD_CONCURRENCY`（1–32）控制目录上传并发，默认 4，I/O/网络受限时可调高，但会增加 CPU/连接占用。`extrude_3dtiles` 的混合三角化（耳切 + 条带回退）、GLB/b3dm 编码同样是纯 Python CPU 密集型（不占 `GDAL_NUM_THREADS`），大量分块时耗时与内存随要素数/顶点数增长；heavy 2 CPU/4Gi 仅按中小规模估算。`convert_model_3d` 的 GLB/GLTF/OBJ/b3dm 解析、轴变换、法线计算、序列化为纯 Python 单线程 CPU 密集（不占 `GDAL_NUM_THREADS`），大模型耗时随顶点/三角面数增长。`ingest_three_model` 的 FBX/STL/PLY 解析与 GLB/GLTF/OBJ 统计同样纯 Python 单线程（FBX zlib 解压、PLY 面扇形化、GLTF accessor 解码等），大模型可能长时间占用 CPU；`ingest_gravity_field` 的 NetCDF classic/GFC 球谐合成/CSV/JSON 解析与 f32 编码、`simplify` 的 PostGIS SQL、`reproject` 矢量/影像 GDAL 命令、`contour` 的等高线生成/导入都需要按数据规模评估 heavy 4Gi/2CPU 是否足够。`build_imagery_tiles` 的 `gdal2tiles` 固定 `--processes=1`（单进程），无 `gdal2tiles` 时逐瓦片 `gdalwarp` 串行执行（每瓦片一条 GDAL 命令），高 zoom/大范围显著更慢；`GDAL_NUM_THREADS` 仅对支持多线程的 GDAL 操作有效。`ingest_imagery_tiles`/`ingest_terrain_tiles` 的纯 Python 校验与小文件逐瓦片复制/映射、`build_geology_model` 的钻孔解析/插值/GLB 构建同样占用单核 CPU（不占 `GDAL_NUM_THREADS`），瓦片/钻孔与 `gridSize` 规模越大耗时越长。CPU requests 影响调度与 HPA 利用率；HPA 目标 70% 是基于 requests 的利用率。GDAL 多线程并非所有驱动都受益，I/O 与解压可能先成为瓶颈。
- **磁盘/临时空间**：heavy `/app/work` 20Gi 需覆盖：原始文件 + 解压内容（≤ `MAX_EXTRACT_BYTES` 实际值，默认 1GiB，但原始 ZIP 另计）+ warp/ENVI 中间件 + 地形切片输出或 3D 上传目录 + COG；最坏情况约为原始 + 解压 + 1~2 个中间/成品，`build_terrain` 还会额外生成对齐的工作栅格（`warped_3857.tif`/`dem.bin`）与全部 PNG 瓦片。`MAX_TERRAIN_TILES` 默认 1024 限制瓦片**数量**而非字节数；大范围 DEM、3D 包或 `extrude_3dtiles` 的大量 b3dm 建议先估算峰值，必要时提高 heavy 的 work `sizeLimit`（如 40–60Gi）并确认节点 ephemeral storage。`extrude_3dtiles` 的中间结果在内存中构建后写入 `output/models/`，其磁盘占用为 tileset + b3dm 总字节数（源表导出不进磁盘；无 `input/`/`scratch/` 文件）。`build_imagery_tiles` 会在 `scratch/gdal2tiles/` 生成一份原始输出、再复制到 `output/tiles/`（约 2 倍瓦片体积；`gdalwarp` 回退直接写 `output/tiles/`），高 zoom/大范围可能占满 `/app/work`（Compose 默认 2g），且瓦片数量不受 `MAX_TERRAIN_TILES` 约束；容器需预留足够空间并控制 zoom 范围。`contour` 会下载 DEM（ZIP 解包）+ 生成 `scratch/contours.gpkg`，等高线要素数可达数万（live 约 2.99 万条），GPKG 与导入临时空间需预留；`reproject` 会下载源影像/COG + `scratch/warped.tif` + 输出 COG，矢量则要落盘两份 GeoJSON（导出源 + bbox 回读）；`ingest_three_model` 需要原始模型 + ZIP 解包内容 + `output/three/` 上传目录（原字节，可能是多文件资源包）；`ingest_gravity_field` 需要原始文件 + ZIP 解包 + `output/gravity/`（manifest + 每帧 f32），多历元网格会放大空间；这些任务在 heavy work 20Gi 下需按实际大小评估，必要时降至更小输入或上调 ephemeral。`convert_model_3d` 需要原始模型 + ZIP 解压内容 + 输出文件（以及全内存几何），大小受 `MAX_EXTRACT_BYTES` 与内存限制；复制路径会把包根目录全部普通文件写入 `output/convert/`。`ingest_imagery_tiles` 需要 `input/source.zip` + 解压内容 + `output/tiles/` 暂存目录（ZIP + 解压 + 暂存约 2–3 倍瓦片体积）；`ingest_terrain_tiles` 需要原始 ZIP + 解压内容 + `output/terrain/`（`layer.json` + 瓦片，同样约 2–3 倍）；两者文件数受 `MAX_ZIP_FILES`、解压字节受 `MAX_EXTRACT_BYTES`，但原始 ZIP 与暂存/上传占用另计，大包可能占满 work（Compose 默认 2g）需调大 `WORK_TMPFS_SIZE`/`sizeLimit`。`build_geology_model` 需要原始钻孔文件（ZIP 另含解压内容）+ `output/geology/`（manifest、boreholes.json、GLB、strata、surfaces.bin）；`gridSize`/地层数增大会显著放大 GLB 与 `surfaces.bin`。`emptyDir` 使用节点本地盘，属于 ephemeral storage；请为节点预留足够空间并设置合理的 eviction 阈值。Compose 的 tmpfs 默认 2g 偏小（受主机内存限制），大文件联调时调大 `WORK_TMPFS_SIZE`。`/tmp` 用于 GDAL/系统临时文件，1Gi 为经验值。
- **数据库连接**：每个 Pod 的池最多 `DB_POOL_MAX_SIZE`（默认 5）条连接；总连接数约 `Pod 数 × 5`（加上控制面/其它服务）。DB 操作都是短事务，不覆盖 GDAL 执行；连接不足会表现为等待/超时。若 Postgres `max_connections` 紧张，可降低 `DB_POOL_MAX_SIZE`（不低于 1）或使用 PgBouncer（注意 ogr2ogr 直连 DB 的并发也要计入）。
- **队列/重试**：`MAX_RETRIES=3` 是业务重试上限；RabbitMQ 的 10000 只是投递安全上限。重试会重复下载/计算；对稳定复现的错误应尽快修根因，不要靠调大 `MAX_RETRIES`“绕过”。临时性 S3/DB/网络抖动依赖重试；`LEASE_TTL_SECONDS` 与 `HEARTBEAT_INTERVAL_SECONDS` 保持默认 60/10 通常合适（TTL 越大，崩溃后恢复越慢；越小，心跳抖动越容易导致重复抢占）。
- **停机与长任务**：`GRACEFUL_SHUTDOWN_SECONDS` 应尽量覆盖典型任务时长；若任务经常超过 60s，滚动发布时这些任务会被释放并在新 Pod 上重跑（不消耗重试次数，但会损失计算）。对重任务可提高宽限期（同时提高 `terminationGracePeriodSeconds` 与 Compose `WORKER_STOP_GRACE_PERIOD`），并避开高峰期发布。`TASK_TIMEOUT_SECONDS` 是单命令超时，不会自动保证整任务在宽限内完成。
- **容量估算步骤**：按业务峰值队列深度与单任务时长，计算所需并发 `C = 峰值任务到达率 × 平均任务时长 / 目标排队等待`；heavy 副本数 ≈ `C`（每副本 1 并发），再按单任务峰值内存/CPU 与“地形/3D 大文件、白模网格/大量要素、模型转换大模型、影像瓦片高 zoom”预留节点；同时核对 20Gi（或调大后的）ephemeral、DB 连接、RabbitMQ 队列持久化磁盘/内存，以及 `gis-raw`/`gis-cog`/`gis-terrain`/`gis-models` 与重力桶（默认复用 `gis-cog`）的存储增长（地形瓦片数量受 `MAX_TERRAIN_TILES` 约束；影像 XYZ 瓦片数量由 bbox 与 `maxZoom` 决定、无业务上限（数据工坊 `toolbox_imagery_tiles` 的瓦片总数另受 `MAX_TERRAIN_TILES` 约束，超限自动降 `maxZoom`）；3D 包/纹理/模型/转换产物、`three/{id}` 模型资源、`gravity/{id}` 帧（每帧 width×height×4 字节 × 历元数）与 `cog/{id}.tif`/等高线表体积需按业务估算）。上线后根据 `gis_jobs_in_progress`、队列深度、`gis_job_duration_seconds` P95、失败率、节点磁盘/内存与各桶容量监控回调。

---

## 15. 测试与质量

### 15.1 运行单元测试

```bash
# 仓库根目录；先安装 dev 依赖
pytest
# 仅跑某文件/某用例
pytest tests/test_job_lifecycle.py -q
pytest tests/test_gdal_handlers.py -q
```

- 默认 `pytest` 会运行全部测试文件；依赖外部环境/真实 GDAL 的用例在条件不满足时**自动 skip**（不是 fail）。因此“默认 all passed but skipped”是正常现象，需要真实环境时按下节设置环境变量。
- 单元/纯本地覆盖：配置校验、探针 HTTP、指标、JSON 日志、Key 校验与 S3Storage 契约（注入 fake client，不访问网络）、ZIP 安全、任务生命周期（内存 Repository/FakeStorage 替身）、RabbitMQ 拓扑/消息解析/结算映射（无需 broker 的部分）。
- 真实 GDAL 用例（`test_gdal_handlers.py`、`test_build_terrain.py`、`test_clip_buffer.py`、`test_imagery_tiles.py`/`test_imagery_tiles_integration.py`、`test_reproject.py`、`test_contour.py`、`test_v15_integration.py`、`test_gravity_field.py` 的 GeoTIFF 分支、`test_v16_integration.py` 及 PostGIS 集成中的端到端）会构造真实 GeoTIFF/GeoJSON/Shapefile ZIP/DEM 并运行 `gdalinfo`/`ogrinfo`/`ogr2ogr`/`gdalwarp`/`gdal_translate`/`gdal_contour` 等；样本构造还会用到 `gdal_create`。请确保 `GIS_TEST_GDAL_BIN_DIR`（或 `GDAL_BIN_DIR`）指向包含这些工具的目录，或 `gdalinfo` 已在 `PATH` 中且其余工具同目录。conftest 只通过 `gdalinfo` 判断“是否找到 GDAL”。`test_model3d_handlers.py` 的 3D/包围体/瓦片多数为纯函数与 fake 存储测试（其中 `probe_terrain` 用真实 GDAL 样本）。
- 新算子相关测试文件：新增 v1.5/v1.6 的 `test_reproject.py`（56 项：vector/imagery 参数、命令构造、COG 校验、回退、回写、取消）、`test_simplify.py`（136 项：参数化 tolerance/preserveTopology、PostGIS 抽稀 SQL/属性复制/GIST、回写、错误）、`test_contour.py`（110 项：GPKG 保 CRS/投影 DEM、字段白名单、OGR FID 过滤、空结果、回写）、`test_three_model.py`（132 项：`model_3d` 类目成功入库 + 旧 `three_model` 兼容、错误类别参数不再含 `model_3d`、`modelFormat` 断言、GLB/GLTF/OBJ/FBX/STL/PLY/ZIP 解析、入口选择、统计口径、原字节上传/回写）、`test_gravity_field.py`（137 项：NetCDF classic/NC4、GeoTIFF、GFC/SHC、CSV/JSON/ZIP、帧编码、manifest/回写）、`test_v15_integration.py`（5 项：reproject 矢量/影像、simplify 参数化 2、contour；真实 PostGIS + GDAL）、`test_v16_integration.py`（4 项：three_model 2、gravity 2；真实 PostGIS）；**v1.8 新增** `test_ingest_imagery_tiles.py`（**89 项**，纯标准库/无需 GDAL：直接重任务与忽略 `params`、类别/`raw_key`/`.zip` 校验、Zip Slip/符号链接/空包/文件数与解压字节限额、布局/顶层包裹、`tilemapresource.xml`/`metadata.json` 兼容与冲突、TMS/XYZ 方向与 `tileScheme`/`tmsNormalized`、bbox 单位识别与瓦片反算、上传回执校验、取消/Worker 回写与清理、默认 Registry/JobType 注册校验）、`test_ingest_terrain_tiles.py`（**156 项**，纯标准库/无需 GDAL：Quantized-Mesh gzip/明文与 Terrain-RGB PNG/WebP、根目录/包裹目录、`layer.json` 大小/JSON/bounds/format/encoding/可选字段、前导零/越界/扩展名/混用/多目录拒绝、ZIP 安全限额、取消/Worker 清理）；两者合计 **245 项**（v1.8 时点收集）；**v1.13 更新**：`test_toolbox_imagery_split.py` 扩展至 46 项（多输入 VRT、`tileSrid` 3857/4326、`nodataColor`/`nodataTolerance`、顶层 `tileSrid`、参数校验）、`test_toolbox_core.py` 收集 45 项（17 现行 + 6 废弃 = 23 toolbox、41 算子；新增 legacy/registry 用例；当前环境 44 passed + 1 skip）、`test_toolbox_integration.py` 22 项（E2E 17 主 + 8 变体 key、preflight 等）；既有 `test_extrude_3dtiles.py`/`test_new_ops_integration.py`/`test_ingest_imagery_tiles.py` 的注册表断言已与 41 算子/23 toolbox 对齐通过，全量 `pytest`/`ruff` 汇总数字见 15.5 当前态；**v1.9 新增** `test_geology_model.py`（48 项）与 `test_geology_input.py`（82 项）、`test_geology_crs.py`（268 项）、`test_geology_interp.py`（107 项）、`test_geology_mesh.py`（106 项），共 611 项地质专项测试（另有共享 ZIP 安全回归 7 项）；以下为既有文件说明：`test_build_terrain.py`（Terrain-RGB 纯函数 + 真实 GDAL 端到端）、`test_model3d_handlers.py`（3D Tiles/glTF/包围体/`probe` 地形与 3D 分支/`package_3dtiles`）、`test_extrude_3dtiles.py`（三角化/GLB/b3dm/Batch Table/分块/Handler/回写/取消，默认环境可运行，**不依赖 GDAL 子进程**）、`test_extrude_integration.py`（真实 `GIS_TEST_UNIFIED_PG_DSN` + PostGIS/JobProcessor 的 extrude 往返）、`test_imagery_tiles.py`（影像切片：真实 GDAL `gdalwarp` 回退 PNG/JPG/WEBP、256/512、cubic/nearest、COG 优先/raw 回退、gdalinfo bbox 回退、参数/类别/取消/回写/目录清理；本地无 `gdal2tiles` 时走回退）、`test_imagery_tiles_integration.py`（真实 unified PG + 真实 GDAL + FakeStorage 往返）、`test_convert_model_3d.py`（120 项纯 stdlib：GLB/GLTF/OBJ/ZIP/3D Tiles 复制与提取转换、轴/缩放、安全校验、取消、Worker 回写/失败清理）、`test_convert_model_3d_integration.py`（真实 unified PG 参数化 glb/gltf/obj/3dtiles）、`test_clip_buffer.py`（参数校验、命令构造、真实 GDAL 栅格裁剪与缓冲相关）、`test_new_ops_integration.py`（真实统一库 + GDAL 上的 clip/buffer、terrain `probe`+`build_terrain`、单 GLB `package_3dtiles` 与 **41 算子**注册表）、`test_s3_rustfs_integration.py`（真实 RustFS 可选，含目录上传）。

### 15.2 集成测试环境变量

| 环境变量 | 启用条件/格式 | 对应测试与行为 |
| --- | --- | --- |
| `GIS_TEST_GDAL_BIN_DIR`（或 `GDAL_BIN_DIR`） | 含 `gdalinfo`/`ogrinfo`/`ogr2ogr`/`gdalwarp`/`gdal_translate`/`gdal_create` 的目录 | conftest 按 `GIS_TEST_GDAL_BIN_DIR` → `GDAL_BIN_DIR` → `PATH` 中 `gdalinfo` → 内置候选（`E:\vcpkg\installed\x64-windows-static\tools\gdal`、`/usr/bin`）查找；均找不到时 skip 所有依赖 `gdal_bin_dir` fixture 的测试（包括 RabbitMQ 集成 fixture）。 |
| `GIS_TEST_PG_DSN` | `postgresql://user:password@host:port/dbname`（或 `postgres://`）；**库名必须包含 `test`** | 旧契约 `data_type/cog_key` 真实 PostGIS 集成测试（`test_postgis_integration.py`；**兼容 fixture 现在也建在 `gis_core`**）。fixture 执行 [`tests/fixtures/schema.sql`](tests/fixtures/schema.sql)、`TRUNCATE gis_core.gis_jobs, gis_core.gis_datasets` 并删除 `gis_data.layer_*`；DSN 的密码/用户按 URL 解码；`sslmode` 固定 `prefer`。未设置则 skip；库名不含 `test` 直接 fail（拒绝误操作）。 |
| `GIS_TEST_UNIFIED_PG_DSN` | 同上；**库名必须包含 `test`** | 统一资产目录 `category/artifact_key` 集成测试（`test_unified_schema_integration.py`，含 `center_*` 与 `terrain/{id}`/`models/{id}/tileset.json` 写回）、`test_new_ops_integration.py`（真实 PostGIS 上的 clip/buffer、`probe` terrain + `build_terrain` 往返、`package_3dtiles` 单 GLB 的 center/artifact 回写与 **41 算子**注册表断言 `test_default_registry_contains_all_operators`）、**`test_schema_v3_integration.py`**（V3 `gis_core` 三层 Schema、`started_at`/`finished_at` 生命周期、`idempotency_key`、`claim_next_job`；见下）、**`test_extrude_integration.py`**（真实 PostGIS 源表 + `JobProcessor` 的 `extrude_3dtiles` 往返；用 FakeStorage 验证上传内容；不访问 `public`）、**`test_imagery_tiles_integration.py`**（真实 PostGIS + 真实 GDAL 的 `build_imagery_tiles` 往返，FakeStorage 校验瓦片路径/字节/回写）、**`test_convert_model_3d_integration.py`**（真实 PostGIS 参数化 glb/gltf/obj/3dtiles 四目标格式的 `convert_model_3d` 往返，校验 artifact 白名单、回写、坐标变换）、**`test_v15_integration.py`**（5 项：reproject 矢量/影像、simplify 参数化 2、contour；真实 PostGIS + 真实 GDAL + FakeStorage）及 **`test_v16_integration.py`**（4 项：ingest_three_model glb/ZIP（V7 为 `category=model_3d`、`raw/model_3d/...`、`modelFormat=glb`）、ingest_gravity_field NetCDF-4 时变/classic 静态；真实 PostGIS）。fixture 执行 [`tests/fixtures/schema_unified.sql`](tests/fixtures/schema_unified.sql)（V2/V3 字段、`gis_core` 表，`category` CHECK 为六类并显式 ALTER 旧测试库），并在用例前后清理任务/数据集与 `gis_data.layer_*`。未设置则 skip；库名不含 `test` fail。 |
| `GIS_TEST_RABBITMQ` | `1` / `true` / `yes`（大小写不敏感） | 启用 `test_rabbitmq_integration.py`；未设置则 skip。 |
| `GIS_TEST_RABBITMQ_HOST` | 默认 `127.0.0.1` | 真实 RabbitMQ 连接主机。 |
| `GIS_TEST_RABBITMQ_PORT` | 默认 `5672` | 端口。 |
| `GIS_TEST_RABBITMQ_USER` | 默认 `guest` | 用户名。 |
| `GIS_TEST_RABBITMQ_PASSWORD` | 默认 `guest` | 密码。 |
| `GIS_TEST_RABBITMQ_VHOST` | 默认 `/` | vhost。 |
| `GIS_TEST_S3_ENDPOINT` | 如 `http://127.0.0.1:9000` | 启用 `test_s3_rustfs_integration.py`；需同时设置下两项访问密钥。未设置则 skip。 |
| `GIS_TEST_S3_ACCESS_KEY` / `GIS_TEST_S3_SECRET_KEY` | 真实 RustFS/S3 访问密钥 | 与 `GIS_TEST_S3_ENDPOINT` 同时存在才启用真实 S3 测试；仅使用本地/测试环境凭证。 |
| `GIS_TEST_S3_REGION` / `GIS_TEST_S3_RAW_BUCKET` / `GIS_TEST_S3_COG_BUCKET` / `GIS_TEST_S3_TERRAIN_BUCKET` / `GIS_TEST_S3_MODELS_BUCKET` | 默认 `us-east-1` / `gis-raw` / `gis-cog` / `gis-terrain` / `gis-models` | 可选覆盖。测试使用唯一 Key，结束后删除对象，不会清空桶。 |

示例（PowerShell / bash，把占位符替换为本地测试环境值）：

```powershell
$env:GIS_TEST_GDAL_BIN_DIR = "E:\vcpkg\installed\x64-windows-static\tools\gdal"
$env:GIS_TEST_PG_DSN = "postgresql://postgres:CHANGE_ME@127.0.0.1:5432/gis_processor_test"
$env:GIS_TEST_UNIFIED_PG_DSN = "postgresql://postgres:CHANGE_ME@127.0.0.1:5432/gis_processor_unified_test"
$env:GIS_TEST_RABBITMQ = "1"
$env:GIS_TEST_RABBITMQ_HOST = "127.0.0.1"
$env:GIS_TEST_RABBITMQ_USER = "guest"
$env:GIS_TEST_RABBITMQ_PASSWORD = "guest"
$env:GIS_TEST_S3_ENDPOINT = "http://127.0.0.1:9000"
$env:GIS_TEST_S3_ACCESS_KEY = "CHANGE_ME"
$env:GIS_TEST_S3_SECRET_KEY = "CHANGE_ME"
pytest -q
```

```bash
export GIS_TEST_GDAL_BIN_DIR=/usr/bin
export GIS_TEST_PG_DSN='postgresql://postgres:CHANGE_ME@127.0.0.1:5432/gis_processor_test'
export GIS_TEST_UNIFIED_PG_DSN='postgresql://postgres:CHANGE_ME@127.0.0.1:5432/gis_processor_unified_test'
export GIS_TEST_RABBITMQ=1
export GIS_TEST_S3_ENDPOINT=http://127.0.0.1:9000
export GIS_TEST_S3_ACCESS_KEY=CHANGE_ME
export GIS_TEST_S3_SECRET_KEY=CHANGE_ME
pytest -q
```

集成测试安全与准备：

- **只对测试库运行**：PostGIS 测试会执行 schema 语句、`TRUNCATE`、`DELETE/DROP gis_data.layer_*`，绝不能指向业务库/生产库。fixture 通过“库名必须包含 `test`”做保护，但请另行确认主机/实例；建议使用本地独立 PostgreSQL 实例或专用测试库。
- **V3 测试准备（`gis_core`）**：两种 fixture 都在测试库中创建 `gis_core`（`schema.sql` 建旧契约 `data_type/cog_key` 表 + V2 job 列；`schema_unified.sql` 建统一 `category/artifact_key` 表 + `center_*` + V2 数据集字段与 V2 job 列，`category` CHECK 为 **六类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`/`geology`（V7 五类 + v1.9/V8 新增）；旧 `three_model` 行迁移为 `model_3d`）。`conftest._ensure_schema()` 还会 **`DROP TABLE IF EXISTS public.gis_jobs, public.gis_datasets, public.gis_layers, public.gis_outbox CASCADE`**，确保测试库中旧 `public` 业务表不存在，从而证明 Worker 只访问 `gis_core` 而不依赖 `public`。如果测试库里有其它服务需要的 `public.gis_*` 表，请改用专用测试库（不要在生产/共享库运行）。`test_schema_v3_integration.py` 也会断言 `public.gis_jobs/gis_datasets` 不存在且 `gis_core` 表存在。
- **旧契约与统一目录必须是两个不同的测试数据库**：`schema.sql` 与 `schema_unified.sql` 都使用 `CREATE TABLE IF NOT EXISTS`（现在都建在 `gis_core`）；若同一库先跑了其中一种，另一种不会改表布局，导致另一组测试失败。建议命名如 `gis_processor_test` 与 `gis_processor_unified_test`。数据库需已安装 PostGIS 扩展（fixture 会 `CREATE EXTENSION IF NOT EXISTS postgis`，但需要相应权限/扩展可用）；不需要手工预建表（测试会建）；如果库里残留了旧结构/数据，先清理或换新库。`TRUNCATE` 的是 `gis_core.gis_jobs, gis_core.gis_datasets`（`RESTART IDENTITY CASCADE`），不会清空 `public` 认证/API Key 表。
- **RabbitMQ 测试会清空队列**：fixture 在测试前后调用 `queue_purge` 清空 `gis.jobs.light`、`gis.jobs.heavy`、`gis.jobs.dlq`，并声明 Quorum 拓扑；不要指向共享/生产 RabbitMQ。用户需要 configure/write/read 权限（声明 Quorum 队列、消费、purge）。这些测试使用内存 Repository 与 FakeStorage，不需要 PostGIS；但 fixture 依赖 `gdal_bin_dir`，所以运行环境仍需能找到 GDAL，否则整组 skip。
- **真实 RustFS/S3**：`test_s3_key_validation.py` 通过注入 fake boto3 client 验证 `S3Storage` 的 Key 校验、`ensure_buckets`、`download_raw`/`upload_cog`/`upload_directory` 契约（不访问网络）；设置 `GIS_TEST_S3_ENDPOINT` + `GIS_TEST_S3_ACCESS_KEY` + `GIS_TEST_S3_SECRET_KEY` 后，`test_s3_rustfs_integration.py` 会对真实 S3/RustFS 执行 `ensure_buckets`、`download_raw`、`upload_cog` 与 `upload_directory` 往返（`terrain/{test_id}` 前缀：多文件、相对路径、`Content-Type`、gzip `.terrain` 的 `Content-Encoding: gzip`、并发/进度回调；使用唯一 Key 并清理对象；fixture 依赖 GDAL 可发现）。**注意**：fixture 的 `ensure_buckets()` 会确保受管桶存在（默认 4 个；若测试设置 `S3_GRAVITY_BUCKET` 覆盖则 5 个，可能在目标 S3 上创建它们），只应指向本地/测试 RustFS，不要指向共享/生产 S3；测试不会清空桶或删除既有业务对象。真实对象存储的端到端验证还可通过：
  1. 启动 Compose 的 RustFS（`127.0.0.1:9000`）并用真实配置运行本服务，联调 `probe`/`build_cog`（这会真正写桶/对象）；
  2. 用 `S3Storage` 对本地 9000 端口做手工冒烟（会创建缺失的桶，必要时写入/读取对象；仅对本地 RustFS）：

```python
from gis_processor.config import Settings
from gis_processor.storage.s3_client import S3Storage

settings = Settings()  # 读取当前目录 .env；确认 S3_ENDPOINT_URL=http://127.0.0.1:9000 等
storage = S3Storage(settings)
try:
    storage.ensure_buckets()
    # 只做只读检查可调用 storage.bucket_health()
    # 真实下载：storage.download_raw("raw/<对象Key>", "work/smoke/source.tif")
    # 真实上传：storage.upload_cog("cog/<dataset_id>.tif", "<本地COG路径>", dataset_id=<id>)
    # 注意 upload 会写 gis-cog；Key 必须与 dataset_id 匹配
finally:
    storage.close()
```

- 测试数量随代码演进变化；`pytest --collect-only -q` 可查看当前收集结果。本次交付验收记录见 [15.5](#155-本次交付验收记录)。

### 15.3 测试覆盖清单

> 表中项数为各文件最近一次记录（多数为 v1.9 时点，v1.13 有变动的文件已单独标注）；全量最新计数以 `pytest --collect-only -q` 与 [15.5](#155-本次交付验收记录) 当前态为准。

| 测试文件 | 覆盖重点 |
| --- | --- |
| `test_toolbox_core.py` | **v1.9 工具箱基座（v1.13 收集 45 项：当前环境 44 passed + 1 skip；v1.9 时点为 44 项）**：dataDir 映射/路径穿越与符号链接拦截、输入物化、task-meta/result_json 字段、注册映射、Node 运行器与取消/超时、上传排除 task-meta、失败/重试语义；v1.13 增 17 现行 + 6 废弃 `toolbox_*`（合计 23）与 41 算子注册表断言、废弃 Handler 仍注册可重试。 |
| `test_toolbox_white_model.py` / `test_toolbox_model_to_3dtiles.py` | v1.9 白模（56 项：高度/底高字段、LOD 代理、属性、颜色、Shapefile 缺 `.prj`、高度回退、`facade`/`draco` 拒绝）与模型转 3D Tiles（43 项：OBJ/GLB/glTF/STL/PLY/FBX、定位/旋转/缩放、轴转换、simplify、draco/webp 拒绝、FBX 限制）。 |
| `test_toolbox_pointcloud.py` / `test_toolbox_osgb.py` | v1.9 点云（68 项：LAS/LAZ/PLY、ENU、切分、着色、Draco 拒绝）与 OSGB（70 项：metadata/SRS 校验、ZIP/目录、包装器参数、降级 warning、失败清理；真实 OSGB 转换需样例）。 |
| `test_toolbox_3dtiles_post.py` / `test_toolbox_tiles_package.py` | v1.9 3D Tiles 后处理（55 项：transform offset/absolute/重锚定/矩阵、process merge/compress/upgrade、Node 回退/失败）与瓦片打包（20 项：XYZ/TMS 归一、MBTiles/目录/ZIP、格式转换、覆盖告警）。 |
| `test_toolbox_imagery.py` / `test_toolbox_terrain.py` | v1.9 影像（58 项：tile/mosaic/clip/nodata_clean、outputPackage、resampling、clip GeoJSON 校验、打包与回写）与地形（20 项：Quantized-Mesh/Terrain-RGB、layer.json、法线/水域掩膜、zoom 限额、mbtiles/zip）。 |
| `test_toolbox_vector_tiles.py` / `test_toolbox_format_reproject.py` | v1.9 矢量 MVT（66 项：多输入合并/图层、XYZ/MBTiles/ZIP、simplify、bbox）与格式互转/重投影（74 项：矢量 shp/geojson/gpkg/kml/dxf、栅格 geotiff/cog/img、sourceSrid/encoding、Shapefile sidecar ZIP）。 |
| `test_toolbox_pg_integration.py` | v1.9 工具箱真实 PostgreSQL（独立测试库 `gis_console_test`，5 项）：工具箱任务注册/抢占/完成回写 `result_json`/派生数据集 ready/failed、无 dataset 任务。 |
| `test_toolbox_imagery_split.py` | **v1.13 影像工具增强（46 项）**：`toolbox_imagery_tiles` 多输入 `gdalbuildvrt` 合并、`tileSrid` 3857/4326（含 geodetic 网格范围与 MBTiles metadata）、`nodataColor`/`nodataTolerance`（`nearblack -setalpha`、JPG warning）、顶层 `result_json.tileSrid` 回写、参数校验与废弃/现行注册表断言。 |
| `test_toolbox_integration.py` | E2E 辅助（v1.13 22 项，无外部依赖）：任务目录/注册映射、输入生成（GeoJSON/OBJ 1-based 面/GLB+b3dm/LAS/ZIP+MBTiles、`beijing_rgb_border.tif` 黑边栅格）、bbox/产物收集/env 解析、17 现行主算子 + 8 变体 key（含 `imagery_tiles_multi_4326`）、dataset 模式任务定义（`dataset_reproject`/`dataset_transform`）与 `{INPUTS_REL}` 参数解析、preflight 17/6 计数口径。 |
| `test_gdal_handlers.py` | 真实 GDAL：probe 栅格/4326 矢量/重投影矢量/ZIP Shapefile；build_cog 4326 与投影源、上传失败重试与清理、拒绝 vector；GdalRunner 超时/取消/拒绝虚拟路径/找不到工具；`PG:` conninfo 不含密码、`ogr2ogr` 参数契约；源文件定位优先级 |
| `test_job_lifecycle.py` | 成功幂等/终态跳过/缺失任务；重试耗尽、错误截断与 dataset failed；BUSY 延后抢占；心跳续租；外部取消、租约丢失；停机宽限释放与 retry_count 回退、宽限内正常完成、抢占后停机释放；未知 job_type 重试至失败；进度钳制/单调；任务目录清理；trace 头 > body > DB 优先级与上下文清理；PG poller；RabbitMQ `_settle` 映射、RETRY 指数退避及 ACK 重置、消息解析、消息头大小写/bytes；拓扑参数 |
| `test_postgis_integration.py` | 真实 PostGIS（旧契约 fixture，表在 `gis_core`）：原子抢占/租约/BUSY/回收/终态、MISSING/EXHAUSTED、并发 `SKIP LOCKED`、失败重试耗尽与截断、续租/进度/取消/所有权、停机释放回退、成功原子回写与缺失数据集回滚、`fail_exhausted_jobs` 范围、`gis_data.layer_*` 元数据与表白名单、GeoJSON 3857 与 ZIP Shapefile 入库端到端；**旧契约布局缺 `center_*` 列时跳过写回但其它字段成功**。 |
| `test_unified_schema_integration.py` | 统一目录（表在 `gis_core`）：布局自动探测与 `category` 映射（imagery/terrain/vector/model_3d）、`artifact_key`/`category` 不改写、`center_*` 读写、`terrain/{id}` 与 `models/{id}/tileset.json` 写回、build_cog 写入 artifact_key、`_apply` 缺失 center 列行为、真实 GDAL probe/build_cog/ingest_vector、PG poller 在统一库上执行任务。 |
| `test_schema_v3_integration.py` | **V3/V2（需 `GIS_TEST_UNIFIED_PG_DSN`，2 项）**：断言测试库中 `public.gis_jobs`/`public.gis_datasets` 不存在而 `gis_core` 表存在（fixture 已清 public 残留）；`started_at` 首次抢占写入、重试保留首次值；`finished_at` 在 claim/非终态重试为 NULL、成功与终态失败写 `now()`；`idempotency_key` 读取；`claim_next_job` 写 `started_at`；生命周期终态（`fail_job` exhausted）等。 |
| `test_new_ops_integration.py` | 真实统一库 + PostGIS（需 `GIS_TEST_UNIFIED_PG_DSN`，6 项）：已入库点表原地 `ST_Buffer`（`ALTER COLUMN geom TYPE geometry`）、目标表缺失时从 raw 导入再 buffer、raw 矢量裁剪后写 PostGIS、再次裁剪为 geojson 掩膜；真实 GDAL 的 `probe` terrain + `build_terrain` 往返（`center_*`/`terrain/{id}` 回写）；`package_3dtiles` 单 GLB 的 `center_*`/`models/{id}/tileset.json` 回写；**41 算子**注册表断言 `test_default_registry_contains_all_operators`（覆盖 `probe` + 40 heavy：18 既有 + 17 现行 `toolbox_*` + 6 废弃兼容；对象存储用内存 FakeStorage；历史测试名从 `eight` 演进到当前 `all_operators`）。 |
| `test_extrude_3dtiles.py` | **白模（17 项，默认环境运行）**：混合三角化（耳切/条带回退）复杂凹/带孔/双孔/120 边/星形面积校验；b3dm/GLB/Batch Table/法线/绕序/root transform/root region/单块 content；70 要素分块 `(32,32,6)` 与子块 region；空/退化拒绝；默认注册表 `len(job_types())==41`（v1.13）与 heavy 队列契约；Handler 成功回写/FakeStorage 上传；负值/null/文本/数值字符串高度与 base 回退；base 列缺失 warning；非法参数/字段/源或目标类别/空表/取消；JobProcessor 端到端回写。 |
| `test_extrude_integration.py` | **白模真实 PostGIS（1 项，需 `GIS_TEST_UNIFIED_PG_DSN`）**：建 `gis_data.layer_{source}`（带孔 Polygon、MultiPolygon、Polygon、Point、LineString），经真实 `PostgresRepository`/`JobProcessor` 执行 `extrude_3dtiles`；校验目标派生数据集回写（`status/artifact_key/bbox/center_*/meta_json`）、源矢量只读、B3DM/GLB/Batch Table 与实际高程/颜色/分块、无 `public` 访问（FakeStorage 记录上传）。 |
| `test_imagery_tiles.py` | **v1.4 影像切片（11 项，默认环境运行，真实 GDAL）**：本地缺少 `gdal2tiles` → `gdalwarp` 回退真跑；PNG/JPG/WEBP、256/512、cubic/nearest、COG 优先与 raw 回退 warning、`gdalinfo wgs84Extent` bbox 回退、参数/类别/源 Key/取消校验、Worker 回写/任务目录清理、注册表与 helper。 |
| `test_imagery_tiles_integration.py` | **v1.4 影像切片真实 PostGIS（1 项，需 `GIS_TEST_UNIFIED_PG_DSN`）**：真实 unified PG + 真实 GDAL（本地回退 `gdalwarp`）+ FakeStorage；建源/目标 `imagery` 数据集并跑 `JobProcessor`；校验 job 状态/时间、`tiles/{targetId}` artifact、瓦片路径/字节/PNG 尺寸、源只读、无 `public` 访问。 |
| `test_ingest_imagery_tiles.py` | **v1.8 预切片栅格入库（89 项，纯标准库/无需 GDAL）**：Handler `job_type`/注册表、直接重任务/类别/`raw_key`/仅 `.zip`/`params_json` 完全忽略；Zip Slip/符号链接/重复成员/空包/`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`；根目录、包裹目录、`tiles/` 布局与多根拒绝；`tilemapresource.xml`/`metadata.json` 解析、优先级/冲突 warning、DOCTYPE 拒绝与大小限制；TMS/XYZ 推断、Y 翻转与 `tileScheme`/`artifactTileScheme`/`tmsNormalized`；bbox 单位（度/墨卡托米）与瓦片反算；格式/扩展名/前导零/坐标范围/空文件/混用拒绝；上传回执校验、取消、Worker 回写同数据集与目录清理；默认 Registry 与 JobType 计数断言（v1.9 时点为 29，v1.13 为 41 算子 = 18 既有 + 17 现行 + 6 废弃兼容）。 |
| `test_ingest_terrain_tiles.py` | **v1.8 预切片地形入库（156 项，纯标准库/无需 GDAL）**：Quantized-Mesh `.terrain`（gzip/明文、根目录/包裹目录/额外文件）、Terrain-RGB `.png`/`.webp`；`layer.json` 缺失/多个/非法 JSON/空/超 1 MiB、bounds 形状/非有限/越界/反序、format/encoding 别名与矛盾、可选 `minzoom`/`maxzoom`/`tiles`/`scheme` warning 不覆盖实际值；坐标越界/前导零/扩展名（`.jpg/.jpeg/.gif` 拒绝）/混用/多目录/空瓦片拒绝；ZIP Slip/符号链接/文件数与字节限额/重复成员/隐藏文件；上传回执校验、取消、Worker 回写与失败清理。 |
| `test_convert_model_3d.py` | **v1.4 模型转换（120 项，纯 stdlib/无需 GDAL）**：GLB/GLTF/OBJ/ZIP/3D Tiles copy 与提取转换、Y/Z 轴/缩放、GLB/GLTF/OBJ/3DTiles 写回、Draco/meshopt/非三角/外部 URI/路径穿越/ZIP 安全、缺失法线、多图元/材质、错误/取消、Worker 回写/失败清理、注册表。 |
| `test_convert_model_3d_integration.py` | **v1.4 模型转换真实 PostGIS（4 项，需 `GIS_TEST_UNIFIED_PG_DSN`）**：参数化 `targetFormat=glb/gltf/obj/3dtiles`，真实 `PostgresRepository`/`JobProcessor`；校验 artifact 白名单、派生目标回写（source/bbox/center/坐标变换）、源只读、job 时间与无 `public` 访问（FakeStorage）。 |
| `test_reproject.py` | **v1.5 reproject（56 项，默认环境；真实 GDAL）**：vector/imagery 参数与类别校验、`targetSrid` 默认/边界/严格类型、`ogr2ogr`/`gdalwarp`/`gdal_translate` 命令构造、源表不存在、COG 优先/raw 回退与 warning、COG layout/SRID 校验、bbox 回退链、目标表/目标 SRID 回写、取消/错误/上传失败。 |
| `test_simplify.py` | **v1.5 simplify（136 项，默认环境；Repository fake/真实 SQL 构造）**：tolerance 严格类型/有限/>0、preserveTopology 严格 bool、ID 校验、源/目标类别、源表存在、两种 PostGIS 方法选择、属性列复制/几何列转换/GIST/DROP 重建、non-4326 warning、元数据/回写、取消/错误。 |
| `test_contour.py` | **v1.5 contour（110 项，默认环境；真实 `gdal_contour`/GPKG 构造）**：interval/elevationField 白名单与保留名、GPKG 保 CRS（投影 DEM 回归）、字段 `-select`/OGR FID(`fid`) 过滤/`LAUNDER=NO`、空等高线不导入、源仅 terrain/raw_key、目标表/要素数/字段校验、bbox/回写/取消。 |
| `test_three_model.py` | **v1.6/v1.7 ingest_three_model（132 项，纯 stdlib，无需 GDAL）**：V7 `model_3d` 类目成功 + `modelFormat` 记录、旧 `three_model` 兼容、其它类别拒绝；GLB/GLTF/OBJ/FBX(ASCII/二进制 7000–10000、zlib、64 位)/STL(ASCII/二进制)/PLY(ASCII/LE/BE) 解析与统计、ZIP 入口选择/资源保留、局部 bbox/材质/动画、原字节上传、回写同数据集且不改 dataset bbox/center、错误/取消。 |
| `test_gravity_field.py` | **v1.6 ingest_gravity_field（137 项）**：NetCDF classic CDF-1/2/5（任意轴序/scale/fill/time/多历元）、NetCDF-4（可选 `netCDF4`）、GeoTIFF（单/多波段、重投影、NoData）、GFC/SHC（静态球谐、归一化、忽略时变行）、CSV/JSON 规则网格/ZIP 合并、f32 编码/顺序/manifest/meta、错误/取消/上传校验。 |
| `test_geology_model.py` 及 `test_geology_input.py`/`test_geology_crs.py`/`test_geology_interp.py`/`test_geology_mesh.py` | **v1.9 build_geology_model（611 项，纯标准库/无需 GDAL）**：`test_geology_model.py` 48（直接重任务、参数、回写、取消）；`test_geology_input.py` 82（双表 ZIP/CSV/XLSX 解析、编码/分隔符、错误输入）；`test_geology_crs.py` 268（显式 SRID → WGS84/ENU/glTF，UTM/高斯-克吕格等）；`test_geology_interp.py` 107（kriging/rbf/idw、网格与层序约束）；`test_geology_mesh.py` 106（逐层封闭实体 GLB、法线/绕序/接缝、`surfaces.bin`）。另有共享 ZIP 安全回归 7 项。 |
| `test_v15_integration.py` | **v1.5 真实 PostGIS 集成（5 项，需 `GIS_TEST_UNIFIED_PG_DSN` + 真实 GDAL）**：reproject vector 真实 3857 重投影（目标表 SRID/要素/bbox、源表只读）、reproject imagery 真实 gdalwarp→COG 上传（宽度/高度/COG/Content-Type）、simplify 参数化 `preserveTopology`（顶点数下降/GIST/非 4326 warning）、contour 真实 DEM→GPKG→PostGIS（字段/要素数/WGS84 bbox）。 |
| `test_v16_integration.py` | **v1.6/v1.7 真实 PostGIS 集成（4 项，需 `GIS_TEST_UNIFIED_PG_DSN`）**：`ingest_three_model` GLB（V7 改为 `category=model_3d`、`raw/model_3d/...`，断言 `modelFormat=glb`、dataset category 仍 `model_3d`）直接回写、ZIP 多资源原路径保留；`ingest_gravity_field` `.nc4` 两历元时变（manifest/frames、f32 解码北→南顺序）、classic NetCDF 静态（`srid=4326`/bbox/meta）。 |
| `test_build_terrain.py` | Terrain-RGB 编码/解码与范围、XYZ 范围/缩放规划/上限降级、PNG 编解码、ENVI 读取、`layer.json` 字段、`build_terrain` 参数/类别/无 CRS/多波段/瓦片上限/上传失败清理、真实 GDAL 端到端（含投影 DEM 与 ZIP DEM）。 |
| `test_model3d_handlers.py` | 包围体 region/sphere/box+transform/近似 warning、ECEF↔WGS84、tileset 结构/外链/路径穿越拒绝、单 `.glb/.gltf` 校验、单 GLB 封装（含默认原点与参数定位）、ZIP 打包与根目录选择、错误/缺 tileset/多根、ZIP Slip、回退 params、`probe` 的 3D 模型与地形分支。 |
| `test_clip_buffer.py` | `clip` 参数（bbox/geojson/大小/深度/坐标/外部引用/几何类型）、命令构造安全参数、栅格 bbox/geojson 裁剪与 COG、COG 源优先与 raw 回退、强制 source、terrain→COG、投影源重投影、矢量来自 raw/PostGIS/自身表、`sourceDatasetId` 校验、buffer 参数别名/单位/上限、已有表/缺表导入、真实 GDAL+PostGIS buffer、非 vector 拒绝、取消检查。 |
| `test_rabbitmq_integration.py` | 真实 RabbitMQ（需 `GIS_TEST_RABBITMQ=1`）：Quorum+DLQ 拓扑声明、消费/幂等 ACK/重复消息/`X-Trace-Id` 头优先、重试耗尽进 DLQ 与消息体一致、非法消息进 DLQ 无 DB 副作用、BUSY 重入队后租约过期成功 |
| `test_archive_security.py` | ZIP 正常嵌套目录、Zip Slip/绝对路径/盘符/反斜杠/空段等、符号链接、重复成员、文件数超限、声明大小炸弹、伪造头部尺寸的 ZIP 拒绝、空包/坏包、非法限额 |
| `test_s3_key_validation.py` | 合法/危险 Key（穿越、URL、`/vsi*`、控制字符、超长等）、COG/地形/模型 Key 构造与校验、`download_raw`/`download_cog`/`upload_cog`/`upload_directory` 契约与 fake client（MIME、gzip、符号链接/路径、并发/取消）、桶创建/权限错误、close 幂等 |
| `test_s3_rustfs_integration.py` | 真实 RustFS/S3（需 `GIS_TEST_S3_*`）：`ensure_buckets`、`download_raw` 内容往返、`upload_cog` 字节/ContentType 往返与错误 Key 拒绝、`upload_directory`（`terrain/{id}` 前缀）多文件/相对路径/进度回调/MIME/gzip `Content-Encoding` 往返、测试对象清理 |
| `test_config_observability.py` | 默认值与解析（WORKER_QUEUES、LOG_LEVEL、S3 endpoint 规范化等）、必需密钥、RabbitMQ 密码条件、交叉校验；指标录制/渲染；探针仅暴露 3 个端点及状态码/方法；JSON 日志必选字段与任务上下文 |

### 15.4 Lint 与格式

```bash
ruff check .
ruff format --check .
# 也可只检查 Python 源码与测试：ruff check src tests
```

- 配置在 [`pyproject.toml`](pyproject.toml)：`line-length=100`、目标 Python 3.12、启用 `E,F,I,UP,B,SIM,RUF`（忽略 `RUF001-003`）。CI 应固定 ruff 版本（`ruff>=0.8,<1`）以避免不同版本规则集差异；本地如发现与 CI 不一致，先对齐版本。`ruff` 不检查 Markdown/README。
- 建议在提交前同时运行 `pytest` 与上述两项；不要在修复 lint 时顺手改动无关运行时逻辑。

### 15.5 本次交付验收记录

#### 当前态（v1.13，2026-12-27）：41 个算子；数据工坊 17 个现行单职责工具 + 6 个废弃兼容

- **默认 Registry 41 个算子**：18 个既有 + **17 个现行单职责 `toolbox_*`**（6 组：栅格与影像处理 1 / 地形数据处理 3 / 矢量数据处理 2 / 三维数据与模型切片 5 / 瓦片与模型后处理 3 / 通用工具 3；见 5.22.2）+ **6 个废弃兼容**（`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`，仅历史任务重试）；`probe` 走 `light`，其余 **40 个**走 `heavy`。`TOOLBOX_ACTIVE_JOB_TYPES`=17、`TOOLBOX_LEGACY_JOB_TYPES`=6、`TOOLBOX_JOB_TYPES`=23；`models.JobType` 41 种；主契约 v1.13；控制面基线 `gis-console-server` commit `8498007`（`e3feee8`：数据工坊 6 组 17 个现行工具，mosaic/clip/nodata 下线、`imagery_tiles` 增强），Flyway 至 V11。
- **v1.13 行为变更（已实现）**：`toolbox_imagery_tiles` 支持多输入（`gdalbuildvrt` 合并后统一切片）、`tileSrid` 3857/4326、`nodataColor`/`nodataTolerance`（`nearblack` 去边）、顶层 `result_json.tileSrid` 回写（同步 task-meta；`srid`=`tileSrid`）；`toolbox_imagery_mosaic`/`imagery_clip`/`imagery_nodata` 降级为废弃兼容（仅历史重试，旧行为/参数不变）。详见 5.22 与契约 §8。
- **v1.13 测试与门禁**：全量 `pytest -q` **2700 passed, 58 skipped**（基线 v1.12 为 2670 passed/58 skipped，+30 项；skip 为未配置真实 PostGIS/RustFS/RabbitMQ 或平台无法建符号链接的既有用例）；`ruff check .` 与 `ruff format --check .` 通过（147 files already formatted）。定向验证：`test_toolbox_imagery_split.py` 46 项、`test_toolbox_core.py` 收集 45 项（当前环境 44 passed + 1 skip）、`test_toolbox_integration.py` 22 项；未改动但回归通过的 `test_toolbox_imagery.py` 58 项，`test_ingest_imagery_tiles.py`/`test_extrude_3dtiles.py`/`test_new_ops_integration.py` 的 41 算子断言通过。详见 [`docs/archive/2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)。
- **v1.13 live 验证**：新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）经 19090 预检（41 jobTypes = 18 既有 + 17 现行 + 6 废弃兼容；Node v24.22.0、依赖与挂载正常）后 cutover；E2E 主集+8 变体+失败检查 run `v113_main` **24/24 通过 + 失败检查通过**（OSGB 无真实样例 skip；jobs 288–311 成功，失败检查 job 312/派生 dataset 233 最终 failed 并写 `toolboxError`；清理 `{jobs:25,datasets:19,s3_objects:35,local_dirs:26,errors:[]}`）；新变体 `imagery_tiles_multi_4326`（job 307、dataset 230）产出 `0/1/0.png`、`1/3/0.png`，`tileSrid=4326`、`merged=true`、`inputCount=2`、`nodataColor=#000000`、`nodataApplied=true`，注册 `gis-cog` 的 `tiles/230`、派生数据集 srid=4326。dataset 模式 run `v113_dataset` **2/2 通过**（jobs 313–314，源数据集 40/138 unchanged；清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`）。旧镜像 `gis-processor:0.1.0-v20`（ID `37944cf0de44`）保留为默认回滚目标；本次未实跑 rollback。两次 E2E 运行时引擎均为 `gdalwarp`（`gdal2tiles` 4326 路径仅由单元测试/过滤逻辑覆盖，未在真实 `gdal2tiles` 上实跑）。证据见 [`docs/archive/2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md) 与 `work/e2e_toolbox_report_v113_main.json`、`..._v113_dataset.json`（不入库）。
- **本 README 的当前态校准范围**：更新了算子清单/数量、JobType、队列路由、数据工坊 5.22、部署脚本（cutover v21 / 默认回退 v20）、E2E、测试清单与本节；v1.12/v1.9 等更早的验证记录为当时时点证据，其算子数量/编号/镜像 ID 不代表当前状态，历史数字不改写。v1.13 验收归档：[`2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)。

#### 历史记录：v1.12（2026-12-27；当时 41 个算子 = 18 既有 + 20 现行 + 3 废弃兼容）：数据工坊 5 组 20 个单职责工具

- **默认 Registry 41 个算子（v1.12 时点）**：18 个既有 + **20 个现行单职责 `toolbox_*`**（5 组：栅格与影像 4 / 地形 3 / 矢量与通用加工 4 / 三维数据与模型切片 5 / 瓦片与模型后处理 4）+ **3 个废弃兼容**（`toolbox_imagery_process`、`toolbox_3dtiles_process`、`toolbox_format_reproject`，仅历史任务重试）；`probe` 走 `light`，其余 **40 个**走 `heavy`。`models.JobType` 41 种；当时主契约 v1.12；控制面基线 `gis-console-server` commit `3a0a1c4`（5 组 20 类单职责工具），Flyway 至 V11。v1.13 起工具目录收敛为 17 现行 + 6 废弃，以上为历史口径。
- **v1.12 测试与门禁（历史）**：新增/更新 `test_toolbox_imagery_split.py`（24 项）、`test_toolbox_vector_raster_new.py`（31 项）、`test_toolbox_model_convert.py`（15 项）、`test_toolbox_3dtiles_split.py`（17 项）并更新 `test_toolbox_core.py`、`test_toolbox_integration.py`、注册表计数/集合断言；全量 `pytest -q` **2670 passed, 58 skipped**（无外部 PG/RustFS/RabbitMQ 变量、平台无法建符号链接的用例 skip）；`ruff check .` 与 `ruff format --check .` 通过（146 files）。
- **v1.12 live 验证（历史）**：镜像 `gis-processor:0.1.0-v20`（ID `37944cf0de44`）经 19090 预检（41 jobTypes = 20 active + 3 legacy + 18 既有、Node v24.22.0、依赖与挂载正常）后 cutover；E2E 主集+8 变体+失败检查 run `20261227_124611` **27/27 通过 + 失败检查通过**（`osgb` 无真实样例 skip；清理 `{jobs:28,datasets:21,s3_objects:36,local_dirs:29,errors:[]}`），dataset 模式 run `20261227_124643` **2/2 通过**（源数据集 40/138 unchanged；清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`）。已实跑 rollback 到 `gis-processor:0.1.0-v19`（29 jobTypes、`/readyz` 200）再 cutover 回 v20（41 jobTypes）。证据见 [5.22.7](#5227-v112-本机联调验证记录) 与 `work/e2e_toolbox_report_*.json`（不入库）。其中 `imagery_mosaic`/`imagery_clip`/`imagery_nodata` 任务与 `imagery_mosaic_geotiff` 变体在 v1.13 已下线。
- **v1.12 时点 README 校准范围**：当时更新了算子清单/数量、JobType、队列路由、数据工坊 5.22、部署脚本、E2E、测试清单与本节；v1.8/v1.9 等更早的验证记录（5.22.8 及以下）为当时时点证据，其算子数量/编号/镜像 ID 不代表当前状态，历史数字不改写。

#### 历史记录：v1.7（2026-12-22 晚，V7 时点；当时 15 个算子）：V7 统一类目（`three_model` → `model_3d`）与 `modelFormat`；含 v1.5/v1.6 增量

以下为 V7 时点（2026-12-22 晚）在控制面 V7 + Worker 最终镜像上的实测结果（历史；若代码/测试或环境再变，请重新运行对应命令）：

| 验证项 | 结果/说明 |
| --- | --- |
| 默认 `pytest -q`（未开启真实 PostgreSQL/RabbitMQ/RustFS 测试变量） | **1133 passed, 51 skipped**。 |
| 开启真实 PG + unified + RabbitMQ + RustFS 全量 `pytest -q` | **1182 passed, 2 skipped**（仅 Windows 符号链接权限 2 项 skip）。 |
| 分文件 | `test_reproject.py` **56**、`test_simplify.py` **136**、`test_contour.py` **110**、`test_three_model.py` **132**、`test_gravity_field.py` **137**（unit 合计 **571**）；`test_v15_integration.py` **5**、`test_v16_integration.py` **4**（integration 合计 **9**）；既有 `test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_imagery_tiles.py` 11、`test_imagery_tiles_integration.py` 1、`test_convert_model_3d.py` 120、`test_convert_model_3d_integration.py` 4、`test_new_ops_integration.py` 6、`test_schema_v3_integration.py` 2。Registry 测试为 `test_default_registry_contains_all_fifteen_operators`。 |
| `ruff check .` / `ruff format --check .` | **All checks passed**；**78 files already formatted**。 |
| V7 测试新增/调整 | `test_three_model.py` 仍 **132** 项：移除“拒绝 `model_3d`”参数例，新增 `test_v7_model_3d_category_accepted_and_model_format_recorded`（成功入库 `category=model_3d` 并断言 `modelFormat`）；`test_v16_integration.py` 的 three_model 两项改为 `category=model_3d` + `raw/model_3d/...` 并断言 `modelFormat=glb`/dataset category=`model_3d`；`tests/fixtures/schema_unified.sql` 的 `category` CHECK 改为 V7 五类；`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model` 的 `modelFormat` 断言已补。 |
| V7 环境、Worker 与控制面 | 最终 worker 镜像 **19:26 重建/重启**；Worker **`gis-processor-1-3fd9f179`**，`/readyz=200`；启动日志 `jobTypes` 15 个（顺序：`probe, ingest_vector, build_cog, build_imagery_tiles, build_terrain, package_3dtiles, extrude_3dtiles, convert_model_3d, ingest_three_model, ingest_gravity_field, reproject, simplify, contour, clip, buffer`）；容器 `netCDF4 1.7.6` / `numpy 2.5.5`。控制面 V7 jar 19:14 启动，并以 `deploy/.env` 的 S3 环境重启（PID 34188）；`/api/v1/ping` 200（console/gdal/mapnik online），Worker 健康。 |
| **V7 live：`reproject` vector（job 153）** | 源既有 dataset **40** → 目标 **122**；`succeeded`/`progress=100`；`srid=3857`、`table_name=gis_data.layer_122`、bbox `[-135.313414,-33.993584,129.956027,72.906506]`；meta `generator=reproject,targetSrid=3857,featureCount=13`；目标表 `ST_SRID=3857`、13 要素；源表 13 要素未变。 |
| **V7 live：`reproject` imagery（job 154）** | 源既有 dataset **63** → 目标 **123**；`succeeded`/`progress=100`；`srid=3857`、`artifactKey=cog/123.tif`、bbox `[-117.641733,33.6652657,-117.3084371,33.9438337]`；meta `generator=reproject,sourceFrom=cog,width=513,height=516,bandCount=1`；`gis-cog/cog/123.tif` 为 COG、**202806 bytes**、`Content-Type=image/tiff`、ETag `"4c3f11c471bb5710a45d44fad532cc5d"`；源 63 未变。 |
| **V7 live：`simplify`（job 155）** | 源既有 dataset **40** → 目标 **124**；`succeeded`/`progress=100`；`table_name=gis_data.layer_124`、`srid=4326`；`tolerance=0.01`、`preserveTopology=true`、`method=ST_SimplifyPreserveTopology`、`featureCount=13`；`ST_NPoints` 总和 **1147 → 1014**；GIST 索引存在；bbox 同源 WGS84；源表/源数据集未变。 |
| **V7 live：`contour`（job 156）** | 源既有 dataset **64** → 目标 **125**；`succeeded`/`progress=100`；`table_name=gis_data.layer_125`、`srid=4326`；`interval=50`、`elevationField=elevation`、`featureCount=29905`、`fields=["elevation"]`；高程 0..250（含 0 线）、全部 `LineString`；WGS84 bbox `[-117.64173294976366,33.66496878975681,-117.30875423834799,33.943833641520754]`（GPKG 修复后）；源 64 未变。 |
| **V7 live：`ingest_three_model`（job 157，V7 核心验收）** | 上传 GLB 时 **`category=model_3d`**，控制面按 `rawKey` 后缀自动分流到 `ingest_three_model` → dataset **126**（category `model_3d`，raw `raw/model_3d/8c57c5365ac8410c8148671ac719d34a.glb`）；`succeeded`/`progress=100`；`artifactKey=three/126/8c57c5365ac8410c8148671ac719d34a.glb`；meta `kind=three_model,generator=ingest_three_model,sourceFormat=glb,modelFormat=glb,vertexCount=24,triangleCount=12,meshCount=1,materialCount=1,animations=[],bbox={min:[-1,-1,-1],max:[1,1,1]},fileCount=1,totalBytes=1868`；`gis-models` 对象 `three/126/...` 为 `model/gltf-binary`、字节=源；dataset `bbox` 保持 NULL；raw 未改。 |
| **V7 live：`ingest_gravity_field`（job 158）** | 上传 `.nc4`（2 历元）→ dataset **127**（category `gravity_field`，raw `raw/gravity_field/14bc132d6e394a71b854a78cdf33423d.nc4`）；`succeeded`/`progress=100`；`artifactKey=gravity/127/manifest.json`；bbox `[116,39,118,40]`、`srid=4326`；meta `fieldType=gravity_anomaly,quantity=gravity_anomaly,unit=mGal,timeVarying=true,frameCount=2,grid=3×2,valueRange={min:1,max:16},sourceFormat=netcdf4,fileCount=3,totalBytes=2155`；`gis-cog/gravity/127/{manifest.json,frames/0000.f32,frames/0001.f32}`；帧 **24 bytes**，顺序 `(4,5,6,1,2,3)`、`(14,15,16,11,12,13)`；raw 未改。 |
| V7 DB、清理与保留 | jobs **153–158** 全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-3fd9f179`。清理自建 datasets **122–127**、jobs **153–158**、对应 outbox、`layer_122..125`、`cog/123.tif`、`three/126/*`、`gravity/127/*` 及三/重力 raw 对象。**保留**既有 datasets **40,60,63,64,65,80**；jobs **64,106–109,124**；outbox **5**；`layer_40`/`layer_60`；`gis-raw` **5** 对象；`gis-models` 为空；`gis-cog` 既有 `cog/63.tif`、`cog/65.tif` 与 `tiles/80/*`（当前约 1000 对象）；`gis-terrain` **18**；Worker/控制面健康；源 dataset 40/63/64 未被改写。 |
| V7 运维注意（控制面 S3 环境） | V7 控制面 19:14 重启时一度未带 `deploy/.env` 的 `STORAGE_TYPE=s3`，上传落到控制面本地 `data/storage`，Worker 从 `gis-raw` 下载 404；以 `.env` 环境重启控制面（PID 34188）后上传入 RustFS，live 全通过。最终控制面 `/api/v1/ping` 200（console/gdal/mapnik online）、Worker `/readyz` 200。 |

说明：

- **V7 时点以本表开头结果为准（历史）**；更早的 V6 live（jobs **141–146** / worker `gis-processor-1-67448654` / 目标 **101–106**）已被 V7 live 取代，仅作为下方历史记录保留；v1.4/v1.3/v1.2 数字同样只保留在历史小节。
- V7 代码改动（V7 时点）：`gis_datasets.category` 六类→**五类**（`vector|imagery|terrain|model_3d|gravity_field`；已有 `three_model` 行 UPDATE 为 `model_3d`；v1.9/V8 之后又新增第六类 `geology`，不在本历史行内）；`gis_layers.service_type` 仍保留 `three_model`（`model_3d` 可按协议发 `3dtiles` 或 `three_model`）；用户文案「重力数据」；`model_3d` 上传按 `rawKey` 后缀自动分流：独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply` → `ingest_three_model`（直接重任务、同 dataset id），其它（如 `.zip`/`.osgb`）→ `package_3dtiles`；`ingest_three_model` 接受 `model_3d` 与旧 `three_model`（不再拒绝 `model_3d`），其它类别仍拒绝；meta 新增 `modelFormat`（`ingest_three_model` 同 `sourceFormat`；`package_3dtiles`/`extrude_3dtiles` 为 `3dtiles`；`convert_model_3d` 为 `targetFormat`），`kind`/上传/artifact/不写 dataset bbox-center 其余不变；无新增 env/依赖/artifact Key（V7 时点仍 **15 算子、60 env**、`netCDF4` 依赖）。
- 早期 live 试跑存在测试脚本断言/真实投影 bug（GPKG 保 CRS 修复，见 [5.14](#514-contour)）与上述控制面 S3 环境问题，均已修正/清理；最终运行全部通过。投影 DEM 的 GPKG 修复已固化并回归测试覆盖。
- 历史归档：[`2026-12-21-completed.md`](../../docs/archive/processor/2026-12-21-completed.md)（v1.4）、[`2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)（v1.3）；v1.5/v1.6/v1.7 归档：[`2026-12-22-completed.md`](../../docs/archive/processor/2026-12-22-completed.md)。

#### 历史记录：v1.6（2026-12-22 晚，V6 时点；当时 `three_model` 仍为独立类别，V7 已合并入 `model_3d`）

以下为 V6 时点的实测记录（**历史，非当前 v1.13 的 41 算子结果**；当时 `category=three_model`、worker 为 `67448654`，后来被 V7 五类与 `worker 3fd9f179` 取代；当前类别另含 V8 `geology`）：

| 验证项 | 结果/说明 |
| --- | --- |
| 默认 `pytest -q`（未开启真实 PostgreSQL/RabbitMQ/RustFS 测试变量） | **1133 passed, 51 skipped**；skip 为真实 PG/unified/RabbitMQ/RustFS 集成、Windows 符号链接权限及环境条件用例。 |
| 开启真实 PG + unified + RabbitMQ + RustFS 全量 `pytest -q` | **1182 passed, 2 skipped**；仅 Windows 当前权限无法创建符号链接的 2 项被 skip（Linux 可执行）。 |
| 分文件 | `test_reproject.py` **56**、`test_simplify.py` **136**、`test_contour.py` **110**、`test_three_model.py` **132**、`test_gravity_field.py` **137**（新增 unit 合计 **571**）；`test_v15_integration.py` **5**、`test_v16_integration.py` **4**（新增 integration 合计 **9**）；既有：`test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_imagery_tiles.py` 11、`test_imagery_tiles_integration.py` 1、`test_convert_model_3d.py` 120、`test_convert_model_3d_integration.py` 4、`test_new_ops_integration.py` 6、`test_schema_v3_integration.py` 2。 |
| `ruff check .` / `ruff format --check .` | **All checks passed**；**77 files already formatted**。 |
| v1.6 环境、Worker 与控制面 | 最终 worker 镜像 19:01 重建、容器重启；Worker **`gis-processor-1-67448654`**，`/readyz=200`；启动日志 `jobTypes` 15 个（顺序：`probe, ingest_vector, build_cog, build_imagery_tiles, build_terrain, package_3dtiles, extrude_3dtiles, convert_model_3d, ingest_three_model, ingest_gravity_field, reproject, simplify, contour, clip, buffer`）；容器内 `netCDF4 1.7.6` / `numpy 2.5.5`；控制面 `:8081` 正常。 |
| **v1.5 live：`reproject` vector** | 源既有 dataset **40**（只读）→ 目标 **101**；**job 141** `reproject`，`succeeded`/`progress=100`；目标 `srid=3857`、`table_name=gis_data.layer_101`、bbox `[-135.313414,-33.993584,129.956027,72.906506]`（WGS84）；`meta`：`generator=reproject`、`targetSrid=3857`、`sourceSrid=4326`、`featureCount=13`；`ST_SRID(layer_101)=3857`、13 要素；源表 13 要素未变。 |
| **v1.5 live：`reproject` imagery** | 源既有 dataset **63**（`cog/63.tif`，只读）→ 目标 **102**；**job 142** `reproject`，`succeeded`/`progress=100`；目标 `srid=3857`、`artifactKey=cog/102.tif`、bbox `[-117.641733,33.6652657,-117.3084371,33.9438337]`；`meta`：`generator=reproject`、`sourceFrom=cog`、`width=513`、`height=516`、`bandCount=1`、`reprojected=true`；`gis-cog/cog/102.tif` 为 COG、**202806 bytes**、`Content-Type=image/tiff`、ETag `"4c3f11c471bb5710a45d44fad532cc5d"`；源 dataset 63 未变。 |
| **v1.5 live：`simplify`** | 源既有 dataset **40** → 目标 **103**；**job 143** `simplify`，`succeeded`/`progress=100`；目标 `table_name=gis_data.layer_103`、`srid=4326`；`tolerance=0.01`、`preserveTopology=true`、`method=ST_SimplifyPreserveTopology`、`featureCount=13`；顶点数（`ST_NPoints` 总和）**1147 → 1014**；GIST 索引存在；bbox 同源 WGS84；源表/源数据集未变。 |
| **v1.5 live：`contour`** | 源既有 dataset **64**（`terrain`，raw DEM）→ 目标 **104**；**job 144** `contour`，`succeeded`/`progress=100`；目标 `table_name=gis_data.layer_104`、`srid=4326`；`interval=50`、`elevationField=elevation`、`featureCount=29905`、`fields=["elevation"]`；高程 0..250、全部 `LineString`；WGS84 bbox `[-117.64173294976366,33.66496878975681,-117.30875423834799,33.943833641520754]`；源 dataset 64 未变。**投影 DEM 修复**：首次 live 发现源 terrain 64 的 DEM 是自定义 Lambert 等积投影 WKT（无正确 EPSG；`gdalinfo` 末级 ID 9001 是误导）；`gdal_contour` 直接输出 GeoJSON 会丢 CRS，随后 `ogr2ogr -t_srs EPSG:4326` 误当 WGS84 → 目标 bbox 变成投影米制坐标。修复为 **`gdal_contour -of GPKG` 保留完整 CRS**，再 `ogr2ogr -t_srs EPSG:4326` 导入，并排除 GPKG OGR FID 列 `fid`（不是 `ogc_fid`）于业务字段；修复后 live 通过，现有单测/集成测试已覆盖该回归（详见 [5.14](#514-contour) 与归档）。 |
| **v1.6 live：`ingest_three_model`** | **job 145** 直接重任务 → dataset **105**（上传 GLB，raw `raw/three_model/a6bead3ac9064ea9b6f64b8100d67423.glb`），`succeeded`/`progress=100`；`artifactKey=three/105/a6bead3ac9064ea9b6f64b8100d67423.glb`；`meta`：`sourceFormat=glb`、`entryFile=a6bead...glb`、`vertexCount=24`、`triangleCount=12`、`meshCount=1`、`materialCount=1`、`animations=[]`、`bbox={min:[-1,-1,-1],max:[1,1,1]}`、`fileCount=1`、`totalBytes=1868`；`gis-models` 对象 `three/105/...` 为 `model/gltf-binary`、字节与源一致；dataset `bbox` 保持 NULL（局部 bbox 只在 meta）；raw 未改。 |
| **v1.6 live：`ingest_gravity_field`** | **job 146** 直接重任务 → dataset **106**（上传 `.nc4` 2 历元时变，raw `raw/gravity_field/cfc2d061d38e4b31810b7e53ba1bfcd3.nc4`），`succeeded`/`progress=100`；`artifactKey=gravity/106/manifest.json`；bbox `[116.0,39.0,118.0,40.0]`、`srid=4326`；`meta`：`fieldType=gravity_anomaly`、`quantity=gravity_anomaly`、`unit=mGal`、`timeVarying=true`、`frameCount=2`、`grid=3x2`、`valueRange={min:1,max:16}`、`sourceFormat=netcdf4`、`fileCount=3`、`totalBytes=2155`；`gis-cog/gravity/106/` 对象：`manifest.json`（`application/json`，`schemaVersion=1.0`、grid、valueRange、epochs 等）、`frames/0000.f32`、`frames/0001.f32`；帧 **24 bytes**，解包顺序 `(4,5,6,1,2,3)`、`(14,15,16,11,12,13)`（北→南）；raw 未改。 |
| 联调 DB、清理与保留 | jobs **141–146** 全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-67448654`。清理自建 datasets **101–106**、jobs **141–146**、对应 outbox、`layer_101..104`、`cog/102.tif`、`three/105/*`、`gravity/106/*` 及三/重力 raw 对象全部删除。**保留**既有 datasets 40,60,63,64,65,80；jobs 64,106–109,124；outbox 5；`layer_40`/`layer_60`；`gis-raw` 5 对象；`gis-cog` 的 `cog/63.tif`、`cog/65.tif` 与既有 `tiles/80/*`；`gis-models` 为空；`gis-terrain` 18 对象；Worker 与控制面健康。源 dataset 40/63/64 未被改写。 |

说明：

- 自动化验收为 2026-12-22 晚最终代码实测；真实联调为最终镜像的本地环境结果，不替代生产/CI 验收。`test_gravity_field.py` 的 `.nc4` 分支依赖 `netCDF4`（镜像 1.7.6）；`test_contour.py`/`test_reproject.py`/`test_v15_integration.py` 使用真实 GDAL（本地 vcpkg 提供 `gdal_contour`、`ogr2ogr`、`gdalwarp` 等）；`test_v15_integration.py`/`test_v16_integration.py` 与既有集成测试使用 FakeStorage，真实 `gis-cog`/`gis-models` 对象由上述 live 验证。
- v1.5 的 `reproject`/`simplify`/`contour` 与 v1.6 的 `ingest_three_model`/`ingest_gravity_field` 均为 `heavy`；`probe` 仍为唯一 `light` 算子；V6 时点默认 Registry 为 **15 个算子**，测试名 `test_default_registry_contains_all_fifteen_operators`，`test_extrude_3dtiles.py` 的 `len(job_types())` 为 15（V7 时点为 18；v1.13 为 **41** 个算子，测试名见 15.5 当前态说明）。**V6 时点 `three_model` 为独立类别；V7 已合并进 `model_3d`，v1.9/V8 再新增 `geology`。**
- 早期 live 试跑曾出现测试脚本断言错误与上述真实投影 bug；均已修正/清理，**最终运行全部通过**。投影 DEM 的修复已固化在 `contour` 的 `-of GPKG` 路径与测试中（见 5.14）；`docs/archive/2026-12-22-completed.md` 记录全部 5 项任务要点与验收。
- V6 时点结果以本小节表格为准（历史；非当前 v1.13 的 41 算子结果）；**v1.4、v1.3、v1.2 的数字仅保留在下方历史记录中，不是当前结果**。历史归档：[`2026-12-21-completed.md`](../../docs/archive/processor/2026-12-21-completed.md)（v1.4）、[`2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)（v1.3）；v1.5/v1.6 归档：[`2026-12-22-completed.md`](../../docs/archive/processor/2026-12-22-completed.md)。
- 控制面创建数据集时可能自动下发默认任务（`GisDatasetServiceImpl.createInternal`）：vector→`ingest_vector`、imagery→`build_cog`、terrain→`build_terrain`、model_3d→`package_3dtiles`、`three_model`→`ingest_three_model`、`gravity_field`→`ingest_gravity_field`（直接重任务，不建派生目标）；v1.4/v1.5 的派生目标由 `submit` 预创建（提前下发对应派生任务），不会额外自动下发。对同一数据集再显式提交同类任务会重复执行并覆盖同一成品 Key，需按需编排。

#### 历史记录：v1.4（2026-12-21，`build_imagery_tiles` 与 `convert_model_3d`）

以下为 v1.4 当时在本地开发机/最终镜像上的历史实测结果（**历史；非当前 v1.13 的 41 算子数字**）：

| 验证项 | 结果/说明 |
| --- | --- |
| 默认 `pytest -q`（未开启真实 PostgreSQL/RabbitMQ/RustFS 测试变量） | **562 passed, 42 skipped**；skip 为真实 PG/unified/RabbitMQ/RustFS 集成与 Windows 符号链接权限等条件用例。 |
| 开启真实依赖后 `pytest -q`（`GIS_TEST_PG_DSN` + `GIS_TEST_UNIFIED_PG_DSN` + `GIS_TEST_RABBITMQ=1` + 真实 RustFS 三项） | **602 passed, 2 skipped**；仅 Windows 当前权限无法创建符号链接的 2 个用例被 skip（Linux 可执行）。 |
| 分文件（需相应环境） | `test_extrude_3dtiles.py` **17 passed**（默认环境）；`test_extrude_integration.py` **1 passed**；`test_imagery_tiles.py` **11 passed**（默认环境，真实 GDAL 回退）；`test_imagery_tiles_integration.py` **1 passed**；`test_convert_model_3d.py` **120 passed**（纯 stdlib）；`test_convert_model_3d_integration.py` **4 passed**（参数化四目标格式）；`test_new_ops_integration.py` **6 passed**；`test_schema_v3_integration.py` **2 passed**。 |
| `ruff check .` | **All checks passed**。 |
| `ruff format --check .` | **63 files already formatted**。 |
| **v1.4 live：影像静态 XYZ 瓦片（真实 `gdal2tiles` 路径）** | 容器最终镜像（`readyz=200`），Worker **`gis-processor-1-244056f4`**；启动日志 `jobTypes` 为 **10 个**：`probe, ingest_vector, build_cog, build_imagery_tiles, build_terrain, package_3dtiles, extrude_3dtiles, convert_model_3d, clip, buffer`；控制面 `:8081` 运行新代码（18:14 重启）。用既有源影像 **dataset 63**（`cea`，`imagery`，`ready`，`artifact_key=cog/63.tif`，bbox `[-117.641733, 33.6650728, -117.3086526, 33.9438337]`）只读提交 `build_imagery_tiles`（`minZoom=0`、`maxZoom=2`、`format=png`、`tileSize=256`、`resampling=bilinear`）→ **job 120**（`heavy`）→ 派生目标 **dataset 76**（`imagery`，`sourceDatasetId=63`）。Worker 自动消费：**`succeeded`/`progress=100`**，`startedAt=2026-12-21T10:49:09.038504Z`、`finishedAt=2026-12-21T10:49:09.282894Z`。目标 `ready`、`artifactKey=tiles/76`、bbox 同源；`meta.engine="gdal2tiles"`、`sourceFrom="cog"`、`sourceKey="cog/63.tif"`、`format=png`、`tileSize=256`、`resampling=bilinear`、`minZoom=0`/`maxZoom=2`、`tileCount=fileCount=3`、`tileCountByZoom={"0":1,"1":1,"2":1}`、`totalBytes=618`。`gis-cog` 对象精确为 `tiles/76/0/0/0.png`、`tiles/76/1/0/0.png`、`tiles/76/2/0/1.png`，均 `Content-Type=image/png` 且 PNG IHDR 为 256×256；源 dataset 63 保持 `ready`/`cog/63.tif` 未被改写。 |
| **v1.4 live：模型转换 `gltf`（真实控制面上传 + 自动 package 后 convert）** | 上传 24 顶点/12 三角面 Y-up 单位立方体 GLB，形成源 **dataset 77**（`model_3d`，raw `raw/model_3d/c5ca6068386b4c2ca7a5d946cf784ab4.glb`）；控制面自动下发 **job 121 `package_3dtiles`** 成功（源 artifact `models/77/tileset.json`）。随后 **job 122 `convert_model_3d`**：`targetFormat="gltf"`、`upAxis="Z"`、`scale=2.0`、`draco=false` → 派生目标 **dataset 78**（`sourceDatasetId=77`）；job 122 `heavy`、**`succeeded`/`progress=100`**，`startedAt=2026-12-21T10:49:10.35635Z`、`finishedAt=2026-12-21T10:49:10.413947Z`；目标 `ready`、`artifactKey=models/78/model.gltf`、bbox `[-0.01,-0.01,0.01,0.01]`、center `(0,0,0)`；`meta`：`sourceFormat=glb`、`targetFormat=gltf`、`upAxis=Z`、`sourceUpAxis=Y`、`axisRotated=true`、`scale=2.0`、`draco=false`、`vertexCount=24`、`triangleCount=12`、`fileCount=1`、`fileFormats=["gltf"]`。`gis-models` 对象 `models/78/model.gltf`（`Content-Type=model/gltf+json`），glTF 2.0、buffer 为 data URI；解码位置每个分量绝对值=2.0（Y→Z 旋转 + scale 2 作用于 ±1 立方体）。 |
| **v1.4 live：模型转换 `3dtiles`（单模型封装）** | **job 123 `convert_model_3d`**：`targetFormat="3dtiles"`、未传 `upAxis`（默认 Y）、`scale=1.0`、`draco=false` → 目标 **dataset 79**（`sourceDatasetId=77`）；job 123 `heavy`、**`succeeded`/`progress=100`**，`startedAt=2026-12-21T10:49:10.918257Z`、`finishedAt=2026-12-21T10:49:10.992891Z`；目标 `ready`、`artifactKey=models/79/tileset.json`、bbox `[-0.01,-0.01,0.01,0.01]`、center `(0,0,0)`；`meta`：`upAxis=Y`、`sourceUpAxis=Y`、`axisRotated=false`、`vertexCount=24`、`triangleCount=12`、`tileCount=1`、`assetVersion=1.1`、`fileCount=2`、`fileFormats=["glb"]`、`tilesetKey=models/79/tileset.json`。`gis-models` 对象 `models/79/tileset.json`（`application/json`，`asset={version:"1.1"}`、无 `gltfUpAxis`、`content.uri="model.glb"`、root 有 transform）与 `models/79/model.glb`（`model/gltf-binary`，accessor0 min `[-1,-1,-1]`/max `[1,1,1]`）。DB：jobs 120/121/122/123 全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-244056f4`；源 model dataset 77 保持 `ready`/`models/77/tileset.json` 未改写。 |
| **v1.4 联调清理与保留** | 清理本批 datasets **76/77/78/79**、jobs **120–123**、对应 `gis_core.gis_outbox` 行、`tiles/76` 全部瓦片、`models/77`/`models/78`/`models/79` 对象及源 raw GLB；清理后 `gis-models` 为空。**保留**既有 datasets 40/60/63/64/65、jobs 64/106/107/108/109、outbox 104–107、`gis-cog` 的 `cog/63.tif`/`cog/65.tif`、`gis-raw` 5 个对象、`gis-terrain` 18 个对象、`layer_40`/`layer_60` 未被触碰；源 dataset 63 与 77 未被改写，其余既有数据保持原样；Worker 保持运行。 |
| 联调队列与 Worker 验证 | 控制面 `:8081` 运行新代码；Worker `gis-processor-1-244056f4` 的启动日志确认 `jobTypes` 10 个、`/readyz=200`；jobs 120–123 均由 Worker 自动消费，`routeQueue` 进入 `heavy`（`gis_jobs.queue=heavy`），`gis_core.gis_jobs.started_at`/`finished_at` 均已写入；worker_id 为 `gis-processor-1-244056f4`。 |

说明：

- 自动化验收为 2026-12-21 本地开发机实测；真实联调为最终镜像的本地环境结果，不替代生产/CI 验收。`test_imagery_tiles.py` 在本地 vcpkg GDAL 无 `gdal2tiles` 时使用 `gdalwarp` 回退（`meta.engine="gdalwarp"`）；镜像 live 使用真实 `gdal2tiles`（`meta.engine="gdal2tiles"`）。`test_imagery_tiles_integration.py`/`test_convert_model_3d_integration.py` 使用 FakeStorage，真实 `gis-cog`/`gis-models` 对象由上述 live 验证。
- 真实 RustFS 自动化测试仍只覆盖 `ensure_buckets`/`download_raw`/`upload_cog`/`upload_directory`（`terrain/{id}` 前缀的 MIME/gzip/进度）；`gis-cog` 的 `tiles/{id}` 与 `gis-models` 的 `models/{id}` 由 v1.4 live 复核（含 PNG IHDR、glTF data URI 位置、tileset/GLB 内容）。
- v1.4 结果以本历史小节表格为准；v1.3 的旧数字见下方历史小节，均**不是当前 v1.13 的 41 算子结果**。v1.3 完整归档见 [`docs/archive/2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)；v1.4 任务归档见 [`docs/archive/2026-12-21-completed.md`](../../docs/archive/processor/2026-12-21-completed.md)。
- 控制面创建数据集时可能自动下发默认任务（`GisDatasetServiceImpl.createInternal`）：vector→`ingest_vector`、imagery→`build_cog`、terrain→`build_terrain`、model_3d→`package_3dtiles`；v1.4 的 `build_imagery_tiles`/`convert_model_3d` 目标由 `submit` 预创建（提前下发对应派生任务），不会额外自动下发。对同一数据集再显式提交同类任务会重复执行并覆盖同一成品 Key，需按需编排。

#### 历史记录：v1.3（2026-12-20，`extrude_3dtiles`）

| 验证项 | 结果/说明 |
| --- | --- |
| 默认 `pytest -q`（v1.3 时点） | **431 passed, 37 skipped**。 |
| 开启真实依赖后 `pytest -q`（v1.3 时点） | **466 passed, 2 skipped**（最终代码上重跑；仅 Windows 符号链接权限 2 项 skip）。 |
| 分文件（v1.3 时点） | `test_extrude_3dtiles.py` **17 passed**、`test_extrude_integration.py` **1 passed**、`test_new_ops_integration.py` **6 passed**、`test_schema_v3_integration.py` **2 passed**。 |
| `ruff check .` / `ruff format --check .`（v1.3 时点） | All checks passed；**55 files already formatted**。 |
| v1.3 live（2026-12-20 晚，历史） | 最终镜像 Worker `gis-processor-1-6fb53651`；源 dataset **70** → 目标 **71**，`ingest_vector` job **114**、`extrude_3dtiles` job **115**（`heavy`）；job 115 `succeeded`/`progress=100`，`startedAt=2026-12-20T12:20:31.997902Z`、`finishedAt=2026-12-20T12:20:32.095185Z`；目标 `ready`、`artifactKey=models/71/tileset.json`、bbox `[116.4, 39.9, 116.51, 39.98]`、center `(116.455, 39.94, 17.5)`；`models/71/tileset.json` + `models/71/tiles/0.b3dm`（7492 字节）；`BATCH_LENGTH=3`、`triangleCount=68`、z 层 `{0,5,20,25,35}`；清理后保留既有 datasets 40/60/63/64/65、jobs 64/106/107/108/109、outbox 104–107、raw 5 对象、`layer_40/60`，`gis-models` 无对象。完整记录见归档 [`2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)。 |
| v1.3 早期首次复测（历史） | 早期首次复测（68→69/112→113，worker `0fa79395`）曾因测试脚本浮点字面量断言失败并清理；结果已由上述最终镜像复测替代，**不再作为最终结果**。 |

#### 更早历史：v1.2 / V3 基线（2026-12-20 较早，历史；非当前数字）

| 验证项 | 结果/说明 |
| --- | --- |
| 默认 `pytest -q`（v1.2/V3 基线时点） | **414 passed, 36 skipped**。 |
| 开启真实依赖后 `pytest -q`（v1.2/V3 基线时点） | **448 passed, 2 skipped**；仅 Windows 符号链接权限 2 项 skip。 |
| 分文件（v1.2/V3 基线时点） | `test_new_ops_integration.py` 6 passed、`test_schema_v3_integration.py` 2 passed。 |
| `ruff check .` / `ruff format --check .`（v1.2/V3 基线时点） | All checks passed；**48 files already formatted**。 |
| V1.2 / V3 改造前 live（历史） | 控制面 HTTP `:8081` 创建 4 个数据集、提交 11 个任务，覆盖 `probe`、`ingest_vector`、`build_cog`、`build_terrain`、`package_3dtiles`、`clip`（矢量 + 栅格）、`buffer`；全部 `succeeded`、`progress=100`；API 回读校验 `status`/`artifactKey`/`center*`/`bbox`/`metaJson`/`tableName`；`gis-raw`/`gis-cog`/`gis-terrain`/`gis-models` 对象内容与 MIME 核验通过；`gis_data.layer_{vector}` 行数/SRID/几何类型经 SQL 核验。该次业务表仍在 V3 前的 `public` 布局；历史清理后 5 桶存在且业务桶为空，`gis-styles` 为人工创建空桶，Worker 不访问/不创建。 |
| V1.2 / V3 改造前联调队列、Worker 与清理（历史） | 控制面运行在 `QUEUE_BACKEND=postgres`（当时 `public` 的 `gis_outbox` 为 pending、未投递）；11 个任务由 `JobProcessor.handle_message` 按 `jobId` 抢占执行，**不是**长驻 PG poller 消费。随后启动本地 Worker 进程，验证 `/healthz`、`/readyz`、`/metrics`、PG poller 就绪、7 个算子全部注册（启动日志 `jobTypes`）、graceful stop 退出码 0；`test_pg_poller_runs_real_job_on_unified_database` 覆盖 PG poller 的真实消费。清理后 V3 前 `public` 的 `gis_datasets`/`gis_jobs`/`gis_outbox` 为空、`gis_data` 无测试表；RustFS 5 桶存在且业务桶为空；`gis-terrain`/`gis-models` 由 Worker `ensure_buckets` 自动创建，`gis-styles` 为运维/联调手工创建空桶（Worker 代码不访问/不创建）。 |
| V1.2 / V3 改造后 live（历史） | 重建镜像重启容器（`readyz=200`）后，控制面 `:8081` 创建 4 个数据集（vector/imagery/terrain/model_3d；创建时自动下发默认任务 `ingest_vector`/`build_cog`/`build_terrain`/`package_3dtiles`），并显式提交 `probe`×4、`clip`×2（矢量 + 栅格）、`buffer`×1，共 **11 个任务、覆盖全部 7 类 `job_type`**；由容器内 **PG poller 自动抢占消费**（`probe`→`light`，其余→`heavy`），11/11 `succeeded`、`progress=100`，`startedAt`/`finishedAt` 均非空；最终产物覆盖 `gis_data.layer_*`、`cog/{id}.tif`、`terrain/{id}`（`layer.json` + PNG）、`models/{id}/tileset.json`（`root.b3dm`/`tiles/0/0/0.b3dm`）；SQL 确认 `public.gis_jobs` 不存在、`gis_core.gis_jobs` 存在且 `started_at`/`finished_at` 写入。历史清理后保留既有 dataset 40/job 64 与其 raw 对象，`gis_core` 其余任务/数据集/outbox 为空，`gis_data` 仅余 `layer_40`，Worker 容器保持运行（`/healthz`、`/readyz` 200）。 |

- 历史 v1.6（1133/1182/77）、v1.4（562/602/63）、v1.3（431/466/55）与 v1.2/V3（414/448/48 等）仅保留在本小节历史表中，**不是当前 v1.13 的 41 算子结果**；v1.7 表为 V7 时点历史记录，当前态见 15.5 开头说明。V7 live（153–158 / worker `3fd9f179` / 目标 122–127）已替代 V6（141–146 / `67448654` / 101–106）与 v1.4/v1.3 的编号；各历史记录均归档保留（[2026-12-20](../../docs/archive/processor/2026-12-20-completed.md)、[2026-12-21](../../docs/archive/processor/2026-12-21-completed.md)、[2026-12-22](../../docs/archive/processor/2026-12-22-completed.md)）。

---

## 16. 已知限制与扩展点

### 16.1 当前能力边界

- **41 个内置算子**：18 个既有 + **17 个现行单职责 `toolbox_*`**（6 组，见 5.22.2）+ **6 个废弃兼容**（仅历史重试）；`probe` 走 `light`，其余 **40 个**走 `heavy`。v1.13 数据工坊对齐控制面 `8498007`（`e3feee8`）：`toolbox_imagery_tiles` 升级支持多输入合并切片、`tileSrid` 3857/4326 与 `nodataColor` 去边（结果顶层 `tileSrid` 回写）；`toolbox_imagery_mosaic`/`imagery_clip`/`imagery_nodata` 三个旧影像单职责工具降级为废弃兼容（仅历史重试，旧行为/参数不变）；其余现行工具沿用 v1.9/v1.12 能力（Quantized-Mesh 1.0、MVT、3D Tiles 白模/模型/点云/OSGB 与后处理、瓦片打包、地形镶嵌、DEM 等高线、矢量简化、重投影/格式转换等）。仍不提供：`build_terrain` 的 Quantized-Mesh（用 `toolbox_terrain_tiles`）；影像多幅镶嵌输出 GeoTIFF/COG、按 GeoJSON 裁剪输出 GeoTIFF、去边输出 GeoTIFF 的现行数据工坊工具（旧 `toolbox_imagery_mosaic`/`clip`/`nodata` 仅历史重试；现行 `toolbox_imagery_tiles` 的对应能力只体现在切片输出上；既有 `clip` 算子仍可裁剪单幅栅格为 EPSG:4326 COG）；`toolbox_terrain_mosaic` 之外的瓦片裁剪/拼接；`build_cog`/`clip` 自定义重采样（数据工坊 `toolbox_reproject`/`toolbox_terrain_mosaic` 提供相应 `resampling`）；矢量多图层入库合并（`toolbox_vector_tiles` 仅合并为单一 MVT 图层；`ingest_vector` 仍只处理首图层）；通用 Draco/meshopt 轻量化（仅 `toolbox_3dtiles_compress` 的 Node 路径；白模/点云/`model_to_3dtiles` 的 `draco=true` 仍报错，`toolbox_model_convert` 的 `draco=true` 同样不支持）；带屋顶/坡度的精细建筑建模；Three.js 模型格式转换/压缩/渲染；重力数据预览图/时间序列球谐合成/HDF5 纯 Python 解析；地质模型配色/渲染与断层/透镜体等复杂建模；地图渲染或切片服务。数据工坊详细限制见 5.22.5 与契约 §8.7（OSGB 真实样例缺失、白模近似 LOD、模型贴图/FBX 限制、`tiles_package` MBTiles scheme 约定、`toolbox_imagery_tiles` 目录输出不写 metadata.json、4326 geodetic 网格与 3857 不同、`nodataColor` 仅边界连通近似色、JPG 无 Alpha、MBTiles TMS 行不能直接按 URL 模板供 Cesium 读取等）。
- **v1.9 工具箱联调前置**：Worker 需能访问控制面 dataDir（容器 bind mount + `TOOLBOX_DATA_DIR`，见 11.4）；`registerAsDataset` 依赖 V11 的 `gis_jobs.task_name/output_dir/result_json` 与控制面预建的派生数据集；仓库不含真实 OSGB 样例（E2E 默认 skip 任务、检查 Node/包装器/模块）；旧 18 算子 Worker 会把 `toolbox_*` 当未知类型失败，必须先 cutover；`deploy/k8s` 清单未默认挂载 dataDir。
- **`probe` 成功即置 `dataset.status='ready'`**：即使尚未生成 COG、地形瓦片、3D Tiles 或空间表；控制面编排需知悉这一点，不要把 `ready` 当作“所有产物已就绪”。
- **没有业务 HTTP API**：只读探针/指标；上传、任务查询/提交/取消/重试、数据下载/出图都在其他服务。`/readyz` 一次性置位且不复查依赖、不检查 `gis_core` 表/列（含 V2 job 列）、不检查 RabbitMQ（见 12.1）。
- **`params_json` 仅部分算子使用**：`build_terrain`（`format`/`minZoom`/`maxZoom`）、`package_3dtiles`（定位、`geometricError`）、`probe(model_3d)`（定位回退）、`extrude_3dtiles`（`sourceDatasetId`/`targetDatasetId`/`heightField`/`baseHeightField`/`heightScale`/`defaultHeight`/`color`）、`build_imagery_tiles`（`sourceDatasetId`/`targetDatasetId`/`minZoom`/`maxZoom`/`format`/`tileSize`/`resampling`）、`convert_model_3d`（`sourceDatasetId`/`targetDatasetId`/`targetFormat`/`upAxis`/`scale`/`draco`）、`reproject`（`sourceDatasetId`/`targetDatasetId`/`targetSrid`）、`simplify`（`sourceDatasetId`/`targetDatasetId`/`tolerance`/`preserveTopology`）、`contour`（`sourceDatasetId`/`targetDatasetId`/`interval`/`elevationField`）、`clip`（`bbox`/`geojson`、`sourceDatasetId`、`source`/`source_mode`）、`buffer`（距离/`segments`）、`build_geology_model`（`srid` 必填、`interpolation`/`gridSize`/`bufferRatio`/`schemeId`）；`probe` 的矢量/影像/地形分支、`ingest_vector`、`build_cog` 忽略参数；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles` 是直接重任务，**完全忽略 `params_json`**。未知参数键被忽略；非法参数在访问存储/Repository 前失败。
- **输入限制**：矢量仅 `.shp/.gpkg/.geojson`（ZIP 内同样）；栅格仅 `.tif/.tiff/.img/.vrt/.jp2/.nc/.hdf/.h5/.grd/.dem/.asc/.hgt`（ZIP 内同样）；3D（`model_3d`）包含 3D Tiles 包 `.zip`/单 `.glb`/`.gltf`（`package_3dtiles`，V7 控制面把 `.zip`/`.osgb` 等非独立模型后缀分流到此）与独立单体模型 `.glb/.gltf/.obj/.fbx/.stl/.ply`（`ingest_three_model`，V7 按 `rawKey` 后缀自动分流；ZIP 内独立模型也可，旧 `three_model` 行兼容）；`extrude_3dtiles` 的输入不是文件，而是已入库的 `gis_data.layer_{sourceDatasetId}`（只接受 `Polygon`/`MultiPolygon` 行）；`build_imagery_tiles` 的源优先 `gis-cog` 的 `cog/...` artifact，回退 `gis-raw` 的 `.tif/.tiff/.img/.jp2/.j2k/.png/.jpg/.jpeg/.webp/.bmp/.gif`（**不接受 `.zip`/VRT**）；`convert_model_3d` 的源为 `gis-raw` 的 `.glb/.gltf/.obj/.zip`（ZIP 内可为 3D Tiles 包或独立模型）；`reproject` 仅 `vector`/`imagery`（源表或 COG/栅格白名单，影像 raw 拒绝 `.zip`/VRT）；`simplify` 仅 PostGIS `vector` 表；`contour` 源为 `terrain` 的 `raw_key` DEM（`common.RASTER_SUFFIXES` + `.j2k/.j2c/.bil/.nc4/.grib/.grib2/.grb`，可 `.zip`，明确拒绝 terrain 瓦片 artifact）；`ingest_three_model` 源为 `model_3d`（兼容旧 `three_model`）的 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`；`ingest_gravity_field` 源为 `gravity_field` 的 `.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip`（ZIP 格式优先级 `nc/nc4 > tif/tiff > gfc/shc > csv > json`）；`ingest_imagery_tiles` 源为 `imagery` 的 `.zip` 预切片栅格包（成员仅 `png/webp/jpg`，TMS 源自动转 XYZ，`.jpeg` 不支持）；`ingest_terrain_tiles` 源为 `terrain` 的 `.zip` 预切片地形包（唯一 `layer.json` + 同级瓦片，Quantized-Mesh `.terrain` 或 Terrain-RGB `.png/.webp`）；`build_geology_model` 源为 `geology` 的 `.zip/.csv/.xlsx`（双表/双 Sheet 或规范单表钻孔数据）。不支持目录上传、远程 URL、GDAL `/vsi*` 路径；数据库直读仅限 `reproject`/`simplify` 及 `extrude_3dtiles`/`contour` 等受控源表/导出。原始对象下载无业务大小上限，ZIP 仅受 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 约束；纯 Python 大模型/网格/预切片瓦片解析受内存与磁盘限制。
- **多图层**：`probe`、`ingest_vector`、`clip`（raw 源）、`buffer`（raw 源）只处理首个图层；多图层源其余图层被忽略并告警。`ingest_vector`/`clip`/`buffer` 每次写入都会 `-overwrite` 目标表 `gis_data.layer_{id}`（`clip`/`buffer` 与 `ingest_vector` 同一目标表），不追加；表名固定，不能自定义 schema/表名。`clip` 允许用 `sourceDatasetId` 读取其他数据集的表，但只覆盖当前数据集的目标表。
- **同一数据集没有任务串行化**：锁粒度是 `job_id`，不是 `dataset_id`。控制面若对同一数据集同时提交多个任务（例如 `probe` 与 `build_terrain`、`build_cog` 与 `clip`、两次 `buffer`、`build_terrain` 与 `clip`，或对同一源矢量同时 `extrude_3dtiles` 与 `buffer`/`clip`/`ingest_vector`），它们可能并发执行并相互覆盖 `artifact_key`、`gis_data.layer_{id}`、`bbox`/`center_*`/`meta_json`（`meta_json` 为顶层合并，后写者覆盖同名键）；`buffer` 还会在已有表上叠加缓冲。`extrude_3dtiles` 只读源表并只写自己的派生目标前缀，但若源表正在被 buffer/clip/ingest 修改，导出结果取决于读取时的数据状态（无显式表锁/快照隔离保证）；`build_imagery_tiles`/`convert_model_3d` 也只读源数据集并写自己的派生目标前缀，但同一目标前缀被重复提交时会互相覆盖；源影像 COG/raw 若被重新构建/替换，结果取决于读取时对象。`reproject`/`simplify`/`contour` 只读源、写派生目标，但同目标并发/重复提交会覆盖目标表/COG；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 直接写上传源数据集自身，重复提交会覆盖同 `three/{id}`/`gravity/{id}`/`tiles/{id}`/`terrain/{id}`/`geology/{id}` 前缀与 meta（`tiles/{id}`、`terrain/{id}` 也会与 `build_imagery_tiles`/`build_terrain` 等写同前缀的算子互相覆盖），且与 `probe` 等并发修改同一 dataset 会互相覆盖 `artifact_key`/meta；`simplify_vector_table` 的 `DROP ... CASCADE` 与 `reproject` 的 `-overwrite` 会重建目标表，若与其它任务共享目标表会互相干扰。控制面/调用方应按数据集串行编排，或避免并发提交相互冲突的算子。
- **坐标系限制**：CRS/EPSG 解析依赖 `stac.proj:epsg`、PROJJSON/WKT 中的 EPSG。无 EPSG 码的 CRS 可能得到 `srid=null`：`build_cog` 对“有 CRS 但 srid=null”会 warp 到 EPSG:4326；`probe` 地形要求 `srid` 可解析，而 `build_terrain` 允许 `srid=null` 并给出 warning（分辨率按投影单位估算）。`probe` 对无 CRS 矢量不计算 bbox；`build_cog` 对无 CRS 栅格保持原样不猜坐标系；`build_terrain` 对无 CRS/无 WGS84 bbox/无有效 geoTransform 的 DEM 直接失败。`clip` 栅格要求最终 COG 的 SRID 为 4326；`reproject` 通过 `EPSG:{targetSrid}` 显式目标坐标系（源无 CRS/无法重投影会失败），`reproject` 影像最终 COG 必须识别为目标 SRID（否则失败）；`simplify` 不做重投影、固定按 EPSG:4326 记录（源非 4326 仅 warning）；`contour` 依赖 GPKG 保留 DEM 原始 CRS 后由 `ogr2ogr -t_srs EPSG:4326` 重投影，无 CRS DEM 的 bbox 不可靠/可能失败；`ingest_gravity_field` 输出规则经纬度网格、`srid=4326`（GeoTIFF 输入需有 CRS/geoTransform，重投影到 4326）；`ingest_imagery_tiles` 固定按 EPSG:3857 Web Mercator 瓦片网格校验（元数据 SRS 仅接受 3857/900913，TMS 源归一化为 XYZ），回写 `srid=3857` + WGS84 bbox；`ingest_terrain_tiles` 不做坐标系转换，WGS84 `bounds` 来自 `layer.json`，回写 `srid=4326`；`build_geology_model` 的源坐标系必须由 `params.srid` 显式给出（支持白名单内的 EPSG 4326/4490/4610/4214/4269/4258、3857、WGS84 UTM 与 CGCS2000 高斯-克吕格），不做基准面 Helmert 转换。
- **影像/COG**：`build_cog` 固定参数（`COMPRESS=DEFLATE`、`OVERVIEW_RESAMPLING=AVERAGE`、`BIGTIFF=IF_SAFER`、`OVERVIEWS=AUTO`、warp `-r near`），不支持自定义压缩/重采样/Overview 级别/分块大小；COG 布局校验依赖 `IMAGE_STRUCTURE.LAYOUT=COG`，特殊驱动可能不写该元数据而失败。`build_cog` 对 `terrain` 类别仍按栅格处理并写 `cog/{id}.tif`，会覆盖此前 `terrain/{id}` 的成品 Key（反之 `build_terrain` 会写回 `terrain/{id}`）；两者不互相清理旧对象。
- **`build_terrain` 当前仅支持 Terrain-RGB**：`format=quantized_mesh` 明确报错“当前镜像未集成 Quantized-Mesh 生成工具”；不读取/生成 `.terrain`，不写瓦片 `layer.json` 之外的元数据文件，不支持自定义瓦片尺寸（固定 256）、重采样算法（工作栅格固定 `bilinear`）、PNG 压缩级别或图层样式。PNG 编码、重采样/切片均为纯 Python，性能受单核限制；用 `MAX_TERRAIN_ZOOM`（默认 12）与 `MAX_TERRAIN_TILES`（默认 1024）双限额控制规模，超限自动降低实际 `maxZoom`（仅 `minZoom` 单层仍超限则失败）。`layer.json` 为项目自定义的 TileJSON 风格文档（见 5.5 字段），不等同于 Mapbox 官方 Terrain-RGB 规范；下游 `gis-map-server` 需按该字段/编码契约消费。`tileResolution` 为近似值；`byte` 精度固定 0.1 m，超出 `[-10000, 1667721.5]` m 的高程被钳制；NoData 输出 `RGB(0,0,0)`（解码为 -10000 m），与有效高程 -10000 m 不可区分。**预切片的 Quantized-Mesh/Terrain-RGB 包不由该算子生成**；如需入库现成瓦片包请使用 `ingest_terrain_tiles`（不生成、不重切片，仅校验并原样上传）。
- **`package_3dtiles` 限制**：不做模型格式转换/压缩/合并（格式转换请用 `convert_model_3d`；仍不支持压缩/合并/轻量化）；ZIP 必须含唯一最浅层 `tileset.json`，否则失败；只校验 `content.uri` 的相对路径/安全性，不验证每个 URI 指向的文件是否存在，也不解析/验证 b3dm/i3dm/pnts/cmpt 内容；`root.boundingVolume` 的 `sphere` 按等效球近似、`box` 按 8 角点近似换算 WGS84 bbox（带有 warning），`region` 按规范忽略 `root.transform`；无法解析时回退 `params_json`，ZIP 无定位时 `bbox`/`center_*` 可为空，单模型无参数时默认原点 `(0,0,0)` + ±0.01° bbox；这些默认/近似值不应作为测绘精度依据。单 `.gltf` 仅上传该文件，不携带外部 `.bin`/贴图（相对 URI 虽通过校验但可能缺资源；请用 `.glb`、内嵌 `data:` 或 ZIP）；`.gltf` ≤32 MiB、`tileset.json` ≤32 MiB；ZIP 上传的是根 `tileset.json` 所在目录下全部普通文件（外层 wrapper 中该目录之外的文件被忽略；目录内无关普通文件也会被上传）。外部 `content.uri`、绝对路径、`..`、URL 等一律拒绝（见 9.7）。不修改 `srid`，不校验模型地理配准是否与 `params_json` 一致。
- **`clip` 限制**：掩膜只接受 `bbox` 或内联 GeoJSON，GeoJSON 只接受 `Polygon`/`MultiPolygon`（或只含它们的 Feature/FeatureCollection），不接受点/线/GeometryCollection/外部 URL/引用；属性被丢弃；上限 1 MiB/24 层/20 万坐标/1000 要素/单多边形 10000 环（见 5.7）。矢量裁剪优先使用已有 PostGIS 表（即使 raw 已更新），无表时才从 raw 重建；目标表总是被覆盖，源表（默认同表）在导出后被覆盖，源/目标相同且后续导入失败时可能留下已导出但未完成的状态（无跨 GDAL 事务）。栅格裁剪只输出 **EPSG:4326 COG** 到 `cog/{id}.tif`，固定 `gdalwarp -t_srs EPSG:4326` + 固定 COG 参数；**对 `terrain` 数据集会把 `artifact_key` 从 `terrain/{id}` 改写为 `cog/{id}.tif`，不生成地形瓦片、不删除旧地形对象**；需要“裁剪后的地形瓦片”时当前没有自动链，需扩展/人工编排。栅格 `clip` 会回写 `artifact_key=cog/{id}.tif`、`bbox`、`meta_json`、`status=ready`、`srid=4326`；**不更新 `table_name` 与 `center_*`**（保持原值/为空）。`source=auto` 仅当当前 `artifact_key == cog/{id}.tif` 才尝试 COG 并回退 raw；显式 `cog`/`raw` 失败不回退；`clip` 不以 `params_json` 指定源数据集（仅矢量有 `sourceDatasetId`）。
- **`buffer` 限制**：仅矢量；只在 `gis_data.layer_{id}` 上**原地**执行，已有表不重新导入 raw；重复执行或失败重试会叠加缓冲（不幂等），不会自动恢复原始几何；可用 `ingest_vector` 重建表或先备份。距离上限 100000 m，`segments` 1–64，仅米制单位；只支持 PostGIS `ST_Buffer(geography, distance, segments)` 的默认圆角/端点语义，不支持 `join`/`endcap`/`side` 等参数；`geom IS NULL` 的行保持不变但仍计入 featureCount；`buffer` 不更新 `artifact_key`，也不写 `layerName`/`geometryType`/`driver`；`buffer` 本身在 DB 事务提交后，后续元数据读取失败不会回滚缓冲。
- **`extrude_3dtiles` 限制**：三角化为**混合策略**——优先桥接 + 耳切（最少 `n + 2h - 2` 个三角形），若耳切结果未通过面积 + 三角形数双重校验则自动回退到垂直条带分解（even-odd 奇偶配对，每个凸梯形切 2 个 CCW 三角形）；输出 **3D Tiles 1.0 `.b3dm` + 内嵌 glTF 2.0 GLB**（`asset.version="1.0"`、`gltfUpAxis="Z"`），不是 3D Tiles 1.1 的 `.glb` 瓦片；每面统一平顶挤出（底面+顶面+侧墙），无逐顶点高度/坡度/屋顶细节、无 LOD 层级（仅单层按 32 要素/20000 三角面分块；单块 root 直接 `content`，多块 root `children`；`geometricError` 单块 0、多块 `max(1.0, elevationMax-elevationMin)`）；局部 ENU 切平面近似，大范围/跨半球数据存在曲率失真；Batch Table 收录除 `geom`/`ogc_fid` 外全部业务属性；`export_vector_features` 一次性导出全表、构建器在内存中持有全部要素/网格/产物字节（无分页/流式），大表或复杂网格可能占用大量内存/CPU；不调用 GDAL/外部子进程，取消依赖 `ctx.check_cancelled` 在导出/收集/构建/上传阶段检查；仅接受 `Polygon`/`MultiPolygon`，点/线跳过，无效/退化面/多边形跳过并计数，全部无面或无有效面则失败；`heightField` 负值/空/非数值回退 `defaultHeight`，`baseHeightField` 缺列 warning + `0.0`、列存在但值空/非数值回退 `0.0` 并计数；目标必须是控制面预创建的派生 `model_3d` 数据集，Worker 只回写目标（`artifact_key`/`bbox`/`center_*`/`meta_json`/`status`），不回写源表/源数据集或 `source_dataset_id`/`srid`/`table_name`/`raw_key`；不读取 `gis-raw`、不访问 `public`；无新环境变量/新桶；上传失败/部分上传重试会覆盖同前缀，不自动清理旧对象；不生成新的源表或额外属性表。详见 [5.9](#59-extrude_3dtiles)。
- **`build_imagery_tiles` 限制**：只支持 `imagery` 源/目标；源优先 `gis-cog` 的 `cog/...` artifact，失败/缺失回退 `raw_key`（raw 不支持 `.zip`/VRT，仅常见栅格后缀）；无 `gdal2tiles` 时回退逐瓦片 `gdalwarp`，回退总瓦片数上限 **4096**（超限报错，需用含 `gdal2tiles` 的镜像或减小 `maxZoom`）；`gdal2tiles` 路径固定 `--processes=1`，无业务瓦片数上限，高 zoom/大范围会生成大量文件并占用临时盘；`resampling` 仅 `bilinear`/`nearest`/`cubic`，`tileSize` 仅 256/512，`format` 仅 png/webp/jpg；JPEG 无 alpha；每次生成完整金字塔，无断点续切、不清理旧瓦片（上次范围更大时可能残留旧对象）；只写 `gis-cog`；不写 `center_*`/`srid`；local fallback 每个瓦片独立 GDAL 子进程，单条命令超时；大范围可能占满 `/app/work`（Compose 默认 2g）。详见 [5.10](#510-build_imagery_tiles)。
- **`convert_model_3d` 限制**：仅支持 `.glb/.gltf/.obj/.zip` 源（独立模型或 3D Tiles 包）与 `glb|gltf|obj|3dtiles` 目标；纹理/UV/顶点色/蒙皮/变形/动画不保留；仅索引三角图元（`mode=4`），条带/扇等拒绝；Draco/meshopt 源拒绝、无 Draco 输出（`draco=true` 明确报错）；OBJ 输出无 MTL/贴图；b3dm 仅取内嵌 GLB（内嵌 JSON glTF 不支持）；`.pnts/.i3dm` 等非三角内容有可用内容时忽略并 warning，否则失败；非复制 3D Tiles 源忽略 `root.transform`/层级变换并合并为一个模型；无 LOD；裸 OBJ 无法读取相邻 MTL；纯 Python 全内存解析/序列化、无子进程（`TASK_TIMEOUT_SECONDS` 不适用，取消靠 `ctx.check_cancelled`），大模型/大 ZIP 受内存与 `MAX_EXTRACT_BYTES` 约束；复制路径只在源为 3D Tiles ZIP、目标 `3dtiles`、`scale==1`、`upAxis` 缺省/Y、源 `gltfUpAxis=Y` 时启用，原样保留多瓦片且不重写 tileset；上传失败/重试覆盖同前缀，不自动清理旧对象；无新环境变量/桶。详见 [5.11](#511-convert_model_3d)。
- **`reproject` 限制**：仅 `vector`/`imagery`，源/目标同类别且目标必须为控制面预创建派生数据集；`targetSrid` 严格 int 2000..100000（默认 4490），非整数/越界/目标不匹配在 IO 前拒绝。矢量导出源表两次（源 4326 + 目标 4326 bbox 回读），O(表大小)，大表耗时/磁盘/内存高；`ogr2ogr -overwrite` 重建目标表，无跨 GDAL 事务，失败可能留下部分表/旧对象；目标 SRID 非 4326 时目标表元数据 bbox 不能直接当 WGS84，回退顺序为目标元数据（仅 4326）→源 bbox→null+warning，精度有限。影像 raw 回退仅常见栅格（拒绝 `.zip`/VRT）；COG 布局/SRID 校验失败会失败，已上传对象不回滚；不写 `center_*`；无新环境变量/桶。详见 [5.12](#512-reproject)。
- **`simplify` 限制**：仅 `vector` 源/目标，不重投影（源非 4326 只 warning）；依赖 Repository `simplify_vector_table`；`ST_SimplifyPreserveTopology`/`ST_Simplify` 的几何结果以 PostGIS 语义为准；目标表 `DROP ... CASCADE` 重建，保留全部属性列但统一 `geometry`，不保留原 typmod/约束/索引（重建 GIST）；写后元数据读取失败/取消会残留已建目标表，重试重建；`tolerance` 单位是源表坐标单位（按 WGS84 度设计），无上限；不写 artifact/center；无新环境变量/桶。详见 [5.13](#513-simplify)。
- **`contour` 限制**：只支持源 `terrain`、目标 `vector`；仅用源 `raw_key` DEM（不读 terrain 瓦片 artifact、不重检源 `ready`）；`interval` >0 无上限（过小→海量要素/表膨胀，过大→空结果报错）；仅 `LineString`/`MultiLineString` 正常；`elevationField` 白名单 + 保留名拒绝（`id`/`ID`/`ogc_fid`/`fid`/`geom`）；GPKG 保 CRS 是正确重投影的前提，无 CRS DEM 的 bbox 不可靠/可能失败；空等高线在导入前报错、不建空表；不写 artifact/center；GDAL 子进程受单条命令超时；无新环境变量/桶。详见 [5.14](#514-contour)。
- **`ingest_three_model` 限制**：V7 起接受 `model_3d` 或旧 `three_model`（`category in {"model_3d","three_model"}` 或 `resolve_asset_kind` 命中其一；其它类别拒绝），直接重任务（`job.dataset_id==dataset.id`，不创建派生目标），忽略 `params_json`；控制面按 `rawKey` 后缀把独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply` 分流到此；`meta.kind` 仍 `"three_model"`、新增 `modelFormat`（=入口格式）；源仅 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`；不转换/不重写模型字节、不保留/改写资源（仅原样保存）；FBX 仅 ASCII 7.x 与二进制 7000–10000（6000/旧版拒绝），不应用 Model/Deformer 变换，不解析几何缓存；STL/PLY 无材质（`materialCount=0`）、PLY 点云拒绝；GLB/GLTF 的 Draco/meshopt/sparse/非三角拒绝；单文件 `.gltf`/`.obj` 的外部资源不在输入内（`.gltf` 外部相对 buffer 拒绝、`.obj` 忽略相邻 MTL/贴图）；全部内存解析，受文件/ZIP 限额与内存约束；不写 dataset `bbox`/`center_*`/`srid`/`table_name`，局部 3D bbox 仅在 meta；上传失败/重试覆盖 `three/{id}` 前缀，旧多余资源不自动清理；无新环境变量/桶。详见 [5.15](#515-ingest_three_model)。
- **`ingest_gravity_field` 限制**：只接受 `gravity_field` 直接重任务（不建派生目标），忽略 `params_json`；源仅 `.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip`，ZIP 同时存在多种格式时按优先级选一并 warning，同格式多文件仅 CSV/JSON 可合并多历元（其余多文件报“不明确”）；只读 NetCDF 根组、非规则/非经纬网格拒绝；`.nc4`/HDF5 依赖 `netCDF4`（缺失明确中文错误），无 HDF5 纯 Python；GeoTIFF 需 GDAL 与地理配准，固定输出 EPSG:4326，每波段一历元；GFC/SHC 仅静态球谐（`gfct/trnd/acos/asin` 忽略 + warning），默认 181×91、最大 120 阶，不合成时变场；CSV/JSON 必须等间距规则网格；**不生成预览 PNG**（TASKS 标可选）；全部帧/中间结构在内存，受网格/历元规模与内存限制；不写 `center_*`/`table_name`/`cog_key`；上传失败/重试覆盖 `gravity/{id}` 前缀，旧多余帧不自动清理；`S3_GRAVITY_BUCKET` 可覆盖默认 `gis-cog`（覆盖时 Worker 需有该桶权限）。详见 [5.16](#516-ingest_gravity_field)。
- **`ingest_imagery_tiles` 限制**：只接受 `imagery` 直接重任务（不建派生目标），忽略 `params_json`；源仅 `gis-raw` 的 `.zip` 预切片栅格包；单包仅一种 `png/webp/jpg`（`.jpeg` 不支持）、单瓦片根目录；支持根目录/包裹目录/`tiles/` 布局，多根或混合格式报错；TMS 源自动转 XYZ，其他方向声明拒绝；XML 元数据仅 EPSG:3857、拒绝 DOCTYPE/ENTITY，元数据限 1 MiB 且只是可选提示/bbox 来源；不做切片/重投影/重采样/bbox 过滤，也不校验图片像素；ZIP 受 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`，暂存 `output/tiles/`，不写 `center_*`；重试覆盖 `tiles/{id}` 前缀，旧多余瓦片不自动清理；无新环境变量/桶。详见 [5.17](#517-ingest_imagery_tiles)。
- **`ingest_terrain_tiles` 限制**：只接受 `terrain` 直接重任务，忽略 `params_json`；源仅 `.zip` 预切片地形包；必须有唯一 `layer.json` 且与全部瓦片同级；仅 Quantized-Mesh `.terrain` 或 Terrain-RGB `.png/.webp`，单包单格式，`.jpg/.jpeg/.gif` 拒绝；前导零/越界/空瓦片/多根/多 `layer.json` 拒绝；`layer.json` ≤1 MiB、`bounds` 必填合法；不解析/不验证瓦片载荷、不反算 bbox、不做 TMS 翻转；`.terrain` 按原字节上传，gzip 魔数由 `upload_directory` 自动加 `Content-Encoding: gzip`；`output/terrain/` 暂存，`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 限额；不写 `center_alt`，旧多余瓦片不自动清理；无新环境变量/桶。详见 [5.18](#518-ingest_terrain_tiles)。
- **`build_geology_model` 限制**：只接受 `geology` 直接重任务（v1.9/V8 新增类别），`params.srid` 必填且仅支持白名单坐标系，不做自动探测/基准面 Helmert 转换；源仅 `.zip/.csv/.xlsx`，双表/ZIP 包裹/XLSX 解析均有限额；强质检要求至少 3 个非共线建模钻孔、深度与层序合法、跨孔同层名称/岩性一致；缺芯/无分层钻孔仅 warning 并按规则处理；规则矩形建模边界为钻孔 ENU 包围盒按 `bufferRatio` 外扩，不含断层/透镜体/复杂构造；`gridSize` 越大内存/CPU/产物越大，全部产物在内存构建；纯标准库、无 GDAL/子进程、不访问配色表（`schemeId` 仅透传）；重试覆盖 `geology/{id}` 前缀，旧多余文件不自动清理；无新环境变量/桶。详见 [5.21](#521-build_geology_modelv19) 与契约 §5。
- **旧契约布局（位于 `gis_core.gis_datasets`）**：旧表（`data_type` + `cog_key`，且无 `center_*`、无 `model_3d`/`gravity_field`/`geology` 等统一类别）上，`build_imagery_tiles`/`ingest_imagery_tiles`/`build_terrain`/`ingest_terrain_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`reproject`(imagery)/`ingest_three_model`/`ingest_gravity_field`/`build_geology_model`/栅格 `clip` 仍把成品 Key 写入唯一的 `cog_key` 列（即使值为 `terrain/{id}`、`tiles/{id}`、`models/{id}/...`、`gravity/{id}/manifest.json`、`geology/{id}` 或 `three/{id}/...`）；`center_*` 写入被静默跳过且**不镜像到 `meta_json`**，推荐迁移补列（见 8.1）。旧契约 fixture 自 V3 起同样位于 `gis_core`，仅用于兼容性测试/独立 `init.sql`。缺少 `cog_key/artifact_key` 时仅 `probe`/`ingest_vector`/`buffer`/矢量 `clip`（以及 `simplify`/`contour`/`reproject` 矢量）可成功，其它成品算子在回写时失败（`extrude_3dtiles` 源表只读但目标 `models/...` 回写仍需要成品列；`build_imagery_tiles`/`ingest_imagery_tiles` 的 `tiles/{id}`、`build_terrain`/`ingest_terrain_tiles` 的 `terrain/{id}`、`convert_model_3d` 的 `models/{id}/model.*`、`reproject` 影像的 `cog/{id}.tif`、`ingest_three_model`/`ingest_gravity_field`/`build_geology_model` 同样需要成品列）。`ingest_vector`/`build_cog` 对 `model_3d`/`three_model`/`gravity_field`/`geology` 不显式拒绝，会按矢量/栅格流程尝试并通常失败；不要依赖这种兜底。`build_imagery_tiles`/`ingest_imagery_tiles`/`build_terrain`/`ingest_terrain_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`reproject`/`simplify`/`contour`/`ingest_three_model`/`ingest_gravity_field`/`build_geology_model`/`clip`/`buffer` 对不支持的类别会明确拒绝。
- **任务耗时/失败重试**：`TASK_TIMEOUT_SECONDS` 只约束单条 GDAL 命令，不是整任务墙钟；停机宽限超时会取消（大目录上传/切片按检查点中止）；无全局任务超时。失败/重试可能重复上传对象、覆盖同一 Key、重复缓冲/裁剪；已上传对象、已写入的 PostGIS 表、旧地形/旧 COG 对象不会自动回滚或清理；孤儿对象和旧表需运维/控制面清理。`MAX_EXTRACT_BYTES` 仅 ZIP 解压限额；原始对象下载大小无业务上限。
- **数据库布局（V3 / V2，控制面 V1–V11）**：Worker 只访问固定 schema **`gis_core`**（`gis_core.gis_jobs`、`gis_core.gis_datasets`）与 **`gis_data`**（`gis_data.layer_*`），**不访问 `public`**（认证/API Key/Flyway）、也不访问 `gis_core.gis_layers`/`gis_core.gis_outbox`；不提供 schema 配置项，也不回退读取 `public.gis_*` 或其它 schema。仅自动探测 `gis_core.gis_datasets` 的 `data_type+cog_key` / `category+artifact_key` 两种布局与可选 `center_*`，不支持任意新布局；布局在进程内首次探测后缓存，需重启识别后续 DDL 变化；`center_*`/V2 数据集字段在旧表缺失时同上跳过。`gis_core.gis_jobs` 的 V2 `started_at`/`finished_at`/`idempotency_key` 是**硬依赖**（`_JOB_COLUMNS` 固定选择，缺列会导致抢占/读取 SQL 报错）；`gis_datasets` 的 V2 `source_dataset_id`/`file_size_bytes` 不是 Worker 依赖。只有 `public` 业务表的旧库会直接失败，必须先完成控制面 `V1`–`V3` Flyway 迁移；`gravity_field` 类别与 `three_model`/`gravity_field` 服务类型需 `V6`，V7 五类收敛需执行 `V7`（已有 `three_model` 行迁移为 `model_3d`），`geology` 类别与 `geology/{id}` 产物需 `V8`；V4/V5 仅服务层字段，V9/V10 为控制面文件夹/API Key 迁移，Worker 不访问 `gis_layers`。
- **V2 字段边界**：`idempotency_key` 由控制面写入，Worker 只在 `Job` 中读取/透传，**不生成、不修改、不据此去重**；`started_at`/`finished_at` 的 Worker 侧语义见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)（首次开始时间、非终态回 pending 清 `finished_at`、终态写 `finished_at`、控制面 retry 清零后重新开始）。`source_dataset_id`/`file_size_bytes` 仅控制面维护，Worker 不读取/不回写；`clip` 的 `sourceDatasetId` 是 `params_json` 参数，与 `gis_datasets.source_dataset_id` 列无自动关联；`buffer` 不读取该列；`extrude_3dtiles`/`build_imagery_tiles`/`convert_model_3d`/`reproject`/`simplify`/`contour` 同样通过 `params.sourceDatasetId` 选择源（目标 `source_dataset_id` 由控制面预创建时写入，Worker 不回写）；`ingest_three_model`/`ingest_gravity_field`/`ingest_imagery_tiles`/`ingest_terrain_tiles`/`build_geology_model` 为直接重任务（`job.dataset_id=dataset.id`），不创建派生目标、不写 `source_dataset_id`。
- **可观测性**：只有 3 个业务指标（`gis_jobs_total`/`gis_job_duration_seconds`/`gis_jobs_in_progress`）；无队列深度、重试次数、地形/3D 文件数/字节数、进程指标；无 OpenTelemetry/分布式 tracing，仅日志 `traceId` 透传；探针 HTTP 无鉴权/TLS。
- **依赖健壮性**：`/readyz` 启动后不复查 DB/S3、不检查 RabbitMQ、不检查 `gis_core` 布局/`gis_core.gis_jobs` V2 列与 `gis-styles`；RabbitMQ 无 TLS 参数；RabbitMQ 模式 running 过期没有自动 janitor（见 14.4）；PG 模式 `fail_exhausted_jobs` 只覆盖当前 Worker 的队列。`ensure_buckets` 只维护受管桶（raw/cog/terrain/models + 重力桶，默认重力复用 `gis-cog`、去重后 4 个；覆盖时 5 个），不创建/检查 `gis-styles`；Worker 不读写 `gis-styles`。
- **控制面重试**：当前 `GisJobServiceImpl.retry` 会把 `started_at`/`finished_at` 重置为 `NULL` 并更新 `traceId`，但**仍不清零 `retry_count`**，对耗尽任务需按 14.3 先重置；它也不重置 dataset 状态（成功后 Worker 覆盖为 ready）。这是控制面侧已知交互，不是本服务能自动修复的。
- **测试/验收**：存在真实 RustFS 往返测试（`test_s3_rustfs_integration.py`：`ensure_buckets`、`download_raw`、`upload_cog`、`upload_directory`（`terrain/{id}` 前缀的 MIME/gzip/进度）；不覆盖 `three/{id}`/`gravity/{id}`/`models/{id}`/`tiles/{id}` 目录上传或新算子完整端到端）；v1.7 时点门禁为默认 **1133 passed/51 skipped**、真实依赖全量 **1182 passed/2 skipped**、ruff **78 files**（V7 时点历史数字）；新增 v1.5 自动化：`test_reproject.py` 56、`test_simplify.py` 136、`test_contour.py` 110、`test_v15_integration.py` 5；v1.6/v1.7：`test_three_model.py` 132（含 V7 `model_3d` 类目与 `modelFormat` 断言）、`test_gravity_field.py` 137、`test_v16_integration.py` 4（three_model 两项改为 `category=model_3d`、`raw/model_3d/...`）；v1.4 `test_imagery_tiles.py` 11 / `test_imagery_tiles_integration.py` 1、`test_convert_model_3d.py` 120 / `test_convert_model_3d_integration.py` 4；v1.3 及既有：`test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_new_ops_integration.py` 6（V7 时点 15 算子注册表；v1.13 为 41 算子 `test_default_registry_contains_all_operators`）、`test_schema_v3_integration.py` 2；**v1.8/v1.9 归档新增**：`test_ingest_imagery_tiles.py` 89、`test_ingest_terrain_tiles.py` 156（合计 245）、地质专项 611（v1.9 归档），`test_extrude_3dtiles.py` 注册表断言（v1.13 为 41 算子）；**v1.8 归档时点全量 `pytest -q`：1996 passed, 51 skipped**（历史；v1.13 门禁见 15.5 当前态）；V3/V2 由 `test_schema_v3_integration.py` 在真实 unified 测试库上验证（fixture 移除 `public` 业务表，证明 Worker 不依赖 `public`）；无真实 K8s 集群/NetworkPolicy 自动化验证；RabbitMQ 集成 fixture 依赖 GDAL 可发现；默认全量测试会 skip 未配置环境变量的集成用例。PostGIS 集成测试会改写/清理测试库（`DROP public.gis_*` 残留并 `TRUNCATE gis_core.*`），务必使用专用测试库（见 15.2）。地形/3D 自动化往返由 `test_new_ops_integration.py`（FakeStorage + 真实 PostGIS/GDAL）覆盖；v1.6 真实 live 联调与 v1.4/v1.3/v1.2 历史记录见 [15.5](#155-本次交付验收记录)。v1.9 工具箱的 live 验收记录见 5.22.7 与 15.5 当前态；v1.8 归档见 2026-12-26-completed.md。
- **其它**：`probe` 不写对象存储/PostGIS；`probe` 的 terrain 分支使用 `gdalinfo -stats` 而不读取源 NoData 做过滤（由 GDAL 统计语义决定），`build_terrain` 则自行解析 NoData 并在重采样后统计。`build_cog`/`clip`/`reproject` 影像的 COG 写 `gis-cog`；`build_imagery_tiles` 与 `ingest_imagery_tiles` 的 XYZ 瓦片写 `gis-cog` 的 `tiles/{id}`；地形瓦片由 `build_terrain`（生成 Terrain-RGB）与 `ingest_terrain_tiles`（原样入库 Quantized-Mesh 或 Terrain-RGB）写 `gis-terrain` 的 `terrain/{id}`；3D/模型对象由 `package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model` 写 `gis-models`（`ingest_three_model` 为 `three/{id}`），`build_geology_model` 写 `geology/{id}`；重力数据由 `ingest_gravity_field` 写 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）的 `gravity/{id}`。`model_3d` 数据集可以 `probe`/`package_3dtiles`/`convert_model_3d`/`ingest_three_model`（V7 按 `rawKey` 后缀分流；`ingest_three_model` 还兼容旧 `three_model` 行），但不能 `build_terrain`/`buffer`/`ingest_vector`（后者通常会失败）；V7 起 `three_model` 不是 dataset category（仅 `gis_layers.service_type`、历史兼容与单体模型 `meta.kind`）；`gravity_field` 只用于 `ingest_gravity_field`（直接重任务）；`geology` 只用于 `build_geology_model`（直接重任务；上传时控制面自动下发 `probe`，`probe` 无专用 geology 分支）；`imagery` 数据集可以 `build_cog`/`build_imagery_tiles`/`ingest_imagery_tiles`/`reproject`/`clip` 等；`terrain` 可以 `build_terrain`/`ingest_terrain_tiles`/`probe`/`contour` 等；`vector` 可以 `simplify`/`reproject`/`extrude_3dtiles`（源）等。没有地图渲染/切片服务、数据删除、对象生命周期管理。

### 16.2 未知任务类型会怎样

控制面常规白名单的 18 种 `job_type` 与数据工坊目录的 17 个现行 `toolbox_*` 均已在 Worker 实现；Worker 注册表另含 6 个废弃兼容类型，共 41 种。正常路由下不会出现“已知但未实现”的任务。若收到**未注册**的 `job_type`（例如拼写错误、绕过控制面的消息、控制面比 Worker 先升级新增了类型、或自定义队列消息）：

1. `JobProcessor._run_attempt` 调 `registry.get(job_type)` 抛 `UnknownJobTypeError("未注册的 job_type: ...")`；
2. `_handle_attempt_exception` 按普通失败进入 `_record_failure` → `fail_job`；
3. 未达上限则回 `pending` 并重试；每次重试仍会失败；第 `MAX_RETRIES` 次（默认第 3 次）后任务 `failed`、对应数据集 `failed`，`error_message` 以 `UnknownJobTypeError: 未注册的 job_type: <值>` 开头；
4. RabbitMQ 模式下因 `JobOutcome.FAILED`，消息被拒绝并进入 `gis.jobs.dlq`；PG 模式没有 DLQ/消息，只留下 failed 的任务与数据集。

因此新增 `job_type` 时，必须同时：在 Worker 实现并注册（按 16.3）、在控制面 `ALLOWED_JOB_TYPES` 加入并调整 `routeQueue()`、部署新镜像后再提交任务；只改控制面或只改 Worker 会出现“未知类型失败”或任务无人消费。

### 16.3 新增 JobHandler

1. 在 `src/gis_processor/handlers/` 新建处理器，继承 `JobHandler`，设置唯一的 `job_type`，实现 `run(ctx: JobContext) -> DatasetUpdate`：
   - 只通过 `ctx` 访问能力：`ctx.run_gdal([...])`（禁止自行 `subprocess`/shell）、`ctx.storage`、`ctx.repository`、`ctx.job`（含 `params_json`；用 `ctx.job.params_json` 读取并自行严格校验）、`ctx.dataset`（含 `category`/`data_type`/`artifact_key`/`center_*`）、`ctx.job_dir`（`input_dir`/`scratch_dir`/`output_dir`）、`ctx.report_progress()`、`ctx.check_cancelled()`、`ctx.postgres_ogr_conninfo()`/`ctx.postgres_env()`。
   - 尊重取消：长循环/解析前后调用 `ctx.check_cancelled()`，GDAL 命令用 `ctx.run_gdal`（自带取消/超时/进程组终止），目录上传用 `ctx.storage.upload_directory(...)`（内部逐文件检查取消）。不要吞掉 `TaskCanceledError`（让 Worker 识别取消/租约丢失/停机）。
   - 返回值必须是 `DatasetUpdate`；当前可写字段：`status`、`table_name`、`cog_key`、`artifact_key`、`srid`、`bbox`、`center_lng/lat/alt`、`meta_json`，且 `table_name`/`cog_key`/`artifact_key` 必须符合白名单契约（见 5.20）。允许的成品 Key：`cog/{id}.tif`、`terrain/{id}`、`models/{id}/tileset.json`、`models/{id}/model.{glb,gltf,obj}`、`tiles/{id}`、`gravity/{id}/manifest.json`、`geology/{id}`，以及安全 `three/{id}/...`（非空、无 `..` 段/反斜杠）。如果要写新列/新 Key（例如 `terrain/{id}/layer.json` 直接作为成品 Key、其它 tileset 子路径、其它模型/瓦片对象前缀），必须同时扩展 `DatasetUpdate`、`_apply_dataset_update`/`update_dataset` 的校验与写回 SQL、`Dataset` 读取、`S3Storage` 的桶/前缀方法与构造辅助，以及控制面/出图面契约；仅靠 handler 无法绕过。`center_*` 的写入依赖表存在对应列（旧库缺失时跳过）。
   - 所有输入/输出都放在 `ctx.job_dir` 内，不要依赖进程 CWD 或跨任务共享路径；异常直接抛出（`HandlerError` 或任意异常，Worker 会截断入库/重试）。如需要目录上传，使用 `upload_directory(bucket, prefix, local_dir, ...)`，bucket 仅限可写成品桶（COG/地形/模型/重力桶），prefix 自行按白名单生成并通过 Key 校验。
2. 在 [`handlers/__init__.py`](src/gis_processor/handlers/__init__.py) 的 `build_default_registry()` 中 `registry.register(MyHandler())`（当前已注册 **41 个**；重复 `job_type` 会启动报错）。`extrude_3dtiles` 的 `Extrude3DTilesHandler` 可作为“DB 只读导出 + 纯 Python 构建 + 目录上传”的参考：它不调用 GDAL，新增 `PostgresRepository.export_vector_features()` 读取源表，产物写 `output/models/`；`build_imagery_tiles.py` 演示 GDAL 子进程（`gdal2tiles`/`gdalwarp` 回退）与本地瓦片目录上传；`ingest_imagery_tiles.py`/`ingest_terrain_tiles.py` 演示预切片 ZIP 的直接重任务、安全解包、元数据/布局校验与目录上传；`convert_model_3d.py` + `model_convert_core.py` 演示纯 stdlib 模型解析/写出、ZIP 安全解包与复制路径；`ingest_three_model.py` + `three_model_core.py` 演示直接重任务、纯 Python 多格式模型解析/统计与原字节目录上传；`ingest_gravity_field.py` + `gravity_field_core.py` 演示规则网格解析、f32 帧编码与 manifest 上传；`build_geology_model.py` + `geology_*.py` 演示直接重任务、钻孔质检/坐标归一/插值/GLB 网格与多文件产物上传；`reproject.py`/`simplify.py`/`contour.py` 分别演示 GDAL/OGR 重投影、PostGIS 表变换与 GPKG 保 CRS 的等高线导入。若实现类似算子，仍需走 `ctx` 能力、参数白名单/字段校验、`upload_directory` 结果校验和取消检查。
3. 在控制面 `GisJobServiceImpl.ALLOWED_JOB_TYPES` 加入新类型，并在 `routeQueue()` 决定走 `light` 还是 `heavy`；若选择 light，需要确保 light 池的 `WORKER_QUEUES`/资源能承担该任务；队列名/消息体契约不变（消费者按消息中的 `jobType` 查注册表，不需要为每个算子新建队列，但仍需 `WORKER_QUEUES` 覆盖对应队列）。
4. 补充单元/集成测试（可参考 `tests/support.py` 的 `InMemoryRepository`/`FakeStorage`/`RecordingHandler`、真实 GDAL 样本与 `tests/test_model3d_handlers.py`/`test_build_terrain.py`/`test_clip_buffer.py`/`test_extrude_3dtiles.py`/`test_extrude_integration.py`/`test_imagery_tiles.py`/`test_imagery_tiles_integration.py`/`test_ingest_imagery_tiles.py`/`test_ingest_terrain_tiles.py`/`test_convert_model_3d.py`/`test_convert_model_3d_integration.py`/`test_reproject.py`/`test_simplify.py`/`test_contour.py`/`test_three_model.py`/`test_gravity_field.py`/`test_geology_model.py`/`test_geology_input.py`/`test_geology_crs.py`/`test_geology_interp.py`/`test_geology_mesh.py`/`test_v15_integration.py`/`test_v16_integration.py`），并验证参数非法前置失败、取消、超时、进度、重启/重复投递幂等、失败重试/DLQ、旧库缺列行为。
5. 若新算子需要额外权限/资源（PostGIS 写表、S3 桶、外部网络、更多磁盘/CPU），同步更新安全设计/NetworkPolicy/资源限额/README 与测试。

### 16.4 目录 ABI（handler 与任务目录）

- 每次尝试的根目录：`{WORK_DIR}/job_{job_id}/`；由 `JobContext.__post_init__` 保证存在：
  - `input/`：下载/解压输入。`common.prepare_source()` 产出 `input/source{suffix}`，ZIP 解压到 `input/extracted/`；模型下载器 `download_model_source()` 也用 `input/source{suffix or '.bin'}` 与 `input/extracted/`；`convert_model_3d` 直接写 `input/source{suffix}` 并把 ZIP 解压到 `input/extracted/`；`build_imagery_tiles` 写 `input/source_cog{suffix}` 或 `input/source_raw{suffix}`（`downloaded` 返回路径）；`reproject` 影像写 `input/source_cog{suffix}` 或 `input/source_raw{suffix}`；`contour` 写 `input/source{suffix}`（ZIP 解压到 `input/extracted/`）；`ingest_three_model` 写 `input/source{suffix}`（ZIP 解压到 `input/extracted/`）；`ingest_gravity_field` 写 `input/source{suffix}`（ZIP 解压到 `input/extracted/`）；`ingest_imagery_tiles`/`ingest_terrain_tiles` 写 `input/source.zip`（解压到 `input/extracted/`）；`build_geology_model` 写 `input/source{suffix}`（ZIP 解压到 `input/extracted/`）；`simplify` 无输入文件。handler 只应把 `PreparedInput.path`/解包目录作为输入（保证在任务目录内）。
  - `scratch/`：中间产物，随任务清理。既有：`warped.tif`（build_cog；`reproject` 影像也用 `scratch/warped.tif`）、`probe/wgs84.geojson`（probe 非 4326 矢量）、`warped_3857.tif` 与 `dem.bin`（build_terrain）、`gdal2tiles/`（build_imagery_tiles 的 `gdal2tiles` 原始输出）、`clipped.tif`、`clip.geojson`、`source.geojson`（clip）；`reproject` 矢量/bbox 回读临时 GeoJSON（`source.geojson` 等任务目录内文件）；`contour` 的 `contours.gpkg`；`ingest_gravity_field` 的 GeoTIFF 读取临时 ENVI 文件（任务 `scratch/`）。
  - `output/`：上传前的最终产物。既有：`cog/{dataset_id}.tif`（build_cog / 栅格 clip）、`tiles/{z}/{x}/{y}.{png,webp,jpg}`（build_imagery_tiles 生成；ingest_imagery_tiles 归一化 XYZ 后仅合法瓦片）、`terrain/{z}/{x}/{y}.png` + `terrain/layer.json`（build_terrain）、`terrain/layer.json` + `terrain/{z}/{x}/{y}.{terrain,png,webp}`（ingest_terrain_tiles 原字节/规范路径）、`models/`（`package_3dtiles` 单模型封装的 `tileset.json` + `model.glb|gltf`；ZIP 包则直接上传解包目录中根 `tileset.json` 所在目录；`extrude_3dtiles` 的 `tileset.json` + `tiles/{i}.b3dm`）、`convert/`（`convert_model_3d` 的 `model.{glb,gltf,obj}` 或 `tileset.json` + `model.glb`）；`three/`（`ingest_three_model` 的入口模型与原相对资源）；`gravity/`（`ingest_gravity_field` 的 `manifest.json` + `frames/{index:04d}.f32`）；`geology/`（`build_geology_model` 的 `manifest.json`、`boreholes.json`、`model.glb`、`strata/*.glb`、`surfaces.bin`）；`reproject` 影像的 `output/cog/{targetId}.tif`；`simplify`/`contour` 无 output 文件（写 PostGIS）。
- 目录名/层级属于内部约定，不是对外 API；跨版本可调整。新增 handler 应遵循：不写 `job_dir` 之外、不读其他任务目录、不依赖 `job_dir` 在重试间保留（每次尝试开始前可能已清理/重建；残留同名目录会被删除）、不假设当前工作目录（`GdalRunner` 以 `job_dir` 为 `cwd`，但请使用绝对 `ctx` 路径）。
- 任务结束后整个 `{WORK_DIR}/job_{job_id}` 会被删除；不要把数据库/对象存储所需的最终数据只留在本地目录。GDAL 临时文件/GDAL 配置应限制在 `job_dir` 或 `/tmp`（容器可写）；只读根文件系统下不要写 `/app` 其它位置。`clip`/`buffer`/`simplify`/`contour`/`reproject(vector)` 的最终结果在 PostGIS（`simplify`/`reproject` 为新建目标表，`contour` 为新表，`clip`/`buffer` 为覆盖/原地）；`build_terrain`/`ingest_terrain_tiles`/`build_imagery_tiles`/`ingest_imagery_tiles`/`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d`/`ingest_three_model`/`ingest_gravity_field`/`build_geology_model` 在上传成功后保留在桶中，本地目录仍会被清理。
- 进程级可写：`/app/work`（WORK_DIR）与 `/tmp`。多个并发任务共享 `WORK_DIR` 根，但各自 `job_{id}` 独立；同一 `job_id` 在任意时刻只有一个有效持有者；不同 `job_id` 可并发（包括同一 dataset 的不同任务，见 16.1 的并发风险）。

### 16.5 其它扩展点/注意事项

- RabbitMQ `RETRY` 已实现消费者实例级指数退避：`_next_retry_delay` 起始为 `RABBITMQ_BUSY_RETRY_SECONDS`，每次 RETRY 等待 `min(当前值, RABBITMQ_BUSY_RETRY_MAX_SECONDS)` 后翻倍封顶；`SUCCEEDED/SKIPPED/CANCELED/LOST/FAILED` 结算时重置为起始值，`RELEASED` 立即重入队且不重置。状态不持久化、不按 jobId 维度，也不使用 `ClaimResult.retry_after_seconds`（目前 `JobProcessor` 未把 BUSY 的剩余时间传回消费者）；若消息被重投到别的消费者/Pod，则按该实例的状态重新开始。需要精确按租约剩余时间延迟时需另行扩展。
- 若控制面把同一 `jobId` 发布到不同队列、或重复创建同 ID 消息，Worker 不依赖“消息属于哪个队列”做业务校验（抢占只看 `jobId`）；队列名只用于日志/指标与消费者订阅过滤，实际执行以 DB 行为准。不要依赖队列做业务幂等。
- 同一数据集并发任务没有分布式锁（见 16.1）；若需要串行化，应在控制面按 `(dataset_id, 冲突算子组)` 约束排队，或在 Worker 增加基于数据库 advisory lock 的机制（当前没有）。
- 存储 Key 前缀与生成函数集中在 `storage/s3_client.py`（`build_cog_key`、`build_imagery_tiles_prefix`、`build_terrain_prefix`、`build_model_prefix`、`build_model_tileset_key`、`build_three_prefix`、`build_gravity_prefix`、`build_geology_prefix`）与 `db/repository.py` 的允许集合（含 `models/{id}/model.{glb,gltf,obj}`、`tiles/{id}`、`gravity/{id}/manifest.json`、`geology/{id}` 与安全 `three/{id}/...`）；新增成品类型时两处必须同步，否则回写会被拒。目录上传的 `Content-Type` 由 `guess_content_type` 决定（`.obj`→`model/obj`、`.fbx`/`.ply`/`.f32`→`application/octet-stream`、`.stl`→`model/stl`、`.mtl`→`model/mtl` 等，见 9.7）。
- `clip` 对 `terrain` 改写成品 Key 为 COG、`build_cog` 对 terrain 仍允许写 COG、`build_terrain` 写回 `terrain/{id}`——同一 terrain 数据集上这些算子会互相覆盖 `artifact_key`；编排时明确最终产物类型，并在需要时清理旧前缀/旧 COG（当前服务不自动清理）。
- `buffer` 的原地叠加与 `clip` 的覆盖表特性意味着重试不保证幂等；控制面重试前请确认是否已部分完成（尤其是 `buffer`），必要时重建表/重新 ingest 或使用备份。
- `build_imagery_tiles` 的产物前缀固定 `tiles/{targetDatasetId}`，每次运行生成完整金字塔并覆盖同前缀；上次范围更大（瓦片更多）时旧瓦片不会自动删除，需运维/控制面清理；`meta.engine` 会随运行环境在 `gdal2tiles`/`gdalwarp` 间切换，同一 zoom 范围内的少量瓦片边界/字节可能因引擎不同略有差异（测试以本地回退为准，live 以容器 `gdal2tiles` 为准）。
- `convert_model_3d` 的非复制 3D Tiles 源会合并全部可解析 `.glb/.gltf/.b3dm` 并忽略 `root.transform`/层级变换（`sourceTileCount` 仍记录源瓦片数）；复制路径虽保留原包内容/多瓦片，但不解析几何、几何计数为 0，且 `root.transform` 原样保留；转换产物前缀 `models/{targetDatasetId}` 重试/重跑会覆盖同前缀，旧多余文件不自动删除；`fileFormats` 单模型 `3dtiles` 为 `["glb"]`、`fileCount=2`，复制路径沿用包检查结果。
- `reproject` 影像每次写同一 `cog/{targetDatasetId}.tif`，会覆盖既有 COG；`simplify` 的 `DROP ... CASCADE` 与 `reproject` 矢量 `ogr2ogr -overwrite` 会重建目标表；`simplify` 在元数据读取失败/取消后可残留已建表（重试重建）；`contour` 的 GPKG 保 CRS 修复必须保留（不要改回 GeoJSON 中间格式）；`reproject`/`simplify`/`contour` 的 bbox 回退/精度 warning 见各算子。
- **V7 `modelFormat`（`model_3d` 内区分 3D Tiles 与单体模型）**：`package_3dtiles` 与 `extrude_3dtiles` 的 meta 固定 `modelFormat:"3dtiles"`；`convert_model_3d` 的 `modelFormat=targetFormat`（`glb/gltf/obj/3dtiles`）；`ingest_three_model` 的 `modelFormat=sourceFormat`（`glb/gltf/obj/fbx/stl/ply`）；仅写入 meta，不改变实际上传 Key/字节或 `kind`（`ingest_three_model` 仍 `kind:"three_model"`、`package_3dtiles`/`extrude_3dtiles`/`convert_model_3d` 仍 `kind:"model_3d"`）。
- `ingest_three_model` 的入口/资源上传前缀为 `three/{datasetId}`，重试/重跑覆盖同前缀，旧多余资源不自动清理；V7 起该算子接受 `category=model_3d` 或旧 `three_model`（其它类别拒绝；`job.dataset_id==dataset.id`）；`sourceFormat` 由入口实际格式决定，**`modelFormat` 与 `sourceFormat` 同值**（`kind` 仍 `three_model`，非 dataset category）；`bbox`/`modelBbox` 是**局部三维**坐标（`boundsSpace="local-3d"`），绝不可当作 WGS84；`upAxis` 固定声明 `Y` 但原字节未重写（Z-up 源不会自动转换）；`fileFormats` 来自实际上传文件扩展名（去重排序），`fileCount`/`totalBytes` 来自上传结果；`entries` 入口选择/资源保留规则见 [5.15](#515-ingest_three_model)。
- `ingest_gravity_field` 的 `artifact_key` 是 `gravity/{id}/manifest.json`，帧为 `frames/{index:04d}.f32`（小端 float32、行主序、北→南、经度升序）；`timeVarying=len(epochs)>1`；不生成预览 PNG；`S3_GRAVITY_BUCKET` 默认 `gis-cog`（与 COG 去重），覆盖时 Worker 把该桶纳入受管/可写桶；`.nc4`/HDF5 依赖 `netCDF4`、GFC 仅静态、GeoTIFF 需 GDAL；重试覆盖同前缀，旧多余帧不自动清理；`manifest` 与 `meta` 字段口径见 [5.16](#516-ingest_gravity_field)。
- `ingest_imagery_tiles` 的 `artifact_key` 是 `tiles/{id}`（无尾斜杠），对象为 `tiles/{id}/{z}/{x}/{y}.{png,webp,jpg}`（始终 XYZ）；`meta.tileScheme` 记录源包方向、`artifactTileScheme:"xyz"`；TMS 源才带 `tmsNormalized:true`；不写 `center_*`。`ingest_terrain_tiles` 的 `artifact_key` 是 `terrain/{id}`（无尾斜杠），对象为 `terrain/{id}/layer.json`（原字节）与 `terrain/{id}/{z}/{x}/{y}.{terrain,png,webp}`；`meta.tileScheme` 仅当 `layer.json.scheme` 合法时存在；gzip `.terrain` 由 `upload_directory` 自动加 `Content-Encoding: gzip`。两者直接重任务、忽略 `params_json`、重试覆盖同前缀且旧多余瓦片不自动清理；`meta` 字段口径见 [5.17](#517-ingest_imagery_tiles)/[5.18](#518-ingest_terrain_tiles)。
- `build_geology_model` 的 `artifact_key` 是 `geology/{id}`（无尾斜杠，表示目录前缀），实际入口为 `geology/{id}/manifest.json`；`bbox` 为插值模型范围、`center_*` 为 `origin`；`schemeId` 只进参数/元数据，不访问任何配色表。重试覆盖 `geology/{id}` 前缀且旧多余文件不自动清理；`meta` 字段与产物口径见 [5.21](#521-build_geology_modelv19) 与契约 §5。
- `extrude_3dtiles` 的产物前缀由 `models/{targetDatasetId}` 决定；同一目标数据集重试/重跑会覆盖同前缀的 `tileset.json` 与 `tiles/*.b3dm`，旧的多余 b3dm（例如上一次分块更多）不会自动删除——需要严格控制分块数或由控制面/运维清理旧对象。它不改源矢量表/源数据集；派生目标的 `source_dataset_id` 由控制面创建时写入。`extrude_3dtiles` 目标数据集的重试仍受控制面 `retry_count` 语义影响（见 14.3/17.10）。
- 服务不提供数据/对象删除接口；`S3Storage` 不暴露通用 `delete_object`/`list_objects`（仅集成测试用 boto3 直接清理自己的唯一 Key）。清理 `gis-cog`/`gis-terrain`/`gis-models`/`gis-raw` 与重力桶（默认 cog）旧对象、`gis_data.layer_*` 旧表、`gis_core.gis_jobs` 历史数据、`gis_core.gis_outbox`/`gis_core.gis_layers` 与 V3 迁移后的旧 `public` 表由控制面/运维策略负责；Worker 不访问/维护 `public`、`gis_core.gis_outbox`、`gis_core.gis_layers`。
- `S3_UPLOAD_CONCURRENCY` 只作用于目录批量上传；COG 单文件上传、下载、GDAL 子进程并发由 `WORKER_CONCURRENCY`、`GDAL_NUM_THREADS` 等另行控制。调高并发前确认 boto3 连接池（`max_pool_connections=max(10, worker_concurrency*2)`）与网络/S3 限流。
- `gis-styles` 不参与 Worker 任何代码路径；新增算子也不要为“样式”访问它。桶与权限契约见 9.7。

---

## 17. 故障排查 FAQ

### 17.1 启动即退出 / `config.invalid`

- 现象：容器反复重启/退出码 2，日志 `event="config.invalid"`，`errors` 指出字段。
- 处理：按 `errors[].field` 检查对应环境变量：常见为缺少 `DB_PASSWORD`、`S3_ENDPOINT_URL`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`；`S3_ENDPOINT_URL` 无 `http(s)://`；`LEASE_TTL_SECONDS` 小于 `2×HEARTBEAT_INTERVAL_SECONDS`；`QUEUE_BACKEND=rabbitmq` 但 `RABBITMQ_PASSWORD` 为空/未设；`DB_POOL_MAX_SIZE < DB_POOL_MIN_SIZE`；`WORKER_QUEUES` 含非法值；`LOG_LEVEL` 非法；`RABBITMQ_BUSY_RETRY_MAX_SECONDS < RABBITMQ_BUSY_RETRY_SECONDS`。
- K8s 中若 Pod `CreateContainerConfigError`：`Secret gis-processor-secrets` 不存在或缺键；`kubectl -n gis-system describe pod` 看事件；按 13.5 创建 Secret。配置值错误导致 CrashLoop 时看 `kubectl logs --previous`。
- 日志不会打印密钥值；不要把完整环境变量贴进工单。

### 17.2 数据库表/列不存在、schema 不匹配

- 现象：`/readyz` 可能 200，但 `job.claim_failed`/`pg_poller.claim_failed` 日志反复出现 `RepositoryError: gis_core.gis_datasets ...`；RabbitMQ 消息反复重投并最终进 DLQ（delivery_limit），PG 任务一直 pending/running 不变。若 `gis_core.gis_jobs` 缺 V2 列，则在抢占/读取 SQL 处报列不存在（可能是 `psycopg` 数据库错误而非 `RepositoryError`），同样导致重试/堆积。
- 原因：未完成控制面 V1–V8（当前控制面已至 V11）Flyway 迁移（业务表仍在 `public` 或没有 `gis_core.gis_datasets`）、连错库/用户、库中仍是与当前实现不兼容的旧 `gis_core` 布局，或 `gis_core.gis_jobs` 缺 V2 `started_at`/`finished_at`/`idempotency_key`；也可能缺 `cog_key/artifact_key`（任何写成品 Key 的算子回写时报错，不只是 `build_cog`）。Worker **不读取 `public.gis_*`**，`search_path` 也不影响它（schema 名硬编码为 `gis_core`/`gis_data`）；不要把“表不在 `public`”当作问题。
- 处理：用 8.3 的 SQL 确认三层 Schema（业务表应在 `gis_core`，`public.gis_jobs/gis_datasets` 应为 `NULL`）、表列与 V2 job 列；执行/对齐 `gis-console-server` 的 Flyway `V1`–`V11`（类别相关至少到 V8：`gravity_field` 类别需 V6，V7 将 `three_model` 合并进 `model_3d`、资产类别为五类，V8 新增 `geology` 第六类与地质模型存储；V9/V10 为控制面文件夹/API Key 迁移）；确认 `DB_NAME`、`DB_USER`、`DB_HOST`；确认 `gis_core`、`gis_data` 与 PostGIS 存在；`gis_core.gis_datasets` 只能有两种受支持布局之一，`gis_core.gis_jobs` 必须含 V2 列；修复后**重启 Worker**（清布局缓存）并清理 DLQ 中因该错误堆积的消息。不要对既有库执行旧 `init.sql`；也不要手工把 `public` 表搬到 `gis_core` 来代替控制面迁移（会把 V2/V3 索引/约束/类型遗留问题带入）。
- 注意 Worker 不建表、不迁移、不自动改列名、不读取 `public`，也不要期待重启自动修复 schema；`gis_core` 中的旧契约表（仅 `data_type/cog_key`）可运行，但推荐统一目录布局。
- **旧表没有 `center_*` 列**不是错误：`probe`（地形/3D）、`build_terrain`、`package_3dtiles` 的 `center_*` 会被跳过（不写库、不写 `meta_json`），`bbox`/成品 Key 等其它字段正常写入；`build_terrain` 的 `layer.json` 仍带 `center`。需要中心点列请迁移加列并重启 Worker。若在旧表上看到 `terrain/{id}`/`models/{id}/tileset.json` 写进 `cog_key` 列，这是旧布局唯一的成品列，属预期行为。

### 17.3 S3 / RustFS 桶、凭证、raw 对象

- 启动阶段 `/readyz` 503 且日志 `service.dependencies_not_ready`：`S3Storage.ensure_buckets()` 的 `HeadBucket`/`CreateBucket` 失败。检查 `S3_ENDPOINT_URL`（含 scheme、容器内不能写 `127.0.0.1` 除非同容器）、`S3_ACCESS_KEY/S3_SECRET_KEY`、`S3_REGION`、`S3_PATH_STYLE`（RustFS/MinIO 用 true）；确认**受管桶**（`S3_RAW_BUCKET`/`S3_COG_BUCKET`/`S3_TERRAIN_BUCKET`/`S3_MODELS_BUCKET` + `S3_GRAVITY_BUCKET`；默认重力桶复用 `gis-cog`，去重后 4 个物理桶；覆盖时为 5 个）存在，或凭据有 `CreateBucket` 权限（可预建）。`gis-styles` 不参与启动检查，缺它不会导致 503。
- Worker 已 ready 但任务失败：`从 gis-raw 下载原始对象失败` / `NoSuchKey` / `AccessDenied`。常见原因：
  - 控制面 `STORAGE_TYPE=local`（默认），`raw_key` 对象不在 RustFS；改 `STORAGE_TYPE=s3` 并统一 `S3_ENDPOINT`/密钥/桶，或把对象同步到 `gis-raw`（见 11.1）。
  - 控制面与 Worker 的端点/桶/凭据不一致，或 `raw_key` 带前导 `/`/URL 等非法格式（会被 Key 校验直接拒绝，日志有原因）。
  - 对象在别的桶/前缀；确认 `raw_key` 与 `S3_RAW_BUCKET`。
- `build_cog`/`reproject` 影像上传失败：`上传 COG 到 gis-cog 失败`；检查 `S3_COG_BUCKET` 存在/写权限、`S3_READ_TIMEOUT_SECONDS`（大文件上传慢）、磁盘/网络。`ingest_gravity_field` 上传失败检查 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）写权限、帧数量/大小；`ingest_three_model` 上传失败检查 `S3_MODELS_BUCKET` 的 `three/{id}` 写权限、ZIP 解包文件数与大小。上传失败会重试；重试成功会覆盖 `cog/{id}.tif`。S3 错误消息会带错误码；注意不要打印密钥。
- 地形/3D 上传失败：`上传地形瓦片到 gis-terrain 失败`、`上传 3D Tiles 到 gis-models 失败` 或 `地形目录上传结果不完整或目标不一致` / `上传返回的文件数与预期不一致` 等。检查对应桶存在/写权限、`S3_UPLOAD_CONCURRENCY` 是否过高导致超时/限流、`S3_READ_TIMEOUT_SECONDS`、磁盘空间（上传前需先生成全部文件）、`MAX_TERRAIN_TILES`/`MAX_TERRAIN_ZOOM`、`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`；重试会覆盖同前缀/同 Key。`clip` 栅格上传使用 `上传 COG 到 gis-cog 失败`。
- `gis-styles`：Worker 没有该桶的配置与权限，任何“`gis-styles` 不存在/无权限”均不应由 Worker 报出；若在 Worker 日志看到，检查是否使用了被篡改的镜像/配置或自定义扩展。`gis-styles` 缺失不影响 Worker，但会影响出图面的样式加载，应由控制面/运维预创建。

### 17.4 找不到 GDAL

- 现象：任务失败/重试，`error_message` 含 `GdalNotFoundError: PATH 中找不到 gdalinfo；请确认镜像已安装 GDAL 或设置 GDAL_BIN_DIR` 或 `在 GDAL_BIN_DIR=... 下找不到 gdalinfo.exe`。
- 处理：容器镜像自带 `/usr/bin` 下 GDAL 3.10.2，确认没有覆盖 `PATH`/`GDAL_BIN_DIR`；本地 Windows 设置 `GDAL_BIN_DIR` 指向含 `gdalinfo.exe`、`ogrinfo.exe`、`ogr2ogr.exe`、`gdalwarp.exe`、`gdal_translate.exe` 的目录（源码测试还需 `gdal_create.exe`）。若设了 `GDAL_BIN_DIR`，不会回退到 PATH；设为空字符串等价未设置。检查文件可执行权限与路径中空格（代码用 argv 直接启动，无需手工加引号）。`contour` 还需 `gdal_contour`、`reproject` 还需 `ogr2ogr`/`gdalwarp`/`gdal_translate`；v1.5/v1.6 本地测试需这些工具可用。测试环境设 `GIS_TEST_GDAL_BIN_DIR`。

### 17.5 RabbitMQ 报 `PRECONDITION_FAILED`

- 现象：Worker 日志 `rabbitmq.connection_error` / `PRECONDITION_FAILED - inequivalent arg ... for queue 'gis.jobs.light'`，消费者反复重连；`/readyz` 可能仍 200（就绪不检查 RabbitMQ），队列无消费者。
- 原因：同名队列已存在但属性不同：例如旧版本声明的是 classic 队列、缺少/不同的 `x-dead-letter-*`、`x-delivery-limit` 不是 10000、或 durable 不一致。Worker 声明参数见 6.3（`declare_topology`），控制面/其他工具若也声明同名队列必须完全一致；Worker 每次连接会声明三个队列，若其中一个不兼容则整个连接声明都失败，可能影响全部队列消费。
- 处理：先确认队列中是否有业务消息（`rabbitmqctl list_queues name messages consumers`/管理台）；**不要在有积压时直接删除重建**。若可停止发布并迁移：停控制面发布/Worker → 消费或备份队列中消息 → `rabbitmqctl delete_queue gis.jobs.light`（或管理台删除）→ 重新启动 Worker（自动声明正确拓扑）→ 重新发布未处理任务的消息（或由控制面重新投递/重试）。若参数不一致来自其他消费者/管理脚本，修正那些声明方。也可 `rabbitmqctl list_queues name type arguments` 核对实际参数。
- 注意：更改 `_DELIVERY_LIMIT` 或 DLX 配置后必须重建已存在的队列；仅重启 Worker 不会修改已存在队列的属性。

### 17.6 任务目录权限 / `emptyDir` / 磁盘不足

- 现象：`PermissionError`、`Read-only file system`、`No space left on device`/`ENOSPC`、`job.cleanup_failed`；任务反复失败。
- 检查：`WORK_DIR` 是否在可写挂载内且进程用户（UID 10001）可写；K8s 是否挂载了 `/app/work` emptyDir 且 `fsGroup: 10001`；是否误把 `WORK_DIR` 指到只读根文件系统路径（`readOnlyRootFilesystem: true` 下只有 emptyDir/tmpfs 可写）。本地 Windows 检查目录权限/杀毒软件占用；Compose 检查 `WORK_TMPFS_SIZE`（默认 2g）是否足够，以及 `/tmp` 256m。
- 磁盘满：`MAX_EXTRACT_BYTES` 是 ZIP 解压限额，不是总配额；原始文件、解压内容、warp/ENVI 中间件、地形切片、3D 上传目录、COG 都会占 `/app/work`。`MAX_TERRAIN_TILES` 限制瓦片数量，不限制字节数；`build_terrain` 需同时容纳 DEM、`warped_3857.tif`/`dem.bin` 与全部瓦片，3D 包需容纳解压后的全部文件与生成物。调大 heavy 的 `work` `sizeLimit`（并确保节点 ephemeral storage 足够），清理残留 `job_*`（正常应自动删除；若进程被强杀可能有残留，下次同 ID 重试会清，其他 ID 需按目录时间人工确认后删除）。不要直接清空正在运行任务的 `job_*`。
- 卷大小限制：K8s emptyDir 的 `sizeLimit` 是否强制取决于运行时/文件系统；达到限制时 Pod 可能被驱逐或写入失败，用 `kubectl describe node`/事件确认。Compose tmpfs 满时同样会 ENOSPC。

### 17.7 页面 503 / `/readyz` 503 / 监控抓不到

- **浏览器页面 503**：本服务没有页面、也没有业务 HTTP。页面 503 应排查 `gis-console-web`/`gis-console-server`/网关/`gis-map-server`（或其数据库/Redis/后端）；Worker 只影响异步任务完成速度与任务状态，不会直接提供页面。任务长时间不完成可查 `gis_jobs` 与 Worker 日志/队列。
- **Worker `/readyz` 503**：
  - 启动后立即或依赖等待期间：检查 `service.dependencies_not_ready` 日志（DB ping 或受管 S3 桶失败；默认 4 个、重力桶覆盖时 5 个）；`/healthz` 仍为 200 说明进程存活、探针已起。数据库连接失败排查 `DB_*`、网络策略、DB TLS（`DB_SSLMODE` require vs 服务器未启用 TLS）；S3 见 17.3。依赖不可用时不会自行退出，按 `STARTUP_RETRY_SECONDS` 重试。`gis-styles` 不参与就绪检查。
  - 停机中：收到 SIGTERM 后 `/readyz` 立即 503 是预期；进程在宽限内完成在途任务后退出。
  - 启动后一直 200 但任务不跑：`/readyz` 不复查依赖也不检查 RabbitMQ/布局；见 14.4/8.4/17.5。
- **K8s 探针失败/重启**：检查 `startupProbe` 是否在 60s 内通过（`/healthz` 应很快可用；极慢节点可调大 `failureThreshold`）；检查是否误将 liveness 指到 `/readyz`；NetworkPolicy 若被 CNI 异常拦截 kubelet 探针（少见），按 13.6 放行节点；`kubectl describe pod` 看探针事件。
- **Prometheus 抓不到**：确认 `metrics` Service 的 endpoints 有 Pod IP（`kubectl -n gis-system get endpoints gis-processor-metrics`）；Pod 是否 Ready（Service 只选 Ready Pod；未 Ready 时 endpoints 为空）；NetworkPolicy 监控命名空间标签是否为 `kubernetes.io/metadata.name=monitoring`、Prometheus 是否在该命名空间；ServiceMonitor 的 `release` 标签是否被 Prometheus 选中/CRD 是否安装；注解抓取与 ServiceMonitor 是否重复/冲突；`kubectl exec` 进 Pod 访问 `http://127.0.0.1:9090/metrics` 验证进程本身；`up{job=...}` 与 Prometheus target 页面确认抓取错误（NetworkPolicy 拒绝通常显示 context deadline exceeded/connection refused）。
- **`kubectl port-forward` 失败**：可能是 NetworkPolicy/CNI 或本地端口占用；可换本地端口或 `kubectl exec` 验证。生产不建议为 9090 建 Ingress。

### 17.8 任务一直 `pending` / 卡在 `running` / 进度不动

见 [14.4](#144-任务卡住租约过期与恢复)。快速路径：

1. `SELECT id, dataset_id, job_type, queue, status, progress, retry_count, worker_id, lease_until, started_at, finished_at, idempotency_key, left(error_message,120) FROM gis_core.gis_jobs WHERE id=...;`
2. RabbitMQ：`list_queues` 看两个主队列 ready/unacked/consumers；管理台按 jobId 在 DLQ 中找；`gis_core.gis_outbox` 是否有 `pending/failed` 行（控制面 RabbitMQ 模式）；Worker 日志 `rabbitmq.connection_error`。确认 `WORKER_QUEUES` 覆盖该 `queue`，`QUEUE_BACKEND` 与控制面一致。
3. PG：确认 `QUEUE_BACKEND=postgres`、`WORKER_QUEUES` 覆盖、Worker 日志 `pg_poller.*`；检查 `retry_count >= MAX_RETRIES`（会被回收为 failed）。
4. `running`：看 `lease_until` 是否在更新、`worker_id` 对应 Pod 是否存活；过期行按 14.4 恢复。`pending` 且 `retry_count >= MAX_RETRIES`：按 14.3 重置/重发或等待 PG 回收器。
5. 进度只在检查点更新，不能单凭 progress 判断卡死；看心跳/租约与日志。

### 17.9 任务失败但不知道原因 / 重试耗尽

- 查 `gis_jobs.error_message`（最多 `ERROR_MESSAGE_MAX_LENGTH`，可能以 `GdalCommandError: ...`、`HandlerError: ...`、`StorageError: ...`、`UnknownJobTypeError: ...` 开头）、`gis_datasets.status/meta_json`，再用 `traceId`/`jobId` 查 Worker 日志（`job.attempt_error`、`gdal.command_failed`、`storage.*`、`job.failed_will_retry`、`job.failed_final`）。
- 常见：对象不存在/Key 非法（9.1）、GDAL 驱动不支持/文件损坏/缺 CRS、PostGIS 权限或 `gis_data` schema 缺失、磁盘满、ZIP 超限/非法、上传/回写失败、未注册的 `job_type`。按根因修复后按 14.3 重放；不要仅仅调大 `MAX_RETRIES` 或反复重试。新算子常见错误见 [17.12](#1712-新算子常见失败)。
- 旧错误可能被后续成功覆盖（`error_message` 清空）；以当前任务行和日志为准。

### 17.10 控制面点了重试但任务没动

- 当前控制面 `retry()` 会重置 `started_at`/`finished_at` 为 `NULL` 并更新 `traceId`，但**不清零 `retry_count`**；已耗尽任务会不满足 `retry_count < MAX_RETRIES`，见 [14.3](#143-重放失败任务)。按 14.3 先将 `retry_count` 置 0 再调用 retry。
- 另外检查：任务状态是否 `failed/canceled`（其他状态 retry 会拒绝）；RabbitMQ 模式 Outbox 是否成功投递（`gis_core.gis_outbox` 是否 `sent`、Worker 是否消费到）；PG 模式 Worker 是否运行且 `WORKER_QUEUES` 覆盖；`QUEUE_BACKEND` 是否匹配。
- 注意控制面 retry 不重置 `gis_datasets.status`；成功后 Worker 会写 ready，无需手工改。V2 时间字段的重置/重建语义见 [8.6](#86-v2-任务字段started_atfinished_at-与-idempotency_key)。

### 17.11 队列消息堆积 / Worker 不消费

- 查 `WORKER_QUEUES` 与消息所在 `queue` 是否对应（light 池只消费 light；heavy 池只消费 heavy；单机可设 `light,heavy`）。
- 查 Worker 连接：日志 `rabbitmq.consumer_started`（含 queues）与 `rabbitmq.connection_error`；`rabbitmqctl list_connections`/`list_consumers`；`list_queues` 的 consumers 是否 >0。`/readyz` 不反映 RabbitMQ 故障。
- 常见：凭据/vhost 不一致；同名队列参数不一致（17.5）；RabbitMQ 不可达/被 NetworkPolicy 拦截（检查出站 5672 与 DNS）；用户无 read/consume 权限；Worker 线程全部卡在长任务（`gis_jobs_in_progress` 与 heavy 副本数判断）；`prefetch_count=1` 下每消费者仅 1 条在途，吞吐不够需加副本/调整并发。
- 若只在 PG 模式，检查 `QUEUE_BACKEND` 与 `pg_poller.started` 日志，不要排查 RabbitMQ。
- 控制面 Outbox 堆积（RabbitMQ 模式）：查 `gis_core.gis_outbox.status='pending'` 与 `retry_count`；Outbox 投递器失败达到 5 次会标记 `failed`，需要按控制面运维流程重投（不在本服务范围）。

### 17.12 新算子常见失败

| 现象/错误 | 原因与处理 |
| --- | --- |
| `build_terrain` 参数 `format=quantized_mesh` → “当前镜像未集成 Quantized-Mesh 生成工具…当前仅支持 format=terrain_rgb” | 本算子不生成 Quantized-Mesh；改用 `terrain_rgb`（默认）或不传 `format`；若已有现成 Quantized-Mesh 预切片包，请用 `ingest_terrain_tiles` 入库。 |
| `build_terrain` 报 `minZoom`/`maxZoom` 非法、`minZoom=3 不能大于 maxZoom=2`、`minZoom ... 超过系统允许的最大层级 max_terrain_zoom`、`地形瓦片总数 ... 已超过上限 max_terrain_tiles` | 调整 `params_json`（0–22 整数、min≤max）或系统 `MAX_TERRAIN_ZOOM`/`MAX_TERRAIN_TILES`；`maxZoom` 超 `MAX_TERRAIN_ZOOM` 会自动钳制并 warning；仅 `minZoom` 一层超瓦片上限会失败。 |
| `build_terrain` 报“DEM 缺少 CRS…”“DEM 缺少有效的 WGS84 范围…”“geoTransform…无效”“DEM 不包含任何波段”或“重采样后没有有效高程像元” | DEM 必须有 CRS、WGS84 bbox、有效地理变换与至少一个含有效高程的波段；检查源文件、NoData（全部为 -32768/NaN/Inf 会被判无有效像元）、坐标定义；`probe` 地形分支还要求 EPSG 可解析。 |
| `build_terrain` 类别错误：“仅支持 category=terrain 的地形数据集” | 控制面/数据集的 `category` 不是 `terrain`；若为 `imagery` 请用 `build_cog`，若要地形请先以 `category=terrain` 建数据集并确认 `resolve_asset_kind`；不要仅靠 `data_type=raster` 在旧库上运行 `build_terrain`（旧库 `raster` 会被视为 `imagery`）。 |
| `package_3dtiles` 报“仅支持 .zip 3D Tiles 包、单 .glb 或单 .gltf”“ZIP 归档为空”“未找到根 tileset.json”“存在多个最浅层 tileset.json”“content.uri ... 外部 URL/绝对路径/路径穿越” | 检查 raw_key 后缀/内容与 ZIP 根结构（唯一最浅层 `tileset.json`）；修正外链/绝对路径/`..`/反斜杠/`?`/`#` 或改为包内相对文件；单 `.gltf` 外链需改 `.glb`/ZIP/`data:`。 |
| `package_3dtiles` 后 `center_*` 为 `0/0/0` 或 bbox 约 ±0.01° | 单模型未提供 `params_json` 定位，按设计使用默认原点；提供 `lng`/`lat`/`alt` 或 `bbox`（或使用带可用 `boundingVolume` 的 ZIP 包）。ZIP 无 `boundingVolume` 且无参数时 `bbox`/`center` 为 `null` 并写 warning，不是失败。 |
| `package_3dtiles` 的 sphere/box 位置略有偏差 | sphere 按等效球、box 按 8 角点近似换算 WGS84；以 `warnings` 和 `boundingMethod` 为准；需精确范围时请在控制面/上游计算或在 `params_json` 提供 bbox。 |
| `clip` 报“必须提供 bbox 或 geojson 之一”/“只能二选一”/bbox 越界/geojson 外部引用或类型非法/超过 1 MiB、深度 24、坐标 20 万、要素 1000 | 按 [5.7](#57-clip) 修正参数；GeoJSON 仅面、内联、无外部引用；掩膜/bbox 在 WGS84 下给出；超过限制需拆分/简化或改用 bbox。 |
| `clip` 后 `terrain` 数据集的 `artifact_key` 从 `terrain/{id}` 变成 `cog/{id}.tif`，地形瓦片未更新 | 当前行为：栅格裁剪（含 terrain）输出 COG 并覆盖成品 Key，旧地形对象留在桶中。需要地形瓦片请另行编排/扩展；不要假设 clip 会重切地形。 |
| `clip` 矢量读取到的不是最新 raw | 当 `gis_data.layer_{source_id}` 已存在时优先从 PostGIS 导出（`clipSource=postgis`），不会自动重导 raw；先 `ingest_vector` 更新表，或指定/清理源表。默认源是当前数据集；跨数据集用 `sourceDatasetId`。 |
| `buffer` 后再次执行发现范围变大/不像原始点 | `buffer` 原地叠加（已有表不重新导入 raw），重试/重复执行会继续缓冲；用 `ingest_vector` 重建表或从备份恢复；控制面重试前确认任务是否已部分完成。 |
| `buffer` 报距离/单位/segments 非法 | 距离必须 0 < d ≤ 100000 米；`unit` 只接受 `meters`/`meter`/`m`/`米`；三种距离写法互斥；`segments` 为 1–64 整数，默认 8。 |
| `extrude_3dtiles` 报 `targetDatasetId 必须与任务关联的派生数据集一致`、目标必须为 `model_3d`，或源必须是 `vector` | 必须通过控制面 `submit` 提交 `extrude_3dtiles`（源 dataset 为 `vector` 且 `ready`），由控制面预创建派生 `model_3d` 目标并注入 `sourceDatasetId`/`targetDatasetId`；不要手工把 `job.dataset_id` 指向源矢量或任意非派生数据集。检查 `params.sourceDatasetId` 源表已 ingest 成功、`targetDatasetId` 指向控制面创建的派生目标。 |
| `extrude_3dtiles` 报 `heightField` 缺失/非法/不存在于源表；`heightScale`/`defaultHeight`/`color` 非法；无面可挤出 | `heightField` 必填且为合法字段名并存在于源表（`baseHeightField` 可选；列不存在只 warning + 0）；`heightScale` 有限且 >0、`defaultHeight` 有限且 ≥0、`color` 为 `#RGB`/`#RRGGBB`；源表须含至少一个有效 Polygon/MultiPolygon（点/线/无效几何被跳过，全部无效则失败）。字段/参数在 Worker 中先校验，非法不会产生上传。 |
| `extrude_3dtiles` 高度/绝对高程与预期不一致、`baseHeightField` 回退、或高差/中心看起来异常 | `heightMin`/`heightMax` 是挤出高度（`(字段值)×heightScale`，负/空/非数值回退 `defaultHeight`），`baseHeightMin/Max` 是 base 值（缺列/空/非数值回退 0），`elevationMin/Max = base + 高度` 是绝对高程；`center_alt=(elevationMin+elevationMax)/2`。`origin`/`center_lng/lat` 取源数据集 bbox 中心（缺失回退元数据/要素 bbox）；局部 ENU 切平面在跨半球/大范围时有曲率失真，统一平顶无屋顶/坡度。base 列不存在仅 warning；`fallbackHeightCount`/`fallbackBaseCount` 反映逐要素回退数。 |
| `build_imagery_tiles` 报源/目标必须为 `imagery`、缺少可用 `artifact_key`/`raw_key`、`raw_key` 格式不受支持，或“回退 gdalwarp 需要生成 N 个瓦片，超过安全上限 4096” | 源/目标须为 `imagery` 且目标匹配派生数据集；源优先 `cog/...` artifact，失败回退 raw；raw 仅支持常见栅格（不支持 `.zip`/VRT）；本地无 `gdal2tiles` 时逐瓦片 `gdalwarp` 上限 4096，需改用含 `gdal2tiles` 的容器镜像或减小 `maxZoom` 范围（控制面/Worker 都校验 min/max 0–22、min≤max）。`meta.engine` 可用来确认本次走 `gdal2tiles` 还是 `gdalwarp`。 |
| `build_imagery_tiles` 生成的瓦片路径/对象数量与 bbox 预期不一致、JPEG 没有透明通道、重跑后旧瓦片还在 | 瓦片路径为 `gis-cog` 的 `tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`，范围按源 `bbox`（缺失才 `gdalinfo wgs84Extent`）计算而非自动收紧到实际影像范围；JPEG 不含 alpha；每次生成完整金字塔但不清理旧瓦片（上次范围更大时旧对象可能残留）；`tileCountByZoom`/`tilesPerZoom` 以字符串 zoom 为键。 |
| `convert_model_3d` 报 `draco=true 不受支持`、`targetFormat`/`upAxis`/`scale` 非法、源仅支持 `.glb/.gltf/.obj/.zip`，或模型解析/URI/ZIP 安全失败 | `draco=true` 明确拒绝（无 Draco 编码器），请设 `draco=false`；`targetFormat` 为 `glb/gltf/obj/3dtiles`，`upAxis` 仅 `Y/Z`（默认 Y），`scale` 为 >0 有限数；源 `raw_key` 仅 `.glb/.gltf/.obj/.zip`；ZIP/模型必须通过 `safe_extract_zip`、外部 URI/绝对路径/`..`/Draco/meshopt/非三角模式等校验；目标必须是 `model_3d` 派生数据集。 |
| `convert_model_3d` 输出 `3dtiles` 时没有按预期旋转/保留原包，或 `fileFormats`/`fileCount` 看不懂 | 非复制路径输出 3D Tiles 1.1 单模型（`tileset.json` + `model.glb`，`fileFormats=["glb"]`、`fileCount=2`），不应用源包 `root.transform`，会合并可解析瓦片；只有源为 3D Tiles ZIP、目标 `3dtiles`、`scale=1`、`upAxis` 缺省/Y 且源 `gltfUpAxis=Y` 才走原样复制（`copy=true`、`packagingMode=package_copy`，保留多瓦片/原 transforms，几何计数为 0、`fileFormats` 来自包检查）；纹理/UV/蒙皮/动画始终不保留。 |
| `reproject` 报 `targetSrid` 非法/超范围、源或目标类别不符、源表不存在，或影像 COG 布局/SRID 校验失败 | `targetSrid` 必须为严格整数 2000..100000（默认 4490，不接受字符串/浮点/bool）；源/目标必须同为 `vector` 或同为 `imagery`，目标须为控制面预创建派生数据集且 `sourceDatasetId != targetDatasetId`；矢量要求 `gis_data.layer_{sourceId}` 存在，影像源优先 `cog/...`、失败/缺失回退 raw（仅栅格白名单，拒绝 `.zip`/VRT）；最终 COG 必须为 `LAYOUT=COG` 且 SRID 等于目标（无法识别时 warning 按目标写），上传 Key 必须精确 `cog/{targetId}.tif`。 |
| `simplify` 报 tolerance/preserveTopology 非法、源表不存在、Repository 不支持，或 bbox 超出 WGS84 | `tolerance` 严格 int/float 非 bool、有限 >0（默认 0.0001）；`preserveTopology` 严格 bool（默认 true，null 非法）；仅 `vector` 源/目标；目标/源表名白名单；需要 Repository 实现 `simplify_vector_table()`；不重投影，源非 4326 只 warning，返回 bbox 由目标表元数据计算（可能非 WGS84）。 |
| `contour` 报 elevationField 非法/保留名、非 terrain、空等高线、导入后字段/要素数不符，或 bbox 异常 | `elevationField` 匹配 `^[A-Za-z_][A-Za-z0-9_]{0,63}$` 且不能是 `id`/`ID`/`ogc_fid`/`fid`/`geom`；源必须 `terrain` 且只读 `raw_key`（不是 terrain 瓦片 artifact）；空结果（常量 DEM/全 NoData/高程跨度 < interval）在导入前报错；GPKG 用于保留 DEM 原始 CRS（修复投影 DEM 被误当 WGS84 的 bug），导入后用 `-select` 只保留高程字段并排除 GPKG FID `fid`；`interval` 无上限。 |
| `ingest_three_model` 报类别不符（如 vector/gravity）、格式/入口/解析失败（FBX/STL/PLY/GLB）、材质/动画缺失，或 dataset bbox 为空 | V7 起接受 `category=model_3d` 或旧 `three_model`（其它类别拒绝；直接重任务，`job.dataset_id==dataset.id`）；仅接受 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`；ZIP 入口优先 `model.*`→浅层→`glb>gltf>obj>fbx>stl>ply`→路径，忽略隐藏/`__MACOSX`；FBX 仅 ASCII 7.x 与二进制 7000–10000（6000 拒绝）；STL 严格长度/语法，PLY 点云拒绝；Draco/meshopt/sparse/非三角拒绝；单 `.gltf` 仅 `data:`，ZIP 内可读根内相对 buffer/贴图；dataset `bbox`/`center_*` 按设计**不写**，局部三维 bbox 在 `meta.bbox`/`meta.modelBbox`、`boundsSpace` 为 `local-3d`；`meta.kind` 仍 `three_model`，V7 增 `modelFormat`（与 `sourceFormat` 同值）。 |
| `ingest_gravity_field` 报格式不明确、网格不规则、NetCDF4 缺失、全 NaN、GFC 无静态系数，或 manifest 字段/帧顺序不符 | ZIP 多格式按 `.nc/.nc4 > .tif/.tiff > .gfc/.shc > .csv > .json` 选一；同格式多文件仅 CSV/JSON 可合并多历元；`.nc4`/HDF5 需 `netCDF4`（缺失有明确中文错误）；只读根组/规则经纬网格；GFC/SHC 仅静态、默认 181×91、≤120 阶、`gfct/trnd/acos/asin` 忽略并 warning；GeoTIFF 需 CRS/geoTransform 且多波段=多历元；f32 小端/行主序/北→南/经度升序，`grid.rowOrder=north_to_south`；无预览 PNG。 |
| `ingest_imagery_tiles` 报非 `imagery`/非直接任务、`raw_key` 非 `.zip` 或非法，或“未找到形如 `{z}/{x}/{y}.{png/webp/jpg}`”“多个瓦片目录”“只能包含一种瓦片格式”“不支持的瓦片格式” | 必须由 `imagery` 上传数据集的 `.zip` 直接任务触发（`job.dataset_id==dataset.id`，`params_json` 被忽略）；检查包内唯一瓦片根目录、单格式 `png/webp/jpg`（`.jpeg` 不支持）、坐标 `z<=22` 且 `x/y<2^z`、文件非空；TMS 源自动转 XYZ 无需手工改包。 |
| `ingest_imagery_tiles` 报 `tilemapresource.xml`/`metadata.json` 非法、SRS 不受支持、bbox 非法，或 ZIP 安全/限额失败、上传校验失败 | XML 只接受 EPSG:3857/900913（或空），拒绝 `DOCTYPE`/`ENTITY`，元数据 ≤1 MiB；bbox 支持 WGS84 度或墨卡托米（按量级识别），`wgs84Bounds`/`bounds` 必须为合法 WGS84；纠结时可移除元数据让算子用瓦片反算 bbox、按 XYZ 处理；ZIP 受 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES` 约束；上传回执不一致会失败（已上传不回滚，重试覆盖 `tiles/{id}`）。注意 `meta.tileScheme` 记录**源包**方向，产物 `artifactTileScheme` 恒 `xyz`。 |
| `ingest_terrain_tiles` 报“缺少 layer.json”“多个 layer.json 候选”“所有瓦片文件必须位于同一目录且与 layer.json 同级”“未找到任何 `{z}/{x}/{y}.{ext}`” | 地形包必须含唯一 `layer.json` 且与全部瓦片同级（根目录或统一包裹目录）；瓦片须为 `{z}/{x}/{y}.{ext}` 规范十进制（不接受前导零）、`z<=22`、`x/y<2^z`、非空；不要把 `layer.json` 放在瓦片目录之外或混入多个候选。 |
| `ingest_terrain_tiles` 报 bounds/format/encoding 非法或矛盾、混用格式/扩展名，或 ZIP 安全/限额/上传校验失败 | `layer.json` 必须是 UTF-8 JSON 对象、≤1 MiB、`bounds` 必填合法（`west<east`、`south<north`、范围合法）；`format` 仅 `quantized-mesh*`/`terrain-rgb`/`mapbox-terrain-rgb` 别名，`encoding` 仅相应白名单，与实际 `.terrain`/`.png/.webp` 矛盾即报错；`.jpg/.jpeg/.gif` 拒绝，不得混用 `.terrain` 与 `.png/.webp` 或 `.png` 与 `.webp`；ZIP 受 `MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`；gzip `.terrain` 无需预处理，上传层会自动加 `Content-Encoding: gzip`；保持源 `y` 与 `layer.json.scheme`，不做 TMS 翻转。 |
| `build_geology_model` 报类别非 `geology`、`raw_key` 非 `.zip/.csv/.xlsx`、`srid` 缺失/不支持、表解析失败，或质检/插值/上传失败 | 必须为 `geology` 直接重任务（`job.dataset_id==dataset.id`，控制面显式提交并传必填 `srid`；支持列表见 5.21），上传时自动下发的 `probe` 不是建模任务；输入仅 `.zip/.csv/.xlsx`（双表 `collar.csv`+`strata.csv`、双 Sheet XLSX 或规范单表）；`hole_id` 唯一、分层外键/深度/层序合法、跨孔同层名称/岩性一致、至少 3 个非共线建模钻孔；`gridSize` 2..500、`bufferRatio` 0..1；`schemeId` 只透传、不访问配色表；输出写 `gis-models` 的 `geology/{id}`，重试覆盖同前缀。 |
| 新算子在旧契约库上成功但 `center_lng/lat/alt` 为空 / `terrain/{id}` 出现在 `cog_key` | 旧库没有 `center_*` 列且只有 `cog_key` 成品列；按 [8.1](#81-两种-schema-对比) 迁移补列、切到统一目录，或接受该兼容行为。 |

---

## 18. 相关文件

- v1.13 数据工坊（6 组 17 现行 + 6 废弃兼容）：[`handlers/toolbox_core.py`](src/gis_processor/handlers/toolbox_core.py)、[`handlers/toolbox_node.py`](src/gis_processor/handlers/toolbox_node.py)、[`handlers/toolbox_imagery.py`](src/gis_processor/handlers/toolbox_imagery.py)、[`handlers/toolbox_imagery_process.py`](src/gis_processor/handlers/toolbox_imagery_process.py)、[`handlers/toolbox_terrain_mosaic.py`](src/gis_processor/handlers/toolbox_terrain_mosaic.py)、[`handlers/toolbox_dem_contour.py`](src/gis_processor/handlers/toolbox_dem_contour.py)、[`handlers/toolbox_vector_simplify.py`](src/gis_processor/handlers/toolbox_vector_simplify.py)、[`handlers/toolbox_format_reproject.py`](src/gis_processor/handlers/toolbox_format_reproject.py)、[`handlers/toolbox_model_convert.py`](src/gis_processor/handlers/toolbox_model_convert.py)、[`handlers/toolbox_3dtiles_merge.py`](src/gis_processor/handlers/toolbox_3dtiles_merge.py)、[`handlers/toolbox_3dtiles_compress.py`](src/gis_processor/handlers/toolbox_3dtiles_compress.py)、v1.9 既有工具箱 handler（`toolbox_white_model.py`、`toolbox_model_to_3dtiles.py`、`toolbox_pointcloud.py`、`toolbox_osgb.py`、`toolbox_3dtiles_transform.py`、`toolbox_3dtiles_process.py`、`toolbox_tiles_package.py`、`toolbox_terrain_tiles.py`、`toolbox_vector_tiles.py`）、[`tools/toolbox-node/`](tools/toolbox-node/)、[`scripts/dev_worker_container.ps1`](scripts/dev_worker_container.ps1)、[`scripts/e2e_toolbox.py`](scripts/e2e_toolbox.py)、[`tests/test_toolbox_integration.py`](tests/test_toolbox_integration.py)、[`tests/test_toolbox_core.py`](tests/test_toolbox_core.py)、[`tests/test_toolbox_pg_integration.py`](tests/test_toolbox_pg_integration.py)
- 配置模板：[`.env.example`](.env.example)、[`config.py`](src/gis_processor/config.py)
- 入口与生命周期：[`main.py`](src/gis_processor/main.py)、[`worker.py`](src/gis_processor/worker.py)、[`queue/rabbitmq.py`](src/gis_processor/queue/rabbitmq.py)、[`queue/pg_poller.py`](src/gis_processor/queue/pg_poller.py)
- 算子与工具：[`handlers/probe.py`](src/gis_processor/handlers/probe.py)、[`handlers/ingest_vector.py`](src/gis_processor/handlers/ingest_vector.py)、[`handlers/build_cog.py`](src/gis_processor/handlers/build_cog.py)、[`handlers/build_imagery_tiles.py`](src/gis_processor/handlers/build_imagery_tiles.py)、[`handlers/ingest_imagery_tiles.py`](src/gis_processor/handlers/ingest_imagery_tiles.py)、[`handlers/build_terrain.py`](src/gis_processor/handlers/build_terrain.py)、[`handlers/ingest_terrain_tiles.py`](src/gis_processor/handlers/ingest_terrain_tiles.py)、[`handlers/terrain_tiles.py`](src/gis_processor/handlers/terrain_tiles.py)、[`handlers/model3d.py`](src/gis_processor/handlers/model3d.py)、[`handlers/package_3dtiles.py`](src/gis_processor/handlers/package_3dtiles.py)、[`handlers/extrude_3dtiles.py`](src/gis_processor/handlers/extrude_3dtiles.py)、[`handlers/extrude_mesh.py`](src/gis_processor/handlers/extrude_mesh.py)、[`handlers/convert_model_3d.py`](src/gis_processor/handlers/convert_model_3d.py)、[`handlers/model_convert_core.py`](src/gis_processor/handlers/model_convert_core.py)、[`handlers/reproject.py`](src/gis_processor/handlers/reproject.py)、[`handlers/simplify.py`](src/gis_processor/handlers/simplify.py)、[`handlers/contour.py`](src/gis_processor/handlers/contour.py)、[`handlers/ingest_three_model.py`](src/gis_processor/handlers/ingest_three_model.py)、[`handlers/three_model_core.py`](src/gis_processor/handlers/three_model_core.py)、[`handlers/ingest_gravity_field.py`](src/gis_processor/handlers/ingest_gravity_field.py)、[`handlers/gravity_field_core.py`](src/gis_processor/handlers/gravity_field_core.py)、[`handlers/build_geology_model.py`](src/gis_processor/handlers/build_geology_model.py)、[`handlers/geology_core.py`](src/gis_processor/handlers/geology_core.py)、[`handlers/geology_input.py`](src/gis_processor/handlers/geology_input.py)、[`handlers/geology_crs.py`](src/gis_processor/handlers/geology_crs.py)、[`handlers/geology_interp.py`](src/gis_processor/handlers/geology_interp.py)、[`handlers/geology_mesh.py`](src/gis_processor/handlers/geology_mesh.py)、[`handlers/clip.py`](src/gis_processor/handlers/clip.py)、[`handlers/buffer.py`](src/gis_processor/handlers/buffer.py)、[`handlers/gdal_utils.py`](src/gis_processor/handlers/gdal_utils.py)、[`handlers/common.py`](src/gis_processor/handlers/common.py)、[`handlers/base.py`](src/gis_processor/handlers/base.py)
- 数据与安全：[`db/repository.py`](src/gis_processor/db/repository.py)、[`storage/s3_client.py`](src/gis_processor/storage/s3_client.py)、[`security/archive.py`](src/gis_processor/security/archive.py)
- 部署：[`Dockerfile`](Dockerfile)、[`docker-compose.yml`](docker-compose.yml)、[`deploy/postgres/init.sql`](deploy/postgres/init.sql)、[`deploy/k8s/`](deploy/k8s/)
- 测试：[`tests/`](tests/)、[`tests/fixtures/schema.sql`](tests/fixtures/schema.sql)、[`tests/fixtures/schema_unified.sql`](tests/fixtures/schema_unified.sql)、[`tests/test_build_terrain.py`](tests/test_build_terrain.py)、[`tests/test_ingest_imagery_tiles.py`](tests/test_ingest_imagery_tiles.py)、[`tests/test_ingest_terrain_tiles.py`](tests/test_ingest_terrain_tiles.py)、[`tests/test_model3d_handlers.py`](tests/test_model3d_handlers.py)、[`tests/test_extrude_3dtiles.py`](tests/test_extrude_3dtiles.py)、[`tests/test_extrude_integration.py`](tests/test_extrude_integration.py)、[`tests/test_imagery_tiles.py`](tests/test_imagery_tiles.py)、[`tests/test_imagery_tiles_integration.py`](tests/test_imagery_tiles_integration.py)、[`tests/test_convert_model_3d.py`](tests/test_convert_model_3d.py)、[`tests/test_convert_model_3d_integration.py`](tests/test_convert_model_3d_integration.py)、[`tests/test_reproject.py`](tests/test_reproject.py)、[`tests/test_simplify.py`](tests/test_simplify.py)、[`tests/test_contour.py`](tests/test_contour.py)、[`tests/test_three_model.py`](tests/test_three_model.py)、[`tests/test_gravity_field.py`](tests/test_gravity_field.py)、[`tests/test_geology_model.py`](tests/test_geology_model.py)、[`tests/test_geology_input.py`](tests/test_geology_input.py)、[`tests/test_geology_crs.py`](tests/test_geology_crs.py)、[`tests/test_geology_interp.py`](tests/test_geology_interp.py)、[`tests/test_geology_mesh.py`](tests/test_geology_mesh.py)、[`tests/test_v15_integration.py`](tests/test_v15_integration.py)、[`tests/test_v16_integration.py`](tests/test_v16_integration.py)、[`tests/test_clip_buffer.py`](tests/test_clip_buffer.py)、[`tests/test_new_ops_integration.py`](tests/test_new_ops_integration.py)、[`tests/test_schema_v3_integration.py`](tests/test_schema_v3_integration.py)、[`tests/test_s3_rustfs_integration.py`](tests/test_s3_rustfs_integration.py)
- 任务契约与任务/归档：[`docs/开发任务与接口契约.md`](../../docs/contracts/processor.md)（主契约 **v1.13，2026-12-27**；V3 三层 Schema + V2 字段 + V11 工具箱字段，含 v1.8 预切片入库、v1.9 地质建模、v1.9 工具箱兼容、v1.12 数据工坊与 v1.13 影像工具收敛：6 组 17 现行 + 6 废弃兼容）、[`docs/TASKS.md`](../../docs/TASKS.md)（当前无未完成任务；v1.13 已归档）、[`docs/archive/2026-12-27-imagery-v113-completed.md`](../../docs/archive/processor/2026-12-27-imagery-v113-completed.md)（v1.13 数据工坊影像工具收敛与切片增强验收记录）、[`docs/archive/2026-12-27-workshop20-completed.md`](../../docs/archive/processor/2026-12-27-workshop20-completed.md)（v1.12 数据工坊验收记录，历史）、[`docs/archive/2026-12-27-completed.md`](../../docs/archive/processor/2026-12-27-completed.md)（v1.9 工具箱）、[`docs/archive/2026-12-26-completed.md`](../../docs/archive/processor/2026-12-26-completed.md)（v1.8）、[`docs/archive/2026-12-23-completed.md`](../../docs/archive/processor/2026-12-23-completed.md)（v1.9 地质建模）、[`docs/archive/2026-12-22-completed.md`](../../docs/archive/processor/2026-12-22-completed.md)（v1.5–v1.7）、[`docs/archive/2026-12-21-completed.md`](../../docs/archive/processor/2026-12-21-completed.md)（v1.4）、[`docs/archive/2026-12-20-completed.md`](../../docs/archive/processor/2026-12-20-completed.md)（v1.3）
