package com.gis.console.mapper.gis;

import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

/**
 * 矢量空间表字段统计 Mapper。
 *
 * <p>调用方必须先通过正则校验并用 {@link #findColumnDataType} 确认列真实存在； 表名严格由整型 {@code dataset_id} 推导（{@code
 * gis_data.layer_{id}}），列名严格限定为合法标识符，值参数一律使用 {@code #{}} 绑定。
 */
public interface GisVectorStatsMapper {

  @Select(
      "SELECT data_type FROM information_schema.columns "
          + "WHERE table_schema = 'gis_data' AND table_name = #{tableName} "
          + "AND column_name = #{columnName} LIMIT 1")
  String findColumnDataType(
      @Param("tableName") String tableName, @Param("columnName") String columnName);

  @Select(
      "SELECT COUNT(*)::bigint AS total_count, "
          + "COUNT(*) FILTER (WHERE \"${column}\" IS NULL)::bigint AS null_count, "
          + "COUNT(DISTINCT \"${column}\")::bigint AS distinct_count "
          + "FROM ${qualifiedTable}")
  FieldSummaryRow selectFieldSummary(
      @Param("qualifiedTable") String qualifiedTable, @Param("column") String column);

  @Select(
      "SELECT \"${column}\"::text AS val, COUNT(*)::bigint AS cnt "
          + "FROM ${qualifiedTable} "
          + "WHERE \"${column}\" IS NOT NULL "
          + "GROUP BY \"${column}\" "
          + "ORDER BY cnt DESC, val ASC "
          + "LIMIT #{limit}")
  java.util.List<DistinctValueRow> selectDistinctValues(
      @Param("qualifiedTable") String qualifiedTable,
      @Param("column") String column,
      @Param("limit") int limit);

  @Select(
      "SELECT MIN((\"${column}\")::double precision) AS min_val, "
          + "MAX((\"${column}\")::double precision) AS max_val, "
          + "AVG((\"${column}\")::double precision) AS avg_val, "
          + "percentile_disc(string_to_array(#{fractionsCsv}, ',')::double precision[]) "
          + "WITHIN GROUP (ORDER BY (\"${column}\")::double precision)::text AS quantiles_text "
          + "FROM ${qualifiedTable} "
          + "WHERE \"${column}\" IS NOT NULL")
  NumericStatsRow selectNumericStats(
      @Param("qualifiedTable") String qualifiedTable,
      @Param("column") String column,
      @Param("fractionsCsv") String fractionsCsv);

  /** 字段基础汇总行。 */
  record FieldSummaryRow(long totalCount, long nullCount, long distinctCount) {}

  /** 字段唯一值频次行。 */
  record DistinctValueRow(String val, long cnt) {}

  /** 数值字段统计行。 */
  record NumericStatsRow(Double minVal, Double maxVal, Double avgVal, String quantilesText) {}
}
