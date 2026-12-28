package com.gis.console.entity.gis.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import java.util.List;

/** 矢量数据集字段值统计结果（用于支撑分类渲染与分级渲染自动生成）。 */
@Schema(description = "矢量数据集字段值统计结果")
public record GisDatasetFieldStatsView(
    @Schema(description = "数据集 ID") Long datasetId,
    @Schema(description = "字段名称") String field,
    @Schema(description = "归类后的字段类型：string 文本、number 数值、boolean 布尔") String dataType,
    @Schema(description = "要素总数") long totalCount,
    @Schema(description = "空值要素数") long nullCount,
    @Schema(description = "非空唯一值总数") long distinctCount,
    @Schema(description = "唯一值列表是否因数量上限被截断") boolean truncated,
    @Schema(description = "按出现频次降序排列的唯一值统计（分类渲染使用）") List<CategoryValueCount> distinctValues,
    @Schema(description = "数值字段最小值") Double min,
    @Schema(description = "数值字段最大值") Double max,
    @Schema(description = "数值字段平均值") Double avg,
    @Schema(description = "等间距分级断点列表（长度为分级数 + 1）") List<Double> equalIntervalBreaks,
    @Schema(description = "分位数分级断点列表（长度为分级数 + 1）") List<Double> quantileBreaks) {

  /** 单个唯一值的出现频次。 */
  @Schema(description = "唯一值与对应要素数量")
  public record CategoryValueCount(
      @Schema(description = "字段取值（字符串、数字或布尔值）") Object value,
      @Schema(description = "匹配该取值的要素数量") long count) {}
}
