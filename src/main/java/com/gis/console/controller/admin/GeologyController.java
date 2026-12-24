package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GeologyValidateRequest;
import com.gis.console.entity.gis.vo.GeologyValidateView;
import com.gis.console.service.gis.GeologyBoreholeService;
import com.gis.console.service.gis.GeologyBoreholeService.TemplateFile;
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
@RestController
@RequestMapping("/api/v1/admin/geology")
public class GeologyController {

  private final GeologyBoreholeService boreholeService;

  public GeologyController(GeologyBoreholeService boreholeService) {
    this.boreholeService = boreholeService;
  }

  @GetMapping("/templates/{format}")
  public ResponseEntity<byte[]> downloadTemplate(@PathVariable String format) {
    TemplateFile file = boreholeService.generateTemplate(format);
    ContentDisposition disposition =
        ContentDisposition.attachment().filename(file.filename()).build();
    return ResponseEntity.ok()
        .header(HttpHeaders.CONTENT_DISPOSITION, disposition.toString())
        .contentType(MediaType.parseMediaType(file.contentType()))
        .body(file.content());
  }

  @PostMapping(value = "/validate", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
  public ApiResponse<GeologyValidateView> validateMultipart(
      @RequestParam(value = "file", required = false) MultipartFile file,
      @RequestParam(value = "datasetId", required = false) Long datasetId,
      @RequestParam("srid") Integer srid) {
    return ApiResponse.ok(boreholeService.validateUpload(file, datasetId, srid));
  }

  @PostMapping(value = "/validate", consumes = MediaType.APPLICATION_JSON_VALUE)
  public ApiResponse<GeologyValidateView> validateJson(
      @Valid @RequestBody GeologyValidateRequest request) {
    return ApiResponse.ok(boreholeService.validateDataset(request.datasetId(), request.srid()));
  }
}
