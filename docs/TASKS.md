# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-22（v1.8）｜控制面基线：`gis-console-server`（Flyway `V1`–`V7` + `ingest_imagery_tiles` / `ingest_terrain_tiles` + `ingest_three_model` / `ingest_gravity_field` / `reproject` / `simplify` / `contour`）  
> **规则**：本文件只保留当前未完成任务（目标 ≤ 120 行）。已完成任务验收后移入 `docs/archive/YYYY-MM-completed.md`。稳定契约见 [开发任务与接口契约.md](./开发任务与接口契约.md)（仍 v1.2）。

## 1. 当前待办（v1.8 预切片 ZIP 入库算子）

控制面已支持上传 `imagery` / `terrain` 的 `.zip` 预切片瓦片包并自动分流至以下两个 `heavy` 队列算子（文案统一为「栅格数据」与「地形数据」）：

- [ ] **新增算子：`ingest_imagery_tiles`（预切片栅格瓦片 ZIP 入库，`heavy` 队列）**
  - 注册到默认 Registry（目标 17 个算子），直接重任务（`job.dataset_id = dataset.id`，忽略 `params_json` 额外参数）。
  - 安全解包 `gis-raw` 中的 `raw_key` ZIP（严格防 Zip Slip / Zip Bomb / 符号链接），自动兼容可选单层顶层目录包裹及 `tilemapresource.xml` / `metadata.json`。
  - 校验包含合法 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片文件，批量上传至 `gis-cog` 桶的 `tiles/{datasetId}/{z}/{x}/{y}.{ext}`（带准确 `Content-Type`）。
  - 回写同一数据集：`artifact_key = "tiles/{datasetId}"`、`srid = 3857`、`bbox`（优先读取元数据，缺失时按最小/最大瓦片行列反算 WGS84）、`meta_json`（含 `sourceType: "pre_tiled_zip"`、`tileFormat`、`tileScheme: "xyz"|"tms"`、`minZoom`、`maxZoom`、`tileCount`）与 `status = "ready"`。

- [ ] **新增算子：`ingest_terrain_tiles`（预切片地形瓦片 ZIP 入库，`heavy` 队列）**
  - 注册到默认 Registry，直接重任务（`job.dataset_id = dataset.id`）。
  - 安全解包 `gis-raw` 中的 `raw_key` ZIP（兼容可选单层顶层目录包裹）。
  - 校验含 `layer.json` + `{z}/{x}/{y}.terrain`（Quantized-Mesh，上传时检测 gzip magic bytes 并正确设置 `Content-Encoding: gzip` 与 `Content-Type: application/vnd.quantized-mesh`）或 Terrain-RGB `{z}/{x}/{y}.{png|webp}`。
  - 批量上传至 `gis-terrain` 桶的 `terrain/{datasetId}/...`，回写同一数据集：`artifact_key = "terrain/{datasetId}"`、`srid = 4326`、`bbox`（读取 `layer.json` 的 `bounds`）、`center_lng`/`center_lat`、`meta_json`（含 `sourceType: "pre_tiled_zip"`、`terrainFormat: "quantized-mesh"|"terrain-rgb"`、`minZoom`、`maxZoom`、`tileCount`）与 `status = "ready"`。

## 2. 已归档历史摘要

- 截至 2026-12-22 晚，v1.3–v1.7 共 **15 个算子** 已全部实现并验收归档（见 [docs/archive/2026-12-22-completed.md](./archive/2026-12-22-completed.md)）。

## 已完成（已归档，保留标题索引）

### 1. 新增算子：`extrude_3dtiles`（矢量面按属性高度挤出白模）

- [x] **已完成并验收（2026-12-20 晚）**：`extrude_3dtiles` 已注册（heavy 队列）；控制面预创建派生 `model_3d` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从源矢量表只读导出、纯 Python ENU/混合三角化/白模构建、生成 3D Tiles 1.0 `.b3dm`（内嵌 glTF 2.0 GLB）并上传 `gis-models`、回写派生目标；自动化测试与真实控制面 + Worker 联调通过。详见 [归档记录](./archive/2026-12-20-completed.md)。

### 2. 新增算子：`build_imagery_tiles`（影像静态 XYZ 瓦片金字塔切片）

- [x] **已完成并验收（2026-12-21 晚）**：已注册（当时默认 Registry **10 个算子**；当前 15 个）、`heavy` 队列；控制面预创建派生 `imagery` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从源 `gis-cog` 的 `cog/...` artifact（失败/缺失回退 `gis-raw`）读取影像，容器内用 `gdal2tiles`（本地缺失时回退逐瓦片 `gdalwarp`）生成 Web Mercator XYZ 瓦片并上传 `gis-cog` 的 `tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`，回写 `artifact_key=tiles/{targetDatasetId}`、`bbox`、`meta_json`、`status=ready`；源数据集只读。自动化 **11 项** + integration **1 项**，真实镜像 live 通过；详见 [归档记录](./archive/2026-12-21-completed.md)。

### 3. 新增算子：`convert_model_3d`（三维模型格式转换）

- [x] **已完成并验收（2026-12-21 晚）**：已注册（`heavy` 队列）；控制面预创建派生 `model_3d` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从 `gis-raw` 下载源模型（`.glb/.gltf/.obj/.zip`；ZIP 安全解包），纯标准库（无 GDAL/子进程）解析/转换，支持 `glb`/`gltf`/`obj`/`3dtiles`、`upAxis`（Y/Z）、`scale`，产物上传 `gis-models` 的 `models/{targetDatasetId}/model.{glb,gltf,obj}` 或 `tileset.json`（3D Tiles 1.1 单模型；满足条件时原样复制 3D Tiles ZIP 包）并回写目标；`draco=true` 明确拒绝（无 Draco 编码器）；源数据集只读。自动化 **120 项** + integration **4 项**，真实镜像 live 通过；详见 [归档记录](./archive/2026-12-21-completed.md)。

### 4. 新增算子：`reproject`（矢量/影像坐标系重投影，v1.5）

- [x] **已完成并验收（2026-12-22 晚）**：已注册（`heavy`）；控制面预创建同类别派生目标并注入 `sourceDatasetId`/`targetDatasetId`/`targetSrid`（默认 4490，严格 int 2000..100000）；vector 只读导出 4326 → `ogr2ogr -t_srs` 写 `gis_data.layer_{target}` 并回读 WGS84 bbox；imagery 优先源 COG（raw 回退）→ `gdalwarp` → COG → `cog/{target}.tif`；回写目标 `srid`/bbox/meta（矢量 `table_name`，影像 `artifact_key`）；源只读。自动化 **56 项** + integration（与 simplify/contour 共 5 项）；live job 141/142 通过；详见 [归档记录](./archive/2026-12-22-completed.md)。

### 5. 新增算子：`simplify`（矢量抽稀简化，v1.5）

- [x] **已完成并验收（2026-12-22 晚）**：已注册（`heavy`）；仅 `vector` 源/目标；`tolerance`（默认 0.0001，有限 >0）与 `preserveTopology`（默认 true）严格校验；通过 `PostgresRepository.simplify_vector_table()` 调用 `ST_SimplifyPreserveTopology`/`ST_Simplify` 生成 `gis_data.layer_{target}`（属性复制、通用 `geometry`、GIST 索引；目标已存在 DROP 重建）；回写 `table_name`/`srid=4326`/WGS84 bbox/meta；源表只读、无对象存储。自动化 **136 项** + integration 2 项；live job 143（顶点 1147→1014）；详见 [归档记录](./archive/2026-12-22-completed.md)。

### 6. 新增算子：`contour`（DEM 等高线提取，v1.5）

- [x] **已完成并验收（2026-12-22 晚）**：已注册（`heavy`）；仅源 `terrain`（只读 `raw_key` DEM，ZIP 安全解包）→ 派生 `vector` 目标；`interval`（默认 50.0，>0 有限）与 `elevationField`（默认 elevation，严格白名单/保留名拒绝）校验；**`gdal_contour -of GPKG` 保留原始 CRS** → `ogrinfo` 校验 → `ogr2ogr -t_srs EPSG:4326 -select <field>` 导入（过滤 GPKG FID `fid`）；空等高线在导入前报错；回写 `table_name`/`srid=4326`/WGS84 bbox/meta；源只读。自动化 **110 项** + integration 1 项；live job 144（29905 条，投影 DEM 修复后 bbox 正确）；详见 [归档记录](./archive/2026-12-22-completed.md)。

### 7. 新增算子：`ingest_three_model`（Three.js 单体模型入库，v1.6）

- [x] **已完成并验收（2026-12-22 晚）**：已注册（`heavy`，直接重任务，`job.dataset_id=dataset.id`，忽略 `params_json`）；解析 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`（ZIP 入口优先级、安全解包/资源保留），纯 stdlib 统计局部三维 bbox/网格/顶点/三角面/材质/动画（FBX ASCII 7.x + 二进制 7000–10000、STL、PLY）；**原字节不重写**上传 `gis-models` 的 `three/{id}/{entryFile}`（`artifact_key` 指向入口）；回写同一数据集（不写 dataset bbox/center）；自动化 **132 项** + integration 2 项；live job 145 通过；详见 [归档记录](./archive/2026-12-22-completed.md)。

### 8. 新增算子：`ingest_gravity_field`（重力数据入库，v1.6；V7 起文案「重力数据」）

- [x] **已完成并验收（2026-12-22 晚）**：已注册（`heavy`，直接重任务，默认 `S3_GRAVITY_BUCKET=gis-cog`）；解析 NetCDF classic/NC4、GeoTIFF 多波段、GFC/SHC 静态球谐、CSV/JSON 规则网格与 ZIP 多历元；输出 `gravity/{id}/manifest.json` + `gravity/{id}/frames/{index:04d}.f32`（小端 float32、北→南、行主序、经度升序；**无预览 PNG**）；回写同一数据集 `artifact_key`/`srid=4326`/WGS84 bbox/meta（不写 center）；自动化 **137 项** + integration 2 项；live job 146（2 历元 `.nc4`）通过；详见 [归档记录](./archive/2026-12-22-completed.md)。

### 9. v1.7：V7 类目收敛（`three_model` → `model_3d`）、`modelFormat` 与重力数据命名

- [x] **已完成并验收（2026-12-22 晚，V7 最终 live）**：控制面 `V7__merge_three_model_into_model_3d.sql` 将 `gis_datasets.category` 六类收敛为**五类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`（已有 `three_model` 行 UPDATE 为 `model_3d`），`gis_layers.service_type` 仍保留 `three_model`（`model_3d` 可按协议发 `3dtiles`/`three_model`），用户文案改为「重力数据」；`model_3d` 上传按 `rawKey` 后缀自动分流（独立模型 `.glb/.gltf/.obj/.fbx/.stl/.ply`→`ingest_three_model`，其它如 `.zip`/`.osgb`→`package_3dtiles`）；`ingest_three_model` 接受 `model_3d` 与旧 `three_model`（不再拒绝 `model_3d`），`meta` 增 `modelFormat`（`kind` 仍 `three_model`）；`package_3dtiles`/`extrude_3dtiles` 增 `modelFormat:"3dtiles"`、`convert_model_3d` 增 `modelFormat=targetFormat`；无新 env/依赖/artifact Key（仍 15 算子、60 env、`netCDF4`）。`test_three_model.py` **132** 项；默认 **1133/51**、真实依赖 **1182/2**、ruff **78 files**；V7 最终 live jobs **153–158** / datasets **122–127** / worker **`gis-processor-1-3fd9f179`**（含 `category=model_3d` GLB 入库 `modelFormat=glb`）通过。详见 [归档记录](./archive/2026-12-22-completed.md)。
