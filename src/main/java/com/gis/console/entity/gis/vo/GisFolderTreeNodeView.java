package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;
import java.util.List;

/** GIS 逻辑文件夹树节点视图（含直属数量与含子目录累计数量）。 */
public record GisFolderTreeNodeView(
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
    OffsetDateTime updatedAt,
    List<GisFolderTreeNodeView> children) {}
