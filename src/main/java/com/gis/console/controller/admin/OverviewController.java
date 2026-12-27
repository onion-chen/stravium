package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.vo.GisOverviewView;
import com.gis.console.service.gis.GisOverviewService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端工作台概览聚合接口。 */
@Tag(name = "工作台概览", description = "空间资产、图层与任务统计概览")
@RestController
@RequestMapping("/api/v1/admin/overview")
public class OverviewController {

  private final GisOverviewService overviewService;

  public OverviewController(GisOverviewService overviewService) {
    this.overviewService = overviewService;
  }

  @Operation(summary = "获取工作台统计概览")
  @GetMapping
  public ApiResponse<GisOverviewView> overview() {
    return ApiResponse.ok(overviewService.overview());
  }
}
