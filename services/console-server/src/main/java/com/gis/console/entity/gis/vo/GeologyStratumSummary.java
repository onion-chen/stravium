package com.gis.console.entity.gis.vo;

/** 钻孔质检地层汇总统计。 */
public record GeologyStratumSummary(
    String stratumCode,
    String stratumName,
    String lithologyCode,
    int occurrenceCount,
    int boreholeCount,
    double avgThickness,
    double minTopDepth,
    double maxBottomDepth) {}
