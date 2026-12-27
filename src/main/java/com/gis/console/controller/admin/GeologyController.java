package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GeologyValidateRequest;
import com.gis.console.entity.gis.vo.GeologyValidateView;
import com.gis.console.service.gis.GeologyBoreholeService;
import com.gis.console.service.gis.GeologyBoreholeService.TemplateFile;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

/** 管理端钻孔模板下载与质检预览接口。 */
@Tag(name = "地质钻孔质检与模板", description = "下载钻孔数据模板与上传质检预览")
@RestController
@RequestMapping("/api/v1/admin/geology")
public class GeologyController {

  private final GeologyBoreholeService boreholeService;

  public GeologyController(GeologyBoreholeService boreholeService) {
    this.boreholeService = boreholeService;
  }

  @Operation(summary = "下载钻孔数据模板")
  @GetMapping("/templates/{format}")
  public ResponseEntity<byte[]> downloadTemplate(
      @Parameter(description = "模板文件格式：xlsx 或 csv") @PathVariable String format) {
    TemplateFile file = boreholeService.generateTemplate(format);
    ContentDisposition disposition =
        ContentDisposition.attachment().filename(file.filename()).build();
    return ResponseEntity.ok()
        .header(HttpHeaders.CONTENT_DISPOSITION, disposition.toString())
        .contentType(MediaType.parseMediaType(file.contentType()))
        .body(file.content());
  }

  @Operation(summary = "钻孔数据质检预览")
  @PostMapping(value = "/validate", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GeologyValidateView> validateMultipart(
      @Parameter(description = "待质检的钻孔数据文件，与 datasetId 二选一")
          @RequestParam(value = "file", required = false)
          MultipartFile file,
      @Parameter(description = "已上传的钻孔数据集 ID，与 file 二选一")
          @RequestParam(value = "datasetId", required = false)
          Long datasetId,
      @Parameter(description = "钻孔点位坐标系 EPSG 编号，如 4547、4490，范围 2000–100000") @RequestParam("srid")
          Integer srid) {
    return ApiResponse.ok(boreholeService.validateUpload(file, datasetId, srid));
  }

  @Operation(summary = "钻孔数据质检预览")
  @PostMapping(value = "/validate", consumes = MediaType.APPLICATION_JSON_VALUE)
  public ApiResponse<GeologyValidateView> validateJson(
      @Valid @RequestBody GeologyValidateRequest request) {
    return ApiResponse.ok(boreholeService.validateDataset(request.datasetId(), request.srid()));
  }
}
