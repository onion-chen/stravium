package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;

/** 受控的 Mapnik 样式配置（用于 vector / imagery 图层）。 */
@Schema(description = "图层渲染样式配置")
public record GisStyleConfig(
    @Schema(description = "填充颜色，十六进制如 #3B82F6") String fillColor,
    @Schema(description = "填充不透明度，范围 0–1") Double fillOpacity,
    @Schema(description = "描边颜色，十六进制如 #1D4ED8") String strokeColor,
    @Schema(description = "描边宽度（像素）") Double strokeWidth,
    @Schema(description = "用于标注文本的字段名") String labelField,
    @Schema(description = "标注文字颜色，十六进制如 #111827") String labelColor) {}
