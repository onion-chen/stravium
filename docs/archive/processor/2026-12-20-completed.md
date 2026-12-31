# 已完成任务归档：2026-12-20

> 来源：`docs/TASKS.md`（v1.3 增量）｜状态：**已完成并验收**（2026-12-20 晚）
> 控制面基线：`gis-console-server`（Flyway `V1`–`V4` + `extrude_3dtiles` 白模算子）
> 主契约仍为 [`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.2**（V3 三层 Schema + V2 字段）；本文件只归档 v1.3 新增算子任务及其验收，不修改主契约。
> 关联说明：[`../../README.md`](../../README.md) 第 5.9 节（算子）、第 15.5 节（v1.3 验收记录）、第 16 节（已知限制）。

## 1. 新增算子：`extrude_3dtiles`（矢量面按属性高度挤出白模）

任务状态：**全部完成**（原 `docs/TASKS.md` 的全部条目均已完成、验收并标记为 `[x]`）。

### 1.1 原任务要点（完成状态）

- [x] **队列与白名单**：注册 `models.JobType.EXTRUDE_3DTILES="extrude_3dtiles"` 与 `Extrude3DTilesHandler`；默认 Registry 为 **8 个算子**；控制面白名单包含 `extrude_3dtiles`，路由到重队列 **`heavy`**（`gis.jobs.heavy`）。
- [x] **任务/数据集模型**：控制面 `GisJobServiceImpl.submit` 校验参数并**预创建派生 `model_3d` 目标数据集**（`source_dataset_id=源矢量 ID`、`bbox=源 bbox`、`status=processing`）；`job.dataset_id` 设为该目标 ID，`params_json` 注入 `sourceDatasetId`/`targetDatasetId`；`targetDatasetId` 是产物回写目标；源矢量数据集只读。
- [x] **输入参数（`gis_core.gis_jobs.params_json`，严格校验）**：
  - `sourceDatasetId`/`targetDatasetId`：正整数；源表为白名单 `gis_data.layer_{sourceDatasetId}`（严禁直接拼接用户输入表名）；目标必须等于 `job.dataset_id`/`ctx.dataset.id`。
  - `heightField`（必填）：正则 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`，且必须存在于源表 `information_schema.columns`。
  - `baseHeightField`（可选）：同字段名正则；列不存在时按 `0.0` 并写 warning，不失败。
  - `heightScale`（默认 `1.0`）：有限数值且 `> 0`；`defaultHeight`（默认 `10.0`）：有限数值且 `>= 0`。
  - `color`（默认 `#E2E8F0`）：`#RGB`/`#RRGGBB`，规范化输出大写 `#RRGGBB`。
  - `heightField` 空/非数值/负值回退 `defaultHeight`；`baseHeightField` 空/非数值回退 `0.0`；数值字符串（如 `"10.5"`）按数值处理；非法字段名/越界 ID/目标不一致/源非 vector/目标非 model_3d/无有效面/空参数等均拒绝。
- [x] **处理流程**：
  - 通过 `PostgresRepository.export_vector_features(table)` 只读导出 `ST_AsGeoJSON(t.geom)::json` 与 `(to_jsonb(t) - 'geom')`；表名由正整数经 `sql.Identifier` 白名单引用，无用户列名拼接。
  - `extrude_mesh.py`（纯 Python）：WGS84→以源数据集 bbox 中心为原点的局部 ENU（WGS84/ECEF，米制，Z 向上）；外环 CCW/孔环 CW，混合三角化：优先桥接 + 耳切（最少 `n + 2h - 2` 个三角形，常见矩形/带孔矩形/凹多边形结果简洁）；若耳切结果未通过“面积 + 三角形数”双重校验，则自动回退到垂直条带分解（even-odd 奇偶配对，每个凸梯形切 2 个 CCW 三角形），保证任意多孔/凹多边形鲁棒（支持孔洞/凹多边形/MultiPolygon）；每要素生成底面、顶面、侧墙（平顶、统一高度）。
  - `extrude_3dtiles.py` 生成 **3D Tiles 1.0**：`asset:{version:"1.0",gltfUpAxis:"Z"}`；`root.transform=enu_to_ecef_transform(origin_lng, origin_lat, 0.0)`；root `boundingVolume.region`（WGS84 弧度 + 实际高程上下界）；每分块 `.b3dm` 内嵌 glTF 2.0 GLB（`POSITION`/`NORMAL`/`_BATCHID` UNSIGNED_SHORT/`indices` UNSIGNED_INT、PBR `baseColorFactor`、`doubleSided`）；Feature Table `BATCH_LENGTH` + Batch Table 业务属性（排除 `geom`/`ogc_fid`，保留 height/base 等非系统属性）。
  - 按 **32 要素 / 20000 三角面**分块；单块 root 直接 `content.uri="tiles/0.b3dm"`，多块 root `children` 带各块 region/内容；b3dm 内嵌 GLB 起始偏移 8 字节对齐。
  - 通过既有 `ctx.storage.upload_directory` 写 `gis-models` 前缀 `models/{targetDatasetId}`；校验上传结果 bucket/prefix/file_count/入口 key。
  - 回写**派生目标数据集**：`status=ready`、`artifact_key=models/{targetDatasetId}/tileset.json`、`bbox`（优先源数据集 bbox）、`center_lng/lat`、`center_alt=(minElevation+maxElevation)/2`、`meta_json`；不回写源矢量数据集/源表。
- [x] **安全与测试**：
  - 无 GDAL/外部子进程（纯 Python + DB 只读）；不读取 `gis-raw`、不访问 `public`、不接受路径/`/vsi*`/表名或列名原样 SQL；字段名正则 + 实际列校验；表名白名单；取消通过 `ctx.check_cancelled` 在导出/构建/上传阶段检查；产物只写任务 `output/models/` 后上传，任务目录由既有 Worker 清理；上传结果校验。
  - 自动化：`tests/test_extrude_3dtiles.py`、`tests/test_extrude_integration.py`、注册表测试更名/扩展；真实控制面 + Worker 联调通过（详见下）。

### 1.2 验收结果

| 验证项 | 结果 |
| --- | --- |
| 默认 `pytest -q` | **431 passed, 37 skipped**（2026-12-20 晚） |
| 开启真实 PG + unified + RabbitMQ + RustFS 全量 `pytest -q` | **466 passed, 2 skipped**（最终代码上重跑；仅 Windows 当前权限无法创建符号链接的 2 项，Linux 可执行） |
| `ruff check .` | **All checks passed** |
| `ruff format --check .` | **55 files already formatted** |
| `tests/test_extrude_3dtiles.py` | **17 passed**（默认环境；复杂凹/带孔/双孔/120 边/星形三角化面积、b3dm/GLB/Batch Table/法线/绕序/root transform、70 要素分块 `(32,32,6)`、空/退化拒绝、默认 8 算子注册、Handler 成功回写/FakeStorage 上传、负值/null/文本/数值字符串高度与 base 回退、base 列缺失 warning、非法参数/字段/类型/取消、JobProcessor 端到端回写） |
| `tests/test_extrude_integration.py` | **1 passed**（需 `GIS_TEST_UNIFIED_PG_DSN`；真实 PostGIS `gis_data.layer_{source}` 含带孔 Polygon/MultiPolygon/Polygon/Point/LineString，经真实 `PostgresRepository`/`JobProcessor` 执行，校验目标派生数据集回写、源只读、b3dm/GLB/Batch Table/实际高程/颜色/分块、无 `public` 访问） |
| 其它相关回归 | `test_new_ops_integration.py` **6 passed**（注册表测试已更新为 `test_default_registry_contains_all_eight_operators`，加入 `extrude_3dtiles`）；`test_schema_v3_integration.py` **2 passed** |

自动化覆盖说明：`test_extrude_3dtiles.py` 不依赖 GDAL 子进程，默认环境即可运行；`test_extrude_integration.py` 使用真实统一 PG + FakeStorage（验证上传内容/前缀，不访问真实 S3）。真实 S3 写入由下方 live 联调复核。

### 1.3 v1.3 真实端到端联调（最终镜像，2026-12-20 晚）

环境：最终镜像重建并重启 Worker（`gis-processor-1-6fb53651`）后 `readyz=200`；Worker 启动日志 `jobTypes` 含 **8 个算子**：`probe, ingest_vector, build_cog, build_terrain, package_3dtiles, extrude_3dtiles, clip, buffer`。控制面 `:8081` 可用。

- 控制面 multipart 上传 3 要素 GeoJSON（**源 dataset 70**）；控制面自动下发 `ingest_vector` **job 114**，Worker 自动消费 `succeeded`。
- 提交 `extrude_3dtiles`：`heightField="height"`、`baseHeightField="base_z"`、`heightScale=1.0`、`defaultHeight=20.0`、`color="#DDE6F0"`；控制面自动创建派生目标 **dataset 71**（`category=model_3d`、`sourceDatasetId=70`），并将 `sourceDatasetId=70`/`targetDatasetId=71` 注入 `params_json`，**job 115** 路由 `heavy`；Worker `gis-processor-1-6fb53651` 自动消费，**`succeeded`、`progress=100`**，`startedAt=2026-12-20T12:20:31.997902Z`、`finishedAt=2026-12-20T12:20:32.095185Z`。
- 目标 dataset 71：`status=ready`、`artifactKey=models/71/tileset.json`、`bbox=[116.4, 39.9, 116.51, 39.98]`、`center=(116.455, 39.94, 17.5)`；源 dataset 70 仍 `ready` 且无 artifact。
- `meta_json`：`featureCount=3`、`triangleCount=68`、`heightMin=20`、`heightMax=30`、`baseHeightMin=0`、`baseHeightMax=5`、`elevationMin=0`、`elevationMax=35`、`fallbackHeightCount=2`、`fallbackBaseCount=1`、`tileCount=1`、`fileCount=2`、`origin={lng:≈116.455, lat:39.94, alt:0}`；其余按实现写入（见 README 5.9）。
- `gis-models` 对象精确为：
  - `models/71/tileset.json`（`application/json`）
  - `models/71/tiles/0.b3dm`（`application/octet-stream`，**7492 字节**）
- 解析 `0.b3dm`：`BATCH_LENGTH=3`；Batch Table 含 `name`/`base_z`/`height`；GLB 的 z 层 `{0, 5, 20, 25, 35}`；`root.transform` 与 ENU→ECEF 一致；`root.content.uri="tiles/0.b3dm"`；材质色 `#DDE6F0`。
- 最终镜像复测全部断言通过后清理；早期首次复测曾因测试脚本浮点字面量断言失败（已清理，结果已由本次最终复测替代）。
- 清理：本批 source/target（dataset 70/71）、job 114/115、对应 `gis_core.gis_outbox` 行、`gis_data.layer_70` 表、`models/71` 对象及 raw 对象均已删除；**保留**本机其他数据：datasets 40/60/63/64/65、jobs 64/106/107/108/109、outbox 104–107、raw 对象 5 个、`layer_40`/`layer_60` 未被触碰；清理后 `gis-models` 无对象。

**关键数字（v1.3 live 摘要）**：源 dataset **70** → 目标 dataset **71**；`ingest_vector` job **114**、`extrude_3dtiles` job **115**（`heavy`；`startedAt=2026-12-20T12:20:31.997902Z`、`finishedAt=2026-12-20T12:20:32.095185Z`）；`featureCount=3`、`triangleCount=68`、`heightMin=20`/`heightMax=30`、`baseHeightMin=0`/`baseHeightMax=5`、`elevationMin=0`/`elevationMax=35`、`fallbackHeightCount=2`、`fallbackBaseCount=1`、`tileCount=1`、`fileCount=2`、`bbox=[116.4, 39.9, 116.51, 39.98]`、`center=(116.455, 39.94, 17.5)`、`origin={lng:≈116.455, lat:39.94, alt:0}`；`models/71/tileset.json` + `models/71/tiles/0.b3dm`（7492 字节）；`BATCH_LENGTH=3`、Batch Table `name/base_z/height`、GLB z 层 `{0, 5, 20, 25, 35}`、颜色 `#DDE6F0`；自动化门禁 **431 passed / 37 skipped**（默认）、**466 passed / 2 skipped**（真实依赖全量）、**55 files**（ruff format）。

### 1.4 验证命令

```bash
# 默认测试（无需真实 PG/RabbitMQ/S3；需要可发现的 GDAL 以运行真实 GDAL 用例）
pytest -q

# extrude 专项（默认环境可运行，纯 Python/DB fake）
pytest tests/test_extrude_3dtiles.py -q

# 真实 PostGIS + unified 集成（需测试库，库名含 test）
#   GIS_TEST_UNIFIED_PG_DSN=postgresql://user:pass@host:5432/gis_processor_unified_test
pytest tests/test_extrude_integration.py -q

# 质量门禁
ruff check .
ruff format --check .
```

可选：设置 `GIS_TEST_PG_DSN`、`GIS_TEST_UNIFIED_PG_DSN`、`GIS_TEST_RABBITMQ=1`、`GIS_TEST_S3_ENDPOINT`/`GIS_TEST_S3_ACCESS_KEY`/`GIS_TEST_S3_SECRET_KEY` 后运行全量 `pytest -q`（见 README 15.2）。

### 1.5 已知限制

- **平顶白模**：每个面统一高度挤出，仅底面+顶面+侧墙；无逐顶点高度、坡度/屋顶细节、门窗等建筑结构；顶/底高度由属性字段与 base 字段决定。
- **无 LOD**：仅单层分块（每块 ≤32 要素/≤20000 三角面；单个超大要素可独立超过面数阈值）；无隐式/显式多级 LOD。`geometricError` 单块为 `0.0`，多块为 `max(1.0, elevationMax-elevationMin)`，仅作最小兜底，不代表真实屏幕空间误差。
- **局部 ENU 近似**：以源数据集 bbox 中心为原点做局部切平面投影（WGS84/ECEF→ENU，Z 向上，`origin.alt=0`）；大范围或跨半球数据存在曲率失真；不适用于高精度测绘。
- **输出格式**：3D Tiles 1.0 + `.b3dm`（内嵌 glTF 2.0 GLB），不是 3D Tiles 1.1 的 `.glb` 瓦片；不生成外部 glTF 文件；Batch Table 收录全部非系统业务属性（`geom`/`ogc_fid` 除外），大属性列会增大 b3dm。
- **性能/内存**：源表经一次 `export_vector_features()` 全量读入内存（无分页/流式）；三角化/GLB/b3dm 构建为纯 Python 单线程 CPU 密集；大要素表/复杂多边形可能带来内存与耗时压力，需控制源数据规模或上调 heavy 资源。
- **输入范围**：仅 `Polygon`/`MultiPolygon`；点/线跳过并计数（`skippedNonPolygonCount`），无效/退化几何跳过并计数；全部无面/无有效面失败；不会自动修复拓扑或 CRS（依赖 `gis_data.layer_*` 已是 EPSG:4326）。
- **回写与重试**：仅回写控制面预创建的派生 `model_3d` 目标；目标/源类别不符、参数/字段非法、构建或上传校验失败会按 Worker 重试/耗尽流程处理；失败/重试不会回滚已上传的部分对象，重试覆盖同前缀；若旧分块比新分块多，旧 b3dm 不会自动删除（需控制/清理）。不改源矢量表/源数据集；`source_dataset_id` 由控制面写入，Worker 不写。旧契约表缺 `center_*` 时中心点写回被跳过（目标 `artifact_key` 仍写唯一成品列）。
- **安全边界**：不调用 GDAL/外部子进程；不读取 `gis-raw`、不访问 `public`；`export_vector_features` 仅接受白名单表并只读；字段名仅作为属性/校验，不拼 SQL；无新环境变量/新桶；依赖既有 `gis-models` 桶与 `upload_directory` 安全约束。
- **测试边界**：真实 RustFS 自动化测试不覆盖 `gis-models` 上传；`test_extrude_integration.py` 用 FakeStorage，真实 S3 目录上传由 2026-12-20 晚 live 联调验证；Windows 下 2 个符号链接用例因权限 skip（Linux 可运行）。

### 1.6 关联文件

- 实现：`src/gis_processor/handlers/extrude_3dtiles.py`、`src/gis_processor/handlers/extrude_mesh.py`、`src/gis_processor/db/repository.py`（`export_vector_features`）、`src/gis_processor/models.py`（`JobType.EXTRUDE_3DTILES`）、`src/gis_processor/handlers/__init__.py`
- 测试：`tests/test_extrude_3dtiles.py`、`tests/test_extrude_integration.py`、`tests/test_new_ops_integration.py`（8 算子注册表）
- 文档：`README.md` 5.9/15.5/16、`docs/TASKS.md`、本归档；
- 主契约（未因 v1.3 修改）：`docs/开发任务与接口契约.md` v1.2（V3 三层 Schema + V2 字段）。
