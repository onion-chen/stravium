package com.gis.console.service.gis;

import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import java.util.Collection;
import java.util.List;
import java.util.Map;

/** GIS 逻辑文件夹管理服务接口（底层已物理拆分为数据集目录表与服务目录表，对外按 scope 路由）。 */
public interface GisFolderService {

  GisFolderTreeResponse getTree(String scope);

  GisFolderView create(GisFolderCreateRequest request);

  GisFolderView update(Long id, GisFolderUpdateRequest request);

  /** 更新指定作用域下的逻辑文件夹（scope 为空时自动在两张目录表中定位）。 */
  GisFolderView update(Long id, String scope, GisFolderUpdateRequest request);

  void delete(Long id);

  /** 删除指定作用域下的空逻辑文件夹（scope 为空时自动在两张目录表中定位）。 */
  void delete(Long id, String scope);

  /** 校验并返回规范化后的 folderId（null 或 0 返回 null，表示根目录/未分类）。 */
  Long validateFolderId(Long folderId, String expectedScope);

  /** 校验目标目录存在且 scope 匹配，并返回该目录及其全部子目录 ID 列表。 */
  List<Long> resolveSubtreeFolderIds(Long folderId, String expectedScope);

  /** 批量解析文件夹 ID 到名称的映射，避免 N+1 查询。 */
  Map<Long, String> resolveFolderNames(Collection<Long> folderIds);

  /** 按作用域批量解析文件夹 ID 到名称的映射。 */
  Map<Long, String> resolveFolderNames(Collection<Long> folderIds, String scope);

  /** 按租户与作用域列出全部逻辑文件夹（按 sort_order、id 升序）。 */
  List<GisFolder> listFolders(Long tenantId, String scope);
}
