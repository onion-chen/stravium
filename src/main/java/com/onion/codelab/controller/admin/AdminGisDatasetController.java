package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.GisDatasetCreateRequest;
import com.onion.codelab.entity.admin.dto.GisPresignUploadRequest;
import com.onion.codelab.entity.admin.vo.GisDatasetView;
import com.onion.codelab.entity.admin.vo.GisPresignUploadResponse;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.service.admin.GisDatasetAdminService;
import jakarta.validation.Valid;
import java.io.IOException;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

/** 管理端 GIS 数据集接口：元数据管理、小文件直传与大文件预签名上传。 */
@RestController
@RequestMapping("/api/v1/admin/gis/datasets")
public class AdminGisDatasetController {

  private final GisDatasetAdminService datasetService;

  public AdminGisDatasetController(GisDatasetAdminService datasetService) {
    this.datasetService = datasetService;
  }

  /** 分页查询数据集。 */
  @GetMapping
  public ApiResponse<PageResult<GisDatasetView>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String status,
      @RequestParam(required = false) String dataType) {
    return ApiResponse.ok(datasetService.list(page, size, status, dataType));
  }

  /** 查询数据集详情。 */
  @GetMapping("/{id}")
  public ApiResponse<GisDatasetView> get(@PathVariable Long id) {
    return ApiResponse.ok(datasetService.get(id));
  }

  /** 创建数据集记录（大文件预签名上传完成后确认）。 */
  @PostMapping
  public ApiResponse<GisDatasetView> create(@Valid @RequestBody GisDatasetCreateRequest request) {
    return ApiResponse.ok(datasetService.create(request));
  }

  /** 小文件直传至 gis-raw 并创建数据集记录。 */
  @PostMapping("/upload")
  public ApiResponse<GisDatasetView> uploadRaw(
      @RequestParam String name,
      @RequestParam String dataType,
      @RequestParam("file") MultipartFile file)
      throws IOException {
    return ApiResponse.ok(datasetService.uploadRaw(name, dataType, file));
  }

  /** 签发大文件预签名 PUT 上传地址。 */
  @PostMapping("/presign")
  public ApiResponse<GisPresignUploadResponse> presign(
      @Valid @RequestBody GisPresignUploadRequest request) {
    return ApiResponse.ok(datasetService.presignUpload(request));
  }

  /** 删除数据集。 */
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    datasetService.delete(id);
    return ApiResponse.ok(null);
  }
}
