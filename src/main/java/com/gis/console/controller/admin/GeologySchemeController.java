package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisGeologySchemeSaveRequest;
import com.gis.console.entity.gis.vo.GisGeologySchemeView;
import com.gis.console.service.gis.GisGeologySchemeService;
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
@RestController
@RequestMapping("/api/v1/admin/geology/schemes")
public class GeologySchemeController {

  private final GisGeologySchemeService schemeService;

  public GeologySchemeController(GisGeologySchemeService schemeService) {
    this.schemeService = schemeService;
  }

  @GetMapping
  public ApiResponse<List<GisGeologySchemeView>> list() {
    return ApiResponse.ok(schemeService.list());
  }

  @GetMapping("/{id}")
  public ApiResponse<GisGeologySchemeView> get(@PathVariable Long id) {
    return ApiResponse.ok(schemeService.get(id));
  }

  @PostMapping
  public ApiResponse<GisGeologySchemeView> create(
      @Valid @RequestBody GisGeologySchemeSaveRequest request) {
    return ApiResponse.ok(schemeService.create(request));
  }

  @PostMapping("/{id}/clone")
  public ApiResponse<GisGeologySchemeView> cloneScheme(
      @PathVariable Long id, @RequestBody(required = false) Map<String, String> body) {
    String name = body == null ? null : body.get("name");
    return ApiResponse.ok(schemeService.cloneScheme(id, name));
  }

  @PutMapping("/{id}")
  public ApiResponse<GisGeologySchemeView> update(
      @PathVariable Long id, @Valid @RequestBody GisGeologySchemeSaveRequest request) {
    return ApiResponse.ok(schemeService.update(id, request));
  }

  @PutMapping("/{id}/default")
  public ApiResponse<GisGeologySchemeView> setDefault(@PathVariable Long id) {
    return ApiResponse.ok(schemeService.setDefault(id));
  }

  @DeleteMapping("/{id}")
  public ApiResponse<Void> delete(@PathVariable Long id) {
    schemeService.delete(id);
    return ApiResponse.ok(null);
  }
}
