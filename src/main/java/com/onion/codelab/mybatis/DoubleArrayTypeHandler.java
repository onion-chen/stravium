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
 * PostgreSQL float8[]（double precision[]）类型处理器：用于 {@code gis_datasets.bbox} 与 {@code Double[]} 互转。
 */
@MappedTypes(Double[].class)
@MappedJdbcTypes(JdbcType.ARRAY)
public class DoubleArrayTypeHandler extends BaseTypeHandler<Double[]> {

  @Override
  public void setNonNullParameter(
      PreparedStatement ps, int i, Double[] parameter, JdbcType jdbcType) throws SQLException {
    ps.setArray(i, ps.getConnection().createArrayOf("float8", parameter));
  }

  @Override
  public Double[] getNullableResult(ResultSet rs, String columnName) throws SQLException {
    return toArray(rs.getArray(columnName));
  }

  @Override
  public Double[] getNullableResult(ResultSet rs, int columnIndex) throws SQLException {
    return toArray(rs.getArray(columnIndex));
  }

  @Override
  public Double[] getNullableResult(CallableStatement cs, int columnIndex) throws SQLException {
    return toArray(cs.getArray(columnIndex));
  }

  private static Double[] toArray(Array array) throws SQLException {
    if (array == null) {
      return null;
    }
    try {
      Object raw = array.getArray();
      if (raw instanceof Double[] values) {
        return values;
      }
      if (raw instanceof double[] primitives) {
        Double[] boxed = new Double[primitives.length];
        for (int i = 0; i < primitives.length; i++) {
          boxed[i] = primitives[i];
        }
        return boxed;
      }
      return null;
    } finally {
      array.free();
    }
  }
}
