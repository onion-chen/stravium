package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/** 地质配色与贴图方案单条匹配规则。 */
@Schema(description = "地质配色方案单条规则")
public record GisGeologySchemeRule(
    @Schema(description = "地层编码，如 Q4、N1") String stratumCode,
    @Schema(description = "岩性编码，如 sandstone、clay") String lithologyCode,
    @Schema(description = "地层名称匹配关键字列表") List<String> matchKeywords,
    @Schema(description = "填充模式，如 color 纯色或 texture 贴图") String fillMode,
    @Schema(description = "填充颜色，十六进制如 #C2B280") String color,
    @Schema(description = "关联的岩性贴图 ID") Long textureId,
    @Schema(description = "贴图平铺缩放比例") Double uvScale,
    @Schema(description = "不透明度，范围 0–1") Double opacity,
    @Schema(description = "表面粗糙度，范围 0–1") Double roughness) {}
