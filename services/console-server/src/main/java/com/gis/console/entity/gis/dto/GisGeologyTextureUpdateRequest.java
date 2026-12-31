package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 更新地质岩性贴图元数据请求。 */
@Schema(description = "更新岩性贴图请求")
public record GisGeologyTextureUpdateRequest(
    @Schema(description = "贴图显示名称") @Size(max = 128, message = "贴图名称长度不能超过 128") String name,
    @Schema(description = "所属岩性编码") @Size(max = 64, message = "岩性编码长度不能超过 64") String lithologyCode,
    @Schema(description = "贴图类型：color_texture 彩色纹理或 pattern_mask 花纹蒙版")
        @Pattern(
            regexp = "^(color_texture|pattern_mask)$",
            message = "textureType 仅支持 color_texture 或 pattern_mask")
        String textureType,
    @Schema(description = "默认平铺缩放比例，大于 0")
        @DecimalMin(value = "0.001", message = "defaultUvScale 必须大于 0")
        Double defaultUvScale,
    @Schema(description = "内置 SVG 花纹定义") String svgPattern) {}
