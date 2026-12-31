# 已完成任务归档：2026-12-27

> 来源：`docs/TASKS.md` v1.9「数据处理工具箱（11 类纯开源算子 + 工作目录落盘）」｜状态：**已完成并验收**
> 主契约：[`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.11**（§8 数据处理工具箱契约）
> 控制面基线：`gis-console-server` Flyway `V1`–`V11`（`V11__toolbox_workspace_and_jobs.sql` 新增 `gis_core.gis_toolbox_settings` 表与 `gis_jobs.task_name/output_dir/result_json` 列）
> Registry：新增 **11 个 `toolbox_*`**（全部 `heavy`），默认 Registry **29 个算子**（`probe` 走 `light`，其余 28 个走 `heavy`）
> 端到端证据（不入库）：`work/e2e_toolbox_report_20261227_113516.json`（主集）、`..._113532.json`（extras）、`..._113543.json`（dataset 输入模式）

## 1. 工作目录落盘基座

- **任务封装**（`handlers/toolbox_core.py`）：`toolbox_*` 任务统一读取 `params_json` 的 `dataDir`、`outputDir`、`inputMode`（`workspace`/`dataset`）、`inputPaths`、`registerAsDataset` 与可选 `sourceDatasetId`/`targetDatasetId`；工具专属参数以 camelCase 平铺。`ToolboxJob.tool_params` 只保留工具参数（剔除封装键）。
- **路径安全红线**：`inputPaths`/`outputDir` 仅接受 POSIX 相对路径；拒绝空串、绝对路径、盘符、反斜杠、`..`、`/vsi*`/`vsi*/` 虚拟路径、控制字符与 `<>:"|?*`；拒绝任一路径段的符号链接；解析后必须位于 `dataDir` 内。`dataDir` 必须是已存在的绝对目录且不能是磁盘根。Worker 可配置 `TOOLBOX_DATA_DIR`（容器内挂载点）覆盖控制面下发的宿主路径；`outputDir` 不得等于 `dataDir` 根。
- **输入物化**：`workspace` 直接读取 dataDir 内文件/目录（不复制、不修改）；`.zip` 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`）安全解包后返回解包根。`dataset` 模式先读 `raw_key`（`gis-raw`），失败回退 `artifact_key`（按类别选桶，`download_object`/`download_prefix` 严格校验前缀与相对 Key），矢量表再回退 `export_vector_features`；全部失败才报错。源数据集 `status` 须 `ready`。
- **产物收尾**（`finalize_toolbox_job`）：只收集 `<dataDir>/<outputDir>` 内普通文件（拒绝符号链接，受 `TOOLBOX_MAX_OUTPUT_FILES`/`TOOLBOX_MAX_OUTPUT_BYTES` 约束），排除 `task-meta.json` 后生成 `files/fileCount/totalBytes`；写出 `task-meta.json`（与 `result_json` 核心字段一致，另含 `inputs`/`parameters`/`coordinateSystem`）；通过 `ctx.set_result` 交 Worker 回写 `gis_jobs.result_json`；`bbox` 统一 WGS84 `[west,south,east,north]`，`srid` 为数据 CRS；`summary`/`warnings` 记录算子统计与降级。进度在算子内 ≤85，收尾 90–99，由 Worker 置 100。
- **注册上传**：`registerAsDataset=true` 时按类别/产物布局映射（模型 `models/{id}` + `tileset.json`；地形 `terrain/{id}`（根 `layer.json`）；影像根 `{z}/{x}/{y}.ext` → `tiles/{id}`、单 `.tif` → `cog/{id}.tif`；其余 `toolbox/{id}[/<primary>]`），上传整目录（排除 task-meta）并严格校验 bucket/prefix/文件数/字节数/完整 Key 集合；不一致则失败、不置 ready。`DatasetUpdate` 回写 `status=ready`、`artifact_key`、`srid`、`bbox`、可选 `center_*` 与合并 `meta_json`。
- **Worker/Repository 支撑**：`Job.dataset_id`/`JobMessage.datasetId` 对 `toolbox_*` 允许为 `NULL`（workspace 且不注册；其他算子仍要求正整数）；`toolbox_*` 成功时只把 `DatasetUpdate` 写到 `params_json.targetDatasetId`（dataset 输入且不注册时 `job.dataset_id` 是只读源数据集，绝不回写）；`result_json` 写入 V11 列，旧库缺列时跳过并仍写本地 task-meta；`fail_job` 仅在**重试耗尽最终失败**时把派生数据集置 `failed` + `meta_json.toolboxError` 并写 `result_json={success:false,error,toolType,jobId}`，重试中数据集保持 `processing`；`fail_exhausted_jobs`/`_mark_retry_exhausted` 同样只处理派生目标；源数据集永不因工具箱任务失败被改写。`task_name/output_dir/result_json` 按 `gis_jobs` 实际列动态探测，兼容 V11 之前旧库。
- **Node 24 工具链**（`handlers/toolbox_node.py`）：`run_toolbox_node`/`run_toolbox_node_entry` 以 `list[str]` argv 启动独立子进程，拒绝 `/vsi*` 参数，超时/取消杀进程组；`TOOLBOX_NODE_BIN`、`TOOLBOX_NODE_MODULES` 可配，解析顺序见契约 §8.1。新增配置：`TOOLBOX_DATA_DIR`、`TOOLBOX_NODE_BIN`、`TOOLBOX_NODE_MODULES`、`TOOLBOX_MAX_OUTPUT_FILES`（100000）、`TOOLBOX_MAX_OUTPUT_BYTES`（50 GiB）。
- **依赖**：`pyproject.toml` 新增 `Pillow`、`laspy[lazrs]`、`pyproj` 并同步 `uv.lock`；`tools/toolbox-node/` 引入 `@haot/osgb-converter@0.2.2` 与 `3d-tiles-tools@0.5.4`（Node 24.22）；`Dockerfile` 增加多阶段 Node 24 安装、`/opt/toolbox-node` 依赖与 `TOOLBOX_NODE_MODULES`，`.dockerignore` 排除宿主机 `node_modules`。

## 2. 11 个工具箱算子

| `job_type` | 产物/实现要点 | 明确限制 |
| --- | --- | --- |
| `toolbox_white_model_3dtiles` | 矢量面按 `heightField`/`baseHeightField`/`heightScale`/`defaultHeight`/`color` 挤出，输出 `tileset.json` + `tiles/*.b3dm`；`keepAttributes`、近似 LOD（上层包围盒代理 + 最细层原始轮廓/属性，`refine=REPLACE`）；矢量经 `ogr2ogr` 转 4326。 | `textureMode=facade`、`draco=true` 明确报错；LOD 为近似实现并写 warning；Shapefile 缺 `.prj` 按 4326；高度异常回退 `defaultHeight`。 |
| `toolbox_model_to_3dtiles` | OBJ/GLB/glTF/STL/PLY/FBX → 3D Tiles 1.1 + Y-up `model.glb`；`root.transform` 应用 lng/lat/alt/heading/pitch/roll/scale；`simplifyRatio` 顶点聚类简化；bbox 由变换后 AABB 角点计算。 | `draco=true`、`textureFormat=webp\|ktx2` 报错；`original` 仅不转码、当前不保留贴图（写 warning）；FBX 仅几何局部坐标，不应用节点层级变换/贴图/UV/动画；简化非 QEM。 |
| `toolbox_pointcloud_3dtiles` | LAS/LAZ（laspy+lazrs）/PLY → 局部 ENU pnts 1.0 + LOD `tileset.json`（ADD，内部节点抽样、点只写一次）；`colorMode` rgb/elevation/intensity；`sourceSrid` 转换（pyproj）；`maxPointsPerTile`、`geometricErrorScale`。 | 仅 workspace；`draco=true` 报错；pnts 仅 POSITION+RGB（强度用灰度 RGB）；无 alpha、不切分跨 180° 经线；PLY 仅从头部注释推断 CRS。 |
| `toolbox_osgb_3dtiles` | Node 包装 `tools/toolbox-node/osgb_convert.mjs` 调 `@haot/osgb-converter`（OSG WASM）→ `tileset.json` + `tiles/*.b3dm`；metadata.xml 校验/UTF-16 转码/SRS 注入、`lng/lat/alt` 原点平移覆盖、bbox/center 计算。 | **无真实 OSGB 样本，真实转换成功路径未实跑**（Node 24 工具链、CLI、fake OSGB 解码失败边界已验证）；`draco=true` 报错；`webp/ktx2` 降级 PNG、`rebuildTopLod=false`/`maxConcurrency>1` 降级并写 warning；仅 CGCS2000 4480/4490/4491–4554。 |
| `toolbox_3dtiles_transform` | 复制整包并重写根 `root.transform`：`M=T(offset)*Rz(heading)*Rx(pitch)*Ry(roll)*S(scale)`（列主序，ENU +X 东/+Y 北/+Z 上）；`offset`/`absolute`，可选锚点重锚定；入口统一 `tileset.json`。 | 旋转/缩放数学为 ENU 局部坐标约定；root 缺失时以锚点补默认 region；不重写子 tile 变换。 |
| `toolbox_3dtiles_process` | `merge`（3d-tiles-tools，多输入外部 tileset）/`upgrade_1_1`（upgrade --targetVersion 1.1）/`compress`（Node：Draco + WebP，legacy 先升级）；Node 不可用时 merge/upgrade 走 Python 兜底；识别 CLI 伪成功（ERROR 日志/输出校验）。 | `compress` 仅 Node、无 Python 兜底；`ktx2` 不支持报错；`webp` 仅压缩 GLB，b3dm/i3dm/pnts/gltf 保留并 warning；旧 b3dm 的 Python upgrade 兜底不转换；真实 Node 执行失败不回退。 |
| `toolbox_tiles_package` | 散列瓦片目录/MBTiles/ZIP 互转与合并；输入 scheme 自动识别（目录/ZIP 默认 xyz，MBTiles 默认 tms，可由 metadata/`inputScheme` 覆盖）；按 `tileScheme` 翻转 y；Pillow 转 png/webp/jpg；ZIP 确定性打包；MBTiles 写 `metadata`/`tiles` 表；zoom 过滤、多输入后者覆盖。 | `tileScheme=xyz` 时 MBTiles 行按 XYZ 写并 warning（严格 MBTiles 客户端请传 `tms`）；`ktx2` 无关；混合格式 `keep` 写 MBTiles 报错。 |
| `toolbox_imagery_process` | GDAL 子进程完成 mosaic/clip/nodata_clean/tile；tile 优先 gdal2tiles，极小范围 0 瓦片时逐瓦片 gdalwarp 补齐；directory/zip/mbtiles/file 打包；clip 仅 WGS84 Polygon/MultiPolygon；nodata_clean 仅清边界连通黑色并加 alpha。 | 非 GeoTIFF 单图不保留 CRS（警告）；mosaic 目标 CRS 固定首输入；clip 限 WGS84 面；`MAX_TERRAIN_TILES` 限制瓦片数；gdal2tiles 缺失走 gdalwarp 回退（靠 Pillow 转 webp/jpg）。 |
| `toolbox_terrain_tiles` | GDAL 镶嵌/重采样；Quantized-Mesh 1.0 自实现编码（88B 头、delta+zig-zag、高水位索引、四边索引、oct 法线、watermask、gzip、0..N 完整金字塔、`layer.json` TMS）+ Terrain-RGB（256×256 PNG、XYZ、layer.json）；directory/zip/mbtiles。 | Quantized-Mesh 固定 EPSG:4326 全球金字塔，`minZoom>0` 忽略并 warning；`waterMask=true` 无水体源，全陆地 0 + warning；单图/打包形式不被 Cesium 直接按 URL 读取（警告）；`MAX_TERRAIN_ZOOM/TILES` 钳制。 |
| `toolbox_vector_tiles` | GDAL/OGR：先逐图层转 4326 GeoJSONSeq 合并，再 `ogr2ogr -f MVT` 生成 XYZ 瓦片（`SIMPLIFICATION=1.0` 可配）；directory（`{z}/{x}/{y}.pbf`+metadata.json）/zip/mbtiles（TMS→XYZ 行翻转、gzip PBF 保留、metadata scheme=xyz）。 | PBF 在 directory/zip 中未 gzip（`COMPRESS=NO`）；MBTiles 中为 gzip；MVT 依赖 GDAL MVT 写驱动；小范围数据需合理 minZoom（E2E 200m 地块用 z10–12）。 |
| `toolbox_format_reproject` | 批量矢量/栅格格式互转与重投影：`ogr2ogr`（`-t_srs`/可选 `-s_srs`、Shapefile 编码/打包 zip）、`gdalwarp`（GeoTIFF/IMG/COG）；逐个回读校验 CRS/要素数/尺寸；WGS84 bbox；VRT 外部 `/vsi*`/URL 源拒绝。 | KML 输出恒 4326（targetSrid 不生效，warning）；DXF 不存 CRS（须提供 sourceSrid，输出 sridStored=false）；Shapefile 编码仅白名单；批量非 shp 不额外打 bundle zip（全部文件仍上传，primary 为第一个）。 |

## 3. 验证与验收

- **单元/离线测试**：全量 `pytest -q` → **2583 passed, 58 skipped**（约 100s；环境无法创建符号链接/未设置外部服务 DSN 的用例跳过）；工具箱 13 个测试文件共 **594 项**（含路径穿越/符号链接拦截、回执篡改、取消、输出结构、PNG/Quantized-Mesh/pnts 二进制解析、MBTiles/XYZ、失败语义等）。
- **静态检查**：`ruff check .` 与 `ruff format --check .`（133 files）全部通过。
- **真实 PostgreSQL 集成**：新增 `tests/test_toolbox_pg_integration.py` 5 项（无 dataset 任务 result_json、注册成功只写 target、失败不标源数据集、注册失败写 toolboxError、无 V11 列的旧库仍可完成普通算子）与既有 46 项 PostGIS 集成测试全部通过（在独立测试库 `gis_console_test`/`gis_console_test_old` 上运行，未触碰 `gis_console` 业务数据）。
- **本机 E2E（真实控制面 DB + RustFS + Worker 容器）**：
  - 容器镜像 `gis-processor:0.1.0-v19`（ID `277b645aae64`）经 19090 预检后 cutover；Worker `/readyz` 200、`service.started.jobTypes` 29 个、Node v24.22.0、`/opt/toolbox-node` 模块与 `laspy/Pillow` 就绪；`E:\projects\gis-console-server\data\toolbox → /app/toolbox` + `TOOLBOX_DATA_DIR=/app/toolbox`。旧镜像 `gis-processor:0.1.0-v18` 保留，`scripts/dev_worker_container.ps1 -Action rollback` 可回滚（回滚路径未实跑）。
  - **主集 run `20261227_113516`：13/13 通过 + 失败检查通过**（jobs 210–222；覆盖 10 个主算子 + process_upgrade、tiles_package_mb_zip、format_reproject_raster；注册任务 S3 对象 24 个，result_json↔task-meta 逐字段对齐、files/S3/字节一致，task-meta 未上传；dataset ready + meta 对齐）。失败任务 job 223（缺 heightField）最终 failed，派生 ds 172 failed + `meta_json.toolboxError`，`result_json={success:false,error,toolType,jobId}`、无 artifact_key/上传。
  - **extras run `20261227_113532`：4/4**（imagery_mosaic、imagery_clip、terrain_rgb、tiles_package_dir_mb）。
  - **dataset 输入模式 run `20261227_113543`：2/2**（源 ds 40/138 非注册，`inputMode=dataset`、`inputPaths=[]`，从 gis-raw 实际下载；源数据集逐字段 unchanged）。artifact 前缀回退分支仅单测（FakeStorage）覆盖，未在真实 RustFS 上实跑。
  - **OSGB**：无真实样例 → 任务 skipped；工具链/包装器 `node --check`/Node 24/模块检查 0 错误。**未覆盖项 = OSGB 真实转换端到端**。
  - **清理**：`--cleanup-only` 删除 e2e_v19 的 jobs 20 个、datasets 10 个、S3 对象 24 个、本地目录 23 个（errors=[]）；清理后残留 0；`gis_outbox` 未写；E2E 报告保留在 `work/`（gitignored）。
- **未覆盖/限制**：未通过控制面 HTTP API（需管理员 JWT）或 RabbitMQ Outbox→Worker 路径提交工具箱任务（均按控制面写入契约直连 DB 验证）；K8s 清单未新增 toolbox dataDir 共享卷/PVC 编排（README 5.22.5/16.1 已标注）；Worker 回滚脚本未实际执行；OSGB 真实转换待真实样例；具体算子限制见上表与 README 5.22/16.1。

## 4. 主要新增/修改文件

- 新增源码：`src/gis_processor/handlers/toolbox_core.py`、`toolbox_node.py`、`toolbox_params.py`、`toolbox_3dtiles_core.py`、`toolbox_tiles_common.py`、`toolbox_tiles_package_core.py`、`toolbox_model_io.py`、`toolbox_white_model_core.py`、`toolbox_pointcloud_core.py`、`toolbox_quantized_mesh.py`、`toolbox_raster_common.py`、`toolbox_vector_common.py`，以及 11 个 `toolbox_*.py` Handler 模块。
- 修改：`handlers/base.py`（`JobContext.dataset` 可空、`result_json`/`set_result`）、`handlers/__init__.py`（注册 11 个 Handler，29 个算子）、`models.py`（11 个 `JobType`、`Job`/`JobMessage` 可空 dataset 与 task_name/output_dir/result_json）、`db/repository.py`（V11 动态列、无 dataset 抢占、toolbox 目标回写、失败隔离、result_json）、`worker.py`（工具箱结果摘要校验与回传）、`storage/s3_client.py`（`download_object`/`download_prefix`）、`config.py`（TOOLBOX_* 配置）、`pyproject.toml`/`uv.lock`、`Dockerfile`、`.dockerignore`、`.gitignore`、`.env.example`。
- 工具：`tools/toolbox-node/{package.json,package-lock.json,osgb_convert.mjs,tiles_tools.mjs}`。
- 脚本/文档：`scripts/e2e_toolbox.py`、`scripts/dev_worker_container.ps1`；`README.md`（v1.11，5.22/10.9/11.4 等）、`docs/开发任务与接口契约.md`（v1.11 §8）。
- 测试：13 个 `tests/test_toolbox_*.py`；`tests/support.py`（内存替身适配工具箱/结果/失败语义）；`tests/fixtures/schema_unified.sql`（V11 列）；3 个既有注册表计数断言更新为 29。
