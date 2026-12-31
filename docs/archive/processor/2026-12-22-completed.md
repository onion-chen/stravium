# 已完成任务归档：2026-12-22

> 来源：`docs/TASKS.md`（v1.5 三项 + v1.6 两项 + v1.7 V7 类目收敛）｜状态：**全部完成并验收**（2026-12-22 晚，V7 最终代码/最终镜像）
> 控制面基线：`gis-console-server`（Flyway `V1`–`V7__merge_three_model_into_model_3d.sql` + `ingest_three_model` / `ingest_gravity_field` / `reproject` / `simplify` / `contour`）
> 主契约仍为 [`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.2**（V3 三层 Schema + V2 字段）；本文件只归档 v1.5/v1.6 增量，不修改主契约。
> 历史归档：[2026-12-21-completed.md](./2026-12-21-completed.md)（v1.4）、[2026-12-20-completed.md](./2026-12-20-completed.md)（v1.3，均未改动）。
> 关联说明：[`../../README.md`](../../README.md) 第 5.12–5.16 节（新算子）、15.5（v1.7 当前验收与 v1.6/v1.4/v1.3/v1.2 历史）、16（已知限制）；最终 Registry **15 个算子**（`probe` 1 个 light + 14 个 heavy）。
> **V7 时点说明**：`gis_datasets.category` 已由 V6 的六类收敛为**五类** `vector`/`imagery`/`terrain`/`model_3d`/`gravity_field`；`three_model` 仅保留为 `gis_layers.service_type` / 旧行兼容 / 单体模型 `meta.kind`，不再是 dataset category。下文第 4 节（v1.6 `ingest_three_model`）中的 `category=three_model` 描述为 **V6 时点**；V7 最终行为见第 6 节。

## 1. 新增算子：`reproject`（坐标系重投影，v1.5）

任务状态：**已完成并验收**。原 `docs/TASKS.md` v1.5 第 2 节条目均已实现并标记 `[x]`。

### 1.1 原任务要点与落地（[x]）

- [x] **队列与重任务/参数**：注册 `JobType.REPROJECT="reproject"` 与 `ReprojectHandler`；heavy 队列；控制面 `ALLOWED_JOB_TYPES` 已加入并 `routeQueue` 走 heavy；支持 `sourceDatasetId`/`targetDatasetId`（正整数，目标=派生目标且 `source != target`）、`targetSrid`（int，默认 `4490` CGCS2000，范围 `[2000,100000]`，严格 int，`null`/缺省取默认）；`outputName`/额外键忽略。
- [x] **vector**：源表 `gis_data.layer_{sourceId}` 只读导出为 EPSG:4326 GeoJSON（`ogr2ogr -t_srs EPSG:4326`），再 `ogr2ogr -f PostgreSQL -t_srs EPSG:{targetSrid} -nlt GEOMETRY -nln gis_data.layer_{targetId} -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -overwrite` 导入；目标表 SRID=targetSrid；为回写 WGS84 `bbox`，再将目标表只读导出 4326 并用 `ogrinfo` 取 extent；失败回退：目标表元数据（仅当 SRID=4326）→源 bbox→`null`+warning；源表只读。回写 `DatasetUpdate(status=ready, table_name, srid=targetSrid, bbox=WGS84, meta_json)`，**无 artifact**；meta `kind=vector,generator=reproject,reprojected=true,sourceDatasetId,targetDatasetId,sourceSrid,targetSrid,featureCount,fields,sourceTable,targetTable`，可选 `geometryType/bboxWgs84/warnings`。
- [x] **imagery**：优先源 `cog/...` `download_cog`，失败/缺失回退 `source.raw_key`（栅格白名单；拒绝 `.zip/.vrt/.glb`）；`gdalwarp -overwrite -t_srs EPSG:{targetSrid} -of GTiff` → `gdal_translate -of COG`（同 `build_cog` COG 选项）→ 校验 `IMAGE_STRUCTURE.LAYOUT=COG` 与最终 SRID → `upload_cog` 上传 `cog/{targetId}.tif`（双向写 `cog_key`/`artifact_key`）→ 回写 `srid=targetSrid`、WGS84 bbox（`summarize_raster`；缺失回退源 bbox+warning）、meta（`kind=imagery,generator=reproject,reprojected=true,sourceDatasetId,targetDatasetId,sourceSrid,targetSrid,width,height,bandCount,bands,driver,cogKey,artifactKey,sourceKey,sourceFrom,bboxWgs84?,warnings?`）；源只读。
- [x] **独立子进程、安全与测试**：所有 GDAL/OGR 调用走 `ctx.run_gdal` 独立 argv 子进程（无 shell、无 `/vsi*`、`PGPASSWORD` 仅环境变量、表名白名单、targetSrid 整数）；取消检查覆盖下载/导出/各命令/上传；`test_reproject.py` **56 项**；`test_v15_integration.py` 中 reproject vector/imagery **各 1 项**；真实镜像 live job 141/142 通过。
- [x] **限制**：vector 整表导出两次，O(表大小)；imagery raw 回退只支持栅格（不接受 ZIP/VRT）；`ogr2ogr -overwrite` 无跨命令事务；不写 `center_*`；无新环境变量/桶。详见 README [5.12](../../README.md#512-reproject) 与 16.1。

### 1.2 验收数字

- 单元：`test_reproject.py` **56 passed**（默认环境、真实 GDAL；含参数/命令/COG 校验/回退/回写/取消）。
- 集成：`test_v15_integration.py` **5 项**（reproject vector 1 + reproject imagery 1 + simplify 参数化 2 + contour 1；需 `GIS_TEST_UNIFIED_PG_DSN` + 真实 GDAL + FakeStorage）。

## 2. 新增算子：`simplify`（矢量抽稀简化，v1.5）

任务状态：**已完成并验收**。原 `docs/TASKS.md` v1.5 第 3 节条目均已实现并标记 `[x]`。

### 2.1 原任务要点与落地（[x]）

- [x] **队列与参数**：注册 `JobType.SIMPLIFY="simplify"` 与 `SimplifyHandler`；heavy 队列；`sourceDatasetId`/`targetDatasetId` 正整数且目标匹配；`tolerance` 严格 int/float（非 bool）、有限 >0、默认 `0.0001`（WGS84 度）；`preserveTopology` 严格 bool、默认 `true`；`outputName`/额外键忽略；非法参数在访问数据库前失败。
- [x] **处理**：仅 `vector` 源/目标；校验源表存在；调用共享 `PostgresRepository.simplify_vector_table(source_table, target_table, tolerance=..., preserve_topology=...)`：`ST_SimplifyPreserveTopology(geom, %s)` / `ST_Simplify(geom, %s)`（tolerance 为绑定参数）生成 `gis_data.layer_{targetId}`（全部属性列复制、几何统一为 `geometry`、GIST 索引；`DROP TABLE IF EXISTS target CASCADE` 后重建；源表只读）。原任务中“或 GDAL 子进程”未采用，实际为纯 PostGIS SQL。
- [x] **回写**：`DatasetUpdate(status=ready, table_name, srid=4326, bbox=<目标表元数据>, meta_json)`；meta `kind=vector,generator=simplify,sourceDatasetId,targetDatasetId,sourceTable,targetTable,tolerance,preserveTopology,method,featureCount,fields,bboxWgs84?,warnings?`；不写 artifact/center；源表/源数据集只读。
- [x] **测试与 GPKG 无关**：`test_simplify.py` **136 项**；`test_v15_integration.py` 中 simplify 参数化 **2 项**（`preserve_topology=True/False`）；live job 143 通过。
- [x] **限制**：non-4326 源不重投影（仅 warning，目标固定按 EPSG:4326 记录）；写后元数据读取失败/取消会保留已建目标表（重试 `DROP ... CASCADE` 重建）；`tolerance` 单位是源表坐标单位；不写 `center_*`；无新环境变量/桶。详见 README [5.13](../../README.md#513-simplify) 与 16.1。

### 2.2 验收数字

- 单元：`test_simplify.py` **136 passed**（默认环境；参数化 tolerance/preserveTopology、PostGIS 方法与 SQL 构造、属性复制/几何列/GIST/DROP 重建、non-4326 warning、取消/错误）。
- 集成：`test_v15_integration.py` 中 **2 项**（simplify 真实 PostGIS）。

## 3. 新增算子：`contour`（DEM 等高线提取，v1.5）

任务状态：**已完成并验收**。原 `docs/TASKS.md` v1.5 第 4 节条目均已实现并标记 `[x]`。

### 3.1 原任务要点与落地（[x]）

- [x] **队列与参数**：注册 `JobType.CONTOUR="contour"` 与 `ContourHandler`；heavy 队列；仅源 `terrain`、目标 `vector`；`interval` 严格 int/float（非 bool）、有限 >0、默认 `50.0`（`null`/缺省取默认）；`elevationField` 默认 `elevation`，trim 后按 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`，保留名 `id`/`ID`/`ogc_fid`/`fid`/`geom` 拒绝；`outputName`/额外键忽略；不重新检查源 `ready`。
- [x] **下载 DEM**：只读源 `raw_key`（明确拒绝 terrain 瓦片 artifact 被当作 DEM；缺失/非栅格后缀报错）；支持常见栅格（`common.RASTER_SUFFIXES` 基线 + `.j2k/.j2c/.bil/.nc4/.grib/.grib2/.grb`，含 `.vrt`）；`.zip` 经 `safe_extract_zip` 安全解包后定位 DEM；不读取 `terrain/{id}` 瓦片 artifact。
- [x] **`gdal_contour -a {elevationField} -i interval -of GPKG`**（输出 `scratch/contours.gpkg`；**GPKG 保留 DEM 原始 CRS**）→ `ogrinfo` 校验要素数/几何 → `ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nlt GEOMETRY -nln gis_data.layer_{targetId} -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -lco LAUNDER=NO -overwrite -select {elevationField}` 导入；过滤业务字段中的 `ogc_fid`/`fid`/`geom`（GPKG 源导入时 OGR FID 为 `fid`）；空等高线（常量 DEM/全 NoData/跨度 `< interval`）在导入前报 `HandlerError`；源只读。
- [x] **回写**：`DatasetUpdate(status=ready, table_name, srid=4326, bbox, meta_json)`；meta `kind=vector,generator=contour,sourceDatasetId,targetDatasetId,sourceKey,sourceFrom=raw,interval,elevationField,featureCount,fields,bboxWgs84?,geometryType?`；不写 artifact/center。
- [x] **真实 bug 修复（GPKG 保 CRS）**：首次 live 发现源 terrain 64 的 DEM 为自定义 Lambert 等积投影 WKT（无正确 EPSG；`gdalinfo` 末级 ID 9001 是误导）。原 `gdal_contour` 直接输出 GeoJSON 会丢 CRS，随后 `ogr2ogr -t_srs EPSG:4326` 误当 WGS84，导致目标表 bbox 成投影米制坐标。修复为 **`-of GPKG` 保留完整 CRS**，再 `ogr2ogr -t_srs EPSG:4326` 导入，并排除 GPKG OGR FID 列 `fid` 于业务字段；修复后 live 通过、自动化回归覆盖。
- [x] **测试与限制**：`test_contour.py` **110 项**；`test_v15_integration.py` 中 contour **1 项**；`interval` 无上限（过大→空结果报错，过小→海量要素/表膨胀）；仅 `LineString`/`MultiLineString` 正常；不生成空表；无 CRS DEM 的 bbox 不可靠/可能失败；不写 `center_*`；无新环境变量/桶。详见 README [5.14](../../README.md#514-contour) 与 16.1。

### 3.2 验收数字

- 单元：`test_contour.py` **110 passed**（默认环境；真实 `gdal_contour`/GPKG 样本；投影 DEM 回归、字段/FID/`LAUNDER`、空结果、取消/错误）。
- 集成：`test_v15_integration.py` 中 **1 项**（真实 DEM→GPKG→PostGIS）。

## 4. 新增算子：`ingest_three_model`（Three.js 单体模型入库，v1.6）

> **V6 时点记录**：当时 `three_model` 是独立 `category`；V7 已将其合并进 `model_3d`（`gis_layers.service_type` 仍保留 `three_model`，`meta.kind` 仍 `three_model`）。V7 最终行为（接受 `model_3d` + `modelFormat`）见第 6 节。

任务状态：**已完成并验收**。原 `docs/TASKS.md` v1.6 第 1 节条目均已实现并标记 `[x]`。

### 4.1 原任务要点与落地（[x]）

- [x] **队列/直接重任务**：注册 `JobType.INGEST_THREE_MODEL="ingest_three_model"` 与 `IngestThreeModelHandler`；heavy 队列；`job.dataset_id == dataset.id`，`category=three_model`（`resolve_asset_kind()` 已支持，并接受 `data_type` 兼容口径），**不创建派生目标**；`params_json` 完全忽略。
- [x] **输入/安全解包**：从 `gis-raw` 下载上传源数据集 `raw_key`；仅 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`；ZIP 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`，拒绝 Zip Slip/符号链接/加密或特殊成员/空归档），保留解包根内安全普通文件；入口选择：忽略隐藏/`__MACOSX`，优先 `model.*` → 浅层 → 格式优先级 `glb > gltf > obj > fbx > stl > ply` → 路径；`sourceFormat` 为入口实际格式，`entryFile` 为解包根内 POSIX 相对路径。
- [x] **解析/统计**：GLB/GLTF/OBJ 复用 `model_convert_core`（节点变换、材质、Draco/meshopt/sparse/非三角拒绝；单 `.gltf` 仅 `data:`；ZIP 内相对 buffer/贴图限根内）；新增纯 Python FBX（ASCII 7.x + binary 7000–10000，>7400/7500 64 位偏移与 zlib 数组；6000/旧版拒绝；不应用 Model/Deformer 变换；AnimationStack 名）、STL（binary 严格 `84+50n`/ASCII 严格语法；`vertexCount=3*triangles`）、PLY（ASCII/LE/BE；`vertex_indices` fan 三角化；点云拒绝）；统计 `vertexCount/triangleCount/meshCount/primitiveCount/materialCount/materials/materialNames/animations` 与局部 AABB。
- [x] **上传/产物**：将入口与相对资源按原相对路径暂存 `output/three/`，一次 `upload_directory(S3_MODELS_BUCKET, "three/{datasetId}", ...)` 上传；`artifact_key=three/{id}/{entryFile}`；原字节不重写；上传校验 bucket/prefix/file_count/Key 集合/总字节；`meta` 含 `kind=three_model,generator=ingest_three_model,datasetId,sourceFormat,entryFile,sourceKey,artifactKey,fileCount,totalBytes,fileFormats,bbox:{min,max},modelBbox,boundsSpace:"local-3d",upAxis:"Y",vertexCount,triangleCount,meshCount,primitiveCount,materialCount,materials:[{name,baseColor}],materialNames,animations,warnings?`；**不写 dataset `bbox`/`center_*`**（局部三维 bbox 只在 meta），不写 `srid`/`table_name`；回写同数据集 `artifact_key`/`status=ready`/`meta_json`。
- [x] **测试与限制**：`test_three_model.py` **132 项**；`test_v16_integration.py` 中 three_model **2 项**；不转换/不压缩/不切片/不写数据库表；STL/PLY 无材质（`materialCount=0`）；FBX 不解析几何缓存、不应用变换；单 `.gltf` 外部资源/单 `.obj` MTL 不在输入内；纯内存解析；上传失败/重试覆盖同前缀；无新环境变量/桶。详见 README [5.15](../../README.md#515-ingest_three_model) 与 16.1。

### 4.2 验收数字

- 单元：`test_three_model.py` **132 passed**（纯 stdlib、无需 GDAL；各格式解析/统计/入口选择/资源保留/错误/取消）。
- 集成：`test_v16_integration.py` 中 **2 项**（GLB 直接回写、ZIP 多资源路径保留）。

## 5. 新增算子：`ingest_gravity_field`（重力数据入库，v1.6；V7 起文案「重力数据」，`gravity_field` 编码不变）

任务状态：**已完成并验收**。原 `docs/TASKS.md` v1.6 第 2 节条目均已实现并标记 `[x]`；其中“可选预览图 `.png`”为可选需求，**本实现未生成预览 PNG**（前端直接消费 `.f32`），已在 README/TASKS 中明确。

### 5.1 原任务要点与落地（[x]）

- [x] **队列/直接重任务**：注册 `JobType.INGEST_GRAVITY_FIELD="ingest_gravity_field"` 与 `IngestGravityFieldHandler`；heavy 队列；`job.dataset_id == dataset.id`，`category=gravity_field`，不创建派生目标；`params_json` 忽略。
- [x] **输入/格式**：从 `gis-raw` 下载 `raw_key`；`.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip`；ZIP 安全解包，多格式优先级 `nc/nc4 > tif/tiff > gfc/shc > csv > json`（并存选一 + warning）；CSV/JSON 多文件可合并多历元，其余格式多文件报“不明确”；忽略隐藏/`__MACOSX`。
- [x] **解析**：NetCDF classic（CDF-1/2/5，纯 Python；任意轴序/record vars/`_FillValue`/`missing_value`/`valid_range`/`scale_factor`/`add_offset`/时间 since→ISO/2D 可分离坐标/额外维取 0 warning）；NetCDF-4/HDF5（`.nc4`，`netCDF4>=1.7,<2`，镜像 1.7.6 + numpy 2.5.5，缺失明确中文错误）；GeoTIFF（GDAL：`gdalinfo` 校验 geoTransform+CRS，EPSG:4326 北向上用 `gdal_translate -of ENVI -ot Float32`，否则 `gdalwarp -t_srs EPSG:4326 ... -r bilinear`；每波段一历元；bbox 输出栅格 `wgs84Extent`）；GFC/SHC 静态球谐（默认 181×91 全球 2° 网格、最大 120 阶、`Δg=GM/R² Σ_{l≥2}(l-1)(C̄cos mλ+S̄sin mλ)P̄_lm(sinφ)×1e5`→mGal；`gfct/trnd/acos/asin` 忽略 + warning，不合成时变；`norm` 支持 fully/unnormalized/schmidt 换算）；CSV（长表/矩阵/分隔符/注释元数据/多历元）；JSON 四结构；默认 `fieldType=quantity=gravity_anomaly`、`unit=mGal`。
- [x] **输出**：`gravity/{id}/manifest.json` + `frames/{index:04d}.f32`（小端 float32、行优先、北→南、经度升序；无预览 PNG）；一次 `upload_directory(settings.s3_gravity_bucket, "gravity/{id}", ...)`（`S3_GRAVITY_BUCKET` 默认 `gis-cog`）；`artifact_key=gravity/{id}/manifest.json`；manifest 含 `schemaVersion:"1.0"`、`kind`、`datasetId`、`generatedBy`、`sourceKey`、`sourceFormat`、`fieldType`、`quantity`、`unit`、`timeVarying`、`frameCount`、`framePattern`、`dataType`、`byteOrder`、`rowOrder/ordering/layout`、`lonOrder/columnOrder`、`rowMajor`、`grid`（width/height/bbox/lonMin/lonMax/latMin/latMax/rowOrder/ordering/layout/lonOrder/columnOrder/rowMajor/dataType/byteOrder/frameBytes/regular/spacing）、`bbox`、`valueRange:{min,max}`、`validCount`、`epochs[]`（index/file/time/label/valueRange/validCount/byteLength）、`artifactKey`，可选 `sourceContainer/sourceFile/metadata/warnings`；`timeVarying=len(epochs)>1`。
- [x] **回写**：`DatasetUpdate(status=ready, artifact_key=gravity/{id}/manifest.json, srid=4326, bbox=WGS84, meta_json)`；meta 为紧凑摘要（`kind=gravity_field,generator=ingest_gravity_field,schemaVersion,datasetId,fieldType,quantity,unit,timeVarying,frameCount,framePattern,dataType,byteOrder,rowOrder/ordering/layout,lonOrder/columnOrder,rowMajor,grid,bbox,valueRange,validCount,epochs[],artifactKey,sourceKey,sourceFormat,fileCount,totalBytes,fileFormats:["json","f32"]`，可选 sourceContainer/sourceFile/metadata/warnings）；**不写 `center_*`/`table_name`/`cog_key`**。
- [x] **测试与限制**：`test_gravity_field.py` **137 项**；`test_v16_integration.py` 中 gravity **2 项**；只读根组、非规则/非经纬网格拒绝；无 HDF5 纯 Python；GFC 仅静态；无预览图；`.nc4` 依赖 `netCDF4`；GeoTIFF 需 GDAL；全部帧在内存构建；上传失败/重试覆盖同前缀；`S3_GRAVITY_BUCKET` 可覆盖（默认与 COG 同桶）；无新物理桶。详见 README [5.16](../../README.md#516-ingest_gravity_field) 与 16.1。

### 5.2 验收数字

- 单元：`test_gravity_field.py` **137 passed**（默认环境；NetCDF classic/NC4、GeoTIFF、GFC/SHC、CSV/JSON/ZIP、帧编码/manifest/错误/取消）。
- 集成：`test_v16_integration.py` 中 **2 项**（`.nc4` 两历元时变、classic NetCDF 静态）。

## 6. v1.7（V7 统一类目 / `modelFormat` / 重力数据命名）

任务状态：**已完成并验收**（2026-12-22 晚，最终 V7 代码/最终镜像）。原 v1.7 TASKS 中 `ingest_three_model` 的恢复要点与 `ingest_gravity_field` 标题/内容均已完成并标记 `[x]`；V7 代码只改了 `ingest_three_model` 的类目兼容与 `modelFormat`（及 `package_3dtiles`/`extrude_3dtiles`/`convert_model_3d` 的 `modelFormat` 补齐），重力数据行为不变。

### 6.1 原任务要点与落地（[x]）

- [x] **`ingest_three_model`（重队列 `gis.jobs.heavy`，V7 统一归属 `category=model_3d`）**：V7 起资产类别 `three_model` 已合并进 `model_3d`：控制面按 `rawKey` 后缀自动分流（`.glb/.gltf/.obj/.fbx/.stl/.ply` → `ingest_three_model`；其余如 `.zip`/`.osgb` → `package_3dtiles`）；Worker 禁止再强校验 `category == 'three_model'`。已实现：`_ensure_dataset` 接受 `model_3d` 与旧 `three_model`（`category in {"model_3d","three_model"}` 或 `resolve_asset_kind` 命中其一），其它类别（vector/imagery/terrain/gravity_field）仍拒绝；任务契约仍 `job.dataset_id == dataset.id`、`params_json` 忽略；仍安全解包 `.glb/.gltf/.obj/.fbx/.stl/.ply/.zip`（防 Zip Slip、拒绝 `/vsi*`）并提取包围盒、网格/顶点/三角面/材质/动画列表；`meta` 新增 **`modelFormat`**（独立模型/ ZIP 内入口格式 `glb/gltf/obj/fbx/stl/ply`，与 `sourceFormat` 同值；`kind` 仍 `three_model`）；其余 meta/上传/artifact `three/{id}/{entryFile}`/不写 dataset bbox-center 不变。
- [x] **`ingest_gravity_field`（重队列 `gis.jobs.heavy`，V7 起资产名「重力数据」）**：恢复要点（V6 原文）：解析静态或时变重力数据（NetCDF `.nc/.nc4`、多波段 GeoTIFF `.tif`、球谐系数 `.gfc/.shc`、规则网格 `.csv/.json/.zip`）；按历元输出 `frames/{index:04d}.f32`（小端 Float32Array、北到南行优先）、可选预览 `.png` 与 `gravity/{datasetId}/manifest.json`（含 `schemaVersion`/`fieldType`/`quantity`/`unit`/`timeVarying`/`grid`/`valueRange`/`epochs[]`）上传 `S3_GRAVITY_BUCKET`（默认 `gis-cog`）；回写 `artifact_key=gravity/{datasetId}/manifest.json`、`bbox`、`meta_json`、`status=ready`。**V7 只改用户文案为「重力数据」（资产名仍 `gravity_field`），行为不变；可选预览 PNG 未生成（前端直接消费 `.f32`）。**
- [x] **V7 迁移与控制面路由**：`V7__merge_three_model_into_model_3d.sql` 将 `gis_datasets.category` 六类→**五类** `vector|imagery|terrain|model_3d|gravity_field`（已有 `three_model` 行 UPDATE 为 `model_3d`）；`gis_layers.service_type` 不变（`three_model` 仍可发布，`model_3d` 可按协议发 `3dtiles` 或 `three_model`）；用户文案改为「重力数据」（原称不再使用），资产名仍 `gravity_field`；`model_3d` 上传自动分流：独立模型后缀 `.glb/.gltf/.obj/.fbx/.stl/.ply` → `ingest_three_model`（直接重任务、同 dataset id），其它（如 `.zip`/`.osgb`）→ `package_3dtiles`。
- [x] **`modelFormat` 同步补齐**（供 V7 前端在 `model_3d` 内区分 3D Tiles 与单体模型）：`package_3dtiles` meta += `"modelFormat":"3dtiles"`；`extrude_3dtiles` meta += `"modelFormat":"3dtiles"`；`convert_model_3d` meta += `"modelFormat": result.target_format`（glb/gltf/obj/3dtiles）；`ingest_three_model` 如 6.1 第一条。无新 env/依赖/artifact Key 变更（仍 15 算子、60 env、`netCDF4` 依赖）。
- [x] **测试**：`tests/test_three_model.py` 仍 **132** 项（移除“model_3d 拒绝”参数一例 + 新增 `test_v7_model_3d_category_accepted_and_model_format_recorded`；`_assert_clean_success` 增 `modelFormat` 断言）；`tests/test_v16_integration.py` three_model 两项改为 `category=model_3d` + `raw/model_3d/...` 并断言 `modelFormat=glb`、dataset category=`model_3d`；`tests/fixtures/schema_unified.sql` category CHECK 改五类；相关单测/集成 **323 passed**（V7 子集）且最终门禁见 7.1。
- [x] **限制/边界**：`ingest_three_model` 仍只处理独立模型（不转换/不压缩/不切片、不写数据库表；FBX ASCII 7.x/二进制 7000–10000、STL/PLY 无材质、PLY 点云拒绝、Draco/meshopt 拒绝、纯内存解析等限制不变）；它接受 `model_3d`/旧 `three_model`，其它类别仍拒绝；`model_3d` 上传的 `.zip`（3D Tiles 包）不走 `ingest_three_model`，由控制面分流到 `package_3dtiles`（ZIP 内独立模型仍可由 `ingest_three_model` 处理）；`modelFormat` 仅写 meta，不改变实际字节/上传 Key；`gravity_field` 仅文案为「重力数据」，编码/产物/限制不变；前端 v1.7 独立 `/datasets/three_model` 移除、overview/Explore/Login 体验优化不在本仓库范围。

### 6.2 V7 最终 live（2026-12-22 晚，最终镜像 19:26）

- Worker **`gis-processor-1-3fd9f179`**，`/readyz=200`；启动日志 `jobTypes` 15 个（顺序同 7.1）；容器 `netCDF4 1.7.6` / `numpy 2.5.5`。控制面 V7 jar 19:14 启动并以 `deploy/.env` 的 S3 环境重启（PID 34188）；`/api/v1/ping` 200（console/gdal/mapnik online）。
- **jobs 153–158**（全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-3fd9f179`）：
  - **153 `reproject` vector**：源 40 → 目标 **122**；srid 3857；`gis_data.layer_122`；bbox `[-135.313414,-33.993584,129.956027,72.906506]`；meta generator=reproject,targetSrid=3857,featureCount=13；源表 13 要素未变。
  - **154 `reproject` imagery**：源 63 → 目标 **123**；srid 3857；`artifactKey=cog/123.tif`；bbox `[-117.641733,33.6652657,-117.3084371,33.9438337]`；meta generator=reproject,sourceFrom=cog,width=513,height=516,bandCount=1；`gis-cog/cog/123.tif` COG **202806 bytes**、`image/tiff`、ETag `"4c3f11c471bb5710a45d44fad532cc5d"`；源 63 未变。
  - **155 `simplify`**：源 40 → 目标 **124**；`gis_data.layer_124`；srid 4326；tolerance 0.01、preserveTopology true、method `ST_SimplifyPreserveTopology`、features 13；顶点 1147→1014；GIST 索引存在；bbox 同源；源未变。
  - **156 `contour`**：源 64 → 目标 **125**；`gis_data.layer_125`；srid 4326；interval 50、elevationField elevation、features **29905**、fields `["elevation"]`；elevation 0..250（含 0 线）、全部 LineString；WGS84 bbox `[-117.64173294976366,33.66496878975681,-117.30875423834799,33.943833641520754]`（GPKG 修复后）；源 64 未变。
  - **157 `ingest_three_model`（V7 核心验收）**：上传 GLB 时 `category=model_3d`（V7 控制面自动分流到 `ingest_three_model`）→ dataset **126**（category `model_3d`，raw `raw/model_3d/8c57c5365ac8410c8148671ac719d34a.glb`）；meta `kind=three_model,generator=ingest_three_model,sourceFormat=glb,modelFormat=glb,vertexCount=24,triangleCount=12,meshCount=1,materialCount=1,animations=[],bbox={min:[-1,-1,-1],max:[1,1,1]},fileCount=1,totalBytes=1868`；`artifactKey=three/126/8c57c5365ac8410c8148671ac719d34a.glb`；`gis-models` 对象 `model/gltf-binary`、字节=源；dataset bbox 保持 NULL；raw 未改。
  - **158 `ingest_gravity_field`**：上传 `.nc4`（2 历元）→ dataset **127**（category `gravity_field`，raw `raw/gravity_field/14bc132d6e394a71b854a78cdf33423d.nc4`）；meta `fieldType=gravity_anomaly,quantity=gravity_anomaly,unit=mGal,timeVarying=true,frameCount=2,grid=3×2,valueRange={min:1,max:16},sourceFormat=netcdf4,fileCount=3,totalBytes=2155`；`artifactKey=gravity/127/manifest.json`；bbox `[116,39,118,40]`、srid 4326；`gis-cog/gravity/127/{manifest.json,frames/0000.f32,frames/0001.f32}`；帧 24 bytes，顺序 `(4,5,6,1,2,3)`、`(14,15,16,11,12,13)`。
- **清理与保留**：V7 live 创建的 datasets **122–127**、jobs **153–158**、对应 outbox、`layer_122..125`、`cog/123.tif`、`three/126/*`、`gravity/127/*`、三/重力 raw 对象均已删除。保留既有 datasets **40,60,63,64,65,80**；jobs **64,106–109,124**；outbox **5**；`layer_40`/`layer_60`；`gis-raw` **5** 对象；`gis-models` 空；`gis-cog` 既有 `cog/63.tif`、`cog/65.tif` 与 `tiles/80/*`（当前约 1000 对象）；`gis-terrain` **18**；worker/backend 健康；源 40/63/64 未变。
- **运维注意（真实坑）**：V7 控制面 19:14 重启时一度未带 `deploy/.env` 的 `STORAGE_TYPE=s3`，上传落到控制面本地 `data/storage`，Worker 从 `gis-raw` 下载 404；以 `.env` 环境重启控制面（PID 34188）后上传入 RustFS，live 全通过。V7 最终服务健康：控制面 `/api/v1/ping` 200（console/gdal/mapnik online）、worker `/readyz` 200。
- **注**：V6 live（jobs 141–146 / worker `gis-processor-1-67448654` / 目标 101–106）已被本次 V7 live 取代，保留为 7.2 历史；早期 live 的投影 DEM GPKG 修复（见第 3 节）与测试脚本断言问题均已修正/清理。

## 7. 验收结果与验证命令

### 7.1 最终门禁（2026-12-22 晚，V7 最终代码）

- 默认 `pytest -q` = **1133 passed, 51 skipped**
- 真实依赖全量 `pytest -q`（`GIS_TEST_PG_DSN` + `GIS_TEST_UNIFIED_PG_DSN` + `GIS_TEST_RABBITMQ=1` + 真实 RustFS 三项）= **1182 passed, 2 skipped**（仅 Windows 符号链接权限 2 项）
- `ruff check .` = **All checks passed**；`ruff format --check .` = **78 files already formatted**
- 新增 unit 合计 **571**：`test_reproject.py` 56 + `test_simplify.py` 136 + `test_contour.py` 110 + `test_three_model.py` 132 + `test_gravity_field.py` 137
- 新增 integration 合计 **9**：`test_v15_integration.py` 5（reproject vector 1、reproject imagery 1、simplify 参数化 2、contour 1）+ `test_v16_integration.py` 4（three_model 2、gravity 2）
- 既有回归：`test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_imagery_tiles.py` 11、`test_imagery_tiles_integration.py` 1、`test_convert_model_3d.py` 120、`test_convert_model_3d_integration.py` 4、`test_new_ops_integration.py` 6（15 算子注册表 `test_default_registry_contains_all_fifteen_operators`）、`test_schema_v3_integration.py` 2
- `test_extrude_3dtiles.py` 中 `len(job_types())` 断言改为 **15**；Registry 顺序：`probe, ingest_vector, build_cog, build_imagery_tiles, build_terrain, package_3dtiles, extrude_3dtiles, convert_model_3d, ingest_three_model, ingest_gravity_field, reproject, simplify, contour, clip, buffer`。

```bash
# 默认测试（无需真实 PG/RabbitMQ/S3；GDAL 用例需可发现 GDAL；.nc4 用例需 netCDF4）
pytest -q

# v1.5 专项
pytest tests/test_reproject.py -q
pytest tests/test_simplify.py -q
pytest tests/test_contour.py -q

# v1.6 专项
pytest tests/test_three_model.py -q
pytest tests/test_gravity_field.py -q

# 真实 unified PostGIS 集成（库名需含 test；真实 GDAL）
#   GIS_TEST_UNIFIED_PG_DSN=postgresql://user:pass@host:5432/gis_processor_unified_test
pytest tests/test_v15_integration.py tests/test_v16_integration.py -q

# 质量门禁
ruff check .
ruff format --check .
```

### 7.2 历史 V6 live（2026-12-22 较早；jobs 141–146，已被 V7 153–158 取代）

- **V6 时点（历史；`three_model` 当时为独立类别，V7 已合并为 `model_3d`）**：最终 worker 镜像 19:01 重建、容器重启；Worker **`gis-processor-1-67448654`**，`/readyz=200`；启动日志 `jobTypes` 15 个（顺序见 7.1）；容器 `netCDF4 1.7.6` / `numpy 2.5.5`；控制面 `:8081` 正常。
- **v1.5（源数据集 40/63/64 只读）**：
  - **job 141 `reproject` vector**：源 40 → 目标 101；`succeeded`/`progress=100`；`srid=3857`；`table_name=gis_data.layer_101`；bbox `[-135.313414,-33.993584,129.956027,72.906506]`；meta `generator=reproject,targetSrid=3857,sourceSrid=4326,featureCount=13`；目标表 `ST_SRID=3857`、13 要素；源表 13 要素未变。
  - **job 142 `reproject` imagery**：源 63（`cog/63.tif`）→ 目标 102；`succeeded`/`progress=100`；`srid=3857`；`artifactKey=cog/102.tif`；bbox `[-117.641733,33.6652657,-117.3084371,33.9438337]`；meta `generator=reproject,sourceFrom=cog,width=513,height=516,bandCount=1,reprojected=true`；`gis-cog/cog/102.tif` 为 COG、**202806 bytes**、`Content-Type=image/tiff`、ETag `"4c3f11c471bb5710a45d44fad532cc5d"`；源 63 未变。
  - **job 143 `simplify`**：源 40 → 目标 103；`succeeded`/`progress=100`；`table_name=gis_data.layer_103`、`srid=4326`；`tolerance=0.01`、`preserveTopology=true`、`method=ST_SimplifyPreserveTopology`、`featureCount=13`；`ST_NPoints` 总和 **1147 → 1014**；GIST 索引存在；bbox 同源 WGS84；源表/源数据集未变。
  - **job 144 `contour`**：源 64（terrain，raw DEM）→ 目标 104；`succeeded`/`progress=100`；`table_name=gis_data.layer_104`、`srid=4326`；`interval=50`、`elevationField=elevation`、`featureCount=29905`、`fields=["elevation"]`；高程 0..250、全部 `LineString`；WGS84 bbox `[-117.64173294976366,33.66496878975681,-117.30875423834799,33.943833641520754]`；源 64 未变。
- **v1.6（上传→自动入库，直接回写同一 dataset）**：
  - **job 145 `ingest_three_model`**：dataset 105（上传 GLB，raw `raw/three_model/a6bead3ac9064ea9b6f64b8100d67423.glb`）；`succeeded`/`progress=100`；`artifactKey=three/105/a6bead3ac9064ea9b6f64b8100d67423.glb`；meta `sourceFormat=glb,entryFile=a6bead...glb,vertexCount=24,triangleCount=12,meshCount=1,materialCount=1,animations=[],bbox={min:[-1,-1,-1],max:[1,1,1]},fileCount=1,totalBytes=1868`；`gis-models` 对象 `three/105/...` 为 `model/gltf-binary`，字节与源一致；dataset bbox 保持 NULL（局部 bbox 只在 meta）；raw 未改。
  - **job 146 `ingest_gravity_field`**：dataset 106（上传 `.nc4` 2 历元时变，raw `raw/gravity_field/cfc2d061d38e4b31810b7e53ba1bfcd3.nc4`）；`succeeded`/`progress=100`；`artifactKey=gravity/106/manifest.json`；bbox `[116.0,39.0,118.0,40.0]`、`srid=4326`；meta `fieldType=gravity_anomaly,quantity=gravity_anomaly,unit=mGal,timeVarying=true,frameCount=2,grid=3x2,valueRange={min:1,max:16},sourceFormat=netcdf4,fileCount=3,totalBytes=2155`；`gis-cog/gravity/106/` 对象：`manifest.json`（`application/json`，`schemaVersion=1.0`、grid、valueRange、epochs 等）、`frames/0000.f32`、`frames/0001.f32`；帧 **24 bytes**，解包顺序 `(4,5,6,1,2,3)`、`(14,15,16,11,12,13)`（北→南）；raw 未改。
- **DB**：jobs 141–146 全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-67448654`。
- **清理与保留**：自建 datasets 101–106、jobs 141–146、对应 outbox、`layer_101..104`、`cog/102.tif`、`three/105/*`、`gravity/106/*` 及三/重力 raw 对象全部删除。**保留**既有 datasets 40,60,63,64,65,80；jobs 64,106–109,124；outbox 5；`layer_40`/`layer_60`；`gis-raw` 5 对象；`gis-cog` 的 `cog/63.tif`、`cog/65.tif` 与既有 `tiles/80/*`；`gis-models` 为空；`gis-terrain` 18 对象；Worker/控制面健康。源 dataset 40/63/64 未被改写。
- **投影 DEM 修复记录（真实 bug）**：首次 live 发现源 terrain 64 的 DEM 是自定义 Lambert 等积投影 WKT（无正确 EPSG；`gdalinfo` 末级 ID 9001 是误导）；`gdal_contour` 直接输出 GeoJSON 会丢 CRS，随后 `ogr2ogr -t_srs EPSG:4326` 误当 WGS84，使目标表 bbox 变成投影米制坐标。修复为 **`gdal_contour -of GPKG` 保留完整 CRS**，再用 `ogr2ogr -t_srs EPSG:4326` 导入，并排除 GPKG OGR FID 列 `fid` 于业务字段；修复后 live 通过；现有单测/集成测试已覆盖。
- 早期 live 试跑另有测试脚本断言问题，均已修正/清理；最终运行全部通过。V6（141–146）已被 V7（153–158）取代；v1.6 之前的 v1.4/v1.3/v1.2 历史数字（562/42、602/2、63 files；431/37、466/2、55 files；414/36、448/2、48 files）保留在 README 15.5 历史小节，不再是当前结果。

## 8. 关联文件

- 实现：`src/gis_processor/handlers/reproject.py`、`simplify.py`、`contour.py`、`ingest_three_model.py`、`three_model_core.py`、`ingest_gravity_field.py`、`gravity_field_core.py`、`models.py`、`handlers/__init__.py`、`handlers/common.py`、`db/repository.py`（`simplify_vector_table()` 与 artifact 白名单）、`storage/s3_client.py`（`build_three_prefix`/`build_gravity_prefix`/桶与 MIME）、`config.py`/`.env.example`（`S3_GRAVITY_BUCKET`）、`pyproject.toml`（`netCDF4>=1.7,<2`）、`tests/support.py`、`tests/fixtures/schema_unified.sql`（category CHECK 为 V7 五类；V6 时点曾为六类，V7 已合并）
- 测试：`tests/test_reproject.py`、`test_simplify.py`、`test_contour.py`、`test_three_model.py`、`test_gravity_field.py`、`test_v15_integration.py`、`test_v16_integration.py`、`test_extrude_3dtiles.py`（15 registry）、`test_new_ops_integration.py`（fifteen）
- 文档：`README.md` 5.12–5.16/15.5/16、`docs/TASKS.md`、本归档；历史归档 `docs/archive/2026-12-20-completed.md`、`2026-12-21-completed.md`（未改动）
- V7 相关：`V7__merge_three_model_into_model_3d.sql`（控制面）、`src/gis_processor/handlers/ingest_three_model.py`（category/modelFormat）、`package_3dtiles.py`/`extrude_3dtiles.py`/`convert_model_3d.py`（modelFormat）、`tests/test_three_model.py`、`tests/test_v16_integration.py`、`tests/fixtures/schema_unified.sql`；`models.py`/`handlers/__init__.py`/env/依赖/artifact Key 无新增。
- 主契约（未因 v1.5/v1.6 修改）：`docs/开发任务与接口契约.md` v1.2（V3 三层 Schema + V2 字段）
