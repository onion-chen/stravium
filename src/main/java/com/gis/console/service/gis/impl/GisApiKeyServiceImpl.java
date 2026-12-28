package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.entity.gis.GisApiKey;
import com.gis.console.entity.gis.GisApiKeyFolder;
import com.gis.console.entity.gis.GisApiKeyLayer;
import com.gis.console.entity.gis.GisLayer;
import com.gis.console.entity.gis.GisServiceFolder;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.vo.GisApiKeyCreatedView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceFolderNodeView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceItemView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceTreeResponse;
import com.gis.console.entity.gis.vo.GisApiKeyView;
import com.gis.console.mapper.gis.GisApiKeyFolderMapper;
import com.gis.console.mapper.gis.GisApiKeyLayerMapper;
import com.gis.console.mapper.gis.GisApiKeyMapper;
import com.gis.console.mapper.gis.GisLayerMapper;
import com.gis.console.mapper.gis.GisServiceFolderMapper;
import com.gis.console.service.gis.GisApiKeyService;
import com.gis.console.service.gis.GisFolderService;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** API Key 管理实现：使用 SecureRandom 签发，数据库仅存 SHA-256 哈希；公开图层默认放行，私有图层按服务与逻辑文件夹授权。 */
@Service
public class GisApiKeyServiceImpl implements GisApiKeyService {

  private static final long DEFAULT_TENANT_ID = 0L;
  private static final String LAYER_FOLDER_SCOPE = "layer";
  private static final String PUBLIC_VISIBILITY = "public";
  private static final SecureRandom RANDOM = new SecureRandom();

  private final GisApiKeyMapper apiKeyMapper;
  private final GisApiKeyLayerMapper apiKeyLayerMapper;
  private final GisApiKeyFolderMapper apiKeyFolderMapper;
  private final GisLayerMapper layerMapper;
  private final GisServiceFolderMapper folderMapper;
  private final GisFolderService folderService;

  public GisApiKeyServiceImpl(
      GisApiKeyMapper apiKeyMapper,
      GisApiKeyLayerMapper apiKeyLayerMapper,
      GisApiKeyFolderMapper apiKeyFolderMapper,
      GisLayerMapper layerMapper,
      GisServiceFolderMapper folderMapper,
      GisFolderService folderService) {
    this.apiKeyMapper = apiKeyMapper;
    this.apiKeyLayerMapper = apiKeyLayerMapper;
    this.apiKeyFolderMapper = apiKeyFolderMapper;
    this.layerMapper = layerMapper;
    this.folderMapper = folderMapper;
    this.folderService = folderService;
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisApiKeyView> list() {
    List<GisApiKey> keys =
        apiKeyMapper.selectList(new LambdaQueryWrapper<GisApiKey>().orderByDesc(GisApiKey::getId));
    if (keys == null || keys.isEmpty()) {
      return List.of();
    }
    List<Long> keyIds = keys.stream().map(GisApiKey::getId).filter(Objects::nonNull).toList();
    Map<Long, List<Long>> layerIdsByKey = loadLayerIdsByKey(keyIds);
    Map<Long, List<Long>> folderIdsByKey = loadFolderIdsByKey(keyIds);

    List<GisLayer> allTenantLayers = loadTenantLayers(DEFAULT_TENANT_ID);
    List<GisServiceFolder> allLayerFolders = loadTenantLayerFolders(DEFAULT_TENANT_ID);

    return keys.stream()
        .map(key -> {
          List<Long> layerIds =
              Boolean.TRUE.equals(key.getAllLayers())
                  ? List.of()
                  : layerIdsByKey.getOrDefault(key.getId(), List.of());
          List<Long> folderIds =
              Boolean.TRUE.equals(key.getAllLayers())
                  ? List.of()
                  : folderIdsByKey.getOrDefault(key.getId(), List.of());
          int count =
              computeAuthorizedLayerCount(
                  Boolean.TRUE.equals(key.getAllLayers()),
                  layerIds,
                  folderIds,
                  allTenantLayers,
                  allLayerFolders);
          return toView(key, layerIds, folderIds, count);
        })
        .toList();
  }

  @Override
  @Transactional(readOnly = true)
  public GisApiKeyView get(Long id) {
    GisApiKey key = requireApiKey(id);
    boolean allLayers = Boolean.TRUE.equals(key.getAllLayers());
    List<Long> layerIds = allLayers ? List.of() : loadLayerIds(id);
    List<Long> folderIds = allLayers ? List.of() : loadFolderIds(id);
    long tenantId = key.getTenantId() == null ? DEFAULT_TENANT_ID : key.getTenantId();
    int count =
        computeAuthorizedLayerCount(
            allLayers,
            layerIds,
            folderIds,
            loadTenantLayers(tenantId),
            loadTenantLayerFolders(tenantId));
    return toView(key, layerIds, folderIds, count);
  }

  @Override
  @Transactional
  public GisApiKeyCreatedView create(GisApiKeyCreateRequest request) {
    boolean allLayers = Boolean.TRUE.equals(request.allLayers());
    List<Long> layerIds = allLayers ? List.of() : normalizePositiveIds(request.layerIds(), "数据服务");
    List<Long> folderIds = allLayers ? List.of() : normalizePositiveIds(request.folderIds(), "文件夹");
    validateSelection(allLayers, layerIds, folderIds, DEFAULT_TENANT_ID);

    String prefix = "gis_" + randomHex(4);
    String plainKey = prefix + "_" + randomHex(16);
    String scopes = normalizeScopes(request.scopes());
    OffsetDateTime now = OffsetDateTime.now();

    GisApiKey entity = new GisApiKey();
    entity.setTenantId(DEFAULT_TENANT_ID);
    entity.setName(request.name().trim());
    entity.setKeyPrefix(prefix);
    entity.setKeyHash(sha256Hex(plainKey));
    entity.setScopes(scopes);
    entity.setExpiresAt(request.expiresAt());
    entity.setRevoked(false);
    entity.setAllLayers(allLayers);
    entity.setCreatedAt(now);
    entity.setUpdatedAt(now);
    apiKeyMapper.insert(entity);

    if (!allLayers) {
      replaceBindings(entity.getId(), layerIds, folderIds, now, false);
    }

    return new GisApiKeyCreatedView(
        entity.getId(),
        entity.getName(),
        entity.getKeyPrefix(),
        plainKey,
        entity.getScopes(),
        entity.getExpiresAt(),
        allLayers,
        layerIds,
        folderIds,
        entity.getCreatedAt());
  }

  @Override
  @Transactional
  public GisApiKeyView update(Long id, GisApiKeyUpdateRequest request) {
    GisApiKey entity = requireApiKey(id);
    if (Boolean.TRUE.equals(entity.getRevoked())) {
      throw new BizException(ErrorCode.CONFLICT, "已吊销的密钥不支持修改");
    }

    long tenantId = entity.getTenantId() == null ? DEFAULT_TENANT_ID : entity.getTenantId();
    boolean allLayers = Boolean.TRUE.equals(request.allLayers());
    List<Long> layerIds = allLayers ? List.of() : normalizePositiveIds(request.layerIds(), "数据服务");
    List<Long> folderIds = allLayers ? List.of() : normalizePositiveIds(request.folderIds(), "文件夹");
    validateSelection(allLayers, layerIds, folderIds, tenantId);

    String name = request.name().trim();
    String scopes = normalizeScopes(request.scopes());
    OffsetDateTime now = OffsetDateTime.now();

    apiKeyMapper.update(
        null,
        new LambdaUpdateWrapper<GisApiKey>()
            .eq(GisApiKey::getId, id)
            .set(GisApiKey::getName, name)
            .set(GisApiKey::getScopes, scopes)
            .set(GisApiKey::getExpiresAt, request.expiresAt())
            .set(GisApiKey::getAllLayers, allLayers)
            .set(GisApiKey::getUpdatedAt, now));

    replaceBindings(id, layerIds, folderIds, now, true);

    entity.setName(name);
    entity.setScopes(scopes);
    entity.setExpiresAt(request.expiresAt());
    entity.setAllLayers(allLayers);
    entity.setUpdatedAt(now);

    int count =
        computeAuthorizedLayerCount(
            allLayers,
            layerIds,
            folderIds,
            loadTenantLayers(tenantId),
            loadTenantLayerFolders(tenantId));
    return toView(entity, layerIds, folderIds, count);
  }

  @Override
  @Transactional
  public void revoke(Long id) {
    GisApiKey entity = requireApiKey(id);
    OffsetDateTime now = OffsetDateTime.now();
    entity.setRevoked(true);
    entity.setUpdatedAt(now);
    apiKeyMapper.updateById(entity);
  }

  @Override
  @Transactional(readOnly = true)
  public GisApiKeyServiceTreeResponse getServiceTree() {
    List<GisServiceFolder> folders = loadTenantLayerFolders(DEFAULT_TENANT_ID);
    List<GisLayer> layers = loadTenantLayers(DEFAULT_TENANT_ID);

    Set<Long> existingFolderIds =
        folders.stream()
            .map(GisServiceFolder::getId)
            .filter(Objects::nonNull)
            .collect(Collectors.toSet());

    Map<Long, List<GisApiKeyServiceItemView>> layersByFolder = new HashMap<>();
    List<GisApiKeyServiceItemView> uncategorizedLayers = new ArrayList<>();
    for (GisLayer layer : layers) {
      GisApiKeyServiceItemView item =
          new GisApiKeyServiceItemView(
              layer.getId(),
              layer.getSlug(),
              layer.getName(),
              layer.getServiceType(),
              layer.getVisibility(),
              layer.getEnabled(),
              layer.getFolderId());
      if (layer.getFolderId() == null || !existingFolderIds.contains(layer.getFolderId())) {
        uncategorizedLayers.add(item);
      } else {
        layersByFolder.computeIfAbsent(layer.getFolderId(), k -> new ArrayList<>()).add(item);
      }
    }

    Map<Long, List<GisServiceFolder>> childrenByParent = new HashMap<>();
    List<GisServiceFolder> roots = new ArrayList<>();
    for (GisServiceFolder folder : folders) {
      Long parentId = folder.getParentId();
      if (parentId == null || !existingFolderIds.contains(parentId)) {
        roots.add(folder);
      } else {
        childrenByParent.computeIfAbsent(parentId, k -> new ArrayList<>()).add(folder);
      }
    }

    List<GisApiKeyServiceFolderNodeView> tree =
        roots.stream()
            .map(root -> buildServiceFolderNode(root, childrenByParent, layersByFolder))
            .toList();
    return new GisApiKeyServiceTreeResponse(layers.size(), tree, uncategorizedLayers);
  }

  @Override
  @Transactional(readOnly = true)
  public Optional<ResolvedApiKey> verify(String rawKey) {
    if (rawKey == null || rawKey.isBlank()) {
      return Optional.empty();
    }
    String hash = sha256Hex(rawKey.trim());
    GisApiKey entity =
        apiKeyMapper.selectOne(
            new LambdaQueryWrapper<GisApiKey>().eq(GisApiKey::getKeyHash, hash).last("LIMIT 1"));
    if (entity == null || Boolean.TRUE.equals(entity.getRevoked())) {
      return Optional.empty();
    }
    if (entity.getExpiresAt() != null && entity.getExpiresAt().isBefore(OffsetDateTime.now())) {
      return Optional.empty();
    }
    long tenantId = entity.getTenantId() == null ? DEFAULT_TENANT_ID : entity.getTenantId();
    if (Boolean.TRUE.equals(entity.getAllLayers())) {
      return Optional.of(new ResolvedApiKey(entity.getId(), tenantId, true, Set.of(), Set.of()));
    }
    Set<Long> layerIds = new LinkedHashSet<>(loadLayerIds(entity.getId()));
    Set<Long> folderIds = new LinkedHashSet<>(loadFolderIds(entity.getId()));
    return Optional.of(new ResolvedApiKey(entity.getId(), tenantId, false, layerIds, folderIds));
  }

  @Override
  @Transactional(readOnly = true)
  public Optional<Long> verifyAndGetTenantId(String rawKey) {
    return verify(rawKey).map(ResolvedApiKey::tenantId);
  }

  @Override
  @Transactional(readOnly = true)
  public boolean isLayerAuthorized(ResolvedApiKey key, GisLayer layer) {
    if (key == null || layer == null) {
      return false;
    }
    long layerTenantId = layer.getTenantId() == null ? DEFAULT_TENANT_ID : layer.getTenantId();
    if (!Objects.equals(key.tenantId(), layerTenantId)) {
      return false;
    }
    if (PUBLIC_VISIBILITY.equals(layer.getVisibility())) {
      return true;
    }
    if (key.allLayers()) {
      return true;
    }
    if (layer.getId() != null && key.layerIds().contains(layer.getId())) {
      return true;
    }
    if (layer.getFolderId() != null && !key.folderIds().isEmpty()) {
      if (key.folderIds().contains(layer.getFolderId())) {
        return true;
      }
      GisServiceFolder layerFolder = folderMapper.selectById(layer.getFolderId());
      if (layerFolder == null || layerFolder.getPath() == null) {
        return false;
      }
      List<GisServiceFolder> authFolders = folderMapper.selectByIds(key.folderIds());
      if (authFolders == null || authFolders.isEmpty()) {
        return false;
      }
      for (GisServiceFolder authFolder : authFolders) {
        if (authFolder != null
            && authFolder.getPath() != null
            && layerFolder.getPath().startsWith(authFolder.getPath())) {
          return true;
        }
      }
    }
    return false;
  }

  @Override
  @Transactional(readOnly = true)
  public Set<Long> resolveAuthorizedFolderIds(ResolvedApiKey key) {
    if (key == null || key.allLayers() || key.folderIds().isEmpty()) {
      return Set.of();
    }
    List<GisServiceFolder> authFolders = folderMapper.selectByIds(key.folderIds());
    if (authFolders == null || authFolders.isEmpty()) {
      return Set.of();
    }
    List<String> authPaths =
        authFolders.stream()
            .filter(Objects::nonNull)
            .map(GisServiceFolder::getPath)
            .filter(Objects::nonNull)
            .toList();
    if (authPaths.isEmpty()) {
      return Set.of();
    }
    List<GisServiceFolder> allFolders = loadTenantLayerFolders(key.tenantId());
    Set<Long> expanded = new HashSet<>();
    for (GisServiceFolder folder : allFolders) {
      if (folder == null || folder.getId() == null || folder.getPath() == null) {
        continue;
      }
      for (String authPath : authPaths) {
        if (folder.getPath().startsWith(authPath)) {
          expanded.add(folder.getId());
          break;
        }
      }
    }
    return expanded;
  }

  private GisApiKey requireApiKey(Long id) {
    GisApiKey entity = apiKeyMapper.selectById(id);
    if (entity == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "访问密钥不存在");
    }
    return entity;
  }

  private void validateSelection(
      boolean allLayers, List<Long> layerIds, List<Long> folderIds, long tenantId) {
    if (allLayers) {
      return;
    }
    for (Long folderId : folderIds) {
      folderService.validateFolderId(folderId, LAYER_FOLDER_SCOPE);
    }
    if (!layerIds.isEmpty()) {
      List<GisLayer> found = layerMapper.selectByIds(layerIds);
      Set<Long> validIds = new HashSet<>();
      if (found != null) {
        for (GisLayer layer : found) {
          if (layer == null || layer.getId() == null) {
            continue;
          }
          long layerTenantId =
              layer.getTenantId() == null ? DEFAULT_TENANT_ID : layer.getTenantId();
          if (layerTenantId == tenantId) {
            validIds.add(layer.getId());
          }
        }
      }
      if (validIds.size() != layerIds.size()) {
        throw new BizException(ErrorCode.VALIDATION, "所选数据服务不存在或已删除");
      }
    }
  }

  private void replaceBindings(
      Long apiKeyId,
      List<Long> layerIds,
      List<Long> folderIds,
      OffsetDateTime now,
      boolean deleteExisting) {
    if (deleteExisting) {
      apiKeyLayerMapper.delete(
          new LambdaQueryWrapper<GisApiKeyLayer>().eq(GisApiKeyLayer::getApiKeyId, apiKeyId));
      apiKeyFolderMapper.delete(
          new LambdaQueryWrapper<GisApiKeyFolder>().eq(GisApiKeyFolder::getApiKeyId, apiKeyId));
    }
    for (Long layerId : layerIds) {
      GisApiKeyLayer binding = new GisApiKeyLayer();
      binding.setApiKeyId(apiKeyId);
      binding.setLayerId(layerId);
      binding.setCreatedAt(now);
      apiKeyLayerMapper.insert(binding);
    }
    for (Long folderId : folderIds) {
      GisApiKeyFolder binding = new GisApiKeyFolder();
      binding.setApiKeyId(apiKeyId);
      binding.setFolderId(folderId);
      binding.setCreatedAt(now);
      apiKeyFolderMapper.insert(binding);
    }
  }

  private List<Long> loadLayerIds(Long apiKeyId) {
    List<GisApiKeyLayer> rows =
        apiKeyLayerMapper.selectList(
            new LambdaQueryWrapper<GisApiKeyLayer>().eq(GisApiKeyLayer::getApiKeyId, apiKeyId));
    if (rows == null || rows.isEmpty()) {
      return List.of();
    }
    return rows.stream().map(GisApiKeyLayer::getLayerId).filter(Objects::nonNull).toList();
  }

  private List<Long> loadFolderIds(Long apiKeyId) {
    List<GisApiKeyFolder> rows =
        apiKeyFolderMapper.selectList(
            new LambdaQueryWrapper<GisApiKeyFolder>().eq(GisApiKeyFolder::getApiKeyId, apiKeyId));
    if (rows == null || rows.isEmpty()) {
      return List.of();
    }
    return rows.stream().map(GisApiKeyFolder::getFolderId).filter(Objects::nonNull).toList();
  }

  private Map<Long, List<Long>> loadLayerIdsByKey(List<Long> keyIds) {
    if (keyIds.isEmpty()) {
      return Map.of();
    }
    List<GisApiKeyLayer> rows =
        apiKeyLayerMapper.selectList(
            new LambdaQueryWrapper<GisApiKeyLayer>().in(GisApiKeyLayer::getApiKeyId, keyIds));
    Map<Long, List<Long>> map = new HashMap<>();
    if (rows != null) {
      for (GisApiKeyLayer row : rows) {
        if (row != null && row.getApiKeyId() != null && row.getLayerId() != null) {
          map.computeIfAbsent(row.getApiKeyId(), k -> new ArrayList<>()).add(row.getLayerId());
        }
      }
    }
    return map;
  }

  private Map<Long, List<Long>> loadFolderIdsByKey(List<Long> keyIds) {
    if (keyIds.isEmpty()) {
      return Map.of();
    }
    List<GisApiKeyFolder> rows =
        apiKeyFolderMapper.selectList(
            new LambdaQueryWrapper<GisApiKeyFolder>().in(GisApiKeyFolder::getApiKeyId, keyIds));
    Map<Long, List<Long>> map = new HashMap<>();
    if (rows != null) {
      for (GisApiKeyFolder row : rows) {
        if (row != null && row.getApiKeyId() != null && row.getFolderId() != null) {
          map.computeIfAbsent(row.getApiKeyId(), k -> new ArrayList<>()).add(row.getFolderId());
        }
      }
    }
    return map;
  }

  private List<GisLayer> loadTenantLayers(long tenantId) {
    List<GisLayer> layers =
        layerMapper.selectList(
            new LambdaQueryWrapper<GisLayer>()
                .eq(GisLayer::getTenantId, tenantId)
                .orderByDesc(GisLayer::getUpdatedAt)
                .orderByDesc(GisLayer::getId));
    return layers == null ? List.of() : layers;
  }

  private List<GisServiceFolder> loadTenantLayerFolders(long tenantId) {
    List<GisServiceFolder> folders =
        folderMapper.selectList(
            new LambdaQueryWrapper<GisServiceFolder>()
                .eq(GisServiceFolder::getTenantId, tenantId)
                .orderByAsc(GisServiceFolder::getSortOrder)
                .orderByAsc(GisServiceFolder::getId));
    return folders == null ? List.of() : folders;
  }

  private static int computeAuthorizedLayerCount(
      boolean allLayers,
      List<Long> layerIds,
      List<Long> folderIds,
      List<GisLayer> allTenantLayers,
      List<GisServiceFolder> allLayerFolders) {
    if (allLayers) {
      return allTenantLayers.size();
    }
    Set<Long> directLayerIds = new HashSet<>(layerIds);
    Set<Long> expandedFolderIds = expandFolderIds(folderIds, allLayerFolders);
    int count = 0;
    for (GisLayer layer : allTenantLayers) {
      if (layer == null) {
        continue;
      }
      boolean matchedByPublic = PUBLIC_VISIBILITY.equals(layer.getVisibility());
      boolean matchedById = layer.getId() != null && directLayerIds.contains(layer.getId());
      boolean matchedByFolder =
          layer.getFolderId() != null && expandedFolderIds.contains(layer.getFolderId());
      if (matchedByPublic || matchedById || matchedByFolder) {
        count++;
      }
    }
    return count;
  }

  private static Set<Long> expandFolderIds(
      List<Long> folderIds, List<GisServiceFolder> allLayerFolders) {
    if (folderIds == null || folderIds.isEmpty() || allLayerFolders.isEmpty()) {
      return Set.of();
    }
    Set<Long> directIds = new HashSet<>(folderIds);
    List<String> authPaths =
        allLayerFolders.stream()
            .filter(f -> f != null && f.getId() != null && directIds.contains(f.getId()))
            .map(GisServiceFolder::getPath)
            .filter(Objects::nonNull)
            .toList();
    if (authPaths.isEmpty()) {
      return Set.of();
    }
    Set<Long> expanded = new HashSet<>();
    for (GisServiceFolder folder : allLayerFolders) {
      if (folder == null || folder.getId() == null || folder.getPath() == null) {
        continue;
      }
      for (String authPath : authPaths) {
        if (folder.getPath().startsWith(authPath)) {
          expanded.add(folder.getId());
          break;
        }
      }
    }
    return expanded;
  }

  private static GisApiKeyServiceFolderNodeView buildServiceFolderNode(
      GisServiceFolder folder,
      Map<Long, List<GisServiceFolder>> childrenByParent,
      Map<Long, List<GisApiKeyServiceItemView>> layersByFolder) {
    List<GisApiKeyServiceFolderNodeView> children =
        childrenByParent.getOrDefault(folder.getId(), List.of()).stream()
            .map(child -> buildServiceFolderNode(child, childrenByParent, layersByFolder))
            .toList();
    List<GisApiKeyServiceItemView> directLayers =
        layersByFolder.getOrDefault(folder.getId(), List.of());
    return new GisApiKeyServiceFolderNodeView(
        folder.getId(),
        folder.getParentId(),
        folder.getName(),
        folder.getPath(),
        folder.getDepth(),
        folder.getSortOrder(),
        directLayers,
        children);
  }

  private static List<Long> normalizePositiveIds(List<Long> ids, String label) {
    if (ids == null || ids.isEmpty()) {
      return List.of();
    }
    Set<Long> result = new LinkedHashSet<>();
    for (Long id : ids) {
      if (id == null) {
        continue;
      }
      if (id <= 0L) {
        throw new BizException(ErrorCode.VALIDATION, label + "编号不合法");
      }
      result.add(id);
    }
    return new ArrayList<>(result);
  }

  private static String normalizeScopes(String scopes) {
    return (scopes == null || scopes.isBlank()) ? "ogc:read" : scopes.trim();
  }

  private static GisApiKeyView toView(
      GisApiKey entity, List<Long> layerIds, List<Long> folderIds, int authorizedLayerCount) {
    return new GisApiKeyView(
        entity.getId(),
        entity.getName(),
        entity.getKeyPrefix(),
        entity.getScopes(),
        entity.getExpiresAt(),
        entity.getRevoked(),
        Boolean.TRUE.equals(entity.getAllLayers()),
        layerIds,
        folderIds,
        authorizedLayerCount,
        entity.getCreatedAt(),
        entity.getUpdatedAt());
  }

  static String sha256Hex(String value) {
    try {
      MessageDigest digest = MessageDigest.getInstance("SHA-256");
      return HexFormat.of().formatHex(digest.digest(value.getBytes(StandardCharsets.UTF_8)));
    } catch (NoSuchAlgorithmException ex) {
      throw new IllegalStateException("JDK 缺少 SHA-256 算法", ex);
    }
  }

  private static String randomHex(int byteLength) {
    byte[] bytes = new byte[byteLength];
    RANDOM.nextBytes(bytes);
    return HexFormat.of().formatHex(bytes);
  }
}
