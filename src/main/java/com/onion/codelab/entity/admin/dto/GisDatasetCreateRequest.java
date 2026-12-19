package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** 新建 GIS 数据集请求。 */
public record GisDatasetCreateRequest(
    @NotBlank(message = "名称不能为空") @Size(max = 160, message = "名称长度不能超过 160") String name,
    @NotBlank(message = "数据类型不能为空")
        @Pattern(regexp = "^(vector|raster)$", message = "数据类型仅支持 vector 或 raster")
        String dataType,
    @NotBlank(message = "rawKey 不能为空") @Size(max = 500, message = "rawKey 长度不能超过 500")
        String rawKey) {}
