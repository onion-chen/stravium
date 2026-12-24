package com.gis.console.controller.open;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PingStatusView;
import com.gis.console.service.gis.ServiceHealthProbeService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 连通性与统一响应格式探针（含控制面、GDAL 计算面与 Mapnik 出图面状态）。 */
@RestController
@RequestMapping("/api/v1/ping")
public class PingController {

  private final ServiceHealthProbeService healthProbeService;

  public PingController(ServiceHealthProbeService healthProbeService) {
    this.healthProbeService = healthProbeService;
  }

  @GetMapping
  public ApiResponse<PingStatusView> ping() {
    return ApiResponse.ok(healthProbeService.checkAll());
  }
}
