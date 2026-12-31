package com.gis.console.controller.admin;

import com.gis.console.common.ApiResponse;
import com.gis.console.entity.gis.dto.GisApiKeyCreateRequest;
import com.gis.console.entity.gis.dto.GisApiKeyUpdateRequest;
import com.gis.console.entity.gis.vo.GisApiKeyCreatedView;
import com.gis.console.entity.gis.vo.GisApiKeyServiceTreeResponse;
import com.gis.console.entity.gis.vo.GisApiKeyView;
import com.gis.console.service.gis.GisApiKeyService;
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
import org.springframework.web.bind.annotation.RestController;

/** 管理端 API Key 接口：供 QGIS / ArcGIS / Cesium / 第三方接入，并支持按服务与逻辑文件夹授权。 */
@Tag(name = "访问密钥管理 (API Key)", description = "创建与管理第三方接入密钥及服务授权")
@RestController
@RequestMapping("/api/v1/admin/api-keys")
public class ApiKeyController {

  private final GisApiKeyService apiKeyService;

  public ApiKeyController(GisApiKeyService apiKeyService) {
    this.apiKeyService = apiKeyService;
  }

  @Operation(summary = "获取访问密钥列表")
  @GetMapping
  public ApiResponse<List<GisApiKeyView>> list() {
    return ApiResponse.ok(apiKeyService.list());
  }

  @Operation(summary = "获取可授权服务目录树")
  @GetMapping("/service-tree")
  public ApiResponse<GisApiKeyServiceTreeResponse> serviceTree() {
    return ApiResponse.ok(apiKeyService.getServiceTree());
  }

  @Operation(summary = "获取访问密钥详情")
  @GetMapping("/{id}")
  public ApiResponse<GisApiKeyView> get(@Parameter(description = "访问密钥 ID") @PathVariable Long id) {
    return ApiResponse.ok(apiKeyService.get(id));
  }

  @Operation(summary = "创建访问密钥")
  @PostMapping
  public ApiResponse<GisApiKeyCreatedView> create(
      @Valid @RequestBody GisApiKeyCreateRequest request) {
    return ApiResponse.ok(apiKeyService.create(request));
  }

  @Operation(summary = "更新访问密钥权限")
  @PutMapping("/{id}")
  public ApiResponse<GisApiKeyView> update(
      @Parameter(description = "访问密钥 ID") @PathVariable Long id,
      @Valid @RequestBody GisApiKeyUpdateRequest request) {
    return ApiResponse.ok(apiKeyService.update(id, request));
  }

  @Operation(summary = "吊销访问密钥")
  @DeleteMapping("/{id}")
  public ApiResponse<Void> revoke(@Parameter(description = "访问密钥 ID") @PathVariable Long id) {
    apiKeyService.revoke(id);
    return ApiResponse.ok(null);
  }
}
