package com.gis.console.entity.gis.dto;

import java.util.List;

/** 地质配色与贴图方案单条匹配规则。 */
public record GisGeologySchemeRule(
    String stratumCode,
    String lithologyCode,
    List<String> matchKeywords,
    String fillMode,
    String color,
    Long textureId,
    Double uvScale,
    Double opacity,
    Double roughness) {}
