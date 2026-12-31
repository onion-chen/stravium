# 已完成任务归档：2026-12-26

> 来源：`docs/TASKS.md` v1.8（`ingest_imagery_tiles` / `ingest_terrain_tiles` 预切片 ZIP 入库算子）｜状态：**已完成并验收**
> 主契约：[`../开发任务与接口契约.md`](../开发任务与接口契约.md) **v1.10**（第 6、7 节）
> Registry：新增 `ingest_imagery_tiles`、`ingest_terrain_tiles`（均为 heavy、直接重任务），默认 Registry **18 个算子**（`probe` + 17 个 heavy）。

## 1. 新增算子：`ingest_imagery_tiles`（预切片栅格瓦片 ZIP 入库，heavy）

### 1.1 落地要点

- **任务/类别**：`JobType.INGEST_IMAGERY_TILES`；直接重任务（`job.dataset_id == dataset.id`）；`resolve_asset_kind == "imagery"`；`params_json` 忽略；`raw_key` 必须为 `gis-raw` 内 `.zip` 相对 Key（拒绝 URL、`/vsi*`、穿越/反斜杠/首尾空白）；ZIP 经 `safe_extract_zip` 安全解包（`MAX_ZIP_FILES` / `MAX_EXTRACT_BYTES`，防 Zip Slip/符号链接/加密成员/Zip Bomb/重复目标）。
- **布局**：全部瓦片必须同属一个瓦片根目录（根目录、单层/多层顶层目录包裹、或 `tiles/` 子目录均可）；成员名严格 `{z}/{x}/{y}.{png|webp|jpg}`（扩展名大小写不敏感、上传统一小写，非支持扩展名明确报错）；`0 <= z <= 22`、`0 <= x,y < 2^z`、瓦片非空；同一包只允许一种瓦片格式；隐藏路径与 `__MACOSX` 忽略；非瓦片形状额外文件（README/HTML/预览图/`*.aux.xml`）不参与上传。
- **可选元数据**：瓦片根目录或上层目录的 `tilemapresource.xml` / `metadata.json`。XML 拒绝 `DOCTYPE`/`ENTITY` 并限制 1 MiB，解析 `SRS`/`BoundingBox`/`Origin`/`TileFormat`/`TileSets`；SRS 仅接受 EPSG:3857/900913（或空），WGS84/其它明确报错。JSON 兼容 TileJSON（`bounds` 按 WGS84）与 camelCase/snake_case 字段（`bbox` 兼容 WGS84 度/Web Mercator 米）。两者并存以 JSON 为准，冲突只记 warning；`format`/`minzoom`/`maxzoom`/`tileSize` 与实际不符时仅 warning，**实际瓦片始终优先**。
- **bbox**：优先元数据；若为 Web Mercator 米按数值量级识别并换算为 WGS84（兼容 GDAL2Tiles 在 `SRS=EPSG:3857` 时把 `BoundingBox`/`Origin` 写成 WGS84 度的既有做法）；元数据缺失时按全部瓦片（各 zoom 最小/最大行列）反算 WGS84 并集。
- **TMS 归一化**：`tilemapresource.xml` 优先按 `Origin` 与 `BoundingBox` 的相对位置判方向（南侧底部 → tms，顶部 → xyz），其次 `tilemapservice`；`metadata.json.tileScheme` 可覆盖。源为 TMS 时上传前执行 `y_xyz = 2^z - 1 - y_tms`，产物统一为 Slippy Map XYZ，`gis-map-server` `/tiles` 直出无需再感知 TMS。`meta_json.tileScheme` 记录**源包**方向（`xyz`/`tms`），`artifactTileScheme` 固定 `"xyz"`，TMS 时 `tmsNormalized = true`。
- **产物/上传**：仅把校验通过的瓦片写入 `output/tiles/{z}/{x}/{y}.{ext}`，调用 `upload_directory` 一次上传到 `gis-cog` 桶 `tiles/{datasetId}`；`Content-Type` 由 `upload_directory` 按扩展名设置（png/webp/jpg → image/png、image/webp、image/jpeg）。`tilemapresource.xml`/`metadata.json` 不上传。上传后严格校验 bucket/prefix/file_count/total_bytes/完整 Key 集合。
- **回写**：`status="ready"`、`artifact_key="tiles/{id}"`、`srid=3857`、WGS84 `bbox`、不写 `center_*`；`meta_json` 含 `sourceType="pre_tiled_zip"`、`tileFormat`、`tileScheme`、`minZoom`、`maxZoom`、`tileCount`、`artifactTileScheme`、`tilesPerZoom`、`tileUrlTemplate`/`tilePathTemplate`、`artifactKey`/`artifactPrefix`/`tilesPrefix`、`sourceKey`、`bbox`/`wgs84Bounds`、`bboxSource`、`fileCount`、`totalBytes`、可选 `tileSize`、`tmsNormalized`、`warnings`。
- **进度/取消**：`5 → 15 → 20 → 25 → 30 → 50 → 70 → 75..95（上传）→ 96`；在下载后、解包后、校验/暂存循环、上传前后检查取消；`UploadCanceledError`/取消标志归一为 `TaskCanceledError`，取消不返回成功。全部上传异常包装为中文 `HandlerError`；回执不一致不返回 ready。

### 1.2 验证数字

- 新增 `tests/test_ingest_imagery_tiles.py`：**89** 项（XYZ/TMS 成功路径、顶层包裹/`tiles/` 子目录、TileJSON/自定义元数据、bbox 单位换算与瓦片反算、元数据冲突 warning、非法布局/坐标/格式/元数据、ZIP Slip/符号链接/限额、下载/上传异常与回执篡改、各阶段取消、默认 Registry/JobType、Worker 端到端）。
- 全量回归：`pytest -q` **1996 passed, 51 skipped**；`ruff check .` 与 `ruff format --check .` 通过。

### 1.3 限制与后续

- `MAX_ZIP_FILES` 默认 1000、`MAX_EXTRACT_BYTES` 默认 1 GiB（全局 ZIP 限额）：真实大范围预切片瓦片包通常超过 1000 个文件，部署时需按瓦片规模调大 `MAX_ZIP_FILES`（并评估 work 磁盘/内存）。
- 仅支持 `png`/`webp`/`jpg` 瓦片与单格式包；`.jpeg`/`.gif`/`.tif` 等不接收；不校验图片可解码性（仅校验路径/坐标/非空/格式单一），不做重采样/重编码。
- 仅支持 EPSG:3857 Web Mercator 预切片；`tilemapresource.xml` 明确声明 WGS84/其它 SRS 时拒绝。TMS 与 XYZ 的 bbox 单位识别是量级启发式（真实 Web Mercator 小范围、且全部数值同时落在经纬度范围内的极端情形可能误判；可用 `wgs84Bounds` 明确声明规避）。
- `tilemapresource.xml` 本身不上传；下游 `gis-map-server` 依 `meta_json.tileFormat` 选主格式，`tileScheme` 为源包溯源信息，产物始终为 XYZ。
- 未来如需支持 geodetic/其他 SRS 或 `@2x` 瓦片，应作为新契约扩展，不在本算子隐式兼容。

## 2. 新增算子：`ingest_terrain_tiles`（预切片地形瓦片 ZIP 入库，heavy）

### 2.1 落地要点

- **任务/类别**：`JobType.INGEST_TERRAIN_TILES`；直接重任务；`resolve_asset_kind == "terrain"`；`params_json` 忽略；`raw_key` 仅 `.zip` 相对 Key；同一 `safe_extract_zip` 安全解包与限额。
- **布局**：唯一 `layer.json` 必须与全部瓦片同级（根目录或任意层数统一顶层目录包裹；瓦片不允许跨目录）；成员名 `{z}/{x}/{y}.{ext}`（规范十进制整数，拒绝前导零；`z <= 22`、`x,y < 2^z`、非空）；同包只能一种地形格式。隐藏路径/`__MACOSX` 忽略；非瓦片形状文件（README/HTML/MapML/`*.aux.xml`/预览图等）不上传。
- **格式**：
  - Quantized-Mesh：仅 `.terrain`，字节原样上传/不解压；gzip 魔数由 `upload_directory` 自动设置 `Content-Encoding: gzip` 与 `Content-Type: application/vnd.quantized-mesh`。
  - Terrain-RGB：仅 `.png` 或 `.webp`（同包不可混用，也不可与 `.terrain` 混用）；其余扩展名显式报错。
  - 保留原 `y` 坐标与 `layer.json.scheme`（不做 TMS↔XYZ 翻转；Cesium 按 `layer.json` 读取）。
- **`layer.json`**：≤ 1 MiB、UTF-8（兼容 BOM）JSON 对象；`bounds` 必填，4 个有限 WGS84 数值且 `-180 <= west < east <= 180`、`-90 <= south < north <= 90`；原字节原样上传。`format` 可省略（按实际瓦片推断），支持 `quantized-mesh-1.0`/`quantized-mesh`/`quantized_mesh`、`terrain-rgb`/`terrain_rgb`/`mapbox-terrain-rgb`；`encoding` 仅允许与格式匹配的 Terrain-RGB 值（或 Quantized-Mesh 的 quantized 别名），矛盾/未知报错；`minzoom`/`maxzoom`/`tiles`/`scheme` 可选，不一致或非法仅写 `warnings`，实际文件统计为准。
- **产物/上传**：仅暂存 `layer.json` 原字节 + 规范化瓦片到 `output/terrain`；一次 `upload_directory` 上传 `gis-terrain` 桶 `terrain/{datasetId}`；严格核对 bucket/prefix/file_count/total_bytes/Key 集合与重复 key。
- **回写**：`status="ready"`、`artifact_key="terrain/{id}"`、`srid=4326`、`bbox=layer.json.bounds`、`center_lng=(west+east)/2`、`center_lat=(south+north)/2`、不写 `center_alt`；`meta_json` 含 `sourceType="pre_tiled_zip"`、`terrainFormat="quantized-mesh"|"terrain-rgb"`、`minZoom`、`maxZoom`、`tileCount`、`kind="terrain_tiles"`、`generator`、`datasetId`、`tileFormat`（`terrain`/`png`/`webp`）、`tilesPerZoom`、`tileUrlTemplate`、`layerJsonKey="terrain/{id}/layer.json"`、`artifactKey`/`artifactPrefix`、`sourceKey`、`bbox`/`wgs84Bounds`、`fileCount`、`totalBytes`、可选 `tileScheme`/`warnings`。
- **进度/取消**：`5 → 15 → 20 → 25 → 30 → 50 → 70 → 85..95（上传）→ 96`；在下载/解包/扫描与复制逐文件/上传前后及 96 回调后检查取消；`UploadCanceledError` 与取消标志统一为 `TaskCanceledError`；回执不一致不返回 ready。

### 2.2 验证数字

- 新增 `tests/test_ingest_terrain_tiles.py`：**156** 项（Quantized-Mesh gzip/未压缩、Terrain-RGB png/webp、根目录/单多层包裹、额外文件忽略、`layer.json`/bounds/format/encoding 全类校验、坐标/格式/空文件/多目录、ZIP Slip/符号链接/限额/损坏/重复、输入校验、下载/上传异常与回执篡改、各阶段取消、Worker 端到端成功/失败清理）。
- 全量回归：`pytest -q` **1996 passed, 51 skipped**；`ruff check .` 与 `ruff format --check .` 通过。

### 2.3 限制与后续

- 同受 `MAX_ZIP_FILES`（默认 1000）/`MAX_EXTRACT_BYTES`（默认 1 GiB）约束；大规模地形切片包需按实际文件数调高 `MAX_ZIP_FILES`。
- 不解析 Quantized-Mesh 二进制、不验证瓦片内容完整性/可解码性；gzip 由 `upload_directory` 按魔数透传，不做解压/重压缩。Terrain-RGB 不校验 PNG/WebP 像素。
- `bounds` 严格要求 `west < east`、`south < north`（拒绝零宽/零高/跨反经线）；`layer.json` 缺 bounds 或声明未知 `format`/`encoding` 会拒绝（实际数据源若存在其它合法写法可按新契约扩展）。
- 瓦片必须与 `layer.json` 同级；额外目录中形如 `preview/0/0/0.png` 的“瓦片形状”文件会被当作瓦片并按多目录报错，不会静默忽略。
- 仅暂存/上传 `layer.json` 与瓦片；不校验 `layer.json.tiles` 模板是否能被前端解析（仅不一致时 warning）。

## 3. 集成与文档

- `models.JobType`：新增 `INGEST_IMAGERY_TILES`、`INGEST_TERRAIN_TILES`。
- `handlers/__init__.py`：按控制面 `ALLOWED_JOB_TYPES` 顺序注册两个新算子（`build_imagery_tiles` 后为 `ingest_imagery_tiles`，`build_terrain` 后为 `ingest_terrain_tiles`），默认 Registry **18 个**。
- 测试更新：`tests/test_extrude_3dtiles.py` 注册表计数 16 → 18；`tests/test_new_ops_integration.py` 全量集合断言改为 18 项并更名 `test_default_registry_contains_all_eighteen_operators`。
- 文档：`docs/开发任务与接口契约.md` 升至 **v1.10**（新增第 6、7 节）；`README.md` 同步当前算子数（18）、新算子章节、队列/模块/安全/资源说明；`docs/TASKS.md` 清空本批待办。
- 复用既有 `security/archive.py`、`storage/s3_client.py`（`upload_directory` 的 MIME/gzip/进度/取消/结果校验）与 `db/repository.py`（`tiles/{id}`、`terrain/{id}` artifact 白名单），未新增外部依赖/配置项、未改动数据库 schema。

## 4. 验证命令

```bash
.venv\Scripts\python.exe -m pytest -q                # 1996 passed, 51 skipped
.venv\Scripts\python.exe -m ruff check .             # All checks passed!
.venv\Scripts\python.exe -m ruff format --check .    # 96 files already formatted
```

外部 PostGIS/RabbitMQ/RustFS/GDAL 集成按既有环境条件跳过（未配置对应测试 DSN/服务）；两个新算子的 245 项单测与 Worker 内存管线测试默认环境全部执行通过。

## 5. 本地镜像与运行验证

- `docker build --build-arg PIP_INDEX_URL=https://pypi.org/simple -t gis-processor:0.1.0 .` 成功（约 32s，含依赖安装）。
- 先以临时容器验证新镜像启动，再按原运行参数替换本地 `gis-processor` 容器（`deploy_default` 网络、同环境变量、`127.0.0.1:9090:9090`、`--read-only` + `/app/work`/`/tmp` tmpfs + `cap-drop ALL` + `no-new-privileges`）。
- 新容器启动日志 `jobTypes` 为 **18 个**（顺序含 `ingest_imagery_tiles`、`ingest_terrain_tiles`），`pg_poller-1` 启动；宿主机 `/healthz` 返回 `{"status":"ok"}`、`/readyz` 返回 `{"status":"ready"}`。
- 实机端到端（临时 dataset/job，验证后已清理）：TMS 源 PNG 包（dataset 148 / job 175）→ `succeeded`，`gis-cog` 写入 `tiles/148/1/0/1.png`、`tiles/148/1/1/1.png`（`Content-Type: image/png`；源 TMS `1/0/0`、`1/1/0` 已翻转），回写 `ready`、`artifact_key=tiles/148`、`srid=3857`、bbox 与 `tileScheme=tms`/`tmsNormalized=true` 等 meta；Quantized-Mesh（gzip + 未压缩 `.terrain`）包（dataset 149 / job 176）→ `succeeded`，`gis-terrain` 写入 `terrain/149/layer.json` 与两张 `.terrain` 原字节，gzip 对象 `Content-Encoding: gzip`、`Content-Type: application/vnd.quantized-mesh`，未压缩对象无 Content-Encoding，回写 `ready`、`artifact_key=terrain/149`、`srid=4326`、bbox/`center_lng=116.4`/`center_lat=39.95` 与 `terrainFormat=quantized-mesh`；清理后对应 dataset/job 0 残留、队列无 `pending/running`。
