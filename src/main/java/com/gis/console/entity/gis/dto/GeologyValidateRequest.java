package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;

/** 钻孔数据集质检预览请求（JSON 方式，按 datasetId 校验已上传文件）。 */
@Schema(description = "钻孔数据质检请求")
public record GeologyValidateRequest(
    @Schema(description = "已上传的钻孔数据集 ID") @NotNull(message = "datasetId 不能为空") Long datasetId,
    @Schema(description = "钻孔点位坐标系 EPSG 编号，范围 2000–100000")
        @NotNull(message = "srid 不能为空")
        @Min(value = 2000, message = "srid 必须在 [2000, 100000] 范围内")
        @Max(value = 100000, message = "srid 必须在 [2000, 100000] 范围内")
        Integer srid) {}
