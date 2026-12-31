# 已完成任务归档：v1.12 数据工坊 20 个单职责工具

> 来源：控制面 `gis-console-server` commit `3a0a1c4`「refactor(toolbox): merge workshop and toolbox into 20 single-purpose tools」；主契约 [`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.12** §8；状态：**已实现、测试并验收归档**。
> 控制面真源：`gis-console-server/src/main/java/com/gis/console/service/gis/ToolboxCatalog.java`、`ToolboxServiceImpl.java`；前端契约 `E:\projects\gis-console-web\docs\前端开发任务与接口契约.md`（5 组 20 类单职责工具）。
> 默认 Registry：**41 个算子**（18 个既有 + **20 个现行单职责 `toolbox_*`** + **3 个废弃兼容 `toolbox_*`**）；`probe` 走 `light`，其余 **40 个**走 `heavy`。控制面新提交仅允许 20 个现行工具。

## 1. 任务范围与结论

控制面已将原「数据处理工具箱」11 个复合工具重构为 5 组 20 个单职责工具，并允许已废弃的 `toolbox_imagery_process`、`toolbox_3dtiles_process`、`toolbox_format_reproject` 仅用于历史任务查询/重试/取消。处理器侧完成：

- **新增 12 个单职责 Handler**：`toolbox_imagery_tiles`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_terrain_mosaic`、`toolbox_dem_contour`、`toolbox_vector_simplify`、`toolbox_reproject`、`toolbox_format_convert`、`toolbox_model_convert`、`toolbox_3dtiles_merge`、`toolbox_3dtiles_compress`。
- **保留/适配 8 个同名工具**：`toolbox_terrain_tiles`、`toolbox_vector_tiles`、`toolbox_white_model_3dtiles`、`toolbox_model_to_3dtiles`、`toolbox_pointcloud_3dtiles`、`toolbox_osgb_3dtiles`、`toolbox_3dtiles_transform`、`toolbox_tiles_package`（参数和产物保持兼容，注册进新目录顺序）。
- **保留 3 个废弃算子兼容**：旧 Handler 未删除，仍按旧参数/旧产物执行，仅用于历史任务重试；控制面不再允许新提交（Worker 不做准入网关）。
- **注册表/模型**：`models.JobType` 增至 41 种；`toolbox_core.TOOLBOX_ACTIVE_JOB_TYPES`（20）、`TOOLBOX_LEGACY_JOB_TYPES`（3）、`TOOLBOX_JOB_TYPES`（23）；`build_default_registry()` 总计 41 个 Handler。

## 2. 关键实现

### 2.1 公共与注册

- `handlers/toolbox_core.py`：新增 active/legacy 分组常量，保留统一 `resolve_toolbox_job`、`finalize_toolbox_job`、路径/符号链接/虚拟路径安全、输入展开与注册上传逻辑。
- `handlers/toolbox_raster_common.py`：`build_mosaic` 新增可选 `nodata` 覆盖，按输出数据类型校验可表示范围；单源/多源均生效。
- `handlers/toolbox_vector_common.py`：`LayerInfo` 增加 `geometry_field`/`geometry_type`（供 SQLite 方言与 `-nlt` 保型）；栅格重投影后缀补充 `.dem/.hgt`。
- `handlers/toolbox_params.py`：`parse_choice` 支持别名（如 `jpeg→jpg`、`tif/tiff→geotiff`、`near→nearest`）。
- `handlers/__init__.py`：按控制面目录顺序注册 20 个现行工具 + 3 个历史兼容工具。

### 2.2 栅格与地形

- `handlers/toolbox_imagery.py`：新增 4 个影像工具；`imagery_tiles` 复用旧 tile 管线（目录根仅瓦片、zip/mbtiles、`srid=3857`）；`imagery_mosaic` 复用 `build_mosaic` 并可输出 COG；`imagery_clip` 支持 `cropToCutline` 与 COG、强制裁剪面路径校验；`imagery_nodata` 用 `nearblack` 处理边界连通目标色，`addAlpha=false` 时规范为黑色并写 warning；输出固定为 `mosaic.tif`/`clip.tif`/`nodata.tif`。
- `handlers/toolbox_terrain_mosaic.py`：多 DEM 镶嵌为 `terrain_mosaic.tif`，支持 `resampling` 与 `nodata=-9999`，不生成 `layer.json`。
- `handlers/toolbox_dem_contour.py`：单 DEM 经 `gdal_contour` 提取等高线，输出 GPKG/GeoJSON（RFC 7946 WGS84）/Shapefile 确定性 ZIP；零要素报错；记录要素数、字段、srid/bbox。
- 旧 `toolbox_imagery_process.py` 仅极小改动：MBTiles `generator`/description 使用实际 `tb.tool_type`，旧行为/旧测试不变。

### 2.3 矢量与通用

- `handlers/toolbox_vector_simplify.py`：单矢量文件；GPKG 保留多图层，GeoJSON/SHP 按图层拆分；`preserveTopology=true` 使用 SQLite `ST_SimplifyPreserveTopology`，否则 `ogr2ogr -simplify`；Shapefile 打确定性 ZIP；保属性、`-nlt` 保几何类型。
- `handlers/toolbox_format_reproject.py`：
  - `ReprojectToolParams` 增加可选 `resampling`/`target_crs_name`，`target_srid` 可空；
  - 新增 `ToolboxReprojectHandler`（`targetSrid` 默认 4490；矢量→GeoPackage、栅格→GeoTIFF，按实际后缀判别输入，混合输入报错）；
  - 新增 `ToolboxFormatConvertHandler`（dataKind + targetFormat，不重投影；KML 强制 WGS84、DXF 丢 CRS/属性并 warning，其余保留源 CRS）；
  - 旧 `ToolboxFormatReprojectHandler` 参数/行为/测试保持不变。

### 2.4 三维与后处理

- `handlers/toolbox_model_convert.py`：OBJ/FBX/GLB/glTF/STL/PLY → `model.glb`/`model.gltf`/`model.obj`；源 `upAxis` 归一 Y-up、缩放；保留几何/法线/材质基色；贴图丢失 warning；`draco=true` 报错；glTF 自包含 data URI；无地理配准，`bbox=null`，`srid` 对齐控制面默认（workspace 4326 / dataset 沿用源 srid），summary 记 `georeferenced=false`。
- `handlers/toolbox_3dtiles_merge.py`：多输入合并，复用旧 merge（Node `3d-tiles-tools` 优先、Python 合并回退），`geometricError` 默认 16.0。
- `handlers/toolbox_3dtiles_compress.py`：拆分旧 compress，支持 `draco`/`textureFormat`/`upgradeTo11`；`upgradeTo11=true` 先升级到 scratch（Node 优先/Python 兜底）再压缩，仅 finalize 一次；`ktx2`、`draco=false+original` 解析期报错；无 Python 压缩兜底。
- 旧 `toolbox_3dtiles_process.py` 未改，旧 post 测试完整通过。

### 2.5 脚本与文档

- `scripts/e2e_toolbox.py`：升级为 v1.12（20 主算子 + 8 变体 + 失败检查 + dataset 模式）；运行前缀 `e2e_v20`；新增 `tools/toolbox-node` 之外的辅助输入 `beijing_dem_2.tif`；preflight 通过 `docker exec ... build_default_registry()` 校验新注册表；`--cleanup`/`--cleanup-only` 只清 `e2e_v20` 数据。
- `scripts/dev_worker_container.ps1`：文案/回滚目标升级为 v19；cutover 前自动把运行中镜像标签为 `gis-processor:0.1.0-v19`；新增容器内 20 active + 23 toolbox 注册校验；回滚使用带 toolbox 挂载的 v19 镜像；cutover 后给新镜像打 `-v20` 标签。
- 文档：契约升至 v1.12（§8 现行 20 工具表 + 3 个废弃兼容说明 + v1.9 历史对照）、README 当前态/5.22/队列/验证记录、`docs/TASKS.md`、本归档。

## 3. 验证证据

### 3.1 离线测试与静态检查

- 新增/更新测试：`tests/test_toolbox_imagery_split.py`（24 项）、`tests/test_toolbox_vector_raster_new.py`（31 项）、`tests/test_toolbox_model_convert.py`（15 项）、`tests/test_toolbox_3dtiles_split.py`（17 项，部分真实 Node 用例在该环境可用时执行），并更新 `test_toolbox_core.py`、`test_toolbox_integration.py`、`test_new_ops_integration.py`、`test_extrude_3dtiles.py`、`test_ingest_imagery_tiles.py` 的注册表断言。
- 全量 `pytest -q`：**2670 passed, 58 skipped**（约 131s；skip 为无外部测试 DSN/RabbitMQ/S3 变量、平台无法创建符号链接等）；`ruff check .` 与 `ruff format --check .` 通过（146 files）。
- 真实 GDAL（`E:\vcpkg\installed\x64-windows-static\tools\gdal`）下覆盖：tile/mosaic/clip/nodata/terrain_mosaic/dem_contour（gpkg/geojson/shp）/vector_simplify（GPKG 多图层、Shapefile ZIP、GeoJSON）/reproject（矢量/栅格、COG 与 resampling）/format_convert（KML/COG）/model_convert（真实 OBJ/GLTF/GLB）/3D Tiles merge/compress（Node 24 真实路径与 Python 回退）。

### 3.2 真实控制面/Worker/RustFS E2E

- 镜像：`gis-processor:0.1.0-v20`（ID `37944cf0de44`，20:45:33 CST 构建）；回滚镜像 `gis-processor:0.1.0-v19`（ID `277b645aae64`）。Node v24.22.0、`/opt/toolbox-node`、`laspy 2.7.0/Pillow 12.3.0/pyproj` 与挂载预检通过；19090 预检显示 41 个 jobTypes（18 既有 + 20 现行 + 3 废弃兼容）。
- 切换与回滚：20:46:01 二次 cutover（Worker `cea2a1913656-1-2e25f1a9`）；20:47 实跑 `-Action rollback` 成功（v19、29 jobTypes、`/readyz` 200），随后 cutover 回 v20（41 jobTypes）。
- **主集+8 变体+失败检查** `--with-failure-check --cleanup`，run `20261227_124611`：**27/27 任务通过 + 失败检查通过**，`osgb` 无真实样例 skip（工具链检查 0 错误）；主集 jobs 258–284 succeeded；失败检查 job 285/派生 dataset 214 failed；清理 `{jobs:28,datasets:21,s3_objects:36,local_dirs:29,errors:[]}`。覆盖：白模、模型转 3D Tiles、模型格式转换、点云、3D Tiles 变换/合并/压缩（含 `upgradeTo11=true`+WebP+Draco）、瓦片打包、影像切片/镶嵌/裁剪/去黑边、地形切片/镶嵌、DEM 等高线、MVT、矢量简化、矢量/栅格重投影、矢量/栅格格式转换及 geojson/shp/cog 变体。
- **dataset 模式** `--only dataset_reproject,dataset_transform --cleanup`，run `20261227_124643`：**2/2 通过**；job 286（source dataset 40，`toolbox_reproject`）输出 `raw.gpkg` 147456 B、srid 4490；job 287（source dataset 138）输出 `model.glb`+`tileset.json`；`task-meta.inputs[0].source=dataset`，源数据集逐字段快照一致；清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`。
- **首轮失败修复**：run `20261227_124222` 仅 `model_convert` 报 `dataset.srid=4326 != result_json.srid=None`（预建派生数据集默认 4326，模型转换未回报 srid）；已修正并重建镜像复跑，全部通过。
- 报告（gitignored）：`work/e2e_toolbox_report_20261227_124611.json`、`work/e2e_toolbox_report_20261227_124643.json`、`work/e2e_v20_main_console2.log`、`work/docker-build-v20b.log`。

## 4. 已知限制/未覆盖

- **OSGB 真实转换**：仍无真实 `.osgb` 样例；仅验证容器/Node/包装器/模块预检；真实转换未端到端验证。
- **真实控制面 HTTP 提交与 RabbitMQ Outbox**：E2E 仍为直插 `gis_jobs`/`gis_datasets`，未通过管理员 JWT 调 `/api/v1/admin/toolbox/jobs`，未走 Outbox→RabbitMQ 路径；控制面校验逻辑以控制面 Java 单测/代码为准。
- **K8s 编排**：`deploy/k8s` 仍未默认给 heavy Worker 挂 dataDir/`TOOLBOX_DATA_DIR`；生产需按 README 5.22.5 配置。
- **工具边界**：见契约 §8.7：OSGB 无真实样例；`imagery_nodata` 仅 8-bit RGB/RGBA；`dem_contour` 单 DEM 且零等高线报错；`vector_simplify` 单矢量文件、Shapefile 属性字段名 10 字符限制；`reproject` 固定矢量→GPKG/栅格→GeoTIFF 且不混用输入；`format_convert` KML/DXF CRS 语义；`model_convert` `draco=true` 不支持、贴图丢失；`3dtiles_compress` 仅 Node、webp 仅 GLB；`3dtiles_merge` Node 可用但失败不回退；GeoJSON/SHP 多图层拆分；COG/bbox 存在近似。
- **2 个测试跳过项/环境**：本机无法创建符号链接、未设置真实 PG/RustFS/RabbitMQ 集成变量；真实 Node 用例在 Node 24 与 `tools/toolbox-node/node_modules` 可用时执行。

## 5. 主要文件

- 新增源码：`handlers/toolbox_imagery.py`、`toolbox_terrain_mosaic.py`、`toolbox_dem_contour.py`、`toolbox_vector_simplify.py`、`toolbox_model_convert.py`、`toolbox_3dtiles_merge.py`、`toolbox_3dtiles_compress.py`。
- 修改源码：`handlers/toolbox_core.py`、`toolbox_format_reproject.py`、`toolbox_imagery_process.py`、`toolbox_raster_common.py`、`toolbox_vector_common.py`、`toolbox_params.py`、`handlers/__init__.py`、`models.py`。
- 测试：新增 `tests/test_toolbox_imagery_split.py`、`test_toolbox_vector_raster_new.py`、`test_toolbox_model_convert.py`、`test_toolbox_3dtiles_split.py`；更新 `test_toolbox_core.py`、`test_toolbox_integration.py`、`test_new_ops_integration.py`、`test_extrude_3dtiles.py`、`test_ingest_imagery_tiles.py`。
- 脚本/文档：`scripts/e2e_toolbox.py`、`scripts/dev_worker_container.ps1`、`docs/开发任务与接口契约.md`、`README.md`、`docs/TASKS.md`、本归档。
- 构建/验证：`Dockerfile` 无需新增依赖；`pyproject.toml`/`uv.lock` 未变；本地镜像 `gis-processor:0.1.0-v20`，回滚镜像 `-v19`。

