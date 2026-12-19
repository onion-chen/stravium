package com.onion.codelab.service.open.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.onion.codelab.entity.admin.GisDataset;
import com.onion.codelab.entity.admin.GisLayer;
import com.onion.codelab.entity.open.vo.GisLayerPublicView;
import com.onion.codelab.mapper.admin.GisDatasetMapper;
import com.onion.codelab.mapper.admin.GisLayerMapper;
import com.onion.codelab.service.open.GisLayerPublicService;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 公开 GIS 图层目录实现：仅返回 {@code enabled=true AND visibility='public'} 的图层。 */
@Service
public class GisLayerPublicServiceImpl implements GisLayerPublicService {

  private final GisLayerMapper layerMapper;
  private final GisDatasetMapper datasetMapper;
  private final String mapBaseUrl;

  public GisLayerPublicServiceImpl(
      GisLayerMapper layerMapper,
      GisDatasetMapper datasetMapper,
      @Value("${app.map.public-base-url:}") String mapBaseUrl) {
    this.layerMapper = layerMapper;
    this.datasetMapper = datasetMapper;
    this.mapBaseUrl = normalizeBaseUrl(mapBaseUrl);
  }

  @Override
  @Transactional(readOnly = true)
  public List<GisLayerPublicView> listPublicLayers() {
    List<GisLayer> layers =
        layerMapper.selectList(
            new LambdaQueryWrapper<GisLayer>()
                .eq(GisLayer::getEnabled, true)
                .eq(GisLayer::getVisibility, "public")
                .orderByDesc(GisLayer::getId));
    if (layers.isEmpty()) {
      return List.of();
    }
    Set<Long> datasetIds = layers.stream().map(GisLayer::getDatasetId).collect(Collectors.toSet());
    Map<Long, GisDataset> datasetMap =
        datasetMapper.selectByIds(datasetIds).stream()
            .collect(Collectors.toMap(GisDataset::getId, Function.identity()));

    return layers.stream()
        .map(layer -> {
          GisDataset dataset = datasetMap.get(layer.getDatasetId());
          int version = layer.getStyleVersion() == null ? 1 : layer.getStyleVersion();
          String tileTemplate =
              mapBaseUrl + "/tiles/" + layer.getSlug() + "/{z}/{x}/{y}.png?v=" + version;
          String wmsUrl = mapBaseUrl + "/ogc/wms?layers=" + layer.getSlug();
          return new GisLayerPublicView(
              layer.getId(),
              layer.getSlug(),
              layer.getName(),
              dataset == null ? null : dataset.getDataType(),
              dataset == null ? null : dataset.getBbox(),
              version,
              layer.getMinZoom(),
              layer.getMaxZoom(),
              tileTemplate,
              wmsUrl);
        })
        .toList();
  }

  private static String normalizeBaseUrl(String baseUrl) {
    if (baseUrl == null || baseUrl.isBlank()) {
      return "";
    }
    String trimmed = baseUrl.trim();
    return trimmed.endsWith("/") ? trimmed.substring(0, trimmed.length() - 1) : trimmed;
  }
}
