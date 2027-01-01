package com.gis.console.entity.gis.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/** 三维白模（3D Tiles）图层样式配置（落库 gis_layers.style_json，跳过 Mapnik XML 生成）。 */
@Schema(description = "三维白模样式配置")
public record GisWhiteModelStyleConfig(
    @Schema(description = "着色模式：solid 单色或 height_ramp 按高度色带") String colorMode,
    @Schema(description = "单色模式填充颜色，十六进制如 #E2E8F0") String solidColor,
    @Schema(description = "用于按高度着色的属性字段名") String heightField,
    @Schema(description = "高度换算倍率，默认为 1.0") Double heightScale,
    @Schema(description = "色带标识，如 viridis、blue、green_yellow_red") String colorRamp,
    @Schema(description = "是否反转色带方向") Boolean reverseRamp,
    @Schema(description = "高度颜色分段断点列表（按高度严格递增）") List<HeightStop> stops,
    @Schema(description = "高度缺失或非数值时的兜底颜色，十六进制如 #CBD5E1") String defaultColor,
    @Schema(description = "不透明度，范围 0.05–1.0") Double opacity) {

  /** 单个高度颜色断点。 */
  @Schema(description = "高度颜色断点")
  public record HeightStop(
      @Schema(description = "高度阈值（单位：米）") Double height,
      @Schema(description = "该高度对应的十六进制颜色，如 #3B82F6") String color) {}
}
