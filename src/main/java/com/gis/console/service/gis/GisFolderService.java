package com.gis.console.service.gis;

import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import java.util.Collection;
import java.util.List;
import java.util.Map;

/** GIS 逻辑文件夹管理服务接口（数据集与图层共用一套目录体系，按 scope 隔离）。 */
public interface GisFolderService {

  GisFolderTreeResponse getTree(String scope);

  GisFolderView create(GisFolderCreateRequest request);

  GisFolderView update(Long id, GisFolderUpdateRequest request);

  void delete(Long id);

  /** 校验并返回规范化后的 folderId（null 或 0 返回 null，表示根目录/未分类）。 */
  Long validateFolderId(Long folderId, String expectedScope);

  /** 校验目标目录存在且 scope 匹配，并返回该目录及其全部子目录 ID 列表。 */
  List<Long> resolveSubtreeFolderIds(Long folderId, String expectedScope);

  /** 批量解析文件夹 ID 到名称的映射，避免 N+1 查询。 */
  Map<Long, String> resolveFolderNames(Collection<Long> folderIds);

  /** 按租户与作用域列出全部逻辑文件夹（按 sort_order、id 升序）。 */
  List<GisFolder> listFolders(Long tenantId, String scope);
}
