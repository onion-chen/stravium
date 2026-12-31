package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;
import java.util.List;

/** API Key 创建响应（plainKey 仅创建时返回一次）。 */
public record GisApiKeyCreatedView(
    Long id,
    String name,
    String keyPrefix,
    String plainKey,
    String scopes,
    OffsetDateTime expiresAt,
    Boolean allLayers,
    List<Long> layerIds,
    List<Long> folderIds,
    OffsetDateTime createdAt) {}
