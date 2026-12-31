package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** 数据处理工具箱任务视图。 */
public record ToolboxJobView(
    Long id,
    String taskName,
    String toolType,
    String toolName,
    Long datasetId,
    String queue,
    String status,
    Integer progress,
    String outputDir,
    String outputFullPath,
    String paramsJson,
    String resultJson,
    String errorMessage,
    String traceId,
    OffsetDateTime startedAt,
    OffsetDateTime finishedAt,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
