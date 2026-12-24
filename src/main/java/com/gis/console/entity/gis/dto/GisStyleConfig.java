package com.gis.console.entity.gis.dto;

/** 受控的 Mapnik 样式配置（用于 vector / imagery 图层）。 */
public record GisStyleConfig(
    String fillColor,
    Double fillOpacity,
    String strokeColor,
    Double strokeWidth,
    String labelField,
    String labelColor) {}
