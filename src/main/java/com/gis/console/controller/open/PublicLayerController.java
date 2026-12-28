package com.gis.console.controller.open;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.GisLayerLegendView;
import com.gis.console.entity.gis.vo.GisLayerPublicView;
import com.gis.console.service.gis.GisLayerService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 公开图层与 3D 服务目录接口：匿名仅返回公开服务，携带 X-API-Key 时默认包含全部公开服务并叠加已授权的私有服务。 */
@Tag(name = "开放服务目录")
@RestController
@RequestMapping("/api/v1/open/layers")
public class PublicLayerController {

  private final GisLayerService layerService;

  public PublicLayerController(GisLayerService layerService) {
    this.layerService = layerService;
  }

  @Operation(summary = "获取公开与已授权图层列表")
  @GetMapping
  public ApiResponse<List<GisLayerPublicView>> list(
      @Parameter(description = "访问密钥 X-API-Key，不传仅返回公开服务，传入后叠加已授权私有服务")
          @RequestHeader(value = "X-API-Key", required = false)
          String apiKey,
      @Parameter(description = "按所属文件夹 ID 筛选") @RequestParam(value = "folderId", required = false)
          Long folderId,
      @Parameter(description = "指定文件夹时是否包含子文件夹中的服务，默认 true")
          @RequestParam(value = "includeSubfolders", defaultValue = "true")
          boolean includeSubfolders) {
    return ApiResponse.ok(layerService.listPublicLayers(apiKey, folderId, includeSubfolders));
  }

  @Operation(summary = "获取指定图层的自动图例")
  @GetMapping("/{slug}/legend")
  public ApiResponse<GisLayerLegendView> legend(
      @Parameter(description = "图层唯一标识 slug") @PathVariable String slug,
      @Parameter(description = "访问密钥 X-API-Key，私有图层必填")
          @RequestHeader(value = "X-API-Key", required = false)
          String apiKey) {
    return ApiResponse.ok(layerService.getPublicLegend(slug, apiKey));
  }
}
