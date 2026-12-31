package com.gis.console.entity.gis.vo;

import com.gis.console.entity.gis.dto.GisGeologySchemeRule;
import java.time.OffsetDateTime;
import java.util.List;

/** 地质配色与贴图方案视图。 */
public record GisGeologySchemeView(
    Long id,
    Long tenantId,
    String name,
    String description,
    Boolean isBuiltin,
    Boolean isDefault,
    List<GisGeologySchemeRule> rules,
    OffsetDateTime createdAt,
    OffsetDateTime updatedAt) {}
