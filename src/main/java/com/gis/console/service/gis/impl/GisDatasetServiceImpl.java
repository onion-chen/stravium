package com.gis.console.service.gis.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.gis.console.common.BizException;
import com.gis.console.common.ErrorCode;
import com.gis.console.common.SqlLikeUtils;
import com.gis.console.common.page.PageQuery;
import com.gis.console.common.page.PageUtils;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.GisDataset;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.vo.GisDatasetDownloadUrlResponse;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.entity.gis.vo.GisPresignUploadResponse;
import com.gis.console.mapper.gis.GisDatasetMapper;
import com.gis.console.service.gis.CrsCatalog;
import com.gis.console.service.gis.GisDatasetService;
import com.gis.console.service.gis.GisFolderService;
import com.gis.console.service.gis.GisJobService;
import com.gis.console.storage.ObjectStorageClient;
import com.gis.console.storage.StorageProperties;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.http.ContentDisposition;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

/** GIS 统一资产数据集实现：覆盖 vector / imagery / terrain / model_3d / gravity_field / geology 六类数据。 */
@Service
public class GisDatasetServiceImpl implements GisDatasetService {

  private static final String FOLDER_SCOPE = "dataset";
  private static final Duration PRESIGN_TTL = Duration.ofMinutes(15);
  private static final Set<String> ALLOWED_CATEGORIES =
      Set.of("vector", "imagery", "terrain", "model_3d", "gravity_field", "geology");
  private static final Set<String> STANDALONE_MODEL_EXTENSIONS =
      Set.of(".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply");
  private static final Set<String> SINGLE_FILE_ARTIFACT_EXTENSIONS =
      Set.of(
          ".tif",
          ".tiff",
          ".glb",
          ".gltf",
          ".obj",
          ".fbx",
          ".stl",
          ".ply",
          ".zip",
          ".geojson",
          ".gpkg",
          ".nc");

  private final GisDatasetMapper datasetMapper;
  private final GisJobService jobService;
  private final GisFolderService folderService;
  private final ObjectStorageClient storageClient;
  private final StorageProperties.S3 s3Props;

  public GisDatasetServiceImpl(
      GisDatasetMapper datasetMapper,
      GisJobService jobService,
      GisFolderService folderService,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties) {
    this.datasetMapper = datasetMapper;
    this.jobService = jobService;
    this.folderService = folderService;
    this.storageClient = storageClient;
    this.s3Props = storageProperties.getS3();
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisDatasetView> list(
      int page,
      int size,
      String category,
      String status,
      String q,
      Long folderId,
      boolean includeSubfolders) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisDataset> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(category != null && !category.isBlank(), GisDataset::getCategory, category);
    wrapper.eq(status != null && !status.isBlank(), GisDataset::getStatus, status);
    if (folderId != null) {
      if (folderId == 0L) {
        wrapper.isNull(GisDataset::getFolderId);
      } else if (includeSubfolders) {
        List<Long> subtreeIds = folderService.resolveSubtreeFolderIds(folderId, FOLDER_SCOPE);
        wrapper.in(GisDataset::getFolderId, subtreeIds);
      } else {
        Long validFolderId = folderService.validateFolderId(folderId, FOLDER_SCOPE);
        wrapper.eq(GisDataset::getFolderId, validFolderId);
      }
    }
    if (q != null && !q.isBlank()) {
      wrapper.apply("name ILIKE {0} ESCAPE '\\'", "%" + SqlLikeUtils.escape(q.trim()) + "%");
    }
    wrapper.orderByDesc(GisDataset::getUpdatedAt).orderByDesc(GisDataset::getId);
    IPage<GisDataset> result = datasetMapper.selectPage(query.toPage(), wrapper);
    Map<Long, String> folderNames = loadFolderNames(result.getRecords());
    return PageUtils.of(result, ds -> toView(ds, resolveFolderName(folderNames, ds.getFolderId())));
  }

  @Override
  @Transactional(readOnly = true)
  public GisDatasetView get(Long id) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    Map<Long, String> folderNames = loadFolderNames(List.of(dataset));
    return toView(dataset, resolveFolderName(folderNames, dataset.getFolderId()));
  }

  @Override
  @Transactional
  public GisDatasetView create(GisDatasetCreateRequest request) {
    return createInternal(
        request.name(), request.category(), request.rawKey(), null, request.folderId());
  }

  @Override
  @Transactional
  public GisDatasetView update(Long id, GisDatasetUpdateRequest request) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    String newName = dataset.getName();
    if (request.name() != null) {
      String trimmed = request.name().trim();
      if (trimmed.isEmpty()) {
        throw new BizException(ErrorCode.VALIDATION, "数据集名称不能为空");
      }
      newName = trimmed;
    }

    boolean moveToRoot =
        Boolean.TRUE.equals(request.moveToRoot()) || Long.valueOf(0L).equals(request.folderId());
    Long newFolderId = dataset.getFolderId();
    if (moveToRoot) {
      newFolderId = null;
    } else if (request.folderId() != null && request.folderId() > 0L) {
      newFolderId = folderService.validateFolderId(request.folderId(), FOLDER_SCOPE);
    }

    OffsetDateTime now = OffsetDateTime.now();
    datasetMapper.update(
        null,
        new LambdaUpdateWrapper<GisDataset>()
            .eq(GisDataset::getId, id)
            .set(GisDataset::getName, newName)
            .set(GisDataset::getFolderId, newFolderId)
            .set(GisDataset::getUpdatedAt, now));
    dataset.setName(newName);
    dataset.setFolderId(newFolderId);
    dataset.setUpdatedAt(now);
    Map<Long, String> folderNames = loadFolderNames(List.of(dataset));
    return toView(dataset, resolveFolderName(folderNames, dataset.getFolderId()));
  }

  @Override
  @Transactional
  public int batchMove(GisBatchMoveFolderRequest request) {
    Long targetFolderId = folderService.validateFolderId(request.folderId(), FOLDER_SCOPE);
    List<Long> ids = request.ids().stream().filter(Objects::nonNull).distinct().toList();
    if (ids.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "待移动 ID 列表不能为空");
    }
    return datasetMapper.update(
        null,
        new LambdaUpdateWrapper<GisDataset>()
            .in(GisDataset::getId, ids)
            .set(GisDataset::getFolderId, targetFolderId)
            .set(GisDataset::getUpdatedAt, OffsetDateTime.now()));
  }

  private GisDatasetView createInternal(
      String name, String category, String rawKey, Long fileSizeBytes, Long folderId) {
    String safeCategory = category.trim();
    String safeRawKey = ObjectStorageClient.validateRelativeKey(rawKey);
    Long validFolderId = folderService.validateFolderId(folderId, FOLDER_SCOPE);
    String jobType = defaultJobTypeForCategory(safeCategory, safeRawKey);
    GisDataset dataset = new GisDataset();
    dataset.setTenantId(0L);
    dataset.setFolderId(validFolderId);
    dataset.setName(name.trim());
    dataset.setCategory(safeCategory);
    dataset.setRawKey(safeRawKey);
    dataset.setFileSizeBytes(fileSizeBytes);
    dataset.setMetaJson("{}");
    dataset.setStatus("processing");
    datasetMapper.insert(dataset);
    jobService.submit(new GisJobCreateRequest(dataset.getId(), jobType, Map.of()));
    GisDataset saved = datasetMapper.selectById(dataset.getId());
    Map<Long, String> folderNames = saved == null ? Map.of() : loadFolderNames(List.of(saved));
    return saved == null
        ? null
        : toView(saved, resolveFolderName(folderNames, saved.getFolderId()));
  }

  /** 根据资产类别与原始文件后缀映射默认入库处理算子。 */
  static String defaultJobTypeForCategory(String category, String rawKey) {
    return switch (category) {
      case "vector" -> "ingest_vector";
      case "imagery" -> isZipFile(rawKey) ? "ingest_imagery_tiles" : "build_cog";
      case "terrain" -> isZipFile(rawKey) ? "ingest_terrain_tiles" : "build_terrain";
      case "model_3d" -> isStandaloneModelFile(rawKey) ? "ingest_three_model" : "package_3dtiles";
      case "gravity_field" -> "ingest_gravity_field";
      case "geology" -> "probe";
      default ->
          throw new BizException(
              ErrorCode.VALIDATION,
              "category 仅支持 vector、imagery、terrain、model_3d、gravity_field 或 geology");
    };
  }

  private static boolean isZipFile(String rawKey) {
    return rawKey != null && rawKey.trim().toLowerCase(Locale.ROOT).endsWith(".zip");
  }

  private static boolean isStandaloneModelFile(String rawKey) {
    if (rawKey == null || rawKey.isBlank()) {
      return false;
    }
    String lower = rawKey.trim().toLowerCase(Locale.ROOT);
    int dot = lower.lastIndexOf('.');
    if (dot < 0) {
      return false;
    }
    return STANDALONE_MODEL_EXTENSIONS.contains(lower.substring(dot));
  }

  @Override
  @Transactional
  public GisDatasetView uploadRaw(String name, String category, MultipartFile file, Long folderId)
      throws IOException {
    if (name == null || name.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "数据集名称不能为空");
    }
    if (category == null || !ALLOWED_CATEGORIES.contains(category)) {
      throw new BizException(
          ErrorCode.VALIDATION,
          "category 仅支持 vector、imagery、terrain、model_3d、gravity_field 或 geology");
    }
    if (file == null || file.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "上传文件不能为空");
    }
    Long validFolderId = folderService.validateFolderId(folderId, FOLDER_SCOPE);
    String ext = extractSafeExtension(file.getOriginalFilename());
    String rawKey = "raw/" + category + "/" + UUID.randomUUID().toString().replace("-", "") + ext;
    try (InputStream input = file.getInputStream()) {
      storageClient.putObject(
          s3Props.getRawBucket(), rawKey, input, file.getSize(), file.getContentType());
    }
    return createInternal(name.trim(), category, rawKey, file.getSize(), validFolderId);
  }

  @Override
  public GisPresignUploadResponse presignUpload(GisPresignUploadRequest request) {
    String ext = extractSafeExtension(request.filename());
    String rawKey = "raw/" + UUID.randomUUID().toString().replace("-", "") + ext;
    String url =
        storageClient.presignPutUrl(
            s3Props.getRawBucket(), rawKey, request.contentType(), PRESIGN_TTL);
    return new GisPresignUploadResponse(rawKey, url, PRESIGN_TTL.toSeconds());
  }

  @Override
  @Transactional(readOnly = true)
  public GisDatasetDownloadUrlResponse resolveDownloadUrl(Long id, String type) {
    DownloadTarget target = resolveDownloadTarget(id, type);
    if (storageClient.supportsPresign()) {
      String disposition =
          ContentDisposition.attachment()
              .filename(target.filename(), StandardCharsets.UTF_8)
              .build()
              .toString();
      String url =
          storageClient.presignGetUrl(target.bucket(), target.key(), disposition, PRESIGN_TTL);
      return new GisDatasetDownloadUrlResponse(
          url, target.filename(), PRESIGN_TTL.toSeconds(), target.fileSizeBytes(), "presigned");
    }
    String proxyUrl = "/api/v1/admin/datasets/" + id + "/download?type=" + target.normalizedType();
    return new GisDatasetDownloadUrlResponse(
        proxyUrl, target.filename(), 0L, target.fileSizeBytes(), "proxy");
  }

  @Override
  @Transactional(readOnly = true)
  public DatasetDownloadStream openDownloadStream(Long id, String type) throws IOException {
    DownloadTarget target = resolveDownloadTarget(id, type);
    InputStream stream = storageClient.getObject(target.bucket(), target.key());
    return new DatasetDownloadStream(target.filename(), target.fileSizeBytes(), stream);
  }

  private DownloadTarget resolveDownloadTarget(Long id, String type) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    String normalizedType =
        type == null || type.isBlank() ? "raw" : type.trim().toLowerCase(Locale.ROOT);
    String bucket;
    String key;
    Long fileSizeBytes;
    if ("raw".equals(normalizedType)) {
      if (dataset.getRawKey() == null || dataset.getRawKey().isBlank()) {
        throw new BizException(ErrorCode.NOT_FOUND, "该数据集暂无可下载的原始文件");
      }
      bucket = s3Props.getRawBucket();
      key = ObjectStorageClient.validateRelativeKey(dataset.getRawKey());
      fileSizeBytes = dataset.getFileSizeBytes();
    } else if ("artifact".equals(normalizedType)) {
      String artifactKey = dataset.getArtifactKey();
      if (artifactKey == null || artifactKey.isBlank()) {
        throw new BizException(ErrorCode.VALIDATION, "该数据集当前没有可直接下载的处理结果文件，请下载原始文件");
      }
      String safeArtifactKey = ObjectStorageClient.validateRelativeKey(artifactKey);
      String ext = extractSafeExtension(safeArtifactKey);
      if (!SINGLE_FILE_ARTIFACT_EXTENSIONS.contains(ext)) {
        throw new BizException(ErrorCode.VALIDATION, "该数据集当前没有可直接下载的处理结果文件，请下载原始文件");
      }
      bucket = artifactBucket(dataset.getCategory());
      key = safeArtifactKey;
      fileSizeBytes = null;
    } else {
      throw new BizException(ErrorCode.VALIDATION, "下载类型仅支持原始文件或处理结果");
    }
    String filename = buildDownloadFilename(dataset.getId(), dataset.getName(), key);
    return new DownloadTarget(normalizedType, bucket, key, filename, fileSizeBytes);
  }

  private static String buildDownloadFilename(Long datasetId, String datasetName, String key) {
    String cleaned =
        datasetName == null ? "" : datasetName.replaceAll("[\\\\/:*?\"<>|\\r\\n]", "_").trim();
    if (cleaned.isEmpty()) {
      cleaned = "dataset-" + datasetId;
    }
    String ext = extractSafeExtension(key);
    if (!ext.isEmpty() && !cleaned.toLowerCase(Locale.ROOT).endsWith(ext)) {
      return cleaned + ext;
    }
    return cleaned;
  }

  private record DownloadTarget(
      String normalizedType, String bucket, String key, String filename, Long fileSizeBytes) {}

  @Override
  @Transactional
  public void delete(Long id) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    datasetMapper.deleteById(id);
    if (dataset.getRawKey() != null && !dataset.getRawKey().isBlank()) {
      storageClient.deleteObject(s3Props.getRawBucket(), dataset.getRawKey());
    }
    if (dataset.getArtifactKey() != null && !dataset.getArtifactKey().isBlank()) {
      storageClient.deleteObject(artifactBucket(dataset.getCategory()), dataset.getArtifactKey());
    }
  }

  private Map<Long, String> loadFolderNames(List<GisDataset> datasets) {
    Set<Long> folderIds =
        datasets.stream()
            .map(GisDataset::getFolderId)
            .filter(Objects::nonNull)
            .collect(Collectors.toSet());
    if (folderIds.isEmpty()) {
      return Map.of();
    }
    Map<Long, String> resolved = folderService.resolveFolderNames(folderIds);
    return resolved == null ? Map.of() : resolved;
  }

  private static String resolveFolderName(Map<Long, String> folderNames, Long folderId) {
    if (folderId == null || folderNames == null || folderNames.isEmpty()) {
      return null;
    }
    return folderNames.get(folderId);
  }

  private String artifactBucket(String category) {
    return switch (category) {
      case "terrain" -> s3Props.getTerrainBucket();
      case "model_3d", "geology" -> s3Props.getModelsBucket();
      case "gravity_field" -> s3Props.getGravityBucket();
      default -> s3Props.getCogBucket();
    };
  }

  private static String extractSafeExtension(String filename) {
    if (filename == null || filename.isBlank()) {
      return "";
    }
    int dot = filename.lastIndexOf('.');
    if (dot < 0 || dot == filename.length() - 1) {
      return "";
    }
    String ext = filename.substring(dot + 1).toLowerCase(Locale.ROOT);
    return ext.matches("^[a-z0-9]{1,10}$") ? "." + ext : "";
  }

  private static GisDatasetView toView(GisDataset dataset, String folderName) {
    return new GisDatasetView(
        dataset.getId(),
        dataset.getTenantId(),
        dataset.getFolderId(),
        folderName,
        dataset.getSourceDatasetId(),
        dataset.getName(),
        dataset.getCategory(),
        dataset.getRawKey(),
        dataset.getFileSizeBytes(),
        dataset.getArtifactKey(),
        dataset.getTableName(),
        dataset.getSrid(),
        CrsCatalog.resolveDisplayName(dataset.getSrid()),
        dataset.getBbox(),
        dataset.getCenterLng(),
        dataset.getCenterLat(),
        dataset.getCenterAlt(),
        dataset.getMetaJson(),
        dataset.getStatus(),
        dataset.getCreatedAt(),
        dataset.getUpdatedAt());
  }
}
