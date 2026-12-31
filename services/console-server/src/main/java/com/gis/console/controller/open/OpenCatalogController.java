package com.gis.console.controller.open;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.GisCatalogResponse;
import com.gis.console.service.gis.GisLayerService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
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
      @Parameter(description = "访问密钥 X-API-Key，传入后返回该密钥已授权的公开及私有服务")
          @RequestHeader(value = "X-API-Key", required = false)
          String apiKey,
      @Parameter(description = "返回模式：tree 按目录树分组或 flat 平铺列表，默认 tree")
          @RequestParam(value = "mode", defaultValue = "tree")
          String mode,
      @Parameter(description = "页码，从 1 开始，默认 1") @RequestParam(value = "page", defaultValue = "1")
          int page,
      @Parameter(description = "每页条数，默认 20，上限 100")
          @RequestParam(value = "size", defaultValue = "20")
          int size,
      @Parameter(description = "按所属文件夹 ID 筛选") @RequestParam(value = "folderId", required = false)
          Long folderId,
      @Parameter(description = "指定文件夹时是否包含子文件夹中的服务，默认 true")
          @RequestParam(value = "includeSubfolders", defaultValue = "true")
          boolean includeSubfolders,
      @Parameter(
              description =
                  "按服务类型筛选，如 wms_wmts、wfs、mvt、terrain、3dtiles、three_model、gravity_field、geology_model")
          @RequestParam(value = "serviceType", required = false)
          String serviceType,
      @Parameter(description = "按服务名称或标识关键字模糊搜索") @RequestParam(value = "keyword", required = false)
          String keyword) {
    return ApiResponse.ok(
        layerService.getApiKeyCatalog(
            apiKey, mode, page, size, folderId, includeSubfolders, serviceType, keyword));
  }
}
