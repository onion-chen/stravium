package com.gis.console.entity.gis.vo;

import java.util.List;

/** 公开图层与 3D 服务目录视图。 */
public record GisLayerPublicView(
    Long id,
    String slug,
    String name,
    String category,
    String serviceType,
    String serviceVersion,
    Double[] bbox,
    Double centerLng,
    Double centerLat,
    Double centerAlt,
    Integer styleVersion,
    Integer minZoom,
    Integer maxZoom,
    String serviceUrl,
    List<String> supportedEngines,
    Long folderId,
    String folderName) {}
