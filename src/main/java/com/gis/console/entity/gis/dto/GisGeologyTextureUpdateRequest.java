package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 更新地质岩性贴图元数据请求。 */
public record GisGeologyTextureUpdateRequest(
    @Size(max = 128, message = "贴图名称长度不能超过 128") String name,
    @Size(max = 64, message = "岩性编码长度不能超过 64") String lithologyCode,
    @Pattern(
            regexp = "^(color_texture|pattern_mask)$",
            message = "textureType 仅支持 color_texture 或 pattern_mask")
        String textureType,
    @DecimalMin(value = "0.001", message = "defaultUvScale 必须大于 0") Double defaultUvScale,
    String svgPattern) {}
