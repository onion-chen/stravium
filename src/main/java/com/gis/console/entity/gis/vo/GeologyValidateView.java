package com.gis.console.entity.gis.vo;

import java.util.List;

/** 钻孔文件解析与质检预览响应。 */
public record GeologyValidateView(
    boolean valid,
    Integer srid,
    String crsName,
    String sourceFormat,
    int boreholeCount,
    int strataRowCount,
    int stratumCount,
    Double minX,
    Double minY,
    Double maxX,
    Double maxY,
    Double minElevation,
    Double maxElevation,
    Double maxDepth,
    List<GeologyValidationIssue> errors,
    List<GeologyValidationIssue> warnings,
    List<GeologyStratumSummary> strataSummary) {}
