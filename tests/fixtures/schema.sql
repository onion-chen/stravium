-- gis-processor 集成测试使用的最小 PostgreSQL Schema（与 gis-console-server V3 迁移契约一致）。
-- 生产环境由控制面的 Flyway 迁移建表；本文件只用于临时测试库。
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
CREATE INDEX IF NOT EXISTS idx_gis_jobs_lease ON gis_core.gis_jobs (lease_until)
  WHERE status = 'running';
CREATE UNIQUE INDEX IF NOT EXISTS idx_gis_jobs_idempotency
  ON gis_core.gis_jobs (tenant_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;
