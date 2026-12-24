-- V7 将资产类别 three_model 合并进 model_3d（统一五类资产），并将 gravity_field 文案收敛为「重力数据」：
--   gis_datasets.category    ：vector | imagery | terrain | model_3d | gravity_field
--   gis_layers.service_type  ：保持不变（3dtiles 与 three_model 均保留，供 model_3d 按协议发布）
--   gis_layers.service_version：保持不变

UPDATE gis_core.gis_datasets
SET category = 'model_3d'
WHERE category = 'three_model';

DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'gis_core.gis_datasets'::regclass
          AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%category%'
    LOOP
        EXECUTE format('ALTER TABLE gis_core.gis_datasets DROP CONSTRAINT %I', r.conname);
    END LOOP;
END $$;

ALTER TABLE gis_core.gis_datasets
    ADD CONSTRAINT chk_gis_datasets_category
        CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d', 'gravity_field'));

COMMENT ON COLUMN gis_core.gis_datasets.category IS '资产类别：vector(矢量) / imagery(影像) / terrain(地形) / model_3d(三维模型，含 3D Tiles 与单体网格模型) / gravity_field(重力数据，含静态与时变重力场)';
COMMENT ON COLUMN gis_core.gis_layers.service_version IS '发布的服务协议/标准版本（如 WMS 1.3.0/1.1.1、WFS 2.0.0/1.1.0、MVT 1.0、Terrain 1.0.0、3D Tiles 1.0/1.1、Three.js Model 1.0、重力数据 1.0）';
