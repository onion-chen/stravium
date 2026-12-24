-- V8 一期：钻孔地质模型（geology / geology_model）与配色贴图库
--   gis_datasets.category     ：vector | imagery | terrain | model_3d | gravity_field | geology
--   gis_layers.service_type   ：wms_wmts | wfs | mvt | terrain | 3dtiles | three_model | gravity_field | geology_model
--   gis_layers.service_version：新增 geology_model -> 1.0（默认）
--   新增表                    ：gis_core.gis_geology_textures、gis_core.gis_geology_schemes
--   初始化数据                ：19 种国标常见岩性内置贴图元数据 + 两套内置配色方案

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
        CHECK (category IN ('vector', 'imagery', 'terrain', 'model_3d', 'gravity_field', 'geology'));

COMMENT ON COLUMN gis_core.gis_datasets.category IS '资产类别：vector(矢量) / imagery(栅格数据) / terrain(地形数据) / model_3d(三维模型) / gravity_field(重力数据) / geology(地质模型)';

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
        CHECK (service_type IN ('wms_wmts', 'wfs', 'mvt', 'terrain', '3dtiles', 'three_model', 'gravity_field', 'geology_model'));

ALTER TABLE gis_core.gis_layers
    ADD CONSTRAINT chk_gis_layers_service_version CHECK (
        (service_type = 'wms_wmts' AND service_version IN ('1.3.0', '1.1.1'))
        OR (service_type = 'wfs' AND service_version IN ('2.0.0', '1.1.0'))
        OR (service_type = 'mvt' AND service_version IN ('1.0'))
        OR (service_type = 'terrain' AND service_version IN ('1.0.0'))
        OR (service_type = '3dtiles' AND service_version IN ('1.0', '1.1'))
        OR (service_type = 'three_model' AND service_version IN ('1.0'))
        OR (service_type = 'gravity_field' AND service_version IN ('1.0'))
        OR (service_type = 'geology_model' AND service_version IN ('1.0'))
    );

COMMENT ON COLUMN gis_core.gis_layers.service_type IS '对外服务类型：wms_wmts / wfs / mvt / terrain / 3dtiles / three_model / gravity_field / geology_model';
COMMENT ON COLUMN gis_core.gis_layers.service_version IS '发布的服务协议/标准版本（如 WMS 1.3.0/1.1.1、WFS 2.0.0/1.1.0、MVT 1.0、Terrain 1.0.0、3D Tiles 1.0/1.1、Three.js Model 1.0、重力数据 1.0、地质模型 1.0）';

CREATE TABLE gis_core.gis_geology_textures (
    id               BIGSERIAL PRIMARY KEY,
    tenant_id        BIGINT NOT NULL DEFAULT 0,
    code             VARCHAR(64) NOT NULL,
    name             VARCHAR(128) NOT NULL,
    lithology_code   VARCHAR(64) NOT NULL,
    is_builtin       BOOLEAN NOT NULL DEFAULT FALSE,
    texture_type     VARCHAR(32) NOT NULL DEFAULT 'pattern_mask'
        CHECK (texture_type IN ('color_texture', 'pattern_mask')),
    object_key       VARCHAR(512),
    svg_pattern      TEXT,
    default_uv_scale DOUBLE PRECISION NOT NULL DEFAULT 1.0 CHECK (default_uv_scale > 0),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_gis_geology_textures_tenant_code UNIQUE (tenant_id, code)
);

CREATE INDEX idx_gis_geology_textures_lithology ON gis_core.gis_geology_textures (lithology_code);
CREATE INDEX idx_gis_geology_textures_tenant ON gis_core.gis_geology_textures (tenant_id);

COMMENT ON TABLE gis_core.gis_geology_textures IS '地质岩性贴图与花纹素材库';
COMMENT ON COLUMN gis_core.gis_geology_textures.tenant_id IS '租户 ID（系统内置为 0）';
COMMENT ON COLUMN gis_core.gis_geology_textures.code IS '贴图唯一编码（租户内唯一）';
COMMENT ON COLUMN gis_core.gis_geology_textures.name IS '贴图名称';
COMMENT ON COLUMN gis_core.gis_geology_textures.lithology_code IS '关联标准岩性分类码';
COMMENT ON COLUMN gis_core.gis_geology_textures.is_builtin IS '是否系统内置（内置禁止修改/删除）';
COMMENT ON COLUMN gis_core.gis_geology_textures.texture_type IS '贴图类型：color_texture(成品彩色无缝贴图) / pattern_mask(灰度或透明花纹蒙版)';
COMMENT ON COLUMN gis_core.gis_geology_textures.object_key IS 'RustFS gis-styles 桶相对 Key：geology-textures/{tenantId}/{id}.{ext}';
COMMENT ON COLUMN gis_core.gis_geology_textures.svg_pattern IS '2D 剖面矢量花纹 SVG 片段';
COMMENT ON COLUMN gis_core.gis_geology_textures.default_uv_scale IS '默认平铺缩放倍率（>0）';

CREATE TABLE gis_core.gis_geology_schemes (
    id          BIGSERIAL PRIMARY KEY,
    tenant_id   BIGINT NOT NULL DEFAULT 0,
    name        VARCHAR(128) NOT NULL,
    description TEXT,
    is_builtin  BOOLEAN NOT NULL DEFAULT FALSE,
    is_default  BOOLEAN NOT NULL DEFAULT FALSE,
    rules_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_gis_geology_schemes_tenant ON gis_core.gis_geology_schemes (tenant_id);
CREATE UNIQUE INDEX uk_gis_geology_schemes_tenant_default
    ON gis_core.gis_geology_schemes (tenant_id)
    WHERE is_default = TRUE;

COMMENT ON TABLE gis_core.gis_geology_schemes IS '地质配色与贴图方案表';
COMMENT ON COLUMN gis_core.gis_geology_schemes.tenant_id IS '租户 ID（系统内置为 0）';
COMMENT ON COLUMN gis_core.gis_geology_schemes.name IS '方案名称';
COMMENT ON COLUMN gis_core.gis_geology_schemes.description IS '方案说明';
COMMENT ON COLUMN gis_core.gis_geology_schemes.is_builtin IS '是否系统内置（内置禁止删除，可复制派生）';
COMMENT ON COLUMN gis_core.gis_geology_schemes.is_default IS '是否租户默认方案';
COMMENT ON COLUMN gis_core.gis_geology_schemes.rules_json IS '地层匹配与样式规则 JSON 数组';

-- 初始化 19 种国标常见岩性内置花纹元数据（无二进制依赖，支持 SVG 与客户端程序化渲染兜底）
INSERT INTO gis_core.gis_geology_textures
    (tenant_id, code, name, lithology_code, is_builtin, texture_type, object_key, svg_pattern, default_uv_scale)
VALUES
    (0, 'builtin_fill', '填土花纹', 'fill', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M4 8l6 6M10 8l-6 6M18 18l8 8M26 18l-8 8M6 24h6M20 8h6" stroke="#4A3728" stroke-width="1.2" fill="none"/></svg>', 1.0),
    (0, 'builtin_clay', '粘土花纹', 'clay', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 8h10M16 8h12M6 16h12M24 16h8M0 24h14M20 24h10" stroke="#4A3F35" stroke-width="1.2" fill="none"/></svg>', 1.0),
    (0, 'builtin_silty_clay', '粉质粘土花纹', 'silty_clay', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M2 8h10M18 16h10M4 24h10" stroke="#4A3F35" stroke-width="1.2" fill="none"/><circle cx="22" cy="8" r="1.2" fill="#4A3F35"/><circle cx="8" cy="16" r="1.2" fill="#4A3F35"/><circle cx="24" cy="24" r="1.2" fill="#4A3F35"/></svg>', 1.0),
    (0, 'builtin_silt', '粉土花纹', 'silt', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><circle cx="6" cy="6" r="1" fill="#5A4B38"/><circle cx="18" cy="6" r="1" fill="#5A4B38"/><circle cx="12" cy="14" r="1" fill="#5A4B38"/><circle cx="26" cy="14" r="1" fill="#5A4B38"/><circle cx="6" cy="24" r="1" fill="#5A4B38"/><circle cx="20" cy="24" r="1" fill="#5A4B38"/></svg>', 1.0),
    (0, 'builtin_fine_sand', '细砂花纹', 'fine_sand', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><circle cx="4" cy="5" r="0.9" fill="#6B562E"/><circle cx="14" cy="7" r="0.9" fill="#6B562E"/><circle cx="24" cy="4" r="0.9" fill="#6B562E"/><circle cx="9" cy="15" r="0.9" fill="#6B562E"/><circle cx="19" cy="14" r="0.9" fill="#6B562E"/><circle cx="28" cy="18" r="0.9" fill="#6B562E"/><circle cx="5" cy="25" r="0.9" fill="#6B562E"/><circle cx="16" cy="27" r="0.9" fill="#6B562E"/><circle cx="25" cy="25" r="0.9" fill="#6B562E"/></svg>', 1.0),
    (0, 'builtin_medium_sand', '中砂花纹', 'medium_sand', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><circle cx="6" cy="7" r="1.4" fill="#6B562E"/><circle cx="20" cy="6" r="1.4" fill="#6B562E"/><circle cx="13" cy="16" r="1.4" fill="#6B562E"/><circle cx="27" cy="18" r="1.4" fill="#6B562E"/><circle cx="7" cy="26" r="1.4" fill="#6B562E"/><circle cx="21" cy="26" r="1.4" fill="#6B562E"/></svg>', 1.0),
    (0, 'builtin_gravel', '卵石砾石花纹', 'gravel', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><ellipse cx="8" cy="8" rx="4" ry="2.8" stroke="#4B4237" stroke-width="1.2" fill="none"/><ellipse cx="22" cy="10" rx="4.5" ry="3" stroke="#4B4237" stroke-width="1.2" fill="none"/><ellipse cx="14" cy="22" rx="5" ry="3.2" stroke="#4B4237" stroke-width="1.2" fill="none"/><circle cx="26" cy="24" r="2.2" stroke="#4B4237" stroke-width="1.1" fill="none"/></svg>', 1.0),
    (0, 'builtin_loess', '黄土花纹', 'loess', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M8 2v10M24 6v10M16 18v12M4 20v8" stroke="#6E5A2F" stroke-width="1.1" stroke-dasharray="2 2" fill="none"/></svg>', 1.0),
    (0, 'builtin_peat', '泥炭腐殖土花纹', 'peat', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 6h32M0 16h32M0 26h32" stroke="#2D2926" stroke-width="1.4" stroke-dasharray="6 4" fill="none"/><path d="M10 10l4 3M22 20l4 3" stroke="#2D2926" stroke-width="1.1" fill="none"/></svg>', 1.0),
    (0, 'builtin_mudstone', '泥岩花纹', 'mudstone', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 6h32M0 14h32M0 22h32M0 30h32" stroke="#3F3F46" stroke-width="1" stroke-dasharray="8 3" fill="none"/></svg>', 1.0),
    (0, 'builtin_shale', '页岩花纹', 'shale', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 4h32M0 9h32M0 14h32M0 19h32M0 24h32M0 29h32" stroke="#334155" stroke-width="0.9" fill="none"/></svg>', 1.0),
    (0, 'builtin_sandstone', '砂岩花纹', 'sandstone', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 10h32M0 22h32" stroke="#5C4028" stroke-width="1" fill="none"/><circle cx="6" cy="5" r="1" fill="#5C4028"/><circle cx="18" cy="5" r="1" fill="#5C4028"/><circle cx="12" cy="16" r="1" fill="#5C4028"/><circle cx="26" cy="16" r="1" fill="#5C4028"/><circle cx="8" cy="27" r="1" fill="#5C4028"/><circle cx="22" cy="27" r="1" fill="#5C4028"/></svg>', 1.0),
    (0, 'builtin_conglomerate', '砾岩花纹', 'conglomerate', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><circle cx="8" cy="9" r="3.6" stroke="#523A28" stroke-width="1.3" fill="none"/><circle cx="22" cy="9" r="3" stroke="#523A28" stroke-width="1.3" fill="none"/><circle cx="15" cy="22" r="4.2" stroke="#523A28" stroke-width="1.3" fill="none"/><circle cx="27" cy="23" r="1.2" fill="#523A28"/><circle cx="5" cy="25" r="1.2" fill="#523A28"/></svg>', 1.0),
    (0, 'builtin_limestone', '灰岩砖纹', 'limestone', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 16h32M0 32h32M16 0v16M0 16v16M32 16v16" stroke="#334E68" stroke-width="1.1" fill="none"/></svg>', 1.0),
    (0, 'builtin_dolomite', '白云岩花纹', 'dolomite', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 16h32M0 32h32M12 0l-6 16M28 0l-6 16M20 16l-6 16" stroke="#3B5360" stroke-width="1.1" fill="none"/></svg>', 1.0),
    (0, 'builtin_granite', '花岗岩花纹', 'granite', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M6 4v6M3 7h6M22 6v6M19 9h6M14 18v6M11 21h6M26 22v6M23 25h6" stroke="#4A2525" stroke-width="1.3" fill="none"/></svg>', 1.0),
    (0, 'builtin_basalt', '玄武岩花纹', 'basalt', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M4 4l4 7 4-7M18 14l4 7 4-7M8 22l4 7 4-7" stroke="#1F2937" stroke-width="1.2" fill="none"/></svg>', 1.0),
    (0, 'builtin_gneiss', '片麻岩花纹', 'gneiss', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 8c8-4 16 4 24 0s8 4 8 4M0 18c8-4 16 4 24 0s8 4 8 4M0 28c8-4 16 4 24 0s8 4 8 4" stroke="#4C3B4D" stroke-width="1.2" fill="none"/></svg>', 1.0),
    (0, 'builtin_coal', '煤层花纹', 'coal', TRUE, 'pattern_mask', NULL,
     '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><path d="M0 0L32 32M-8 8L24 40M8-8L40 24M0 16L16 32M16 0L32 16" stroke="#111827" stroke-width="1.5" fill="none"/></svg>', 1.0);

-- 初始化两套内置方案：「标准地质纯色方案」（租户 0 默认）与「标准地质纹理方案」
WITH seed(seq, lithology_code, keywords, color, roughness) AS (
    VALUES
        (1,  'fill',         ARRAY['填土','素填土','杂填土','回填土'],          '#C8A97E', 0.90),
        (2,  'clay',         ARRAY['粘土','黏土','重粉质粘土'],                '#B88652', 0.85),
        (3,  'silty_clay',   ARRAY['粉质粘土','粉质黏土','亚粘土'],            '#C99E67', 0.85),
        (4,  'silt',         ARRAY['粉土','亚砂土'],                           '#D6B97A', 0.85),
        (5,  'fine_sand',    ARRAY['细砂','粉细砂','粉砂'],                    '#E6CA7A', 0.88),
        (6,  'medium_sand',  ARRAY['中砂','中粗砂','粗砂'],                    '#DFB958', 0.88),
        (7,  'gravel',       ARRAY['卵石','砾石','圆砾','角砾','碎石'],        '#A89B8C', 0.92),
        (8,  'loess',        ARRAY['黄土','湿陷性黄土'],                       '#DEC26A', 0.88),
        (9,  'peat',         ARRAY['泥炭','淤泥','淤泥质土','腐殖土'],         '#5C5346', 0.82),
        (10, 'mudstone',     ARRAY['泥岩','泥质粉砂岩','粉砂质泥岩'],          '#8A7E72', 0.85),
        (11, 'shale',        ARRAY['页岩','碳质页岩'],                         '#6D7782', 0.80),
        (12, 'sandstone',    ARRAY['砂岩','细砂岩','中砂岩','粗砂岩'],         '#C68D55', 0.86),
        (13, 'conglomerate', ARRAY['砾岩','砂砾岩'],                           '#A3734E', 0.90),
        (14, 'limestone',    ARRAY['灰岩','石灰岩','泥灰岩'],                  '#7BA2BE', 0.78),
        (15, 'dolomite',     ARRAY['白云岩','白云质灰岩'],                     '#8BA9B5', 0.78),
        (16, 'granite',      ARRAY['花岗岩','花岗闪长岩'],                     '#C27B74', 0.75),
        (17, 'basalt',       ARRAY['玄武岩','辉绿岩','安山岩'],                '#4A5568', 0.76),
        (18, 'gneiss',       ARRAY['片麻岩','片岩','变质岩'],                  '#9E82A1', 0.80),
        (19, 'coal',         ARRAY['煤','煤层','无烟煤','烟煤','褐煤'],        '#2D3748', 0.72)
)
INSERT INTO gis_core.gis_geology_schemes
    (tenant_id, name, description, is_builtin, is_default, rules_json)
SELECT
    0,
    '标准地质纯色方案',
    '依据 GB 50021 与工程勘察习惯预置的 19 种常见岩性高区分度纯色方案，零贴图依赖。',
    TRUE,
    TRUE,
    jsonb_agg(
        jsonb_build_object(
            'stratumCode', NULL,
            'lithologyCode', s.lithology_code,
            'matchKeywords', to_jsonb(s.keywords),
            'fillMode', 'solid',
            'color', s.color,
            'textureId', NULL,
            'uvScale', 1.0,
            'opacity', 1.0,
            'roughness', s.roughness
        ) ORDER BY s.seq
    )
FROM seed s;

WITH seed(seq, lithology_code, keywords, color, roughness) AS (
    VALUES
        (1,  'fill',         ARRAY['填土','素填土','杂填土','回填土'],          '#C8A97E', 0.90),
        (2,  'clay',         ARRAY['粘土','黏土','重粉质粘土'],                '#B88652', 0.85),
        (3,  'silty_clay',   ARRAY['粉质粘土','粉质黏土','亚粘土'],            '#C99E67', 0.85),
        (4,  'silt',         ARRAY['粉土','亚砂土'],                           '#D6B97A', 0.85),
        (5,  'fine_sand',    ARRAY['细砂','粉细砂','粉砂'],                    '#E6CA7A', 0.88),
        (6,  'medium_sand',  ARRAY['中砂','中粗砂','粗砂'],                    '#DFB958', 0.88),
        (7,  'gravel',       ARRAY['卵石','砾石','圆砾','角砾','碎石'],        '#A89B8C', 0.92),
        (8,  'loess',        ARRAY['黄土','湿陷性黄土'],                       '#DEC26A', 0.88),
        (9,  'peat',         ARRAY['泥炭','淤泥','淤泥质土','腐殖土'],         '#5C5346', 0.82),
        (10, 'mudstone',     ARRAY['泥岩','泥质粉砂岩','粉砂质泥岩'],          '#8A7E72', 0.85),
        (11, 'shale',        ARRAY['页岩','碳质页岩'],                         '#6D7782', 0.80),
        (12, 'sandstone',    ARRAY['砂岩','细砂岩','中砂岩','粗砂岩'],         '#C68D55', 0.86),
        (13, 'conglomerate', ARRAY['砾岩','砂砾岩'],                           '#A3734E', 0.90),
        (14, 'limestone',    ARRAY['灰岩','石灰岩','泥灰岩'],                  '#7BA2BE', 0.78),
        (15, 'dolomite',     ARRAY['白云岩','白云质灰岩'],                     '#8BA9B5', 0.78),
        (16, 'granite',      ARRAY['花岗岩','花岗闪长岩'],                     '#C27B74', 0.75),
        (17, 'basalt',       ARRAY['玄武岩','辉绿岩','安山岩'],                '#4A5568', 0.76),
        (18, 'gneiss',       ARRAY['片麻岩','片岩','变质岩'],                  '#9E82A1', 0.80),
        (19, 'coal',         ARRAY['煤','煤层','无烟煤','烟煤','褐煤'],        '#2D3748', 0.72)
)
INSERT INTO gis_core.gis_geology_schemes
    (tenant_id, name, description, is_builtin, is_default, rules_json)
SELECT
    0,
    '标准地质纹理方案',
    '基于内置 19 种国标岩性花纹蒙版的底色叠加纹理方案（tinted_texture），缺图自动降级纯色。',
    TRUE,
    FALSE,
    jsonb_agg(
        jsonb_build_object(
            'stratumCode', NULL,
            'lithologyCode', s.lithology_code,
            'matchKeywords', to_jsonb(s.keywords),
            'fillMode', 'tinted_texture',
            'color', s.color,
            'textureId', t.id,
            'uvScale', t.default_uv_scale,
            'opacity', 1.0,
            'roughness', s.roughness
        ) ORDER BY s.seq
    )
FROM seed s
JOIN gis_core.gis_geology_textures t
  ON t.tenant_id = 0
 AND t.is_builtin = TRUE
 AND t.lithology_code = s.lithology_code;
