package com.onion.codelab.entity.admin.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.Map;

/** 提交 GIS 异步处理任务请求。 */
public record GisJobCreateRequest(
    @NotNull(message = "datasetId 不能为空") Long datasetId,
    @NotBlank(message = "jobType 不能为空") @Size(max = 40, message = "jobType 长度不能超过 40")
        String jobType,
    Map<String, Object> params) {}
