# ADR-003：数据库三层 Schema 与只读出图权限隔离

- **状态**：已采纳（2026-12-31）

## 背景
认证凭据、平台业务元数据、以及用户上传导入的动态矢量表如果混在同一个 `public` Schema，权限最小化难以落地，出图服务也容易误访问敏感表。

## 决策
PostgreSQL 18 + PostGIS 3.7 按三层 Schema 隔离：
- `public`：认证与迁移（`users`、`gis_api_keys`、`flyway_schema_history`）。
- `gis_core`：元数据与编排（`gis_datasets`、`gis_layers`、`gis_jobs`、`gis_outbox`）。
- `gis_data`：GDAL 动态导入矢量表 `layer_{dataset_id}`。

`map-server` 仅使用只读账号访问 `gis_core.gis_layers`、`gis_core.gis_datasets` 与 `gis_data.*` 的 `SELECT` 权限；Mapnik XML 中的数据库凭据一律使用 `${PG_READ_*}` 占位符并在内存中注入。

## 后果
- 最小权限边界清晰，XML 落盘与对象存储均不泄露真实数据库口令；
- 新增表时必须显式归入正确 Schema。
