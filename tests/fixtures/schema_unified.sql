-- 当前 gis-console-server 统一资产目录（category / artifact_key）+ gis_core Schema 的最小测试 Schema。
-- 仅用于 gis-processor 兼容性集成测试；生产环境由控制面的 Flyway 迁移建表。
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS gis_data;
CREATE SCHEMA IF NOT EXISTS gis_core;

CREATE TABLE IF NOT EXISTS gis_core.gis_datasets (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  name varchar(160) NOT NULL,
  category varchar(20) NOT NULL CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d', 'gravity_field', 'geology')),
  raw_key varchar(500) NOT NULL,
  artifact_key varchar(500),
  table_name varchar(120),
  srid int,
  bbox double precision[4],
  center_lng double precision,
  center_lat double precision,
  center_alt double precision,
  meta_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  status varchar(16) NOT NULL CHECK (status IN ('processing', 'ready', 'failed')),
  source_dataset_id bigint,
  file_size_bytes bigint CHECK (file_size_bytes IS NULL OR file_size_bytes >= 0),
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
  task_name varchar(160),
  output_dir varchar(500),
  result_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- 兼容已存在的旧测试库：补齐控制面 V11 的工具箱任务字段。
ALTER TABLE gis_core.gis_jobs ADD COLUMN IF NOT EXISTS task_name varchar(160);
ALTER TABLE gis_core.gis_jobs ADD COLUMN IF NOT EXISTS output_dir varchar(500);
ALTER TABLE gis_core.gis_jobs
  ADD COLUMN IF NOT EXISTS result_json jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_gis_jobs_status_queue ON gis_core.gis_jobs (status, queue, id ASC);
CREATE INDEX IF NOT EXISTS idx_gis_jobs_lease ON gis_core.gis_jobs (lease_until)
  WHERE status = 'running';
CREATE UNIQUE INDEX IF NOT EXISTS idx_gis_jobs_idempotency
  ON gis_core.gis_jobs (tenant_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

-- 已存在的旧测试库不会因 CREATE TABLE IF NOT EXISTS 更新 category CHECK；显式刷新以
-- 对齐控制面 V7（five assets）与 V8 geology 资产类别。
ALTER TABLE gis_core.gis_datasets DROP CONSTRAINT IF EXISTS gis_datasets_category_check;
ALTER TABLE gis_core.gis_datasets
  ADD CONSTRAINT gis_datasets_category_check
  CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d', 'gravity_field', 'geology'));
