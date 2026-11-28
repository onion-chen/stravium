package com.onion.codelab.mapper;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

@Mapper
public interface SystemMapper {

  @Select("SELECT postgis_version()")
  String postgisVersion();

  @Select("SELECT ST_AsText(geom) FROM post_locations WHERE post_id = #{postId}")
  String locationWkt(@Param("postId") Long postId);
}
