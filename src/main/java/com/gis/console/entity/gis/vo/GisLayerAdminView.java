package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;
import java.util.List;

/** GIS 图层管理视图。 */
public record GisLayerAdminView(
    Long id,
    Long tenantId,
    Long folderId,
    String folderName,
    Long datasetId,
    String slug,
    String name,
    String serviceType,
    String serviceVersion,
    String styleKey,
    String styleJson,
    Integer styleVersion,
    String visibility,
    Integer minZoom,
    Integer maxZoom,
    Boolean enabled,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt,
    List<String> supportedEngines) {}
