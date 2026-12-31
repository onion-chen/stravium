package com.gis.console.entity.gis.vo;

import java.util.List;

/** API Key 数据服务目录分页响应（支持 tree 目录树模式与 flat 平铺列表模式）。 */
public record GisCatalogResponse(
    String mode,
    long page,
    long size,
    long maxSize,
    long total,
    boolean hasMore,
    List<GisLayerPublicView> services,
    List<GisCatalogFolderNodeView> folders,
    List<GisLayerPublicView> uncategorizedServices) {}
