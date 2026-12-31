package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.ToolboxInspectCrsRequest;
import com.gis.console.entity.gis.dto.ToolboxJobCreateRequest;
import com.gis.console.entity.gis.dto.ToolboxMkdirRequest;
import com.gis.console.entity.gis.dto.ToolboxSettingUpdateRequest;
import com.gis.console.entity.gis.vo.ToolboxBrowseView;
import com.gis.console.entity.gis.vo.ToolboxCrsInspectView;
import com.gis.console.entity.gis.vo.ToolboxFileEntryView;
import com.gis.console.entity.gis.vo.ToolboxJobView;
import com.gis.console.entity.gis.vo.ToolboxSettingView;
import com.gis.console.entity.gis.vo.ToolboxToolView;
import com.gis.console.service.gis.ToolboxService;
import com.gis.console.service.gis.ToolboxWorkspaceService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端数据工坊接口（合并原数据工坊与数据处理工具箱）。 */
@Tag(name = "数据工坊", description = "数据工作目录配置、受控目录浏览与 20 类单职责空间数据处理任务编排")
@RestController
@RequestMapping("/api/v1/admin/toolbox")
public class ToolboxController {

  private final ToolboxWorkspaceService workspaceService;
  private final ToolboxService toolboxService;

  public ToolboxController(
      ToolboxWorkspaceService workspaceService, ToolboxService toolboxService) {
    this.workspaceService = workspaceService;
    this.toolboxService = toolboxService;
  }

  @Operation(summary = "获取工具箱全部工具定义")
  @GetMapping("/tools")
  public ApiResponse<List<ToolboxToolView>> listTools() {
    return ApiResponse.ok(toolboxService.listTools());
  }

  @Operation(summary = "获取当前数据工作目录配置")
  @GetMapping("/settings")
  public ApiResponse<ToolboxSettingView> getSettings() {
    return ApiResponse.ok(workspaceService.getSettings());
  }

  @Operation(summary = "更新数据工作目录配置并初始化标准子目录")
  @PutMapping("/settings")
  public ApiResponse<ToolboxSettingView> updateSettings(
      @Valid @RequestBody ToolboxSettingUpdateRequest request) {
    return ApiResponse.ok(workspaceService.updateSettings(request));
  }

  @Operation(summary = "浏览数据工作目录内的文件与子文件夹")
  @GetMapping("/files")
  public ApiResponse<ToolboxBrowseView> browseFiles(
      @Parameter(description = "相对于数据工作目录的路径，留空表示根目录")
          @RequestParam(required = false, defaultValue = "")
          String path,
      @Parameter(description = "是否仅返回文件夹，默认 false") @RequestParam(defaultValue = "false")
          boolean onlyDirs) {
    return ApiResponse.ok(workspaceService.browse(path, onlyDirs));
  }

  @Operation(summary = "在数据工作目录内新建文件夹")
  @PostMapping("/files/mkdir")
  public ApiResponse<ToolboxFileEntryView> mkdir(@Valid @RequestBody ToolboxMkdirRequest request) {
    return ApiResponse.ok(workspaceService.mkdir(request.path()));
  }

  @Operation(summary = "探测影像文件的原始坐标系")
  @PostMapping("/files/inspect-crs")
  public ApiResponse<ToolboxCrsInspectView> inspectRasterCrs(
      @Valid @RequestBody ToolboxInspectCrsRequest request) {
    return ApiResponse.ok(workspaceService.inspectRasterCrs(request.paths()));
  }

  @Operation(summary = "分页查询工具箱任务列表")
  @GetMapping("/jobs")
  public ApiResponse<PageResult<ToolboxJobView>> listJobs(
      @Parameter(description = "页码，从 1 开始，默认 1") @RequestParam(defaultValue = "1") int page,
      @Parameter(description = "每页条数，默认 10") @RequestParam(defaultValue = "10") int size,
      @Parameter(description = "按工具编码筛选，如 toolbox_white_model_3dtiles")
          @RequestParam(required = false)
          String toolType,
      @Parameter(description = "按任务状态筛选：pending、running、succeeded、failed、canceled")
          @RequestParam(required = false)
          String status,
      @Parameter(description = "按任务名称关键词模糊搜索") @RequestParam(required = false) String keyword) {
    return ApiResponse.ok(toolboxService.listJobs(page, size, toolType, status, keyword));
  }

  @Operation(summary = "提交工具箱处理任务")
  @PostMapping("/jobs")
  public ApiResponse<ToolboxJobView> submitJob(
      @Valid @RequestBody ToolboxJobCreateRequest request) {
    return ApiResponse.ok(toolboxService.submitJob(request));
  }

  @Operation(summary = "获取工具箱任务详情")
  @GetMapping("/jobs/{id}")
  public ApiResponse<ToolboxJobView> getJob(
      @Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(toolboxService.getJob(id));
  }

  @Operation(summary = "重试失败或已取消的工具箱任务")
  @PostMapping("/jobs/{id}/retry")
  public ApiResponse<ToolboxJobView> retryJob(
      @Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(toolboxService.retryJob(id));
  }

  @Operation(summary = "取消待执行或运行中的工具箱任务")
  @PostMapping("/jobs/{id}/cancel")
  public ApiResponse<ToolboxJobView> cancelJob(
      @Parameter(description = "任务 ID") @PathVariable Long id) {
    return ApiResponse.ok(toolboxService.cancelJob(id));
  }
}
