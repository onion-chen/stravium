package com.onion.codelab.controller.internal;

import com.onion.codelab.common.BizException;
import com.onion.codelab.common.ClientIpResolver;
import com.onion.codelab.common.ErrorCode;
import com.onion.codelab.service.internal.InternalLayerAuthService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 内部网关鉴权接口：供 Nginx / APISIX / Ingress 的 {@code auth_request} 校验图层访问权限。
 *
 * <p>仅允许来自可信代理 CIDR 的请求调用，避免直接暴露到公网。
 */
@RestController
@RequestMapping("/internal/auth")
public class InternalLayerAuthController {

  private final InternalLayerAuthService internalLayerAuthService;
  private final ClientIpResolver clientIpResolver;

  public InternalLayerAuthController(
      InternalLayerAuthService internalLayerAuthService, ClientIpResolver clientIpResolver) {
    this.internalLayerAuthService = internalLayerAuthService;
    this.clientIpResolver = clientIpResolver;
  }

  /** 校验图层访问权限，通过时返回 200 并在响应头回传 {@code X-Tenant-Id}。 */
  @GetMapping("/check-layer")
  public ResponseEntity<Void> checkLayer(
      @RequestParam("layer") String layerSlug,
      @RequestHeader(value = "Authorization", required = false) String authorization,
      @RequestHeader(value = "X-API-Key", required = false) String apiKey,
      HttpServletRequest request) {
    if (!clientIpResolver.isTrustedRemote(request.getRemoteAddr())) {
      throw new BizException(ErrorCode.FORBIDDEN, "仅允许可信网关调用内部鉴权接口");
    }
    long tenantId = internalLayerAuthService.authorize(layerSlug, authorization, apiKey);
    return ResponseEntity.ok().header("X-Tenant-Id", String.valueOf(tenantId)).build();
  }
}
