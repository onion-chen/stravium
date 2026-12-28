-- V13：新增矢量与单波段栅格样式模板库表 gis_core.gis_style_templates 并预置 6 套常用内置模板

CREATE TABLE gis_core.gis_style_templates (
    id            BIGSERIAL PRIMARY KEY,
    tenant_id     BIGINT NOT NULL DEFAULT 0,
    name          VARCHAR(120) NOT NULL,
    description   VARCHAR(500),
    category      VARCHAR(32) NOT NULL CHECK (category IN ('vector', 'imagery')),
    geometry_type VARCHAR(32) NOT NULL CHECK (geometry_type IN ('point', 'line', 'polygon', 'raster', 'mixed')),
    style_json    JSONB NOT NULL,
    is_builtin    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_gis_style_templates_tenant_category
    ON gis_core.gis_style_templates (tenant_id, category, is_builtin DESC, updated_at DESC);

COMMENT ON TABLE gis_core.gis_style_templates IS 'GIS 图层渲染样式模板库（含系统内置与用户自定义）';
COMMENT ON COLUMN gis_core.gis_style_templates.id IS '主键 ID';
COMMENT ON COLUMN gis_core.gis_style_templates.tenant_id IS '租户 ID（单租户默认 0）';
COMMENT ON COLUMN gis_core.gis_style_templates.name IS '模板名称';
COMMENT ON COLUMN gis_core.gis_style_templates.description IS '模板用途说明';
COMMENT ON COLUMN gis_core.gis_style_templates.category IS '适用数据类别：vector 或 imagery';
COMMENT ON COLUMN gis_core.gis_style_templates.geometry_type IS '适用几何类型：point / line / polygon / raster / mixed';
COMMENT ON COLUMN gis_core.gis_style_templates.style_json IS '受控样式配置 JSON（对应 GisStyleConfig）';
COMMENT ON COLUMN gis_core.gis_style_templates.is_builtin IS '是否为系统内置模板（内置模板禁止修改或删除）';
COMMENT ON COLUMN gis_core.gis_style_templates.created_at IS '创建时间';
COMMENT ON COLUMN gis_core.gis_style_templates.updated_at IS '更新时间';

INSERT INTO gis_core.gis_style_templates (tenant_id, name, description, category, geometry_type, style_json, is_builtin)
VALUES
(
    0,
    '政务浅蓝行政区',
    '清爽低饱和度面填充搭配清晰深蓝边界，适合行政区划、网格与业务分区底图。',
    'vector',
    'polygon',
    '{"renderMode":"single","polygon":{"fillColor":"#DBEAFE","fillOpacity":0.55,"strokeColor":"#2563EB","strokeWidth":1.4,"strokeOpacity":0.9,"strokeDashStyle":"solid","fillPattern":"solid"}}'::jsonb,
    TRUE
),
(
    0,
    '城市双线道路网',
    '带白色外轮廓双层描边的标准道路风格，搭配沿线标注更清晰易读。',
    'vector',
    'line',
    '{"renderMode":"single","line":{"color":"#F59E0B","width":2.6,"opacity":1.0,"dashStyle":"solid","lineCap":"round","lineJoin":"round","casingEnabled":true,"casingColor":"#FFFFFF","casingWidth":1.4}}'::jsonb,
    TRUE
),
(
    0,
    '自然水系蓝线',
    '柔和天蓝渐变感河流水系线条，适合河流、水渠与海岸线展示。',
    'vector',
    'line',
    '{"renderMode":"single","line":{"color":"#0EA5E9","width":2.0,"opacity":0.92,"dashStyle":"solid","lineCap":"round","lineJoin":"round","casingEnabled":false}}'::jsonb,
    TRUE
),
(
    0,
    '醒目监测兴趣点',
    '高对比度圆形标记配白色外边，适合监测站点、POI 与设施点位。',
    'vector',
    'point',
    '{"renderMode":"single","point":{"shape":"circle","size":10,"fillColor":"#EF4444","fillOpacity":0.95,"strokeColor":"#FFFFFF","strokeWidth":1.8,"strokeOpacity":1.0,"allowOverlap":true}}'::jsonb,
    TRUE
),
(
    0,
    '斜线规划管控区',
    '45 度斜线纹理填充配虚线边界，适合保护区、禁飞区与规划管控范围。',
    'vector',
    'polygon',
    '{"renderMode":"single","polygon":{"fillColor":"#FEF3C7","fillOpacity":0.22,"strokeColor":"#D97706","strokeWidth":1.6,"strokeOpacity":0.95,"strokeDashStyle":"dash","fillPattern":"hatch_45","patternColor":"#D97706","patternSpacing":10,"patternStrokeWidth":1.2}}'::jsonb,
    TRUE
),
(
    0,
    '高程单波段伪彩色',
    '经典 5 级线性高程渐变色带，适用于 DEM、温度、降雨量等单波段栅格。',
    'imagery',
    'raster',
    '{"raster":{"opacity":0.88,"scaling":"bilinear","colorizer":{"mode":"linear","defaultColor":"#000000","defaultOpacity":0.0,"stops":[{"value":0,"color":"#1E3A8A","opacity":1.0,"label":"低值"},{"value":100,"color":"#10B981","opacity":1.0,"label":"较低"},{"value":300,"color":"#FACC15","opacity":1.0,"label":"中等"},{"value":600,"color":"#F97316","opacity":1.0,"label":"较高"},{"value":1000,"color":"#DC2626","opacity":1.0,"label":"高值"}]}}}'::jsonb,
    TRUE
);
