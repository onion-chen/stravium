package com.gis.console.service.gis;

import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.vo.GisDatasetDownloadUrlResponse;
import com.gis.console.entity.gis.vo.GisDatasetFieldStatsView;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.entity.gis.vo.GisPresignUploadResponse;
import java.io.IOException;
import java.io.InputStream;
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

  /** 解析数据集文件下载地址（S3 返回预签名直链，本地模式返回后端代理下载路径）。 */
  GisDatasetDownloadUrlResponse resolveDownloadUrl(Long id, String type);

  /** 打开数据集文件下载流（用于代理下载或本地存储模式）。 */
  DatasetDownloadStream openDownloadStream(Long id, String type) throws IOException;

  /**
   * 统计已就绪矢量数据集指定属性字段的值分布（用于分类渲染与分级渲染自动生成）。
   *
   * @param id 数据集 ID
   * @param field 字段名称
   * @param mode 统计模式：auto / distinct / range
   * @param classes 分级数量，范围 2–20
   * @param limit 唯一值返回上限，范围 1–100
   * @return 字段统计视图
   */
  GisDatasetFieldStatsView getFieldStats(
      Long id, String field, String mode, int classes, int limit);

  void delete(Long id);

  /** 数据集下载流句柄。 */
  record DatasetDownloadStream(String filename, Long contentLength, InputStream inputStream) {}
}
