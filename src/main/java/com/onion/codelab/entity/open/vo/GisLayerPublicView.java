package com.onion.codelab.entity.open.vo;

/** 公开 GIS 图层目录视图。 */
public record GisLayerPublicView(
    Long id,
    String slug,
    String name,
    String dataType,
    Double[] bbox,
    Integer styleVersion,
    Integer minZoom,
    Integer maxZoom,
    String tileUrlTemplate,
    String wmsUrl) {}
