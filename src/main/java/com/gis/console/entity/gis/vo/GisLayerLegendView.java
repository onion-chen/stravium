package com.gis.console.entity.gis.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/** 图层自动图例视图（由控制面基于图层样式配置生成，可直接用于地图图例展示）。 */
@Schema(description = "图层自动图例视图")
public record GisLayerLegendView(
    @Schema(description = "图层 ID") Long layerId,
    @Schema(description = "图层唯一标识 slug") String slug,
    @Schema(description = "图层显示名称") String name,
    @Schema(description = "当前样式版本号") Integer styleVersion,
    @Schema(
            description =
                "渲染方式：single 单一符号、categorized 分类渲染、graduated 分级渲染、rule_based 规则渲染、raster 栅格伪彩色")
        String renderMode,
    @Schema(description = "分类、分级或规则使用的属性字段名（单一符号为空）") String field,
    @Schema(description = "图例项列表") List<LegendItem> items) {

  /** 单个图例项。 */
  @Schema(description = "单个图例项")
  public record LegendItem(
      @Schema(description = "图例显示名称") String label,
      @Schema(description = "几何或色块提示类型：polygon、line、point、raster") String geometryHint,
      @Schema(description = "填充颜色") String fillColor,
      @Schema(description = "填充不透明度") Double fillOpacity,
      @Schema(description = "描边或线条颜色") String strokeColor,
      @Schema(description = "描边或线条宽度") Double strokeWidth,
      @Schema(description = "线型") String dashStyle,
      @Schema(description = "点符号形状") String pointShape,
      @Schema(description = "点符号大小") Double pointSize,
      @Schema(description = "面填充图案") String fillPattern,
      @Schema(description = "分级下界（仅 graduated）") Double min,
      @Schema(description = "分级上界（仅 graduated）") Double max) {}
}
