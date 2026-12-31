# stravium 活跃任务（TASKS.md）

> 更新日期：2026-12-31｜导航：[文档中心](./README.md)｜契约真源：[architecture/overview.md](./architecture/overview.md)、[GLOSSARY.md](./GLOSSARY.md)  
> **规则**：全平台唯一活跃待办清单，仅保留未完成 `- [ ]` 项（目标 ≤ 120 行）。完成后直接删除，不再堆积历史流水账。

## P1：六大资产工作台体验打磨与中英双文（i18n）

- [ ] **前端中英双文（i18n）与大白话文案收口**：引入 `vue-i18n` 与 Naive UI 中英语言包（`zhCN` / `enUS`）及顶部切换开关，同步清理各工作台暴露给用户的内部术语。
- [ ] **工作台 P1 交互顺手度打磨**：统一全工作台快捷键（`Esc` / `R` / `[` / `/` / `Space`）、为重型悬浮面板（Cesium 重力/地质、Three.js 统计、地质右侧面板）增加可折叠开关、补齐 3D 常用视角预设与工具激活自动收起。

## P2：渐进式模块拆分（结合后续需求执行，不做一次性大重写）

- [ ] **控制面热点拆分**：按渲染器拆解 `MapnikStyleBuilder.java`（1,453 行），按职责拆解 `GisLayerServiceImpl.java`（1,299 行）。
- [ ] **计算面目录分包与大文件瘦身**：将 `services/processor/src/gis_processor/handlers/`（60+ 平铺文件）按 `ingest/`、`toolbox/`、`geology/`、`gravity/`、`model3d/` 渐进整理；拆分 `gravity_field_core.py`（3,835 行）与 `model_convert_core.py`（2,109 行）。
- [ ] **前端超大单文件渐进拆解**：延续 `mapTools/` 抽离思路，逐步拆分 `CesiumWorkbench.vue`（6,490 行）、`GeologyThreeWorkbench.vue`（5,134 行）与 `ToolboxJobCreateDrawer.vue`（2,032 行）。
