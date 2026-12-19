-- GIS 微服务控制面目录与异步任务契约（对应 docs/09-GIS微服务与集群架构设计说明书.md §4.2）

CREATE SCHEMA IF NOT EXISTS gis_data;
COMMENT ON SCHEMA gis_data IS 'GIS 空间数据独立 Schema，仅存放由 gis-processor 导入的矢量表';

CREATE TABLE gis_datasets (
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

COMMENT ON TABLE gis_datasets IS 'GIS 数据集元数据表';
COMMENT ON COLUMN gis_datasets.id IS '主键 ID';
COMMENT ON COLUMN gis_datasets.tenant_id IS '租户 ID（单租户期固定为 0）';
COMMENT ON COLUMN gis_datasets.name IS '数据集名称';
COMMENT ON COLUMN gis_datasets.data_type IS '数据类型：vector 或 raster';
COMMENT ON COLUMN gis_datasets.raw_key IS 'RustFS gis-raw 桶中的相对对象 Key';
COMMENT ON COLUMN gis_datasets.cog_key IS 'RustFS gis-cog 桶中的成品 COG 对象 Key（栅格）';
COMMENT ON COLUMN gis_datasets.table_name IS 'PostGIS 空间表名，如 gis_data.layer_12（矢量）';
COMMENT ON COLUMN gis_datasets.srid IS '空间参考 SRID（矢量统一 4326）';
COMMENT ON COLUMN gis_datasets.bbox IS 'WGS84 外包框 [minLng, minLat, maxLng, maxLat]';
COMMENT ON COLUMN gis_datasets.meta_json IS '字段结构、波段统计、要素数等 JSON 元数据';
COMMENT ON COLUMN gis_datasets.status IS '处理状态：processing / ready / failed';
COMMENT ON COLUMN gis_datasets.created_at IS '创建时间';
COMMENT ON COLUMN gis_datasets.updated_at IS '更新时间';

CREATE TABLE gis_layers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  dataset_id bigint NOT NULL REFERENCES gis_datasets (id) ON DELETE CASCADE,
  slug varchar(120) NOT NULL UNIQUE,
  name varchar(160) NOT NULL,
  style_key varchar(500),
  style_version int NOT NULL DEFAULT 1,
  visibility varchar(16) NOT NULL CHECK (visibility IN ('public', 'private')),
  min_zoom int NOT NULL DEFAULT 0 CHECK (min_zoom >= 0 AND min_zoom <= 22),
  max_zoom int NOT NULL DEFAULT 18 CHECK (max_zoom >= min_zoom AND max_zoom <= 22),
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE gis_layers IS 'GIS 发布图层表';
COMMENT ON COLUMN gis_layers.id IS '主键 ID';
COMMENT ON COLUMN gis_layers.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_layers.dataset_id IS '关联数据集 ID';
COMMENT ON COLUMN gis_layers.slug IS '图层 URL 唯一标识';
COMMENT ON COLUMN gis_layers.name IS '图层显示名称';
COMMENT ON COLUMN gis_layers.style_key IS 'RustFS gis-styles 桶中的 Mapnik XML 对象 Key';
COMMENT ON COLUMN gis_layers.style_version IS '样式或数据版本号，每次变更原子 +1 驱动缓存失效';
COMMENT ON COLUMN gis_layers.visibility IS '可见性：public 或 private';
COMMENT ON COLUMN gis_layers.min_zoom IS '最小合法缩放层级';
COMMENT ON COLUMN gis_layers.max_zoom IS '最大合法缩放层级';
COMMENT ON COLUMN gis_layers.enabled IS '是否对外发布';
COMMENT ON COLUMN gis_layers.created_at IS '创建时间';
COMMENT ON COLUMN gis_layers.updated_at IS '更新时间';

CREATE TABLE gis_jobs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  dataset_id bigint REFERENCES gis_datasets (id) ON DELETE SET NULL,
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
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE gis_jobs IS 'GIS 异步处理任务表';
COMMENT ON COLUMN gis_jobs.id IS '主键 ID';
COMMENT ON COLUMN gis_jobs.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_jobs.dataset_id IS '关联数据集 ID';
COMMENT ON COLUMN gis_jobs.job_type IS '任务类型：probe / ingest_vector / build_cog / clip / buffer';
COMMENT ON COLUMN gis_jobs.queue IS '目标队列：light 或 heavy';
COMMENT ON COLUMN gis_jobs.params_json IS '任务参数 JSON';
COMMENT ON COLUMN gis_jobs.status IS '任务状态：pending / running / succeeded / failed / canceled';
COMMENT ON COLUMN gis_jobs.progress IS '进度百分比 0-100';
COMMENT ON COLUMN gis_jobs.worker_id IS '当前执行 Worker 标识';
COMMENT ON COLUMN gis_jobs.lease_until IS '租约到期时间（防 Worker 宕机僵死）';
COMMENT ON COLUMN gis_jobs.retry_count IS '已重试次数';
COMMENT ON COLUMN gis_jobs.error_message IS '失败摘要';
COMMENT ON COLUMN gis_jobs.trace_id IS '全链路追踪标识';
COMMENT ON COLUMN gis_jobs.created_at IS '创建时间';
COMMENT ON COLUMN gis_jobs.updated_at IS '更新时间';

CREATE TABLE gis_outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  queue_name varchar(64) NOT NULL,
  payload_json jsonb NOT NULL,
  trace_id varchar(64),
  status varchar(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
  retry_count int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  sent_at timestamptz
);

COMMENT ON TABLE gis_outbox IS 'Transactional Outbox 异步任务消息投递表';
COMMENT ON COLUMN gis_outbox.id IS '主键 ID';
COMMENT ON COLUMN gis_outbox.queue_name IS '目标 RabbitMQ 队列名';
COMMENT ON COLUMN gis_outbox.payload_json IS '投递消息体 JSON';
COMMENT ON COLUMN gis_outbox.trace_id IS '全链路追踪标识';
COMMENT ON COLUMN gis_outbox.status IS '投递状态：pending / sent / failed';
COMMENT ON COLUMN gis_outbox.retry_count IS '投递重试次数';
COMMENT ON COLUMN gis_outbox.created_at IS '创建时间';
COMMENT ON COLUMN gis_outbox.sent_at IS '成功投递时间';

CREATE TABLE gis_api_keys (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  name varchar(120) NOT NULL,
  key_prefix varchar(24) NOT NULL,
  key_hash varchar(64) NOT NULL UNIQUE,
  scopes varchar(255) NOT NULL DEFAULT 'ogc:read',
  expires_at timestamptz,
  revoked boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE gis_api_keys IS '供 QGIS/ArcGIS/第三方系统对接 OGC 服务的 API Key 表';
COMMENT ON COLUMN gis_api_keys.id IS '主键 ID';
COMMENT ON COLUMN gis_api_keys.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_api_keys.name IS '密钥备注名称';
COMMENT ON COLUMN gis_api_keys.key_prefix IS '可展示前缀（如 ocl_abcd1234）';
COMMENT ON COLUMN gis_api_keys.key_hash IS '明文 API Key 的 SHA-256 十六进制哈希';
COMMENT ON COLUMN gis_api_keys.scopes IS '授权范围（逗号分隔）';
COMMENT ON COLUMN gis_api_keys.expires_at IS '过期时间，空表示永久有效';
COMMENT ON COLUMN gis_api_keys.revoked IS '是否已吊销';
COMMENT ON COLUMN gis_api_keys.created_at IS '创建时间';

CREATE INDEX idx_gis_datasets_status ON gis_datasets (status, updated_at DESC);
CREATE INDEX idx_gis_layers_public ON gis_layers (enabled, visibility, id DESC);
CREATE INDEX idx_gis_jobs_status_queue ON gis_jobs (status, queue, id ASC);
CREATE INDEX idx_gis_outbox_status ON gis_outbox (status, id ASC);
CREATE INDEX idx_gis_api_keys_hash ON gis_api_keys (key_hash) WHERE revoked = false;
