package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.List;

/** 新建或更新地质配色方案请求。 */
@Schema(description = "保存地质配色方案请求")
public record GisGeologySchemeSaveRequest(
    @Schema(description = "配色方案名称")
        @NotBlank(message = "方案名称不能为空")
        @Size(max = 128, message = "方案名称长度不能超过 128")
        String name,
    @Schema(description = "配色方案说明") @Size(max = 1000, message = "方案说明长度不能超过 1000")
        String description,
    @Schema(description = "是否设为默认方案") Boolean isDefault,
    @Schema(description = "地层配色与贴图匹配规则列表") @NotNull(message = "rules 不能为空")
        List<GisGeologySchemeRule> rules) {}
