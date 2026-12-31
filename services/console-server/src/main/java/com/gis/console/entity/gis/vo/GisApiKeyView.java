package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;
import java.util.List;

/** API Key 列表与详情视图（不含明文与哈希）。 */
public record GisApiKeyView(
    Long id,
    String name,
    String keyPrefix,
    String scopes,
    OffsetDateTime expiresAt,
    Boolean revoked,
    Boolean allLayers,
    List<Long> layerIds,
    List<Long> folderIds,
    int authorizedLayerCount,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
