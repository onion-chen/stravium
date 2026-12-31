-- V3 三层 Schema 职责分离（无损迁移，保留全部数据、约束、索引与序列）：
--   public   ：用户认证、API Key 权限与 Flyway 元数据（users / gis_api_keys / flyway_schema_history）
--   gis_core ：平台业务控制面表（gis_datasets / gis_layers / gis_jobs / gis_outbox）
--   gis_data ：GDAL 导入的矢量空间数据表（layer_{dataset_id}）

CREATE SCHEMA IF NOT EXISTS gis_core;
COMMENT ON SCHEMA gis_core IS 'GIS 平台业务元数据与任务编排 Schema（数据集/图层/任务/Outbox）';

ALTER TABLE IF EXISTS public.gis_datasets SET SCHEMA gis_core;
ALTER TABLE IF EXISTS public.gis_layers SET SCHEMA gis_core;
ALTER TABLE IF EXISTS public.gis_jobs SET SCHEMA gis_core;
ALTER TABLE IF EXISTS public.gis_outbox SET SCHEMA gis_core;
