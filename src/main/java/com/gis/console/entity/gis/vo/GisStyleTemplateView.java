package com.gis.console.entity.gis.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import java.time.OffsetDateTime;

/** 图层样式模板响应视图。 */
@Schema(description = "图层样式模板视图")
public record GisStyleTemplateView(
    @Schema(description = "模板 ID") Long id,
    @Schema(description = "租户 ID") Long tenantId,
    @Schema(description = "模板名称") String name,
    @Schema(description = "模板用途说明") String description,
    @Schema(description = "适用数据类别：vector 或 imagery") String category,
    @Schema(description = "适用几何类型：point、line、polygon、raster 或 mixed") String geometryType,
    @Schema(description = "样式配置 JSON 字符串") String styleJson,
    @Schema(description = "是否为系统内置模板（内置模板只读）") Boolean isBuiltin,
    @Schema(description = "创建时间") OffsetDateTime createdAt,
    @Schema(description = "更新时间") OffsetDateTime updatedAt) {}
