package com.gis.console.mapper.gis;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.gis.console.entity.gis.GisFolder;
import java.util.List;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

/** GIS 逻辑文件夹 Mapper（提供按文件夹分组统计数据集与图层数量的查询）。 */
public interface GisFolderMapper extends BaseMapper<GisFolder> {

  /** 文件夹下资源数量统计行（folderId 为 null 表示根目录/未分类）。 */
  record FolderCountRow(Long folderId, long cnt) {}

  @Select(
      "SELECT folder_id AS folderId, COUNT(*)::bigint AS cnt "
          + "FROM gis_core.gis_datasets "
          + "WHERE tenant_id = #{tenantId} "
          + "GROUP BY folder_id")
  List<FolderCountRow> countDatasetsByFolder(@Param("tenantId") Long tenantId);

  @Select(
      "SELECT folder_id AS folderId, COUNT(*)::bigint AS cnt "
          + "FROM gis_core.gis_layers "
          + "WHERE tenant_id = #{tenantId} "
          + "GROUP BY folder_id")
  List<FolderCountRow> countLayersByFolder(@Param("tenantId") Long tenantId);
}
