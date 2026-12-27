# gis-processor 活跃任务（TASKS.md）

> 更新日期：2026-12-27｜契约真源：[开发任务与接口契约.md](./开发任务与接口契约.md) **v1.11**｜控制面基线：`gis-console-server`（Flyway `V1`–`V11`）
> **规则**：仅保留当前未完成 `- [ ]` 任务（目标 ≤ 120 行）。任务完成后直接从本文件删除，不再堆积已完成记录。

## 当前无未完成任务

- 截至 2026-12-27，v1.9「数据处理工具箱（11 类算子 + 工作目录落盘）」已实现、测试并验收归档（[2026-12-27-completed.md](./archive/2026-12-27-completed.md)）。
- 当前默认 Registry **29 个算子**：`probe` 走 `light`，其余 **28 个**走 `heavy`；`models.JobType` 与控制面 `ALLOWED_JOB_TYPES` 一一对应。
- 已知未覆盖项（详见归档文档）：OSGB 真实样本端到端转换（工具链已就绪、缺少真实 `.osgb` 样例）、K8s dataDir 共享卷编排、RabbitMQ Outbox 提交工具箱任务路径、Worker 回滚脚本实跑。
- 历史归档：v1.9 地质建模 → [2026-12-23-completed.md](./archive/2026-12-23-completed.md)；v1.8 预切片入库 → [2026-12-26-completed.md](./archive/2026-12-26-completed.md)；v1.4–v1.7 见 [archive/](./archive/) 下对应日期文件。
