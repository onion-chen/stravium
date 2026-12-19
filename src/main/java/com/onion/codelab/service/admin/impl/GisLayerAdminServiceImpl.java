package com.onion.codelab.service.admin.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.common.page.PageQuery;
import com.onion.codelab.common.page.PageUtils;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.GisLayer;
import com.onion.codelab.entity.admin.dto.GisLayerSaveRequest;
import com.onion.codelab.entity.admin.dto.GisStyleConfig;
import com.onion.codelab.entity.admin.vo.GisLayerAdminView;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.mapper.admin.GisDatasetMapper;
import com.onion.codelab.mapper.admin.GisLayerMapper;
import com.onion.codelab.service.admin.GisLayerAdminService;
import com.onion.codelab.storage.ObjectStorageClient;
import com.onion.codelab.storage.StorageProperties;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 管理端 GIS 图层发布实现：仅允许基于 {@code ready} 数据集发布图层；变更样式时生成安全 Mapnik XML 写入 RustFS 并原子递增 {@code
 * styleVersion}。
 */
@Service
public class GisLayerAdminServiceImpl implements GisLayerAdminService {

  private final GisLayerMapper layerMapper;
  private final GisDatasetMapper datasetMapper;
  private final MapnikStyleBuilder styleBuilder;
  private final ObjectStorageClient storageClient;
  private final String stylesBucket;

  public GisLayerAdminServiceImpl(
      GisLayerMapper layerMapper,
      GisDatasetMapper datasetMapper,
      MapnikStyleBuilder styleBuilder,
      ObjectStorageClient storageClient,
      StorageProperties storageProperties) {
    this.layerMapper = layerMapper;
    this.datasetMapper = datasetMapper;
    this.styleBuilder = styleBuilder;
    this.storageClient = storageClient;
    this.stylesBucket = storageProperties.getS3().getStylesBucket();
  }

  @Override
  @Transactional(readOnly = true)
  public PageResult<GisLayerAdminView> list(
      int page, int size, String visibility, Boolean enabled) {
    PageQuery query = PageQuery.of(page, size);
    LambdaQueryWrapper<GisLayer> wrapper = new LambdaQueryWrapper<>();
    wrapper.eq(visibility != null && !visibility.isBlank(), GisLayer::getVisibility, visibility);
    wrapper.eq(enabled != null, GisLayer::getEnabled, enabled);
    wrapper.orderByDesc(GisLayer::getUpdatedAt).orderByDesc(GisLayer::getId);
    IPage<GisLayer> result = layerMapper.selectPage(query.toPage(), wrapper);
    return PageUtils.of(result, GisLayerAdminServiceImpl::toView);
  }

  @Override
  @Transactional(readOnly = true)
  public GisLayerAdminView get(Long id) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    return toView(layer);
  }

  @Override
  @Transactional
  public GisLayerAdminView create(GisLayerSaveRequest request) {
    GisDataset dataset = requireReadyDataset(request.datasetId());
    String slug = request.slug().trim();
    ensureSlugAvailable(slug, null);
    int minZoom = request.minZoom() == null ? 0 : request.minZoom();
    int maxZoom = request.maxZoom() == null ? 18 : request.maxZoom();
    if (minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, "minZoom 不能大于 maxZoom");
    }

    GisLayer layer = new GisLayer();
    layer.setTenantId(dataset.getTenantId() == null ? 0L : dataset.getTenantId());
    layer.setDatasetId(dataset.getId());
    layer.setSlug(slug);
    layer.setName(request.name().trim());
    layer.setStyleVersion(1);
    layer.setVisibility(request.visibility() == null ? "public" : request.visibility());
    layer.setMinZoom(minZoom);
    layer.setMaxZoom(maxZoom);
    layer.setEnabled(request.enabled() == null || request.enabled());
    layerMapper.insert(layer);

    if (request.style() != null) {
      String styleKey = persistStyleXml(layer.getId(), 1, dataset, request.style(), slug);
      layer.setStyleKey(styleKey);
      layerMapper.updateById(layer);
    }
    return toView(layerMapper.selectById(layer.getId()));
  }

  @Override
  @Transactional
  public GisLayerAdminView update(Long id, GisLayerSaveRequest request) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    GisDataset dataset = requireReadyDataset(request.datasetId());
    String slug = request.slug().trim();
    ensureSlugAvailable(slug, id);
    int minZoom = request.minZoom() == null ? layer.getMinZoom() : request.minZoom();
    int maxZoom = request.maxZoom() == null ? layer.getMaxZoom() : request.maxZoom();
    if (minZoom > maxZoom) {
      throw new BizException(ErrorCode.VALIDATION, "minZoom 不能大于 maxZoom");
    }

    layer.setDatasetId(dataset.getId());
    layer.setSlug(slug);
    layer.setName(request.name().trim());
    if (request.visibility() != null) {
      layer.setVisibility(request.visibility());
    }
    layer.setMinZoom(minZoom);
    layer.setMaxZoom(maxZoom);
    if (request.enabled() != null) {
      layer.setEnabled(request.enabled());
    }
    if (request.style() != null) {
      int nextVersion = (layer.getStyleVersion() == null ? 1 : layer.getStyleVersion()) + 1;
      String styleKey = persistStyleXml(id, nextVersion, dataset, request.style(), slug);
      layer.setStyleKey(styleKey);
      layer.setStyleVersion(nextVersion);
    }
    layer.setUpdatedAt(OffsetDateTime.now());
    layerMapper.updateById(layer);
    return toView(layer);
  }

  @Override
  @Transactional
  public void delete(Long id) {
    GisLayer layer = layerMapper.selectById(id);
    if (layer == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "图层不存在");
    }
    layerMapper.deleteById(id);
    if (layer.getStyleKey() != null && !layer.getStyleKey().isBlank()) {
      storageClient.deleteObject(stylesBucket, layer.getStyleKey());
    }
  }

  private GisDataset requireReadyDataset(Long datasetId) {
    GisDataset dataset = datasetMapper.selectById(datasetId);
    if (dataset == null) {
      throw new BizException(ErrorCode.NOT_FOUND, "数据集不存在");
    }
    if (!"ready".equals(dataset.getStatus())) {
      throw new BizException(ErrorCode.VALIDATION, "仅 ready 状态的数据集允许发布图层");
    }
    return dataset;
  }

  private void ensureSlugAvailable(String slug, Long excludeId) {
    LambdaQueryWrapper<GisLayer> wrapper =
        new LambdaQueryWrapper<GisLayer>()
            .eq(GisLayer::getSlug, slug)
            .ne(excludeId != null, GisLayer::getId, excludeId);
    if (layerMapper.selectCount(wrapper) > 0) {
      throw new BizException(ErrorCode.CONFLICT, "图层 slug 已存在");
    }
  }

  private String persistStyleXml(
      Long layerId, int version, GisDataset dataset, GisStyleConfig style, String slug) {
    String xml = styleBuilder.build(dataset, style, slug);
    byte[] bytes = xml.getBytes(StandardCharsets.UTF_8);
    String styleKey = "styles/layer_" + layerId + "_v" + version + ".xml";
    try {
      storageClient.putObject(
          stylesBucket, styleKey, new ByteArrayInputStream(bytes), bytes.length, "application/xml");
    } catch (IOException ex) {
      throw new BizException(ErrorCode.INTERNAL, "样式文件写入对象存储失败");
    }
    return styleKey;
  }

  private static GisLayerAdminView toView(GisLayer layer) {
    return new GisLayerAdminView(
        layer.getId(),
        layer.getTenantId(),
        layer.getDatasetId(),
        layer.getSlug(),
        layer.getName(),
        layer.getStyleKey(),
        layer.getStyleVersion(),
        layer.getVisibility(),
        layer.getMinZoom(),
        layer.getMaxZoom(),
        layer.getEnabled(),
        layer.getCreatedAt(),
        layer.getUpdatedAt());
  }
}
