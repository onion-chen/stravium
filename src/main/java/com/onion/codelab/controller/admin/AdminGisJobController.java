package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.GisJobCreateRequest;
import com.onion.codelab.entity.admin.vo.GisJobView;
import com.onion.codelab.entity.common.vo.PageResult;
import com.onion.codelab.service.admin.GisJobAdminService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端 GIS 异步任务接口：提交、查询、重试与取消。 */
@RestController
@RequestMapping("/api/v1/admin/gis/jobs")
public class AdminGisJobController {

  private final GisJobAdminService jobService;

  public AdminGisJobController(GisJobAdminService jobService) {
    this.jobService = jobService;
  }

  /** 分页查询任务列表。 */
  @GetMapping
  public ApiResponse<PageResult<GisJobView>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String status,
      @RequestParam(required = false) String queue,
      @RequestParam(required = false) Long datasetId) {
    return ApiResponse.ok(jobService.list(page, size, status, queue, datasetId));
  }

  /** 查询单个任务详情。 */
  @GetMapping("/{id}")
  public ApiResponse<GisJobView> get(@PathVariable Long id) {
    return ApiResponse.ok(jobService.get(id));
  }

  /** 提交异步处理任务。 */
  @PostMapping
  public ApiResponse<GisJobView> submit(@Valid @RequestBody GisJobCreateRequest request) {
    return ApiResponse.ok(jobService.submit(request));
  }

  /** 重试失败或已取消的任务。 */
  @PostMapping("/{id}/retry")
  public ApiResponse<GisJobView> retry(@PathVariable Long id) {
    return ApiResponse.ok(jobService.retry(id));
  }

  /** 取消待执行或运行中的任务。 */
  @PostMapping("/{id}/cancel")
  public ApiResponse<GisJobView> cancel(@PathVariable Long id) {
    return ApiResponse.ok(jobService.cancel(id));
  }
}
