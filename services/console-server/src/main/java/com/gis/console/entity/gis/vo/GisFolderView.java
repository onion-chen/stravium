package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** GIS 逻辑文件夹视图。 */
public record GisFolderView(
    Long id,
    Long tenantId,
    String scope,
    Long parentId,
    String name,
    String path,
    Integer depth,
    Integer sortOrder,
    long itemCount,
    long totalItemCount,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
