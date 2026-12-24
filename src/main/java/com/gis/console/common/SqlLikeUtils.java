package com.gis.console.common;

/** SQL LIKE/ILIKE 模式转义工具，配合 {@code ESCAPE '\'} 使用。 */
public final class SqlLikeUtils {

  private SqlLikeUtils() {}

  /** 转义反斜杠、百分号与下划线；null 原样返回。 */
  public static String escape(String value) {
    if (value == null) {
      return null;
    }
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_");
  }
}
