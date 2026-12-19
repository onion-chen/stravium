package com.onion.codelab.entity.admin.dto;

/** 受控的结构化样式配置，由服务端渲染为安全 Mapnik XML。 */
public record GisStyleConfig(
    String fillColor,
    Double fillOpacity,
    String strokeColor,
    Double strokeWidth,
    String labelField,
    String labelColor) {}
