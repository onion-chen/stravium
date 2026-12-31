-- V12：将原单表 gis_core.gis_folders 物理拆分为数据集目录表与服务（图层）目录表
--   1. 创建共享主键序列 gis_core.gis_folder_id_seq，确保两表 ID 全局唯一不冲突（兼容不带 scope 的 PATCH/DELETE）
--   2. 新建 gis_core.gis_dataset_folders（数据集目录）与 gis_core.gis_service_folders（服务/图层目录）
--   3. 按 depth ASC, id ASC 零丢失迁移存量数据并保留原 ID
--   4. 重指 gis_datasets / gis_layers / gis_api_key_folders 外键并删除旧表 gis_core.gis_folders

CREATE SEQUENCE gis_core.gis_folder_id_seq;

CREATE TABLE gis_core.gis_dataset_folders (
    id         BIGINT PRIMARY KEY DEFAULT nextval('gis_core.gis_folder_id_seq'),
    tenant_id  BIGINT NOT NULL DEFAULT 0,
    parent_id  BIGINT REFERENCES gis_core.gis_dataset_folders (id) ON DELETE RESTRICT,
    name       VARCHAR(120) NOT NULL,
    path       VARCHAR(1024) NOT NULL,
    depth      INT NOT NULL DEFAULT 1 CHECK (depth >= 1 AND depth <= 8),
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_gis_dataset_folders_tenant_parent_name
        UNIQUE NULLS NOT DISTINCT (tenant_id, parent_id, name)
);

CREATE INDEX idx_gis_dataset_folders_parent
    ON gis_core.gis_dataset_folders (tenant_id, parent_id, sort_order, id);

CREATE INDEX idx_gis_dataset_folders_path
    ON gis_core.gis_dataset_folders (tenant_id, path varchar_pattern_ops);

COMMENT ON TABLE gis_core.gis_dataset_folders IS 'GIS 数据集逻辑文件夹目录表';
COMMENT ON COLUMN gis_core.gis_dataset_folders.id IS '主键 ID（共享全局序列 gis_folder_id_seq）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.parent_id IS '父文件夹 ID（NULL 表示顶级目录）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.name IS '文件夹名称（同级唯一，禁止包含路径分隔符）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.path IS '物化路径，如 /1/5/12/，用于子树查询与环路校验';
COMMENT ON COLUMN gis_core.gis_dataset_folders.depth IS '目录层级深度（根节点为 1，上限 8）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.sort_order IS '同级排序权重（升序）';
COMMENT ON COLUMN gis_core.gis_dataset_folders.created_at IS '创建时间';
COMMENT ON COLUMN gis_core.gis_dataset_folders.updated_at IS '更新时间';

CREATE TABLE gis_core.gis_service_folders (
    id         BIGINT PRIMARY KEY DEFAULT nextval('gis_core.gis_folder_id_seq'),
    tenant_id  BIGINT NOT NULL DEFAULT 0,
    parent_id  BIGINT REFERENCES gis_core.gis_service_folders (id) ON DELETE RESTRICT,
    name       VARCHAR(120) NOT NULL,
    path       VARCHAR(1024) NOT NULL,
    depth      INT NOT NULL DEFAULT 1 CHECK (depth >= 1 AND depth <= 8),
    sort_order INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_gis_service_folders_tenant_parent_name
        UNIQUE NULLS NOT DISTINCT (tenant_id, parent_id, name)
);

CREATE INDEX idx_gis_service_folders_parent
    ON gis_core.gis_service_folders (tenant_id, parent_id, sort_order, id);

CREATE INDEX idx_gis_service_folders_path
    ON gis_core.gis_service_folders (tenant_id, path varchar_pattern_ops);

COMMENT ON TABLE gis_core.gis_service_folders IS 'GIS 服务（图层）逻辑文件夹目录表';
COMMENT ON COLUMN gis_core.gis_service_folders.id IS '主键 ID（共享全局序列 gis_folder_id_seq）';
COMMENT ON COLUMN gis_core.gis_service_folders.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_core.gis_service_folders.parent_id IS '父文件夹 ID（NULL 表示顶级目录）';
COMMENT ON COLUMN gis_core.gis_service_folders.name IS '文件夹名称（同级唯一，禁止包含路径分隔符）';
COMMENT ON COLUMN gis_core.gis_service_folders.path IS '物化路径，如 /1/5/12/，用于子树查询与环路校验';
COMMENT ON COLUMN gis_core.gis_service_folders.depth IS '目录层级深度（根节点为 1，上限 8）';
COMMENT ON COLUMN gis_core.gis_service_folders.sort_order IS '同级排序权重（升序）';
COMMENT ON COLUMN gis_core.gis_service_folders.created_at IS '创建时间';
COMMENT ON COLUMN gis_core.gis_service_folders.updated_at IS '更新时间';

-- 存量数据迁移（按 depth ASC, id ASC 确保父节点先于子节点插入）
INSERT INTO gis_core.gis_dataset_folders (
    id, tenant_id, parent_id, name, path, depth, sort_order, created_at, updated_at
)
SELECT id, tenant_id, parent_id, name, path, depth, sort_order, created_at, updated_at
FROM gis_core.gis_folders
WHERE scope = 'dataset'
ORDER BY depth ASC, id ASC;

INSERT INTO gis_core.gis_service_folders (
    id, tenant_id, parent_id, name, path, depth, sort_order, created_at, updated_at
)
SELECT id, tenant_id, parent_id, name, path, depth, sort_order, created_at, updated_at
FROM gis_core.gis_folders
WHERE scope = 'layer'
ORDER BY depth ASC, id ASC;

-- 将共享序列推进至两表最大 ID
SELECT setval(
    'gis_core.gis_folder_id_seq',
    COALESCE((SELECT MAX(id) FROM (
        SELECT id FROM gis_core.gis_dataset_folders
        UNION ALL
        SELECT id FROM gis_core.gis_service_folders
    ) t), 1),
    EXISTS (
        SELECT 1 FROM gis_core.gis_dataset_folders
        UNION ALL
        SELECT 1 FROM gis_core.gis_service_folders
    )
);

-- 脏数据兜底并重指外键
UPDATE gis_core.gis_datasets
SET folder_id = NULL
WHERE folder_id IS NOT NULL
  AND folder_id NOT IN (SELECT id FROM gis_core.gis_dataset_folders);

ALTER TABLE gis_core.gis_datasets
    DROP CONSTRAINT IF EXISTS gis_datasets_folder_id_fkey;

ALTER TABLE gis_core.gis_datasets
    ADD CONSTRAINT fk_gis_datasets_folder_id
    FOREIGN KEY (folder_id) REFERENCES gis_core.gis_dataset_folders (id) ON DELETE SET NULL;

UPDATE gis_core.gis_layers
SET folder_id = NULL
WHERE folder_id IS NOT NULL
  AND folder_id NOT IN (SELECT id FROM gis_core.gis_service_folders);

ALTER TABLE gis_core.gis_layers
    DROP CONSTRAINT IF EXISTS gis_layers_folder_id_fkey;

ALTER TABLE gis_core.gis_layers
    ADD CONSTRAINT fk_gis_layers_folder_id
    FOREIGN KEY (folder_id) REFERENCES gis_core.gis_service_folders (id) ON DELETE SET NULL;

DELETE FROM public.gis_api_key_folders
WHERE folder_id NOT IN (SELECT id FROM gis_core.gis_service_folders);

ALTER TABLE public.gis_api_key_folders
    DROP CONSTRAINT IF EXISTS gis_api_key_folders_folder_id_fkey;

ALTER TABLE public.gis_api_key_folders
    ADD CONSTRAINT fk_gis_api_key_folders_folder_id
    FOREIGN KEY (folder_id) REFERENCES gis_core.gis_service_folders (id) ON DELETE CASCADE;

-- 删除旧单表
DROP TABLE gis_core.gis_folders;
