package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.page.PageQuery;
import com.onion.codelab.common.page.PageUtils;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.dto.GisDatasetCreateRequest;
import com.onion.codelab.entity.admin.dto.GisPresignUploadRequest;
import com.onion.codelab.entity.admin.vo.GisDatasetView;
import com.onion.codelab.entity.admin.vo.GisPresignUploadResponse;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.mapper.admin.GisDatasetMapper;
import com.onion.codelab.service.admin.GisDatasetAdminService;
import com.onion.codelab.storage.ObjectStorageClient;
import com.onion.codelab.storage.StorageProperties;
import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.util.Locale;
import java.util.UUID;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.multipart.MultipartFile;

/** 管理端 GIS 数据集业务实现：维护元数据、直传 raw 文件与签发预签名上传 URL。 */
@Service
public class GisDatasetAdminServiceImpl implements GisDatasetAdminService {

  private static final Duration PRESIGN_TTL = Duration.ofMinutes(15);

  private final GisDatasetMapper datasetMapper;
  private final ObjectStorageClient storageClient;
  private final String rawBucket;
  private final String cogBucket;

  public GisDatasetAdminServiceImpl(
      GisDatasetMapper datasetMapper,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties) {
    this.datasetMapper = datasetMapper;
    this.storageClient = storageClient;
    this.rawBucket = storageProperties.getS3().getRawBucket();
    this.cogBucket = storageProperties.getS3().getCogBucket();
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisDatasetView> list(int page, int size, String status, String dataType) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisDataset> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(status != null && !status.isBlank(), GisDataset::getStatus, status);
    wrapper.eq(dataType != null && !dataType.isBlank(), GisDataset::getDataType, dataType);
    wrapper.orderByDesc(GisDataset::getUpdatedAt).orderByDesc(GisDataset::getId);
    IPage<GisDataset> result = datasetMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, GisDatasetAdminServiceImpl::toView);
  }

  @Override
  @Transactional(readOnly = true)
  public GisDatasetView get(Long id) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    return toView(dataset);
  }

  @Override
  @Transactional
  public GisDatasetView create(GisDatasetCreateRequest request) {
    String safeRawKey = ObjectStorageClient.validateRelativeKey(request.rawKey());
    GisDataset dataset = new GisDataset();
    dataset.setTenantId(0L);
    dataset.setName(request.name().trim());
    dataset.setDataType(request.dataType().trim());
    dataset.setRawKey(safeRawKey);
    dataset.setMetaJson("{}");
    dataset.setStatus("processing");
    datasetMapper.insert(dataset);
    return toView(datasetMapper.selectById(dataset.getId()));
  }

  @Override
  @Transactional
  public GisDatasetView uploadRaw(String name, String dataType, MultipartFile file)
      throws IOException {
    if (name == null || name.isBlank()) {
      throw new BizException(ErrorCode.VALIDATION, "数据集名称不能为空");
    }
    if (!"vector".equals(dataType) && !"raster".equals(dataType)) {
      throw new BizException(ErrorCode.VALIDATION, "dataType 仅支持 vector 或 raster");
    }
    if (file == null || file.isEmpty()) {
      throw new BizException(ErrorCode.VALIDATION, "上传文件不能为空");
    }
    String ext = extractSafeExtension(file.getOriginalFilename());
    String rawKey = "raw/" + UUID.randomUUID().toString().replace("-", "") + ext;
    try (InputStream input = file.getInputStream()) {
      storageClient.putObject(rawBucket, rawKey, input, file.getSize(), file.getContentType());
    }
    return create(new GisDatasetCreateRequest(name.trim(), dataType, rawKey));
  }

  @Override
  public GisPresignUploadResponse presignUpload(GisPresignUploadRequest request) {
    String ext = extractSafeExtension(request.filename());
    String rawKey = "raw/" + UUID.randomUUID().toString().replace("-", "") + ext;
    String url = storageClient.presignPutUrl(rawBucket, rawKey, request.contentType(), PRESIGN_TTL);
    return new GisPresignUploadResponse(rawKey, url, PRESIGN_TTL.toSeconds());
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisDataset dataset = datasetMapper.selectById(id);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    datasetMapper.deleteById(id);
    if (dataset.getRawKey() != null && !dataset.getRawKey().isBlank()) {
      storageClient.deleteObject(rawBucket, dataset.getRawKey());
    }
    if (dataset.getCogKey() != null && !dataset.getCogKey().isBlank()) {
      storageClient.deleteObject(cogBucket, dataset.getCogKey());
    }
  }

  /** 仅提取受控的小写扩展名，消除用户原始文件名带来的路径穿越风险。 */
  private static String extractSafeExtension(String filename) {
    if (filename == null || filename.isBlank()) {
      return "";
    }
    int dot = filename.lastIndexOf('.');
    if (dot < 0 || dot == filename.length() - 1) {
      return "";
    }
    String ext = filename.substring(dot + 1).toLowerCase(Locale.ROOT);
    if (!ext.matches("^[a-z0-9]{1,10}$")) {
      return "";
    }
    return "." + ext;
  }

  private static GisDatasetView toView(GisDataset dataset) {
    return new GisDatasetView(
        dataset.getId(),
        dataset.getTenantId(),
        dataset.getName(),
        dataset.getDataType(),
        dataset.getRawKey(),
        dataset.getCogKey(),
        dataset.getTableName(),
        dataset.getSrid(),
        dataset.getBbox(),
        dataset.getMetaJson(),
        dataset.getStatus(),
        dataset.getCreatedAt(),
        dataset.getUpdatedAt());
  }
}
