package com.onion.codelab.controller.open;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.open.vo.GisLayerPublicView;
import com.onion.codelab.service.open.GisLayerPublicService;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 公开 GIS 图层目录接口：匿名放行，仅返回已启用的公开图层。 */
@RestController
@RequestMapping("/api/v1/open/gis/layers")
public class GisLayerPublicController {

  private final GisLayerPublicService layerPublicService;

  public GisLayerPublicController(GisLayerPublicService layerPublicService) {
    this.layerPublicService = layerPublicService;
  }

  /** 获取公开图层目录及瓦片/WMS 模板 URL。 */
  @GetMapping
  public ApiResponse<List<GisLayerPublicView>> list() {
    return ApiResponse.ok(layerPublicService.listPublicLayers());
  }
}
