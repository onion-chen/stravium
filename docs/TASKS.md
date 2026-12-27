# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-27｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md) **v1.12**｜控制面基线：`gis-console-server` commit `3a0a1c4`（数据工坊 5 组 20 个单职责工具）+ Flyway `V1`–`V11`
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 当前无未完成任务

- 截至 2026-12-27，v1.12「数据工坊 20 个单职责工具」已实现、测试并验收归档（[2026-12-27-workshop20-completed.md](./archive/2026-12-27-workshop20-completed.md)）。控制面 `3a0a1c4` 将旧 11 个复合工具箱工具重构为 5 组 20 个单职责工具；Worker 新增 12 个 Handler，保留 8 个同名工具并适配，另保留 3 个废弃复合算子仅用于历史任务重试。
- 当前默认 Registry **41 个算子**：`probe` 走 `light`，其余 **40 个**走 `heavy`；由 18 个既有算子 + 20 个现行单职责 `toolbox_*` + 3 个废弃兼容（`toolbox_imagery_process`/`toolbox_3dtiles_process`/`toolbox_format_reproject`）组成。控制面新提交仅允许 20 个现行工具。
- 验收摘要：全量 `pytest` **2670 passed, 58 skipped**；`ruff check .`/`ruff format --check .` 通过；真实镜像 `gis-processor:0.1.0-v20` 经 19090 预检并 cutover，E2E 主集+8 变体+失败检查 **27/27 通过 + 失败检查通过**（OSGB 无真实样例 skip），dataset 模式 **2/2 通过**；Worker rollback 实跑成功（v19、29 jobTypes）后再切回 v20。
- 已知未覆盖项（详见归档文档）：OSGB 真实样本端到端转换（工具链已就绪、缺少真实 `.osgb` 样例）、K8s dataDir 共享卷编排、真实控制面 HTTP（管理员 JWT）提交与 RabbitMQ Outbox→Worker 路径；首轮 E2E 的 `model_convert` srid 不一致已修复并复跑通过。
- 历史归档：v1.9 数据处理工具箱 → [2026-12-27-completed.md](./archive/2026-12-27-completed.md)；v1.9 地质建模 → [2026-12-23-completed.md](./archive/2026-12-23-completed.md)；v1.8 预切片入库 → [2026-12-26-completed.md](./archive/2026-12-26-completed.md)；v1.4–v1.7 见 [archive/](./archive/) 下对应日期文件。
