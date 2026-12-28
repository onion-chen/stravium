package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/** 保存或更新样式模板请求体。 */
@Schema(description = "保存样式模板请求")
public record GisStyleTemplateSaveRequest(
    @Schema(description = "模板名称，最长 120 字") @NotBlank @Size(max = 120) String name,
    @Schema(description = "模板用途说明，最长 500 字") @Size(max = 500) String description,
    @Schema(description = "适用数据类别：vector 矢量或 imagery 影像") @NotBlank String category,
    @Schema(description = "适用几何类型：point、line、polygon、raster 或 mixed") @NotBlank String geometryType,
    @Schema(description = "受控渲染样式配置对象") @NotNull GisStyleConfig style) {}
