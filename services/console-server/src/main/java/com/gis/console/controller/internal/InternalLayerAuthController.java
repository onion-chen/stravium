package com.gis.console.controller.internal;

import com.gis.console.common.BizException;
import com.gis.console.common.ClientIpResolver;
import com.gis.console.common.ErrorCode;
import com.gis.console.service.gis.InternalLayerAuthService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 内部网关鉴权接口：供 Nginx / APISIX / Ingress 的 auth_request 校验图层权限。 */
@Tag(name = "内部网关鉴权", description = "供可信网关 auth_request 校验私有图层访问权限")
@RestController
@RequestMapping("/internal/auth")
public class InternalLayerAuthController {

  private static final Pattern GEOLOGY_URI_PATTERN =
      Pattern.compile("^/geology/([0-9]+)(?:/.*)?(?:\\?.*)?$");

  private final InternalLayerAuthService internalLayerAuthService;
  private final ClientIpResolver clientIpResolver;

  public InternalLayerAuthController(
      InternalLayerAuthService internalLayerAuthService, ClientIpResolver clientIpResolver) {
    this.internalLayerAuthService = internalLayerAuthService;
    this.clientIpResolver = clientIpResolver;
  }

  @Operation(summary = "校验图层访问权限")
  @GetMapping("/check-layer")
  public ResponseEntity<Void> checkLayer(
      @Parameter(description = "待鉴权的图层标识，支持图层 slug 或数字 ID")
          @RequestParam(value = "layer", required = false)
          String layerRef,
      @Parameter(description = "网关透传的原始请求路径，未传 layer 时自动解析")
          @RequestHeader(value = "X-Original-URI", required = false)
          String originalUri,
      @Parameter(description = "管理端认证令牌 Bearer JWT")
          @RequestHeader(value = "Authorization", required = false)
          String authorization,
      @Parameter(description = "访问密钥 X-API-Key")
          @RequestHeader(value = "X-API-Key", required = false)
          String apiKey,
      HttpServletRequest request) {
    if (!clientIpResolver.isTrustedRemote(request.getRemoteAddr())) {
      throw new BizException(ErrorCode.FORBIDDEN, "仅允许可信网关调用内部鉴权接口");
    }
    String resolvedLayer = resolveLayerRef(layerRef, originalUri);
    long tenantId = internalLayerAuthService.authorize(resolvedLayer, authorization, apiKey);
    return ResponseEntity.ok().header("X-Tenant-Id", String.valueOf(tenantId)).build();
  }

  private static String resolveLayerRef(String layerRef, String originalUri) {
    if (layerRef != null && !layerRef.isBlank()) {
      return layerRef.trim();
    }
    if (originalUri != null && !originalUri.isBlank()) {
      String uri = originalUri.trim();
      int qIdx = uri.indexOf('?');
      String pathOnly = qIdx >= 0 ? uri.substring(0, qIdx) : uri;
      Matcher matcher = GEOLOGY_URI_PATTERN.matcher(pathOnly);
      if (matcher.matches()) {
        return matcher.group(1);
      }
    }
    return layerRef;
  }
}
