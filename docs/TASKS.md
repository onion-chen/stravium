# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-27｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md) **v1.13**｜控制面基线：`gis-console-server` commit `8498007`（`e3feee8` 收敛数据工坊为 6 组 17 个现行单职责工具并升级 `toolbox_imagery_tiles`）+ Flyway `V1`–`V11`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 当前无未完成任务

- 截至 2026-12-27，v1.13「数据工坊影像工具收敛与切片增强」已实现、测试并验收归档（[2026-12-27-imagery-v113-completed.md](./archive/2026-12-27-imagery-v113-completed.md)）。
- 控制面已下线 `toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`（工具目录收敛为 **6 组 17 个**现行单职责工具），并升级 `toolbox_imagery_tiles`：多输入（`gdalbuildvrt` 合并后统一切片）、`nodataColor`/`nodataTolerance` 按颜色去边（`nearblack` 生成 Alpha）、`tileSrid` 支持 `3857`（Web Mercator）与 `4326`（WGS84 geodetic），并在 `result_json` 顶层回写 `tileSrid`。
- Worker 默认 Registry 仍 **41 个算子**：`probe` 走 `light`，其余 **40 个**走 `heavy`；由 18 个既有算子 + **17 个现行单职责 `toolbox_*`** + **6 个废弃兼容 `toolbox_*`**（`toolbox_imagery_process`、`toolbox_imagery_mosaic`、`toolbox_imagery_clip`、`toolbox_imagery_nodata`、`toolbox_3dtiles_process`、`toolbox_format_reproject`，仅历史任务重试）组成。控制面新提交仅允许 17 个现行工具。
- 验收摘要：全量 `pytest -q` **2700 passed, 58 skipped**；`ruff check .`/`ruff format --check .` 通过；新镜像 `gis-processor:0.1.0-v21`（ID `49c37f68f7f7`）经 19090 预检（41 jobTypes = 17 现行 + 6 废弃兼容 + 18 既有）并 cutover；真实 E2E 主集+8 变体+失败检查 **24/24 通过 + 失败检查通过**（OSGB 无真实样例 skip；新变体 `imagery_tiles_multi_4326` 覆盖多输入+4326+去边并注册成功），dataset 模式 **2/2 通过**；两次运行均已完成清理且 `errors=[]`。
- 已知未覆盖项（详见归档文档）：OSGB 真实样本端到端转换（缺真实 `.osgb` 样例）、gdal2tiles 路径（本机与容器均回退 `gdalwarp` 引擎，gdal2tiles 仅由单元测试/过滤逻辑覆盖）、真实控制面 HTTP（管理员 JWT）提交与 RabbitMQ Outbox→Worker 路径、本次未实跑 rollback（默认回滚镜像 `gis-processor:0.1.0-v20` 已保留）。
- 历史归档：v1.12 数据工坊 → [2026-12-27-workshop20-completed.md](./archive/2026-12-27-workshop20-completed.md)；v1.9 数据处理工具箱 → [2026-12-27-completed.md](./archive/2026-12-27-completed.md)；v1.9 地质建模 → [2026-12-23-completed.md](./archive/2026-12-23-completed.md)；v1.8 预切片入库 → [2026-12-26-completed.md](./archive/2026-12-26-completed.md)；v1.4–v1.7 见 [archive/](./archive/) 下对应日期文件。
