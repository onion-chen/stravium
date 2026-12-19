package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 创建或更新 GIS 发布图层请求。 */
public record GisLayerSaveRequest(
    @NotNull(message = "datasetId 不能为空") Long datasetId,
    @NotBlank(message = "slug 不能为空")
        @Pattern(regexp = "^[a-z0-9][a-z0-9_-]{1,119}$", message = "slug 仅支持小写字母、数字、短横线与下划线")
        String slug,
    @NotBlank(message = "名称不能为空") @Size(max = 160, message = "名称长度不能超过 160") String name,
    @Pattern(regexp = "^(public|private)$", message = "visibility 仅支持 public 或 private")
        String visibility,
    @Min(0) @Max(22) Integer minZoom,
    @Min(0) @Max(22) Integer maxZoom,
    Boolean enabled,
    GisStyleConfig style) {}
