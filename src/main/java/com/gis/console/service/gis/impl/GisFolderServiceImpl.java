package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeNodeView;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisFolderMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.service.gis.GisFolderService;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** GIS 逻辑文件夹管理实现：物化路径维护、环路/深度校验、仅允许删除空目录。 */
@Service
public class GisFolderServiceImpl implements GisFolderService {

  public static final int MAX_DEPTH = 8;
  private static final long DEFAULT_TENANT_ID = 0L;
  private static final Set<String> ALLOWED_SCOPES = Set.of("dataset", "layer");

  private final GisFolderMapper folderMapper;
  private final GisDatasetMapper datasetMapper;
  private final GisLayerMapper layerMapper;

  public GisFolderServiceImpl(
      GisFolderMapper folderMapper, GisDatasetMapper datasetMapper, GisLayerMapper layerMapper) {
    this.folderMapper = folderMapper;
    this.datasetMapper = datasetMapper;
    this.layerMapper = layerMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public GisFolderTreeResponse getTree(String scope) {
    String safeScope = normalizeScope(scope);
    List<GisFolder> folders =
        folderMapper.selectList(
            new LambdaQueryWrapper<GisFolder>()
                .eq(GisFolder::getTenantId, DEFAULT_TENANT_ID)
                .eq(GisFolder::getScope, safeScope)
                .orderByAsc(GisFolder::getSortOrder)
                .orderByAsc(GisFolder::getId));

    List<GisFolderMapper.FolderCountRow> rows =
        "dataset".equals(safeScope)
            ? folderMapper.countDatasetsByFolder(DEFAULT_TENANT_ID)
            : folderMapper.countLayersByFolder(DEFAULT_TENANT_ID);

    Map<Long, Long> directCounts = new HashMap<>();
    long uncategorizedCount = 0L;
    long totalCount = 0L;
    if (rows != null) {
      for (GisFolderMapper.FolderCountRow row : rows) {
        if (row == null) {
          continue;
        }
        totalCount += row.cnt();
        if (row.folderId() == null) {
          uncategorizedCount += row.cnt();
        } else {
          directCounts.merge(row.folderId(), row.cnt(), Long::sum);
        }
      }
    }

    Map<Long, List<GisFolder>> childrenByParent = new HashMap<>();
    List<GisFolder> roots = new ArrayList<>();
    Set<Long> existingIds = folders.stream().map(GisFolder::getId).collect(Collectors.toSet());
    for (GisFolder folder : folders) {
      Long parentId = folder.getParentId();
      if (parentId == null || !existingIds.contains(parentId)) {
        roots.add(folder);
      } else {
        childrenByParent.computeIfAbsent(parentId, k -> new ArrayList<>()).add(folder);
      }
    }

    List<GisFolderTreeNodeView> tree =
        roots.stream().map(root -> buildTreeNode(root, childrenByParent, directCounts)).toList();
    return new GisFolderTreeResponse(safeScope, totalCount, uncategorizedCount, tree);
  }

  private GisFolderTreeNodeView buildTreeNode(
      GisFolder folder, Map<Long, List<GisFolder>> childrenByParent, Map<Long, Long> directCounts) {
    List<GisFolder> rawChildren = childrenByParent.getOrDefault(folder.getId(), List.of());
    List<GisFolderTreeNodeView> children =
        rawChildren.stream()
            .map(child -> buildTreeNode(child, childrenByParent, directCounts))
            .toList();
    long itemCount = directCounts.getOrDefault(folder.getId(), 0L);
    long totalItemCount = itemCount;
    for (GisFolderTreeNodeView child : children) {
      totalItemCount += child.totalItemCount();
    }
    return new GisFolderTreeNodeView(
        folder.getId(),
        folder.getTenantId(),
        folder.getScope(),
        folder.getParentId(),
        folder.getName(),
        folder.getPath(),
        folder.getDepth(),
        folder.getSortOrder(),
        itemCount,
        totalItemCount,
        folder.getCreatedAt(),
        folder.getUpdatedAt(),
        children);
  }

  @Override
  @Transactional
  public GisFolderView create(GisFolderCreateRequest request) {
    String safeScope = normalizeScope(request.scope());
    String safeName = normalizeName(request.name());
    int sortOrder = request.sortOrder() == null ? 0 : request.sortOrder();

    GisFolder parent = null;
    Long normalizedParentId = null;
    int depth = 1;
    if (request.parentId() != null && request.parentId() > 0L) {
      parent = requireFolderWithScope(request.parentId(), safeScope);
      normalizedParentId = parent.getId();
      depth = parent.getDepth() + 1;
      if (depth > MAX_DEPTH) {
        throw new BizException(ErrorCode.VALIDATION, "文件夹层级深度不能超过 " + MAX_DEPTH + " 层");
      }
    }

    ensureSiblingNameAvailable(DEFAULT_TENANT_ID, safeScope, normalizedParentId, safeName, null);

    OffsetDateTime now = OffsetDateTime.now();
    GisFolder folder = new GisFolder();
    folder.setTenantId(DEFAULT_TENANT_ID);
    folder.setScope(safeScope);
    folder.setParentId(normalizedParentId);
    folder.setName(safeName);
    folder.setPath("/");
    folder.setDepth(depth);
    folder.setSortOrder(sortOrder);
    folder.setCreatedAt(now);
    folder.setUpdatedAt(now);
    folderMapper.insert(folder);

    String materializedPath = (parent == null ? "/" : parent.getPath()) + folder.getId() + "/";
    folder.setPath(materializedPath);
    folderMapper.update(
        null,
        new LambdaUpdateWrapper<GisFolder>()
            .eq(GisFolder::getId, folder.getId())
            .set(GisFolder::getPath, materializedPath)
            .set(GisFolder::getUpdatedAt, now));
    return toView(folder, 0L, 0L);
  }

  @Override
  @Transactional
  public GisFolderView update(Long id, GisFolderUpdateRequest request) {
    GisFolder folder = requireFolder(id);
    String newName = request.name() != null ? normalizeName(request.name()) : folder.getName();
    int newSortOrder = request.sortOrder() != null ? request.sortOrder() : folder.getSortOrder();

    boolean moveToRoot =
        Boolean.TRUE.equals(request.moveToRoot()) || Long.valueOf(0L).equals(request.parentId());
    Long newParentId;
    if (moveToRoot) {
      newParentId = null;
    } else if (request.parentId() != null && request.parentId() > 0L) {
      newParentId = request.parentId();
    } else {
      newParentId = folder.getParentId();
    }

    boolean parentChanged = !Objects.equals(folder.getParentId(), newParentId);
    String oldPath = folder.getPath();
    int oldDepth = folder.getDepth();
    String newPath = oldPath;
    int newDepth = oldDepth;
    List<GisFolder> descendants = List.of();

    if (parentChanged) {
      GisFolder targetParent = null;
      if (newParentId != null) {
        if (Objects.equals(newParentId, id)) {
          throw new BizException(ErrorCode.VALIDATION, "不能将文件夹移动到自身下");
        }
        targetParent = requireFolderWithScope(newParentId, folder.getScope());
        if (targetParent.getPath() != null && targetParent.getPath().startsWith(oldPath)) {
          throw new BizException(ErrorCode.VALIDATION, "不能将文件夹移动到其子文件夹下");
        }
        newDepth = targetParent.getDepth() + 1;
        newPath = targetParent.getPath() + id + "/";
      } else {
        newDepth = 1;
        newPath = "/" + id + "/";
      }

      descendants =
          folderMapper.selectList(
              new LambdaQueryWrapper<GisFolder>()
                  .eq(GisFolder::getTenantId, folder.getTenantId())
                  .eq(GisFolder::getScope, folder.getScope())
                  .likeRight(GisFolder::getPath, oldPath)
                  .ne(GisFolder::getId, id));
      int maxSubtreeOffset = 0;
      for (GisFolder desc : descendants) {
        int offset = desc.getDepth() - oldDepth;
        if (offset > maxSubtreeOffset) {
          maxSubtreeOffset = offset;
        }
      }
      if (newDepth + maxSubtreeOffset > MAX_DEPTH) {
        throw new BizException(ErrorCode.VALIDATION, "移动后子树深度将超过上限 " + MAX_DEPTH + " 层");
      }
    }

    ensureSiblingNameAvailable(folder.getTenantId(), folder.getScope(), newParentId, newName, id);

    OffsetDateTime now = OffsetDateTime.now();
    folderMapper.update(
        null,
        new LambdaUpdateWrapper<GisFolder>()
            .eq(GisFolder::getId, id)
            .set(GisFolder::getName, newName)
            .set(GisFolder::getParentId, newParentId)
            .set(GisFolder::getPath, newPath)
            .set(GisFolder::getDepth, newDepth)
            .set(GisFolder::getSortOrder, newSortOrder)
            .set(GisFolder::getUpdatedAt, now));

    if (parentChanged && !descendants.isEmpty()) {
      int depthDelta = newDepth - oldDepth;
      for (GisFolder desc : descendants) {
        String updatedDescPath = newPath + desc.getPath().substring(oldPath.length());
        int updatedDescDepth = desc.getDepth() + depthDelta;
        folderMapper.update(
            null,
            new LambdaUpdateWrapper<GisFolder>()
                .eq(GisFolder::getId, desc.getId())
                .set(GisFolder::getPath, updatedDescPath)
                .set(GisFolder::getDepth, updatedDescDepth)
                .set(GisFolder::getUpdatedAt, now));
      }
    }

    folder.setName(newName);
    folder.setParentId(newParentId);
    folder.setPath(newPath);
    folder.setDepth(newDepth);
    folder.setSortOrder(newSortOrder);
    folder.setUpdatedAt(now);
    return toView(folder, 0L, 0L);
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisFolder folder = requireFolder(id);
    long childCount =
        folderMapper.selectCount(
            new LambdaQueryWrapper<GisFolder>().eq(GisFolder::getParentId, id));
    if (childCount > 0) {
      throw new BizException(ErrorCode.CONFLICT, "文件夹下存在子文件夹，请先清空或移出后再删除");
    }
    if ("dataset".equals(folder.getScope())) {
      long datasetCount =
          datasetMapper.selectCount(
              new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getFolderId, id));
      if (datasetCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在数据集，请先移出后再删除");
      }
    } else {
      long layerCount =
          layerMapper.selectCount(new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getFolderId, id));
      if (layerCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在图层，请先移出后再删除");
      }
    }
    folderMapper.deleteById(id);
  }

  @Override
  @Transactional(readOnly = true)
  public Long validateFolderId(Long folderId, String expectedScope) {
    if (folderId == null || folderId == 0L) {
      return null;
    }
    String safeScope = normalizeScope(expectedScope);
    GisFolder folder = requireFolderWithScope(folderId, safeScope);
    return folder.getId();
  }

  @Override
  @Transactional(readOnly = true)
  public List<Long> resolveSubtreeFolderIds(Long folderId, String expectedScope) {
    String safeScope = normalizeScope(expectedScope);
    GisFolder folder = requireFolderWithScope(folderId, safeScope);
    List<GisFolder> subtree =
        folderMapper.selectList(
            new LambdaQueryWrapper<GisFolder>()
                .eq(GisFolder::getTenantId, folder.getTenantId())
                .eq(GisFolder::getScope, safeScope)
                .likeRight(GisFolder::getPath, folder.getPath()));
    if (subtree.isEmpty()) {
      return List.of(folder.getId());
    }
    return subtree.stream().map(GisFolder::getId).toList();
  }

  @Override
  @Transactional(readOnly = true)
  public Map<Long, String> resolveFolderNames(Collection<Long> folderIds) {
    if (folderIds == null || folderIds.isEmpty()) {
      return Map.of();
    }
    Set<Long> validIds = folderIds.stream().filter(Objects::nonNull).collect(Collectors.toSet());
    if (validIds.isEmpty()) {
      return Map.of();
    }
    List<GisFolder> folders = folderMapper.selectByIds(validIds);
    if (folders == null || folders.isEmpty()) {
      return Map.of();
    }
    Map<Long, String> result = new HashMap<>();
    for (GisFolder folder : folders) {
      if (folder != null && folder.getId() != null) {
        result.put(folder.getId(), folder.getName());
      }
    }
    return result;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisFolder> listFolders(Long tenantId, String scope) {
    long safeTenantId = tenantId == null ? DEFAULT_TENANT_ID : tenantId;
    String safeScope = normalizeScope(scope);
    List<GisFolder> folders =
        folderMapper.selectList(
            new LambdaQueryWrapper<GisFolder>()
                .eq(GisFolder::getTenantId, safeTenantId)
                .eq(GisFolder::getScope, safeScope)
                .orderByAsc(GisFolder::getSortOrder)
                .orderByAsc(GisFolder::getId));
    return folders == null ? List.of() : folders;
  }

  private GisFolder requireFolder(Long id) {
    GisFolder folder = folderMapper.selectById(id);
    if (folder == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "文件夹不存在");
    }
    return folder;
  }

  private GisFolder requireFolderWithScope(Long id, String expectedScope) {
    GisFolder folder = requireFolder(id);
    if (!Objects.equals(folder.getScope(), expectedScope)) {
      throw new BizException(
          ErrorCode.VALIDATION, "文件夹作用域不匹配，期望 " + expectedScope + "，实际 " + folder.getScope());
    }
    return folder;
  }

  private void ensureSiblingNameAvailable(
      Long tenantId, String scope, Long parentId, String name, Long excludeId) {
    LambdaQueryWrapper<GisFolder> wrapper =
        new LambdaQueryWrapper<GisFolder>()
            .eq(GisFolder::getTenantId, tenantId)
            .eq(GisFolder::getScope, scope)
            .eq(GisFolder::getName, name)
            .ne(excludeId != null, GisFolder::getId, excludeId);
    if (parentId == null) {
      wrapper.isNull(GisFolder::getParentId);
    } else {
      wrapper.eq(GisFolder::getParentId, parentId);
    }
    if (folderMapper.selectCount(wrapper) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "同级目录下已存在同名文件夹：" + name);
    }
  }

  private static String normalizeScope(String scope) {
    if (scope == null || scope.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "scope 不能为空");
    }
    String trimmed = scope.trim();
    if (!ALLOWED_SCOPES.contains(trimmed)) {
      throw new BizException(ErrorCode.VALIDATION, "scope 仅支持 dataset 或 layer");
    }
    return trimmed;
  }

  private static String normalizeName(String name) {
    if (name == null || name.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "文件夹名称不能为空");
    }
    String trimmed = name.trim();
    if (trimmed.length() > 120) {
      throw new BizException(ErrorCode.VALIDATION, "文件夹名称长度不能超过 120");
    }
    if (trimmed.contains("/") || trimmed.contains("\\")) {
      throw new BizException(ErrorCode.VALIDATION, "文件夹名称不能包含路径分隔符 / 或 \\");
    }
    return trimmed;
  }

  private static GisFolderView toView(GisFolder folder, long itemCount, long totalItemCount) {
    return new GisFolderView(
        folder.getId(),
        folder.getTenantId(),
        folder.getScope(),
        folder.getParentId(),
        folder.getName(),
        folder.getPath(),
        folder.getDepth(),
        folder.getSortOrder(),
        itemCount,
        totalItemCount,
        folder.getCreatedAt(),
        folder.getUpdatedAt());
  }
}
