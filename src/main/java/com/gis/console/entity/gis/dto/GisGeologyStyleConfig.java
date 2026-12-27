package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.Map;

/** 地质模型图层样式配置（落库 gis_layers.style_json，跳过 Mapnik XML 生成）。 */
@Schema(description = "地质模型样式配置")
public record GisGeologyStyleConfig(
    @Schema(description = "引用的地质配色方案 ID") Long schemeId,
    @Schema(description = "展示模式，如 solid 实体或 exploded 分层展开") String displayMode,
    @Schema(description = "垂向夸大系数") Double verticalExaggeration,
    @Schema(description = "按地层编码设置的独立覆盖样式") Map<String, LayerOverride> layerOverrides) {

  /** 单地层渲染覆盖项。 */
  @Schema(description = "单地层样式覆盖项")
  public record LayerOverride(
      @Schema(description = "填充模式，如 color 纯色或 texture 贴图") String fillMode,
      @Schema(description = "覆盖填充颜色，十六进制如 #C2B280") String color,
      @Schema(description = "覆盖的岩性贴图 ID") Long textureId,
      @Schema(description = "贴图平铺缩放比例") Double uvScale,
      @Schema(description = "不透明度，范围 0–1") Double opacity,
      @Schema(description = "该地层是否可见") Boolean visible) {}
}
