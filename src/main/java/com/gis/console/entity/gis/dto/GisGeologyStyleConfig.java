package com.gis.console.entity.gis.dto;

import java.util.Map;

/** 地质模型图层样式配置（落库 gis_layers.style_json，跳过 Mapnik XML 生成）。 */
public record GisGeologyStyleConfig(
    Long schemeId,
    String displayMode,
    Double verticalExaggeration,
    Map<String, LayerOverride> layerOverrides) {

  /** 单地层渲染覆盖项。 */
  public record LayerOverride(
      String fillMode,
      String color,
      Long textureId,
      Double uvScale,
      Double opacity,
      Boolean visible) {}
}
