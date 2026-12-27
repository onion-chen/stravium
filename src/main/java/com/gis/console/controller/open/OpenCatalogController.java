package com.gis.console.controller.open;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.service.gis.GisLayerService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 基于 API Key 获取数据服务目录接口：支持按系统目录树（tree）或平铺列表（flat）返回，并强制限制单页数据量。 */
@Tag(name = "开放服务目录", description = "供外部系统基于 X-API-Key 发现已发布的地图、地形、三维与地质服务")
@RestController
@RequestMapping("/api/v1/open/catalog")
public class OpenCatalogController {

  private final GisLayerService layerService;

  public OpenCatalogController(GisLayerService layerService) {
    this.layerService = layerService;
  }

  @Operation(summary = "分页获取目录树或平铺服务列表")
  @GetMapping
  public ApiResponse<GisCatalogResponse> catalog(
      @RequestHeader(value = "X-API-Key", required = false) String apiKey,
      @RequestParam(value = "mode", defaultValue = "tree") String mode,
      @RequestParam(value = "page", defaultValue = "1") int page,
      @RequestParam(value = "size", defaultValue = "20") int size,
      @RequestParam(value = "folderId", required = false) Long folderId,
      @RequestParam(value = "includeSubfolders", defaultValue = "true") boolean includeSubfolders,
      @RequestParam(value = "serviceType", required = false) String serviceType,
      @RequestParam(value = "keyword", required = false) String keyword) {
    return ApiResponse.ok(
        layerService.getApiKeyCatalog(
            apiKey, mode, page, size, folderId, includeSubfolders, serviceType, keyword));
  }
}
