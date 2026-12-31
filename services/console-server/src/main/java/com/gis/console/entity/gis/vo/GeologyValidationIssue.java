package com.gis.console.entity.gis.vo;

/** 钻孔质检单个错误或告警条目。 */
public record GeologyValidationIssue(
    String code, String table, Integer row, String holeId, String field, String message) {}
