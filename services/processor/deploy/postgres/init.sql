-- gis-processor 单机 Compose 首次初始化脚本（仅在没有既有 gis-console-server 数据库时使用）。
-- 按 V3 三层 Schema：gis_core 存放任务与数据集元数据（本脚本沿用任务书旧 data_type / cog_key 布局）；
--       若对接已有 gis-console-server 的 gis_console 库（category / artifact_key 布局），
--       请勿重复执行本文件，Worker 会自动探测并兼容两种布局。
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS gis_data;
CREATE SCHEMA IF NOT EXISTS gis_core;

CREATE TABLE IF NOT EXISTS gis_core.gis_datasets (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  name varchar(160) NOT NULL,
  data_type varchar(16) NOT NULL CHECK (data_type IN ('vector', 'raster')),
  raw_key varchar(500) NOT NULL,
  cog_key varchar(500),
  table_name varchar(120),
  srid int,
  bbox double precision[4],
  meta_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  status varchar(16) NOT NULL CHECK (status IN ('processing', 'ready', 'failed')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gis_core.gis_jobs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  dataset_id bigint REFERENCES gis_core.gis_datasets (id) ON DELETE SET NULL,
  job_type varchar(40) NOT NULL,
  queue varchar(16) NOT NULL CHECK (queue IN ('light', 'heavy')),
  params_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  status varchar(16) NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'canceled')),
  progress int NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100),
  worker_id varchar(120),
  lease_until timestamptz,
  retry_count int NOT NULL DEFAULT 0,
  error_message text,
  trace_id varchar(64),
  started_at timestamptz,
  finished_at timestamptz,
  idempotency_key varchar(128),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gis_jobs_status_queue ON gis_core.gis_jobs (status, queue, id ASC);
