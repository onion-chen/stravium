package com.gis.console.mapper.gis;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.gis.console.entity.gis.GisServiceFolder;
import java.util.List;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

/** GIS 服务（图层）逻辑文件夹 Mapper（gis_core.gis_service_folders）。 */
public interface GisServiceFolderMapper extends BaseMapper<GisServiceFolder> {

  /** 文件夹下服务（图层）数量统计行（folderId 为 null 表示根目录/未分类）。 */
  record FolderCountRow(Long folderId, long cnt) {}

  @Select(
      "SELECT folder_id AS folderId, COUNT(*)::bigint AS cnt "
          + "FROM gis_core.gis_layers "
          + "WHERE tenant_id = #{tenantId} "
          + "GROUP BY folder_id")
  List<FolderCountRow> countLayersByFolder(@Param("tenantId") Long tenantId);
}
