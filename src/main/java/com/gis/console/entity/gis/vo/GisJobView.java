package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** GIS 异步任务视图。 */
public record GisJobView(
    Long id,
    Long datasetId,
    String taskName,
    String jobType,
    String queue,
    String outputDir,
    String paramsJson,
    String status,
    Integer progress,
    String workerId,
    OffsetDateTime leaseUntil,
    Integer retryCount,
    String errorMessage,
    String traceId,
    String idempotencyKey,
    OffsetDateTime startedAt,
    OffsetDateTime finishedAt,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
