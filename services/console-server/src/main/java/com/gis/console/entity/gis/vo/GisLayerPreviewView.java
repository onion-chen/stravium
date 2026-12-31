package com.gis.console.entity.gis.vo;

import java.util.List;

/** 管理端图层预览视图（覆盖全部已启用的公开与私有图层）。 */
public record GisLayerPreviewView(
    Long id,
    Long datasetId,
    String slug,
    String name,
    String category,
    String serviceType,
    String serviceVersion,
    String visibility,
    Boolean enabled,
    Double[] bbox,
    Double centerLng,
    Double centerLat,
    Double centerAlt,
    Integer styleVersion,
    String styleJson,
    Integer minZoom,
    Integer maxZoom,
    String serviceUrl,
    List<String> supportedEngines,
    Long folderId,
    String folderName) {}
