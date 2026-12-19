package com.onion.codelab.controller.admin;

import com.onion.codelab.common.ApiResponse;
import com.onion.codelab.entity.admin.dto.GisApiKeyCreateRequest;
import com.onion.codelab.entity.admin.vo.GisApiKeyCreatedView;
import com.onion.codelab.entity.admin.vo.GisApiKeyView;
import com.onion.codelab.service.admin.GisApiKeyAdminService;
import jakarta.validation.Valid;
import java.util.List;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 管理端 API Key 接口：签发与吊销供 QGIS/ArcGIS/第三方使用的长期密钥。 */
@RestController
@RequestMapping("/api/v1/admin/gis/api-keys")
public class AdminGisApiKeyController {

  private final GisApiKeyAdminService apiKeyService;

  public AdminGisApiKeyController(GisApiKeyAdminService apiKeyService) {
    this.apiKeyService = apiKeyService;
  }

  /** 列出全部 API Key（脱敏视图）。 */
  @GetMapping
  public ApiResponse<List<GisApiKeyView>> list() {
    return ApiResponse.ok(apiKeyService.list());
  }

  /** 签发新 API Key（plainKey 仅本次返回）。 */
  @PostMapping
  public ApiResponse<GisApiKeyCreatedView> create(
      @Valid @RequestBody GisApiKeyCreateRequest request) {
    return ApiResponse.ok(apiKeyService.create(request));
  }

  /** 吊销 API Key。 */
  @DeleteMapping("/{id}")
  public ApiResponse<Void> revoke(@PathVariable Long id) {
    apiKeyService.revoke(id);
    return ApiResponse.ok(null);
  }
}
