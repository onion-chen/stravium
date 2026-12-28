package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisStyleTemplateSaveRequest;
import com.gis.console.entity.gis.vo.GisStyleTemplateView;
import com.gis.console.service.gis.GisStyleTemplateService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 管理端图层样式模板库接口（支持内置模板查询与自定义模板增删改）。 */
@Tag(name = "样式模板库", description = "管理系统内置与自定义矢量/栅格渲染样式模板")
@RestController
@RequestMapping("/api/v1/admin/style-templates")
public class StyleTemplateController {

  private final GisStyleTemplateService templateService;

  public StyleTemplateController(GisStyleTemplateService templateService) {
    this.templateService = templateService;
  }

  @Operation(summary = "查询样式模板列表")
  @GetMapping
  public ApiResponse<List<GisStyleTemplateView>> list(
      @Parameter(description = "按适用数据类别筛选：vector 或 imagery") @RequestParam(required = false)
          String category,
      @Parameter(description = "按几何类型筛选：point、line、polygon、raster 或 mixed")
          @RequestParam(required = false)
          String geometryType) {
    return ApiResponse.ok(templateService.list(category, geometryType));
  }

  @Operation(summary = "创建自定义样式模板")
  @PostMapping
  public ApiResponse<GisStyleTemplateView> create(
      @Valid @RequestBody GisStyleTemplateSaveRequest request) {
    return ApiResponse.ok(templateService.create(request));
  }

  @Operation(summary = "更新自定义样式模板")
  @PutMapping("/{id}")
  public ApiResponse<GisStyleTemplateView> update(
      @Parameter(description = "模板 ID") @PathVariable Long id,
      @Valid @RequestBody GisStyleTemplateSaveRequest request) {
    return ApiResponse.ok(templateService.update(id, request));
  }

  @Operation(summary = "删除自定义样式模板")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@Parameter(description = "模板 ID") @PathVariable Long id) {
    templateService.delete(id);
    return ApiResponse.ok(null);
  }
}
