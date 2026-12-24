package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.GisOverviewView;
import com.gis.console.service.gis.GisOverviewService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端工作台概览聚合接口。 */
@RestController
@RequestMapping("/api/v1/admin/overview")
public class OverviewController {

  private final GisOverviewService overviewService;

  public OverviewController(GisOverviewService overviewService) {
    this.overviewService = overviewService;
  }

  @GetMapping
  public ApiResponse<GisOverviewView> overview() {
    return ApiResponse.ok(overviewService.overview());
  }
}
