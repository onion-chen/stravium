# 已完成任务归档：2026-12-21

> 来源：`docs/TASKS.md`（v1.4 增量）｜状态：**已完成并验收**（2026-12-21 晚，最终镜像）
> 控制面基线：`gis-console-server`（Flyway `V1`–`V4` + `extrude_3dtiles` + `build_imagery_tiles` + `convert_model_3d`）
> 主契约仍为 [`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.2**（V3 三层 Schema + V2 字段）；本文件只归档 v1.4 两个新增算子及其验收，不修改主契约。
> v1.3 `extrude_3dtiles` 历史记录保留在 [`2026-12-20-completed.md`](./2026-12-20-completed.md)。
> 关联说明：[`../../README.md`](../../README.md) 第 5.10/5.11 节（算子）、第 15.5 节（v1.4 验收与历史）、第 16 节（已知限制）。

## 1. 新增算子：`build_imagery_tiles`（影像静态 XYZ 瓦片金字塔切片）

任务状态：**全部完成并验收**（原 `docs/TASKS.md` 第 2 节的条目均已完成并标记为 `[x]`）。

### 1.1 原任务要点（完成状态与落地说明）

- [x] **队列与白名单**：注册 `JobType.BUILD_IMAGERY_TILES="build_imagery_tiles"` 与 `BuildImageryTilesHandler`；默认 Registry 为 **10 个算子**；控制面 `GisJobServiceImpl` 已加入 `ALLOWED_JOB_TYPES` 并路由到重队列 **`heavy`**（`gis.jobs.heavy`）。
- [x] **任务/目标数据集**：控制面 `submit` 校验源为 `imagery` 且 `ready`、`minZoom`/`maxZoom`/`format` 合法；**预创建派生 `imagery` 目标数据集**（`source_dataset_id=源影像 ID`、复制 `raw_key`/`srid`/`bbox`、`status=processing`），`job.dataset_id=targetDatasetId`，把 `sourceDatasetId`/`targetDatasetId` 及默认 `minZoom=0`/`maxZoom=14`/`format=png`/`tileSize=256`/`resampling=bilinear` 写入 `params_json`；`outputName` 仅控制面命名派生数据集，Worker 忽略。源影像只读。
- [x] **输入参数（`gis_core.gis_jobs.params_json`，严格校验）**：
  - `sourceDatasetId` / `targetDatasetId`：正整数，`targetDatasetId` 必须等于 `job.dataset_id`/`ctx.dataset.id`；目标必须为 `imagery`，`sourceDatasetId` 源存在且为 `imagery`。
  - `minZoom`（int，0–22，默认 0）、`maxZoom`（int，0–22，默认 14，且 `minZoom<=maxZoom`）。
  - `format`（`png` | `webp` | `jpg`，默认 `png`，去空白/小写规范化）、`tileSize`（256/512，默认 256）、`resampling`（`bilinear` | `nearest` | `cubic`，默认 `bilinear`）。
  - 未知键忽略；非法参数/类别/目标不匹配在下载前失败。
- [x] **处理流程与产物**：
  - 源读取：**优先**源数据集 `artifact_key`（`cog/...`）经 `download_cog` 从 `gis-cog` 下载；失败记录 warning 并回退 `raw_key` 从 `gis-raw` 下载，无 `cog/` artifact 时直接走 raw。raw 仅接受 `.tif/.tiff/.img/.jp2/.j2k/.png/.jpg/.jpeg/.webp/.bmp/.gif`（拒绝 `.zip`/VRT 等）；下载到 `input/source_cog*`/`input/source_raw*`。`bbox` 优先源数据集，缺失则 `gdalinfo -json` 的 `wgs84Extent`。
  - 切片：容器内存在 `gdal2tiles` 时走 `gdal2tiles --xyz --profile=mercator --resampling=<bilinear|near|cubic> --zoom=min-max --tilesize=256|512 --tiledriver=PNG|WEBP|JPEG --webviewer=none --no-kml --quiet --processes=1`（独立 GDAL 子进程，`GDAL_PAM_ENABLED=NO`）；缺少 `gdal2tiles`（如本地 Windows vcpkg GDAL）时自动回退逐瓦片 `gdalwarp`（EPSG:3857 XYZ 边界、`-te`/`-ts`/`-r`/`-of`/`-ot Byte`，PNG `-dstalpha`，JPEG/WEBP `-co QUALITY=85`，`GDAL_PAM_ENABLED=NO`），**回退上限 4096 瓦片**。清理 `.aux.xml` 等非规范文件，只保留 `{z}/{x}/{y}.{format}`。
  - 上传：`upload_directory(S3_COG_BUCKET, "tiles/{targetDatasetId}", output/tiles)` 写 `gis-cog`，对象 `tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`，`Content-Type` 经 `guess_content_type`（PNG `image/png`、WEBP `image/webp`、JPG `image/jpeg`）；校验 bucket/prefix/file_count 且全部 key 形如瓦片路径。
  - 回写派生目标：`artifact_key='tiles/{targetDatasetId}'`、`bbox`、`status='ready'`、`meta_json`；**不写 `center_*`/`srid`/`table_name`/`cog_key`**；源影像数据集保持只读。
  - 原任务示例中的 `gdal_translate` 未使用；实际为 `gdal2tiles` 优先 + `gdalwarp` 回退，均通过 `GdalRunner` 以 argv 列表启动（无 shell）。
- [x] **安全与测试**：源 Key 仅来自源数据集 `artifact_key`/`raw_key`，raw 后缀白名单；不接收外部路径/URL/`/vsi*`；上传前清理辅助文件；上传 Key 二次校验；取消检查覆盖下载/切片/上传/回退逐瓦片；单元/集成测试与真实镜像 live 通过（见下）。

### 1.2 验收结果（v1.4 最终门禁）

| 验证项 | 结果 |
| --- | --- |
| 默认 `pytest -q` | **562 passed, 42 skipped** |
| 开启真实 PG + unified + RabbitMQ + RustFS 全量 `pytest -q` | **602 passed, 2 skipped**（仅 Windows 当前权限无法创建符号链接的 2 项） |
| `ruff check .` | **All checks passed** |
| `ruff format --check .` | **63 files already formatted** |
| `tests/test_imagery_tiles.py` | **11 passed**（默认环境，真实 GDAL；本地无 `gdal2tiles` 时走 `gdalwarp` 回退） |
| `tests/test_imagery_tiles_integration.py` | **1 passed**（需 `GIS_TEST_UNIFIED_PG_DSN`；真实 unified PG + 真实 GDAL + FakeStorage） |
| 其它相关回归 | `test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_convert_model_3d.py` 120、`test_convert_model_3d_integration.py` 4、`test_new_ops_integration.py` 6（`test_default_registry_contains_all_ten_operators`）、`test_schema_v3_integration.py` 2 |

### 1.3 v1.4 live 关键数字（`build_imagery_tiles`，2026-12-21 晚）

- 环境：容器最终镜像 `readyz=200`，Worker `gis-processor-1-244056f4`，启动日志 `jobTypes` 为 **10 个**；控制面 `:8081` 运行新代码（18:14 重启）。
- 源既有影像 **dataset 63**（`cea`，`imagery`，`ready`，`artifact_key=cog/63.tif`，bbox `[-117.641733, 33.6650728, -117.3086526, 33.9438337]`）只读提交；参数 `minZoom=0`、`maxZoom=2`、`format=png`、`tileSize=256`、`resampling=bilinear`。
- **job 120**（`heavy`）→ 派生目标 **dataset 76**（`imagery`、`sourceDatasetId=63`）；Worker 自动消费：**`succeeded`/`progress=100`**，`startedAt=2026-12-21T10:49:09.038504Z`、`finishedAt=2026-12-21T10:49:09.282894Z`。
- 目标 `ready`、`artifactKey=tiles/76`、bbox 同源；`meta.engine="gdal2tiles"`、`sourceFrom="cog"`、`sourceKey="cog/63.tif"`、`minZoom=0`/`maxZoom=2`、`tileCount=fileCount=3`、`tileCountByZoom={"0":1,"1":1,"2":1}`、`totalBytes=618`。
- `gis-cog` 精确对象：`tiles/76/0/0/0.png`、`tiles/76/1/0/0.png`、`tiles/76/2/0/1.png`，均 `Content-Type=image/png`，PNG IHDR 256×256。
- 源 dataset 63 保持 `ready`/`cog/63.tif` 未改写；清理后保留 `cog/63.tif`/`cog/65.tif` 等既有对象（见 3.2）。

### 1.4 已知限制

- 只支持 `imagery` 源/目标；源优先 `gis-cog` 的 `cog/...` artifact，失败/缺失回退 `raw_key`；raw 不支持 `.zip`/VRT，仅常见栅格后缀。
- 缺少 `gdal2tiles` 时回退逐瓦片 `gdalwarp`，**总瓦片数上限 4096**（超过直接报错，提示改用含 `gdal2tiles` 的镜像或减小 `maxZoom`）；`gdal2tiles` 路径无业务瓦片数上限，固定 `--processes=1`，高 zoom/大范围生成大量文件、耗时与临时盘占用高。
- `resampling` 仅 `bilinear`/`nearest`/`cubic`；`tileSize` 仅 256/512；`format` 仅 png/webp/jpg；JPEG 无 alpha（PNG 用 `-dstalpha`；WEBP 不传 `-dstalpha`）。
- 每次生成完整金字塔，无断点续切、不清理旧瓦片（上次范围更大时旧对象可能残留）；只写 `gis-cog`；不写 `center_*`/`srid`；源 bbox 缺失才用 `gdalinfo` 范围，实际影像比 bbox 小时不自动收紧。
- 大范围/高 maxZoom 可能占满 `/app/work`（Compose 默认 2g）；`gdal2tiles`/`gdalwarp` 为 GDAL 子进程，受单条 `TASK_TIMEOUT_SECONDS` 约束；上传失败/重试覆盖同前缀，不回滚已上传对象。
- 无新环境变量/桶；`gis-cog` 复用；不影响 `gis-models`/`gis-terrain`。

## 2. 新增算子：`convert_model_3d`（三维模型格式转换）

任务状态：**全部完成并验收**（原 `docs/TASKS.md` 第 3 节的条目均已完成并标记为 `[x]`）。

### 2.1 原任务要点（完成状态与落地说明）

- [x] **队列与白名单**：注册 `JobType.CONVERT_MODEL_3D="convert_model_3d"` 与 `ConvertModel3DHandler`；默认 Registry 为 **10 个算子**；控制面已加入 `ALLOWED_JOB_TYPES` 并路由到 **`heavy`**。
- [x] **任务/参数**：控制面校验源 `model_3d` 且 `rawKey` 非空、`targetFormat` 合法、`upAxis` 合法；预创建派生 `model_3d` 目标（`source_dataset_id=源 ID`、复制 `raw_key`/`srid`/`bbox`、`status=processing`），`job.dataset_id=targetDatasetId`，注入 `sourceDatasetId`/`targetDatasetId` 并补默认 `targetFormat=glb`、`scale=1.0`、`draco=false`；`outputName` 仅控制面命名，Worker 忽略。源数据集只读，Worker 以源数据集记录 `raw_key` 为准。
  - [x] `sourceDatasetId`/`targetDatasetId` 正整数且目标匹配；源/目标均 `model_3d`。
  - [x] `targetFormat`：`glb` | `gltf` | `obj` | `3dtiles`，默认 `glb`（去空白、小写）。
  - [x] `upAxis` 可选 `Y`/`Z`（输出上轴，默认 Y；Y→Z `(x,-z,y)`、Z→Y `(x,z,-y)`，位置/法线同转）；独立 GLB/GLTF/OBJ 源视为 Y-up，3D Tiles 源取 `asset.gltfUpAxis`（默认 Y）；目标 `3dtiles` 且结果 Z 时写 `asset.gltfUpAxis:"Z"`，Y 时省略。
  - [x] `scale` 有限数值 `>0`（默认 1.0，节点变换后作用于位置；拒绝 bool/字符串/NaN/Inf/≤0）；`draco` 布尔默认 false，**`true` 明确报错**（无 Draco 编码器，不静默忽略）；`outputName` 忽略；未知键忽略；非法参数在访问存储前失败。
- [x] **处理流程与产物**：
  - [x] 从 `gis-raw` 下载源 `raw_key` 到 `work_dir/input/source{suffix}`；后缀仅 `.glb/.gltf/.obj/.zip`；ZIP 经 `safe_extract_zip(MAX_ZIP_FILES, MAX_EXTRACT_BYTES)` 防 Zip Slip/Bomb。
  - [x] **实际实现为纯标准库（`model_convert_core.py`，无 GDAL/外部子进程/trimesh/pygltflib 依赖）**，不是原任务示例中的外部工具封装；`draco=true` 不支持。GLB/GLTF 2.x（accessors `byteStride`/组件类型/`normalized`、node `matrix`/TRS、多 primitive/材质、缺失法线计算、无索引）、OBJ（`v`/`vt`/`vn`/负索引/多边形扇形、ZIP 内 `mtllib` 的 `Kd`；裸 OBJ 忽略 `mtllib` + warning）、3D Tiles 包（`tileset.json` + `.glb/.gltf/.b3dm` 内嵌 GLB 合并；不支持内嵌 JSON glTF；`.pnts/.i3dm` 有可用内容时忽略 + warning）。
  - [x] 产物：`glb→model.glb`（`models/{t}/model.glb`）；`gltf→model.gltf`（buffer 为 `data:application/octet-stream;base64,...` 自包含）；`obj→model.obj`（`v`/`vn`/`f` 三角面、1 起索引、无 MTL/贴图）；`3dtiles→tileset.json + model.glb`（3D Tiles 1.1 单模型，root.transform/region，`content.uri=model.glb`，artifact `models/{t}/tileset.json`）。**复制路径**：仅源为 3D Tiles ZIP 且 `targetFormat=3dtiles`、`scale=1`、`upAxis` 缺省/Y、源 `gltfUpAxis=Y` 时，原样上传包根目录全部普通文件（不重写 tileset、不应用 root.transform、保留多瓦片；`copy:true`、`packagingMode=package_copy`，几何计数 0；`fileFormats`/`tileCount`/`assetVersion`/`geometricError` 等来自包检查，`sourceTileCount` 记录源瓦片数）。
  - [x] 上传 `gis-models` 前缀 `models/{targetDatasetId}`，仅 `output/convert` 文件；校验 bucket/prefix/file_count/入口 key/全部期望 key；`Content-Type` 由 `guess_content_type` 设置（`.glb`→`model/gltf-binary`、`.gltf`→`model/gltf+json`、`.json`→`application/json`；`.obj` 回退 `application/octet-stream`）。
  - [x] 回写：`status=ready`、`artifact_key` 按格式、`bbox`/`center_*` 优先源数据集有效值（center 缺失由 bbox 中心推导，alt 缺省 0.0）；单模型 `3dtiles` 源无 bbox 用默认 `[-0.01,-0.01,0.01,0.01]`/center `(0,0,0)`；其它格式源无定位时留空；复制路径优先 tileset 包围体；不写 `table_name`/`srid`/`source_dataset_id`；不改源数据集。
- [x] **测试**：`test_convert_model_3d.py` 120 项 + `test_convert_model_3d_integration.py` 4 项（共 124 项）；含非法参数、Draco 拒绝、ZIP Slip/Bomb、URI 穿越、损坏 GLB/GLTF、取消/失败清理、Worker 回写等（见下）。

### 2.2 验收结果（v1.4 最终门禁）

| 验证项 | 结果 |
| --- | --- |
| 默认 `pytest -q` | **562 passed, 42 skipped** |
| 开启真实 PG + unified + RabbitMQ + RustFS 全量 `pytest -q` | **602 passed, 2 skipped**（仅 Windows 符号链接权限 2 项 skip） |
| `ruff check .` / `ruff format --check .` | All checks passed；**63 files already formatted** |
| `tests/test_convert_model_3d.py` | **120 passed**（纯 stdlib，无需 GDAL） |
| `tests/test_convert_model_3d_integration.py` | **4 passed**（需 `GIS_TEST_UNIFIED_PG_DSN`；参数化 glb/gltf/obj/3dtiles，真实 unified PG + FakeStorage） |
| 注册表 | `test_default_registry_contains_all_ten_operators` 通过；`test_extrude_3dtiles.py` 的 `len(job_types())` 断言更新为 10 |

### 2.3 v1.4 live 关键数字（`convert_model_3d`，2026-12-21 晚）

- 上传 24 顶点/12 三角面 Y-up 单位立方体 GLB，形成源 **dataset 77**（`model_3d`，raw `raw/model_3d/c5ca6068386b4c2ca7a5d946cf784ab4.glb`）；控制面自动下发 **job 121 `package_3dtiles`** 成功（源 artifact `models/77/tileset.json`）。
- **job 122 `convert_model_3d`**：`targetFormat="gltf"`、`upAxis="Z"`、`scale=2.0`、`draco=false` → 目标 **dataset 78**（`sourceDatasetId=77`）；`heavy`、`succeeded`/`progress=100`，`startedAt=2026-12-21T10:49:10.35635Z`、`finishedAt=2026-12-21T10:49:10.413947Z`；目标 `ready`、`artifactKey=models/78/model.gltf`、bbox `[-0.01,-0.01,0.01,0.01]`、center `(0,0,0)`；`meta`：`sourceFormat=glb`、`targetFormat=gltf`、`upAxis=Z`、`sourceUpAxis=Y`、`axisRotated=true`、`scale=2.0`、`draco=false`、`vertexCount=24`、`triangleCount=12`、`fileCount=1`、`fileFormats=["gltf"]`。对象 `models/78/model.gltf`（`model/gltf+json`），glTF 2.0、buffer 为 data URI，位置分量绝对值=2.0。
- **job 123 `convert_model_3d`**：`targetFormat="3dtiles"`、未传 `upAxis`（默认 Y）、`scale=1.0`、`draco=false` → 目标 **dataset 79**（`sourceDatasetId=77`）；`heavy`、`succeeded`/`progress=100`，`startedAt=2026-12-21T10:49:10.918257Z`、`finishedAt=2026-12-21T10:49:10.992891Z`；目标 `ready`、`artifactKey=models/79/tileset.json`、bbox/center 同上；`meta`：`upAxis=Y`、`sourceUpAxis=Y`、`axisRotated=false`、`vertexCount=24`、`triangleCount=12`、`tileCount=1`、`assetVersion=1.1`、`fileCount=2`、`fileFormats=["glb"]`、`tilesetKey=models/79/tileset.json`。对象 `models/79/tileset.json`（`application/json`，`asset={version:"1.1"}`、无 `gltfUpAxis`、`content.uri="model.glb"`、root 有 transform）与 `models/79/model.glb`（`model/gltf-binary`，accessor0 min `[-1,-1,-1]`/max `[1,1,1]`）。
- DB：jobs 120/121/122/123 全部 `succeeded`/`progress=100`/`started_at`+`finished_at` 非空/worker `gis-processor-1-244056f4`；源 dataset 77 保持 `ready`/`models/77/tileset.json` 未改写。

### 2.4 已知限制

- 纹理/UV/顶点色/蒙皮/变形目标/动画不保留；仅支持索引三角图元（`mode=4`），三角形条带/扇等拒绝；Draco/meshopt 压缩源拒绝；无 Draco 输出（`draco=true` 报错）；OBJ 输出无 MTL/贴图；裸 OBJ 不能读取相邻 MTL。
- b3dm 仅支持 v1 内嵌 GLB，**不支持内嵌 JSON glTF**；`.pnts/.i3dm` 等非三角内容有可用内容时忽略并 warning，否则失败。
- 非复制 3D Tiles 源忽略 `root.transform`/层级变换并合并为单个模型，无 LOD；复制路径保留原包但几何计数为 0；`fileFormats` 单模型 `3dtiles` 为 `["glb"]`、`fileCount=2`；复制路径沿用包检查结果（如 `["b3dm","json"]`）。
- 纯 Python 全内存解析/序列化，无子进程，`TASK_TIMEOUT_SECONDS` 不适用；大模型/大 ZIP 受内存与 `MAX_EXTRACT_BYTES` 约束；取消靠 `ctx.check_cancelled` + Worker `finally` 清理 `work_dir`。
- 源 `raw_key` 仅 `.glb/.gltf/.obj/.zip`；源/目标必须 `model_3d`；目标由控制面预创建；只写 `models/{targetDatasetId}`；上传失败/重试覆盖同前缀，不回滚已上传对象；无新环境变量/桶。
- 安全：ZIP 只经 `safe_extract_zip`；glTF/OBJ 资源拒外部 URL/绝对路径/反斜杠/`..`/控制字符/符号链接/越界；b3dm 仅取内嵌 GLB；`draco` 非布尔、`scale` 非有限、`upAxis`/`targetFormat` 非法等在 IO 前拒绝。

## 3. 验收结果与验证命令

### 3.1 最终门禁（2026-12-21 晚，最终代码/最终镜像）

- 默认 `pytest -q` = **562 passed, 42 skipped**
- 真实依赖全量 `pytest -q`（`GIS_TEST_PG_DSN` + `GIS_TEST_UNIFIED_PG_DSN` + `GIS_TEST_RABBITMQ=1` + 真实 RustFS 三项）= **602 passed, 2 skipped**
- `ruff check .` = **All checks passed**；`ruff format --check .` = **63 files already formatted**
- 分文件：`test_imagery_tiles.py` **11 passed**、`test_imagery_tiles_integration.py` **1 passed**、`test_convert_model_3d.py` **120 passed**、`test_convert_model_3d_integration.py` **4 passed**、`test_extrude_3dtiles.py` 17、`test_extrude_integration.py` 1、`test_new_ops_integration.py` 6、`test_schema_v3_integration.py` 2。

```bash
# 默认测试（无需真实 PG/RabbitMQ/S3；GDAL 用例需可发现 GDAL）
pytest -q

# 专项：影像切片（本地无 gdal2tiles 时自动走 gdalwarp 回退；真实 GDAL）
pytest tests/test_imagery_tiles.py -q

# 专项：模型转换（纯 stdlib，无需 GDAL）
pytest tests/test_convert_model_3d.py -q

# 真实 unified PostGIS 集成（库名需含 test）
#   GIS_TEST_UNIFIED_PG_DSN=postgresql://user:pass@host:5432/gis_processor_unified_test
pytest tests/test_imagery_tiles_integration.py tests/test_convert_model_3d_integration.py -q

# 质量门禁
ruff check .
ruff format --check .
```

### 3.2 真实端到端联调与清理

- 最终镜像重启后 `readyz=200`，Worker `gis-processor-1-244056f4`，启动日志 `jobTypes` 10 个（`probe, ingest_vector, build_cog, build_imagery_tiles, build_terrain, package_3dtiles, extrude_3dtiles, convert_model_3d, clip, buffer`）；控制面 `:8081` 运行新代码（18:14 重启）。
- 影像切片：源 dataset 63 → 目标 76，job 120（heavy）自动消费；真实 `gdal2tiles` 路径；详情见 1.3。
- 模型转换：源 dataset 77（自动 package job 121）→ 目标 78（job 122，gltf/Z/scale 2）与目标 79（job 123，3dtiles/Y/默认）；全部 heavy 自动消费；详情见 2.3。
- 清理：本批 datasets 76/77/78/79、jobs 120–123、对应 outbox 行、`tiles/76` 全部瓦片、`models/77`/`models/78`/`models/79` 对象及源 raw GLB 均已删除；清理后 `gis-models` 为空。
- **保留**既有 datasets 40/60/63/64/65、jobs 64/106/107/108/109、outbox 104–107、`gis-cog` 的 `cog/63.tif`/`cog/65.tif`、`gis-raw` 5 个对象、`gis-terrain` 18 个对象、`layer_40`/`layer_60` 未被触碰；源 dataset 63 与 77 未被改写，其余既有数据保持原样；Worker 保持运行。
- 首次 live 运行曾因测试脚本对 z2 瓦片 y 坐标与一处 `tileCount` 键的断言错误失败（脚本断言问题，实际 y=1）；已修正并清理，最终运行全部通过（仅记录最终结果）。

## 4. 相关文件

- 实现：`src/gis_processor/handlers/build_imagery_tiles.py`、`src/gis_processor/handlers/convert_model_3d.py`、`src/gis_processor/handlers/model_convert_core.py`、`src/gis_processor/models.py`、`src/gis_processor/handlers/__init__.py`、`src/gis_processor/db/repository.py`（artifact 白名单）、`src/gis_processor/storage/s3_client.py`（`build_imagery_tiles_prefix`）
- 测试：`tests/test_imagery_tiles.py`、`tests/test_imagery_tiles_integration.py`、`tests/test_convert_model_3d.py`、`tests/test_convert_model_3d_integration.py`、`tests/test_new_ops_integration.py`（10 算子注册表）、`tests/test_extrude_3dtiles.py`（`len(job_types())==10`）
- 文档：`README.md` 5.10/5.11/15.5/16、`docs/TASKS.md`、本归档；v1.3 历史归档 `docs/archive/2026-12-20-completed.md`（未改动）
- 主契约（未因 v1.4 修改）：`docs/开发任务与接口契约.md` v1.2（V3 三层 Schema + V2 字段）
