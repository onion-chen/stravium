-- V2 数据库结构增强（向后兼容，仅增不改）：
-- 1. gis_datasets：补充派生溯源 source_dataset_id、文件体积 file_size_bytes、bbox 长度 CHECK
-- 2. gis_layers：补充样式原始 JSON 配置 style_json（供控制台编辑回显）
-- 3. gis_jobs：补充 started_at / finished_at / idempotency_key 及租约恢复与按数据集查询索引
-- 4. gis_outbox：补充退避重试时间 next_retry_at 及重试扫描索引

ALTER TABLE gis_datasets
  ADD COLUMN source_dataset_id bigint REFERENCES gis_datasets (id) ON DELETE SET NULL,
  ADD COLUMN file_size_bytes bigint CHECK (file_size_bytes IS NULL OR file_size_bytes >= 0),
  ADD CONSTRAINT chk_gis_datasets_bbox_len
    CHECK (bbox IS NULL OR array_length(bbox, 1) = 4);

COMMENT ON COLUMN gis_datasets.source_dataset_id IS '派生源数据集 ID（如 clip / buffer 产物溯源）';
COMMENT ON COLUMN gis_datasets.file_size_bytes IS '原始上传文件大小（字节）';

ALTER TABLE gis_layers
  ADD COLUMN style_json jsonb;

COMMENT ON COLUMN gis_layers.style_json IS '受控样式原始配置 JSON（供控制台编辑回显）';

ALTER TABLE gis_jobs
  ADD COLUMN started_at timestamptz,
  ADD COLUMN finished_at timestamptz,
  ADD COLUMN idempotency_key varchar(128);

COMMENT ON COLUMN gis_jobs.started_at IS 'Worker 首次开始执行时间';
COMMENT ON COLUMN gis_jobs.finished_at IS '任务到达终态（succeeded/failed/canceled）时间';
COMMENT ON COLUMN gis_jobs.idempotency_key IS '可选幂等键，防止重复提交相同异步任务';

CREATE INDEX idx_gis_jobs_lease
  ON gis_jobs (lease_until)
  WHERE status = 'running';

CREATE INDEX idx_gis_jobs_dataset_id
  ON gis_jobs (dataset_id, id DESC);

CREATE UNIQUE INDEX idx_gis_jobs_idempotency
  ON gis_jobs (tenant_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

ALTER TABLE gis_outbox
  ADD COLUMN next_retry_at timestamptz;

COMMENT ON COLUMN gis_outbox.next_retry_at IS '下一次允许重试投递的时间（指数退避）';

CREATE INDEX idx_gis_outbox_retry
  ON gis_outbox (status, next_retry_at, id ASC)
  WHERE status = 'pending';
