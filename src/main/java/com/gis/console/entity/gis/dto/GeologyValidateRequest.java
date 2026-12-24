package com.gis.console.entity.gis.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;

/** 钻孔数据集质检预览请求（JSON 方式，按 datasetId 校验已上传文件）。 */
public record GeologyValidateRequest(
    @NotNull(message = "datasetId 不能为空") Long datasetId,
    @NotNull(message = "srid 不能为空")
        @Min(value = 2000, message = "srid 必须在 [2000, 100000] 范围内")
        @Max(value = 100000, message = "srid 必须在 [2000, 100000] 范围内")
        Integer srid) {}
