package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import com.gis.console.service.gis.GisGeologySchemeService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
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
import org.springframework.web.bind.annotation.RestController;

/** 管理端地质配色与贴图方案接口。 */
@Tag(name = "地质配色方案", description = "管理三维地质模型的地层配色与贴图方案")
@RestController
@RequestMapping("/api/v1/admin/geology/schemes")
public class GeologySchemeController {

  private final GisGeologySchemeService schemeService;

  public GeologySchemeController(GisGeologySchemeService schemeService) {
    this.schemeService = schemeService;
  }

  @Operation(summary = "获取地质配色方案列表")
  @GetMapping
  public ApiResponse<List<GisGeologySchemeView>> list() {
    return ApiResponse.ok(schemeService.list());
  }

  @Operation(summary = "获取地质配色方案详情")
  @GetMapping("/{id}")
  public ApiResponse<GisGeologySchemeView> get(
      @Parameter(description = "地质配色方案 ID") @PathVariable Long id) {
    return ApiResponse.ok(schemeService.get(id));
  }

  @Operation(summary = "新建地质配色方案")
  @PostMapping
  public ApiResponse<GisGeologySchemeView> create(
      @Valid @RequestBody GisGeologySchemeSaveRequest request) {
    return ApiResponse.ok(schemeService.create(request));
  }

  @Operation(summary = "复制地质配色方案")
  @PostMapping("/{id}/clone")
  public ApiResponse<GisGeologySchemeView> cloneScheme(
      @Parameter(description = "源地质配色方案 ID") @PathVariable Long id,
      @io.swagger.v3.oas.annotations.parameters.RequestBody(
              description = "可选复制参数，支持传入 {\"name\": \"新方案名称\"}")
          @RequestBody(required = false)
          Map<String, String> body) {
    String name = body == null ? null : body.get("name");
    return ApiResponse.ok(schemeService.cloneScheme(id, name));
  }

  @Operation(summary = "更新地质配色方案")
  @PutMapping("/{id}")
  public ApiResponse<GisGeologySchemeView> update(
      @Parameter(description = "地质配色方案 ID") @PathVariable Long id,
      @Valid @RequestBody GisGeologySchemeSaveRequest request) {
    return ApiResponse.ok(schemeService.update(id, request));
  }

  @Operation(summary = "设为默认配色方案")
  @PutMapping("/{id}/default")
  public ApiResponse<GisGeologySchemeView> setDefault(
      @Parameter(description = "地质配色方案 ID") @PathVariable Long id) {
    return ApiResponse.ok(schemeService.setDefault(id));
  }

  @Operation(summary = "删除地质配色方案")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@Parameter(description = "地质配色方案 ID") @PathVariable Long id) {
    schemeService.delete(id);
    return ApiResponse.ok(null);
  }
}
