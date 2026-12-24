package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.entity.gis.vo.GisPresignUploadResponse;
import java.io.IOException;
import org.springframework.web.multipart.MultipartFile;

/** GIS 统一资产数据集服务接口。 */
public interface GisDatasetService {

  PageResult<GisDatasetView> list(
      int page,
      int size,
      String category,
      String status,
      String q,
      Long folderId,
      boolean includeSubfolders);

  GisDatasetView get(Long id);

  GisDatasetView create(GisDatasetCreateRequest request);

  GisDatasetView update(Long id, GisDatasetUpdateRequest request);

  int batchMove(GisBatchMoveFolderRequest request);

  GisDatasetView uploadRaw(String name, String category, MultipartFile file, Long folderId)
      throws IOException;

  GisPresignUploadResponse presignUpload(GisPresignUploadRequest request);

  void delete(Long id);
}
