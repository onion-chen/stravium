package com.onion.codelab.mapper.open;

import com.onion.codelab.entity.open.vo.LocationItem;
import java.util.List;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

@Mapper
/** 足迹点读模型数据访问：空间范围过滤（ST_Intersects + ST_MakeEnvelope）在 Mapper.xml 中实现。 */
public interface LocationReadMapper {

  /**
   * 查询已发布文章的足迹点。
   *
   * @param minLng 最小经度，与其余三个参数同时为空时返回全部
   * @param minLat 最小纬度
   * @param maxLng 最大经度
   * @param maxLat 最大纬度
   */
  List<LocationItem> selectPublishedLocations(
      @Param("minLng") Double minLng,
      @Param("minLat") Double minLat,
      @Param("maxLng") Double maxLng,
      @Param("maxLat") Double maxLat);
}
