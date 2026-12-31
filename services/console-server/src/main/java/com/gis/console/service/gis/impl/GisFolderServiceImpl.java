package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.GisDatasetFolder;
import com.gis.console.entity.gis.GisFolder;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.GisServiceFolder;
import com.gis.console.entity.gis.dto.GisFolderCreateRequest;
import com.gis.console.entity.gis.dto.GisFolderUpdateRequest;
import com.gis.console.entity.gis.vo.GisFolderTreeNodeView;
import com.gis.console.entity.gis.vo.GisFolderTreeResponse;
import com.gis.console.entity.gis.vo.GisFolderView;
import com.gis.console.mapper.gis.GisDatasetFolderMapper;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.mapper.gis.GisServiceFolderMapper;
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

/**
 * GIS 逻辑文件夹管理实现：按作用域路由至独立的 {@code gis_dataset_folders} 与 {@code gis_service_folders} 表，
 * 维护物化路径、环路/深度校验，并仅允许删除空目录。
 */
@Service
public class GisFolderServiceImpl implements GisFolderService {

  public static final int MAX_DEPTH = 8;
  private static final long DEFAULT_TENANT_ID = 0L;
  private static final String SCOPE_DATASET = "dataset";
  private static final String SCOPE_LAYER = "layer";
  private static final Set<String> ALLOWED_SCOPES = Set.of(SCOPE_DATASET, SCOPE_LAYER);

  private final GisDatasetFolderMapper datasetFolderMapper;
  private final GisServiceFolderMapper serviceFolderMapper;
  private final GisDatasetMapper datasetMapper;
  private final GisLayerMapper layerMapper;

  public GisFolderServiceImpl(
      GisDatasetFolderMapper datasetFolderMapper,
      GisServiceFolderMapper serviceFolderMapper,
      GisDatasetMapper datasetMapper,
      GisLayerMapper layerMapper) {
    this.datasetFolderMapper = datasetFolderMapper;
    this.serviceFolderMapper = serviceFolderMapper;
    this.datasetMapper = datasetMapper;
    this.layerMapper = layerMapper;
  }

  @Override
  @Transactional(readOnly = true)
  public GisFolderTreeResponse getTree(String scope) {
    String safeScope = normalizeScope(scope);
    List<GisFolder> folders = listFolders(DEFAULT_TENANT_ID, safeScope);

    Map<Long, Long> directCounts = new HashMap<>();
    long uncategorizedCount = 0L;
    long totalCount = 0L;
    if (SCOPE_DATASET.equals(safeScope)) {
      List<GisDatasetFolderMapper.FolderCountRow> rows =
          datasetFolderMapper.countDatasetsByFolder(DEFAULT_TENANT_ID);
      if (rows != null) {
        for (GisDatasetFolderMapper.FolderCountRow row : rows) {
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
    } else {
      List<GisServiceFolderMapper.FolderCountRow> rows =
          serviceFolderMapper.countLayersByFolder(DEFAULT_TENANT_ID);
      if (rows != null) {
        for (GisServiceFolderMapper.FolderCountRow row : rows) {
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
      parent = requireFolderInScope(request.parentId(), safeScope);
      normalizedParentId = parent.getId();
      depth = parent.getDepth() + 1;
      if (depth > MAX_DEPTH) {
        throw new BizException(ErrorCode.VALIDATION, "文件夹层级深度不能超过 " + MAX_DEPTH + " 层");
      }
    }

    ensureSiblingNameAvailable(DEFAULT_TENANT_ID, safeScope, normalizedParentId, safeName, null);

    OffsetDateTime now = OffsetDateTime.now();
    GisFolder created =
        insertFolder(
            safeScope, DEFAULT_TENANT_ID, normalizedParentId, safeName, depth, sortOrder, now);
    String materializedPath = (parent == null ? "/" : parent.getPath()) + created.getId() + "/";
    created.setPath(materializedPath);
    updateFolderPath(safeScope, created.getId(), materializedPath, now);
    return toView(created, 0L, 0L);
  }

  @Override
  @Transactional
  public GisFolderView update(Long id, GisFolderUpdateRequest request) {
    return update(id, null, request);
  }

  @Override
  @Transactional
  public GisFolderView update(Long id, String scope, GisFolderUpdateRequest request) {
    GisFolder folder = locateFolder(id, scope);
    String folderScope = folder.getScope();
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
      GisFolder targetParent;
      if (newParentId != null) {
        if (Objects.equals(newParentId, id)) {
          throw new BizException(ErrorCode.VALIDATION, "不能将文件夹移动到自身下");
        }
        targetParent = requireFolderInScope(newParentId, folderScope);
        if (targetParent.getPath() != null && targetParent.getPath().startsWith(oldPath)) {
          throw new BizException(ErrorCode.VALIDATION, "不能将文件夹移动到其子文件夹下");
        }
        newDepth = targetParent.getDepth() + 1;
        newPath = targetParent.getPath() + id + "/";
      } else {
        newDepth = 1;
        newPath = "/" + id + "/";
      }

      descendants = listDescendants(folderScope, folder.getTenantId(), oldPath, id);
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

    ensureSiblingNameAvailable(folder.getTenantId(), folderScope, newParentId, newName, id);

    OffsetDateTime now = OffsetDateTime.now();
    updateFolderRow(folderScope, id, newName, newParentId, newPath, newDepth, newSortOrder, now);

    if (parentChanged && !descendants.isEmpty()) {
      int depthDelta = newDepth - oldDepth;
      for (GisFolder desc : descendants) {
        String updatedDescPath = newPath + desc.getPath().substring(oldPath.length());
        int updatedDescDepth = desc.getDepth() + depthDelta;
        updateFolderPathAndDepth(folderScope, desc.getId(), updatedDescPath, updatedDescDepth, now);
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
    delete(id, null);
  }

  @Override
  @Transactional
  public void delete(Long id, String scope) {
    GisFolder folder = locateFolder(id, scope);
    if (SCOPE_DATASET.equals(folder.getScope())) {
      long childCount =
          datasetFolderMapper.selectCount(
              new LambdaQueryWrapper<GisDatasetFolder>().eq(GisDatasetFolder::getParentId, id));
      if (childCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在子文件夹，请先清空或移出后再删除");
      }
      long datasetCount =
          datasetMapper.selectCount(
              new LambdaQueryWrapper<GisDataset>().eq(GisDataset::getFolderId, id));
      if (datasetCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在数据集，请先移出后再删除");
      }
      datasetFolderMapper.deleteById(id);
    } else {
      long childCount =
          serviceFolderMapper.selectCount(
              new LambdaQueryWrapper<GisServiceFolder>().eq(GisServiceFolder::getParentId, id));
      if (childCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在子文件夹，请先清空或移出后再删除");
      }
      long layerCount =
          layerMapper.selectCount(new LambdaQueryWrapper<GisLayer>().eq(GisLayer::getFolderId, id));
      if (layerCount > 0) {
        throw new BizException(ErrorCode.CONFLICT, "文件夹下存在图层，请先移出后再删除");
      }
      serviceFolderMapper.deleteById(id);
    }
  }

  @Override
  @Transactional(readOnly = true)
  public Long validateFolderId(Long folderId, String expectedScope) {
    if (folderId == null || folderId == 0L) {
      return null;
    }
    String safeScope = normalizeScope(expectedScope);
    GisFolder folder = requireFolderInScope(folderId, safeScope);
    return folder.getId();
  }

  @Override
  @Transactional(readOnly = true)
  public List<Long> resolveSubtreeFolderIds(Long folderId, String expectedScope) {
    String safeScope = normalizeScope(expectedScope);
    GisFolder folder = requireFolderInScope(folderId, safeScope);
    List<GisFolder> subtree = listSubtree(safeScope, folder.getTenantId(), folder.getPath());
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
    Map<Long, String> result = new HashMap<>();
    List<GisDatasetFolder> dsFolders = datasetFolderMapper.selectByIds(validIds);
    if (dsFolders != null) {
      for (GisDatasetFolder folder : dsFolders) {
        if (folder != null && folder.getId() != null) {
          result.put(folder.getId(), folder.getName());
        }
      }
    }
    List<GisServiceFolder> svcFolders = serviceFolderMapper.selectByIds(validIds);
    if (svcFolders != null) {
      for (GisServiceFolder folder : svcFolders) {
        if (folder != null && folder.getId() != null) {
          result.put(folder.getId(), folder.getName());
        }
      }
    }
    return result;
  }

  @Override
  @Transactional(readOnly = true)
  public Map<Long, String> resolveFolderNames(Collection<Long> folderIds, String scope) {
    if (folderIds == null || folderIds.isEmpty()) {
      return Map.of();
    }
    String safeScope = normalizeScope(scope);
    Set<Long> validIds = folderIds.stream().filter(Objects::nonNull).collect(Collectors.toSet());
    if (validIds.isEmpty()) {
      return Map.of();
    }
    Map<Long, String> result = new HashMap<>();
    if (SCOPE_DATASET.equals(safeScope)) {
      List<GisDatasetFolder> folders = datasetFolderMapper.selectByIds(validIds);
      if (folders != null) {
        for (GisDatasetFolder folder : folders) {
          if (folder != null && folder.getId() != null) {
            result.put(folder.getId(), folder.getName());
          }
        }
      }
    } else {
      List<GisServiceFolder> folders = serviceFolderMapper.selectByIds(validIds);
      if (folders != null) {
        for (GisServiceFolder folder : folders) {
          if (folder != null && folder.getId() != null) {
            result.put(folder.getId(), folder.getName());
          }
        }
      }
    }
    return result;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisFolder> listFolders(Long tenantId, String scope) {
    long safeTenantId = tenantId == null ? DEFAULT_TENANT_ID : tenantId;
    String safeScope = normalizeScope(scope);
    if (SCOPE_DATASET.equals(safeScope)) {
      List<GisDatasetFolder> rows =
          datasetFolderMapper.selectList(
              new LambdaQueryWrapper<GisDatasetFolder>()
                  .eq(GisDatasetFolder::getTenantId, safeTenantId)
                  .orderByAsc(GisDatasetFolder::getSortOrder)
                  .orderByAsc(GisDatasetFolder::getId));
      return rows == null
          ? List.of()
          : rows.stream().map(GisFolderServiceImpl::fromDataset).toList();
    }
    List<GisServiceFolder> rows =
        serviceFolderMapper.selectList(
            new LambdaQueryWrapper<GisServiceFolder>()
                .eq(GisServiceFolder::getTenantId, safeTenantId)
                .orderByAsc(GisServiceFolder::getSortOrder)
                .orderByAsc(GisServiceFolder::getId));
    return rows == null ? List.of() : rows.stream().map(GisFolderServiceImpl::fromService).toList();
  }

  private GisFolder locateFolder(Long id, String scope) {
    if (scope != null && !scope.isBlank()) {
      return requireFolderInScope(id, normalizeScope(scope));
    }
    GisDatasetFolder dsFolder = datasetFolderMapper.selectById(id);
    if (dsFolder != null) {
      return fromDataset(dsFolder);
    }
    GisServiceFolder svcFolder = serviceFolderMapper.selectById(id);
    if (svcFolder != null) {
      return fromService(svcFolder);
    }
    throw new BizException(ErrorCode.NOT_FOUND, "文件夹不存在");
  }

  private GisFolder requireFolderInScope(Long id, String expectedScope) {
    if (SCOPE_DATASET.equals(expectedScope)) {
      GisDatasetFolder dsFolder = datasetFolderMapper.selectById(id);
      if (dsFolder != null) {
        return fromDataset(dsFolder);
      }
      if (serviceFolderMapper.selectById(id) != null) {
        throw new BizException(ErrorCode.VALIDATION, "文件夹作用域不匹配，期望 dataset，实际 layer");
      }
    } else {
      GisServiceFolder svcFolder = serviceFolderMapper.selectById(id);
      if (svcFolder != null) {
        return fromService(svcFolder);
      }
      if (datasetFolderMapper.selectById(id) != null) {
        throw new BizException(ErrorCode.VALIDATION, "文件夹作用域不匹配，期望 layer，实际 dataset");
      }
    }
    throw new BizException(ErrorCode.NOT_FOUND, "文件夹不存在");
  }

  private GisFolder insertFolder(
      String scope,
      Long tenantId,
      Long parentId,
      String name,
      int depth,
      int sortOrder,
      OffsetDateTime now) {
    if (SCOPE_DATASET.equals(scope)) {
      GisDatasetFolder entity = new GisDatasetFolder();
      entity.setTenantId(tenantId);
      entity.setParentId(parentId);
      entity.setName(name);
      entity.setPath("/");
      entity.setDepth(depth);
      entity.setSortOrder(sortOrder);
      entity.setCreatedAt(now);
      entity.setUpdatedAt(now);
      datasetFolderMapper.insert(entity);
      return fromDataset(entity);
    }
    GisServiceFolder entity = new GisServiceFolder();
    entity.setTenantId(tenantId);
    entity.setParentId(parentId);
    entity.setName(name);
    entity.setPath("/");
    entity.setDepth(depth);
    entity.setSortOrder(sortOrder);
    entity.setCreatedAt(now);
    entity.setUpdatedAt(now);
    serviceFolderMapper.insert(entity);
    return fromService(entity);
  }

  private void updateFolderPath(String scope, Long id, String path, OffsetDateTime now) {
    if (SCOPE_DATASET.equals(scope)) {
      datasetFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisDatasetFolder>()
              .eq(GisDatasetFolder::getId, id)
              .set(GisDatasetFolder::getPath, path)
              .set(GisDatasetFolder::getUpdatedAt, now));
    } else {
      serviceFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisServiceFolder>()
              .eq(GisServiceFolder::getId, id)
              .set(GisServiceFolder::getPath, path)
              .set(GisServiceFolder::getUpdatedAt, now));
    }
  }

  private void updateFolderRow(
      String scope,
      Long id,
      String name,
      Long parentId,
      String path,
      int depth,
      int sortOrder,
      OffsetDateTime now) {
    if (SCOPE_DATASET.equals(scope)) {
      datasetFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisDatasetFolder>()
              .eq(GisDatasetFolder::getId, id)
              .set(GisDatasetFolder::getName, name)
              .set(GisDatasetFolder::getParentId, parentId)
              .set(GisDatasetFolder::getPath, path)
              .set(GisDatasetFolder::getDepth, depth)
              .set(GisDatasetFolder::getSortOrder, sortOrder)
              .set(GisDatasetFolder::getUpdatedAt, now));
    } else {
      serviceFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisServiceFolder>()
              .eq(GisServiceFolder::getId, id)
              .set(GisServiceFolder::getName, name)
              .set(GisServiceFolder::getParentId, parentId)
              .set(GisServiceFolder::getPath, path)
              .set(GisServiceFolder::getDepth, depth)
              .set(GisServiceFolder::getSortOrder, sortOrder)
              .set(GisServiceFolder::getUpdatedAt, now));
    }
  }

  private void updateFolderPathAndDepth(
      String scope, Long id, String path, int depth, OffsetDateTime now) {
    if (SCOPE_DATASET.equals(scope)) {
      datasetFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisDatasetFolder>()
              .eq(GisDatasetFolder::getId, id)
              .set(GisDatasetFolder::getPath, path)
              .set(GisDatasetFolder::getDepth, depth)
              .set(GisDatasetFolder::getUpdatedAt, now));
    } else {
      serviceFolderMapper.update(
          null,
          new LambdaUpdateWrapper<GisServiceFolder>()
              .eq(GisServiceFolder::getId, id)
              .set(GisServiceFolder::getPath, path)
              .set(GisServiceFolder::getDepth, depth)
              .set(GisServiceFolder::getUpdatedAt, now));
    }
  }

  private List<GisFolder> listDescendants(String scope, Long tenantId, String path, Long selfId) {
    if (SCOPE_DATASET.equals(scope)) {
      List<GisDatasetFolder> rows =
          datasetFolderMapper.selectList(
              new LambdaQueryWrapper<GisDatasetFolder>()
                  .eq(GisDatasetFolder::getTenantId, tenantId)
                  .likeRight(GisDatasetFolder::getPath, path)
                  .ne(GisDatasetFolder::getId, selfId));
      return rows == null
          ? List.of()
          : rows.stream().map(GisFolderServiceImpl::fromDataset).toList();
    }
    List<GisServiceFolder> rows =
        serviceFolderMapper.selectList(
            new LambdaQueryWrapper<GisServiceFolder>()
                .eq(GisServiceFolder::getTenantId, tenantId)
                .likeRight(GisServiceFolder::getPath, path)
                .ne(GisServiceFolder::getId, selfId));
    return rows == null ? List.of() : rows.stream().map(GisFolderServiceImpl::fromService).toList();
  }

  private List<GisFolder> listSubtree(String scope, Long tenantId, String path) {
    if (SCOPE_DATASET.equals(scope)) {
      List<GisDatasetFolder> rows =
          datasetFolderMapper.selectList(
              new LambdaQueryWrapper<GisDatasetFolder>()
                  .eq(GisDatasetFolder::getTenantId, tenantId)
                  .likeRight(GisDatasetFolder::getPath, path));
      return rows == null
          ? List.of()
          : rows.stream().map(GisFolderServiceImpl::fromDataset).toList();
    }
    List<GisServiceFolder> rows =
        serviceFolderMapper.selectList(
            new LambdaQueryWrapper<GisServiceFolder>()
                .eq(GisServiceFolder::getTenantId, tenantId)
                .likeRight(GisServiceFolder::getPath, path));
    return rows == null ? List.of() : rows.stream().map(GisFolderServiceImpl::fromService).toList();
  }

  private void ensureSiblingNameAvailable(
      Long tenantId, String scope, Long parentId, String name, Long excludeId) {
    long count;
    if (SCOPE_DATASET.equals(scope)) {
      LambdaQueryWrapper<GisDatasetFolder> wrapper =
          new LambdaQueryWrapper<GisDatasetFolder>()
              .eq(GisDatasetFolder::getTenantId, tenantId)
              .eq(GisDatasetFolder::getName, name)
              .ne(excludeId != null, GisDatasetFolder::getId, excludeId);
      if (parentId == null) {
        wrapper.isNull(GisDatasetFolder::getParentId);
      } else {
        wrapper.eq(GisDatasetFolder::getParentId, parentId);
      }
      count = datasetFolderMapper.selectCount(wrapper);
    } else {
      LambdaQueryWrapper<GisServiceFolder> wrapper =
          new LambdaQueryWrapper<GisServiceFolder>()
              .eq(GisServiceFolder::getTenantId, tenantId)
              .eq(GisServiceFolder::getName, name)
              .ne(excludeId != null, GisServiceFolder::getId, excludeId);
      if (parentId == null) {
        wrapper.isNull(GisServiceFolder::getParentId);
      } else {
        wrapper.eq(GisServiceFolder::getParentId, parentId);
      }
      count = serviceFolderMapper.selectCount(wrapper);
    }
    if (count > 0) {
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

  private static GisFolder fromDataset(GisDatasetFolder entity) {
    GisFolder folder = new GisFolder();
    folder.setId(entity.getId());
    folder.setTenantId(entity.getTenantId());
    folder.setScope(SCOPE_DATASET);
    folder.setParentId(entity.getParentId());
    folder.setName(entity.getName());
    folder.setPath(entity.getPath());
    folder.setDepth(entity.getDepth());
    folder.setSortOrder(entity.getSortOrder());
    folder.setCreatedAt(entity.getCreatedAt());
    folder.setUpdatedAt(entity.getUpdatedAt());
    return folder;
  }

  private static GisFolder fromService(GisServiceFolder entity) {
    GisFolder folder = new GisFolder();
    folder.setId(entity.getId());
    folder.setTenantId(entity.getTenantId());
    folder.setScope(SCOPE_LAYER);
    folder.setParentId(entity.getParentId());
    folder.setName(entity.getName());
    folder.setPath(entity.getPath());
    folder.setDepth(entity.getDepth());
    folder.setSortOrder(entity.getSortOrder());
    folder.setCreatedAt(entity.getCreatedAt());
    folder.setUpdatedAt(entity.getUpdatedAt());
    return folder;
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
