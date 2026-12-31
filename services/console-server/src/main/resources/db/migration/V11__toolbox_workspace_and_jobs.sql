-- V11：数据处理工具箱工作目录配置与任务扩展字段
--   1. 新增 gis_core.gis_toolbox_settings 表，保存租户级数据工作目录配置
--   2. 为 gis_core.gis_jobs 增量添加 task_name / output_dir / result_json 字段与查询索引

CREATE TABLE gis_core.gis_toolbox_settings (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL DEFAULT 0 UNIQUE,
  data_dir varchar(500) NOT NULL,
  auto_create_subdirs boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE gis_core.gis_toolbox_settings IS '数据处理工具箱数据工作目录配置表';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.id IS '主键 ID';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.data_dir IS '用户指定的数据工作根目录（绝对路径）';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.auto_create_subdirs IS '是否自动创建标准子目录结构（inputs/outputs/.tmp）';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.created_at IS '创建时间';
COMMENT ON COLUMN gis_core.gis_toolbox_settings.updated_at IS '更新时间';

ALTER TABLE gis_core.gis_jobs
  ADD COLUMN task_name varchar(160),
  ADD COLUMN output_dir varchar(500),
  ADD COLUMN result_json jsonb NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN gis_core.gis_jobs.task_name IS '任务显示名称（主要供工具箱任务展示与检索）';
COMMENT ON COLUMN gis_core.gis_jobs.output_dir IS '工具箱产物相对输出目录（相对于数据工作目录，如 outputs/tiles3d/20261227_183000_xxx_42）';
COMMENT ON COLUMN gis_core.gis_jobs.result_json IS '计算面回写的产物摘要 JSON（输出文件列表、空间范围、统计信息等）';

CREATE INDEX idx_gis_jobs_type_created
  ON gis_core.gis_jobs (job_type, id DESC);
