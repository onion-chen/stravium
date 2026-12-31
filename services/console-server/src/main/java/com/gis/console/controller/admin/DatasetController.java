package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.vo.GisDatasetDownloadUrlResponse;
import com.gis.console.entity.gis.vo.GisDatasetFieldStatsView;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.entity.gis.vo.GisPresignUploadResponse;
import com.gis.console.service.gis.GisDatasetService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.springframework.core.io.InputStreamResource;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

/** 管理端 GIS 资产数据集接口：矢量、影像、地形、三维模型统一目录管理。 */
@Tag(name = "空间数据集管理", description = "矢量、影像、地形、三维模型与地质数据集的上传、查询与管理")
@RestController
@RequestMapping("/api/v1/admin/datasets")
public class DatasetController {

  private final GisDatasetService datasetService;

  public DatasetController(GisDatasetService datasetService) {
    this.datasetService = datasetService;
  }

  @Operation(summary = "分页查询数据集列表")
  @GetMapping
  public ApiResponse<PageResult<GisDatasetView>> list(
      @Parameter(description = "页码，从 1 开始，默认 1") @RequestParam(defaultValue = "1") int page,
      @Parameter(description = "每页条数，默认 10") @RequestParam(defaultValue = "10") int size,
      @Parameter(description = "按数据类别筛选：vector、imagery、terrain、model_3d、gravity_field、geology")
          @RequestParam(required = false)
          String category,
      @Parameter(description = "按数据集状态筛选，如 uploaded、processing、ready、failed")
          @RequestParam(required = false)
          String status,
      @Parameter(description = "按数据集名称关键字模糊搜索") @RequestParam(required = false) String q,
      @Parameter(description = "按所属文件夹 ID 筛选，0 表示根目录/未分类") @RequestParam(required = false)
          Long folderId,
      @Parameter(description = "指定文件夹时是否包含子文件夹中的数据，默认 false") @RequestParam(defaultValue = "false")
          boolean includeSubfolders) {
    return ApiResponse.ok(
        datasetService.list(page, size, category, status, q, folderId, includeSubfolders));
  }

  @Operation(summary = "获取数据集详情")
  @GetMapping("/{id}")
  public ApiResponse<GisDatasetView> get(@Parameter(description = "数据集 ID") @PathVariable Long id) {
    return ApiResponse.ok(datasetService.get(id));
  }

  @Operation(summary = "登记新数据集")
  @PostMapping
  public ApiResponse<GisDatasetView> create(@Valid @RequestBody GisDatasetCreateRequest request) {
    return ApiResponse.ok(datasetService.create(request));
  }

  @Operation(summary = "更新数据集信息")
  @PatchMapping("/{id}")
  public ApiResponse<GisDatasetView> update(
      @Parameter(description = "数据集 ID") @PathVariable Long id,
      @Valid @RequestBody GisDatasetUpdateRequest request) {
    return ApiResponse.ok(datasetService.update(id, request));
  }

  @Operation(summary = "批量移动数据集到文件夹")
  @PostMapping("/move")
  public ApiResponse<Map<String, Integer>> move(
      @Valid @RequestBody GisBatchMoveFolderRequest request) {
    int moved = datasetService.batchMove(request);
    return ApiResponse.ok(Map.of("moved", moved));
  }

  @Operation(summary = "上传原始数据文件")
  @PostMapping("/upload")
  public ApiResponse<GisDatasetView> uploadRaw(
      @Parameter(description = "数据集显示名称") @RequestParam String name,
      @Parameter(description = "数据类别：vector、imagery、terrain、model_3d、gravity_field 或 geology")
          @RequestParam
          String category,
      @Parameter(description = "待上传的原始数据文件") @RequestParam("file") MultipartFile file,
      @Parameter(description = "归属的逻辑文件夹 ID，不传归入根目录") @RequestParam(required = false) Long folderId)
      throws IOException {
    return ApiResponse.ok(datasetService.uploadRaw(name, category, file, folderId));
  }

  @Operation(summary = "获取直传预签名地址")
  @PostMapping("/presign")
  public ApiResponse<GisPresignUploadResponse> presign(
      @Valid @RequestBody GisPresignUploadRequest request) {
    return ApiResponse.ok(datasetService.presignUpload(request));
  }

  /** 获取数据集文件下载地址（S3 返回预签名直链，本地存储返回后端代理下载路径）。 */
  @Operation(summary = "获取数据集文件下载地址")
  @GetMapping("/{id}/download-url")
  public ApiResponse<GisDatasetDownloadUrlResponse> downloadUrl(
      @Parameter(description = "数据集 ID") @PathVariable Long id,
      @Parameter(description = "下载文件类型：raw 原始文件，默认；或 artifact 处理结果文件")
          @RequestParam(defaultValue = "raw")
          String type) {
    return ApiResponse.ok(datasetService.resolveDownloadUrl(id, type));
  }

  /** 流式下载数据集文件（原始文件或单文件处理结果）。 */
  @Operation(summary = "流式下载数据集文件")
  @GetMapping("/{id}/download")
  public ResponseEntity<InputStreamResource> download(
      @Parameter(description = "数据集 ID") @PathVariable Long id,
      @Parameter(description = "下载文件类型：raw 原始文件，默认；或 artifact 处理结果文件")
          @RequestParam(defaultValue = "raw")
          String type)
      throws IOException {
    GisDatasetService.DatasetDownloadStream download = datasetService.openDownloadStream(id, type);
    ContentDisposition disposition =
        ContentDisposition.attachment()
            .filename(download.filename(), StandardCharsets.UTF_8)
            .build();
    ResponseEntity.BodyBuilder builder =
        ResponseEntity.ok()
            .header(HttpHeaders.CONTENT_DISPOSITION, disposition.toString())
            .contentType(MediaType.APPLICATION_OCTET_STREAM);
    if (download.contentLength() != null && download.contentLength() > 0) {
      builder.contentLength(download.contentLength());
    }
    return builder.body(new InputStreamResource(download.inputStream()));
  }

  @Operation(summary = "统计矢量数据集指定字段的值分布（支撑分类与分级渲染）")
  @GetMapping("/{id}/field-stats")
  public ApiResponse<GisDatasetFieldStatsView> fieldStats(
      @Parameter(description = "数据集 ID") @PathVariable Long id,
      @Parameter(description = "要统计的属性字段名") @RequestParam String field,
      @Parameter(description = "统计模式：auto 自动识别（默认）、distinct 唯一值统计、range 数值分级统计")
          @RequestParam(defaultValue = "auto")
          String mode,
      @Parameter(description = "分级数量，范围 2–20，默认 5") @RequestParam(defaultValue = "5") int classes,
      @Parameter(description = "唯一值列表返回上限，范围 1–100，默认 20") @RequestParam(defaultValue = "20")
          int limit) {
    return ApiResponse.ok(datasetService.getFieldStats(id, field, mode, classes, limit));
  }

  @Operation(summary = "删除数据集")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@Parameter(description = "数据集 ID") @PathVariable Long id) {
    datasetService.delete(id);
    return ApiResponse.ok(null);
  }
}
