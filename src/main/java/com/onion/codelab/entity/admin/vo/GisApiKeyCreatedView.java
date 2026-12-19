package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** API Key 创建响应（plainKey 仅在创建时返回一次）。 */
public record GisApiKeyCreatedView(
    Long id,
    String name,
    String keyPrefix,
    String plainKey,
    String scopes,
    OffsetDateTime expiresAt,
    OffsetDateTime createdAt) {}
