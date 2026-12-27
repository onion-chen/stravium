package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.common.vo.PageResult;
import com.gis.console.entity.gis.dto.GisBatchMoveFolderRequest;
import com.gis.console.entity.gis.dto.GisLayerSaveRequest;
import com.gis.console.entity.gis.vo.GisLayerAdminView;
import com.gis.console.entity.gis.vo.GisLayerPreviewView;
import com.gis.console.service.gis.GisLayerService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端 GIS 图层发布与 Mapnik 样式接口。 */
@Tag(name = "图层发布与样式 (Mapnik)", description = "管理已发布图层、Mapnik 样式配置与版本号")
@RestController
@RequestMapping("/api/v1/admin/layers")
public class LayerController {

  private final GisLayerService layerService;

  public LayerController(GisLayerService layerService) {
    this.layerService = layerService;
  }

  @Operation(summary = "分页查询已发布图层")
  @GetMapping
  public ApiResponse<PageResult<GisLayerAdminView>> list(
      @RequestParam(defaultValue = "1") int page,
      @RequestParam(defaultValue = "10") int size,
      @RequestParam(required = false) String serviceType,
      @RequestParam(required = false) String visibility,
      @RequestParam(required = false) Boolean enabled,
      @RequestParam(required = false) Long folderId,
      @RequestParam(defaultValue = "false") boolean includeSubfolders) {
    return ApiResponse.ok(
        layerService.list(
            page, size, serviceType, visibility, enabled, folderId, includeSubfolders));
  }

  @Operation(summary = "获取工作台预览图层列表")
  @GetMapping("/preview")
  public ApiResponse<List<GisLayerPreviewView>> preview(
      @RequestParam(required = false) String serviceType,
      @RequestParam(required = false) String visibility,
      @RequestParam(required = false) Long folderId,
      @RequestParam(defaultValue = "true") boolean includeSubfolders) {
    return ApiResponse.ok(
        layerService.listPreviewLayers(serviceType, visibility, folderId, includeSubfolders));
  }

  @Operation(summary = "获取图层详情")
  @GetMapping("/{id}")
  public ApiResponse<GisLayerAdminView> get(@PathVariable Long id) {
    return ApiResponse.ok(layerService.get(id));
  }

  @Operation(summary = "发布新图层")
  @PostMapping
  public ApiResponse<GisLayerAdminView> create(@Valid @RequestBody GisLayerSaveRequest request) {
    return ApiResponse.ok(layerService.create(request));
  }

  @Operation(summary = "更新图层配置与样式")
  @PutMapping("/{id}")
  public ApiResponse<GisLayerAdminView> update(
      @PathVariable Long id, @Valid @RequestBody GisLayerSaveRequest request) {
    return ApiResponse.ok(layerService.update(id, request));
  }

  @Operation(summary = "批量移动图层到文件夹")
  @PostMapping("/move")
  public ApiResponse<Map<String, Integer>> move(
      @Valid @RequestBody GisBatchMoveFolderRequest request) {
    int moved = layerService.batchMove(request);
    return ApiResponse.ok(Map.of("moved", moved));
  }

  @Operation(summary = "删除图层")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    layerService.delete(id);
    return ApiResponse.ok(null);
  }
}
