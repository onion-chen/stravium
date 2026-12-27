package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.Map;

/** 提交 GIS 异步处理任务请求。 */
@Schema(description = "提交异步计算任务请求")
public record GisJobCreateRequest(
    @Schema(description = "待处理的数据集 ID") @NotNull(message = "datasetId 不能为空") Long datasetId,
    @Schema(description = "任务类型（算子名），如 ingest_vector、build_cog、build_geology_model")
        @NotBlank(message = "jobType 不能为空")
        @Size(max = 40, message = "jobType 长度不能超过 40")
        String jobType,
    @Schema(description = "任务参数对象，字段随任务类型变化，可为空") Map<String, Object> params) {}
