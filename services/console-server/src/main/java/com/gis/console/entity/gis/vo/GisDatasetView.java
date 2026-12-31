package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** GIS 数据集管理视图。 */
public record GisDatasetView(
    Long id,
    Long tenantId,
    Long folderId,
    String folderName,
    Long sourceDatasetId,
    String name,
    String category,
    String rawKey,
    Long fileSizeBytes,
    String artifactKey,
    String tableName,
    Integer srid,
    String crsName,
    Double[] bbox,
    Double centerLng,
    Double centerLat,
    Double centerAlt,
    String metaJson,
    String status,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
