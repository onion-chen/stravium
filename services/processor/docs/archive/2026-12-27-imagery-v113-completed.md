# 已完成任务归档：v1.13 数据工坊影像工具收敛与切片增强

> 来源：`docs/TASKS.md` v1.13（2026-12-27）｜状态：**已完成并验收**
> 控制面基线：`gis-console-server` commit `8498007`（`e3feee8` 下线 `toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata` 并升级 `toolbox_imagery_tiles`，数据工坊收敛为 **6 组 17 个**现行单职责工具；Flyway `V1`–`V11`）
> 默认 Registry：**41 个算子**（18 个既有 + **17 个现行单职责 `toolbox_*`** + **6 个废弃兼容 `toolbox_*`**）；`probe` 走 `light`，其余 **40 个**走 `heavy`。控制面新提交仅允许 17 个现行工具。

## 1. 任务与实现

### 1.1 升级 `toolbox_imagery_tiles`（多栅格 + 去黑边颜色 + 4326/3857 切片）

- **多输入拼接**：`ToolboxImageryTilesHandler` 允许 `inputPaths` 多项（单个目录/ZIP 展开出多幅栅格同样适用）；解析出的栅格数 >1 时在任务 scratch 执行 `gdalbuildvrt -overwrite <scratch>/imagery_tiles/merged.vrt <files...>`（`list[str]` 子进程，无 shell），用合并后的 VRT 统一 probe/切片；单幅直接处理不调用 `gdalbuildvrt`。VRT 合并失败或无有效输出抛中文 `HandlerError`。`summary` 增加 `merged`、`inputCount`（实际栅格文件数）；`bbox` 为并集 WGS84 范围。
- **按颜色去黑边（`nodataColor` + `nodataTolerance`）**：新增 `tileSrid` 之外的可选参数 `nodataColor`（`#RRGGBB`，空串/空白=不启用；输入小写会规范为大写）与 `nodataTolerance`（0..50，默认 5）。启用时在 8-bit RGB/RGBA 切片源上调用 `nearblack -of GTiff -nb 0 -near <tol> -color r,g,b -setalpha ... -o <out> <src>`，把与边界连通的近似目标色像素转为透明 Alpha；内部同色区域保持不变。2 波段灰度+Alpha 等非 3/4 波段渲染源先经 `gdal_translate -b ... -colorinterp red,green,blue[,alpha]` 扩展为 RGBA 再执行。JPG 不支持透明通道，透明区域按黑色合成并写 warning。
- **输出切片坐标系（`tileSrid`）**：仅允许 `3857`（默认）或 `4326`，接受 int/整数字符串/`EPSG:3857`/`EPSG:4326` 大小写与空白容错，其余中文报错。
  - `3857`：保持 Web Mercator XYZ 行为（`gdal2tiles --xyz --profile=mercator` 优先，缺失/失败回退逐瓦片 `gdalwarp -t_srs EPSG:3857 -te <米> -ts 256 256`）。
  - `4326`：WGS84 geodetic XYZ（与 `gdal2tiles --profile=geodetic --xyz` / Cesium `GeographicTilingScheme` 一致）：zoom 0 为 2 列×1 行（每瓦片 180°×180°），zoom z 时 x∈[0, 2^(z+1)-1]、y∈[0, 2^z-1]（y=0 在北），瓦片跨度 `180/2^z` 度；`gdal2tiles --profile=geodetic` 优先，回退逐瓦片 `gdalwarp -t_srs EPSG:4326 -te <度> -ts 256 256`。目录仍为 `{z}/{x}/{y}.{ext}`，输出 `srid=4326`、`bbox` 源 WGS84。
  - MBTiles：`tile_grid="geographic"`（4326）或 `"square"`（3857）写入，`tiles` 行仍按 TMS；metadata `description` 写实际 EPSG，并新增 `tileSrid`/`srid` 字段。
- **结果回写与摘要**：`result_json.srid` = `tileSrid`；新增顶层 `result_json["tileSrid"]`（经 `finalize_toolbox_job(result_extra=...)` 同步写入 `task-meta.json`）；`summary` 新增 `tileSrid`、`projection`（`EPSG:3857`/`EPSG:4326`）、`merged`、`inputCount`、`nodataColor`、`nodataTolerance`、`nodataApplied`，原有 `tileCount`/`tilesPerZoom`/`engine`/`primaryFile` 等保持不变。注册映射不变：`directory` → `gis-cog` `tiles/{id}`；`zip`/`mbtiles` 单文件 → `toolbox/{id}/...`。
- **参数校验**：`tileSrid`、`nodataColor`、`nodataTolerance` 均做严格校验并给出含参数名的中文 `HandlerError`；`minZoom`/`maxZoom`/`format`/`outputPackage`/`resampling` 及别名保持。`MAX_TERRAIN_TILES` 对两种坐标系的瓦片总数一致生效（超限自动降 `maxZoom`，min 层仍超限报错）。

### 1.2 下线 `toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`

- 标记为已废弃：从 `TOOLBOX_ACTIVE_JOB_TYPES` 移除（17 个现行）；加入 `TOOLBOX_LEGACY_JOB_TYPES`（与旧 3 个复合算子共 6 个：`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`）；`TOOLBOX_JOB_TYPES` 仍 23。
- **兜底 Handler 保留**：三个旧影像 Handler 继续注册在 Registry 末尾 legacy 区（Registry 仍 41 个算子），参数与行为不变，仅用于历史任务重试；控制面不再允许新提交（Worker 侧不做准入拦截，与既有废弃算子一致）。`toolbox_imagery_nodata`/`mosaic`/`clip` 的旧 e2e 测试保留并通过，证明历史重试兼容。
- 文档字符串/注释与 `models.py` 成员注释同步标注“已废弃：仅历史任务重试”。

### 1.3 涉及源码

- `src/gis_processor/handlers/toolbox_imagery.py`：`ImageryTileParams` 新字段与参数解析、新切片入口、废弃标注。
- `src/gis_processor/handlers/toolbox_imagery_process.py`：geodetic 瓦片范围/跨度、`plan_imagery_zooms(..., tile_srid=)`、`_generate_tiles_gdalwarp`/`_generate_tiles_gdal2tiles` 支持 4326、多输入 VRT、`nearblack` 去边、summary/MBTiles/top-level `tileSrid`。
- `src/gis_processor/handlers/toolbox_core.py`：17 现行 / 6 废弃 / 23 toolbox 常量；`finalize_toolbox_job` 新增可选 `result_extra`。
- `src/gis_processor/handlers/__init__.py`：注册表顺序（17 现行 + 6 legacy，共 41）。
- `src/gis_processor/models.py`：`JobType` 成员与值不变，仅加废弃注释。

## 2. 测试与门禁

- 新增/更新测试：
  - `tests/test_toolbox_imagery_split.py`（**46** 项）：parser 新字段/别名/非法值；多输入 3857（两幅相邻 RGB，`merged=True`、`inputCount=2`、瓦片集合与两幅颜色覆盖）；4326 geodetic（全球 z=2 恰 32 张 `2/{0..7}/{0..3}.png`，四象限像素验证方向）；`nodataColor` PNG（边框透明、中心保留、内部同色块保留）与 JPG（黑底+warning）；handler 入口非法参数；原 mosaic/clip/nodata 端到端用例全部保留。
  - `tests/test_toolbox_core.py`：计数改为 17/6/23，新增断言验证 3 个旧影像工具仅 legacy、legacy 恰为 6 个、默认注册表 41 个且全部 toolbox/legacy 类型均注册。
  - `tests/test_toolbox_integration.py`（**22** 项）：E2E 目录收敛为 17 主 + 8 变体，新增 `imagery_tiles_multi_4326`、派生数据集 srid 推导、preflight 探针、GDAL 生成器、离线 `--gen-only` 与下线 key 拒绝。
  - 未改但回归通过：`test_toolbox_imagery.py`（58）、`test_new_ops_integration.py` 注册表集合、`test_ingest_imagery_tiles.py`/`test_extrude_3dtiles.py` 的 41 断言。
- **全量 `pytest -q`：2700 passed, 58 skipped**（基线 2670 passed / 58 skipped，+30 项；skip 为未配置真实 PostGIS/RustFS/RabbitMQ 或平台无法建符号链接的既有用例）。
- **`ruff check .` / `ruff format --check .` 通过**（147 files already formatted）。

## 3. 真实联调验证（2026-12-27 21:55–21:57 CST）

- **镜像构建**：`scripts/dev_worker_container.ps1 -Action build -PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple` → 新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）；旧运行镜像保留为 `gis-processor:0.1.0-v20`（ID `37944cf0de44`），默认回滚目标指向 v20。
- **19090 预检**（`-Action preview -NoBuild`）：`/healthz`、`/readyz` 200；`service.started.jobTypes` **41 个**（18 既有 + 17 现行 + 6 废弃兼容）；容器内校验 `17 active / 6 legacy / 23 total toolbox`、Node `v24.22.0`、`toolbox-node` 模块与包装脚本、Python 依赖（laspy 2.7.0 / Pillow 12.3.0）、`/app/toolbox` bind mount 可读写均通过；预检容器自动删除。
- **cutover**：`-Action cutover -NoBuild` 成功，新 Worker 启动并置 ready，新镜像打 `gis-processor:0.1.0-v21` 标签；未实跑 rollback（v20 回滚镜像保留）。
- **E2E 主集**（`work/e2e_toolbox_report_v113_main.json`，run `v113_main`，`--with-failure-check --cleanup`）：**24/24 通过 + 失败检查通过**（OSGB 无真实样例 skip、Node/包装器工具链检查通过；jobs 288–311 成功，失败检查 job 312 与派生 dataset 233 最终 failed 并写 `toolboxError`）。其中新变体 `imagery_tiles_multi_4326`（job 307，dataset 230）：`tileSrid=4326`、`merged=true`、`inputCount=2`、`nodataColor=#000000`、`nodataApplied=true`、产出 `0/1/0.png` 与 `1/3/0.png`、注册 `gis-cog` `tiles/230`、派生数据集 srid=4326。清理 `{jobs:25, datasets:19, s3_objects:35, local_dirs:26, errors:[]}`。
- **E2E dataset 模式**（`work/e2e_toolbox_report_v113_dataset.json`，run `v113_dataset`，`--only dataset_reproject,dataset_transform --cleanup`）：**2/2 通过**（jobs 313–314；源数据集 40/138 逐字段不变）；清理 `{jobs:2, datasets:0, s3_objects:0, local_dirs:3, errors:[]}`。
- 两次 E2E 的运行时引擎均为 `gdalwarp`（`summary.engine=gdalwarp`）；本机与容器均未使用 `gdal2tiles` 分支。

## 4. 已知边界与未覆盖项

- **多输入合并**：仅 `gdalbuildvrt` 拼接（不重投影/不做跨 CRS 对齐）；输入需相互兼容，VRT 失败时任务失败并给出原因。`inputCount` 按解析出的栅格文件数计。
- **`tileSrid=4326`**：采用 geodetic XYZ 网格（z0 2×1、z 时 x 为 2^(z+1) 列、y 为 2^z 行）；与 Web Mercator 网格层级不同，瓦片总数与切片边界不同；MBTiles 仍按 TMS 行号存储（`metadata.scheme=tms`），不能直接按 URL 模板由 Cesium 读取。
- **`nodataColor`**：只处理与边界连通的近似目标色；内部同色区域不透明保留；JPG 无 Alpha（透明区域按黑色合成并 warning）；`nodataTolerance` 0..50。
- **`gdal2tiles` 路径**：本机与 `gis-processor:0.1.0-v21` 容器运行时均回退到 `gdalwarp`；`--profile=geodetic --xyz` 与 x_limit 过滤仅由单元测试/静态逻辑覆盖，未在真实 `gdal2tiles` 可执行文件上实跑。
- **OSGB 真实样例**：仓库与镜像不含真实 `.osgb` 数据，E2E 默认 skip 任务、仅校验 Node 24 与转换器工具链。
- **控制面 HTTP/RabbitMQ**：本次 E2E 沿用直插 `gis_jobs`/派生 `gis_datasets` 的本地联调方式，未覆盖真实管理员 JWT 提交与 Outbox→RabbitMQ 路径；控制面单测（`gis-console-server` `e3feee8`）覆盖工具目录 17、参数规范化与废弃类型拒绝。
- **rollback 实跑**：本次仅保留 v20 镜像并验证 cutover 成功，未执行 `-Action rollback` 实测。
- **历史/兼容**：三个旧影像单职责工具仅保留 Handler 供历史重试；控制面拒绝新提交。旧复合 `toolbox_imagery_process` 的 `operation=tile` 仍默认 3857/不启用 nodata，且其 `_run_tile` 结果现在也附带顶层 `tileSrid=3857` 与新增 summary 键（向后兼容超集）。
