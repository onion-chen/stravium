package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** 管理端 GIS 异步任务视图。 */
public record GisJobView(
    Long id,
    Long datasetId,
    String jobType,
    String queue,
    String paramsJson,
    String status,
    Integer progress,
    String workerId,
    OffsetDateTime leaseUntil,
    Integer retryCount,
    String errorMessage,
    String traceId,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
