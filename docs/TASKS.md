# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-28｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md) **v1.14**｜控制面基线：`gis-console-server` commit `c49f391`（影像切片新增 `POST /files/inspect-crs` 与可选 `sourceSrid` 参数）+ Flyway `V1`–`V11`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 当前无未完成任务

- 截至 2026-12-28，v1.14「`toolbox_imagery_tiles` 原始坐标系补齐」已实现、测试并归档（[2026-12-28-imagery-v114-completed.md](./archive/2026-12-28-imagery-v114-completed.md)）。
- `toolbox_imagery_tiles` 新增可选 `sourceSrid`（2000..100000，int 或 `EPSG:xxxx`）：输入缺 CRS 时用 `gdal_translate -of VRT -a_srs EPSG:<sourceSrid>` 在 `scratch/imagery_tiles/` 生成临时 VRT（不修改源文件、不传 `/vsi*`）再参与 `gdalbuildvrt` 合并与 3857 / 4326 切片；缺 CRS 未传 `sourceSrid` 或缺 `geoTransform` 时明确中文报错。
- `summary` 与 mbtiles metadata 新增 `sourceCrsDetected` / `sourceSridOverridden`，并将实际使用的原始 SRID 写入 `sourceSrid`（两者保持一致）。
- 验收摘要：全量 `pytest -q` **2714 passed, 58 skipped**（v1.13 基线 2700/58，+14）；`ruff check .` / `ruff format --check .` 通过；新增测试覆盖无 CRS + `sourceSrid=4547`（3857 / 4326）、无 CRS 未传 `sourceSrid` 报错、缺 geoTransform 报错、多输入部分缺 CRS、显式覆盖自带 CRS、带 CRS 自动识别回归、mbtiles metadata 一致性。
- 已知未覆盖项：本次未重建 / 切换本地 Worker 容器镜像与实机 E2E（仅单元与回归测试）；gdal2tiles 路径仍仅由单元测试 / 过滤逻辑覆盖。
- 历史归档：v1.13 数据工坊影像收敛 → [2026-12-27-imagery-v113-completed.md](./archive/2026-12-27-imagery-v113-completed.md)；v1.12 数据工坊 → [2026-12-27-workshop20-completed.md](./archive/2026-12-27-workshop20-completed.md)；v1.9 数据处理工具箱 → [2026-12-27-completed.md](./archive/2026-12-27-completed.md)；v1.9 地质建模 → [2026-12-23-completed.md](./archive/2026-12-23-completed.md)；v1.8 预切片入库 → [2026-12-26-completed.md](./archive/2026-12-26-completed.md)；v1.4–v1.7 → [archive/](./archive/) 下对应日期文件。
