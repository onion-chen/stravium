package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.service.gis.GisJobService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端 GIS 异步任务接口。 */
@Tag(name = "异步计算任务 (GDAL)", description = "提交、查询、重试与取消 gis-processor 异步空间计算任务")
@RestController
@RequestMapping("/api/v1/admin/jobs")
public class JobController {

  private final GisJobService jobService;

  public JobController(GisJobService jobService) {
    this.jobService = jobService;
  }

  @GetMapping
  public ApiResponse<PageResult<GisJobView>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String status,
      @RequestParam(required = false) String queue,
      @RequestParam(required = false) Long datasetId) {
    return ApiResponse.ok(jobService.list(page, size, status, queue, datasetId));
  }

  @GetMapping("/{id}")
  public ApiResponse<GisJobView> get(@PathVariable Long id) {
    return ApiResponse.ok(jobService.get(id));
  }

  @Operation(summary = "提交 GDAL 异步处理任务")
  @PostMapping
  public ApiResponse<GisJobView> submit(@Valid @RequestBody GisJobCreateRequest request) {
    return ApiResponse.ok(jobService.submit(request));
  }

  @PostMapping("/{id}/retry")
  public ApiResponse<GisJobView> retry(@PathVariable Long id) {
    return ApiResponse.ok(jobService.retry(id));
  }

  @PostMapping("/{id}/cancel")
  public ApiResponse<GisJobView> cancel(@PathVariable Long id) {
    return ApiResponse.ok(jobService.cancel(id));
  }
}
