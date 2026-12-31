-- GIS 地理信息管理平台初始表结构（支持矢量、栅格影像、栅格地形、三维模型）

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS gis_data;
COMMENT ON SCHEMA gis_data IS '独立空间数据 Schema，仅存放由 GDAL 处理服务导入的矢量空间表';

CREATE TABLE users (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username varchar(64) NOT NULL UNIQUE,
  password_hash varchar(100) NOT NULL,
  role varchar(32) NOT NULL DEFAULT 'ADMIN',
  created_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE users IS '平台管理员与用户表';
COMMENT ON COLUMN users.id IS '主键 ID';
COMMENT ON COLUMN users.username IS '登录用户名';
COMMENT ON COLUMN users.password_hash IS 'BCrypt 口令哈希';
COMMENT ON COLUMN users.role IS '角色标识（如 ADMIN）';
COMMENT ON COLUMN users.created_at IS '创建时间';

CREATE TABLE gis_datasets (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  name varchar(160) NOT NULL,
  category varchar(20) NOT NULL CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d')),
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
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE gis_datasets IS 'GIS 统一资产数据集表（矢量/影像/地形/三维模型）';
COMMENT ON COLUMN gis_datasets.id IS '主键 ID';
COMMENT ON COLUMN gis_datasets.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_datasets.name IS '数据集名称';
COMMENT ON COLUMN gis_datasets.category IS '资产类别：vector(矢量) / imagery(影像) / terrain(地形) / model_3d(三维模型)';
COMMENT ON COLUMN gis_datasets.raw_key IS 'RustFS gis-raw 桶中的原始对象 Key';
COMMENT ON COLUMN gis_datasets.artifact_key IS '成品对象 Key（影像 COG / 地形瓦片前缀 / 3D Tiles tileset.json）';
COMMENT ON COLUMN gis_datasets.table_name IS 'PostGIS 矢量空间表名，如 gis_data.layer_12';
COMMENT ON COLUMN gis_datasets.srid IS '空间参考 SRID';
COMMENT ON COLUMN gis_datasets.bbox IS 'WGS84 外包框 [minLng, minLat, maxLng, maxLat]';
COMMENT ON COLUMN gis_datasets.center_lng IS '默认定位中心经度（主要用于三维模型/地形）';
COMMENT ON COLUMN gis_datasets.center_lat IS '默认定位中心纬度';
COMMENT ON COLUMN gis_datasets.center_alt IS '默认定位中心高程（米）';
COMMENT ON COLUMN gis_datasets.meta_json IS '扩展元数据（字段结构、波段统计、高程范围、LOD 等）';
COMMENT ON COLUMN gis_datasets.status IS '处理状态：processing / ready / failed';
COMMENT ON COLUMN gis_datasets.created_at IS '创建时间';
COMMENT ON COLUMN gis_datasets.updated_at IS '更新时间';

CREATE TABLE gis_layers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0,
  dataset_id bigint NOT NULL REFERENCES gis_datasets (id) ON DELETE CASCADE,
  slug varchar(120) NOT NULL UNIQUE,
  name varchar(160) NOT NULL,
  service_type varchar(20) NOT NULL CHECK (service_type IN ('wms_wmts', 'wfs', 'terrain', '3dtiles')),
  style_key varchar(500),
  style_version int NOT NULL DEFAULT 1,
  visibility varchar(16) NOT NULL CHECK (visibility IN ('public', 'private')),
  min_zoom int NOT NULL DEFAULT 0 CHECK (min_zoom >= 0 AND min_zoom <= 22),
  max_zoom int NOT NULL DEFAULT 18 CHECK (max_zoom >= min_zoom AND max_zoom <= 22),
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE gis_layers IS 'GIS 发布图层与服务目录表';
COMMENT ON COLUMN gis_layers.id IS '主键 ID';
COMMENT ON COLUMN gis_layers.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_layers.dataset_id IS '关联数据集 ID';
COMMENT ON COLUMN gis_layers.slug IS '图层唯一 URL 标识';
COMMENT ON COLUMN gis_layers.name IS '图层显示名称';
COMMENT ON COLUMN gis_layers.service_type IS '对外服务类型：wms_wmts / wfs / terrain / 3dtiles';
COMMENT ON COLUMN gis_layers.style_key IS 'RustFS gis-styles 桶中的 Mapnik XML 对象 Key';
COMMENT ON COLUMN gis_layers.style_version IS '样式或数据版本号，变更原子 +1 驱动缓存失效';
COMMENT ON COLUMN gis_layers.visibility IS '可见性：public / private';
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
COMMENT ON TABLE gis_jobs IS 'GIS 异步处理任务表（对接 GDAL / 地形 / 三维切片 Worker）';
COMMENT ON COLUMN gis_jobs.id IS '主键 ID';
COMMENT ON COLUMN gis_jobs.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_jobs.dataset_id IS '关联数据集 ID';
COMMENT ON COLUMN gis_jobs.job_type IS '任务类型：probe / ingest_vector / build_cog / build_terrain / package_3dtiles / clip / buffer';
COMMENT ON COLUMN gis_jobs.queue IS '队列规格：light / heavy';
COMMENT ON COLUMN gis_jobs.params_json IS '任务参数 JSON';
COMMENT ON COLUMN gis_jobs.status IS '任务状态：pending / running / succeeded / failed / canceled';
COMMENT ON COLUMN gis_jobs.progress IS '进度百分比 0-100';
COMMENT ON COLUMN gis_jobs.worker_id IS '当前执行 Worker 标识';
COMMENT ON COLUMN gis_jobs.lease_until IS '租约到期时间';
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
COMMENT ON COLUMN gis_outbox.queue_name IS '目标消息队列名称';
COMMENT ON COLUMN gis_outbox.payload_json IS '消息体 JSON';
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
COMMENT ON TABLE gis_api_keys IS '供 QGIS / ArcGIS / Cesium / 第三方对接 OGC 与 3D 服务的 API Key 表';
COMMENT ON COLUMN gis_api_keys.id IS '主键 ID';
COMMENT ON COLUMN gis_api_keys.tenant_id IS '租户 ID';
COMMENT ON COLUMN gis_api_keys.name IS '密钥备注名';
COMMENT ON COLUMN gis_api_keys.key_prefix IS '可展示前缀';
COMMENT ON COLUMN gis_api_keys.key_hash IS '明文 API Key 的 SHA-256 哈希';
COMMENT ON COLUMN gis_api_keys.scopes IS '授权范围（逗号分隔）';
COMMENT ON COLUMN gis_api_keys.expires_at IS '过期时间，空表示永久有效';
COMMENT ON COLUMN gis_api_keys.revoked IS '是否已吊销';
COMMENT ON COLUMN gis_api_keys.created_at IS '创建时间';

CREATE INDEX idx_gis_datasets_cat_status ON gis_datasets (category, status, updated_at DESC);
CREATE INDEX idx_gis_datasets_name_trgm ON gis_datasets USING gin (name gin_trgm_ops);
CREATE INDEX idx_gis_layers_public ON gis_layers (enabled, visibility, service_type, id DESC);
CREATE INDEX idx_gis_jobs_status_queue ON gis_jobs (status, queue, id ASC);
CREATE INDEX idx_gis_outbox_status ON gis_outbox (status, id ASC);
CREATE INDEX idx_gis_api_keys_hash ON gis_api_keys (key_hash) WHERE revoked = false;
