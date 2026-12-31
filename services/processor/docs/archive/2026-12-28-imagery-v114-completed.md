# 2026-12-28 v1.14 `toolbox_imagery_tiles` 原始坐标系补齐（已完成）

> 契约真源：[开发任务与接口契约.md](../开发任务与接口契约.md) v1.14｜控制面基线：`gis-console-server` commit `c49f391`（影像切片新增 `POST /files/inspect-crs` 与可选 `sourceSrid` 参数）

## 交付内容

- **参数解析**（`src/gis_processor/handlers/toolbox_imagery.py`）：`ImageryTileParams` 与 `parse_imagery_tile_params` 新增可选 `source_srid: int | None = None`，读取 `sourceSrid` / `source_srid`，接受 int、整数 float 或 `"EPSG:xxxx"` 字符串，范围 `2000..100000`，非法值抛中文 `HandlerError`；同步透传到 `ImageryParams.source_srid`。
- **缺 CRS 补齐 / 显式覆盖**（`src/gis_processor/handlers/toolbox_imagery_process.py`）：`_run_tile` 先对每个输入影像 `gdalinfo` 探测（`require_crs=False`、`require_bbox=False`、`require_geotransform=False`）：
  - 自带 CRS 且与 `sourceSrid` 一致或未传 `sourceSrid`：保持原行为；
  - 缺 CRS 且传入 `sourceSrid`：在任务 `scratch/imagery_tiles/` 下执行 `gdal_translate -of VRT -a_srs EPSG:<sourceSrid> <src> <vrt>` 生成临时 VRT（不修改源文件、不传 `/vsi*`）；
  - 自带 CRS 与 `sourceSrid` 不一致：同样生成带 `-a_srs EPSG:<sourceSrid>` 的临时 VRT 显式覆盖，并写 warning；
  - 缺 CRS 且未传 `sourceSrid`：抛出明确中文 `HandlerError`（提示通过 `sourceSrid` 手动指定原始坐标系）；
  - 缺 `geoTransform`（完全无地理定位）：即使传入 `sourceSrid` 也明确报错（提示先完成地理配准）。
- **多输入统一补齐**：逐幅检查并仅对缺 CRS / 需覆盖的文件生成临时 VRT，再交给 `gdalbuildvrt` 合并与 3857 / 4326 切片。
- **摘要与元数据**：`summary` 新增 `sourceCrsDetected: bool` 与 `sourceSridOverridden: bool`，并将实际使用的原始 SRID 写入 `sourceSrid`；mbtiles metadata 同步写入 `sourceSrid` / `sourceCrsDetected` / `sourceSridOverridden`，与 `summary` 保持一致。
- **探测辅助**（`src/gis_processor/handlers/toolbox_raster_common.py`）：`probe_raster` 新增可选 `require_geotransform=True`（默认保持原有严格行为）。

## 验收

- 新增测试（`tests/test_toolbox_imagery_split.py`）：`sourceSrid` 参数解析与非法值、无 CRS + `sourceSrid=4547` 转 3857 / 4326、无 CRS 未传 `sourceSrid` 报错、缺 `geoTransform` 即使传 `sourceSrid` 也报错、多输入部分缺 CRS + `sourceSrid`、自带 CRS 显式覆盖、带 CRS 自动识别回归、mbtiles metadata 一致性；并校验源文件字节未被修改。
- 全量 `pytest -q`：**2714 passed, 58 skipped**（v1.13 基线 2700/58，+14）。
- `ruff check .` / `ruff format --check .`：通过（147 files already formatted）。

## 已知未覆盖项

- 本次未重建或切换本地 Worker 容器镜像，也未实机跑控制面 E2E（仅单元与回归测试）。
- `gdal2tiles` 路径仍仅由单元测试 / 过滤逻辑覆盖，实际运行回退 `gdalwarp`。
