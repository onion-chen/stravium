package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisDatasetCreateRequest;
import com.gis.console.entity.gis.dto.GisDatasetUpdateRequest;
import com.gis.console.entity.gis.dto.GisPresignUploadRequest;
import com.gis.console.entity.gis.vo.GisDatasetDownloadUrlResponse;
import com.gis.console.entity.gis.vo.GisDatasetView;
import com.gis.console.entity.gis.vo.GisPresignUploadResponse;
import com.gis.console.service.gis.GisDatasetService;
import io.swagger.v3.oas.annotations.Operation;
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
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String category,
      @RequestParam(required = false) String status,
      @RequestParam(required = false) String q,
      @RequestParam(required = false) Long folderId,
      @RequestParam(defaultValue = "false") boolean includeSubfolders) {
    return ApiResponse.ok(
        datasetService.list(page, size, category, status, q, folderId, includeSubfolders));
  }

  @Operation(summary = "获取数据集详情")
  @GetMapping("/{id}")
  public ApiResponse<GisDatasetView> get(@PathVariable Long id) {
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
      @PathVariable Long id, @Valid @RequestBody GisDatasetUpdateRequest request) {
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
      @RequestParam String name,
      @RequestParam String category,
      @RequestParam("file") MultipartFile file,
      @RequestParam(required = false) Long folderId)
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
      @PathVariable Long id, @RequestParam(defaultValue = "raw") String type) {
    return ApiResponse.ok(datasetService.resolveDownloadUrl(id, type));
  }

  /** 流式下载数据集文件（原始文件或单文件处理结果）。 */
  @Operation(summary = "流式下载数据集文件")
  @GetMapping("/{id}/download")
  public ResponseEntity<InputStreamResource> download(
      @PathVariable Long id, @RequestParam(defaultValue = "raw") String type) throws IOException {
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

  @Operation(summary = "删除数据集")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    datasetService.delete(id);
    return ApiResponse.ok(null);
  }
}
