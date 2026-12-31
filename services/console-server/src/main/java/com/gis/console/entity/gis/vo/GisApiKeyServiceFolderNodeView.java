package com.gis.console.entity.gis.vo;

import java.util.List;

/** API Key 授权树中的逻辑文件夹节点视图（包含直属服务与子文件夹）。 */
public record GisApiKeyServiceFolderNodeView(
    Long id,
    Long parentId,
    String name,
    String path,
    Integer depth,
    Integer sortOrder,
    List<GisApiKeyServiceItemView> layers,
    List<GisApiKeyServiceFolderNodeView> children) {}
