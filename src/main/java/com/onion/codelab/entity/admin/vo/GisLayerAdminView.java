package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** 管理端 GIS 发布图层视图。 */
public record GisLayerAdminView(
    Long id,
    Long tenantId,
    Long datasetId,
    String slug,
    String name,
    String styleKey,
    Integer styleVersion,
    String visibility,
    Integer minZoom,
    Integer maxZoom,
    Boolean enabled,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
