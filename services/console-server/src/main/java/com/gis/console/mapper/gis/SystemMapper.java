package com.gis.console.mapper.gis;

import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

/** 系统探针查询。 */
@Mapper
public interface SystemMapper {

  @Select("SELECT postgis_version()")
  String postgisVersion();
}
