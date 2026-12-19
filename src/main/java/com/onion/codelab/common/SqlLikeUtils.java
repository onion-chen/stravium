package com.onion.codelab.common;

/** SQL LIKE/ILIKE 模式转义工具，配合 {@code ESCAPE '\'} 使用。 */
public final class SqlLikeUtils {

  private SqlLikeUtils() {}

  /** 将用户输入的关键词中的反斜杠、百分号与下划线转义为字面量字符；null 原样返回。 */
  public static String escape(String value) {
    if (value == null) {
      return null;
    }
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_");
  }
}
