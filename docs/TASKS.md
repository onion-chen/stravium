# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-26｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md)｜v1.8 预切片 ZIP 入库算子已归档至 [archive/2026-12-26-completed.md](./archive/2026-12-26-completed.md)
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 当前无未完成任务

- 截至 2026-12-26，v1.8 的 `ingest_imagery_tiles` / `ingest_terrain_tiles` 已实现、测试并验收归档（[2026-12-26-completed.md](./archive/2026-12-26-completed.md)）。
- 当前默认 Registry **18 个算子**：`probe` 走 `light`，其余 **17 个**走 `heavy`；`models.JobType` 与控制面 `ALLOWED_JOB_TYPES` 一一对应。
- 历史归档：v1.9 `build_geology_model` → [2026-12-23-completed.md](./archive/2026-12-23-completed.md)；v1.4–v1.7 见 [archive/](./archive/) 下对应日期文件。
