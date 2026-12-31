-- V4 图层 OGC / 3D 服务标准版本支持：
--   wms_wmts：1.3.0（默认） | 1.1.1
--   wfs     ：2.0.0（默认） | 1.1.0
--   terrain ：1.0.0（默认）
--   3dtiles ：1.0（默认）   | 1.1

ALTER TABLE gis_core.gis_layers
    ADD COLUMN IF NOT EXISTS service_version VARCHAR(16);

UPDATE gis_core.gis_layers
SET service_version = CASE service_type
    WHEN 'wms_wmts' THEN '1.3.0'
    WHEN 'wfs' THEN '2.0.0'
    WHEN 'terrain' THEN '1.0.0'
    WHEN '3dtiles' THEN '1.0'
    ELSE '1.0'
END
WHERE service_version IS NULL OR service_version = '';

ALTER TABLE gis_core.gis_layers
    ALTER COLUMN service_version SET DEFAULT '1.3.0',
    ALTER COLUMN service_version SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_gis_layers_service_version'
          AND conrelid = 'gis_core.gis_layers'::regclass
    ) THEN
        ALTER TABLE gis_core.gis_layers
            ADD CONSTRAINT chk_gis_layers_service_version CHECK (
                (service_type = 'wms_wmts' AND service_version IN ('1.3.0', '1.1.1'))
                OR (service_type = 'wfs' AND service_version IN ('2.0.0', '1.1.0'))
                OR (service_type = 'terrain' AND service_version IN ('1.0.0'))
                OR (service_type = '3dtiles' AND service_version IN ('1.0', '1.1'))
            );
    END IF;
END $$;

COMMENT ON COLUMN gis_core.gis_layers.service_version IS '发布的服务协议/标准版本（如 WMS 1.3.0/1.1.1、WFS 2.0.0/1.1.0、Terrain 1.0.0、3D Tiles 1.0/1.1）';
