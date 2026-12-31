# 异步计算面接口契约（`services/processor`）

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.14 |
| 更新日期 | 2026-12-31 |
| 文档状态 | 现行真源 |
| 适用范围 | `services/processor`（独立异步空间计算与数据入库 Worker，探针端口 `9090`） |
| 对应控制面 | `services/console-server`（`V1`–`V13`；影像切片支持 `inspect-crs` 自动探测与手动指定 `sourceSrid`；数据工坊 6 组 17 个现行单职责工具） |
| 服务职责 | GDAL 子进程隔离、无公网入口、双队列隔离；Registry 41 个算子 = 18 个既有 + 17 个现行单职责 `toolbox_*` + 6 个废弃兼容 `toolbox_*`，heavy 40 个 |
| 活跃待办 | 仅在 [TASKS.md](../TASKS.md) 维护（本文档只存稳定契约真源） |

## 1. 队列路由与消息格式

| `job_type` | `gis_jobs.queue` | RabbitMQ 队列名 | 备注 |
|---|---|---|---|
| `probe` | `light` | `gis.jobs.light` | 轻量探测 |
| `ingest_vector`、`build_cog`、`build_imagery_tiles`、`ingest_imagery_tiles`、`build_terrain`、`ingest_terrain_tiles`、`package_3dtiles`、`extrude_3dtiles`、`convert_model_3d`、`ingest_three_model`、`ingest_gravity_field`、`build_geology_model`、`reproject`、`simplify`、`contour`、`clip`、`buffer` | `heavy` | `gis.jobs.heavy` | 重型异步算子（共 17 个） |
| 23 个 `toolbox_*`（17 个现行单职责工具 + 6 个废弃兼容，见 §8） | `heavy` | `gis.jobs.heavy` | v1.13 数据工坊（控制面 6 组 17 个现行工具）；全部 `heavy`（合计 40 个 heavy / 41 个算子） |

- 死信队列（DLQ）：`gis.jobs.dlq`；消息头透传 `X-Trace-Id`（与 `traceId` 一致）。
- 消息体 JSON（camelCase）：`{ "jobId": 1001, "datasetId": 12, "jobType": "build_terrain", "traceId": "..." }`。对 `toolbox_*` 任务，`workspace` 输入且 `registerAsDataset=false` 时 `datasetId` 可为 `null`（`job.dataset_id` 为空），其余算子仍要求正整数。
- 单机模式（`QUEUE_BACKEND=postgres`）：轮询 `gis_core.gis_jobs`（`FOR UPDATE SKIP LOCKED`）。
- 派生算子（`extrude_3dtiles` / `build_imagery_tiles` / `convert_model_3d` / `reproject` / `simplify` / `contour`）：`job.dataset_id` 为控制面预创建的派生目标 ID，`params_json` 含 `sourceDatasetId` 与 `targetDatasetId`，源数据集只读。
- 直接重任务（`ingest_imagery_tiles` / `ingest_terrain_tiles` / `ingest_three_model` / `ingest_gravity_field` / `build_geology_model`）：`job.dataset_id` 为源数据集 ID，回写同一数据集。

## 2. 数据库表契约（库 `gis_console`，V3 三层 Schema）

- `public`：认证与 API Key（**`gis-processor` 禁止访问**）。
- `gis_core`：
  - `gis_datasets`：`id`、`tenant_id`、`source_dataset_id`、`file_size_bytes`、`name`、`category`（V7 五类：`vector` | `imagery` | `terrain` | `model_3d` | `gravity_field`；v1.9 新增 `geology`）、`raw_key`、`artifact_key`、`table_name`、`srid`、`bbox`（`double precision[4]`）、`center_lng/lat/alt`、`meta_json`（`jsonb`）、`status`（`processing` | `ready` | `failed`）。
- `gis_jobs`：`id`、`tenant_id`、`dataset_id`（`toolbox_*` 可为 NULL）、`job_type`、`queue`、`params_json`、`status`（`pending` | `running` | `succeeded` | `failed` | `canceled`）、`progress`、`worker_id`、`lease_until`、`retry_count`、`error_message`、`trace_id`、`idempotency_key`、`started_at`、`finished_at`、`created_at`、`updated_at`；V11 新增 `task_name`（`varchar(160)`，任务显示名）、`output_dir`（`varchar(500)`，相对 dataDir 的输出目录）、`result_json`（`jsonb NOT NULL DEFAULT '{}'`，计算面回写的产物摘要；Worker 在旧库缺列时跳过回写）。索引 `idx_gis_jobs_type_created (job_type, id DESC)`。
- `gis_toolbox_settings`（V11）：`id`、`tenant_id`（单租户默认 0，唯一）、`data_dir`（`varchar(500) NOT NULL`，数据工作根目录绝对路径）、`auto_create_subdirs`（`boolean`，默认 true）、`created_at`、`updated_at`。控制面无行时回退其配置 `toolbox.default-data-dir`（`TOOLBOX_DATA_DIR`，默认 `./data/toolbox`）。Worker **不读取**该表；dataDir 由任务 `params_json.dataDir` 下发。
  - `gis_outbox` / `gis_layers`：控制面专用，**Worker 不访问**。
- `gis_data`：`layer_{dataset_id}`（EPSG:4326，几何列 `geom`，建 GIST 索引）。

## 3. RustFS 五桶权限与对象 Key 规范

| 桶名 | 权限 | 对象 Key 规范（严禁绝对路径） |
|---|---|---|
| `gis-raw` | 只读 | 读取 `gis_datasets.raw_key` |
| `gis-cog` | 读写 | 影像 COG `cog/{id}.tif`；栅格切片 `tiles/{id}/{z}/{x}/{y}.{ext}`；重力数据（默认桶 `S3_GRAVITY_BUCKET=gis-cog`）`gravity/{id}/manifest.json` + `frames/XXXX.f32` |
| `gis-terrain` | 读写 | 地形切片 `terrain/{id}/layer.json` 及 `.terrain` / Terrain-RGB 切片 |
| `gis-models` | 读写 | 3D Tiles/转换 `models/{id}/...`；Three.js 单体模型 `three/{id}/{entryFile}`；钻孔地质模型 `geology/{id}/...`（`artifact_key = "geology/{id}"`） |
| `gis-styles` | 无权限 | 严禁访问 Mapnik 样式桶 |

## 4. 安全红线

- GDAL / 外部工具一律以独立子进程执行，超时强杀并清理临时目录 `work_dir`。
- **严禁**将外部 `/vsicurl/`、`/vsis3/`、`/vsizip/` 等虚拟路径直接传递给子进程作为输入源；先下载至本地工作目录再处理。
- ZIP 解压严格校验防 Zip Slip（`..`、绝对路径、符号链接）与 Zip Bomb（`max_zip_files`、`max_extract_bytes`）。
- 矢量目标表名只允许由正整数 `dataset_id` 生成 `gis_data.layer_{dataset_id}`。
- 严禁在代码中硬编码或提交任何口令、密钥或 `.env`。

## 5. `build_geology_model` 产物契约（v1.9）

- 任务为直接重任务：`job.dataset_id == dataset.id`，`dataset.category == "geology"`，`params_json.srid` 必填（支持 EPSG:4326/4490/3857、WGS84 UTM 326xx/327xx、CGCS2000 高斯-克吕格 4491–4554）；`interpolation` 支持 `kriging`（默认）/ `rbf` / `idw`，`gridSize` 默认 `100`（2..500；控制面 10..500），`bufferRatio` 默认 `0.1`（0..1，各轴外扩比例）；`schemeId` 仅透传到 `parameters`/`schemeId`，Worker 不访问配色表。
- 输入仅从 `gis-raw` 读取 `dataset.raw_key`，支持双表 ZIP（`collar.csv` + `strata.csv`）、双 Sheet XLSX 与规范单表 CSV/XLSX；ZIP 必须经安全解包（防 Zip Slip / 符号链接 / Zip Bomb）。
- 质检：`collar.hole_id` 唯一、分层外键完整、`0 <= top_depth < bottom_depth <= total_depth`、相邻层不重叠、`layer_seq` 孔内唯一正数；缺芯（孔口/层间/孔底）输出 `warnings[]` 不阻断；无任何分层的钻孔输出 Warning 并从插值采样中排除（保留于 `boreholes.json` 与 `boreholeCount`，`modeledBoreholeCount` 记录参与建模孔数）；至少 3 个非共线建模钻孔。缺失地层在对应孔处厚度归零；缺芯间隙由下伏层吸收以保证连续。跨孔同 `stratum_code` 的 `stratum_name`/非空 `lithology_code` 必须一致。
- 产物仅写入 `gis-models` 桶 `geology/{datasetId}/`：
  - `manifest.json`：`name`、`origin`（`{lng,lat,alt}`）、WGS84 `bbox`/`bboxWgs84`、真 ENU `enuBbox`、glTF Y-up `bboxEnu`/`gltfBbox`/`localBbox`、`elevationRange`、有序 `strata[]`（`index` 从 1 开始、`stratumCode`、`stratumName`、`lithologyCode`、`glbPath`、`averageThickness`、`thickness:{min,max,mean}`、`topElevation/bottomElevation:{min,max,mean}`、`holeCount`、`vertexCount`、`triangleCount`）、建模参数（`parameters`/`params`）、`grid` 与 `surfaces` 元数据、`warnings[]`；
  - `boreholes.json`：标准化钻孔（WGS84 + ENU + glTF 坐标、分层明细、`survey: []`、`dip: -90`）；
  - `model.glb`：按地层具名节点整合的封闭实体总模型；
  - `strata/{index}_{stratumCode}.glb`：逐地层独立封闭实体（`+X=East, +Y=Up, -Z=North`，顶底面 `(east,north)`、侧面 `(周长 s, 绝对高程 y)` 米制 UV）；
  - `surfaces.bin`：小端 Float32、行优先，形状 `[stratumCount, 2, gridSize, gridSize]`，维度 1 为 `[top,bottom]` 绝对高程（米），行自北向南、列自西向东。
- 回写：`artifact_key = "geology/{datasetId}"`、`srid = 4326`、模型 WGS84 `bbox`、`center_lng/lat/alt = origin`、`meta_json`（含 `boreholeCount`/`holeCount`、`modeledBoreholeCount`、`stratumCount`/`strataCount`/`layerCount`、`interpolation`/`parameters`、`schemeId`、`warnings`、`origin`、`elevationRange`、`manifestKey`/`modelGlb`/`boreholesFile`/`surfacesFile`/`fileCount`/`totalBytes` 等）及 `status = "ready"`。`artifact_key` 精确为无尾斜杠前缀；`bbox` 为插值模型范围（`boreholeBbox` 另列全部孔口范围）。

## 6. `ingest_imagery_tiles` 产物契约（v1.10）

- 任务为直接重任务：`job.dataset_id == dataset.id`，`dataset.category == "imagery"`，`raw_key` 必须为 `gis-raw` 内 `.zip` 预切片瓦片包；`params_json` 完全忽略（可为 `{}` 或任意键）。ZIP 经 `safe_extract_zip` 安全解包，受 `MAX_ZIP_FILES` / `MAX_EXTRACT_BYTES` 限额。
- 布局：全部瓦片必须位于同一瓦片根目录（支持根目录、单层/多层顶层目录包裹，或 `tiles/` 子目录），成员名必须为 `{z}/{x}/{y}.{png|webp|jpg}`（扩展名大小写不敏感，上传统一小写）；`0 <= z <= 22`、`0 <= x,y < 2^z`、文件非空；同一包内仅允许一种瓦片格式。非瓦片形状的额外文件（README/HTML/预览图等）不参与上传，隐藏文件与 `__MACOSX` 忽略。
- 可选元数据：瓦片根目录或其上层目录的 `tilemapresource.xml`（TMS 能力文档，拒绝 `DOCTYPE`/`ENTITY`，限制大小）与 `metadata.json`（TileJSON 风格 `bounds`/`scheme`/`minzoom`/`maxzoom`，或 `bbox`/`tileScheme`/`minZoom`/`maxZoom` 等）；两者同时存在以 `metadata.json` 为准，冲突仅记 warning。`tilemapresource.xml` 的 SRS 仅接受 EPSG:3857/900913（或空）；WGS84/其它 SRS 明确报错。bbox 支持 WGS84 度与 Web Mercator 米两种写法（按数值量级识别）；`metadata.json.bounds` / `wgs84Bounds` 按 WGS84 校验，`bbox` 兼容度/米。
- 实际瓦片文件优先：`tileFormat`、`minZoom`、`maxZoom`、`tileCount`、`tilesPerZoom` 均按实际文件统计；元数据声明与实际不符只写 `warnings`（`tileFormat` 必为实际上传格式）。
- **方向归一化**：源包为 TMS（`tilemapresource.xml` 的 `Origin` 位于南侧，或元数据声明 `tileScheme: "tms"`）时，上传前按 `y_xyz = 2^z - 1 - y_tms` 翻转为 XYZ；`gis-cog` 中产物始终为 Slippy Map XYZ 布局。`meta_json.tileScheme` 记录**源包**方向（`"xyz"` / `"tms"`），`meta_json.artifactTileScheme` 固定为 `"xyz"`，TMS 归一化时 `meta_json.tmsNormalized = true`。
- 上传：仅把校验通过的瓦片批量上传到 `gis-cog` 桶 `tiles/{datasetId}/{z}/{x}/{y}.{ext}`（XYZ；`Content-Type` 为 `image/png` / `image/webp` / `image/jpeg`，由 `upload_directory` 按扩展名设置）；`tilemapresource.xml` / `metadata.json` 不上传。上传后严格校验 bucket/prefix/file_count/total_bytes/完整 Key 集合。
- 回写同一数据集：`artifact_key = "tiles/{datasetId}"`（无尾斜杠前缀）、`srid = 3857`、WGS84 `bbox`（优先元数据，缺失时按全部瓦片范围反算并集）、`status = "ready"`；不写 `center_*`（控制面可依 bbox 定位）。`meta_json` 至少含：`sourceType = "pre_tiled_zip"`、`tileFormat`（`png`/`webp`/`jpg`）、`tileScheme`、`minZoom`、`maxZoom`、`tileCount`；另含 `kind = "imagery_tiles"`、`generator = "ingest_imagery_tiles"`、`artifactTileScheme = "xyz"`、`tilesPerZoom`、`tileUrlTemplate`、`tilePathTemplate`、`artifactKey`/`artifactPrefix`/`tilesPrefix`、`sourceKey`、`bbox`/`wgs84Bounds`、`bboxSource`、`fileCount`、`totalBytes`、可选 `tileSize`（元数据声明时）、`tmsNormalized`（TMS 时）、`warnings`。
- 进度：`5` → `15` → `20` → `25` → `30` → `50` → `70` → `75..95`（上传）→ `96`；覆盖下载、解包、布局/元数据校验、暂存、上传前后取消；取消抛 `TaskCanceledError`，不返回成功。

## 7. `ingest_terrain_tiles` 产物契约（v1.10）

- 任务为直接重任务：`job.dataset_id == dataset.id`，`dataset.category == "terrain"`，`raw_key` 必须为 `gis-raw` 内 `.zip` 预切片地形包；`params_json` 完全忽略。ZIP 经 `safe_extract_zip` 安全解包，受 `MAX_ZIP_FILES` / `MAX_EXTRACT_BYTES` 限额。
- 布局：存在唯一 `layer.json`，且必须与全部瓦片同级（同一瓦片根目录；支持根目录或任意层数统一顶层目录包裹）；瓦片成员名必须为 `{z}/{x}/{y}.{ext}`（规范十进制整数，不接受前导零；`0 <= z <= 22`、`0 <= x,y < 2^z`、文件非空）；所有瓦片必须在同一目录、同一格式。保持原始 `y` 坐标与 `layer.json.scheme`（不做 TMS↔XYZ 翻转，由 Cesium 按 `layer.json` 解析）。非瓦片形状的额外文件不上传，隐藏文件与 `__MACOSX` 忽略。
- 两种地形格式：
  - Quantized-Mesh：瓦片扩展名仅 `.terrain`，字节原样上传；gzip 魔数的 `.terrain` 由 `upload_directory` 自动设置 `Content-Encoding: gzip` 与 `Content-Type: application/vnd.quantized-mesh`，不解压/不改写。
  - Terrain-RGB：瓦片扩展名仅 `.png` 或 `.webp`（同一包仅一种，且不得与 `.terrain` 混用）；`.jpg/.jpeg/.gif` 等其他瓦片扩展名明确报错。
- `layer.json` 必须为 UTF-8 JSON 对象（≤ 1 MiB）；`bounds` 必填且为 4 个有限 WGS84 数值 `[west, south, east, north]`，满足 `-180 <= west < east <= 180`、`-90 <= south < north <= 90`；缺失/非法报错。`format` 可省略（按实际瓦片推断），声明值仅接受 `quantized-mesh-1.0`/`quantized-mesh`/`quantized_mesh` 或 `terrain-rgb`/`terrain_rgb`/`mapbox-terrain-rgb`，与实际瓦片矛盾或未知则报错；`encoding` 仅允许与 Terrain-RGB（`mapbox-terrain-rgb`/`terrain-rgb`）或 Quantized-Mesh（省略/`quantized-mesh`/`quantized-mesh-1.0`）一致。`minzoom`/`maxzoom`/`tiles`/`scheme` 可选，与实际不一致或非法时仅记 `warnings`，不覆盖实际统计值。
- 上传：`layer.json` 原字节与全部瓦片批量上传到 `gis-terrain` 桶 `terrain/{datasetId}/`（`layer.json` 与 `{z}/{x}/{y}.{ext}` 原布局）；不写 `gis-raw`。上传后严格校验 bucket/prefix/file_count/total_bytes/完整 Key 集合。
- 回写同一数据集：`artifact_key = "terrain/{datasetId}"`（无尾斜杠前缀）、`srid = 4326`、`bbox = layer.json.bounds`、`center_lng = (west+east)/2`、`center_lat = (south+north)/2`、`status = "ready"`；不写 `center_alt`。`meta_json` 至少含：`sourceType = "pre_tiled_zip"`、`terrainFormat = "quantized-mesh" | "terrain-rgb"`、`minZoom`、`maxZoom`、`tileCount`；另含 `kind = "terrain_tiles"`、`generator = "ingest_terrain_tiles"`、`datasetId`、`tileFormat`（`terrain` / `png` / `webp`）、`tilesPerZoom`、`tileUrlTemplate`、`layerJsonKey = "terrain/{datasetId}/layer.json"`、`artifactKey`/`artifactPrefix`、`sourceKey`、`bbox`/`wgs84Bounds`、`fileCount`、`totalBytes`、可选 `tileScheme`（`layer.json` 声明合法时）、`warnings`。
- 进度：`5` → `15` → `20` → `25` → `30` → `50` → `70` → `85..95`（上传）→ `96`；覆盖下载、解包、扫描/复制逐文件、上传前后取消；取消抛 `TaskCanceledError`，不返回成功。

## 8. 数据工坊契约（v1.13，`toolbox_*`：17 个现行单职责算子 + 6 个废弃兼容算子）

### 8.0 对外目录 vs 内部兼容层口径对照表

| 层级 / 真源 | `toolbox_*` 数量 | 全量算子数 | 说明 |
| --- | --- | --- | --- |
| 控制面对外目录（`services/console-server/.../ToolboxCatalog.java`） | **17**（6 组） | — | 唯一允许新任务提交的白名单；前端「数据工坊」与管理端接口均以此为准 |
| 计算面现行算子（`services/processor/.../handlers/__init__.py`） | **17** | 35（含 18 个既有非工坊算子） | 与控制面 `ToolboxCatalog` 1:1 对齐 |
| 计算面废弃兼容层（`handlers/__init__.py` legacy 区） | **6** | — | `toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`；仅用于历史失败/取消任务重试 |
| 计算面注册表总计（`build_default_registry()`） | **23** | **41**（18 既有 + 23 工坊） | 早期文档曾出现的「20 项」为 v1.12 时点口径（17 现行 + v1.13 已下线的 3 个影像单算子），现行统一以本表为准 |

> 控制面基线：`services/console-server` 的 `ToolboxCatalog`（6 组 17 个单职责工具；Flyway `V11__toolbox_workspace_and_jobs.sql`）与管理端 `/api/v1/admin/toolbox/*`。Worker 实现：`handlers/toolbox_core.py`、`toolbox_node.py`、`toolbox_params.py` 及各 `toolbox_*.py`；本地联调与 `scripts/e2e_toolbox.py` 见 README 5.22/11.4。历史小节（§5–§7）中“17 个 heavy / 18 个算子”为 v1.8 及更早基线；v1.9 工具箱并入后为 28 个 heavy / 29 个算子；v1.12 数据工坊重构后为 40 个 heavy / 41 个算子（18 个既有 + 20 个现行 + 3 个废弃兼容）；**v1.13 起仍为 40 个 heavy / 41 个算子**（18 个既有 + 17 个现行单职责 `toolbox_*` + 6 个废弃兼容 `toolbox_*`）。

### 8.1 任务封装、dataDir 映射与路径安全

- 控制面 `POST /api/v1/admin/toolbox/jobs`（Bearer JWT）接收 `toolType`、`inputMode`（`workspace`/`dataset`）、`inputPath` 或 `inputPaths`（相对控制面 dataDir）、`datasetId`（dataset 模式）、`outputSubdir`（可选）、`registerAsDataset`、`taskName`、`params`；校验后写入 `gis_core.gis_jobs`（`queue='heavy'`、`status='pending'`）；`QUEUE_BACKEND=rabbitmq` 时同时写 `gis_outbox` 投递 `gis.jobs.heavy`。
- 控制面固定写入 `params_json` 的封装字段（Worker 基座 `ENVELOPE_KEYS`，不进入工具专属参数）：

| 字段 | 说明 |
| --- | --- |
| `dataDir` | 控制面数据工作目录的**宿主机绝对路径**：优先 `gis_core.gis_toolbox_settings.data_dir`，否则控制面 `TOOLBOX_DATA_DIR`（默认 `./data/toolbox`，相对控制面启动 CWD）。 |
| `outputDir` | 相对 dataDir 的输出目录，控制面分配为 `outputs/<分类>/<yyyyMMdd_HHmmss>_<安全化任务名>_<jobId>`；分类 ∈ `tiles3d`/`postprocess`/`imagery`/`terrain`/`vector`。 |
| `inputMode` | `workspace`（数据工作目录内文件/文件夹）或 `dataset`（平台已有数据集）。 |
| `inputPaths` | 相对 dataDir 的输入路径列表；控制面已校验存在、越权与符号链接并归一化为 POSIX 相对路径。 |
| `registerAsDataset` | 是否注册为派生数据集（默认 false）。 |
| `sourceDatasetId` | `inputMode=dataset` 时必填；源数据集须 `status=ready` 且类别与工具匹配。 |
| `targetDatasetId` | `registerAsDataset=true` 时必填；控制面已预建派生 `gis_datasets` 行（`status=processing`、`category` 见 §8.4、`raw_key='toolbox/<outputDir>'`；`toolbox_imagery_tiles` 的 `srid` 按 `tileSrid` 预建，`toolbox_reproject` 按 `targetSrid` 预建），并把 `gis_jobs.dataset_id` 指向它。 |

- `registerAsDataset=true` 时：`gis_jobs.dataset_id=targetDatasetId`，`params_json.targetDatasetId` 同值；`sourceDatasetId`（若有）只读，Worker 不更新源数据集。`registerAsDataset=false` 时：`gis_jobs.dataset_id` 为 `NULL`（workspace）或源数据集 ID（dataset 模式），Worker 不回写任何数据集、不上传 S3、`result_json.datasetId/artifactKey/bucket/prefix` 均为 `null`（`targetDatasetId` 即使传入也被忽略并记 warning）。
- 仅支持 `workspace` 的现行工具：`toolbox_terrain_mosaic`、`toolbox_pointcloud_3dtiles`、`toolbox_osgb_3dtiles`、`toolbox_3dtiles_merge`、`toolbox_tiles_package`；支持多输入（`inputPaths` 多项）的现行工具：`toolbox_imagery_tiles`、`toolbox_terrain_mosaic`、`toolbox_3dtiles_merge`、`toolbox_tiles_package`（`toolbox_imagery_tiles` 的单个输入项也可以是含多幅栅格的目录或 ZIP）。其余现行工具支持 `workspace`/`dataset` 且一次只接受一个输入项（输入项可以是目录或 ZIP，内部仍按工具规则筛选）。6 个废弃兼容算子仍接受其历史参数/多输入以支持重试（见 §8.2.1）。工具专属参数以 camelCase 平铺在 `params_json` 顶层，解析同时兼容 snake_case；未知键忽略。
- `inputMode=dataset`：Worker 只读取该源数据集，按 `raw_key`（`gis-raw`）→ `artifact_key`（按类别选桶）→ 矢量空间表导出的顺序物化输入到任务临时目录（下载内容再交给子进程，绝不把 S3 URL/`/vsi*` 交给外部工具）；全部失败则任务失败并列出原因。源数据集须 `status ∈ (ready, null)`。
- **dataDir 解析（`toolbox_core._resolve_data_dir`）**：
  - 设置 `TOOLBOX_DATA_DIR` 时：Worker 以该本地目录作为 dataDir 根，**忽略** `params_json.dataDir` 的宿主路径（仅 debug 日志 `toolbox.data_dir_mapped`）；`outputDir`/`inputPaths` 仍必须位于该根内。容器联调必须使用此方式（控制面下发的 Windows 路径在 Linux 容器内不存在）。
  - 未设置时：`params_json.dataDir` 必填、必须为绝对路径、必须存在且为目录，拒绝磁盘根目录（`/`、`C:\` 等）。
  - `outputDir` 必须是相对 dataDir 的路径（不能等于 dataDir 本身），可不存在（Worker 创建）；已存在时必须是目录。已存在的文件/符号链接导致失败。
- **路径与输入安全（`_normalise_relative` / `_resolve_under` / `_reject_symlink_components`）**：
  - `inputPaths` 与 `outputDir` 只接受 POSIX 相对路径：拒绝空串、绝对路径、盘符（`C:`）、反斜杠、`..`、`.` 段归一化后为空、`/vsi*` 或含 `vsi` 的虚拟路径、控制字符与 `<>:"|?*`；拒绝经过符号链接（输入与输出路径的任一路径段）。
  - `outputDir` 不能指向 dataDir 根；`inputPaths` 必须非空且 ≤256 项；每项解析后必须位于 dataDir 根内并存在。
  - 输入可为普通文件、目录或 `.zip`；`.zip` 统一由基座 `expand_toolbox_inputs` 经 `safe_extract_zip`（`MAX_ZIP_FILES`/`MAX_EXTRACT_BYTES`）解包后把解包根目录交给算子；`dataset` 输入物化文件再参与同样处理。
  - 产物统一收集到 `<dataDir>/<outputDir>`：禁止符号链接文件/目录与非普通文件；排除 `task-meta.json` 后的文件数与总字节数受 `TOOLBOX_MAX_OUTPUT_FILES`（默认 100000）与 `TOOLBOX_MAX_OUTPUT_BYTES`（默认 50 GiB）约束。
  - 外部命令（GDAL、Node）一律 `list[str]` argv 独立子进程、无 shell；超时（`TASK_TIMEOUT_SECONDS`）、取消（任务取消/停机）时杀进程组并清理临时目录；Node 包装脚本参数同样拒绝 `/vsi*`。
- **Node 24 工具链解析（`toolbox_node.py`）**：Node 可执行文件优先 `Settings.toolbox_node_bin`（`TOOLBOX_NODE_BIN`，文件或目录）→ 环境变量 → `PATH` 中 `node`；`node_modules` 目录优先 `Settings.toolbox_node_modules`（`TOOLBOX_NODE_MODULES`）→ 环境变量 → 仓库 `tools/toolbox-node/node_modules` → `/opt/toolbox-node/node_modules` → `/app/tools/toolbox-node/node_modules`；包装脚本（`*.mjs`）取自该 `node_modules` 的父目录。缺少 Node/模块/脚本时报明确错误（`Node 24`/`node_modules`），不静默降级（`toolbox_3dtiles_merge` 与 `toolbox_3dtiles_compress` 的 upgrade 前置步骤的 Python 回退除外，见 §8.2）。

### 8.2 算子目录（v1.13：6 组 17 个现行单职责工具）

> 控制面真源为 `gis-console-server` 的 `ToolboxCatalog`（6 组 17 个 `toolType`）与 `ToolboxServiceImpl.validateAndFillParams`；控制面基线 commit `8498007`（`e3feee8` 完成影像工具收敛与 `imagery_tiles` 增强），新提交只允许下列 17 个现行工具。Worker 注册表另保留 6 个废弃兼容算子（`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`）以支持历史任务重试，但控制面不再允许新提交（见 §8.2.1）。下表按控制面目录顺序排列：栅格与影像处理 1 / 地形数据处理 3 / 矢量数据处理 2 / 三维数据与模型切片 5 / 瓦片与模型后处理 3 / 通用工具 3。

| 分组 | `tool_type` | 输出分类 → 数据集类别 | 输入 | 工具参数（默认值 / 范围） | 产物与行为 |
| --- | --- | --- | --- | --- | --- |
| 栅格与影像处理 | `toolbox_imagery_tiles` | `imagery` → `imagery` | workspace/dataset；**支持多输入**：`inputPaths` 多项，或单目录/ZIP 内多幅栅格（`.tif/.tiff/.img/.jp2/.vrt`；缺 CRS 时若传入 `sourceSrid` 则先补齐后再切片，未传且缺 CRS 仍报错） | `minZoom` 0..22=0；`maxZoom` 0..22=16；`format`=`png`\|`webp`\|`jpg`=png；`outputPackage`=`directory`\|`mbtiles`\|`zip`=directory；`resampling`=`nearest`\|`bilinear`\|`cubic`\|`average`=bilinear；`tileSrid` 仅 `3857`\|`4326`=3857；`sourceSrid` 2000..100000（可选，仅在源影像缺 CRS 时兜底补齐，或显式覆盖）；`nodataColor` `#RRGGBB`（大写十六进制；空串/空白=不启用，小写输入规范为大写）；`nodataTolerance` 0..50=5 | 栅格文件数 >1 时先用 `gdalbuildvrt` 合并为临时 VRT 再统一切片（不重投影/不跨 CRS 拼接，输入须相互兼容；VRT 位于任务 `scratch/imagery_tiles/merged.vrt`；失败/空输出报错）；单幅直接处理。若某幅源影像（或合并前单幅）缺少 CRS 且传入 `sourceSrid`，先经 `gdal_translate -of VRT -a_srs EPSG:<sourceSrid>` 生成临时带坐标系 VRT（不改写源文件、不带 `/vsi*`）再参与合并与切片；无 geoTransform 时仍报错。`tileSrid=3857` 切 Web Mercator XYZ 瓦片，`tileSrid=4326` 切 WGS84 geodetic XYZ 瓦片（同 gdal2tiles `--profile=geodetic --xyz`/Cesium `GeographicTilingScheme`：zoom 0 为 2 列×1 行、每瓦片 180°×180°；一般 z 时 x∈[0,2^(z+1)-1]、y∈[0,2^z-1]，y=0 在北、瓦片跨度 180/2^z 度）；目录仍 `{z}/{x}/{y}.{ext}`。`nodataColor` 非空时在 8-bit 切片源上调用 `nearblack -nb 0 -near <nodataTolerance> -color R,G,B -setalpha`，把与边界连通的近似目标色转为透明（内部同色不改）；PNG/WebP 保留透明，JPG 合成黑底并写 warning（“输出格式 jpg 不支持透明通道，去黑边产生的透明区域将按黑色合成”）；视输入类型自动转 8-bit RGB/RGBA。产物：`directory` 根仅有 `{z}/{x}/{y}.{ext}`（无 `metadata.json`，`primary_file=null`）；`zip`→`tiles.zip`；`mbtiles`→`tiles.mbtiles`（行按 TMS 存储，metadata `scheme=tms`，新增 `tileSrid`/`srid` 记录实际切片坐标系，`tile_grid` 按 4326→`geographic`/3857→`square`）；瓦片总数受 `MAX_TERRAIN_TILES` 约束（超限自动降 maxZoom，min 层仍超限报错）。`result_json.srid`=`tileSrid`、`bbox` 为源 WGS84 bbox；**顶层 `result_json.tileSrid`** 回写（同时写入 task-meta.json）；`summary` 记录 `tileSrid`、`projection`（`EPSG:<tileSrid>`）、`merged`（栅格文件数>1）、`inputCount`（展开后的实际栅格文件数）、`nodataColor`、`nodataTolerance`、`nodataApplied`、`sourceCrsDetected`（bool）、`sourceSridOverridden`（bool）及既有 `tileCount`/`tilesPerZoom`/`engine`/`primaryFile`/`sourceSrid` 等。注册：`directory` 瓦片（imagery 类别）→ `gis-cog` 的 `tiles/{id}`；zip/mbtiles 单文件 → `toolbox/{id}/<file>`。 |
| 地形数据处理 | `toolbox_terrain_tiles` | `terrain` → `terrain` | workspace/dataset；单幅 DEM `.tif/.tiff/.img/.dem/.hgt/.vrt`（可目录/ZIP；缺 CRS/WGS84 范围/geoTransform 报错） | `format`=`quantized_mesh`\|`terrain_rgb`=quantized_mesh；`minZoom` 0..18=0；`maxZoom` 0..18=14；`vertexNormals`=true；`waterMask`=false；`outputPackage`=`directory`\|`mbtiles`\|`zip`=directory | 复用 v1.9 实现：Quantized-Mesh 1.0（EPSG:4326 TMS 全局金字塔）或 Terrain-RGB（Web Mercator XYZ）；`directory` 根 `layer.json`+瓦片、`zip`→`terrain.zip`、`mbtiles`→`terrain.mbtiles`；zoom 受 `MAX_TERRAIN_ZOOM/TILES` 钳制；`srid=4326`。注册：`terrain` 且根有 `layer.json` → `terrain/{id}`；打包文件 → `toolbox/{id}/...`。 |
| 地形数据处理 | `toolbox_terrain_mosaic` | `terrain` → `terrain` | **仅 workspace、多输入**；DEM `.tif/.tiff/.img/.dem/.hgt/.vrt` | `resampling`=`nearest`\|`bilinear`\|`cubic`\|`average`=bilinear；`nodata`=-9999.0（须可被输出类型表示） | 复用 `build_mosaic` 将多幅 DEM 统一 CRS/NoData/分辨率后镶嵌为单文件 `terrain_mosaic.tif`（GeoTIFF，DEFLATE/TILED）；`srid` 输出 CRS、bbox WGS84；`summary` 记 `inputCount/mosaicked/resampling/nodata`。不生成 `layer.json`；注册：类别 terrain 无根 `layer.json` → `toolbox/{id}/terrain_mosaic.tif`。 |
| 地形数据处理 | `toolbox_dem_contour` | `vector` → `vector` | workspace/dataset；单个 DEM（与 `TERRAIN_TILES` 同后缀；多文件报错） | `interval` >0=50.0；`elevationField` 属性名正则 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`=elevation；`outputFormat`=`gpkg`\|`geojson`\|`shp`=gpkg | `gdal_contour -a <field> -i <interval>` 输出等高线；`gpkg`→`contours.gpkg`；`geojson`→`contours.geojson`（`RFC7946=YES`，WGS84）；`shp`→`contours.shp`+`contours.zip`（确定性 ZIP 为主产物）。零要素报错；`srid` 为输出 CRS（GeoJSON 为 4326）、bbox WGS84。注册：类别 vector，`toolbox/{id}/<primary>`。 |
| 矢量数据处理 | `toolbox_vector_tiles` | `vector` → `vector` | workspace/dataset；单个矢量输入项 `.shp/.gpkg/.geojson/.json`（目录/ZIP 内可多文件，合并为单一 MVT 图层） | `minZoom` 0..20=0；`maxZoom` 0..20=14；`outputPackage`=`mbtiles`\|`directory`\|`zip`=mbtiles；`simplify`=true | 复用 v1.9 实现：OGR 转 4326 GeoJSONSeq→MVT；`directory` 根 `{z}/{x}/{y}.pbf`+`metadata.json`；`zip`→`<name>.zip`；`mbtiles`→`<name>.mbtiles`（XYZ 行、gzip PBF）；`srid=4326`、bbox WGS84。注册：`gis-cog` 的 `toolbox/{id}`。 |
| 矢量数据处理 | `toolbox_vector_simplify` | `vector` → `vector` | workspace/dataset；单个矢量文件 `.shp/.gpkg/.geojson/.json`（目录内多文件报错；多图层 GPKG 支持） | `tolerance`>0=0.0001；`preserveTopology`=true；`outputFormat`=`gpkg`\|`geojson`\|`shp`=gpkg | `preserveTopology=true` 时逐图层用 SQLite 方言 `ST_SimplifyPreserveTopology(<geometry>, tolerance)`；`false` 时用 `ogr2ogr -simplify`；保留属性与要素数。`gpkg` 保留全部图层；`geojson`/`shp` 按图层拆分（多图层时 `<stem>__<layer>`）；Shapefile 生成 `<stem>.zip` 并作为主产物；无几何图层跳过并 warning。`srid` 为输出 CRS、bbox WGS84。注册：类别 vector，`toolbox/{id}/<primary>`。 |
| 三维数据与模型切片 | `toolbox_white_model_3dtiles` | `tiles3d` → `model_3d` | workspace/dataset；矢量面 `.shp/.gpkg/.geojson/.json`（可目录/ZIP） | `heightField`（必填）；`baseHeightField`；`heightScale`>0=1.0；`defaultHeight`>0=10.0；`color`=#E2E8F0；`textureMode`=`none`\|`facade`=none；`lodLevels` 1..4=2；`keepAttributes`=true；`draco`=false | 沿用 v1.9：`tileset.json`+`tiles/*.b3dm`；`srid=4326`、bbox/center。`textureMode=facade`/`draco=true` 明确报错；`lodLevels>1` 为包围盒代理近似 LOD 并 warning；缺高度字段回退 `defaultHeight`。注册：根 `tileset.json` → `models/{id}`。 |
| 三维数据与模型切片 | `toolbox_model_to_3dtiles` | `tiles3d` → `model_3d` | workspace/dataset；OBJ/FBX/GLB/glTF/STL/PLY（可目录/ZIP；FBX 仅 Geometry 局部坐标） | `lng`/`lat`/`alt`/`heading`/`pitch`/`roll`/`scale`=1.0；`upAxis`=`Y`\|`Z`=Y；`draco`=false；`textureFormat`=`original`\|`webp`\|`ktx2`=original；`simplifyRatio` 0.05..1.0=1.0 | 沿用 v1.9：3D Tiles 1.1 + Y-up `model.glb` + `tileset.json`；`srid=4326`。`draco=true`、`textureFormat=webp/ktx2` 不支持报错；`original` 不保留贴图并 warning；`simplifyRatio<1` 顶点聚类近似并 warning；FBX 不应用节点变换。注册：根 `tileset.json` → `models/{id}`。 |
| 三维数据与模型切片 | `toolbox_model_convert` | `tiles3d` → `model_3d` | workspace/dataset；OBJ/FBX/GLB/glTF/STL/PLY（单文件或目录/ZIP 内定位模型） | `targetFormat`=`glb`\|`gltf`\|`obj`=glb；`upAxis`=`Y`\|`Z`=Y（源模型向上轴）；`draco`=false；`scale`>0=1.0 | 输出单文件 `model.glb`/`model.gltf`/`model.obj`，统一 Y-up、应用缩放；保留几何、法线、材质基色；glTF 使用自包含 data URI；OBJ/FBX/STL/PLY 贴图丢失写 warning；`draco=true` 无编码器明确报错。无地理配准，`srid=null`、bbox=null。注册：类别 model_3d，`toolbox/{id}/model.<ext>`。 |
| 三维数据与模型切片 | `toolbox_pointcloud_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；LAS/LAZ/PLY（文件/目录/ZIP） | `maxPointsPerTile` 1000..500000=60000；`colorMode`=`rgb`\|`elevation`\|`intensity`=rgb；`geometricErrorScale`>0=1.0；`draco`=false；`sourceSrid` 2000..100000（可选） | 沿用 v1.9：`tiles/*.pnts`+`tileset.json`；`srid=4326`。`draco=true` 明确报错。注册：根 `tileset.json` → `models/{id}`。 |
| 三维数据与模型切片 | `toolbox_osgb_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；含唯一 `metadata.xml` 的 OSGB 根/上级目录或 ZIP | `lng`/`lat`/`alt`；`sourceSrid`（CGCS2000 4480/4490/4491..4554）；`draco`=false；`textureFormat`=`original`\|`webp`\|`ktx2`=webp；`rebuildTopLod`=true；`maxConcurrency` 1..16=4 | 沿用 v1.9 Node 包装器与能力边界：`tileset.json`+`tiles/*.b3dm`；`srid=4326`。`draco=true` 报错；webp/ktx2 降级 original、`rebuildTopLod=false`/`maxConcurrency>1` 降级 warning；缺真实 OSGB 样例时真实转换未覆盖。注册：根 `tileset.json` → `models/{id}`。 |
| 瓦片与模型后处理 | `toolbox_3dtiles_transform` | `postprocess` → `model_3d` | workspace/dataset；单个 3D Tiles 包（目录、入口 `.json`、ZIP） | `mode`=`offset`\|`absolute`=offset；`lng`/`lat`/`alt`；`offsetX/Y/Z`=0（米）；`heading`/`pitch`/`roll`=0（度）；`scale`>0=1.0 | 沿用 v1.9：复制资源并重写根 `root.transform`，列主序 `T*Rz*Rx*Ry*S`；`srid=4326`、bbox 换算；`summary` 含矩阵/锚点/tileCount。注册：`models/{id}/tileset.json`。 |
| 瓦片与模型后处理 | `toolbox_3dtiles_merge` | `postprocess` → `model_3d` | **仅 workspace、多输入**；1 个或多个 3D Tiles 包（目录/`tileset.json`/ZIP） | `geometricError`>0=16.0（覆盖输出根 `geometricError`） | 复用旧 process 的 merge 管线：各输入复制到 `input_XXX/`，优先 Node 3d-tiles-tools `merge`（外部 tileset 引用）；Node 不可用时回退 Python `merge_packages`（内联根 tile 树、URI 前缀化）并 warning；Node 可用但失败不回退。输出根 `tileset.json`；`srid=4326`、bbox/限制校验。注册：`models/{id}/tileset.json`。 |
| 瓦片与模型后处理 | `toolbox_3dtiles_compress` | `postprocess` → `model_3d` | workspace/dataset；单个 3D Tiles 包（目录/入口 `.json`/ZIP；多输入报错） | `draco`=true；`textureFormat`=`webp`\|`original`\|`ktx2`=webp；`upgradeTo11`=false | `textureFormat=original` 要求 `draco=true`，走 3d-tiles-tools pipeline（Draco；旧 1.0 输入自动先升级）；`webp` 走 `tiles_tools.mjs`（Draco 可选 + WebP，仅处理 `.glb`，其它内容保留并 warning）；`ktx2` 报错；`draco=false` 且 original 报错。`upgradeTo11=true` 先将输入升级到 1.1 到 scratch（Node 优先、Python 兜底 upgrade），再压缩；压缩本身需要 Node 24，无 Python 压缩兜底。输出根 `tileset.json`；`srid=4326`、bbox/限制校验。注册：`models/{id}/tileset.json`。 |
| 通用工具 | `toolbox_reproject` | 按控制面 `resolveReprojectOutputCategory`：workspace 首个输入为栅格→`imagery`，否则 `vector`；dataset 源为 imagery/terrain/vector → 同类别 | workspace/dataset；单个矢量或栅格输入项（矢量 `.shp/.gpkg/.geojson/.json/.kml/.dxf`；栅格 `.tif/.tiff/.img/.jp2/.vrt/.dem/.hgt`；同一任务混合矢量与栅格报错） | `targetSrid` 2000..100000=4490；`targetCrsName`（控制面注入，记录用）；`sourceSrid` 2000..100000（可选）；`resampling`=`nearest`\|`bilinear`\|`cubic`\|`average`=bilinear（栅格） | 矢量统一输出 **GeoPackage**（多图层保留/拆分规则同格式转换），栅格统一输出 **GeoTIFF**（`gdalwarp -t_srs EPSG:<targetSrid> [-r <resampling>]`）；仅格式转换不做输出格式选择。矢量缺 CRS 时必须给 `sourceSrid`；栅格缺 CRS 时同样要求。`srid=targetSrid`、bbox WGS84；`summary` 含 `targetCrsName/reprojected/resampling/outputs`。注册：vector→`toolbox/{id}`；单 `.tif`（imagery/terrain 类别）→`cog/{id}.tif` 或 `toolbox/{id}`（terrain 无 layer.json 时按通用分支）。 |
| 通用工具 | `toolbox_format_convert` | `vector`→vector 或 `imagery`→imagery（由 `dataKind`） | workspace/dataset；按 `dataKind` 选择矢量/栅格输入（同一任务仅一类） | `dataKind`=`vector`\|`raster`=vector；`targetFormat`：矢量 `shp`\|`geojson`\|`gpkg`\|`kml`\|`dxf`=gpkg，栅格 `geotiff`\|`cog`\|`img`=geotiff；`encoding`=UTF-8（仅 Shapefile 生效） | 纯格式转换，不重投影：`targetSrid` 恒为 null，`reprojected=false`，保留源 CRS（KML 由驱动强制 WGS84 并 warning；DXF 不存 CRS 且属性丢失，坐标保持源 CRS）。矢量多图层按目标能力保留或拆分；Shapefile 打确定性 ZIP；`srid` 为输出实际 CRS（可 null），bbox WGS84。注册：vector→`toolbox/{id}`；单 `.tif` 且类别 imagery→`cog/{id}.tif`。 |
| 通用工具 | `toolbox_tiles_package` | `postprocess` → `model_3d` | **仅 workspace、多输入**；散列瓦片目录（可顶层包装/`tiles/`）、瓦片 ZIP、MBTiles | `outputFormat`=`mbtiles`\|`directory`\|`zip`=mbtiles；`tileScheme`=`xyz`\|`tms`=xyz（输出编号）；`imageFormat`=`keep`\|`png`\|`webp`\|`jpg`=keep；`minZoom`/`maxZoom` 0..22（可选）；`inputScheme`（别名 `sourceScheme`）`xyz`\|`tms`（可选） | 沿用 v1.9：输入按 XYZ/TMS 归一后合并（后者覆盖并 warning）；`directory`→`{z}/{x}/{y}.{ext}`+`metadata.json`；`zip`→`tiles.zip`；`mbtiles`→`tiles.mbtiles`（metadata `scheme` 记录输出约定）；`srid=3857`、bbox 由瓦片范围反算。注册：类别 model_3d，无根 `tileset.json` → `toolbox/{id}`。 |

#### 8.2.1 废弃兼容算子（仅历史重试兼容；6 个）

以下 6 个 `tool_type` 不再出现在控制面工具目录/新提交校验中（控制面新提交只允许 §8.2 的 17 个现行工具），但 Worker 仍注册其 Handler 并保持原参数与产物语义，用于历史失败/取消任务的重试；`TOOLBOX_ACTIVE_JOB_TYPES`（17）与 `TOOLBOX_LEGACY_JOB_TYPES`（6）合计 23 个 `toolbox_*`。Worker 自身不拦截旧类型提交（控制面已拦截），生产环境切勿绕开控制面直接提交废弃类型。

| 废弃 `tool_type` | 历史参数 / 行为（仅重试保留） | 现行替代 |
| --- | --- | --- |
| `toolbox_imagery_process` | 旧影像复合算子：`operation`=`tile`\|`mosaic`\|`clip`\|`nodata_clean`；`format` 可 `png`/`webp`/`jpg`/`geotiff`；`outputPackage` 可 `directory`/`mbtiles`/`zip`/`file`；另有 `clipGeoJsonPath`/`blackValue`/`blackTolerance` | `tile` 由 `toolbox_imagery_tiles` 取代；`mosaic`/`clip`/`nodata_clean` 自 v1.13 起无现行替代（旧 `imagery_mosaic`/`imagery_clip`/`imagery_nodata` 亦已废弃） |
| `toolbox_imagery_mosaic` | v1.12 多影像镶嵌：仅 workspace 多输入；`outputFormat`=`geotiff`\|`cog`、`resampling`、可选 `nodata`；输出 `mosaic.tif`（`cog` 时为 COG）；旧注册走 `cog/{id}.tif` | 无直接替代：`toolbox_imagery_tiles` 的多输入 `gdalbuildvrt` 仅用于合并后切片，不输出镶嵌 GeoTIFF/COG |
| `toolbox_imagery_clip` | v1.12 GeoJSON 范围裁剪：`clipGeoJsonPath` 必填（dataDir 内 Polygon/MultiPolygon）、`outputFormat`=`geotiff`\|`cog`、`cropToCutline=true`；输出 `clip.tif` | 无直接替代：`toolbox_imagery_tiles` 不支持按矢量范围裁剪；既有 `clip` 算子仍可把单幅栅格裁剪为 EPSG:4326 COG（非数据工坊工具） |
| `toolbox_imagery_nodata` | v1.12 去黑边：单幅 8-bit RGB/RGBA，`nodataValue` 0..255=0、`tolerance` 0..50=5、`outputFormat`=`geotiff`\|`cog`、`addAlpha=true`；`nearblack` 清边界连通区域，输出 `nodata.tif` | 切片场景由 `toolbox_imagery_tiles` 的 `nodataColor`/`nodataTolerance`（`nearblack -setalpha`）取代；不输出清理后的 GeoTIFF |
| `toolbox_3dtiles_process` | 旧 3D Tiles 复合算子：`action`=`merge`\|`compress`\|`upgrade_1_1`、`draco`、`textureFormat`、`geometricError` | `toolbox_3dtiles_merge`、`toolbox_3dtiles_compress`（`upgrade_1_1` 由 `compress` 的 `upgradeTo11` 覆盖） |
| `toolbox_format_reproject` | 旧格式互转/重投影复合算子：`dataKind`=`vector`\|`raster`、`targetFormat`、`targetSrid`、`sourceSrid`、`encoding` | `toolbox_format_convert`、`toolbox_reproject` |

> 上述 6 个工具的 Handler 行为与参数解析保持 v1.12（及更早）语义不变，仅当历史任务的 `job_type` 为这些名称且需要重试时由 Worker 兜底执行；现行文档不再宣传为可用能力。

#### 8.2.2 v1.9 旧工具口径（历史对照）

> 下表仅作历史对照（v1.9 时点口径），**不是现行契约**；现行语义一律以 §8.2 为准。表中 `toolbox_3dtiles_process`、`toolbox_imagery_process`、`toolbox_format_reproject` 已于早期废弃，`toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata`（v1.12 新增，未列入本 v1.9 表）亦于 v1.13 废弃——6 者均仅保留历史重试（见 §8.2.1）。其余 8 个名称仍为现行工具。

所有算子成功时都通过 `finalize_toolbox_job` 写出 `task-meta.json`、调用 `ctx.set_result` 并（若注册）上传/回写派生数据集；进度按阶段上报，收尾阶段为 90–99，任务成功由 Worker 置 100。`bbox` 一律 WGS84 `[west,south,east,north]`，`srid` 为**数据本身**的 CRS（可为 null，如部分无坐标系瓦片包）。

| `tool_type` | 输出分类 → 数据集类别 | 输入 | 工具参数（默认值 / 范围） | 主要产物与说明 |
| --- | --- | --- | --- | --- |
| `toolbox_white_model_3dtiles` | `tiles3d` → `model_3d` | workspace/dataset；矢量面 `.shp/.gpkg/.geojson/.json`（可目录、ZIP）；非 GeoJSON 先经 `ogr2ogr`（`--config OGR2OGR_USE_ARROW_API NO`）转 EPSG:4326；Shapefile 缺 `.prj` 按 EPSG:4326 处理并写 warning | `heightField`（必填，属性名 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`）；`baseHeightField`（可选属性名）；`heightScale` >0=1.0；`defaultHeight` >0=10.0；`color`=#E2E8F0；`textureMode`=`none`\|`facade`=none；`lodLevels` 1..4=2；`keepAttributes`=true；`draco`=false | `tileset.json` + `tiles/*.b3dm`；`srid=4326`、WGS84 bbox、center、`meta.heightField/baseHeightField/heightScale/defaultHeight/color/...`。`textureMode=facade`、`draco=true` 明确报错（不静默降级）；`lodLevels=2..4` 为近似 LOD：上层瓦片=要素外接矩形包围盒代理（无属性）、最细层保留原始轮廓+属性、`refine=REPLACE`，写 `warnings`（非精确简化）；高度字段缺失/负值/非数值回退 `defaultHeight` 并写 warning。注册且根有 `tileset.json` → `models/{id}`。 |
| `toolbox_model_to_3dtiles` | `tiles3d` → `model_3d` | workspace/dataset；OBJ/FBX/GLB/glTF/STL/PLY（可 ZIP）；**FBX 仅提取 Geometry 局部坐标**，不应用节点层级变换（Lcl Translation/Rotation/Scaling），不保留贴图/UV/动画 | `lng`/`lat`（可选，-180..180/-90..90；省略时依次回退源数据/输入范围中心、`(0,0)`）；`alt`=0；`heading`/`pitch`/`roll`=0（度）；`scale` >0=1.0；`upAxis`=`Y`\|`Z`=Y；`draco`=false；`textureFormat`=`original`\|`webp`\|`ktx2`=original；`simplifyRatio` 0.05..1.0=1.0 | 输出恒为 3D Tiles **1.1** + glTF **Y-up** `model.glb` + `tileset.json`（node `model.glb`，`root.transform` 应用 lng/lat/alt/heading/pitch/roll/scale；旋转序 `Rz(-heading) @ Rx(pitch) @ Ry(roll)`，角度单位度；按 `upAxis` 统一到 Y-up）；`srid=4326`、WGS84 bbox。`simplifyRatio<1` 为纯 Python 顶点聚类近似降面（非 QEM；未达标写 warning，不保证精确比例）。`draco=true`、`textureFormat=webp/ktx2` 当前无编码器，直接中文报错（不静默忽略）；`textureFormat=original` 仅表示不转码，**当前不保留贴图**（管线只输出几何 + 材质基色，源含贴图时写 `warnings`）。注册且根有 `tileset.json` → `models/{id}`。 |
| `toolbox_pointcloud_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；LAS/LAZ/PLY（文件、目录、ZIP） | `maxPointsPerTile` 1000..500000=60000；`colorMode`=`rgb`\|`elevation`\|`intensity`=rgb；`geometricErrorScale` >0=1.0；`draco`=false；`sourceSrid` 2000..100000（可选，缺省按 EPSG:4326 读坐标） | 读点云 → 统一到 WGS84 → 以质心为原点建局部 ENU → 按 XY 中位数切分 → `tiles/*.pnts` + `tileset.json`；`srid=4326`、bbox、center、summary（点数/瓦片数/着色模式）。`draco=true` 暂不支持（报错）。根有 `tileset.json` → `models/{id}`。 |
| `toolbox_osgb_3dtiles` | `tiles3d` → `model_3d` | **仅 workspace**；含唯一 `metadata.xml` 的 OSGB 数据集根目录（或其上级目录，只能唯一）、ZIP | `lng`/`lat`/`alt`（可选锚点）；`sourceSrid`（可选，仅 CGCS2000 `4480/4490/4491..4554`；`metadata.xml` 缺 `<SRS>` 时注入并校验与声明一致）；`draco`=false；`textureFormat`=`original`\|`webp`\|`ktx2`=webp；`rebuildTopLod`=true；`maxConcurrency` 1..16=4 | Node 封装 `osgb_convert.mjs` 调 `@haot/osgb-converter`（OSG WASM，输出 b3dm 内嵌未压缩 GLB + PNG 纹理）；`tileset.json` + `tiles/*.b3dm`；`srid=4326`、bbox、center。`draco=true` 直接报错；`textureFormat=webp/ktx2` 降级为 original、`rebuildTopLod=false` 仍重建、`maxConcurrency>1` 仍串行，均写 `warnings` 并在 summary 记实际降级值。输入缺/多 `metadata.xml`、越界/远程引用、非 CGCS2000 坐标系、未知材质/图元等按转换器能力显式失败。注册后根有 `tileset.json` → `models/{id}`。 |
| `toolbox_3dtiles_transform` | `postprocess` → `model_3d` | workspace/dataset；单个 3D Tiles 包：入口 `.json`、包目录（最浅层唯一 `tileset.json`）或 ZIP | `mode`=`offset`\|`absolute`=offset；`lng`/`lat`（必须同时给出或同时省略）、`alt`（仅可与 lng/lat 同用）；`offsetX`/`offsetY`/`offsetZ`=0（米）；`heading`/`pitch`/`roll`=0（度）；`scale` >0=1.0 | 复制整包资源，改写根 `root.transform`：`M = T(offset) * Rz(heading) * Rx(pitch) * Ry(roll) * S(scale)`（列主序；局部 ENU +X 东/+Y 北/+Z 上）。`absolute` 忽略原矩阵，可选 ENU→ECEF 锚点；`offset` 右乘已有根矩阵，给出 lng/lat 时先重锚定到新经纬高。输出根 `tileset.json`；`srid=4326`、bbox 由输出根包围体换算；summary 含矩阵、锚点、旋转/缩放、tileCount。注册 → `models/{id}/tileset.json`。 |
| `toolbox_3dtiles_process`（已废弃） | `postprocess` → `model_3d` | workspace（多输入）或 dataset；1 个或多个 3D Tiles 包（目录/`tileset.json`/ZIP） | `action`=`merge`\|`compress`\|`upgrade_1_1`=compress；`draco`=true；`textureFormat`=`original`\|`webp`\|`ktx2`=webp；`geometricError`（>0，可选，覆盖输出根） | `merge`：多输入 → 各输入复制到 `input_XXX/`，首选 3d-tiles-tools `merge`（Node 24；输出根 `tileset.json`，外部 tileset 引用各输入，通常 `asset.version=1.1`）；Node 不可用时回退 Python 基础合并（内联根 tile 树、URI 前缀化）。`upgrade_1_1`：单输入 → 3d-tiles-tools `upgrade --targetVersion 1.1`（b3dm/i3dm/pnts → glTF、`url`→`uri`）；Node 不可用时仅做有限 Python 升级并写 warnings。`compress`：单输入、**仅 Node**；`textureFormat=original` 需 `draco=true`（3d-tiles-tools pipeline 调 gltf-pipeline）；`webp` 用 `tiles_tools.mjs` 对包内 GLB 做可选 Draco + WebP；`ktx2` 不支持（报错）。输出根 `tileset.json`；`srid=4326`、bbox WGS84。注册 → `models/{id}/tileset.json`。 |
| `toolbox_tiles_package` | `postprocess` → `model_3d` | workspace（多输入）或 dataset；散列瓦片目录 `{z}/{x}/{y}.{png\|jpg\|webp}`（可统一顶层包装或 `tiles/`）、瓦片 ZIP、MBTiles | `outputFormat`=`mbtiles`\|`directory`\|`zip`=mbtiles；`tileScheme`=`xyz`\|`tms`=xyz（**输出** y 编号规则）；`imageFormat`=`keep`\|`png`\|`webp`\|`jpg`=keep；`minZoom`/`maxZoom` 0..22（可选）；`inputScheme`（别名 `sourceScheme`）`xyz`\|`tms`（可选，覆盖全部输入方向） | 输入按 XYZ/TMS 归一（目录/ZIP 默认 xyz，可由同目录 `metadata.json` 覆盖；MBTiles 默认 tms，可由 `metadata.scheme` 覆盖；`inputScheme` 优先级最高）；多输入按顺序合并、同一 `(z,x,y_xyz)` 后者覆盖前者并记 warning。输出：`directory` 根 `{z}/{x}/{y}.{ext}` + `metadata.json`（primary 为 None）；`zip` → `tiles.zip`；`mbtiles` → `tiles.mbtiles`（含 `metadata`/`tiles` 表与唯一索引；`metadata.scheme` 记录输出约定，默认 `xyz`，非 scheme-aware 客户端需注意 MBTiles 1.3 默认 TMS 约定，可显式传 `tileScheme=tms`）。`srid=3857`（Web Mercator 瓦片方案）、bbox 由输出瓦片范围反算 WGS84。`imageFormat` 转换用 Pillow（jpg/webp 质量 90；jpg 透明合成白底；同格式不重编码；MBTiles 仅单一格式，`keep` 混合源报错）。注册（类别 `model_3d`）：`directory` 多文件且无 primary → `gis-models` 的 `toolbox/{id}`；`tiles.mbtiles`/`tiles.zip` 单文件 → `toolbox/{id}/{primary}`。 |
| `toolbox_imagery_process`（已废弃） | `imagery` → `imagery` | workspace/dataset；影像栅格（`.tif/.tiff/.img/.jp2/.vrt` 等，可多输入/目录/ZIP；`gdalinfo` 探测失败、缺 CRS/WGS84 范围即报错） | `operation`=`tile`\|`mosaic`\|`clip`\|`nodata_clean`=tile；`minZoom` 0..22=0；`maxZoom` 0..22=16；`format`=`png`\|`webp`\|`jpg`\|`geotiff`=png；`outputPackage`=`directory`\|`mbtiles`\|`zip`\|`file`=directory；`resampling`=`nearest`\|`bilinear`\|`cubic`\|`average`=bilinear；`clipGeoJsonPath`（`operation=clip` 必填，相对 dataDir 的 GeoJSON，仅 Polygon/MultiPolygon，经 `safe_param_path` 校验）；`blackValue`=0、`blackTolerance`=0（`nodata_clean` 的黑色判定值与容差） | 流程：逐输入 `gdalinfo -json` 探测 → 按操作生成中间 GeoTIFF：`mosaic`（`gdalbuildvrt`+`gdal_translate`；单源直接压缩转存）、`clip`（`gdalwarp -cutline -crop_to_cutline -dstalpha`）、`nodata_clean`（`nearblack -setalpha`，仅 Byte RGB/RGBA）、`tile`（优先 `gdal2tiles --xyz --profile=mercator`，缺失时逐瓦片 `gdalwarp` 回退；非 8-bit 先转 8-bit；256×256，webp/jpg 经 Pillow；NoData/越界透明）。组合约束：`tile` 仅支持 `directory`/`zip`/`mbtiles`（不支持 `file`，format 为 png/webp/jpg）；`mbtiles` 仅 `tile`；`mosaic`/`clip`/`nodata_clean` 仅 `directory`/`file`/`zip`。产物：`tile`+`directory` → 根**仅有** `{z}/{x}/{y}.{png\|webp\|jpg}`（无额外元数据文件；元数据在 summary/task-meta；`primary_file` 为空）；`tile`+`zip` → `tiles.zip`；`tile`+`mbtiles` → `tiles.mbtiles`（`tiles` 行按 TMS 存储，metadata `scheme=tms`；写 warning 提示 Cesium 不能直接按 URL 模板读取）；单栅格操作 → `{operation}.{ext}`（如 `mosaic.tif`/`clip.png`；`zip` 时为 `{operation}.zip`）作为 primary。`tile` 的 `srid=3857`；单栅格操作的 `srid` 为输出数据 CRS；bbox 恒 WGS84。瓦片总数受 `MAX_TERRAIN_TILES`（默认 1024）约束，超限报错。注册映射：类别 `imagery` 且根为 `{z}/{x}/{y}.ext` 瓦片 → `gis-cog` 的 `tiles/{id}`；单 `.tif/.tiff` → `cog/{id}.tif`；其他（如 `tiles.zip`/`tiles.mbtiles`/`mosaic.png`）→ `toolbox/{id}/...`。 |
| `toolbox_terrain_tiles` | `terrain` → `terrain` | workspace/dataset；DEM `.tif/.tiff/.img/.dem/.hgt/.vrt`（可多输入/目录/ZIP；缺 CRS/WGS84 范围/geoTransform 报错） | `format`=`quantized_mesh`\|`terrain_rgb`=quantized_mesh；`minZoom` 0..18=0；`maxZoom` 0..18=14；`vertexNormals`=true（Quantized-Mesh `octvertexnormals`）；`waterMask`=false（Quantized-Mesh `watermask`）；`outputPackage`=`directory`\|`mbtiles`\|`zip`=directory | 多输入先 `build_mosaic` 统一 CRS/NoData/分辨率 → 实际 zoom 受 `MAX_TERRAIN_ZOOM`（默认 12）与 `MAX_TERRAIN_TILES`（默认 1024）钳制（写 warning，全被钳制时失败）。**Terrain-RGB**：复用 `terrain_tiles` 的 Web Mercator XYZ 切片与 PNG 编码，输出 `layer.json`（`scheme=xyz`、`format=terrain-rgb`）+ `{z}/{x}/{y}.png`。**Quantized-Mesh 1.0**：EPSG:4326 全球地理瓦片金字塔（0 级 2×1，TMS y 自南向北，与 Cesium `GeographicTilingScheme` 一致），重采样到全局采样网格、逐瓦片 65×65 规则网格编码并 gzip；相邻瓦片共享同一全局采样网格，边缘顶点高度严格一致；`layer.json` 含 `format=quantized-mesh-1.0`、`scheme=tms`、`projection=EPSG:4326`、`available`（TMS 行号）、`extensions`；`minZoom>0` 被忽略并写 warning（Cesium 通常要求 0 级起完整金字塔）。产物：`directory` → 根 `layer.json` + 瓦片（primary=`layer.json`）；`zip` → `terrain.zip`（包根 `layer.json` + 瓦片）；`mbtiles` → `terrain.mbtiles`（`metadata`+`tiles` 表，TMS 行号，`layerJson` 写入 metadata）。`srid=4326`、bbox 为 DEM WGS84 范围；summary 另记 `tileSrid`（Terrain-RGB 3857 / Quantized-Mesh 4326）。注册映射：类别 `terrain` 且根有 `layer.json`（`directory` 的两种格式均如此）→ `gis-terrain` 的 `terrain/{id}`（artifact_key=前缀）；`terrain.zip`/`terrain.mbtiles` 等无根 `layer.json` → `toolbox/{id}/...`（`gis-terrain`）。 |
| `toolbox_vector_tiles` | `vector` → `vector` | workspace/dataset；矢量 `.shp/.gpkg/.geojson/.json`（可多文件/目录/ZIP；多图层/多文件合并为单一 MVT 图层） | `minZoom` 0..20=0；`maxZoom` 0..20=14；`outputPackage`=`mbtiles`\|`directory`\|`zip`=mbtiles；`simplify`=true | GDAL/OGR 子进程：`ogr2ogr -f GeoJSONSeq -t_srs EPSG:4326` 统一 → 合并为单一 GeoJSONSeq（校验几何/跳过空几何）→ `ogr2ogr -f MVT` 生成瓦片（`SIMPLIFICATION=1.0` 当 simplify=true，否则 0）。输出：`directory` 根 `{z}/{x}/{y}.pbf` + `metadata.json`（XYZ、未压缩 PBF；primary=`metadata.json`）；`zip` → `<name>.zip`；`mbtiles` → `<name>.mbtiles`（GDAL 的 TMS 布局转换为 XYZ：`tile_row=2^z-1-y`；metadata `scheme=xyz`、`format=pbf`，gzip PBF 原样保存）。`srid=4326`、bbox WGS84。注册（类别 `vector`）：`gis-cog` 的 `toolbox/{id}`（单文件时 `toolbox/{id}/<primary>`，目录输出无 primary 时为前缀）。 |
| `toolbox_format_reproject`（已废弃） | `vector` → `vector`（`dataKind=vector`）或 `imagery` → `imagery`（`dataKind=raster`） | workspace/dataset；矢量 `.shp/.gpkg/.geojson/.json/.kml/.dxf` 等、栅格 `.tif/.tiff/.img/.vrt` 等（可多输入/目录/ZIP） | `dataKind`=`vector`\|`raster`=vector；`targetFormat`：矢量 `shp`\|`geojson`\|`gpkg`\|`kml`\|`dxf`=gpkg，栅格 `geotiff`\|`cog`\|`img`=geotiff；`targetSrid` 2000..100000=4490；`sourceSrid` 2000..100000（可选，缺省由 GDAL 读取源 CRS）；`encoding`=UTF-8（Shapefile 属性编码） | 每个输入生成一个输出（矢量多图层且目标格式仅支持单图层时按图层拆分）：矢量 `ogr2ogr -f <driver> -t_srs EPSG:<targetSrid>`（可选 `-s_srs`；Shapefile 追加 `-lco ENCODING=<encoding>`）；栅格 `gdalwarp` 重投影（GeoTIFF→GTiff、IMG→HFA、COG 先临时 GTiff 再 `gdal_translate -of COG`），保持波段数/数据类型/nodata 语义。逐一回读校验 CRS、要素数/尺寸，并把范围经 `gdaltransform` 换算/读 `wgs84Extent` 求并集为 WGS84 bbox。Shapefile 文件集另打包为 `<name>.zip` 作为 `primary_file`；其他格式以第一个逻辑输出文件为 primary。`srid=targetSrid`。注册：`vector` → `gis-cog` 的 `toolbox/{id}/<primary>`（或前缀）；`raster` 若仅一个 `.tif` → `cog/{id}.tif`，否则 `gis-cog` 的 `toolbox/{id}/...`。 |

> 控制面额外约束（`ToolboxServiceImpl.validateAndFillParams`，Worker 侧同样校验/容错）：`heightField`/`baseHeightField`/`elevationField` 满足属性名正则；`defaultHeight`/`heightScale`/`scale`/`geometricErrorScale`/`interval`/`tolerance`（vector_simplify）为正数；`simplifyRatio` 0.05..1.0；`lodLevels` 1..4；`maxPointsPerTile` 1000..500000；`maxConcurrency` 1..16；`minZoom`/`maxZoom` 范围与 `min<=max`；`targetSrid`/`sourceSrid` 2000..100000；`encoding` 仅支持 UTF-8/GBK/GB18030 等（详见实现）。**v1.13 现行 imagery_tiles 约束**：`tileSrid` 仅接受 `3857`/`4326`（默认 3857；控制面接受数值或字符串，字符串可带 `EPSG:` 前缀；其它值报“切片坐标系仅支持 3857 或 4326”）；`nodataColor` 为空/空白表示不启用，否则必须为 `#RRGGBB`（控制面规范为大写十六进制）；`nodataTolerance` 为 0..50 整数（默认 5，越界报错）；`format` 仅 `png`/`webp`/`jpg`，`outputPackage` 仅 `directory`/`mbtiles`/`zip`，`resampling` 仅 `nearest`/`bilinear`/`cubic`/`average`。**历史**：`nodataValue`/`tolerance`（`toolbox_imagery_nodata`）0..255/0..50 与 `toolbox_imagery_clip.clipGeoJsonPath`（按 dataDir 校验并归一化）的控制面校验仅对已废弃工具保留于 v1.12 及更早记录，v1.13 控制面不再受理这两类新提交；Worker 对直接提交的废弃类型仍按旧参数规则执行。

### 8.3 产物、`task-meta.json` 与 `result_json`

- 所有产物位于 `<dataDir>/<outputDir>/`；`task-meta.json` **只写本地**，不进入 `files` 清单，也**不会上传 S3**（上传目录时由基座显式排除）。`result_json` 写入 `gis_core.gis_jobs.result_json`（V11；旧库缺列时跳过并仍写 task-meta）。
- `result_json`（成功）必含字段：

| 字段 | 说明 |
| --- | --- |
| `success` | 固定 `true`（失败不写成功摘要）。 |
| `schemaVersion` | 结果结构版本，当前 `"1.0"`（同时写入 task-meta；旧约定未列出，属允许的附加字段）。 |
| `jobId` / `toolType` / `taskName` | 任务 ID、`job_type`、`gis_jobs.task_name`。 |
| `outputDir` | 相对 dataDir 的输出目录，与控制面下发一致。 |
| `generatedAt` / `durationMs` | 收尾时间（UTC ISO-8601 毫秒，`Z`）与收尾耗时（非负整数毫秒）。 |
| `inputMode` | `workspace` 或 `dataset`。 |
| `srid` | 数据 CRS 的 EPSG 整数；无明确 CRS 时可为 `null`。 |
| `bbox` | WGS84 `[west,south,east,north]` 或 `null`；必须满足 -180≤west<east≤180、-90≤south<north≤90。 |
| `files` | `[{path, size}]`，按 `path` 升序；`path` 为相对 outputDir 的 POSIX 路径（不含 `task-meta.json`）；`size` 为字节数。 |
| `fileCount` / `totalBytes` | `files` 的条目数与字节总和。 |
| `taskMeta` | 固定 `"task-meta.json"`（相对 outputDir）。 |
| `registered` | 是否完成注册（= `registerAsDataset`）。 |
| `datasetId` | 注册时为 `targetDatasetId`，否则 `null`。 |
| `artifactKey` | 注册后的成品 Key（或前缀，见 §8.4）；未注册为 `null`。 |
| `bucket` / `prefix` | 注册时上传桶名与对象前缀；未注册为 `null`。 |
| `summary` | 算子专属统计对象（对象；至少 `{}`）。 |
| `warnings` | 字符串数组（降级、近似、跳过项等中文说明），无则 `[]`。 |

- `toolbox_imagery_tiles` 额外在 `result_json` **顶层**回写 `tileSrid`（整数 `3857`/`4326`，实际切片坐标系），并同步写入 `task-meta.json`（两处一致）；其 `result_json.srid` = `tileSrid`、`bbox` 为源数据 WGS84 bbox，`summary` 记录 `tileSrid`/`projection`/`merged`/`inputCount`/`nodataColor`/`nodataTolerance`/`nodataApplied` 等。其余算子的顶层结构化字段不变。
- `task-meta.json` 包含与 `result_json` **完全一致的上述字段**，并额外包含：`inputs`（按 `inputPaths` 顺序的 `[{source:"workspace", path, kind:"file"|"directory"}]`，或 `[{source:"dataset", datasetId, name, category, rawKey, artifactKey}]`）、`parameters`（工具专属参数最终值；默认由 `tb.tool_params` 记录，个别算子会补充规范化后的完整参数）、`coordinateSystem`（`{srid, bboxSrid}`，`bboxSrid` 在有 bbox 时为 4326，否则可为 null）。`task-meta.json` 示例：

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
  "files": [
    {"path": "tiles/0.b3dm", "size": 12345},
    {"path": "tileset.json", "size": 2345}
  ],
  "fileCount": 2,
  "totalBytes": 14690,
  "taskMeta": "task-meta.json",
  "registered": true,
  "datasetId": 150,
  "artifactKey": "models/150/tileset.json",
  "bucket": "gis-models",
  "prefix": "models/150",
  "summary": {"tileCount": 1, "buildingCount": 3},
  "warnings": [],
  "inputs": [{"source": "workspace", "path": "inputs/e2e_v20_20261227_124611/white_model/buildings.geojson", "kind": "file"}],
  "parameters": {"heightField": "height", "baseHeightField": "base", "heightScale": 1.0, "defaultHeight": 10.0, "color": "#E2E8F0", "textureMode": "none", "lodLevels": 2, "keepAttributes": true, "draco": false},
  "coordinateSystem": {"srid": 4326, "bboxSrid": 4326}
}
```

> 字段名与层级为稳定契约；`summary` 与 `parameters` 的内部键由各算子定义（README 5.22 与各 handler 文档列出）。`toolbox_imagery_tiles` 的额外顶层 `tileSrid` 亦为稳定字段（现行工具中仅该工具输出；旧复合 `toolbox_imagery_process` 的 `tile` 兼容路径也附带 `tileSrid=3857`）。`result_json` 不含 `center`；若算子提供 center，则仅在派生 `gis_datasets.center_lng/lat/alt` 中体现（未提供时保持控制面预建值/为空）。`warnings` 不得为 null。

### 8.4 注册映射（`registerAsDataset=true`）

派生数据集由控制面预建（`status=processing`）；对 `toolbox_imagery_tiles`，控制面按任务的 `tileSrid` 把派生数据集预建为 `srid=tileSrid`（`3857` 或 `4326`），与 Worker 回写的 `result_json.srid`/顶层 `tileSrid` 一致；对 `toolbox_reproject`，按 `targetSrid` 预建。Worker 成功收尾时上传 S3、回写同一行（`status=ready`、`artifact_key`、`srid`、`bbox`、可选 `center_*`、`meta_json` 合并）。**重试期间派生数据集保持 `processing`**；仅当重试耗尽、任务最终 `failed` 时（`fail_job` 且 `attempt >= MAX_RETRIES`）才置 `status=failed` 并写 `meta_json.toolboxError`。上传整目录时排除 `task-meta.json`；S3 对象集合必须与 `files` 一一对应（`prefix/<path>`）且字节数一致，否则本次尝试失败（不标记 ready，按重试策略处理）。

| 判定条件（按顺序） | 桶 | `prefix` | `artifact_key` | 上传方式 |
| --- | --- | --- | --- | --- |
| 数据集类别 `model_3d` 且 outputDir 根存在 `tileset.json` | `S3_MODELS_BUCKET`（默认 `gis-models`） | `models/{targetId}` | `models/{targetId}/tileset.json` | 整目录 |
| 数据集类别 `terrain` 且根存在 `layer.json` | `S3_TERRAIN_BUCKET`（默认 `gis-terrain`） | `terrain/{targetId}` | `terrain/{targetId}`（前缀） | 整目录 |
| 数据集类别 `imagery` 且根文件全部匹配 `^\d+/\d+/\d+\.(png\|webp\|jpg\|jpeg\|pbf\|terrain)$`（至少一个） | `S3_COG_BUCKET`（默认 `gis-cog`） | `tiles/{targetId}` | `tiles/{targetId}`（前缀） | 整目录 |
| 数据集类别 `imagery` 且产物恰为 1 个 `.tif/.tiff` 文件 | `S3_COG_BUCKET`（默认 `gis-cog`） | `cog/{targetId}` | `cog/{targetId}.tif` | `upload_cog` 单对象 |
| 其他（`model_3d` 无根 `tileset.json`；`terrain` 无根 `layer.json`；`vector`；`imagery` 其他形态） | 类别映射：`terrain`→`gis-terrain`；`model_3d`/`geology`→`gis-models`；`gravity_field`→重力桶；其余（含 `vector`/`imagery`）→`gis-cog` | `toolbox/{targetId}` | 单文件：`toolbox/{targetId}/<该文件相对路径>`；多文件且算子传 `primary_file`：`toolbox/{targetId}/<primary_file>`；多文件且无 primary：`toolbox/{targetId}`（前缀） | 整目录 |

- 类别映射来源（控制面 `resolveDatasetCategory`）：`tiles3d`/`postprocess` → `model_3d`；`imagery` → `imagery`；`terrain` → `terrain`；`vector` → `vector`。因此 `toolbox_tiles_package` 的瓦片包注册为 `model_3d`（即使内容为 PNG 瓦片），`toolbox_vector_tiles` 注册为 `vector` 但产物在 `gis-cog` 的 `toolbox/{id}` 下；如需出图面直接消费瓦片，请按出图面约定编排（例如影像类 `imagery` 才走 `tiles/{id}`）。
- `toolbox_imagery_tiles` 的注册：`outputPackage=directory` 时输出根为 `{z}/{x}/{y}.{ext}` 瓦片，**无论 `tileSrid=3857` 还是 `4326`** 都命中上表 `imagery` 瓦片分支（`gis-cog` 的 `tiles/{id}`，整目录上传）；`outputPackage=zip` 产出 `tiles.zip`、`mbtiles` 产出 `tiles.mbtiles`，均为单文件，走 `toolbox/{id}/<file>` 分支。4326 geodetic 切片只是瓦片行列网格不同（x 列数为 `2^(z+1)`），对象 Key 形态与分支判定不变。
- 成功回写 `gis_datasets`：`status='ready'`、`artifact_key=<上表>`、`srid=result_json.srid`、`bbox=result_json.bbox`、`center_lng/lat/alt`（算子提供时）、`meta_json = 既有 meta（通常为 {}） || {kind:"toolbox", generator:<tool_type>, toolboxTool:<tool_type>, outputDir, artifactKey, artifactBucket, artifactPrefix, fileCount, totalBytes, srid, bbox, summary, warnings, taskMeta:"<outputDir>/task-meta.json", taskMetaFile:"task-meta.json", ...算子专属 meta}`；`raw_key` 保持控制面预建的 `toolbox/<outputDir>`；不修改 `name/category/tenant_id/source_dataset_id`。
- 幂等/重试：同一任务失败后重试期间，任务回 `pending`（`progress=0`、`error_message`=最后失败原因），派生数据集保持 `processing`；重试成功后覆盖同一 targetDatasetId 的 S3 前缀并置 ready；重试耗尽最终失败才置 failed + `toolboxError`。旧前缀下不属于本次 `files` 的多余对象不会被自动删除（上传前后仅校验本次对象集合；建议同一目标前缀的并发任务串行）。失败尝试不上传（上传中途失败可能残留部分对象，但数据集不会 ready；最终失败时不写 artifact_key）。
- 未注册：不调用 S3 上传、不修改任何 `gis_datasets` 行（`dataset mode` 下源数据集只读），`result_json.registered=false`、`datasetId/artifactKey/bucket/prefix=null`。

### 8.5 失败语义

- 任一校验/处理/上传失败：本次尝试抛 `HandlerError`/其他异常（带中文原因），Worker 调 `fail_job`，按 `MAX_RETRIES`（默认 3，指最大尝试次数）分两种结果：
  - **未耗尽**（`attempt < MAX_RETRIES`）：任务回 `pending`（`worker_id=NULL`、`lease_until=NULL`、`progress=0`、`error_message`=最后失败原因、`finished_at=NULL`）；**派生数据集保持 `processing`，不写 `toolboxError`、不写 artifact_key**；等待下一次抢占（RabbitMQ 重投 / PG 轮询）。
  - **耗尽**（`attempt >= MAX_RETRIES`）：任务置 `failed`、`finished_at=now()`；注册任务把派生数据集置 `status=failed` 并 `meta_json.toolboxError=<error_message>`（`artifact_key` 不写/保持原值）；`gis_jobs.result_json`（V11）写失败摘要 `{success:false, error, toolType, jobId}`（不写 taskName/outputDir/files 等成功字段）。未注册任务不改数据集。
- 重试成功：任务 `succeeded`，`result_json`/task-meta 为成功摘要，派生数据集置 `ready`；`fail_job` 在重试期间不触碰数据集 artifact_key/bbox。
- 算子可能已在 `<dataDir>/<outputDir>` 留下本次尝试的部分产物（未上传）；`task-meta.json` 仅在成功收尾时写出；最终失败任务的 `result_json` 为上述失败摘要（`success=false`），不会留下 `success=true`。重试时各算子在写出前清理自己上次的产物（同一 outputDir），基座的 `files` 只收集当前尝试产物。
- 外部取消（控制面 `cancelJob` 置 `canceled`）、租约丢失、停机宽限释放不会走 `fail_job` 的耗尽回写：派生数据集保持 `processing`（不因本次取消置 failed），不写成功摘要、不上传；后续是否重试/置 failed 由控制面（retry/cancel 编排）与重试耗尽回收决定。
- 失败任务若派生数据集仍为 `processing`（任务处于重试中、被取消、或 Worker 异常退出未回写），需要控制面/运维按任务状态/重试处理；PG 轮询器的 `fail_exhausted_jobs` 在回收“重试已耗尽但未终态”的任务时，把 toolbox 任务的所属派生数据集置 failed 并写 `toolboxError`（`_RETRY_EXHAUSTED_MESSAGE`），未注册任务仅处理 job。
- Node 工具缺失或执行失败：`merge`/`upgrade_1_1` 的明确 `ToolboxNodeUnavailableError` 触发 Python 回退（并写 warning）；`compress` 与 OSGB 无回退，直接失败并给出 Node 24/`node_modules` 提示。

### 8.6 运行环境与本地联调

- **镜像**（[Dockerfile](../../services/processor/Dockerfile)）：基础 `ghcr.io/osgeo/gdal:ubuntu-small-3.10.2`；多阶段构建从 nodejs.org 下载 Node **24.22.0** linux-x64 并校验 SHA-256，运行 `npm ci --omit=dev --ignore-scripts --no-audit --no-fund` 安装 `tools/toolbox-node` 生产依赖；最终镜像含 `/usr/local/bin/node`、`/usr/local/bin/npm`、`npx` 与 `/opt/toolbox-node`（包装脚本 + `node_modules` + `package*.json`），并设 `ENV TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules`。`.dockerignore` 排除宿主机 `tools/toolbox-node/node_modules`（Windows 原生模块不可用于 Linux）。Python 依赖新增 `Pillow>=10,<13`、`laspy[lazrs]>=2.5,<3`、`pyproj>=3.6,<4`（随 `pip install .`）。
- **控制面 dataDir → Worker**：控制面下发宿主机绝对路径；容器内通过 bind mount 挂到 `/app/toolbox` 并设 `TOOLBOX_DATA_DIR=/app/toolbox`。Worker 只把 dataDir 根映射为本地挂载点，`outputDir`/`inputPaths` 仍以相对路径校验在根内。Windows Docker Desktop 下 `<repo>/services/console-server/data/toolbox:/app/toolbox` 对容器 UID 10001 可读写（2026-12-27 实测）。
- **容器参数**：保留既有只读 rootfs、`cap-drop ALL`、`no-new-privileges`、`/app/work` 2 GiB 与 `/tmp` 256 MiB tmpfs、`deploy_default` 网络、`127.0.0.1:9090`、DB/S3 env 覆盖；新增挂载与 `TOOLBOX_DATA_DIR`/`TOOLBOX_NODE_MODULES`。脚本 `scripts/dev_worker_container.ps1` 提供 `build`/`preview`（临时容器 19090、`WORKER_QUEUES=light`）/`cutover`/`rollback`/`status`；v1.13 起脚本默认 `RollbackImage=gis-processor:0.1.0-v20`（v1.12 的 20 工具 Worker）、cutover 后新镜像打标签 `gis-processor:0.1.0-v21`，容器内计数断言为 17 现行 + 6 废弃 = 23 个 toolbox、共 41 个算子。v1.12 时点（2026-12-27，历史）实测 rollback 到 `-v19`（29 个 jobTypes、`/readyz` 200）后再 cutover 回 `-v20`；v1.13 实测新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）经 19090 预检（41 jobTypes = 18 既有 + 17 现行 + 6 废弃兼容；Node v24.22.0、依赖与挂载正常）后 cutover 成功，旧镜像 `-v20`（ID `37944cf0de44`）保留为默认回滚目标（本次未实跑 rollback）。
- **端到端**：`scripts/e2e_toolbox.py`（仓库 `.venv` 运行）生成 17 个现行主算子与 8 个变体的最小输入到 `<dataDir>/inputs/e2e_v20_<runId>/`（`RUN_PREFIX=e2e_v20` 保持稳定，`--cleanup` 可回收历史轮次），按 §8.1 语义直插 `gis_jobs`/派生 `gis_datasets`（`QUEUE_BACKEND=postgres`；不写 outbox），轮询并校验 `result_json`/`task-meta.json`/输出文件/S3/派生数据集。主集 keys（17，对应 17 个现行工具）：`white_model`、`model_to_3dtiles`、`model_convert`、`pointcloud`、`osgb`、`transform`、`merge`、`compress`、`tiles_package_zip_dir`、`imagery_tiles`、`terrain_tiles`、`terrain_mosaic`、`dem_contour`、`vector_tiles`、`vector_simplify`、`reproject_vector`、`format_convert_vector`（v1.12 的 `imagery_mosaic`/`imagery_clip`/`imagery_nodata` 已随工具下线移除）；变体 8 个：`tiles_package_mb_zip`、`terrain_rgb`、`tiles_package_dir_mb`、`imagery_tiles_multi_4326`、`dem_contour_geojson`、`vector_simplify_shp`、`reproject_raster`、`format_convert_raster`——`imagery_tiles_multi_4326` 以两幅输入（含黑边的 `beijing_rgb_border.tif` + 东部重叠 `beijing_rgb_2.tif`）、`minZoom=0/maxZoom=1`、`tileSrid=4326`、`nodataColor=#000000`、`nodataTolerance=5` 覆盖多输入合并切片 + 4326 geodetic + nearblack 去边（注册，校验派生数据集 `srid=4326` 与顶层 `tileSrid`）；v1.12 的 `imagery_mosaic_geotiff` 已移除。`--only dataset_reproject,dataset_transform` 跑 dataset 输入模式（现有 ready 数据集 40/138，非注册，校验 `inputMode=dataset`、`task-meta.inputs[0].source=dataset`、源数据集行逐字段不变）。脚本 preflight 检查运行中容器具有 toolbox env，且 Worker 的 `TOOLBOX_ACTIVE_JOB_TYPES` 与 17 个现行工具目录一致、17 个均已注册、`TOOLBOX_LEGACY_JOB_TYPES` 恰为 6 个；`--with-failure-check` 追加缺少 `heightField` 的注册白模任务验证失败语义（默认 `MAX_RETRIES=3`，仅耗尽后任务/派生数据集 failed 并写 `toolboxError`）；`--cleanup`/`--cleanup-only` 只清理 `e2e_v20` 任务/派生数据集/S3 对象（含单对象 `cog/{id}.tif`）/本地目录，不触碰业务数据、outbox 与源数据集。
- **v1.13 门禁/实机验证记录（2026-12-27）**：全量 `pytest -q` **2700 passed, 58 skipped**（基线 v1.12 为 2670/58，+30；skip 为未配置真实 PostGIS/RustFS/RabbitMQ 或平台无法建符号链接的既有用例）；`ruff check .`/`ruff format --check .` 通过（147 files already formatted）。新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）经 19090 预检后 cutover（未实跑 rollback；旧镜像 `-v20` 保留）。E2E 主集 `--with-failure-check --cleanup` run `v113_main` **24/24 通过 + 失败检查通过**（OSGB 无真实样例 skip；jobs 288–311 成功，失败检查 job 312/派生 dataset 233 最终 failed 并写 `toolboxError`；清理 `{jobs:25,datasets:19,s3_objects:35,local_dirs:26,errors:[]}`）；新变体 `imagery_tiles_multi_4326`（job 307、dataset 230）产出 `0/1/0.png`、`1/3/0.png`，`tileSrid=4326`、`merged=true`、`inputCount=2`、`nodataColor=#000000`、`nodataApplied=true`，注册 `gis-cog` 的 `tiles/230`、派生数据集 srid=4326。dataset 模式 run `v113_dataset` **2/2 通过**（jobs 313–314，源数据集 40/138 未变；清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`）。两次 E2E 运行时引擎均为 `gdalwarp`；`gdal2tiles` 的 4326 路径仅由单元测试/过滤逻辑覆盖，未在真实 `gdal2tiles` 可执行文件上实跑。证据：`work/e2e_toolbox_report_v113_main.json`、`..._v113_dataset.json`（gitignored）与 [`docs/archive/2026-12-27-imagery-v113-completed.md`](../archive/processor/2026-12-27-imagery-v113-completed.md)。
- **v1.12 实测（历史，非 v1.13 当前结果）**：实测（2026-12-27 20:46–20:47 CST，镜像 `gis-processor:0.1.0-v20` ID `37944cf0de44`，Worker `cea2a1913656-1-2e25f1a9`）：主集 `--with-failure-check --cleanup` run `20261227_124611` **27/27 通过 + 失败检查通过**（`osgb` 无真实样例 skip、工具链检查通过；jobs 258–284 成功，失败检查 job 285/派生 dataset 214 最终 failed；清理 `{jobs:28,datasets:21,s3_objects:36,local_dirs:29,errors:[]}`）；dataset 模式 run `20261227_124643` **2/2 通过**（jobs 286–287，源数据集 40/138 未变；清理 `{jobs:2,datasets:0,s3_objects:0,local_dirs:3,errors:[]}`）。首轮 run `20261227_124222` 仅 `model_convert` 因结果 srid 与预建派生数据集默认 4326 不一致失败，已修正为 workspace 默认 4326（dataset 模式沿用源数据集 srid）并重建镜像复跑通过。证据：`work/e2e_toolbox_report_20261227_124611.json`、`..._124643.json`（gitignored；v1.12 历史证据）。
- **控制面 API 鉴权**：`/api/v1/admin/toolbox/*` 需 Bearer JWT（`POST /api/v1/auth/challenge` 的 SHA-256 PoW → `POST /api/v1/auth/login`）。本地 E2E 不依赖管理员口令；人工验证可用控制面 UI（5173）或带令牌调用。

### 8.7 已知限制（v1.13 数据工坊；保留 v1.12/v1.9 历史条目）

- **v1.13 现行工具边界**：`toolbox_imagery_tiles` 多输入先用 `gdalbuildvrt` 合并（不重投影、不跨 CRS 拼接；输入需相互兼容），单幅直接处理；`tileSrid=3857` 为 Web Mercator XYZ、`4326` 为 WGS84 geodetic XYZ（一般 z 时 x 列数为 `2^(z+1)`、y 行数为 `2^z`，与 3857 网格不同，等价 gdal2tiles `--profile=geodetic --xyz`/Cesium `GeographicTilingScheme`）；`nodataColor` 仅在 8-bit 切片源上经 `nearblack -setalpha` 去除与边界连通的近似目标色，内部同色不改，JPG 无 Alpha（透明区域合成黑底并写 warning），不启用时行为与 v1.12 相同；`mbtiles` 行号仍按 TMS、`metadata.scheme=tms`，不能直接按 URL 模板供 Cesium 读取；`directory` 输出仍不写 `metadata.json`；海量瓦片受 `MAX_TERRAIN_TILES`（超限自动降 `maxZoom`；仅 `minZoom` 一层仍超限则报错）、磁盘/超时约束。旧 `toolbox_imagery_mosaic`/`toolbox_imagery_clip`/`toolbox_imagery_nodata` 自 v1.13 起仅历史重试兼容（旧行为/参数/产物不变，见 §8.2.1）；现行工具不再提供“影像镶嵌输出 GeoTIFF/COG”“按 GeoJSON 裁剪输出 GeoTIFF”“去边输出 GeoTIFF”的能力（既有 `clip` 算子仍可把单幅栅格裁剪为 EPSG:4326 COG，非数据工坊工具）。`toolbox_terrain_mosaic` 输出固定 `terrain_mosaic.tif`（GeoTIFF）且不生成 `layer.json`；`toolbox_dem_contour` 仅接受单个 DEM，零等高线直接报错，GeoJSON 固定 RFC 7946 WGS84，Shapefile 以确定性 ZIP 为主产物。`toolbox_vector_simplify` 仅接受单个矢量文件（GPKG 内多图层保留；GeoJSON/SHP 按图层拆分）；Shapefile 属性字段名仍受 10 字符驱动限制并写 warning。
- **重投影/格式转换边界**：`toolbox_reproject` 不提供输出格式选择（矢量固定 GeoPackage、栅格固定 GeoTIFF），同一任务同时含矢量和栅格会报错；`toolbox_format_convert` 不重投影，KML 驱动强制 WGS84、DXF 不保存 CRS 且属性丢失；两者都不修改源数据集。`toolbox_model_convert` 的 `draco=true` 当前无编码器直接报错，glTF 为 data URI 自包含单文件，OBJ/FBX/STL/PLY 转换不保留贴图并写 warning，输出无地理配准（`srid=null`）。
- **3D Tiles 拆分边界**：`toolbox_3dtiles_merge` 在 Node 不可用时回退 Python 合并但 Node 可用而执行失败时不回退；`toolbox_3dtiles_compress` 压缩仅 Node、无 Python 兜底，`textureFormat=webp` 仅处理包内 `.glb`（其余内容保留并 warning），`ktx2` 不支持；`upgradeTo11=true` 的前置升级可 Python 兜底，但随后压缩仍需 Node 24。`toolbox_model_to_3dtiles` 与 `toolbox_3dtiles_transform` 等既有边界同 v1.9 条目。
- **废弃兼容算子（6 个）**：`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject` 仅保留历史任务重试；控制面新提交会以“不支持的工具类型”拒绝，Worker 侧不承担新提交准入控制。三个旧影像单职责工具的典型能力（多输入合并切片、按 `nodataColor` 去边、`tileSrid` 选择 3857/4326）已由现行 `toolbox_imagery_tiles` 覆盖，但旧工具的参数/产物语义保持不变，仅用于重试。

- **OSGB 真实样例**：仓库与镜像不包含真实倾斜摄影 OSGB 数据，也没有可稳定从零合成、可被 OpenSceneGraph 读取的 OSGB 生成器。因此 `toolbox_osgb_3dtiles` 的包装器/运行环境（Node 24、`@haot/osgb-converter`、`osgb_convert.mjs` 语法与 `node_modules`）可验证，但真实转换需用户提供合法 OSGB 样例（`--osgb-sample <含 metadata.xml 的目录>`）；单元测试使用能在转换器预检阶段被接受的构造数据/替身，不等同真实数据转换。
- **压缩/纹理/模型能力边界**：`toolbox_white_model_3dtiles` 不支持 `textureMode=facade` 与 `draco=true`（明确报错）；`lodLevels=2..4` 的上层 LOD 为要素外接矩形包围盒代理（无属性、`refine=REPLACE`），非精确简化；高度缺失/负/非数值回退 `defaultHeight`；Shapefile 缺 `.prj` 按 EPSG:4326。`toolbox_pointcloud_3dtiles` 不支持 `draco=true`。OSGB 转换器固定输出 b3dm 内嵌未压缩 GLB + PNG（`textureFormat=webp/ktx2` 降级为 original，`rebuildTopLod=false`/`maxConcurrency` 不生效，均写 warning）。`toolbox_3dtiles_compress`（以及废弃兼容 `toolbox_3dtiles_process` 的 `compress`）仅 Node，`textureFormat=ktx2` 不支持，`webp` 仅处理包内 `.glb`，`.b3dm/.pnts/.gltf` 原样保留并写 warning。`toolbox_model_to_3dtiles` 明确报错不支持 `draco=true` 与 `textureFormat=webp/ktx2`（`original` 仅表示不转码，当前**不保留贴图**：只输出几何+材质基色，源含贴图时写 warning）；`simplifyRatio<1` 为纯 Python 顶点聚类近似降面（非 QEM，未达标写 warning）；**FBX 仅提取 Geometry 局部坐标**，不应用节点层级变换（Lcl Translation/Rotation/Scaling），不保留贴图/UV/动画；输出恒为 3D Tiles 1.1 + Y-up `model.glb`，旋转按 `Rz(-heading) @ Rx(pitch) @ Ry(roll)`（度）。
- **影像/地形产物细节**：`toolbox_imagery_tiles` 的 `directory` 只写根 `{z}/{x}/{y}.{png|webp|jpg}` 瓦片（不写 `metadata.json`；主产物为空，瓦片元数据在 `summary`/`task-meta.json`），因此无论 `tileSrid=3857` 还是 `4326` 都命中影像 `tiles/{id}` 分支；`zip`/`mbtiles` 产出单文件 `tiles.zip`/`tiles.mbtiles`（MBTiles 行按 TMS，`metadata.scheme=tms`，新增 `tileSrid`/`srid`），不命中 `tiles/{id}`，注册走 `toolbox/{id}/<file>`。`toolbox_terrain_tiles` 的 Terrain-RGB 与 Quantized-Mesh 在 `directory` 模式下都会在根写 `layer.json`（Terrain-RGB `scheme=xyz` / Quantized-Mesh `scheme=tms`、`projection=EPSG:4326`），故均注册为 `terrain/{id}`；`terrain.zip`/`terrain.mbtiles` 走 `toolbox/{id}/...`。`toolbox_imagery_tiles` 的 `minZoom`/`maxZoom` 实际受 `MAX_TERRAIN_TILES`（1024）限制：瓦片总数超限时自动降低 `maxZoom` 并写 warning，仅 `minZoom` 单层仍超限时报错；Quantized-Mesh 的 `minZoom>0` 被忽略并写 warning，zoom 受 `MAX_TERRAIN_ZOOM`/`MAX_TERRAIN_TILES` 钳制。
- **近似值**：白模 `lodLevels=2..4` 的上层 LOD 为近似代理（包围盒），不是精确简化；MVT 的 `simplify` 通过 OGR `SIMPLIFICATION` 因子控制；`tiles_package` 输出 bbox 由 Web Mercator 瓦片范围反算；3D Tiles 的 `box`/`sphere` 包围体换算 WGS84 bbox 存在近似。上述值不应作为高精度测绘依据。
- **注册映射限制**：`tiles_package` 与 `model_to_3dtiles`/`toolbox_3dtiles_transform` 等默认按控制面分类注册为 `model_3d`；`tiles_package` 的 PNG 瓦片不会进入影像 `tiles/{id}` 分支（出图面若需 XYZ 影像请用 `toolbox_imagery_tiles` 或既有影像算子）。`vector_tiles` 的 MVT 包注册为 `vector` 但对象在 `gis-cog` 的 `toolbox/{id}` 下，出图面需按此 Key 编排。注册后 `artifact_key` 与 meta 通用字段见 §8.4；`toolbox_imagery_tiles` 的 `directory` 输出无论 `3857`/`4326` 均命中影像 `tiles/{id}` 分支，`tiles.zip`/`tiles.mbtiles` 走 `toolbox/{id}/<file>`；废弃兼容 `toolbox_3dtiles_process` 的 `merge`/`upgrade_1_1` 输出根 `tileset.json` 时才走 `models/{id}`。
- **单任务/单 Worker 约束**：`gis_jobs` 锁粒度为 `job_id`，同一 outputDir/targetDatasetId 的并发任务会互相覆盖；`WORKER_CONCURRENCY` 默认 1（heavy 建议 1）；大瓦片/大模型/长转换受 `TASK_TIMEOUT_SECONDS`（单命令/Node 超时）、`TOOLBOX_MAX_OUTPUT_FILES/BYTES`、`/app/work` tmpfs 2 GiB、磁盘与内存约束；建议按工具调整超时/挂载大小。
- **环境/联调**：本地 E2E 通过直插 `gis_jobs` 提交，未覆盖控制面 HTTP 校验与 outbox→RabbitMQ 路径（控制面 V11/工具目录/提交接口已由控制面单测覆盖）；真实浏览器 UI 提交需管理员登录。`TOOLBOX_DATA_DIR` 映射只在 Worker 侧生效，控制面仍按宿主机路径浏览/校验文件。生产 K8s 需把共享存储挂到 heavy Worker 并为 deployment 增加 `TOOLBOX_DATA_DIR` 与 Node/镜像配置（当前 K8s 清单未默认启用工具箱挂载）。
