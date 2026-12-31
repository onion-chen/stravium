-- V9：逻辑文件夹管理（数据集与图层共用一套目录树，通过 scope 区分 dataset / layer）
--   1. 新增表 gis_core.gis_folders：物化路径 + 层级深度上限 8 + 同级唯一（含根节点 UNIQUE NULLS NOT DISTINCT）
--   2. 扩展表 gis_core.gis_datasets 与 gis_core.gis_layers：新增可空 folder_id 外键（ON DELETE SET NULL）

CREATE TABLE gis_core.gis_folders (
    id         BIGSERIAL PRIMARY KEY,
    tenant_id  BIGINT NOT NULL DEFAULT 0,
    scope      VARCHAR(20) NOT NULL CHECK (scope IN ('dataset', 'layer')),
    parent_id  BIGINT REFERENCES gis_core.gis_folders (id) ON DELETE RESTRICT,
    name       VARCHAR(120) NOT NULL,
    path       VARCHAR(1024) NOT NULL,
    depth      INT NOT NULL DEFAULT 1 CHECK (depth >= 1 AND depth <= 8),
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_gis_folders_tenant_scope_parent_name
        UNIQUE NULLS NOT DISTINCT (tenant_id, scope, parent_id, name)
);

CREATE INDEX idx_gis_folders_scope_parent
    ON gis_core.gis_folders (tenant_id, scope, parent_id, sort_order, id);

CREATE INDEX idx_gis_folders_path
    ON gis_core.gis_folders (tenant_id, scope, path varchar_pattern_ops);

COMMENT ON TABLE gis_core.gis_folders IS 'GIS 逻辑文件夹目录表（数据集与图层共用，按 scope 隔离）';
COMMENT ON COLUMN gis_core.gis_folders.id IS '主键 ID';
COMMENT ON COLUMN gis_core.gis_folders.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_core.gis_folders.scope IS '目录作用域：dataset(数据集) / layer(图层)';
COMMENT ON COLUMN gis_core.gis_folders.parent_id IS '父文件夹 ID（NULL 表示顶级目录）';
COMMENT ON COLUMN gis_core.gis_folders.name IS '文件夹名称（同级唯一，禁止包含路径分隔符）';
COMMENT ON COLUMN gis_core.gis_folders.path IS '物化路径，如 /1/5/12/，用于子树查询与环路校验';
COMMENT ON COLUMN gis_core.gis_folders.depth IS '目录层级深度（根节点为 1，上限 8）';
COMMENT ON COLUMN gis_core.gis_folders.sort_order IS '同级排序权重（升序）';
COMMENT ON COLUMN gis_core.gis_folders.created_at IS '创建时间';
COMMENT ON COLUMN gis_core.gis_folders.updated_at IS '更新时间';

ALTER TABLE gis_core.gis_datasets
    ADD COLUMN folder_id BIGINT REFERENCES gis_core.gis_folders (id) ON DELETE SET NULL;

CREATE INDEX idx_gis_datasets_folder
    ON gis_core.gis_datasets (tenant_id, folder_id, updated_at DESC);

COMMENT ON COLUMN gis_core.gis_datasets.folder_id IS '所属逻辑文件夹 ID（NULL 表示根目录/未分类）';

ALTER TABLE gis_core.gis_layers
    ADD COLUMN folder_id BIGINT REFERENCES gis_core.gis_folders (id) ON DELETE SET NULL;

CREATE INDEX idx_gis_layers_folder
    ON gis_core.gis_layers (tenant_id, folder_id, updated_at DESC);

COMMENT ON COLUMN gis_core.gis_layers.folder_id IS '所属逻辑文件夹 ID（NULL 表示根目录/未分类）';
