# ADR-005：拆分数据集目录与服务目录（V12）

- **状态**：已采纳（2026-12-31）

## 背景
原单一 `gis_folders` 表同时承载“原始资产组织”和“对外服务/API Key 授权树”，两种分类维度演进后互相干扰，删除与查询边界不清晰。

## 决策
通过 Flyway `V12__split_dataset_and_service_folders.sql` 拆分为 `gis_dataset_folders` 与 `gis_service_folders`，接口层以 `scope`（`dataset` / `service`）区分作用域。

## 后果
- 资产管理与服务授权彻底解耦，API Key 目录树更干净；
- 前端 `apps/console-web` 需在更新/删除目录时透传可选 `scope` 参数（见 `docs/TASKS.md` P0）。
