package com.onion.codelab.entity.admin.vo;

import java.time.OffsetDateTime;

/** 管理端 API Key 列表视图（不含明文与哈希）。 */
public record GisApiKeyView(
    Long id,
    String name,
    String keyPrefix,
    String scopes,
    OffsetDateTime expiresAt,
    Boolean revoked,
    OffsetDateTime createdAt) {}
