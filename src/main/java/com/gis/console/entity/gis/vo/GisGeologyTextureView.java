package com.gis.console.entity.gis.vo;

import java.time.OffsetDateTime;

/** 地质岩性贴图素材视图。 */
public record GisGeologyTextureView(
    Long id,
    Long tenantId,
    String code,
    String name,
    String lithologyCode,
    Boolean isBuiltin,
    String textureType,
    String objectKey,
    String previewUrl,
    String svgPattern,
    Double defaultUvScale,
    OffsetDateTime createdAt) {}
