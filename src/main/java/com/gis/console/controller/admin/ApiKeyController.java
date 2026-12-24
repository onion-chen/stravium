package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.vo.GisApiKeyCreatedView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceTreeResponse;
import com.gis.console.entity.gis.vo.GisApiKeyView;
import com.gis.console.service.gis.GisApiKeyService;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端 API Key 接口：供 QGIS / ArcGIS / Cesium / 第三方接入，并支持按服务与逻辑文件夹授权。 */
@RestController
@RequestMapping("/api/v1/admin/api-keys")
public class ApiKeyController {

  private final GisApiKeyService apiKeyService;

  public ApiKeyController(GisApiKeyService apiKeyService) {
    this.apiKeyService = apiKeyService;
  }

  @GetMapping
  public ApiResponse<List<GisApiKeyView>> list() {
    return ApiResponse.ok(apiKeyService.list());
  }

  @GetMapping("/service-tree")
  public ApiResponse<GisApiKeyServiceTreeResponse> serviceTree() {
    return ApiResponse.ok(apiKeyService.getServiceTree());
  }

  @GetMapping("/{id}")
  public ApiResponse<GisApiKeyView> get(@PathVariable Long id) {
    return ApiResponse.ok(apiKeyService.get(id));
  }

  @PostMapping
  public ApiResponse<GisApiKeyCreatedView> create(
      @Valid @RequestBody GisApiKeyCreateRequest request) {
    return ApiResponse.ok(apiKeyService.create(request));
  }

  @PutMapping("/{id}")
  public ApiResponse<GisApiKeyView> update(
      @PathVariable Long id, @Valid @RequestBody GisApiKeyUpdateRequest request) {
    return ApiResponse.ok(apiKeyService.update(id, request));
  }

  @DeleteMapping("/{id}")
  public ApiResponse<Void> revoke(@PathVariable Long id) {
    apiKeyService.revoke(id);
    return ApiResponse.ok(null);
  }
}
