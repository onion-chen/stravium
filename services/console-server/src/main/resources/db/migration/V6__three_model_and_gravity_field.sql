-- V6 新增 Three.js 三维模型（three_model / 1.0）与重力场/时变场（gravity_field / 1.0）支持：
--   gis_datasets.category    ：vector | imagery | terrain | model_3d | three_model | gravity_field
--   gis_layers.service_type  ：wms_wmts | wfs | mvt | terrain | 3dtiles | three_model | gravity_field
--   gis_layers.service_version：
--     wms_wmts      ：1.3.0（默认） | 1.1.1
--     wfs           ：2.0.0（默认） | 1.1.0
--     mvt           ：1.0（默认）
--     terrain       ：1.0.0（默认）
--     3dtiles       ：1.0（默认）   | 1.1
--     three_model   ：1.0（默认）
--     gravity_field ：1.0（默认）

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
        CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d', 'three_model', 'gravity_field'));

COMMENT ON COLUMN gis_core.gis_datasets.category IS '资产类别：vector(矢量) / imagery(影像) / terrain(地形) / model_3d(3D Tiles模型) / three_model(Three.js模型) / gravity_field(重力场/时变场)';

DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'gis_core.gis_layers'::regclass
          AND contype = 'c'
          AND (
              pg_get_constraintdef(oid) LIKE '%service_type%'
              OR pg_get_constraintdef(oid) LIKE '%service_version%'
          )
    LOOP
        EXECUTE format('ALTER TABLE gis_core.gis_layers DROP CONSTRAINT %I', r.conname);
    END LOOP;
END $$;

ALTER TABLE gis_core.gis_layers
    ADD CONSTRAINT chk_gis_layers_service_type
        CHECK (service_type IN ('wms_wmts', 'wfs', 'mvt', 'terrain', '3dtiles', 'three_model', 'gravity_field'));

ALTER TABLE gis_core.gis_layers
    ADD CONSTRAINT chk_gis_layers_service_version CHECK (
        (service_type = 'wms_wmts' AND service_version IN ('1.3.0', '1.1.1'))
        OR (service_type = 'wfs' AND service_version IN ('2.0.0', '1.1.0'))
        OR (service_type = 'mvt' AND service_version IN ('1.0'))
        OR (service_type = 'terrain' AND service_version IN ('1.0.0'))
        OR (service_type = '3dtiles' AND service_version IN ('1.0', '1.1'))
        OR (service_type = 'three_model' AND service_version IN ('1.0'))
        OR (service_type = 'gravity_field' AND service_version IN ('1.0'))
    );

COMMENT ON COLUMN gis_core.gis_layers.service_type IS '对外服务类型：wms_wmts / wfs / mvt / terrain / 3dtiles / three_model / gravity_field';
COMMENT ON COLUMN gis_core.gis_layers.service_version IS '发布的服务协议/标准版本（如 WMS 1.3.0/1.1.1、WFS 2.0.0/1.1.0、MVT 1.0、Terrain 1.0.0、3D Tiles 1.0/1.1、Three.js Model 1.0、Gravity Field 1.0）';
