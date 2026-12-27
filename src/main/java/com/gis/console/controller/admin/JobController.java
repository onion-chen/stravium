package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisJobCreateRequest;
import com.gis.console.entity.gis.vo.GisJobView;
import com.gis.console.service.gis.GisJobService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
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

  @Operation(summary = "分页查询计算任务列表")
  @GetMapping
  public ApiResponse<PageResult<GisJobView>> list(
      @Parameter(description = "页码，从 1 开始，默认 1") @RequestParam(defaultValue = "1") int page,
      @Parameter(description = "每页条数，默认 10") @RequestParam(defaultValue = "10") int size,
      @Parameter(description = "按任务状态筛选：pending、running、succeeded、failed、canceled")
          @RequestParam(required = false)
          String status,
      @Parameter(description = "按任务队列筛选：light 轻量队列或 heavy 重计算队列") @RequestParam(required = false)
          String queue,
      @Parameter(description = "按关联数据集 ID 筛选") @RequestParam(required = false) Long datasetId,
      @Parameter(description = "按工具或任务类型筛选，例如 toolbox_imagery_tiles、reproject")
          @RequestParam(required = false)
          String jobType,
      @Parameter(description = "按任务名称、关联数据集名称或任务 ID 关键词模糊搜索") @RequestParam(required = false)
          String keyword) {
    return ApiResponse.ok(jobService.list(page, size, status, queue, datasetId, jobType, keyword));
  }

  @Operation(summary = "获取计算任务详情与进度")
  @GetMapping("/{id}")
  public ApiResponse<GisJobView> get(@Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(jobService.get(id));
  }

  @Operation(summary = "提交 GDAL 异步处理任务")
  @PostMapping
  public ApiResponse<GisJobView> submit(@Valid @RequestBody GisJobCreateRequest request) {
    return ApiResponse.ok(jobService.submit(request));
  }

  @Operation(summary = "重试失败或已取消的任务")
  @PostMapping("/{id}/retry")
  public ApiResponse<GisJobView> retry(@Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(jobService.retry(id));
  }

  @Operation(summary = "取消待执行或运行中的任务")
  @PostMapping("/{id}/cancel")
  public ApiResponse<GisJobView> cancel(@Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(jobService.cancel(id));
  }
}
