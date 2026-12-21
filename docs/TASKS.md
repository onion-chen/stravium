# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-21（v1.5）｜控制面基线：`gis-console-server`（`V1`–`V5__mvt_service_type.sql` + `reproject` / `simplify` / `contour`）  
> **规则**：本文件只保留当前未完成任务（目标 ≤ 120 行）。已完成任务验收后移入 `docs/archive/YYYY-MM-completed.md`。稳定契约见 [开发任务与接口契约.md](./开发任务与接口契约.md)。

## 1. 当前待办（v1.5 空间分析算子）

- [ ] **算子 `reproject`（坐标系重投影，重队列 `gis.jobs.heavy`）**：
  - 输入参数：`sourceDatasetId`、`targetDatasetId`、`targetSrid`（int，默认 `4490` CGCS2000，范围 `[2000, 100000]`）。
  - 支持 `vector`（`ogr2ogr -t_srs EPSG:{targetSrid}` 导入 `gis_data.layer_{targetDatasetId}`）与 `imagery`（`gdalwarp -t_srs EPSG:{targetSrid}` 生成新 COG 上传 `gis-cog`）；回写 `targetDatasetId` 的 `srid`/`bbox`/`status=ready`（或 `artifact_key`）。
  - 独立子进程执行、严禁透传 `/vsi*`，补齐单元测试与超时清理 `work_dir`。
- [ ] **算子 `simplify`（矢量抽稀简化，重队列 `gis.jobs.heavy`）**：
  - 输入参数：`sourceDatasetId`、`targetDatasetId`、`tolerance`（float > 0，默认 `0.0001`）、`preserveTopology`（bool，默认 `true`）。
  - 从 `gis_data.layer_{sourceDatasetId}` 只读提取，使用 PostGIS `ST_SimplifyPreserveTopology` / `ST_Simplify`（或 GDAL 子进程）生成 `gis_data.layer_{targetDatasetId}` 并建 GIST 索引，回写 `bbox`/`meta_json`/`status=ready`。
- [ ] **算子 `contour`（DEM 等高线提取，重队列 `gis.jobs.heavy`）**：
  - 输入参数：`sourceDatasetId`、`targetDatasetId`、`interval`（float > 0，默认 `50.0`）、`elevationField`（默认 `elevation`，严格字段名白名单 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`）。
  - 从源 `terrain` 下载 DEM 至 `work_dir`，子进程调用 `gdal_contour -a {elevationField} -i {interval}` 生成等高线矢量并导入 `gis_data.layer_{targetDatasetId}`，回写 `targetDatasetId`（`category=vector`、`bbox`/`meta_json`/`status=ready`）。

## 已完成（已归档，保留标题索引）

### 1. 新增算子：`extrude_3dtiles`（矢量面按属性高度挤出白模）

- [x] **已完成并验收（2026-12-20 晚）**：`extrude_3dtiles` 已注册（heavy 队列）；控制面预创建派生 `model_3d` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从源矢量表只读导出、纯 Python ENU/混合三角化/白模构建、生成 3D Tiles 1.0 `.b3dm`（内嵌 glTF 2.0 GLB）并上传 `gis-models`、回写派生目标；自动化测试与真实控制面 + Worker 联调通过。详见 [归档记录](./archive/2026-12-20-completed.md)。

### 2. 新增算子：`build_imagery_tiles`（影像静态 XYZ 瓦片金字塔切片）

- [x] **已完成并验收（2026-12-21 晚）**：已注册（默认 Registry **10 个算子**、`heavy` 队列）；控制面预创建派生 `imagery` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从源 `gis-cog` 的 `cog/...` artifact（失败/缺失回退 `gis-raw`）读取影像，容器内用 `gdal2tiles`（本地缺失时回退逐瓦片 `gdalwarp`）生成 Web Mercator XYZ 瓦片并上传 `gis-cog` 的 `tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`，回写 `artifact_key=tiles/{targetDatasetId}`、`bbox`、`meta_json`、`status=ready`；源数据集只读。自动化 **11 项** + integration **1 项**，真实镜像 live 通过；详见 [归档记录](./archive/2026-12-21-completed.md)。

### 3. 新增算子：`convert_model_3d`（三维模型格式转换）

- [x] **已完成并验收（2026-12-21 晚）**：已注册（`heavy` 队列）；控制面预创建派生 `model_3d` 目标并注入 `sourceDatasetId`/`targetDatasetId`；Worker 从 `gis-raw` 下载源模型（`.glb/.gltf/.obj/.zip`；ZIP 安全解包），纯标准库（无 GDAL/子进程）解析/转换，支持 `glb`/`gltf`/`obj`/`3dtiles`、`upAxis`（Y/Z）、`scale`，产物上传 `gis-models` 的 `models/{targetDatasetId}/model.{glb,gltf,obj}` 或 `tileset.json`（3D Tiles 1.1 单模型；满足条件时原样复制 3D Tiles ZIP 包）并回写目标；`draco=true` 明确拒绝（无 Draco 编码器）；源数据集只读。自动化 **120 项** + integration **4 项**，真实镜像 live 通过；详见 [归档记录](./archive/2026-12-21-completed.md)。
