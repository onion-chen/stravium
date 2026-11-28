package com.onion.codelab.mybatis;

import java.sql.Array;
import java.sql.CallableStatement;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import org.apache.ibatis.type.BaseTypeHandler;
import org.apache.ibatis.type.JdbcType;
import org.apache.ibatis.type.MappedJdbcTypes;
import org.apache.ibatis.type.MappedTypes;

/**
 * PostgreSQL 文本数组类型处理器：负责 projects.tech_stack（text[]）与 String[] 之间的互转。
 *
 * <p>MyBatis 默认没有 String[] 的类型处理器，若缺省会把 java.sql.Array 直接赋给 String[] 属性而导致映射失败。
 */
@MappedTypes(String[].class)
@MappedJdbcTypes(JdbcType.ARRAY)
public class StringArrayTypeHandler extends BaseTypeHandler<String[]> {

  @Override
  public void setNonNullParameter(
      PreparedStatement ps, int i, String[] parameter, JdbcType jdbcType) throws SQLException {
    // 以 text[] 类型写入，避免驱动按 varchar[] 处理导致类型不匹配
    ps.setArray(i, ps.getConnection().createArrayOf("text", parameter));
  }

  @Override
  public String[] getNullableResult(ResultSet rs, String columnName) throws SQLException {
    return toArray(rs.getArray(columnName));
  }

  @Override
  public String[] getNullableResult(ResultSet rs, int columnIndex) throws SQLException {
    return toArray(rs.getArray(columnIndex));
  }

  @Override
  public String[] getNullableResult(CallableStatement cs, int columnIndex) throws SQLException {
    return toArray(cs.getArray(columnIndex));
  }

  /** 从 JDBC 数组读取为字符串数组，读取后及时释放数组资源。 */
  private static String[] toArray(Array array) throws SQLException {
    if (array == null) {
      return null;
    }
    try {
      Object raw = array.getArray();
      if (raw instanceof String[] values) {
        return values;
      }
      return null;
    } finally {
      array.free();
    }
  }
}
