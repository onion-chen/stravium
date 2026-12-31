package com.gis.console.entity.gis.vo;

import java.util.List;

/** API Key 授权勾选所需的服务目录树响应。 */
public record GisApiKeyServiceTreeResponse(
    int totalLayerCount,
    List<GisApiKeyServiceFolderNodeView> folders,
    List<GisApiKeyServiceItemView> uncategorizedLayers) {}
