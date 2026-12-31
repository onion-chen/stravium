# stravium 活跃任务（TASKS.md）

> 更新日期：2026-12-31｜契约真源：[01-架构与契约设计说明书.md](./01-架构与契约设计说明书.md)、[GLOSSARY.md](./GLOSSARY.md)  
> **规则**：全平台唯一活跃待办清单，仅保留未完成 `- [ ]` 项（目标 ≤ 120 行）。完成后直接删除，不再堆积历史流水账。

## P1：测试护栏与跨服务口径对齐

- [ ] **扩展 `apps/console-web` 单测覆盖**：在已有 `vitest` 基础上，补充 `src/utils/datasetMeta.ts` 与 `src/utils/mapTools/` 的纯逻辑单测。
- [ ] **核对数据工坊算子数量口径**：对照 `ToolboxCatalog.java`（17 个目录项）与 `services/processor` 注册表（含兼容层 20 项），在 `docs/contracts/processor.md` 统一说明对外目录 vs 内部兼容层边界。
- [ ] **补充本机最小契约冒烟检查**：基于 `scripts/dev-status.ps1` 扩展可选参数，校验 4 服务健康检查与核心只读接口连通性。

## P2：渐进式模块拆分（结合后续需求执行，不做一次性大重写）

- [ ] **控制面热点拆分**：按渲染器拆解 `MapnikStyleBuilder.java`（1,453 行），按职责拆解 `GisLayerServiceImpl.java`（1,299 行）。
- [ ] **计算面目录分包与大文件瘦身**：将 `services/processor/src/gis_processor/handlers/`（60+ 平铺文件）按 `ingest/`、`toolbox/`、`geology/`、`gravity/`、`model3d/` 渐进整理；拆分 `gravity_field_core.py`（3,835 行）与 `model_convert_core.py`（2,109 行）。
- [ ] **前端超大单文件渐进拆解**：延续 `mapTools/` 抽离思路，逐步拆分 `CesiumWorkbench.vue`（6,490 行）、`GeologyThreeWorkbench.vue`（5,134 行）与 `ToolboxJobCreateDrawer.vue`（2,032 行）。
