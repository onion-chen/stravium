package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** 管理端 GIS 数据集视图。 */
public record GisDatasetView(
    Long id,
    Long tenantId,
    String name,
    String dataType,
    String rawKey,
    String cogKey,
    String tableName,
    Integer srid,
    Double[] bbox,
    String metaJson,
    String status,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
