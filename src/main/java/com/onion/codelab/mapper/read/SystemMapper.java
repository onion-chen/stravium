package com.onion.codelab.mapper.read;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

@Mapper
/** 系统/空间查询：以 MyBatis 注解方式执行 PostGIS 相关只读查询。 */
public interface SystemMapper {

  @Select("SELECT postgis_version()")
  String postgisVersion();

  @Select("SELECT ST_AsText(geom) FROM post_locations WHERE post_id = #{postId}")
  String locationWkt(@Param("postId") Long postId);
}
