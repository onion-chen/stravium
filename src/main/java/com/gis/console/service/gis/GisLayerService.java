package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
import com.gis.console.entity.gis.vo.GisLayerLegendView;
import com.gis.console.entity.gis.vo.GisLayerPreviewView;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import java.util.List;

/** GIS 图层发布、样式与公开目录服务接口。 */
public interface GisLayerService {

  PageResult<GisLayerAdminView> list(
      int page,
      int size,
      String serviceType,
      String visibility,
      Boolean enabled,
      Long folderId,
      boolean includeSubfolders);

  List<GisLayerPublicView> listPublicLayers();

  List<GisLayerPublicView> listPublicLayers(
      String apiKey, Long folderId, boolean includeSubfolders);

  /** 根据 API Key 获取数据服务目录，支持 tree 目录树模式与 flat 平铺列表模式并强制分页限制单次返回量。 */
  GisCatalogResponse getApiKeyCatalog(
      String apiKey,
      String mode,
      int page,
      int size,
      Long folderId,
      boolean includeSubfolders,
      String serviceType,
      String keyword);

  List<GisLayerPreviewView> listPreviewLayers(
      String serviceType, String visibility, Long folderId, boolean includeSubfolders);

  GisLayerAdminView get(Long id);

  /** 获取指定图层的自动图例（管理端接口）。 */
  GisLayerLegendView getAdminLegend(Long id);

  /** 获取指定 slug 图层的自动图例（开放端接口，匿名仅公开，携带有效 X-API-Key 叠加已授权私有）。 */
  GisLayerLegendView getPublicLegend(String slug, String apiKey);

  GisLayerAdminView create(GisLayerSaveRequest request);

  GisLayerAdminView update(Long id, GisLayerSaveRequest request);

  int batchMove(GisBatchMoveFolderRequest request);

  void delete(Long id);
}
