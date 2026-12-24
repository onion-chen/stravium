package com.gis.console.entity.gis.vo;

import java.util.List;

/** GIS 逻辑文件夹树响应（附带总数与未分类数量）。 */
public record GisFolderTreeResponse(
    String scope, long totalCount, long uncategorizedCount, List<GisFolderTreeNodeView> tree) {}
