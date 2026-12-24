-- V5 新增 MVT 矢量瓦片服务类型（mvt / 1.0）：
--   wms_wmts：1.3.0（默认） | 1.1.1
--   wfs     ：2.0.0（默认） | 1.1.0
--   mvt     ：1.0（默认）
--   terrain ：1.0.0（默认）
--   3dtiles ：1.0（默认）   | 1.1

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
        CHECK (service_type IN ('wms_wmts', 'wfs', 'mvt', 'terrain', '3dtiles'));

ALTER TABLE gis_core.gis_layers
    ADD CONSTRAINT chk_gis_layers_service_version CHECK (
        (service_type = 'wms_wmts' AND service_version IN ('1.3.0', '1.1.1'))
        OR (service_type = 'wfs' AND service_version IN ('2.0.0', '1.1.0'))
        OR (service_type = 'mvt' AND service_version IN ('1.0'))
        OR (service_type = 'terrain' AND service_version IN ('1.0.0'))
        OR (service_type = '3dtiles' AND service_version IN ('1.0', '1.1'))
    );

COMMENT ON COLUMN gis_core.gis_layers.service_type IS '对外服务类型：wms_wmts / wfs / mvt / terrain / 3dtiles';
