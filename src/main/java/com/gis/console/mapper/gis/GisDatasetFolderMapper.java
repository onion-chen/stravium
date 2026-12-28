package com.gis.console.mapper.gis;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.gis.console.entity.gis.GisDatasetFolder;
import java.util.List;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

/** GIS 数据集逻辑文件夹 Mapper（gis_core.gis_dataset_folders）。 */
public interface GisDatasetFolderMapper extends BaseMapper<GisDatasetFolder> {

  /** 文件夹下数据集数量统计行（folderId 为 null 表示根目录/未分类）。 */
  record FolderCountRow(Long folderId, long cnt) {}

  @Select(
      "SELECT folder_id AS folderId, COUNT(*)::bigint AS cnt "
          + "FROM gis_core.gis_datasets "
          + "WHERE tenant_id = #{tenantId} "
          + "GROUP BY folder_id")
  List<FolderCountRow> countDatasetsByFolder(@Param("tenantId") Long tenantId);
}
