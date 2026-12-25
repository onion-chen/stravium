package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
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

  List<GisLayerPreviewView> listPreviewLayers(
      String serviceType, String visibility, Long folderId, boolean includeSubfolders);

  GisLayerAdminView get(Long id);

  GisLayerAdminView create(GisLayerSaveRequest request);

  GisLayerAdminView update(Long id, GisLayerSaveRequest request);

  int batchMove(GisBatchMoveFolderRequest request);

  void delete(Long id);
}
